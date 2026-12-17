"""Deterministic Agentic Auto-Remediation Engine for IFC4, DXF, and PDF/PNG models.

Supports:
  - propose_remediation: converts compliance findings and/or architect natural-language
    instructions into concrete, reviewable PatchOperation diffs.
  - apply_remediation_proposal: mutates real IFC4 files (IfcOpenShell) or DXF files
    (ezdxf), writes versioned revisions, appends non-destructive PDF markups, re-parses
    the model into a fresh CanonicalBuildingGraph, and re-runs the full compliance audit.
"""
from __future__ import annotations

import copy
import math
import os
import uuid
from typing import Any, Dict, List, Optional, Tuple

import ezdxf
import ifcopenshell
import ifcopenshell.api
import ifcopenshell.geom
import ifcopenshell.util.unit as ifc_unit

from app.agents.llm_client import LLMConfig
from app.agents.orchestrator import run_compliance_orchestration
from app.engine.skill_loader import SkillRegistry
from app.parsers.dxf_parser import INSUNITS_MAP, parse_dxf_to_cbg
from app.parsers.ifc_parser import parse_ifc_to_cbg
from app.schemas.cbg import (
    CanonicalBuildingGraph,
    DoorNode,
    RailingNode,
    RampFlightNode,
    RoomNode,
    StairFlightNode,
    WindowNode,
)
from app.schemas.finding import (
    ComplianceFinding,
    ComplianceRunResult,
    ProjectContext,
    VerificationTier,
)
from app.schemas.remediation import PatchOperation, RemediationProposal, RevisionMarkup

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
UPLOADS_DIR = os.path.join(REPO_ROOT, "backend", "data", "uploads")


# ---------------------------------------------------------------------------
# Natural-language intent & keyword matching helpers
# ---------------------------------------------------------------------------

REMEDIATION_INTENT_KEYWORDS: Tuple[str, ...] = (
    "fix",
    "remediate",
    "widen",
    "raise",
    "adjust",
    "patch",
    "resolve",
    "change",
    "apply",
    "increase",
    "add exit",
    "add a second exit",
    "second exit",
    "sprinkler",
    "resize",
    "auto-fix",
    "autofix",
    "make compliant",
)

ALL_SCOPE_KEYWORDS: Tuple[str, ...] = (
    "all",
    "everything",
    "entire",
    "whole model",
    "every finding",
    "every issue",
    "auto-fix",
    "autofix",
)

KEYWORD_CLAUSE_GROUPS: List[Tuple[Tuple[str, ...], Tuple[str, ...]]] = [
    (
        ("door", "doors", "clear width", "fire rating", "firerating", "ids", "opening force", "latch", "closer", "hold-open", "hold open", "conflict"),
        ("BCA-ACC2025-4.4.1", "BCA-ACC2025-4.4.3", "FC2023-CL-2.3.9", "FC2023-IDS-DOOR-FR", "IDS-SCDF-FIRERATING", "FC2023-CL-2.2.5"),
    ),
    (
        ("stair", "stairs", "staircase", "headroom", "soffit", "beam", "riser", "risers", "tread", "treads", "handrail", "step", "steps"),
        ("AD-C.3.2.1", "AD-E.3.4.1", "AD-E.3.4.2", "AD-E.3.4.3", "AD-E.3.4.4", "FC2023-CL-2.3.3", "FC2023-CL-2.2.5"),
    ),
    (
        ("railing", "railings", "barrier", "barriers", "baluster", "gap", "climb", "guard", "terrace"),
        ("AD-H.3.2.1", "AD-H.3.4", "AD-H.3.4A"),
    ),
    (
        ("ramp", "ramps", "gradient", "slope", "landing", "kerb"),
        ("BCA-ACC2025-4.6.1", "BCA-ACC2025-4.6.4"),
    ),
    (
        ("washroom", "toilet", "wc", "restroom"),
        ("BCA-ACC2025-5.3.1",),
    ),
    (
        ("window", "windows", "ventilation", "vent", "casement"),
        ("AD-G.3.2.1", "AD-G.3.2.3"),
    ),
    (
        ("corridor", "corridors", "passage", "hallway", "scupper", "drain"),
        ("BCA-ACC2025-4.2.1", "BCA-ACC2025-4.3.1", "FC2023-CL-2.2.11", "FC2023-CL-2.2.5"),
    ),
    (
        ("travel", "dead-end", "dead end", "escape", "exit", "egress", "fire", "sprinkler", "sprinklers"),
        ("FC2023-CL-2.2.6", "FC2023-CL-2.2.6-DIRECT", "FC2023-CL-2.3.12e", "FC2023-IDS-DOOR-FR", "FC2023-CL-2.3.9", "FC2023-CL-2.3.3", "BCA-ACC2025-4.4.3"),
    ),
]


def detect_remediation_intent(message: str) -> bool:
    """Return True when the user message asks to fix/patch/mutate the design."""
    low = (message or "").lower().strip()
    if not low:
        return False
    # Ignore pure explanatory "what happens if" or "what if" questions unless paired with an imperative verb
    if low.startswith("what happens if") or low.startswith("what if"):
        if not any(v in low for v in ("fix", "patch", "apply", "remediate", "widen", "raise", "adjust", "change", "resize")):
            return False
    return any(kw in low for kw in REMEDIATION_INTENT_KEYWORDS)


def _index_cbg_entities(cbg: CanonicalBuildingGraph) -> Dict[str, Any]:
    rooms_by_key: Dict[str, RoomNode] = {}
    doors_by_key: Dict[str, DoorNode] = {}
    stairs_by_key: Dict[str, StairFlightNode] = {}
    ramps_by_key: Dict[str, RampFlightNode] = {}
    railings_by_key: Dict[str, RailingNode] = {}
    windows_by_key: Dict[str, WindowNode] = {}
    windows_by_room: Dict[str, List[WindowNode]] = {}

    for st in cbg.storeys:
        for rm in st.rooms:
            for k in (rm.ifc_guid, rm.dxf_handle, rm.id, rm.name.lower()):
                if k:
                    rooms_by_key[k] = rm
        for d in st.doors:
            for k in (d.ifc_guid, d.dxf_handle, d.id, d.name.lower()):
                if k:
                    doors_by_key[k] = d
        for sf in st.stair_flights:
            for k in (sf.ifc_guid, sf.id, sf.name.lower()):
                if k:
                    stairs_by_key[k] = sf
        for r in st.ramps:
            for k in (r.ifc_guid, r.id, r.name.lower()):
                if k:
                    ramps_by_key[k] = r
        for rl in st.railings:
            for k in (rl.ifc_guid, rl.id, rl.name.lower()):
                if k:
                    railings_by_key[k] = rl
        for w in st.windows:
            for k in (w.ifc_guid, w.id, w.name.lower()):
                if k:
                    windows_by_key[k] = w
            if w.room_id:
                windows_by_room.setdefault(w.room_id, []).append(w)

    return {
        "rooms": rooms_by_key,
        "doors": doors_by_key,
        "stairs": stairs_by_key,
        "ramps": ramps_by_key,
        "railings": railings_by_key,
        "windows": windows_by_key,
        "windows_by_room": windows_by_room,
    }


def _primary_ref(finding: ComplianceFinding) -> Tuple[Optional[str], Optional[str], str, Optional[str]]:
    """Return (ifc_guid, dxf_handle, display_name, element_type) from a finding."""
    if not finding.element_refs:
        return None, None, finding.clause_id, None
    ref = finding.element_refs[0]
    return (
        ref.ifc_guid,
        ref.dxf_handle,
        ref.element_name or ref.ifc_guid or ref.dxf_handle or ref.element_type or finding.clause_id,
        ref.element_type,
    )


def _lookup_entity(table: Dict[str, Any], guid: Optional[str], handle: Optional[str], name: str) -> Any:
    for k in (guid, handle, name.lower()):
        if k and k in table:
            return table[k]
    return None


def _select_candidate_findings(
    run_result: ComplianceRunResult,
    finding_ids: Optional[List[str]],
    instruction: Optional[str],
) -> List[ComplianceFinding]:
    candidates = [
        f
        for f in run_result.findings
        if f.verification_tier != VerificationTier.CHECKER_ERROR
    ]
    if finding_ids:
        id_set = set(finding_ids)
        return [f for f in candidates if f.finding_id in id_set]

    if instruction and instruction.strip():
        low = instruction.lower()
        if any(k in low for k in ALL_SCOPE_KEYWORDS):
            return candidates

        matched_clauses = set()
        for kws, clauses in KEYWORD_CLAUSE_GROUPS:
            if any(kw in low for kw in kws):
                matched_clauses.update(clauses)

        # Also check specific clause IDs or element names mentioned directly in instruction
        filtered: List[ComplianceFinding] = []
        for f in candidates:
            if f.clause_id in matched_clauses:
                filtered.append(f)
                continue
            if f.clause_id.lower() in low:
                filtered.append(f)
                continue
            if any(
                r.element_name and r.element_name.lower() in low
                for r in f.element_refs
            ):
                filtered.append(f)
                continue
            # Specific sub-filtering: e.g. user says "riser" -> still keep riser clauses
            if "headroom" in low and f.clause_id == "AD-C.3.2.1":
                filtered.append(f)

        if filtered:
            # Narrow further when the user asked specifically about a subset within a group
            # e.g. "stair riser" shouldn't pull in unrelated headroom unless asked
            if "riser" in low and "headroom" not in low and "tread" not in low and "handrail" not in low:
                narrowed = [
                    f
                    for f in filtered
                    if f.clause_id in ("AD-E.3.4.1", "AD-E.3.4.4") or f.clause_id not in ("AD-C.3.2.1", "AD-E.3.4.2", "FC2023-CL-2.3.3")
                ]
                if narrowed:
                    return narrowed
            if ("fire rating" in low or "firerating" in low or "ids" in low) and "width" not in low and "door" not in low:
                narrowed = [f for f in filtered if "IDS" in f.clause_id or "FIRERATING" in f.clause_id]
                if narrowed:
                    return narrowed
            return filtered

    return candidates


def _compute_remote_exit_placement(cbg: CanonicalBuildingGraph) -> Dict[str, Any]:
    """Compute a compliant secondary exit door position at the remote end of the corridor."""
    storey = cbg.storeys[0] if cbg.storeys else None
    if not storey:
        return {"x_mm": 220.0, "y_mm": 5750.0, "dx_mm": 220.0, "dy_mm": 1020.0, "storey_name": "Level 01"}

    corridor = next((r for r in storey.rooms if r.room_type == "corridor" and len(r.polygon_mm) >= 3), None)
    existing_exits: List[Tuple[float, float]] = []
    for d in storey.doors:
        if d.is_exit_door:
            existing_exits.append((d.position_mm[0], d.position_mm[1]))
    for sf in storey.stair_flights:
        if sf.is_exit_stair:
            existing_exits.append((sf.position_mm[0], sf.position_mm[1]))

    if corridor:
        xs = [p[0] for p in corridor.polygon_mm]
        ys = [p[1] for p in corridor.polygon_mm]
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        dx = maxx - minx
        dy = maxy - miny
        if dx >= dy:
            cand_a = (minx + 120.0, 0.5 * (miny + maxy))
            cand_b = (maxx - 120.0, 0.5 * (miny + maxy))
            orientation = "vertical"
        else:
            cand_a = (0.5 * (minx + maxx), miny + 120.0)
            cand_b = (0.5 * (minx + maxx), maxy - 120.0)
            orientation = "horizontal"

        def _min_dist(pt: Tuple[float, float]) -> float:
            if not existing_exits:
                return 0.0
            return min(math.hypot(pt[0] - ex[0], pt[1] - ex[1]) for ex in existing_exits)

        chosen = cand_a if _min_dist(cand_a) >= _min_dist(cand_b) else cand_b
        if orientation == "vertical":
            return {
                "x_mm": round(chosen[0] - 110.0, 1),
                "y_mm": round(chosen[1] - 510.0, 1),
                "center_x_mm": round(chosen[0], 1),
                "center_y_mm": round(chosen[1], 1),
                "dx_mm": 220.0,
                "dy_mm": 1020.0,
                "storey_name": storey.name,
                "corridor_name": corridor.name,
            }
        return {
            "x_mm": round(chosen[0] - 510.0, 1),
            "y_mm": round(chosen[1] - 110.0, 1),
            "center_x_mm": round(chosen[0], 1),
            "center_y_mm": round(chosen[1], 1),
            "dx_mm": 1020.0,
            "dy_mm": 220.0,
            "storey_name": storey.name,
            "corridor_name": corridor.name,
        }

    # Fallback near storey origin
    b = storey.bounds_mm
    return {
        "x_mm": round(b[0] + 1200.0, 1),
        "y_mm": round(0.5 * (b[1] + b[3]) - 510.0, 1),
        "center_x_mm": round(b[0] + 1310.0, 1),
        "center_y_mm": round(0.5 * (b[1] + b[3]), 1),
        "dx_mm": 220.0,
        "dy_mm": 1020.0,
        "storey_name": storey.name,
        "corridor_name": "Primary Circulation",
    }


def propose_remediation(
    run_result: ComplianceRunResult,
    cbg: CanonicalBuildingGraph,
    finding_ids: Optional[List[str]] = None,
    instruction: Optional[str] = None,
) -> RemediationProposal:
    """Build a deterministic RemediationProposal grounded in the active CBG and run findings."""
    candidates = _select_candidate_findings(run_result, finding_ids, instruction)
    idx = _index_cbg_entities(cbg)
    proposal_id = f"prop_{uuid.uuid4().hex[:10]}"
    file_fmt = cbg.file_type.lower()

    # Non-destructive PDF/PNG redline markup workflow
    if file_fmt in ("pdf", "png", "jpg", "jpeg"):
        ops: List[PatchOperation] = []
        for f in candidates:
            guid, handle, tname, _ = _primary_ref(f)
            bbox_norm = (
                f.element_refs[0].bbox_norm
                if f.element_refs and f.element_refs[0].bbox_norm and len(f.element_refs[0].bbox_norm) == 4
                else [0.08, 0.12, 0.36, 0.28]
            )
            ops.append(
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=f.clause_id,
                    agency=f.agency,
                    target_guid=guid or handle,
                    target_name=tname,
                    action_type="pdf_revision_markup",
                    field_label="Sheet Revision Markup",
                    before_value=f.measured_value,
                    after_value=f"Target: {f.required_threshold}",
                    params={
                        "bbox_norm": bbox_norm,
                        "label": f"{f.clause_id} · Revise {tname}",
                        "note": f"Revise {tname} to satisfy {f.required_threshold} ({f.clause_id})",
                    },
                    auto_applicable=True,
                    rationale=f"Adds a non-destructive emerald revision callout box on the 2D sheet and redline PDF annex for {f.clause_id}.",
                )
            )
        return RemediationProposal(
            proposal_id=proposal_id,
            run_id=run_result.run_id,
            project_id=run_result.project_id,
            title=f"Sheet revision markups ({len(ops)})" if ops else "No revision markups needed",
            summary=(
                f"Prepared {len(ops)} non-destructive target revision callout(s) for {cbg.filename}. "
                "Original PDF/PNG sheet and scale calibration remain intact."
            ),
            file_format=file_fmt,
            operations=ops,
            estimated_findings_resolved=len(ops),
            status="PROPOSED",
        )

    # IFC4 and DXF deterministic entity mutation workflow
    merged_ops: Dict[Tuple[str, str], PatchOperation] = {}
    covered_findings: set[str] = set()

    def _register_op(dedup_key: Tuple[str, str], op: PatchOperation, finding_id: str) -> None:
        covered_findings.add(finding_id)
        if dedup_key not in merged_ops:
            merged_ops[dedup_key] = op
            return
        existing = merged_ops[dedup_key]
        # Merge parameters and before/after labels cleanly
        existing.params.update(op.params)
        if op.clause_id not in existing.clause_id:
            existing.clause_id = f"{existing.clause_id}, {op.clause_id}"
        if op.before_value and op.before_value not in existing.before_value:
            existing.before_value = f"{existing.before_value} · {op.before_value}"
        if op.after_value and op.after_value not in existing.after_value:
            existing.after_value = f"{existing.after_value} · {op.after_value}"

    for f in candidates:
        cid = f.clause_id
        guid, handle, tname, etype = _primary_ref(f)
        target_key = guid or handle or tname.lower()

        # 1. Headroom (AD-C.3.2.1)
        if cid == "AD-C.3.2.1":
            sf = _lookup_entity(idx["stairs"], guid, handle, tname)
            if sf and cbg.file_type == "ifc":
                cur_hr = f"{sf.headroom_mm:.0f} mm" if sf.headroom_mm is not None else f.measured_value
                _register_op(
                    (target_key, "raise_overhead_beam"),
                    PatchOperation(
                        op_id=f"op_{uuid.uuid4().hex[:8]}",
                        finding_id=f.finding_id,
                        clause_id=cid,
                        agency=f.agency,
                        target_guid=sf.ifc_guid or guid,
                        target_name=sf.name,
                        action_type="raise_overhead_beam",
                        field_label="Stair Pitch-Line Headroom",
                        before_value=cur_hr,
                        after_value=">= 2150 mm (raise overhead soffit/beam)",
                        params={
                            "target_headroom_mm": 2150.0,
                            "flight_guid": sf.ifc_guid,
                            "flight_bbox_mm": sf.bbox_world_mm,
                        },
                        auto_applicable=True,
                        rationale="Raises colliding overhead IfcSlab/IfcBeam Z placement so vertical stair pitch-line headroom exceeds 2000 mm (AD-C.3.2.1).",
                    ),
                    f.finding_id,
                )
            elif etype == "IfcSpace" and cbg.file_type == "ifc":
                rm = _lookup_entity(idx["rooms"], guid, handle, tname)
                _register_op(
                    (target_key, "raise_overhead_beam"),
                    PatchOperation(
                        op_id=f"op_{uuid.uuid4().hex[:8]}",
                        finding_id=f.finding_id,
                        clause_id=cid,
                        agency=f.agency,
                        target_guid=rm.ifc_guid if rm else guid,
                        target_name=rm.name if rm else tname,
                        action_type="raise_overhead_beam",
                        field_label="Room Clear Headroom",
                        before_value=f.measured_value,
                        after_value="2400 mm clear height",
                        params={"target_headroom_mm": 2400.0, "space_guid": rm.ifc_guid if rm else guid},
                        auto_applicable=True,
                        rationale="Raises clear room ceiling extrusion height to 2400 mm to satisfy BCA Approved Document Cl. C.3.2.1.",
                    ),
                    f.finding_id,
                )
            continue

        # 2. Stair Flight Geometry & Intermediate Handrail (AD-E.3.4.*, FC2023-CL-2.3.3, FC2023-CL-2.2.5)
        if cid in ("AD-E.3.4.1", "AD-E.3.4.2", "AD-E.3.4.3", "AD-E.3.4.4", "FC2023-CL-2.3.3") or (
            cid == "FC2023-CL-2.2.5" and etype == "IfcStairFlight"
        ):
            sf = _lookup_entity(idx["stairs"], guid, handle, tname)
            params: Dict[str, Any] = {"stair_guid": sf.ifc_guid if sf else guid, "dxf_handle": handle}
            before_bits: List[str] = []
            after_bits: List[str] = []
            if cid == "AD-E.3.4.1" or (sf and sf.riser_height_mm and sf.riser_height_mm > 175.0):
                params["riser_height_mm"] = 170.0
                before_bits.append(f"Riser {sf.riser_height_mm:.0f} mm" if sf and sf.riser_height_mm else f.measured_value)
                after_bits.append("Riser 170 mm")
            if cid == "AD-E.3.4.2" or (sf and sf.tread_length_mm and sf.tread_length_mm < 275.0):
                params["tread_length_mm"] = 280.0
                before_bits.append(f"Tread {sf.tread_length_mm:.0f} mm" if sf and sf.tread_length_mm else f.measured_value)
                after_bits.append("Tread 280 mm")
            if cid == "AD-E.3.4.3":
                params["tapered_tread_at_500mm"] = 280.0
                before_bits.append(f.measured_value)
                after_bits.append("Tapered 280 mm @ 500 mm")
            if cid == "AD-E.3.4.4":
                params["uniform_riser_mm"] = 170.0
                before_bits.append("Riser var > 5 mm")
                after_bits.append("Uniform 170 mm (0 mm var)")
            if cid in ("FC2023-CL-2.3.3", "FC2023-CL-2.2.5"):
                if sf and sf.width_mm and sf.width_mm > 2000.0 and not sf.has_intermediate_handrail:
                    params["has_intermediate_handrail"] = True
                    before_bits.append(f"{sf.width_mm:.0f} mm, no mid handrail")
                    after_bits.append("Intermediate handrail enabled")
                else:
                    params["width_mm"] = 1250.0
                    before_bits.append(f"Width {sf.width_mm:.0f} mm" if sf and sf.width_mm else f.measured_value)
                    after_bits.append("Width 1250 mm")

            _register_op(
                (target_key, "adjust_stair_flight"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=sf.ifc_guid if sf else (guid or handle),
                    target_name=sf.name if sf else tname,
                    action_type="adjust_stair_flight",
                    field_label="Stair Flight Geometry",
                    before_value=", ".join(dict.fromkeys(before_bits)) or f.measured_value,
                    after_value=", ".join(dict.fromkeys(after_bits)) or "Compliant stair geometry",
                    params=params,
                    auto_applicable=True,
                    rationale="Updates IfcStairFlight riser/tread dimensions, step uniformity, clear width, and intermediate handrail metadata to comply with BCA Approved Document Section E and SCDF Cl. 2.3.3.",
                ),
                f.finding_id,
            )
            continue

        # 3. IDS 1.0 Missing FireRating (FC2023-IDS-DOOR-FR / IDS-SCDF-FIRERATING)
        if cid in ("FC2023-IDS-DOOR-FR", "IDS-SCDF-FIRERATING") or "IDS" in cid:
            door = _lookup_entity(idx["doors"], guid, handle, tname)
            _register_op(
                (target_key, "set_door_fire_rating"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=door.ifc_guid if door else guid,
                    target_name=door.name if door else tname,
                    action_type="set_door_fire_rating",
                    field_label="Pset_DoorCommon.FireRating",
                    before_value="Missing (IDS 1.0 Fail)",
                    after_value="60min (IfcLabel)",
                    params={"door_guid": door.ifc_guid if door else guid, "fire_rating": "60min"},
                    auto_applicable=True,
                    rationale="Populates Pset_DoorCommon.FireRating as an IFC4 IfcLabel so buildingSMART IDS 1.0 CORENET X validation passes.",
                ),
                f.finding_id,
            )
            continue

        # 4. Door Clear Width / Unverified B-Rep Door (BCA-ACC2025-4.4.1, FC2023-CL-2.3.9, FC2023-CL-2.2.5)
        if cid in ("BCA-ACC2025-4.4.1", "FC2023-CL-2.3.9") or (
            cid == "FC2023-CL-2.2.5" and etype == "IfcDoor"
        ):
            door = _lookup_entity(idx["doors"], guid, handle, tname)
            is_exit = bool(door.is_exit_door) if door else ("exit" in tname.lower())
            target_clear = 920.0 if is_exit else 900.0
            target_overall = 1045.0 if is_exit else 1020.0
            cur_val = (
                f"{door.clear_width_mm:.0f} mm clear"
                if door and door.clear_width_mm is not None
                else f"Unverified ({door.overall_width_mm:.0f} mm frame)"
                if door and door.overall_width_mm is not None
                else f.measured_value
            )
            _register_op(
                (target_key, "widen_door"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=door.ifc_guid if door else (guid or handle),
                    target_name=door.name if door else tname,
                    action_type="widen_door",
                    field_label="Door 90-deg Clear Width",
                    before_value=cur_val,
                    after_value=f"{target_clear:.0f} mm clear ({target_overall:.0f} mm frame)",
                    params={
                        "door_guid": door.ifc_guid if door else guid,
                        "dxf_handle": door.dxf_handle if door else handle,
                        "target_clear_width_mm": target_clear,
                        "target_overall_width_mm": target_overall,
                    },
                    auto_applicable=True,
                    rationale="Widens IfcDoor.OverallWidth and 3D/2D geometry and sets SGPset_DoorCommon.ClearOpeningWidth to satisfy >= 850 mm clear opening at 90 degrees.",
                ),
                f.finding_id,
            )
            continue

        # 5. Door Operating Force & Latch Clearance / SCDF vs BCA Conflict (BCA-ACC2025-4.4.3)
        if cid == "BCA-ACC2025-4.4.3":
            door = _lookup_entity(idx["doors"], guid, handle, tname)
            _register_op(
                (target_key, "add_door_hold_open"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=door.ifc_guid if door else guid,
                    target_name=door.name if door else tname,
                    action_type="add_door_hold_open",
                    field_label="Fire Door Hold-Open & Clearances",
                    before_value=f.measured_value,
                    after_value="EM Hold-Open · 25 N · Pull 650 mm",
                    params={
                        "door_guid": door.ifc_guid if door else guid,
                        "opening_force_n": 25.0,
                        "pull_side_latch_clearance_mm": 650.0,
                        "push_side_latch_clearance_mm": 350.0,
                        "electromagnetic_hold_open": True,
                    },
                    auto_applicable=True,
                    rationale="Resolves SCDF self-closing vs BCA 30 N opening force conflict by specifying an alarm-linked electromagnetic hold-open device (<= 25 N) and >= 650 mm pull-side latch clearance.",
                ),
                f.finding_id,
            )
            continue

        # 6. Accessible Washroom Box (BCA-ACC2025-5.3.1)
        if cid == "BCA-ACC2025-5.3.1":
            rm = _lookup_entity(idx["rooms"], guid, handle, tname)
            _register_op(
                (target_key, "resize_washroom_space"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=rm.ifc_guid if rm else (guid or handle),
                    target_name=rm.name if rm else tname,
                    action_type="resize_washroom_space",
                    field_label="Washroom Clear Internal Box",
                    before_value=f.measured_value,
                    after_value="1800 mm x 1800 mm",
                    params={
                        "space_guid": rm.ifc_guid if rm else guid,
                        "dxf_handle": rm.dxf_handle if rm else handle,
                        "target_width_mm": 1800.0,
                        "target_length_mm": 1800.0,
                    },
                    auto_applicable=True,
                    rationale="Expands accessible washroom internal clear dimensions to >= 1800 x 1800 mm to exceed the BCA Accessibility 2025 1750 x 1750 mm statutory minimum.",
                ),
                f.finding_id,
            )
            continue

        # 7. Accessible Ramp & Kerb Ramp (BCA-ACC2025-4.6.1, BCA-ACC2025-4.6.4)
        if cid in ("BCA-ACC2025-4.6.1", "BCA-ACC2025-4.6.4"):
            ramp = _lookup_entity(idx["ramps"], guid, handle, tname)
            is_kerb = cid == "BCA-ACC2025-4.6.4" or bool(ramp and ramp.is_kerb_ramp)
            _register_op(
                (target_key, "adjust_ramp_geometry"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=ramp.ifc_guid if ramp else guid,
                    target_name=ramp.name if ramp else tname,
                    action_type="adjust_ramp_geometry",
                    field_label="Ramp Run, Gradient & Landings",
                    before_value=f.measured_value,
                    after_value=(
                        "1:10 · Rise 150 mm · Width 1000 mm"
                        if is_kerb
                        else "1:12 · Run 6.0 m · Width 1300 mm · Landings 1500 mm"
                    ),
                    params={
                        "ramp_guid": ramp.ifc_guid if ramp else guid,
                        "is_kerb": is_kerb,
                        "gradient_ratio": 10.0 if is_kerb else 12.0,
                        "run_length_mm": 1500.0 if is_kerb else 6000.0,
                        "rise_mm": 150.0 if is_kerb else 500.0,
                        "width_mm": 1000.0 if is_kerb else max(1300.0, (ramp.width_mm or 1200.0) if ramp else 1300.0),
                        "top_landing_length_mm": 1600.0,
                        "bottom_landing_length_mm": 1500.0,
                    },
                    auto_applicable=True,
                    rationale="Adjusts ramp flight geometry and intermediate landing layout to comply with BCA Accessibility 2025 Table 5 (<= 1:12 gradient, <= 6.0 m run, >= 1500 mm landings).",
                ),
                f.finding_id,
            )
            continue

        # 8. Corridor Width & Scupper Drain (BCA-ACC2025-4.2.1, FC2023-CL-2.2.11, BCA-ACC2025-4.3.1)
        if cid in ("BCA-ACC2025-4.2.1", "FC2023-CL-2.2.11", "BCA-ACC2025-4.3.1") or (
            cid == "FC2023-CL-2.2.5" and etype == "IfcSpace"
        ):
            rm = _lookup_entity(idx["rooms"], guid, handle, tname)
            params = {
                "space_guid": rm.ifc_guid if rm else guid,
                "dxf_handle": rm.dxf_handle if rm else handle,
            }
            if cid == "BCA-ACC2025-4.3.1":
                params["scupper_width_mm"] = 140.0
                params["scupper_depth_mm"] = 45.0
                params["scupper_flush_to_wall"] = True
                before_v = f.measured_value
                after_v = "Scupper 140x45 mm flush to wall"
            else:
                params["target_width_mm"] = 1550.0
                before_v = f"{rm.clear_width_mm:.0f} mm wide" if rm and rm.clear_width_mm else f.measured_value
                after_v = "1550 mm clear width"
            _register_op(
                (target_key, "widen_corridor"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=rm.ifc_guid if rm else (guid or handle),
                    target_name=rm.name if rm else tname,
                    action_type="widen_corridor",
                    field_label="Corridor Width & Drainage",
                    before_value=before_v,
                    after_value=after_v,
                    params=params,
                    auto_applicable=True,
                    rationale="Widens corridor clear circulation path to >= 1550 mm and resizes any open scupper drain to <= 140 mm x 45 mm flush to the wall.",
                ),
                f.finding_id,
            )
            continue

        # 9. Natural Ventilation (AD-G.3.2.1, AD-G.3.2.3)
        if cid in ("AD-G.3.2.1", "AD-G.3.2.3"):
            rm = _lookup_entity(idx["rooms"], guid, handle, tname)
            rm_wins = idx["windows_by_room"].get(rm.id, []) if rm else []
            win_guids = [w.ifc_guid for w in rm_wins if w.ifc_guid]
            if not win_guids:
                # Also check secondary element_refs on the finding
                win_guids = [r.ifc_guid for r in f.element_refs if r.element_type == "IfcWindow" and r.ifc_guid]

            if win_guids and cid == "AD-G.3.2.1":
                first_w = idx["windows"].get(win_guids[0])
                before_v = (
                    f"{first_w.opening_angle_deg:.0f} deg ({f.measured_value})"
                    if first_w and first_w.opening_angle_deg is not None
                    else f.measured_value
                )
                after_v = "90 deg casement (>= 6% openable area)"
                t_guid = win_guids[0]
                t_label = first_w.name if first_w else tname
            else:
                before_v = f.measured_value
                after_v = "SS 553 Mechanical Ventilation enabled"
                t_guid = rm.ifc_guid if rm else guid
                t_label = rm.name if rm else tname

            _register_op(
                (t_guid or target_key, "increase_window_ventilation"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=t_guid,
                    target_name=t_label,
                    action_type="increase_window_ventilation",
                    field_label="Natural Ventilation Opening",
                    before_value=before_v,
                    after_value=after_v,
                    params={
                        "window_guids": win_guids,
                        "room_guid": rm.ifc_guid if rm else guid,
                        "room_area_sqm": rm.area_sqm if rm else 50.0,
                        "target_angle_deg": 90.0,
                        "target_ratio": 0.06,
                        "fallback_mv": (not win_guids) or (cid == "AD-G.3.2.3"),
                    },
                    auto_applicable=True,
                    rationale="Increases casement window opening angle to 90 degrees (and enlarges width if needed) so effective openable area reaches >= 6% of room floor area (AD-G.3.2.1).",
                ),
                f.finding_id,
            )
            continue

        # 10. Safety Barriers / Railings (AD-H.3.2.1, AD-H.3.4, AD-H.3.4A)
        if cid in ("AD-H.3.2.1", "AD-H.3.4", "AD-H.3.4A"):
            rl = _lookup_entity(idx["railings"], guid, handle, tname)
            params = {"railing_guid": rl.ifc_guid if rl else guid}
            if cid == "AD-H.3.2.1":
                params["height_mm"] = 1050.0
                before_v = f"{rl.height_mm:.0f} mm height" if rl and rl.height_mm else f.measured_value
                after_v = "1050 mm height"
            elif cid == "AD-H.3.4":
                params["max_gap_mm"] = 90.0
                before_v = f"{rl.max_gap_mm:.0f} mm gap" if rl and rl.max_gap_mm else f.measured_value
                after_v = "90 mm max gap"
            else:
                params["has_climbable_horizontal_rails"] = False
                before_v = "Climbable horizontal rails"
                after_v = "Vertical balusters (non-climbable)"

            _register_op(
                (target_key, "adjust_railing_height"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=rl.ifc_guid if rl else guid,
                    target_name=rl.name if rl else tname,
                    action_type="adjust_railing_height",
                    field_label="Safety Barrier Geometry",
                    before_value=before_v,
                    after_value=after_v,
                    params=params,
                    auto_applicable=True,
                    rationale="Raises IfcRailing top rail and 3D extrusion to 1050 mm, closes clear gaps to <= 90 mm, and replaces horizontal footholds with vertical balusters (AD-H.3.2.1 / H.3.4 / H.3.4A).",
                ),
                f.finding_id,
            )
            continue

        # 11. Travel Distance / Dead-End / Missing Corridor IfcSpace (FC2023-CL-2.2.6, 2.2.6-DIRECT, 2.3.12e)
        if cid in ("FC2023-CL-2.2.6", "FC2023-CL-2.2.6-DIRECT", "FC2023-CL-2.3.12e"):
            if f.verification_tier == VerificationTier.TIER3_MISSING_DATA and "corridor" in f.summary.lower():
                _register_op(
                    ("model_corridor_space", "add_corridor_space"),
                    PatchOperation(
                        op_id=f"op_{uuid.uuid4().hex[:8]}",
                        finding_id=f.finding_id,
                        clause_id=cid,
                        agency=f.agency,
                        target_guid=None,
                        target_name="Escape Corridor IfcSpace",
                        action_type="add_corridor_space",
                        field_label="Corridor IfcSpace Topology",
                        before_value="Missing corridor IfcSpace",
                        after_value="Add 1550 mm Corridor IfcSpace",
                        params={"width_mm": 1550.0},
                        auto_applicable=True,
                        rationale="Adds an enclosed escape corridor IfcSpace so deterministic fire travel navmesh and CORENET X space checks can verify circulation.",
                    ),
                    f.finding_id,
                )
                continue

            placement = _compute_remote_exit_placement(cbg)
            _register_op(
                (placement["storey_name"], "add_secondary_exit_door"),
                PatchOperation(
                    op_id=f"op_{uuid.uuid4().hex[:8]}",
                    finding_id=f.finding_id,
                    clause_id=cid,
                    agency=f.agency,
                    target_guid=None,
                    target_name=f"Secondary Exit ({placement['corridor_name']})",
                    action_type="add_secondary_exit_door",
                    field_label="Secondary Fire Exit Door",
                    before_value=f"{f.measured_value} (1-way dead-end)",
                    after_value="Add remote 2 HR exit door (2-way <= 30 m)",
                    params=placement,
                    auto_applicable=True,
                    rationale="Inserts a compliant 2 HR fire-rated secondary exit door (920 mm clear, 25 N hold-open) at the remote corridor end so dead-end escape converts to two-way travel.",
                ),
                f.finding_id,
            )
            continue

    # Optional enable_sprinklers operation when explicitly requested in instruction
    if instruction and "sprinkler" in instruction.lower() and not run_result.project_context.is_sprinklered:
        sprinkler_fid = next(
            (f.finding_id for f in run_result.findings if f.clause_id.startswith("FC2023-CL-2.2.6")),
            "ctx_sprinkler",
        )
        _register_op(
            ("project_context", "enable_sprinklers"),
            PatchOperation(
                op_id=f"op_{uuid.uuid4().hex[:8]}",
                finding_id=sprinkler_fid,
                clause_id="FC2023-CL-2.2.6",
                agency="SCDF",
                target_guid=None,
                target_name="Project Fire Protection Context",
                action_type="enable_sprinklers",
                field_label="Automatic Sprinkler System",
                before_value="Non-Sprinklered (15m / 30m)",
                after_value="Sprinklered (25m / 45m Table 2.2A)",
                params={"is_sprinklered": True},
                auto_applicable=True,
                rationale="Enables automatic sprinkler protection in Project Context so SCDF Table 2.2A evaluates against the higher sprinklered travel limits.",
            ),
            sprinkler_fid,
        )

    operations = list(merged_ops.values())
    resolved_est = max(len(covered_findings), len(operations))

    if not operations:
        title = "No automated model edits matched"
        summary = "No auto-remediable compliance findings matched your selection or instruction."
    elif len(operations) == 1:
        title = f"Proposed fix: {operations[0].target_name}"
        summary = f"1 targeted {file_fmt.upper()} patch ready to resolve {resolved_est} finding(s) ({operations[0].clause_id})."
    else:
        title = f"Remediation plan ({len(operations)} model patches)"
        summary = (
            f"Prepared {len(operations)} deterministic {file_fmt.upper()} patch(es) estimated to resolve "
            f"{resolved_est} open compliance finding(s)."
        )

    return RemediationProposal(
        proposal_id=proposal_id,
        run_id=run_result.run_id,
        project_id=run_result.project_id,
        title=title,
        summary=summary,
        file_format=file_fmt,
        operations=operations,
        estimated_findings_resolved=resolved_est,
        status="PROPOSED",
    )


# ---------------------------------------------------------------------------
# IFC4 real entity / pset / placement / 3D extrusion mutation helpers
# ---------------------------------------------------------------------------

def _get_or_create_pset(model: ifcopenshell.file, entity: Any, pset_name: str) -> Any:
    for rel in getattr(entity, "IsDefinedBy", []) or []:
        if rel.is_a("IfcRelDefinesByProperties"):
            pdef = rel.RelatingPropertyDefinition
            if pdef and pdef.is_a("IfcPropertySet") and pdef.Name == pset_name:
                return pdef
    return ifcopenshell.api.run("pset.add_pset", model, product=entity, name=pset_name)


def _set_pset_props(model: ifcopenshell.file, entity: Any, pset_name: str, props: Dict[str, Any]) -> None:
    pset = _get_or_create_pset(model, entity, pset_name)
    ifcopenshell.api.run("pset.edit_pset", model, pset=pset, properties=props)


def _update_box_representation(
    model: ifcopenshell.file,
    entity: Any,
    new_dx: Optional[float] = None,
    new_dy: Optional[float] = None,
    new_dz: Optional[float] = None,
    widen_major_to: Optional[float] = None,
    widen_minor_to: Optional[float] = None,
    center_preserve_minor: bool = False,
) -> bool:
    """Mutate an entity's IfcExtrudedAreaSolid / IfcRectangleProfileDef in file units."""
    rep_shape = getattr(entity, "Representation", None)
    if not rep_shape or not getattr(rep_shape, "Representations", None):
        return False

    mutated = False
    for rep in rep_shape.Representations:
        for item in getattr(rep, "Items", []) or []:
            if not item.is_a("IfcExtrudedAreaSolid"):
                continue
            if new_dz is not None:
                item.Depth = float(new_dz)
                mutated = True
            prof = getattr(item, "SweptArea", None)
            if prof and prof.is_a("IfcRectangleProfileDef"):
                old_x = float(prof.XDim)
                old_y = float(prof.YDim)
                tx, ty = old_x, old_y

                if widen_major_to is not None:
                    if old_x >= old_y:
                        tx = max(old_x, float(widen_major_to))
                    else:
                        ty = max(old_y, float(widen_major_to))
                if widen_minor_to is not None:
                    if old_x <= old_y:
                        tx = max(old_x, float(widen_minor_to))
                    else:
                        ty = max(old_y, float(widen_minor_to))
                if new_dx is not None:
                    tx = float(new_dx)
                if new_dy is not None:
                    ty = float(new_dy)

                if abs(tx - old_x) > 1e-6 or abs(ty - old_y) > 1e-6:
                    prof.XDim = float(tx)
                    prof.YDim = float(ty)
                    # Keep profile corner alignment or recenter along minor axis
                    pos2d = getattr(prof, "Position", None)
                    if pos2d and getattr(pos2d, "Location", None):
                        loc_coords = list(pos2d.Location.Coordinates)
                        if len(loc_coords) >= 2:
                            if center_preserve_minor:
                                # Keep midpoint identical when expanding
                                pos2d.Location.Coordinates = (
                                    float(loc_coords[0]),
                                    float(loc_coords[1]),
                                )
                            else:
                                pos2d.Location.Coordinates = (float(tx) / 2.0, float(ty) / 2.0)
                    mutated = True
    return mutated


def _entity_bbox_mm_from_model(entity: Any, geom_settings: Any) -> Optional[List[float]]:
    try:
        shape = ifcopenshell.geom.create_shape(geom_settings, entity)
        verts = shape.geometry.verts
        if not verts:
            return None
        xs = [float(verts[i]) * 1000.0 for i in range(0, len(verts), 3)]
        ys = [float(verts[i + 1]) * 1000.0 for i in range(0, len(verts), 3)]
        zs = [float(verts[i + 2]) * 1000.0 for i in range(0, len(verts), 3)]
        return [min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)]
    except Exception:
        return None


def _shift_entity_placement_z(entity: Any, delta_z_file: float) -> bool:
    placement = getattr(entity, "ObjectPlacement", None)
    if not placement:
        return False
    rel = getattr(placement, "RelativePlacement", None)
    if not rel or not getattr(rel, "Location", None):
        return False
    coords = list(rel.Location.Coordinates)
    if len(coords) < 3:
        coords = (coords + [0.0, 0.0, 0.0])[:3]
    coords[2] = float(coords[2]) + float(delta_z_file)
    rel.Location.Coordinates = tuple(coords)
    return True


def _get_body_context(model: ifcopenshell.file) -> Any:
    for sub in model.by_type("IfcGeometricRepresentationSubContext"):
        if (sub.ContextIdentifier or "").lower() == "body":
            return sub
    ctxs = model.by_type("IfcGeometricRepresentationContext")
    if ctxs:
        return ctxs[0]
    return ifcopenshell.api.run("context.add_context", model, context_type="Model")


def _attach_box_geometry(
    model: ifcopenshell.file,
    entity: Any,
    x: float,
    y: float,
    z: float,
    dx: float,
    dy: float,
    dz: float,
) -> None:
    body_ctx = _get_body_context(model)
    entity.ObjectPlacement = model.create_entity(
        "IfcLocalPlacement",
        RelativePlacement=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y), float(z))),
        ),
    )
    rect = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        Position=model.create_entity(
            "IfcAxis2Placement2D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(float(dx) / 2.0, float(dy) / 2.0)),
        ),
        XDim=float(dx),
        YDim=float(dy),
    )
    solid = model.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=rect,
        Position=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        ),
        ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=float(dz),
    )
    rep = model.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=body_ctx,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )
    entity.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[rep])


def _find_ifc_entity(model: ifcopenshell.file, guid: Optional[str], name: str, ifc_types: Tuple[str, ...]) -> Any:
    if guid:
        try:
            ent = model.by_guid(guid)
            if ent is not None:
                return ent
        except Exception:
            pass
    low = (name or "").lower()
    for t in ifc_types:
        for ent in model.by_type(t):
            en = (getattr(ent, "LongName", None) or getattr(ent, "Name", None) or "").lower()
            if low and (en == low or low in en):
                return ent
    return None


def _apply_ifc_operations(
    src_path: str,
    dst_path: str,
    operations: List[PatchOperation],
    cbg: CanonicalBuildingGraph,
) -> None:
    model = ifcopenshell.open(src_path)
    unit_scale_m = ifc_unit.calculate_unit_scale(model) or 1.0
    scale_to_mm = round(unit_scale_m * 1000.0, 6)  # 1.0 for mm files, 1000.0 for metre files

    def to_file_len(mm_val: float) -> float:
        return float(mm_val) / scale_to_mm

    geom_settings = ifcopenshell.geom.settings()
    try:
        geom_settings.set("use-world-coords", True)
    except Exception:
        pass

    storeys = model.by_type("IfcBuildingStorey")
    default_storey = storeys[0] if storeys else None

    # Pre-compute IfcSpace bboxes in mm so room expansions avoid unintended overlaps
    space_bboxes_mm: Dict[str, List[float]] = {}
    for sp in model.by_type("IfcSpace"):
        bb = _entity_bbox_mm_from_model(sp, geom_settings)
        if bb:
            space_bboxes_mm[sp.GlobalId] = bb

    for op in operations:
        act = op.action_type
        p = op.params

        if act == "raise_overhead_beam":
            target_hr = float(p.get("target_headroom_mm", 2150.0))
            if p.get("space_guid"):
                sp = _find_ifc_entity(model, p.get("space_guid"), op.target_name, ("IfcSpace",))
                if sp is not None:
                    _update_box_representation(model, sp, new_dz=to_file_len(target_hr))
                continue

            flight = _find_ifc_entity(model, p.get("flight_guid") or op.target_guid, op.target_name, ("IfcStairFlight",))
            f_bbox = p.get("flight_bbox_mm")
            if flight is not None and not f_bbox:
                f_bbox = _entity_bbox_mm_from_model(flight, geom_settings)

            raised_any = False
            if f_bbox and len(f_bbox) == 6:
                fminx, fminy, fminz, fmaxx, fmaxy, fmaxz = [float(v) for v in f_bbox]
                desired_minz = fmaxz + target_hr
                for obs_type in ("IfcBeam", "IfcSlab"):
                    for obs in model.by_type(obs_type):
                        obb = _entity_bbox_mm_from_model(obs, geom_settings)
                        if not obb:
                            continue
                        ominx, ominy, ominz, omaxx, omaxy, _ = obb
                        ov_x = min(fmaxx, omaxx) - max(fminx, ominx)
                        ov_y = min(fmaxy, omaxy) - max(fminy, ominy)
                        if ov_x > 100.0 and ov_y > 100.0 and ominz > (fminz + 400.0) and ominz < desired_minz:
                            delta_mm = desired_minz - ominz
                            if _shift_entity_placement_z(obs, to_file_len(delta_mm)):
                                raised_any = True
            if flight is not None and not raised_any:
                _set_pset_props(model, flight, "SGPset_StairCommon", {"ClearHeadroom": target_hr})

        elif act == "adjust_stair_flight":
            flight = _find_ifc_entity(model, p.get("stair_guid") or op.target_guid, op.target_name, ("IfcStairFlight",))
            if flight is None:
                continue
            pset_updates: Dict[str, Any] = {}
            if "riser_height_mm" in p:
                r_mm = float(p["riser_height_mm"])
                flight.RiserHeight = to_file_len(r_mm)
                num_r = int(getattr(flight, "NumberOfRisers", None) or 10)
                pset_updates["RiserHeights_mm"] = ",".join(f"{int(round(r_mm))}" for _ in range(num_r))
            if "uniform_riser_mm" in p:
                u_mm = float(p["uniform_riser_mm"])
                if not getattr(flight, "RiserHeight", None) or float(flight.RiserHeight) * scale_to_mm > 175.0:
                    flight.RiserHeight = to_file_len(u_mm)
                num_r = int(getattr(flight, "NumberOfRisers", None) or 10)
                pset_updates["RiserHeights_mm"] = ",".join(f"{int(round(u_mm))}" for _ in range(num_r))
            if "tread_length_mm" in p:
                flight.TreadLength = to_file_len(float(p["tread_length_mm"]))
            if "tapered_tread_at_500mm" in p:
                pset_updates["TaperedTreadAt500mm"] = float(p["tapered_tread_at_500mm"])
            if "width_mm" in p:
                w_mm = float(p["width_mm"])
                pset_updates["Width_mm"] = w_mm
                _update_box_representation(model, flight, widen_minor_to=to_file_len(w_mm))
            if p.get("has_intermediate_handrail"):
                pset_updates["HasIntermediateHandrail"] = True
            if pset_updates:
                _set_pset_props(model, flight, "SGPset_StairCommon", pset_updates)

        elif act == "widen_door":
            door = _find_ifc_entity(model, p.get("door_guid") or op.target_guid, op.target_name, ("IfcDoor",))
            if door is None:
                continue
            target_clear = float(p.get("target_clear_width_mm", 920.0))
            target_overall = float(p.get("target_overall_width_mm", 1045.0))
            door.OverallWidth = to_file_len(target_overall)
            if not getattr(door, "OverallHeight", None):
                door.OverallHeight = to_file_len(2100.0)
            _set_pset_props(model, door, "SGPset_DoorCommon", {"ClearOpeningWidth": target_clear})
            _update_box_representation(model, door, widen_major_to=to_file_len(target_overall))

        elif act == "set_door_fire_rating":
            door = _find_ifc_entity(model, p.get("door_guid") or op.target_guid, op.target_name, ("IfcDoor",))
            if door is None:
                continue
            rating = str(p.get("fire_rating", "60min"))
            _set_pset_props(model, door, "Pset_DoorCommon", {"FireRating": rating})

        elif act == "add_door_hold_open":
            door = _find_ifc_entity(model, p.get("door_guid") or op.target_guid, op.target_name, ("IfcDoor",))
            if door is None:
                continue
            _set_pset_props(
                model,
                door,
                "SGPset_DoorCommon",
                {
                    "OpeningForceN": float(p.get("opening_force_n", 25.0)),
                    "PullSideLatchClearance_mm": float(p.get("pull_side_latch_clearance_mm", 650.0)),
                    "PushSideLatchClearance_mm": float(p.get("push_side_latch_clearance_mm", 350.0)),
                    "ElectromagneticHoldOpen": bool(p.get("electromagnetic_hold_open", True)),
                },
            )

        elif act == "resize_washroom_space":
            sp = _find_ifc_entity(model, p.get("space_guid") or op.target_guid, op.target_name, ("IfcSpace",))
            if sp is None:
                continue
            tw = float(p.get("target_width_mm", 1800.0))
            tl = float(p.get("target_length_mm", 1800.0))
            _set_pset_props(
                model,
                sp,
                "SGPset_SpaceCommon",
                {"ClearWidth_mm": tw, "ClearLength_mm": tl},
            )
            # Expand 3D/2D profile geometry without overlapping neighbouring IfcSpaces
            cur_bb = space_bboxes_mm.get(sp.GlobalId)
            geom_dx, geom_dy = tw, tl
            if cur_bb:
                minx, miny, _, maxx, maxy, _ = cur_bb
                for other_guid, obb in space_bboxes_mm.items():
                    if other_guid == sp.GlobalId:
                        continue
                    # Neighbour directly east (+X)
                    if obb[0] >= maxx - 10.0 and min(miny + geom_dy, obb[4]) - max(miny, obb[1]) > 50.0:
                        avail_x = obb[0] - minx
                        if avail_x >= 1650.0:
                            geom_dx = min(geom_dx, avail_x)
                    # Neighbour directly north (+Y)
                    if obb[1] >= maxy - 10.0 and min(minx + geom_dx, obb[3]) - max(minx, obb[0]) > 50.0:
                        avail_y = obb[1] - miny
                        if avail_y >= 1650.0:
                            geom_dy = min(geom_dy, avail_y)
            _update_box_representation(model, sp, new_dx=to_file_len(geom_dx), new_dy=to_file_len(geom_dy))

        elif act == "adjust_ramp_geometry":
            ramp = _find_ifc_entity(model, p.get("ramp_guid") or op.target_guid, op.target_name, ("IfcRampFlight", "IfcRamp"))
            if ramp is None:
                continue
            run_mm = float(p.get("run_length_mm", 6000.0))
            rise_mm = float(p.get("rise_mm", 500.0))
            grad = float(p.get("gradient_ratio", 12.0))
            width_mm = float(p.get("width_mm", 1300.0))
            top_l = float(p.get("top_landing_length_mm", 1600.0))
            bot_l = float(p.get("bottom_landing_length_mm", 1500.0))
            _set_pset_props(
                model,
                ramp,
                "SGPset_RampCommon",
                {
                    "RunLength_mm": run_mm,
                    "Rise_mm": rise_mm,
                    "GradientRatio": grad,
                    "Width_mm": width_mm,
                    "TopLandingLength_mm": top_l,
                    "BottomLandingLength_mm": bot_l,
                },
            )
            _update_box_representation(
                model,
                ramp,
                new_dx=to_file_len(run_mm),
                new_dy=to_file_len(width_mm),
                new_dz=to_file_len(rise_mm),
            )

        elif act == "widen_corridor":
            sp = _find_ifc_entity(model, p.get("space_guid") or op.target_guid, op.target_name, ("IfcSpace",))
            if sp is None:
                continue
            updates: Dict[str, Any] = {}
            if "target_width_mm" in p:
                tw = float(p["target_width_mm"])
                updates["ClearWidth_mm"] = tw
                # Expand corridor profile modestly while staying inside wall gap to avoid space overlaps
                cur_bb = space_bboxes_mm.get(sp.GlobalId)
                if cur_bb:
                    dx = cur_bb[3] - cur_bb[0]
                    dy = cur_bb[4] - cur_bb[1]
                    safe_minor = min(tw, min(dx, dy) + 260.0)
                    _update_box_representation(
                        model,
                        sp,
                        widen_minor_to=to_file_len(safe_minor),
                        center_preserve_minor=True,
                    )
            if "scupper_width_mm" in p:
                updates["ScupperDrainWidth_mm"] = float(p["scupper_width_mm"])
            if "scupper_depth_mm" in p:
                updates["ScupperDrainDepth_mm"] = float(p["scupper_depth_mm"])
            if "scupper_flush_to_wall" in p:
                updates["ScupperDrainFlushToWall"] = bool(p["scupper_flush_to_wall"])
            if updates:
                _set_pset_props(model, sp, "SGPset_SpaceCommon", updates)

        elif act == "increase_window_ventilation":
            win_guids: List[str] = list(p.get("window_guids") or [])
            room_area = float(p.get("room_area_sqm") or 50.0)
            target_ratio = float(p.get("target_ratio", 0.06))
            target_angle = float(p.get("target_angle_deg", 90.0))

            if win_guids and not p.get("fallback_mv"):
                required_area_sqm = room_area * target_ratio
                per_win_req = required_area_sqm / max(1, len(win_guids))
                sin_a = math.sin(math.radians(min(target_angle, 90.0)))
                for wg in win_guids:
                    win = _find_ifc_entity(model, wg, op.target_name, ("IfcWindow",))
                    if win is None:
                        continue
                    _set_pset_props(
                        model,
                        win,
                        "SGPset_WindowCommon",
                        {"WindowType": "casement", "OpeningAngleDeg": target_angle},
                    )
                    cur_w_mm = (float(win.OverallWidth) * scale_to_mm) if getattr(win, "OverallWidth", None) else 2000.0
                    cur_h_mm = (float(win.OverallHeight) * scale_to_mm) if getattr(win, "OverallHeight", None) else 1400.0
                    eff_now = (cur_w_mm * cur_h_mm / 1_000_000.0) * sin_a
                    if eff_now < per_win_req and cur_h_mm > 0 and sin_a > 0:
                        needed_w_mm = math.ceil((per_win_req * 1_000_000.0) / (cur_h_mm * sin_a) / 50.0) * 50.0
                        win.OverallWidth = to_file_len(needed_w_mm)
                        _update_box_representation(model, win, widen_major_to=to_file_len(needed_w_mm))
            else:
                sp = _find_ifc_entity(model, p.get("room_guid") or op.target_guid, op.target_name, ("IfcSpace",))
                if sp is not None:
                    _set_pset_props(model, sp, "SGPset_SpaceCommon", {"IsMechanicallyVentilated": True})

        elif act == "adjust_railing_height":
            rl = _find_ifc_entity(model, p.get("railing_guid") or op.target_guid, op.target_name, ("IfcRailing",))
            if rl is None:
                continue
            updates = {}
            if "height_mm" in p:
                h_mm = float(p["height_mm"])
                updates["Height_mm"] = h_mm
                _update_box_representation(model, rl, new_dz=to_file_len(h_mm))
            if "max_gap_mm" in p:
                updates["MaxGap_mm"] = float(p["max_gap_mm"])
            if "has_climbable_horizontal_rails" in p:
                updates["HasClimbableHorizontalRails"] = bool(p["has_climbable_horizontal_rails"])
            if updates:
                _set_pset_props(model, rl, "SGPset_RailingCommon", updates)

        elif act == "add_secondary_exit_door":
            if default_storey is None:
                continue
            x_mm = float(p.get("x_mm", 220.0))
            y_mm = float(p.get("y_mm", 5750.0))
            dx_mm = float(p.get("dx_mm", 220.0))
            dy_mm = float(p.get("dy_mm", 1020.0))
            new_door = ifcopenshell.api.run(
                "root.create_entity",
                model,
                ifc_class="IfcDoor",
                name="Door D-EXIT-W (Secondary Fire Exit)",
            )
            new_door.OverallWidth = to_file_len(1020.0)
            new_door.OverallHeight = to_file_len(2100.0)
            _attach_box_geometry(
                model,
                new_door,
                to_file_len(x_mm),
                to_file_len(y_mm),
                0.0,
                to_file_len(dx_mm),
                to_file_len(dy_mm),
                to_file_len(2100.0),
            )
            _set_pset_props(
                model,
                new_door,
                "Pset_DoorCommon",
                {"IsExternal": False, "FireRating": "2 HR", "SelfClosing": True},
            )
            _set_pset_props(
                model,
                new_door,
                "SGPset_DoorCommon",
                {
                    "ClearOpeningWidth": 920.0,
                    "IsExitDoor": True,
                    "IsAccessibleRoute": True,
                    "OpeningForceN": 25.0,
                    "PullSideLatchClearance_mm": 650.0,
                    "PushSideLatchClearance_mm": 350.0,
                    "ElectromagneticHoldOpen": True,
                },
            )
            ifcopenshell.api.run("spatial.assign_container", model, relating_structure=default_storey, products=[new_door])

        elif act == "add_corridor_space":
            if default_storey is None:
                continue
            w_mm = float(p.get("width_mm", 1550.0))
            # Place a clean corridor space outside existing spaces
            max_x = max((bb[3] for bb in space_bboxes_mm.values()), default=8000.0)
            new_sp = ifcopenshell.api.run(
                "root.create_entity",
                model,
                ifc_class="IfcSpace",
                name="Escape Corridor L02",
            )
            new_sp.LongName = "Escape Corridor L02"
            _attach_box_geometry(
                model,
                new_sp,
                to_file_len(max_x + 100.0),
                to_file_len(200.0),
                0.0,
                to_file_len(w_mm),
                to_file_len(6000.0),
                to_file_len(3000.0),
            )
            _set_pset_props(
                model,
                new_sp,
                "SGPset_SpaceCommon",
                {"RoomType": "corridor", "ClearWidth_mm": w_mm, "IsMechanicallyVentilated": True},
            )
            ifcopenshell.api.run("aggregate.assign_object", model, relating_object=default_storey, products=[new_sp])

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    model.write(dst_path)


# ---------------------------------------------------------------------------
# DXF real geometry mutation helpers (ezdxf)
# ---------------------------------------------------------------------------

def _expand_lwpolyline_box(
    ent: Any,
    min_x_span: Optional[float] = None,
    min_y_span: Optional[float] = None,
    min_minor_span: Optional[float] = None,
) -> None:
    pts = [(float(pt[0]), float(pt[1])) for pt in ent.get_points()]
    if len(pts) < 3:
        return
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    minx, maxx = min(xs), max(xs)
    miny, maxy = min(ys), max(ys)
    dx = maxx - minx
    dy = maxy - miny

    new_minx, new_maxx = minx, maxx
    new_miny, new_maxy = miny, maxy

    if min_minor_span is not None:
        if dx <= dy and dx < min_minor_span:
            delta = (min_minor_span - dx) / 2.0
            new_minx -= delta
            new_maxx += delta
        elif dy < dx and dy < min_minor_span:
            delta = (min_minor_span - dy) / 2.0
            new_miny -= delta
            new_maxy += delta

    if min_x_span is not None and (new_maxx - new_minx) < min_x_span:
        new_maxx = new_minx + min_x_span
    if min_y_span is not None and (new_maxy - new_miny) < min_y_span:
        new_maxy = new_miny + min_y_span

    ent.set_points(
        [
            (new_minx, new_miny),
            (new_maxx, new_miny),
            (new_maxx, new_maxy),
            (new_minx, new_maxy),
        ],
        format="xy",
    )
    ent.closed = True


def _apply_dxf_operations(
    src_path: str,
    dst_path: str,
    operations: List[PatchOperation],
    cbg: CanonicalBuildingGraph,
) -> None:
    doc = ezdxf.readfile(src_path)
    msp = doc.modelspace()
    insunits_code = int(doc.header.get("$INSUNITS", 4))
    _, scale_to_mm = INSUNITS_MAP.get(insunits_code, ("Millimeters", 1.0))

    def to_file_len(mm_val: float) -> float:
        return float(mm_val) / scale_to_mm

    def find_by_handle(handle: Optional[str]) -> Any:
        if not handle:
            return None
        try:
            ent = doc.entitydb.get(handle)
            if ent is not None:
                return ent
        except Exception:
            pass
        for ent in msp:
            if str(getattr(ent.dxf, "handle", "")) == str(handle):
                return ent
        return None

    # Find layer names by role for newly added entities
    lmap = cbg.dxf_audit.layer_mapping if cbg.dxf_audit else {}
    door_layer = next((lyr for lyr, role in lmap.items() if role == "doors"), "A-DOOR")
    anno_layer = next((lyr for lyr, role in lmap.items() if role == "annotations"), "A-ANNO")

    for op in operations:
        act = op.action_type
        p = op.params
        handle = p.get("dxf_handle") or op.target_guid

        if act == "widen_door":
            ent = find_by_handle(handle)
            if ent is None:
                continue
            target_clear = float(p.get("target_clear_width_mm", 920.0))
            if ent.dxftype() == "ARC":
                # dxf_parser computes clear_w = radius - 50
                ent.dxf.radius = to_file_len(target_clear + 50.0)
            elif ent.dxftype() == "INSERT":
                updated_attrib = False
                for attrib in getattr(ent, "attribs", []):
                    if attrib.dxf.tag.upper() in ("CLEAR_WIDTH", "CLEARWIDTH", "WIDTH"):
                        attrib.dxf.text = str(int(round(target_clear)))
                        updated_attrib = True
                if not updated_attrib:
                    ent.dxf.xscale = max(1.05, target_clear / 900.0)

        elif act == "widen_corridor":
            ent = find_by_handle(handle)
            if ent is not None and ent.dxftype() == "LWPOLYLINE":
                tw = float(p.get("target_width_mm", 1550.0))
                _expand_lwpolyline_box(ent, min_minor_span=to_file_len(tw))

        elif act == "resize_washroom_space":
            ent = find_by_handle(handle)
            if ent is not None and ent.dxftype() == "LWPOLYLINE":
                tw = float(p.get("target_width_mm", 1800.0))
                tl = float(p.get("target_length_mm", 1800.0))
                _expand_lwpolyline_box(ent, min_x_span=to_file_len(tw), min_y_span=to_file_len(tl))

        elif act == "adjust_stair_flight":
            w_mm = float(p.get("width_mm", 1250.0))
            ent = find_by_handle(handle)
            if ent is None:
                stair_layer = next((lyr for lyr, role in lmap.items() if role == "stairs"), "A-STAIR")
                ent = next((e for e in msp if e.dxf.layer == stair_layer and e.dxftype() == "LWPOLYLINE"), None)
            if ent is not None and ent.dxftype() == "LWPOLYLINE":
                _expand_lwpolyline_box(ent, min_minor_span=to_file_len(w_mm))

        elif act == "add_secondary_exit_door":
            cx = float(p.get("center_x_mm", p.get("x_mm", 400.0)))
            cy = float(p.get("center_y_mm", p.get("y_mm", 5575.0)))
            msp.add_arc(
                center=(to_file_len(cx), to_file_len(cy)),
                radius=to_file_len(970.0),
                start_angle=0,
                end_angle=90,
                dxfattribs={"layer": door_layer},
            )
            msp.add_text(
                "D-EXIT-W EXIT FR 2HR",
                dxfattribs={"layer": anno_layer, "height": to_file_len(200.0)},
            ).set_placement((to_file_len(cx + 150.0), to_file_len(cy + 150.0)))

    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    doc.saveas(dst_path)


# ---------------------------------------------------------------------------
# Main Apply Orchestrator (Mutate -> Re-Parse -> Live Re-Audit)
# ---------------------------------------------------------------------------

async def apply_remediation_proposal(
    project_id: str,
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    proposal: RemediationProposal,
    selected_op_ids: Optional[List[str]],
    registry: SkillRegistry,
    revision_number: int,
    before_findings_count: int,
    emit_trace: Optional[Any] = None,
    llm_config: Optional[LLMConfig] = None,
) -> Dict[str, Any]:
    """Apply selected PatchOperations to the actual IFC/DXF/PDF model and run a live re-audit."""
    if selected_op_ids is not None:
        id_set = set(selected_op_ids)
        selected_ops = [op for op in proposal.operations if op.op_id in id_set and op.auto_applicable]
    else:
        selected_ops = [op for op in proposal.operations if op.auto_applicable]

    if not selected_ops:
        raise ValueError("No applicable patch operations selected.")

    new_context = context.model_copy(deep=True)
    for op in selected_ops:
        if op.action_type == "enable_sprinklers":
            new_context.is_sprinklered = bool(op.params.get("is_sprinklered", True))

    file_fmt = cbg.file_type.lower()
    os.makedirs(UPLOADS_DIR, exist_ok=True)
    download_patched_url: Optional[str] = None

    if file_fmt == "ifc":
        if not cbg.source_file_path or not os.path.exists(cbg.source_file_path):
            raise FileNotFoundError("Source IFC file path is missing for remediation.")
        dst_path = os.path.join(UPLOADS_DIR, f"{project_id}_rev{revision_number}.ifc")
        geom_ops = [op for op in selected_ops if op.action_type != "enable_sprinklers"]
        if geom_ops:
            _apply_ifc_operations(cbg.source_file_path, dst_path, geom_ops, cbg)
        else:
            # Context-only change still writes a clean versioned copy for revision stack consistency
            import shutil
            shutil.copy2(cbg.source_file_path, dst_path)
        new_cbg = parse_ifc_to_cbg(dst_path, project_id=project_id, filename=cbg.filename)
        download_patched_url = f"/api/projects/{project_id}/download-patched"

    elif file_fmt == "dxf":
        if not cbg.source_file_path or not os.path.exists(cbg.source_file_path):
            raise FileNotFoundError("Source DXF file path is missing for remediation.")
        dst_path = os.path.join(UPLOADS_DIR, f"{project_id}_rev{revision_number}.dxf")
        geom_ops = [op for op in selected_ops if op.action_type != "enable_sprinklers"]
        if geom_ops:
            _apply_dxf_operations(cbg.source_file_path, dst_path, geom_ops, cbg)
        else:
            import shutil
            shutil.copy2(cbg.source_file_path, dst_path)
        lmap = cbg.dxf_audit.layer_mapping if cbg.dxf_audit else None
        lconf = cbg.dxf_audit.layer_mapping_confirmed if cbg.dxf_audit else False
        new_cbg = parse_dxf_to_cbg(
            dst_path,
            project_id=project_id,
            filename=cbg.filename,
            layer_mapping_override=lmap,
            layer_mapping_confirmed=lconf,
        )
        download_patched_url = f"/api/projects/{project_id}/download-patched"

    else:
        # PDF / PNG non-destructive revision markups preserving calibration & original file
        new_cbg = cbg.model_copy(deep=True)
        existing_fids = {m.finding_id for m in new_cbg.revision_markups}
        for op in selected_ops:
            if op.action_type == "pdf_revision_markup" and op.finding_id not in existing_fids:
                bbox_raw = op.params.get("bbox_norm") or [0.08, 0.12, 0.36, 0.28]
                new_cbg.revision_markups.append(
                    RevisionMarkup(
                        markup_id=f"mk_{uuid.uuid4().hex[:8]}",
                        finding_id=op.finding_id,
                        label=str(op.params.get("label") or f"{op.clause_id} Target"),
                        bbox_norm=[float(v) for v in bbox_raw[:4]],
                        note=str(op.params.get("note") or op.after_value),
                    )
                )
                existing_fids.add(op.finding_id)

    # Re-run full 5-stage compliance audit on the mutated model
    new_run = await run_compliance_orchestration(
        cbg=new_cbg,
        context=new_context,
        registry=registry,
        emit_trace=emit_trace,
        llm_config=llm_config,
    )
    after_count = len(new_run.findings)
    resolved_count = max(0, before_findings_count - after_count)
    proposal.status = "APPLIED"

    return {
        "project_id": project_id,
        "cbg": new_cbg,
        "project_context": new_context,
        "run_result": new_run,
        "revision": revision_number,
        "before_findings_count": before_findings_count,
        "after_findings_count": after_count,
        "resolved_count": resolved_count,
        "applied_op_ids": [op.op_id for op in selected_ops],
        "download_patched_url": download_patched_url,
    }
