"""BCA Code on Accessibility 2025 Doors, Corridors, and Scupper Drains Checker."""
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
    cfg = skill_pack.tables["door_and_corridor"]
    min_door_mm = float(cfg["min_accessible_door_clear_width_mm"])
    min_pull_mm = float(cfg["min_pull_side_latch_clearance_mm"])
    min_push_mm = float(cfg["min_push_side_latch_clearance_mm"])
    max_force_n = float(cfg["max_door_opening_force_n"])
    min_corr_mm = float(cfg["min_corridor_width_mm"])
    rec_corr_mm = float(cfg["recommended_two_wheelchair_corridor_width_mm"])
    max_scup_w = float(cfg["scupper_drain_max_width_mm"])
    max_scup_d = float(cfg["scupper_drain_max_depth_mm"])

    edition = skill_pack.active_edition_label(context.target_submission_date)
    tier = _tier(cbg.source_precision, cbg.topology_confirmed)

    findings: List[ComplianceFinding] = []

    for storey in cbg.storeys:
        # 1. Accessible Doors (clear width, pull/push latch clearance, opening force)
        for door in storey.doors:
            if not door.is_accessible_route:
                continue
            ref = ElementRef(
                ifc_guid=door.ifc_guid,
                dxf_handle=door.dxf_handle,
                element_name=door.name,
                element_type="IfcDoor",
                storey_name=storey.name,
                viewport_id=door.viewport_id,
                page_num=door.page_num,
                bbox_norm=door.bbox_norm,
                bbox_world_mm=door.bbox_world_mm,
                point_world_mm=door.position_mm,
            )

            if door.clear_width_mm is None:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-4.4.1",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.WARNING,
                        verification_tier=VerificationTier.TIER3_MISSING_DATA,
                        measured_value=f"Unverified (OverallWidth: {door.overall_width_mm or 'N/A'} mm)",
                        required_threshold=f">= {min_door_mm:.0f} mm clear width at 90 degrees",
                        element_refs=[ref],
                        summary=f"Accessible door {door.name} has unverified 90-degree clear width (missing lining/panel specs or SGPset clear width).",
                        suggested_fixes=[
                            "Specify IfcDoorLiningProperties and IfcDoorPanelProperties or SGPset_DoorCommon.ClearOpeningWidth >= 850 mm.",
                        ],
                    )
                )
            elif door.clear_width_mm < min_door_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-4.4.1",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{door.clear_width_mm:.0f} mm ({door.clear_width_method})",
                        required_threshold=f">= {min_door_mm:.0f} mm clear width at 90 degrees",
                        element_refs=[ref],
                        summary=f"Door {door.name} clear opening width is {door.clear_width_mm:.0f} mm (rough frame {door.overall_width_mm or 'N/A'} mm), failing the BCA 850 mm accessible clear width.",
                        suggested_fixes=[
                            "Increase nominal door opening to at least 950 mm to achieve >= 850 mm net clear opening at 90 degrees after frame lining and open leaf intrusion.",
                            "Alternatively install swing-clear (offset) hinges to recover roughly 45 mm of clear passage.",
                        ],
                    )
                )

            # Pull/push maneuvering clearance & opening force
            approach_issues: List[str] = []
            if door.pull_side_latch_clearance_mm is not None and door.pull_side_latch_clearance_mm < min_pull_mm:
                approach_issues.append(
                    f"pull-side latch clearance {door.pull_side_latch_clearance_mm:.0f} mm < {min_pull_mm:.0f} mm"
                )
            if door.push_side_latch_clearance_mm is not None and door.push_side_latch_clearance_mm < min_push_mm:
                approach_issues.append(
                    f"push-side latch clearance {door.push_side_latch_clearance_mm:.0f} mm < {min_push_mm:.0f} mm"
                )
            if door.opening_force_n is not None and door.opening_force_n > max_force_n:
                approach_issues.append(
                    f"opening force {door.opening_force_n:.0f} N > {max_force_n:.0f} N"
                )

            if approach_issues:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-4.4.3",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.CRITICAL if (door.opening_force_n or 0) > max_force_n else Severity.WARNING,
                        verification_tier=tier,
                        measured_value="; ".join(approach_issues).replace(";", ","),
                        required_threshold=f"Pull >= {min_pull_mm:.0f} mm, Push >= {min_push_mm:.0f} mm, Force <= {max_force_n:.0f} N",
                        element_refs=[ref],
                        summary=f"Door {door.name} fails BCA Accessibility 2025 approach/operating criteria ({', '.join(approach_issues)}).",
                        suggested_fixes=[
                            "Shift the door opening laterally to achieve >= 600 mm pull-side and >= 300 mm push-side latch clearance.",
                            "For fire-rated self-closing doors exceeding 30 N, install an electromagnetic hold-open device linked to the fire alarm or a power-assisted door operator.",
                        ],
                    )
                )

        # 2. Corridors and Scupper Drains
        for rm in storey.rooms:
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
            if rm.room_type == "corridor" and rm.clear_width_mm is not None:
                if rm.clear_width_mm < min_corr_mm:
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="BCA",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=edition,
                            clause_id="BCA-ACC2025-4.2.1",
                            table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                            severity=Severity.CRITICAL,
                            verification_tier=tier,
                            measured_value=f"{rm.clear_width_mm:.0f} mm",
                            required_threshold=f">= {min_corr_mm:.0f} mm min ({rec_corr_mm:.0f} mm two-wheelchair passing)",
                            element_refs=[ref],
                            summary=f"Corridor {rm.name} clear width ({rm.clear_width_mm:.0f} mm) is narrower than the BCA Accessibility 2025 minimum of {min_corr_mm:.0f} mm.",
                            suggested_fixes=[
                                f"Widen {rm.name} to at least {min_corr_mm:.0f} mm clear (or {rec_corr_mm:.0f} mm along main office circulation routes).",
                            ],
                        )
                    )

            # Scupper drain checks
            scup_issues: List[str] = []
            if rm.scupper_drain_width_mm is not None and rm.scupper_drain_width_mm > max_scup_w:
                scup_issues.append(f"width {rm.scupper_drain_width_mm:.0f} mm > {max_scup_w:.0f} mm")
            if rm.scupper_drain_depth_mm is not None and rm.scupper_drain_depth_mm > max_scup_d:
                scup_issues.append(f"depth {rm.scupper_drain_depth_mm:.0f} mm > {max_scup_d:.0f} mm")
            if rm.scupper_drain_flush_to_wall is False:
                scup_issues.append("not positioned flush against adjacent wall")
            if scup_issues:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="BCA-ACC2025-4.3.1",
                        table_ref="BCA-ACC2025-DOORS-CORRIDORS",
                        severity=Severity.WARNING,
                        verification_tier=tier,
                        measured_value=", ".join(scup_issues),
                        required_threshold=f"<= {max_scup_w:.0f} mm wide, <= {max_scup_d:.0f} mm deep, flush to wall",
                        element_refs=[ref],
                        summary=f"Scupper drain in {rm.name} violates BCA Accessibility 2025 walkway safety limits ({', '.join(scup_issues)}).",
                        suggested_fixes=[
                            "Resize open scupper drain to <= 150 mm wide and <= 50 mm deep flush against the wall, or cover with flush heel-safe gratings.",
                        ],
                    )
                )

    return {"findings": findings, "exemptions": [], "travel_paths": []}
