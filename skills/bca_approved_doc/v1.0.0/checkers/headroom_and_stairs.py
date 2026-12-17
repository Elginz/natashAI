"""BCA Approved Document Section C (Headroom) and Section E (Staircases) Checker."""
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
    cfg = skill_pack.tables["stairs_and_barriers"]
    min_hr_mm = float(cfg["min_headroom_mm"])
    max_riser_mm = float(cfg["max_riser_height_mm"])
    tread_map = cfg["min_tread_by_category_mm"]
    max_var_mm = float(cfg["max_step_uniformity_variance_mm"])

    edition = skill_pack.active_edition_label(context.target_submission_date)
    tier = _tier(cbg.source_precision, cbg.topology_confirmed)
    findings: List[ComplianceFinding] = []

    for storey in cbg.storeys:
        # 1. Room headroom check (Section C)
        for rm in storey.rooms:
            if rm.height_mm is not None and rm.height_mm < min_hr_mm:
                cx = sum(p[0] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
                cy = sum(p[1] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-C.3.2.1",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{rm.height_mm:.0f} mm",
                        required_threshold=f">= {min_hr_mm:.0f} mm clear headroom",
                        element_refs=[
                            ElementRef(
                                ifc_guid=rm.ifc_guid,
                                element_name=rm.name,
                                element_type="IfcSpace",
                                storey_name=storey.name,
                                point_world_mm=[round(cx, 1), round(cy, 1), storey.elevation_mm],
                            )
                        ],
                        summary=f"Space {rm.name} has clear headroom of {rm.height_mm:.0f} mm, below the BCA Approved Document minimum of 2000 mm.",
                        suggested_fixes=[
                            "Raise ceiling soffit or reroute overhead M&E ductwork to maintain at least 2000 mm clear headroom.",
                        ],
                    )
                )

        # 2. Child IfcStairFlight checks (Headroom, Riser, Tread, Tapered Tread, Uniformity)
        for sf in storey.stair_flights:
            ref = ElementRef(
                ifc_guid=sf.ifc_guid,
                element_name=sf.name,
                element_type="IfcStairFlight",
                storey_name=storey.name,
                bbox_world_mm=sf.bbox_world_mm,
                point_world_mm=sf.position_mm,
            )

            # C.3.2.1 Stair pitch-line headroom
            if sf.headroom_mm is None:
                if cbg.source_precision != SourcePrecision.BIM_EXACT:
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="BCA",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=edition,
                            clause_id="AD-C.3.2.1",
                            table_ref="BCA-AD-CEGH",
                            severity=Severity.INFO,
                            verification_tier=VerificationTier.TIER3_MISSING_DATA,
                            measured_value="Not verifiable from 2D floorplan",
                            required_threshold=f">= {min_hr_mm:.0f} mm pitch-line headroom",
                            element_refs=[ref],
                            summary=f"Staircase {sf.name} pitch-line headroom cannot be verified deterministically from a 2D plan without a calibrated section or 3D IFC model.",
                            suggested_fixes=[
                                "Upload the 3D IFC4 model or attach a calibrated stair section view to verify >= 2000 mm headroom.",
                            ],
                        )
                    )
            elif sf.headroom_mm < min_hr_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-C.3.2.1",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{sf.headroom_mm:.0f} mm ({sf.headroom_method})",
                        required_threshold=f">= {min_hr_mm:.0f} mm vertical pitch-line headroom",
                        element_refs=[ref],
                        summary=f"Stair flight {sf.name} has only {sf.headroom_mm:.0f} mm vertical pitch-line headroom below the overhead slab/soffit (short by {min_hr_mm - sf.headroom_mm:.0f} mm).",
                        suggested_fixes=[
                            f"Trim back the overhead slab opening or beam soffit above {sf.name} to achieve at least 2000 mm vertical clearance from the stair nosing pitch line.",
                            "Adjust landing elevation or shift the stair start position to increase headroom.",
                        ],
                    )
                )

            # E.3.4.1 Riser height <= 175mm
            if sf.riser_height_mm is not None and sf.riser_height_mm > max_riser_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-E.3.4.1",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{sf.riser_height_mm:.1f} mm",
                        required_threshold=f"<= {max_riser_mm:.0f} mm max riser",
                        element_refs=[ref],
                        summary=f"Stair flight {sf.name} riser height ({sf.riser_height_mm:.1f} mm) exceeds the 175 mm maximum limit.",
                        suggested_fixes=[
                            "Add one or more risers to the flight so each step riser is <= 175 mm.",
                        ],
                    )
                )

            # E.3.4.2 Tread length by category
            min_tread = float(tread_map.get(sf.stair_category, tread_map["general"]))
            if sf.tread_length_mm is not None and sf.tread_length_mm < min_tread:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-E.3.4.2",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{sf.tread_length_mm:.1f} mm",
                        required_threshold=f">= {min_tread:.0f} mm ({sf.stair_category} staircase)",
                        element_refs=[ref],
                        summary=f"Stair flight {sf.name} tread depth ({sf.tread_length_mm:.1f} mm) is narrower than the {min_tread:.0f} mm minimum for {sf.stair_category} staircases.",
                        suggested_fixes=[
                            f"Increase stair going to at least {min_tread:.0f} mm per tread.",
                        ],
                    )
                )

            # E.3.4.3 Tapered / winder tread measured at 500mm from narrower end
            if sf.is_tapered and sf.tapered_tread_at_500mm is not None and sf.tapered_tread_at_500mm < min_tread:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-E.3.4.3",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{sf.tapered_tread_at_500mm:.1f} mm at 500 mm from narrow end",
                        required_threshold=f">= {min_tread:.0f} mm at 500 mm offset",
                        element_refs=[ref],
                        summary=f"Tapered stair flight {sf.name} measures {sf.tapered_tread_at_500mm:.1f} mm at 500 mm from the narrower end, below the {min_tread:.0f} mm minimum.",
                        suggested_fixes=[
                            "Widen inner radius or replace winder steps with a flat quarter/half landing.",
                        ],
                    )
                )

            # E.3.4.4 Riser and tread uniformity <= 5 mm variance
            if len(sf.riser_heights_mm) >= 2:
                max_diff = max(
                    abs(sf.riser_heights_mm[i + 1] - sf.riser_heights_mm[i])
                    for i in range(len(sf.riser_heights_mm) - 1)
                )
                spread = max(sf.riser_heights_mm) - min(sf.riser_heights_mm)
                variance = max(max_diff, spread)
                if variance > max_var_mm:
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="BCA",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=edition,
                            clause_id="AD-E.3.4.4",
                            table_ref="BCA-AD-CEGH",
                            severity=Severity.CRITICAL,
                            verification_tier=tier,
                            measured_value=f"{variance:.1f} mm riser variance ({min(sf.riser_heights_mm):.0f}-{max(sf.riser_heights_mm):.0f} mm)",
                            required_threshold=f"<= {max_var_mm:.0f} mm uniformity variance",
                            element_refs=[ref],
                            summary=f"Stair flight {sf.name} has non-uniform riser heights varying by {variance:.1f} mm, exceeding the 5 mm trip-hazard limit.",
                            suggested_fixes=[
                                "Re-divide floor-to-floor height evenly across all risers so step-to-step variance is <= 5 mm.",
                            ],
                        )
                    )

    return {"findings": findings, "exemptions": [], "travel_paths": []}
