"""Multi-Agent Compliance Orchestrator, Cross-Agency Conflict Synthesizer,
Non-Dropping Citation Guard, and Interactive What-If Remediation Chat.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from app.agents.llm_client import (
    LLMConfig,
    generate_grounded_with_metadata,
    resolve_llm_selection,
)
from app.engine.deterministic_runner import run_deterministic_checks
from app.engine.skill_loader import LoadedSkillPack, SkillRegistry
from app.schemas.cbg import CanonicalBuildingGraph, ElementRef
from app.schemas.finding import (
    AmendmentAlert,
    ComplianceFinding,
    ComplianceRunResult,
    ProjectContext,
    Severity,
    TraceEvent,
    VerificationTier,
)

TraceEmitter = Callable[[TraceEvent], Awaitable[None]]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def apply_non_dropping_citation_guard(
    findings: List[ComplianceFinding],
    exemptions: List[ComplianceFinding],
    skill_packs: List[LoadedSkillPack],
) -> Tuple[List[ComplianceFinding], List[ComplianceFinding], Dict[str, int]]:
    """Programmatically hydrate verbatim statutory quotes and quarantine unverified citations.

    Invariants:
      1. NEVER silently drop any finding.
      2. Overwrite verbatim_quote strictly from clauses.jsonl whenever clause_id matches.
      3. Quarantine any missing or unknown clause_id (except ENGINE-* CHECKER_ERROR)
         as UNVERIFIED_CITATION so a QP inspects it visibly.
    """
    clause_index: Dict[str, Tuple[Dict[str, Any], LoadedSkillPack]] = {}
    table_ids = set()
    for pack in skill_packs:
        for cid, row in pack.clauses.items():
            clause_index[cid] = (row, pack)
        for tbl in pack.tables.values():
            if tbl.get("table_id"):
                table_ids.add(str(tbl["table_id"]))
    table_ids.add("CORENETX-IDS-1.0")

    stats = {"hydrated": 0, "quarantined": 0, "checker_errors": 0}

    def _guard_item(item: ComplianceFinding) -> ComplianceFinding:
        if item.verification_tier == VerificationTier.CHECKER_ERROR:
            stats["checker_errors"] += 1
            if not item.verbatim_quote:
                item.verbatim_quote = (
                    "Fail-closed engine guard: an automated checker raised a runtime error "
                    "and could not verify this rule deterministically."
                )
            return item

        match = clause_index.get(item.clause_id)
        if match is None:
            # Quarantine visibly — never drop!
            stats["quarantined"] += 1
            item.verification_tier = VerificationTier.UNVERIFIED_CITATION
            raw_q = item.verbatim_quote or "No canonical clause text found in active Skill Pack clauses.jsonl."
            item.verbatim_quote = (
                f"[UNVERIFIED CITATION QUARANTINED] Clause ID '{item.clause_id}' was not found "
                f"in pinned Skill Pack clauses.jsonl. Original note: {raw_q}"
            )
            if item.severity == Severity.PASS:
                item.severity = Severity.WARNING
            return item

        clause_row, _pack = match
        # Programmatic overwrite — guarantees 0% fabricated statutory quotes
        item.verbatim_quote = str(clause_row.get("verbatim_quote", ""))
        item.clause_checksum = str(clause_row.get("checksum", ""))
        if not item.table_ref and clause_row.get("table_ref"):
            item.table_ref = str(clause_row["table_ref"])
        elif item.table_ref and item.table_ref not in table_ids:
            # Flag mismatched table reference cleanly without dropping finding
            item.verification_tier = VerificationTier.UNVERIFIED_CITATION
            item.verbatim_quote = (
                f"[UNVERIFIED TABLE REF QUARANTINED] Table '{item.table_ref}' not in Skill Pack tables. "
                f"Canonical clause quote: {item.verbatim_quote}"
            )
            stats["quarantined"] += 1
            return item

        stats["hydrated"] += 1
        return item

    guarded_findings = [_guard_item(f) for f in findings]
    guarded_exemptions = [_guard_item(e) for e in exemptions]
    return guarded_findings, guarded_exemptions, stats


def synthesize_cross_agency_conflicts(
    findings: List[ComplianceFinding],
    cbg: CanonicalBuildingGraph,
) -> Tuple[List[ComplianceFinding], List[str]]:
    """Detect and cross-link cross-agency design conflicts (e.g., SCDF fire door vs BCA Accessibility)."""
    conflict_notes: List[str] = []

    # Build door lookup by guid/name to recognize self-closing fire doors
    self_closing_guids = set()
    self_closing_names = set()
    for st in cbg.storeys:
        for d in st.doors:
            if d.is_self_closing or (d.fire_rating and d.is_exit_door):
                if d.ifc_guid:
                    self_closing_guids.add(d.ifc_guid)
                self_closing_names.add(d.name.lower())

    def _ref_keys(f: ComplianceFinding) -> set:
        keys = set()
        for r in f.element_refs:
            if r.ifc_guid:
                keys.add(f"guid:{r.ifc_guid}")
            if r.dxf_handle:
                keys.add(f"dxf:{r.dxf_handle}")
            if r.element_name:
                keys.add(f"name:{r.element_name.lower()}")
        return keys

    for i in range(len(findings)):
        for j in range(i + 1, len(findings)):
            fi, fj = findings[i], findings[j]
            if fi.agency == fj.agency:
                continue
            shared = _ref_keys(fi) & _ref_keys(fj)
            if not shared:
                continue
            if fj.finding_id not in fi.cross_agency_conflict_ids:
                fi.cross_agency_conflict_ids.append(fj.finding_id)
            if fi.finding_id not in fj.cross_agency_conflict_ids:
                fj.cross_agency_conflict_ids.append(fi.finding_id)
            elem_label = (
                fi.element_refs[0].element_name
                if fi.element_refs and fi.element_refs[0].element_name
                else "shared element"
            )
            conflict_notes.append(
                f"Cross-Agency Tension on {elem_label}: {fi.agency} ({fi.clause_id}) vs {fj.agency} ({fj.clause_id})."
            )

    # Specifically check SCDF self-closing fire door vs BCA Accessibility 4.4.3 opening force/clearance
    for f in findings:
        if f.clause_id == "BCA-ACC2025-4.4.3":
            is_fire_door = any(
                (r.ifc_guid in self_closing_guids)
                or ((r.element_name or "").lower() in self_closing_names)
                for r in f.element_refs
            )
            if is_fire_door:
                # Link to any SCDF door finding or tag self-closing conflict directly
                scdf_door_matches = [
                    other
                    for other in findings
                    if other.agency == "SCDF"
                    and other.clause_id in ("FC2023-CL-2.3.9", "FC2023-IDS-DOOR-FR")
                    and bool(_ref_keys(other) & _ref_keys(f))
                ]
                for sm in scdf_door_matches:
                    if sm.finding_id not in f.cross_agency_conflict_ids:
                        f.cross_agency_conflict_ids.append(sm.finding_id)
                    if f.finding_id not in sm.cross_agency_conflict_ids:
                        sm.cross_agency_conflict_ids.append(f.finding_id)

                elem_name = f.element_refs[0].element_name if f.element_refs else "Fire Door"
                note = (
                    f"SCDF vs BCA Door Conflict on {elem_name}: SCDF Cl. 2.3.9 requires a self-closing fire door, "
                    f"while BCA Accessibility 2025 Cl. 4.4.3 limits opening force to <= 30 N and requires 600 mm pull-side clearance. "
                    f"Recommended resolution: specify an SCDF-approved electromagnetic hold-open device linked to the fire alarm or a power-assisted closer."
                )
                if note not in conflict_notes:
                    conflict_notes.append(note)
                if not f.cross_agency_conflict_ids:
                    f.cross_agency_conflict_ids.append("SCDF-FC2023-CL-2.3.9-SELF-CLOSING")

    return findings, list(dict.fromkeys(conflict_notes))


async def _run_agency_specialist(
    pack: LoadedSkillPack,
    agency_findings: List[ComplianceFinding],
    agency_exemptions: List[ComplianceFinding],
    context: ProjectContext,
    llm_config: Optional[LLMConfig] = None,
) -> Tuple[str, str, TraceEvent, Dict[str, Any]]:
    """Parallel agency specialist sub-agent producing grounded remediation guidance.

    Invariant: Sub-agents can NEVER suppress, downgrade, or mutate Tier 1 findings
    or CHECKER_ERROR records.
    """
    crit = sum(1 for f in agency_findings if f.severity == Severity.CRITICAL)
    warn = sum(1 for f in agency_findings if f.severity == Severity.WARNING)
    t3 = sum(1 for f in agency_findings if f.verification_tier == VerificationTier.TIER3_MISSING_DATA)

    summary_lines = [
        f"- [{f.severity.value} | {f.verification_tier.value}] {f.clause_id}: {f.summary} (Measured: {f.measured_value}, Required: {f.required_threshold})"
        for f in agency_findings[:8]
    ]
    prompt = (
        f"You are the {pack.agency} specialist for {pack.code_name} {pack.edition}. "
        f"Project context: {context.purpose_group_label}, Sprinklered={context.is_sprinklered}, "
        f"GFA={context.gfa_sqm} sqm, Target submission={context.target_submission_date}.\n"
        f"Deterministic findings:\n" + ("\n".join(summary_lines) if summary_lines else "None.") + "\n"
        "In 2 short plain-English sentences (no em dashes or semicolons), summarize the top design fix priority for the architect."
    )

    llm_note, llm_meta = await asyncio.to_thread(
        generate_grounded_with_metadata,
        prompt,
        f"Follow {pack.skill_id} rules strictly. Never invent clauses or dismiss deterministic failures.",
        llm_config,
    )

    if llm_note:
        note = llm_note
    else:
        if not agency_findings:
            note = (
                f"No non-compliances flagged under {pack.code_name} {pack.edition}. "
                f"{len(agency_exemptions)} statutory exemption(s) verified."
            )
        else:
            top = agency_findings[0]
            note = (
                f"{pack.code_name} {pack.edition} flagged {crit} critical and {warn} warning item(s)"
                + (f" ({t3} missing-data item(s))" if t3 else "")
                + f". Highest priority is {top.clause_id}: {top.summary}"
            )

    engine_tag = (
        f"{llm_meta['active_model_label']} ({llm_meta['model_used']})"
        if llm_meta.get("mode") != "deterministic_offline"
        else f"Deterministic offline (selected {llm_meta['active_model_label']})"
    )
    ev = TraceEvent(
        timestamp=_now_iso(),
        stage="AGENCY_SUBAGENT",
        agent=f"{pack.agency} Specialist ({pack.skill_id})",
        status="warning" if crit > 0 else "done",
        message=(
            f"Reviewed {len(agency_findings)} finding(s) and {len(agency_exemptions)} exemption(s) "
            f"for {pack.code_name} via {engine_tag}."
        ),
        details={
            "active_model_label": llm_meta["active_model_label"],
            "model_id": llm_meta["model_id"],
            "model_used": llm_meta["model_used"],
            "provider": llm_meta["provider"],
            "mode": llm_meta["mode"],
        },
    )
    return pack.skill_id, note, ev, llm_meta


async def run_compliance_orchestration(
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    registry: SkillRegistry,
    emit_trace: Optional[TraceEmitter] = None,
    extra_checkers: Optional[List[Tuple[str, Callable[..., Dict[str, Any]], LoadedSkillPack]]] = None,
    injected_agent_findings: Optional[List[ComplianceFinding]] = None,
    llm_config: Optional[LLMConfig] = None,
) -> ComplianceRunResult:
    """Execute the full 5-stage Neuro-Symbolic Compliance Pipeline."""
    run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}"
    traces: List[TraceEvent] = []
    selection = resolve_llm_selection(llm_config)

    async def log_trace(ev: TraceEvent) -> None:
        traces.append(ev)
        if emit_trace is not None:
            try:
                await emit_trace(ev)
            except Exception:
                pass

    skill_packs = registry.get_skills(context.active_skills)
    skill_versions = {p.skill_id: p.version for p in skill_packs}

    # 1. Context Intake & Amendment Batch Triage
    amendment_alerts: List[AmendmentAlert] = []
    for pack in skill_packs:
        amendment_alerts.extend(pack.evaluate_amendment_alerts(context.target_submission_date))

    corenet_mandatory = context.gfa_sqm >= 5000.0
    context.corenet_x_mandatory = corenet_mandatory

    grace_count = sum(1 for a in amendment_alerts if a.status == "GRACE_PERIOD")
    await log_trace(
        TraceEvent(
            timestamp=_now_iso(),
            stage="INTAKE",
            agent="Context Intake & Triage Agent",
            status="done",
            message=(
                f"Triaged {cbg.filename} ({cbg.source_precision.value}), {context.purpose_group_label}, "
                f"Sprinklered={context.is_sprinklered}, GFA={context.gfa_sqm:.0f} sqm "
                f"(CORENET X {'Mandatory' if corenet_mandatory else 'Voluntary'}). "
                f"AI engine: {selection['active_model_label']} ({selection['provider']}). "
                f"Detected {grace_count} active amendment grace-period alert(s)."
            ),
            details={
                "skill_versions": skill_versions,
                "grace_alerts": grace_count,
                "active_model_label": selection["active_model_label"],
                "model_id": selection["selected_model"],
                "provider": selection["provider"],
            },
        )
    )

    # 2. Deterministic Rules Runner (Python checkers + buildingSMART IDS 1.0)
    await log_trace(
        TraceEvent(
            timestamp=_now_iso(),
            stage="DETERMINISTIC_RUNNER",
            agent="Deterministic Rules Engine",
            status="running",
            message=f"Executing {sum(len(p.checker_paths) for p in skill_packs)} geometric checkers and IDS 1.0 specs across {len(skill_packs)} pinned Skill Packs.",
        )
    )

    det_res = await asyncio.to_thread(
        run_deterministic_checks,
        cbg,
        context,
        skill_packs,
        run_id,
        extra_checkers,
    )
    findings: List[ComplianceFinding] = list(det_res["findings"])
    exemptions: List[ComplianceFinding] = list(det_res["exemptions"])
    travel_paths: List[Dict[str, Any]] = list(det_res["travel_paths"])
    for tr in det_res["traces"]:
        await log_trace(tr)

    if injected_agent_findings:
        findings.extend(injected_agent_findings)

    # 3. Parallel Agency Sub-Agent Fan-Out
    sub_tasks = [
        _run_agency_specialist(
            pack,
            [f for f in findings if f.skill_id == pack.skill_id],
            [e for e in exemptions if e.skill_id == pack.skill_id],
            context,
            llm_config=llm_config,
        )
        for pack in skill_packs
    ]
    sub_results = await asyncio.gather(*sub_tasks)
    agent_notes: Dict[str, str] = {}
    effective_meta: Dict[str, Any] = {
        "model_id": selection["selected_model"],
        "active_model_label": selection["active_model_label"],
        "provider": selection["provider"],
        "mode": "deterministic_offline",
    }
    for sid, note, ev, meta in sub_results:
        agent_notes[sid] = note
        if meta.get("mode") != "deterministic_offline":
            effective_meta = meta
        await log_trace(ev)

    # 4. Cross-Agency Conflict Synthesizer
    findings, conflict_notes = synthesize_cross_agency_conflicts(findings, cbg)
    if conflict_notes:
        agent_notes["cross_agency_conflicts"] = " ".join(conflict_notes)
    await log_trace(
        TraceEvent(
            timestamp=_now_iso(),
            stage="CONFLICT_SYNTHESIZER",
            agent="Cross-Agency Conflict Synthesizer",
            status="warning" if conflict_notes else "done",
            message=(
                f"Detected {len(conflict_notes)} cross-agency design tension(s) across SCDF and BCA rules."
                if conflict_notes
                else "No conflicting cross-agency requirements detected on shared elements."
            ),
            details={"conflicts": conflict_notes},
        )
    )

    # 5. Non-Dropping Citation Guard
    findings, exemptions, guard_stats = apply_non_dropping_citation_guard(
        findings, exemptions, skill_packs
    )
    await log_trace(
        TraceEvent(
            timestamp=_now_iso(),
            stage="CITATION_GUARD",
            agent="Non-Dropping Citation Guard",
            status="warning" if guard_stats["quarantined"] > 0 else "done",
            message=(
                f"Programmatically hydrated {guard_stats['hydrated']} verbatim statutory quote(s), "
                f"quarantined {guard_stats['quarantined']} unverified citation(s), "
                f"isolated {guard_stats['checker_errors']} checker error(s)."
            ),
            details=guard_stats,
        )
    )

    # Sort findings by severity (CRITICAL -> WARNING -> INFO)
    sev_order = {Severity.CRITICAL: 0, Severity.WARNING: 1, Severity.INFO: 2, Severity.PASS: 3}
    findings.sort(key=lambda x: (sev_order.get(x.severity, 9), x.agency, x.clause_id))

    summary_counts = {
        "total_findings": len(findings),
        "critical": sum(1 for f in findings if f.severity == Severity.CRITICAL),
        "warning": sum(1 for f in findings if f.severity == Severity.WARNING),
        "info": sum(1 for f in findings if f.severity == Severity.INFO),
        "tier1_deterministic": sum(
            1 for f in findings if f.verification_tier == VerificationTier.TIER1_DETERMINISTIC
        ),
        "tier2_confirmed_2d": sum(
            1 for f in findings if f.verification_tier == VerificationTier.TIER2_HUMAN_CONFIRMED_2D
        ),
        "tier2_visual_flag": sum(
            1 for f in findings if f.verification_tier == VerificationTier.TIER2_VISUAL_FLAG
        ),
        "tier3_missing_data": sum(
            1 for f in findings if f.verification_tier == VerificationTier.TIER3_MISSING_DATA
        ),
        "checker_errors": sum(
            1 for f in findings if f.verification_tier == VerificationTier.CHECKER_ERROR
        ),
        "unverified_citations": sum(
            1 for f in findings if f.verification_tier == VerificationTier.UNVERIFIED_CITATION
        ),
        "exemptions": len(exemptions),
        "cross_agency_conflicts": len(conflict_notes),
    }

    await log_trace(
        TraceEvent(
            timestamp=_now_iso(),
            stage="COMPLETE",
            agent="natashAI Orchestrator",
            status="done",
            message=(
                f"Compliance audit complete ({effective_meta['active_model_label']} · {effective_meta['mode']}): "
                f"{summary_counts['critical']} critical, "
                f"{summary_counts['warning']} warning, {summary_counts['exemptions']} verified exemption(s)."
            ),
            details={
                **summary_counts,
                "active_model_label": effective_meta["active_model_label"],
                "model_id": effective_meta["model_id"],
                "provider": effective_meta["provider"],
                "mode": effective_meta["mode"],
            },
        )
    )

    return ComplianceRunResult(
        run_id=run_id,
        project_id=cbg.project_id,
        created_at=_now_iso(),
        status="COMPLETED",
        project_context=context,
        skill_versions=skill_versions,
        amendment_alerts=amendment_alerts,
        findings=findings,
        exemptions=exemptions,
        trace=traces,
        summary_counts=summary_counts,
        travel_paths=travel_paths,
        agent_notes=agent_notes,
        active_model_id=effective_meta["model_id"],
        active_model_label=effective_meta["active_model_label"],
        active_provider=effective_meta["provider"],
        llm_mode=effective_meta["mode"],
    )


def answer_remediation_chat(
    run_result: ComplianceRunResult,
    cbg: CanonicalBuildingGraph,
    user_message: str,
    selected_finding_id: Optional[str] = None,
    registry: Optional[SkillRegistry] = None,
    remediation_proposal: Optional[Any] = None,
    llm_config: Optional[LLMConfig] = None,
) -> Dict[str, Any]:
    """Answer interactive remediation and What-If questions grounded in active run results."""
    focused = next(
        (f for f in run_result.findings if f.finding_id == selected_finding_id),
        None,
    )
    selection = resolve_llm_selection(llm_config)

    # If a concrete remediation proposal was generated, craft a concise grounded intro
    if remediation_proposal is not None and getattr(remediation_proposal, "operations", None):
        ops = remediation_proposal.operations
        cited = list(
            dict.fromkeys(
                cid.strip()
                for op in ops
                for cid in str(op.clause_id).split(",")
                if cid.strip()
            )
        )
        op_lines = "\n".join(
            f"- {op.target_name} ({op.clause_id}): {op.before_value} -> {op.after_value}"
            for op in ops[:8]
        )
        extra_note = f"\n- Plus {len(ops) - 8} more edit(s) in the diff card below." if len(ops) > 8 else ""
        reply = (
            f"Prepared {len(ops)} {remediation_proposal.file_format.upper()} remediation edit(s) "
            f"covering roughly {remediation_proposal.estimated_findings_resolved} open finding(s):\n"
            f"{op_lines}{extra_note}\n"
            "Review the diff card below, toggle any edits you want to keep, and click Apply & re-audit."
        )
        return {
            "reply": reply,
            "cited_clauses": cited,
            "mode": "remediation_proposal",
            "model_used": "deterministic",
            "provider_used": "deterministic",
            "selected_model": selection["selected_model"],
            "active_model_label": selection["active_model_label"],
            "remediation_proposal": remediation_proposal.model_dump(),
        }

    # Build strict grounded context
    finding_context = "\n".join(
        f"- {f.finding_id} | {f.agency} {f.clause_id} [{f.severity.value}, {f.verification_tier.value}]: "
        f"{f.summary} | Measured: {f.measured_value} | Required: {f.required_threshold} | "
        f"Fixes: {', '.join(f.suggested_fixes)}"
        for f in run_result.findings[:12]
    )
    exemption_context = "\n".join(
        f"- {e.clause_id}: {e.summary} ({e.exemption_reason})"
        for e in run_result.exemptions[:6]
    )

    prompt = (
        f"Active project: {cbg.building_name} ({cbg.filename}, {cbg.source_precision.value})\n"
        f"Context: {run_result.project_context.purpose_group_label}, "
        f"Sprinklered={run_result.project_context.is_sprinklered}, "
        f"GFA={run_result.project_context.gfa_sqm} sqm, "
        f"Submission Date={run_result.project_context.target_submission_date}\n"
        f"Selected finding: {focused.finding_id + ' ' + focused.clause_id + ' - ' + focused.summary if focused else 'None'}\n"
        f"Findings:\n{finding_context or 'None'}\n"
        f"Verified Exemptions:\n{exemption_context or 'None'}\n"
        f"Cross-Agency Conflicts: {run_result.agent_notes.get('cross_agency_conflicts', 'None')}\n\n"
        f"Architect question: {user_message}\n"
        "Answer clearly in plain, practical Singapore architectural engineering English using bullet points where helpful. "
        "Cite exact clause IDs from the findings above. Never invent thresholds or use em dashes or semicolons."
    )

    llm_reply, llm_meta = generate_grounded_with_metadata(
        prompt,
        "You are natashAI, a Singapore building compliance assistant for QPs and architects. Stay strictly grounded in the run findings.",
        llm_config=llm_config,
    )

    cited_ids = [f.clause_id for f in ([focused] if focused else run_result.findings[:4])]
    if llm_reply:
        return {
            "reply": llm_reply,
            "cited_clauses": list(dict.fromkeys(cited_ids)),
            "mode": llm_meta["mode"],
            "model_used": llm_meta["model_used"],
            "provider_used": llm_meta["provider_used"],
            "selected_model": llm_meta["selected_model"],
            "active_model_label": llm_meta["active_model_label"],
        }

    offline_fields = {
        "mode": "deterministic_offline",
        "model_used": "deterministic",
        "provider_used": "deterministic",
        "selected_model": llm_meta["selected_model"],
        "active_model_label": llm_meta["active_model_label"],
    }

    # Deterministic grounded fallback for offline / zero-credential reliability
    low = user_message.lower()
    if "sprinkler" in low:
        scdf_pack = registry.get_skill("scdf_fire_code_2023") if registry else None
        pg = run_result.project_context.purpose_group
        row = (
            scdf_pack.tables["table_2_2a_travel"]["purpose_groups"].get(pg)
            if scdf_pack and "table_2_2a_travel" in scdf_pack.tables
            else None
        )
        travel_findings = [f for f in run_result.findings if f.clause_id.startswith("FC2023-CL-2.2.6")]
        if row:
            reply = (
                f"Under SCDF Fire Code 2023 Table 2.2A for {row['label']}, adding full automatic sprinklers raises the limits:\n"
                f"- One-way dead-end travel increases from {row['one_way_unsprinklered_m']} m to {row['one_way_sprinklered_m']} m.\n"
                f"- Two-way travel increases from {row['two_way_unsprinklered_m']} m to {row['two_way_sprinklered_m']} m.\n"
                f"- You currently have {len(travel_findings)} travel-distance finding(s). Toggle Sprinklered on in the left Project Context panel and re-run to verify exact resolution."
            )
        else:
            reply = "Enabling automatic sprinklers raises Table 2.2A one-way and two-way travel limits. Toggle Sprinklered in Project Context and re-run the check."
        return {"reply": reply, "cited_clauses": ["FC2023-CL-2.2.6"], **offline_fields}

    if "conflict" in low or "fire door" in low or "closer" in low or "30 n" in low:
        conflict_note = run_result.agent_notes.get("cross_agency_conflicts")
        if conflict_note:
            reply = (
                "Detected cross-agency design tension in this run:\n"
                f"- {conflict_note}\n"
                "- Practical architectural fix: fit an SCDF-approved electromagnetic hold-open device wired to the fire alarm panel (keeps the door effortless in normal use while auto-releasing on alarm), or use a low-opening-force delayed-action closer verified <= 30 N."
            )
        else:
            reply = "No cross-agency SCDF vs BCA conflicts were flagged on shared elements in this run."
        return {
            "reply": reply,
            "cited_clauses": ["FC2023-CL-2.3.9", "BCA-ACC2025-4.4.3"],
            **offline_fields,
        }

    if focused:
        fixes_txt = "\n".join(f"- {fx}" for fx in focused.suggested_fixes)
        reply = (
            f"Finding {focused.clause_id} ({focused.agency}, {focused.verification_tier.value}):\n"
            f"- Issue: {focused.summary}\n"
            f"- Measured vs Required: {focused.measured_value} vs {focused.required_threshold}\n"
            f"- Code edition: {focused.code_edition}\n"
            f"Recommended fixes:\n{fixes_txt}"
        )
        return {"reply": reply, "cited_clauses": [focused.clause_id], **offline_fields}

    if not run_result.findings:
        reply = (
            f"This run on {cbg.filename} recorded 0 open findings and {len(run_result.exemptions)} verified statutory exemption(s). "
            "Check any amendment batch grace-period notices in the timeline before final CORENET X submission."
        )
        return {"reply": reply, "cited_clauses": [], **offline_fields}

    top_items = "\n".join(
        f"- [{f.severity.value}] {f.clause_id}: {f.summary} (Measured {f.measured_value}, required {f.required_threshold})"
        for f in run_result.findings[:5]
    )
    reply = (
        f"Summary of priority fixes for {cbg.building_name} ({len(run_result.findings)} total finding(s)):\n"
        f"{top_items}\n"
        "Click any finding card to zoom the 2D/3D canvas to the element and ask a targeted What-If question."
    )
    return {
        "reply": reply,
        "cited_clauses": [f.clause_id for f in run_result.findings[:5]],
        **offline_fields,
    }
