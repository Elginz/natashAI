"""BCA Approved Document Section G (Ventilation) and Section H (Safety from Falling) Checker.

Implements explicit statutory EXEMPT(...) records for:
  - Air-conditioned or mechanically ventilated (SS 553) spaces under Section G
  - 900 mm barrier allowance at window lower edges and fixed-seating galleries under Cl. H.3.2.1
"""
from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List

from app.schemas.cbg import CanonicalBuildingGraph, ElementRef, SourcePrecision, WindowNode
from app.schemas.finding import ComplianceFinding, ProjectContext, Severity, VerificationTier


def _tier(precision: SourcePrecision, confirmed: bool) -> VerificationTier:
    if precision == SourcePrecision.BIM_EXACT:
        return VerificationTier.TIER1_DETERMINISTIC
    if precision in (SourcePrecision.CAD_LAYERED, SourcePrecision.PDF_VECTOR_CALIBRATED) and confirmed:
        return VerificationTier.TIER2_HUMAN_CONFIRMED_2D
    return VerificationTier.TIER2_VISUAL_FLAG


def compute_effective_openable_area_sqm(win: WindowNode, cfg: Dict[str, Any]) -> float:
    """Compute effective openable area in sqm per BCA Approved Document Cl. G.3.2.1."""
    if win.effective_openable_area_sqm is not None:
        return max(0.0, float(win.effective_openable_area_sqm))
    if not win.width_mm or not win.height_mm:
        return 0.0
    gross_sqm = (win.width_mm * win.height_mm) / 1_000_000.0
    wtype = (win.window_type or "casement").lower()
    min_angle = float(cfg.get("min_casement_angle_deg", 30.0))

    if wtype == "fixed":
        return 0.0
    if wtype in ("fixed_louver", "louver", "louvre"):
        return round(gross_sqm * float(cfg.get("fixed_louver_efficiency", 0.5)), 4)
    if wtype == "sliding":
        return round(gross_sqm * float(cfg.get("sliding_window_efficiency", 0.5)), 4)

    # Casement / top-hung: W * H * sin(theta) if theta >= 30 deg, else 0%
    angle = win.opening_angle_deg if win.opening_angle_deg is not None else 45.0
    if angle < min_angle:
        return 0.0
    eff = gross_sqm * math.sin(math.radians(min(angle, 90.0)))
    return round(eff, 4)


def run_check(
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    skill_pack: Any,
    run_id: str,
) -> Dict[str, Any]:
    cfg = skill_pack.tables["stairs_and_barriers"]
    vent_cfg = cfg["natural_ventilation"]
    bar_cfg = cfg["safety_barriers"]

    min_ratio = float(vent_cfg["min_effective_openable_ratio"])
    max_depth_mm = float(vent_cfg["max_room_depth_mm"])

    std_bar_h = float(bar_cfg["standard_min_height_mm"])
    sill_bar_h = float(bar_cfg["window_sill_min_height_mm"])
    gallery_bar_h = float(bar_cfg["fixed_seating_gallery_min_height_mm"])
    stair_bar_h = float(bar_cfg["stair_flight_min_height_mm"])
    max_gap_mm = float(bar_cfg["max_gap_sphere_mm"])
    drop_trigger_mm = float(bar_cfg["drop_height_trigger_mm"])

    edition = skill_pack.active_edition_label(context.target_submission_date)
    tier = _tier(cbg.source_precision, cbg.topology_confirmed)

    findings: List[ComplianceFinding] = []
    exemptions: List[ComplianceFinding] = []

    for storey in cbg.storeys:
        # Map windows by room_id
        windows_by_room: Dict[str, List[WindowNode]] = {}
        for win in storey.windows:
            if win.room_id:
                windows_by_room.setdefault(win.room_id, []).append(win)

        # 1. Section G Natural Ventilation (only on BIM or rooms with window metadata)
        for rm in storey.rooms:
            if rm.room_type in ("corridor", "staircase", "lobby"):
                continue
            cx = sum(p[0] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
            cy = sum(p[1] for p in rm.polygon_mm) / len(rm.polygon_mm) if rm.polygon_mm else 0.0
            ref = ElementRef(
                ifc_guid=rm.ifc_guid,
                dxf_handle=rm.dxf_handle,
                element_name=rm.name,
                element_type="IfcSpace",
                storey_name=storey.name,
                point_world_mm=[round(cx, 1), round(cy, 1), storey.elevation_mm],
            )

            # Explicit statutory exemption for air-conditioned or MV (SS 553) spaces
            if rm.is_air_conditioned or rm.is_mechanically_ventilated:
                mech_label = "air-conditioned" if rm.is_air_conditioned else "mechanically ventilated"
                exemptions.append(
                    ComplianceFinding(
                        finding_id=f"exm_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-G.3.2.1",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.PASS,
                        verification_tier=VerificationTier.EXEMPT,
                        measured_value=f"{mech_label.title()} (SS 553)",
                        required_threshold="Exempt from 5% natural ventilation & 12 m depth limit",
                        element_refs=[ref],
                        summary=f"Space {rm.name} is {mech_label} (SS 553) and is explicitly EXEMPT from Section G natural ventilation requirements.",
                        exemption_reason=f"EXEMPT(SS 553 {mech_label} space, AD-G.3.2.1)",
                    )
                )
                continue

            # Only enforce window ventilation check if BIM model or windows exist in storey
            if cbg.source_precision != SourcePrecision.BIM_EXACT and not storey.windows:
                continue

            rm_wins = windows_by_room.get(rm.id, [])
            if rm.area_sqm and rm.area_sqm > 0 and (rm_wins or rm.room_type in ("office", "meeting_room")):
                eff_area = sum(compute_effective_openable_area_sqm(w, vent_cfg) for w in rm_wins)
                ratio = eff_area / rm.area_sqm
                if ratio < min_ratio:
                    win_refs = [ref] + [
                        ElementRef(
                            ifc_guid=w.ifc_guid,
                            element_name=w.name,
                            element_type="IfcWindow",
                            storey_name=storey.name,
                            bbox_world_mm=w.bbox_world_mm,
                            point_world_mm=w.position_mm,
                        )
                        for w in rm_wins
                    ]
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="BCA",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=edition,
                            clause_id="AD-G.3.2.1",
                            table_ref="BCA-AD-CEGH",
                            severity=Severity.CRITICAL,
                            verification_tier=tier,
                            measured_value=f"{ratio * 100.0:.2f}% ({eff_area:.2f} sqm / {rm.area_sqm:.1f} sqm)",
                            required_threshold=f">= {min_ratio * 100.0:.0f}% effective openable area",
                            element_refs=win_refs,
                            summary=f"Naturally ventilated room {rm.name} has only {ratio * 100.0:.2f}% effective openable window area (minimum 5% required; casement angles < 30 deg count as 0%).",
                            suggested_fixes=[
                                "Increase casement window opening angle to >= 30 degrees (e.g. 45-90 degrees) or enlarge operable window area.",
                                "If the room is served by ACMV complying with SS 553, mark IsAirConditioned or IsMechanicallyVentilated in BIM.",
                            ],
                        )
                    )

            # G.3.2.3 Max 12m depth for naturally ventilated rooms
            if rm.max_depth_mm is not None and rm.max_depth_mm > max_depth_mm and rm.room_type in ("office", "meeting_room", "general"):
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-G.3.2.3",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.WARNING,
                        verification_tier=tier,
                        measured_value=f"{rm.max_depth_mm / 1000.0:.1f} m room depth",
                        required_threshold=f"<= {max_depth_mm / 1000.0:.0f} m from external ventilation opening",
                        element_refs=[ref],
                        summary=f"Naturally ventilated room {rm.name} depth ({rm.max_depth_mm / 1000.0:.1f} m) exceeds the 12.0 m maximum distance from external ventilation openings.",
                        suggested_fixes=[
                            "Provide cross-ventilation openings on the opposite wall or design mechanical ventilation complying with SS 553.",
                        ],
                    )
                )

        # 2. Section H Safety from Falling (Barriers)
        for rail in storey.railings:
            ref = ElementRef(
                ifc_guid=rail.ifc_guid,
                element_name=rail.name,
                element_type="IfcRailing",
                storey_name=storey.name,
                bbox_world_mm=rail.bbox_world_mm,
                point_world_mm=rail.position_mm,
            )
            loc = (rail.location_type or "standard").lower()

            # H.3.2.1 Barrier height with statutory 900mm window sill / fixed-seating gallery allowance
            if rail.height_mm is not None:
                if loc in ("window_sill", "fixed_seating_gallery"):
                    allowed_min = sill_bar_h if loc == "window_sill" else gallery_bar_h
                    if allowed_min <= rail.height_mm < std_bar_h:
                        exemptions.append(
                            ComplianceFinding(
                                finding_id=f"exm_{uuid.uuid4().hex[:8]}",
                                run_id=run_id,
                                agency="BCA",
                                skill_id=skill_pack.skill_id,
                                skill_version=skill_pack.version,
                                code_edition=edition,
                                clause_id="AD-H.3.2.1",
                                table_ref="BCA-AD-CEGH",
                                severity=Severity.PASS,
                                verification_tier=VerificationTier.EXEMPT,
                                measured_value=f"{rail.height_mm:.0f} mm ({loc})",
                                required_threshold=f">= {allowed_min:.0f} mm allowed at {loc} (vs 1000 mm standard)",
                                element_refs=[ref],
                                summary=f"Barrier {rail.name} at {loc} is {rail.height_mm:.0f} mm high, satisfying the BCA Approved Document 900 mm statutory allowance.",
                                exemption_reason=f"EXEMPT(900 mm statutory allowance for {loc}, AD-H.3.2.1)",
                            )
                        )
                    elif rail.height_mm < allowed_min:
                        findings.append(
                            ComplianceFinding(
                                finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                                run_id=run_id,
                                agency="BCA",
                                skill_id=skill_pack.skill_id,
                                skill_version=skill_pack.version,
                                code_edition=edition,
                                clause_id="AD-H.3.2.1",
                                table_ref="BCA-AD-CEGH",
                                severity=Severity.CRITICAL,
                                verification_tier=tier,
                                measured_value=f"{rail.height_mm:.0f} mm",
                                required_threshold=f">= {allowed_min:.0f} mm ({loc})",
                                element_refs=[ref],
                                summary=f"Window sill / gallery barrier {rail.name} height ({rail.height_mm:.0f} mm) falls below the 900 mm minimum.",
                                suggested_fixes=[
                                    "Raise the sill or add a secondary horizontal safety rail to achieve at least 900 mm height.",
                                ],
                            )
                        )
                else:
                    min_h = stair_bar_h if loc == "stair_flight" else std_bar_h
                    if rail.height_mm < min_h:
                        findings.append(
                            ComplianceFinding(
                                finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                                run_id=run_id,
                                agency="BCA",
                                skill_id=skill_pack.skill_id,
                                skill_version=skill_pack.version,
                                code_edition=edition,
                                clause_id="AD-H.3.2.1",
                                table_ref="BCA-AD-CEGH",
                                severity=Severity.CRITICAL,
                                verification_tier=tier,
                                measured_value=f"{rail.height_mm:.0f} mm",
                                required_threshold=f">= {min_h:.0f} mm safety barrier height",
                                element_refs=[ref],
                                summary=f"Safety barrier {rail.name} is {rail.height_mm:.0f} mm high, below the {min_h:.0f} mm statutory minimum.",
                                suggested_fixes=[
                                    f"Raise barrier {rail.name} top rail to at least {min_h:.0f} mm above finished floor level.",
                                ],
                            )
                        )

            # H.3.4 100 mm sphere gap check
            if rail.max_gap_mm is not None and rail.max_gap_mm > max_gap_mm:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-H.3.4",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{rail.max_gap_mm:.0f} mm gap",
                        required_threshold=f"<= {max_gap_mm:.0f} mm sphere test",
                        element_refs=[ref],
                        summary=f"Safety barrier {rail.name} has a {rail.max_gap_mm:.0f} mm opening gap, failing the 100 mm sphere pass-through test.",
                        suggested_fixes=[
                            "Reduce baluster clear spacing or bottom gap to <= 100 mm.",
                        ],
                    )
                )

            # H.3.4A Anti-climbing horizontal rail check
            drop_ok = rail.drop_height_mm is None or rail.drop_height_mm >= drop_trigger_mm
            if rail.has_climbable_horizontal_rails and drop_ok:
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="BCA",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=edition,
                        clause_id="AD-H.3.4A",
                        table_ref="BCA-AD-CEGH",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value="Climbable horizontal rails detected (150-760 mm zone)",
                        required_threshold="Zero climbable footholds between 150 mm and 760 mm",
                        element_refs=[ref],
                        summary=f"Safety barrier {rail.name} includes climbable horizontal rails in the 150-760 mm toe-hold zone.",
                        suggested_fixes=[
                            "Replace horizontal infill rails with vertical balusters (<= 100 mm spacing) or solid laminated safety glass.",
                        ],
                    )
                )

    return {"findings": findings, "exemptions": exemptions, "travel_paths": []}
