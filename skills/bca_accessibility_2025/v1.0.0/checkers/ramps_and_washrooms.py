"""BCA Code on Accessibility 2025 Ramps (Table 5), Kerb Ramps, and Accessible Washrooms Checker."""
from __future__ import annotations

import uuid
from typing import Any, Dict, List

from app.schemas.cbg import CanonicalBuildingGraph, ElementRef, SourcePrecision
from app.schemas.finding import ComplianceFinding, ProjectContext, Severity, VerificationTier


def _tier(precision: SourcePrecision, confirmed: bool) -> VerificationTier:
    if precision == SourcePrecision.BIM_EXACT:
        return VerificationTier.TIER1_DETERMINISTIC
    if precision in (SourcePrecision.CAD_LAYERED, SourcePrecision.PDF_VECTOR_CALIBRATED) and confirmed:
        return VerificationTier.TIER2_HUMAN_CONFIRMED_2D
    return VerificationTier.TIER2_VISUAL_FLAG


def run_check(
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    skill_pack: Any,
    run_id: str,
) -> Dict[str, Any]:
    ramp_tbl = skill_pack.tables["table_5_ramps"]
    door_tbl = skill_pack.tables["door_and_corridor"]

    min_ramp_w = float(ramp_tbl["min_ramp_width_mm"])
    min_landing = float(ramp_tbl["min_landing_length_mm"])
    steepest = float(ramp_tbl["steepest_allowed_ratio"])
    tiers = ramp_tbl["gradient_tiers"]
    kerb_cfg = ramp_tbl["kerb_ramp"]

    min_wc_w = float(door_tbl["accessible_washroom_min_clear_width_mm"])
    min_wc_l = float(door_tbl["accessible_washroom_min_clear_length_mm"])

    edition = skill_pack.active_edition_label(context.target_submission_date)
    tier = _tier(cbg.source_precision, cbg.topology_confirmed)
    findings: List[ComplianceFinding] = []

    for storey in cbg.storeys:
        # 1. Ramps & Kerb Ramps
        for ramp in storey.ramps:
            ref = ElementRef(
                ifc_guid=ramp.ifc_guid,
                element_name=ramp.name,
                element_type="IfcRampFlight",
                storey_name=storey.name,
                bbox_world_mm=ramp.bbox_world_mm,
                point_world_mm=ramp.position_mm,
            )
            if ramp.is_kerb_ramp:
                issues = []
                if ramp.rise_mm is not None and ramp.rise_mm > float(kerb_cfg["max_rise_mm"]):
                    issues.append(f"rise {ramp.rise_mm:.0f} mm > {kerb_cfg['max_rise_mm']:.0f} mm")
                if ramp.gradient_ratio is not None and ramp.gradient_ratio < float(kerb_cfg["steepest_allowed_ratio"]):
                    issues.append(f"gradient 1:{ramp.gradient_ratio:.1f} steeper than 1:{kerb_cfg['steepest_allowed_ratio']:.0f}")
                if ramp.width_mm is not None and ramp.width_mm < float(kerb_cfg["min_width_mm"]):
                    issues.append(f"width {ramp.width_mm:.0f} mm < {kerb_cfg['min_width_mm']:.0f} mm")
                if issues:
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="BCA",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=edition,
                            clause_id="BCA-ACC2025-4.6.4",
                            table_ref="BCA-ACC2025-TABLE-5",
                            severity=Severity.CRITICAL,
                            verification_tier=tier,
                            measured_value=", ".join(issues),
                            required_threshold=f"Rise <= {kerb_cfg['max_rise_mm']:.0f} mm, Gradient <= 1:{kerb_cfg['steepest_allowed_ratio']:.0f}, Width >= {kerb_cfg['min_width_mm']:.0f} mm",
                            element_refs=[ref],
                            summary=f"Kerb ramp {ramp.name} fails BCA Accessibility 2025 Cl. 4.6.4 ({', '.join(issues)}).",
                            suggested_fixes=[
                                "Lengthen kerb ramp run to achieve a gradient of 1:10 or gentler and provide at least 900 mm clear width.",
                            ],
                        )
                    )
                continue

            # Standard Accessible Ramp (Table 5)
            ramp_issues: List[str] = []
            max_allowed_run_mm: float = 9000.0
            if ramp.gradient_ratio is not None:
                if ramp.gradient_ratio < steepest:
                    ramp_issues.append(f"gradient 1:{ramp.gradient_ratio:.1f} steeper than 1:{steepest:.0f}")
                else:
                    matched_tier = next(
                        (
                            t
                            for t in tiers
                            if float(t["min_ratio"]) <= ramp.gradient_ratio < float(t["max_ratio_exclusive"])
                        ),
                        tiers[-1],
                    )
                    max_allowed_run_mm = float(matched_tier["max_horizontal_run_mm"])
                    if ramp.run_length_mm is not None and ramp.run_length_mm > max_allowed_run_mm:
                        ramp_issues.append(
                            f"horizontal run {ramp.run_length_mm/1000.0:.2f} m > {max_allowed_run_mm/1000.0:.1f} m max for 1:{ramp.gradient_ratio:.1f}"
                        )
            if ramp.width_mm is not None and ramp.width_mm < min_ramp_w:
                ramp_issues.append(f"width {ramp.width_mm:.0f} mm < {min_ramp_w:.0f} mm")
            if ramp.top_landing_length_mm is not None and ramp.top_landing_length_mm < min_landing:
                ramp_issues.append(f"top landing {ramp.top_landing_length_mm:.0f} mm < {min_landing:.0f} mm")
            if ramp.bottom_landing_length_mm is not None and ramp.bottom_landing_length_mm < min_landing:
                ramp_issues.append(f"bottom landing {ramp.bottom_landing_length_mm:.0f} mm < {min_landing:.0f} mm")

            if ramp_issues:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-4.6.1",
                        table_ref="BCA-ACC2025-TABLE-5",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=", ".join(ramp_issues),
                        required_threshold=f"Gradient <= 1:{steepest:.0f}, Run <= {max_allowed_run_mm/1000.0:.1f} m, Width >= {min_ramp_w:.0f} mm, Landings >= {min_landing:.0f} mm",
                        element_refs=[ref],
                        summary=f"Ramp {ramp.name} does not comply with BCA Accessibility 2025 Table 5 ({', '.join(ramp_issues)}).",
                        suggested_fixes=[
                            "Flatten the ramp slope to 1:12 or gentler, split long runs with an intermediate >= 1500 mm level landing, and ensure >= 1200 mm clear width.",
                        ],
                    )
                )

        # 2. Accessible Individual Washroom (>= 1750 mm x 1750 mm clear internal box)
        for rm in storey.rooms:
            if not (rm.is_accessible_washroom or rm.room_type == "accessible_washroom"):
                continue
            cx = sum(p[0] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
            cy = sum(p[1] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
            ref = ElementRef(
                ifc_guid=rm.ifc_guid,
                dxf_handle=rm.dxf_handle,
                element_name=rm.name,
                element_type="IfcSpace",
                storey_name=storey.name,
                viewport_id=rm.viewport_id,
                page_num=rm.page_num,
                bbox_norm=rm.bbox_norm,
                point_world_mm=[round(cx, 1), round(cy, 1), storey.elevation_mm],
            )
            if rm.clear_width_mm is None or rm.clear_length_mm is None:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-5.3.1",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.WARNING,
                        verification_tier=VerificationTier.TIER3_MISSING_DATA,
                        measured_value="Missing clear dimensions",
                        required_threshold=f">= {min_wc_w:.0f} mm x {min_wc_l:.0f} mm clear internal box",
                        element_refs=[ref],
                        summary=f"Accessible washroom {rm.name} lacks verified net internal clear dimensions.",
                        suggested_fixes=[
                            "Calibrate the 1:20 washroom detail viewport or model net internal IfcSpace faces.",
                        ],
                    )
                )
            elif rm.clear_width_mm < min_wc_w or rm.clear_length_mm < min_wc_l:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-5.3.1",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{rm.clear_width_mm:.0f} mm x {rm.clear_length_mm:.0f} mm",
                        required_threshold=f">= {min_wc_w:.0f} mm x {min_wc_l:.0f} mm clear internal box",
                        element_refs=[ref],
                        summary=f"Accessible washroom {rm.name} ({rm.clear_width_mm:.0f} x {rm.clear_length_mm:.0f} mm) is smaller than the mandatory 1750 mm x 1750 mm clear internal box.",
                        suggested_fixes=[
                            "Expand internal wall-to-wall dimensions of the accessible washroom to at least 1750 mm x 1750 mm (and verify outward-opening or sliding door swing does not intrude).",
                        ],
                    )
                )

    return {"findings": findings, "exemptions": [], "travel_paths": []}
