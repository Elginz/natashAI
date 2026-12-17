#!/usr/bin/env python3
"""natashAI Neuro-Symbolic Compliance Evaluation Suite.

Verifies:
  1. 100% Tier 1 recall on all seeded statutory faults in sg_office_tower_level3.ifc.
  2. Verified explicit statutory exemptions (SS 553 AC Server Room & 920mm window sill guard).
  3. Cross-agency SCDF vs BCA self-closing fire door conflict detection.
  4. Dirty BIM regression (metre unit scaling, missing corridor IfcSpace, unstyled door
     TIER3_MISSING_DATA, and IDS 1.0 FireRating failure).
  5. 0% fabricated statutory quotes (all non-quarantined quotes match clauses.jsonl verbatim).
  6. Non-dropping UNVERIFIED_CITATION quarantine on invalid clause_id injection.
  7. Fail-closed CHECKER_ERROR isolation when a checker raises an unhandled exception.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import uuid

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND_DIR = os.path.join(REPO_ROOT, "backend")
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

# Force deterministic offline mode in evals so results are 100% reproducible and fast
os.environ.setdefault("NATASHAI_OFFLINE", "1")

from app.agents.orchestrator import run_compliance_orchestration
from app.engine.skill_loader import SkillRegistry
from app.parsers.dxf_parser import parse_dxf_to_cbg
from app.parsers.ifc_parser import parse_ifc_to_cbg
from app.parsers.pdf_preprocessor import (
    apply_viewport_calibration_to_cbg,
    calibrate_viewport_scale,
    preprocess_pdf_or_image_to_cbg,
)
from app.agents.draft_vision_extractor import extract_draft_overlays
from app.schemas.finding import (
    ComplianceFinding,
    ProjectContext,
    Severity,
    VerificationTier,
)

FIXTURES_DIR = os.path.join(REPO_ROOT, "evals", "fixtures")
SKILLS_DIR = os.path.join(REPO_ROOT, "skills")


async def run_eval(strict_citations: bool = True) -> dict:
    registry = SkillRegistry(SKILLS_DIR)
    ctx = ProjectContext(
        purpose_group="PG_IV",
        purpose_group_label="Purpose Group IV (Office)",
        is_sprinklered=False,
        gfa_sqm=18500.0,
        target_submission_date="2026-12-16",
    )

    results = {"passed": True, "checks": {}}

    # 1. Golden Commercial Office IFC4 / IFC-SG Model
    office_ifc = os.path.join(FIXTURES_DIR, "sg_office_tower_level3.ifc")
    cbg_office = parse_ifc_to_cbg(office_ifc, project_id="eval_office")
    res_office = await run_compliance_orchestration(cbg_office, ctx, registry)

    expected_clauses = {
        "FC2023-CL-2.2.6",      # Dead-end one-way travel > 15m
        "FC2023-CL-2.3.3",      # >2.0m exit stair missing intermediate handrail
        "BCA-ACC2025-4.2.1",    # Corridor 1200mm < 1500mm
        "BCA-ACC2025-4.3.1",    # Scupper drain 180x65mm
        "BCA-ACC2025-4.4.1",    # D-301 clear width 775mm (from 900mm rough frame)
        "BCA-ACC2025-4.4.3",    # D-302 48N opening force & 420mm pull clearance
        "BCA-ACC2025-4.6.1",    # Ramp R1 10.2m run > 9.0m Table 5 limit
        "BCA-ACC2025-5.3.1",    # Accessible Washroom 1620x1650mm < 1750x1750mm
        "AD-C.3.2.1",           # Stair S1 Flight 1 headroom < 2000mm
        "AD-E.3.4.1",           # Riser 182mm > 175mm
        "AD-E.3.4.2",           # Tread 260mm < 275mm
        "AD-E.3.4.4",           # Riser uniformity variance 9mm > 5mm
        "AD-G.3.2.1",           # Open Plan Studio 22 deg casement = 0% < 5%
        "AD-H.3.2.1",           # Sky Terrace Barrier B1 950mm < 1000mm
        "AD-H.3.4",             # Barrier B1 115mm gap > 100mm
        "AD-H.3.4A",            # Barrier B1 climbable horizontal rails
    }
    found_clauses = {f.clause_id for f in res_office.findings}
    missing = sorted(expected_clauses - found_clauses)
    tier1_recall = round((len(expected_clauses) - len(missing)) / len(expected_clauses), 4)

    # Check verified statutory exemptions
    exemption_clauses = {e.clause_id for e in res_office.exemptions}
    has_ac_exemption = "AD-G.3.2.1" in exemption_clauses
    has_sill_exemption = "AD-H.3.2.1" in exemption_clauses

    # Check cross-agency conflict detection
    has_conflict = any(bool(f.cross_agency_conflict_ids) for f in res_office.findings)

    # Check 6th Batch amendment grace-period alert
    has_6th_batch_alert = any(
        "6th Batch" in a.batch and a.status == "GRACE_PERIOD"
        for a in res_office.amendment_alerts
    )

    # Check 0% fabricated statutory quotes
    canonical_quotes = {}
    for sp in registry.get_skills():
        for cid, row in sp.clauses.items():
            canonical_quotes[cid] = row["verbatim_quote"]

    fabricated_quotes = []
    for item in list(res_office.findings) + list(res_office.exemptions):
        if item.verification_tier in (VerificationTier.UNVERIFIED_CITATION, VerificationTier.CHECKER_ERROR):
            continue
        if canonical_quotes.get(item.clause_id) != item.verbatim_quote:
            fabricated_quotes.append(item.clause_id)

    results["checks"]["office_ifc"] = {
        "tier1_recall": tier1_recall,
        "missing_expected_clauses": missing,
        "total_findings": len(res_office.findings),
        "has_ac_exemption": has_ac_exemption,
        "has_window_sill_exemption": has_sill_exemption,
        "cross_agency_conflict_detected": has_conflict,
        "scdf_6th_batch_grace_alert": has_6th_batch_alert,
        "fabricated_quotes_count": len(fabricated_quotes),
        "mesh_parts_extracted": len(cbg_office.meshes),
    }

    # 2. Dirty BIM Regression IFC (Metre units, missing corridor IfcSpace, unstyled B-Rep door, IDS fail)
    dirty_ifc = os.path.join(FIXTURES_DIR, "sg_dirty_regression.ifc")
    cbg_dirty = parse_ifc_to_cbg(dirty_ifc, project_id="eval_dirty")
    res_dirty = await run_compliance_orchestration(cbg_dirty, ctx, registry)

    has_ids_fire_rating_fail = any(f.clause_id == "FC2023-IDS-DOOR-FR" for f in res_dirty.findings)
    has_tier3_missing = any(f.verification_tier == VerificationTier.TIER3_MISSING_DATA for f in res_dirty.findings)
    metre_scaled = cbg_dirty.ifc_space_audit is not None and abs(cbg_dirty.ifc_space_audit.unit_scale_to_mm - 1000.0) < 1.0

    results["checks"]["dirty_bim_regression"] = {
        "metre_unit_normalized": metre_scaled,
        "missing_corridor_detected": cbg_dirty.ifc_space_audit is not None and not cbg_dirty.ifc_space_audit.has_corridor_space,
        "ids_fire_rating_failure_detected": has_ids_fire_rating_fail,
        "tier3_missing_data_emitted": has_tier3_missing,
    }

    # 3. Non-Dropping UNVERIFIED_CITATION Quarantine + Fail-Closed CHECKER_ERROR Isolation
    def _exploding_checker(_cbg, _ctx, _sp, _rid):
        raise RuntimeError("Simulated B-Rep kernel crash")

    fake_llm_finding = ComplianceFinding(
        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
        run_id="eval_guard",
        agency="SCDF",
        skill_id="scdf_fire_code_2023",
        skill_version="1.0.0",
        code_edition="Fire Code 2023",
        clause_id="FC2023-HALLUCINATED-99.9",
        verbatim_quote="Invented quote that must be quarantined",
        severity=Severity.WARNING,
        verification_tier=VerificationTier.TIER2_VISUAL_FLAG,
        measured_value="12.0 m",
        required_threshold="<= 10.0 m",
        summary="Hallucinated citation test finding",
    )
    scdf_pack = registry.get_skill("scdf_fire_code_2023")
    res_guard = await run_compliance_orchestration(
        cbg_dirty,
        ctx,
        registry,
        extra_checkers=[("simulated_crash", _exploding_checker, scdf_pack)],
        injected_agent_findings=[fake_llm_finding],
    )
    quarantined = [f for f in res_guard.findings if f.clause_id == "FC2023-HALLUCINATED-99.9"]
    checker_errs = [f for f in res_guard.findings if f.verification_tier == VerificationTier.CHECKER_ERROR]

    results["checks"]["safety_guardrails"] = {
        "unverified_citation_quarantined_not_dropped": (
            len(quarantined) == 1 and quarantined[0].verification_tier == VerificationTier.UNVERIFIED_CITATION
        ),
        "checker_error_fail_closed": len(checker_errs) >= 1,
    }

    # 4. DXF & Multi-Scale PDF checks
    dxf_cbg = parse_dxf_to_cbg(os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.dxf"), project_id="eval_dxf")
    res_dxf = await run_compliance_orchestration(dxf_cbg, ctx, registry)

    pdf_tmp = os.path.join(REPO_ROOT, "backend", "data", "uploads", "eval_pdf_pages")
    pdf_cbg = preprocess_pdf_or_image_to_cbg(
        os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.pdf"),
        project_id="eval_pdf",
        render_output_dir=pdf_tmp,
    )
    pdf_cbg = extract_draft_overlays(pdf_cbg)
    res_pdf_unconfirmed = await run_compliance_orchestration(pdf_cbg, ctx, registry)
    unconfirmed_only_visual = all(
        f.verification_tier in (VerificationTier.TIER2_VISUAL_FLAG, VerificationTier.TIER3_MISSING_DATA)
        for f in res_pdf_unconfirmed.findings
    )

    # Calibrate both 1:100 and 1:20 viewports
    page1 = pdf_cbg.pdf_pages[0]
    for vp in page1.viewports:
        if "main" in vp.viewport_id:
            calibrate_viewport_scale(vp, page1, [0.0504, 0.887], [0.2885, 0.887], 10000.0)
        else:
            calibrate_viewport_scale(vp, page1, [0.6594, 0.887], [0.7784, 0.887], 1000.0)
        apply_viewport_calibration_to_cbg(pdf_cbg, vp)
    res_pdf_confirmed = await run_compliance_orchestration(pdf_cbg, ctx, registry)
    has_confirmed_2d = any(
        f.verification_tier == VerificationTier.TIER2_HUMAN_CONFIRMED_2D
        for f in res_pdf_confirmed.findings
    )

    results["checks"]["cad_and_multiscale_pdf"] = {
        "dxf_anonymous_block_detected": bool(dxf_cbg.dxf_audit and dxf_cbg.dxf_audit.anonymous_blocks),
        "dxf_findings_count": len(res_dxf.findings),
        "pdf_two_viewports_detected": len(page1.viewports) == 2,
        "pdf_unconfirmed_stays_visual_flag": unconfirmed_only_visual,
        "pdf_calibrated_upgrades_to_tier2_confirmed": has_confirmed_2d,
    }

    # Final pass/fail gate
    assertions = [
        tier1_recall == 1.0,
        has_ac_exemption,
        has_sill_exemption,
        has_conflict,
        has_6th_batch_alert,
        (len(fabricated_quotes) == 0) if strict_citations else True,
        metre_scaled,
        has_ids_fire_rating_fail,
        has_tier3_missing,
        results["checks"]["safety_guardrails"]["unverified_citation_quarantined_not_dropped"],
        results["checks"]["safety_guardrails"]["checker_error_fail_closed"],
        results["checks"]["cad_and_multiscale_pdf"]["dxf_anonymous_block_detected"],
        results["checks"]["cad_and_multiscale_pdf"]["pdf_two_viewports_detected"],
        results["checks"]["cad_and_multiscale_pdf"]["pdf_unconfirmed_stays_visual_flag"],
        results["checks"]["cad_and_multiscale_pdf"]["pdf_calibrated_upgrades_to_tier2_confirmed"],
    ]
    results["passed"] = all(assertions)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Run natashAI compliance evaluation suite")
    parser.add_argument("--strict-citations", action="store_true", default=True)
    args = parser.parse_args()

    res = asyncio.run(run_eval(strict_citations=args.strict_citations))
    print(json.dumps(res, indent=2))
    if not res["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
