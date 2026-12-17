"""Fail-closed parallel Deterministic Rules Runner (Python checkers + IDS 1.0)."""
from __future__ import annotations

import concurrent.futures
import importlib.util
import os
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import ifcopenshell
from ifctester import ids as ifctester_ids

from app.engine.skill_loader import LoadedSkillPack
from app.schemas.cbg import CanonicalBuildingGraph, ElementRef
from app.schemas.finding import (
    ComplianceFinding,
    ProjectContext,
    Severity,
    TraceEvent,
    VerificationTier,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_checker_callable(checker_path: str) -> Callable[..., Dict[str, Any]]:
    mod_name = f"natashai_checker_{abs(hash(checker_path))}"
    spec = importlib.util.spec_from_file_location(mod_name, checker_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Could not create module spec for {checker_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fn = getattr(module, "run_check", None)
    if not callable(fn):
        raise AttributeError(f"Checker {checker_path} is missing callable run_check(...)")
    return fn


def _run_ids_for_skill(
    ifc_model: Any,
    skill_pack: LoadedSkillPack,
    context: ProjectContext,
    run_id: str,
) -> Tuple[List[ComplianceFinding], List[TraceEvent]]:
    """Validate an IFC model against a Skill Pack's buildingSMART IDS 1.0 XML."""
    findings: List[ComplianceFinding] = []
    traces: List[TraceEvent] = []

    if not skill_pack.ids_path or not os.path.exists(skill_pack.ids_path):
        return findings, traces

    try:
        ids_doc = ifctester_ids.open(skill_pack.ids_path)
        ids_doc.validate(ifc_model)
        edition = skill_pack.active_edition_label(context.target_submission_date)

        # Pick canonical clause_id for IDS failures in this skill
        default_ids_clause = next(
            (cid for cid in skill_pack.clauses if "IDS" in cid),
            next(iter(skill_pack.clauses.keys()), f"{skill_pack.skill_id.upper()}-IDS"),
        )

        failed_total = 0
        for spec in ids_doc.specifications:
            if spec.status:
                continue
            for entity in getattr(spec, "failed_entities", []) or []:
                failed_total += 1
                guid = getattr(entity, "GlobalId", None)
                ename = getattr(entity, "Name", None) or f"{entity.is_a()}_{entity.id()}"
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency=skill_pack.agency,
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id=default_ids_clause,
                        table_ref="CORENETX-IDS-1.0",
                        severity=Severity.CRITICAL,
                        verification_tier=VerificationTier.TIER1_DETERMINISTIC,
                        measured_value=f"IDS 1.0 failure on {entity.is_a()} ({ename})",
                        required_threshold=spec.name or "buildingSMART IDS 1.0 requirement",
                        element_refs=[
                            ElementRef(
                                ifc_guid=guid,
                                element_name=ename,
                                element_type=entity.is_a(),
                            )
                        ],
                        summary=f"IDS 1.0 check '{spec.name}' failed on {ename}: required CORENET X / IFC4 property is missing or invalid.",
                        suggested_fixes=[
                            f"Populate the required IFC4 / SGPset attribute on {ename} and re-export IFC4 for CORENET X validation.",
                        ],
                    )
                )

        traces.append(
            TraceEvent(
                timestamp=_now_iso(),
                stage="IDS_VALIDATION",
                agent=f"{skill_pack.agency} IDS 1.0 Validator",
                status="warning" if failed_total else "done",
                message=(
                    f"IDS 1.0 validation for {skill_pack.skill_id} found {failed_total} failing entity check(s)."
                    if failed_total
                    else f"IDS 1.0 validation for {skill_pack.skill_id} passed all specifications."
                ),
            )
        )
    except Exception as exc:
        # Fail-closed: never swallow IDS validation crashes
        findings.append(
            ComplianceFinding(
                finding_id=f"err_{uuid.uuid4().hex[:8]}",
                run_id=run_id,
                agency=skill_pack.agency,
                skill_id=skill_pack.skill_id,
                skill_version=skill_pack.version,
                code_edition=skill_pack.active_edition_label(context.target_submission_date),
                clause_id="ENGINE-IDS-ERROR",
                severity=Severity.WARNING,
                verification_tier=VerificationTier.CHECKER_ERROR,
                measured_value=f"IDS runtime exception: {type(exc).__name__}",
                required_threshold="Fail-closed checker execution",
                element_refs=[],
                summary=f"IDS 1.0 validation crashed for {skill_pack.skill_id}: {exc}. Manual QP verification required.",
                suggested_fixes=[
                    "Inspect the IFC file schema and IDS 1.0 XML specification for malformed entities.",
                ],
            )
        )
        traces.append(
            TraceEvent(
                timestamp=_now_iso(),
                stage="IDS_VALIDATION",
                agent=f"{skill_pack.agency} IDS 1.0 Validator",
                status="error",
                message=f"Fail-closed CHECKER_ERROR during IDS 1.0 validation: {exc}",
            )
        )

    return findings, traces


def _execute_single_checker(
    checker_name: str,
    checker_fn: Callable[..., Dict[str, Any]],
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    skill_pack: LoadedSkillPack,
    run_id: str,
) -> Tuple[List[ComplianceFinding], List[ComplianceFinding], List[Dict[str, Any]], TraceEvent]:
    """Execute one deterministic Python checker with fail-closed exception isolation."""
    try:
        res = checker_fn(cbg, context, skill_pack, run_id) or {}
        findings = list(res.get("findings", []))
        exemptions = list(res.get("exemptions", []))
        travel_paths = list(res.get("travel_paths", []))
        trace = TraceEvent(
            timestamp=_now_iso(),
            stage="DETERMINISTIC_RUNNER",
            agent=f"{skill_pack.skill_id}/{checker_name}",
            status="done",
            message=(
                f"Executed {checker_name}: {len(findings)} finding(s), "
                f"{len(exemptions)} verified exemption(s)."
            ),
            details={"findings": len(findings), "exemptions": len(exemptions)},
        )
        return findings, exemptions, travel_paths, trace
    except Exception as exc:
        # Fail-closed invariant: unhandled checker exceptions emit CHECKER_ERROR, never silent pass
        err_finding = ComplianceFinding(
            finding_id=f"err_{uuid.uuid4().hex[:8]}",
            run_id=run_id,
            agency=skill_pack.agency,
            skill_id=skill_pack.skill_id,
            skill_version=skill_pack.version,
            code_edition=skill_pack.active_edition_label(context.target_submission_date),
            clause_id="ENGINE-CHECKER-ERROR",
            severity=Severity.WARNING,
            verification_tier=VerificationTier.CHECKER_ERROR,
            measured_value=f"Unhandled {type(exc).__name__} in {checker_name}",
            required_threshold="Fail-closed deterministic checker execution",
            element_refs=[],
            summary=f"Deterministic checker '{checker_name}' encountered an unhandled exception: {exc}. Surfaced as CHECKER_ERROR so no failure is silently hidden.",
            suggested_fixes=[
                "Inspect source model geometry or missing attributes and verify this check manually as QP.",
            ],
        )
        trace = TraceEvent(
            timestamp=_now_iso(),
            stage="DETERMINISTIC_RUNNER",
            agent=f"{skill_pack.skill_id}/{checker_name}",
            status="error",
            message=f"Fail-closed CHECKER_ERROR in {checker_name}: {exc}",
        )
        return [err_finding], [], [], trace


def run_deterministic_checks(
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    skill_packs: List[LoadedSkillPack],
    run_id: str,
    extra_checkers: Optional[List[Tuple[str, Callable[..., Dict[str, Any]], LoadedSkillPack]]] = None,
) -> Dict[str, Any]:
    """Run all active Skill Pack Python checkers and IDS 1.0 validations in parallel."""
    findings: List[ComplianceFinding] = []
    exemptions: List[ComplianceFinding] = []
    travel_paths: List[Dict[str, Any]] = []
    traces: List[TraceEvent] = []

    jobs: List[Tuple[str, Callable[..., Dict[str, Any]], LoadedSkillPack]] = []
    for pack in skill_packs:
        for cpath in pack.checker_paths:
            cname = os.path.splitext(os.path.basename(cpath))[0]
            try:
                fn = _load_checker_callable(cpath)
                jobs.append((cname, fn, pack))
            except Exception as exc:
                # Fail-closed even on import failure
                def _broken_import(
                    _cbg: Any, _ctx: Any, _sp: Any, _rid: str, _err: Exception = exc
                ) -> Dict[str, Any]:
                    raise _err

                jobs.append((cname, _broken_import, pack))

    if extra_checkers:
        jobs.extend(extra_checkers)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(2, min(8, len(jobs) or 2))) as pool:
        futs = [
            pool.submit(_execute_single_checker, cname, fn, cbg, context, pack, run_id)
            for cname, fn, pack in jobs
        ]
        for fut in futs:
            f_list, ex_list, tp_list, tr = fut.result()
            findings.extend(f_list)
            exemptions.extend(ex_list)
            travel_paths.extend(tp_list)
            traces.append(tr)

    # Run buildingSMART IDS 1.0 checks on IFC models
    if cbg.file_type == "ifc" and cbg.source_file_path and os.path.exists(cbg.source_file_path):
        try:
            ifc_model = ifcopenshell.open(cbg.source_file_path)
            for pack in skill_packs:
                ids_findings, ids_traces = _run_ids_for_skill(ifc_model, pack, context, run_id)
                findings.extend(ids_findings)
                traces.extend(ids_traces)
        except Exception as exc:
            traces.append(
                TraceEvent(
                    timestamp=_now_iso(),
                    stage="IDS_VALIDATION",
                    agent="IDS 1.0 Runner",
                    status="error",
                    message=f"Could not reopen IFC file for IDS validation: {exc}",
                )
            )

    return {
        "findings": findings,
        "exemptions": exemptions,
        "travel_paths": travel_paths,
        "traces": traces,
    }
