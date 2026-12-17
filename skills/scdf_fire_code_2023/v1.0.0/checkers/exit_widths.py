"""SCDF Fire Code 2023 Exit Widths Checker (Cl. 2.2.11, Cl. 2.3.3, Cl. 2.3.9).

Checks exit door 90-degree clear width (never trusts raw OverallWidth), escape
corridor clear width, exit staircase width, and the >2000mm intermediate handrail rule.
"""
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
    table = skill_pack.tables["table_2_2a_travel"]
    pg_row = table["purpose_groups"].get(context.purpose_group, table["purpose_groups"]["PG_IV"])
    min_door_mm = float(pg_row["min_exit_door_clear_width_mm"])
    min_corr_mm = float(pg_row["min_corridor_width_mm"])
    min_stair_mm = float(pg_row["min_exit_stair_width_mm"])
    inter_hr_trigger_mm = float(table.get("intermediate_handrail_trigger_mm", 2000.0))

    edition = skill_pack.active_edition_label(context.target_submission_date)
    tier = _tier(cbg.source_precision, cbg.topology_confirmed)

    findings: List[ComplianceFinding] = []
    exemptions: List[ComplianceFinding] = []

    for storey in cbg.storeys:
        # 1. Exit Doors clear width
        for door in storey.doors:
            if not (door.is_exit_door or door.fire_rating):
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
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="FC2023-CL-2.3.9",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.WARNING,
                        verification_tier=VerificationTier.TIER3_MISSING_DATA,
                        measured_value=f"Unverified (Nominal OverallWidth: {door.overall_width_mm or 'N/A'} mm)",
                        required_threshold=f">= {min_door_mm:.0f} mm clear width at 90 degrees",
                        element_refs=[ref],
                        summary=f"Exit door {door.name} lacks SGPset clear width and lining/panel properties; raw OverallWidth cannot be accepted as legal clear opening.",
                        suggested_fixes=[
                            "Populate SGPset_DoorCommon.ClearOpeningWidth or attach IfcDoorLiningProperties and IfcDoorPanelProperties in BIM.",
                            "Confirm clear opening at 90 degrees is at least 850 mm on the door schedule.",
                        ],
                    )
                )
            elif door.clear_width_mm < min_door_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="FC2023-CL-2.3.9",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{door.clear_width_mm:.0f} mm ({door.clear_width_method})",
                        required_threshold=f">= {min_door_mm:.0f} mm clear width at 90 degrees",
                        element_refs=[ref],
                        summary=f"Exit door {door.name} provides only {door.clear_width_mm:.0f} mm clear opening at 90 degrees (short by {min_door_mm - door.clear_width_mm:.0f} mm).",
                        suggested_fixes=[
                            f"Increase structural leaf/frame size so 90-degree clear width reaches at least {min_door_mm:.0f} mm (typically >= 950 mm structural opening for a single leaf).",
                            "Use offset hinges or thinner frame stops if wall opening cannot be widened.",
                        ],
                    )
                )

        # 2. Escape Corridors clear width
        for rm in storey.rooms:
            if rm.room_type != "corridor" or rm.clear_width_mm is None:
                continue
            if rm.clear_width_mm < min_corr_mm:
                cx = sum(p[0] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
                cy = sum(p[1] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="FC2023-CL-2.2.11",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{rm.clear_width_mm:.0f} mm",
                        required_threshold=f">= {min_corr_mm:.0f} mm ({pg_row['label']})",
                        element_refs=[
                            ElementRef(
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
                        ],
                        summary=f"Escape corridor {rm.name} is {rm.clear_width_mm:.0f} mm wide, below the SCDF minimum clear width of {min_corr_mm:.0f} mm.",
                        suggested_fixes=[
                            f"Widen {rm.name} to at least {min_corr_mm:.0f} mm (or 1500 mm / 1800 mm to satisfy BCA Accessibility 2025 wheelchair passing).",
                            "Ensure no door leaf swings or structural columns encroach into the clear corridor width.",
                        ],
                    )
                )

        # 3. Exit Staircases width & >2.0m intermediate handrail rule
        for sf in storey.stair_flights:
            if not sf.is_exit_stair or sf.width_mm is None:
                continue
            ref = ElementRef(
                ifc_guid=sf.ifc_guid,
                element_name=sf.name,
                element_type="IfcStairFlight",
                storey_name=storey.name,
                bbox_world_mm=sf.bbox_world_mm,
                point_world_mm=sf.position_mm,
            )
            if sf.width_mm < min_stair_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="FC2023-CL-2.3.3",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{sf.width_mm:.0f} mm",
                        required_threshold=f">= {min_stair_mm:.0f} mm clear exit staircase width",
                        element_refs=[ref],
                        summary=f"Exit staircase flight {sf.name} has clear width {sf.width_mm:.0f} mm, below the {min_stair_mm:.0f} mm minimum.",
                        suggested_fixes=[
                            f"Widen staircase flight {sf.name} to at least {min_stair_mm:.0f} mm clear between handrails/walls.",
                        ],
                    )
                )
            elif sf.width_mm > inter_hr_trigger_mm and not sf.has_intermediate_handrail:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="FC2023-CL-2.3.3",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.WARNING,
                        verification_tier=tier,
                        measured_value=f"{sf.width_mm:.0f} mm width without intermediate handrail",
                        required_threshold=f"Intermediate handrail required when width > {inter_hr_trigger_mm:.0f} mm",
                        element_refs=[ref],
                        summary=f"Exit staircase {sf.name} exceeds {inter_hr_trigger_mm:.0f} mm width ({sf.width_mm:.0f} mm) without an intermediate handrail.",
                        suggested_fixes=[
                            "Install a continuous central intermediate handrail dividing the stair into sections between 1000 mm and 2000 mm wide.",
                        ],
                    )
                )

    return {"findings": findings, "exemptions": exemptions, "travel_paths": []}
