"""SCDF Fire Code 2023 Travel Distance Checker (Cl. 2.2.6 & Table 2.2A).

Builds a 400 mm inward wall-offset navigation graph per storey using Shapely and
NetworkX, evaluates one-way vs two-way limits from table_2_2a_travel.json,
applies the 2/3 direct distance rule for open-plan spaces, and returns world
polylines for 2D/3D canvas rendering.
"""
from __future__ import annotations

import math
import uuid
from typing import Any, Dict, List, Optional, Tuple

import networkx as nx
from shapely.geometry import LineString, Point, Polygon

from app.schemas.cbg import CanonicalBuildingGraph, ElementRef, RoomNode, SourcePrecision
from app.schemas.finding import ComplianceFinding, ProjectContext, Severity, VerificationTier


def _verification_tier_for_precision(precision: SourcePrecision, confirmed: bool) -> VerificationTier:
    if precision == SourcePrecision.BIM_EXACT:
        return VerificationTier.TIER1_DETERMINISTIC
    if precision in (SourcePrecision.CAD_LAYERED, SourcePrecision.PDF_VECTOR_CALIBRATED) and confirmed:
        return VerificationTier.TIER2_HUMAN_CONFIRMED_2D
    return VerificationTier.TIER2_VISUAL_FLAG


def _most_remote_point_in_room(room: RoomNode, target_pt: Tuple[float, float], wall_offset_mm: float) -> Tuple[float, float]:
    """Return the most remote corner inside the room buffered inward by wall_offset_mm."""
    if len(room.polygon_mm) < 3:
        return target_pt
    poly = Polygon(room.polygon_mm)
    if not poly.is_valid or poly.area <= 0:
        return target_pt
    inset = poly.buffer(-wall_offset_mm, join_style=2)
    candidate_poly = inset if (not inset.is_empty and inset.area > 0) else poly
    coords: List[Tuple[float, float]] = []
    if candidate_poly.geom_type == "Polygon":
        coords = list(candidate_poly.exterior.coords)
    elif candidate_poly.geom_type == "MultiPolygon":
        for g in candidate_poly.geoms:
            coords.extend(list(g.exterior.coords))
    if not coords:
        c = poly.centroid
        return (round(c.x, 1), round(c.y, 1))
    best = max(coords, key=lambda p: math.hypot(p[0] - target_pt[0], p[1] - target_pt[1]))
    return (round(best[0], 1), round(best[1], 1))


def _build_storey_navgraph(
    storey: Any,
    wall_offset_mm: float,
) -> Tuple[nx.Graph, Dict[str, Tuple[float, float]], List[str]]:
    """Construct a 400mm wall-offset navigation graph across rooms, corridors, and door portals."""
    g = nx.Graph()
    node_coords: Dict[str, Tuple[float, float]] = {}
    exit_node_ids: List[str] = []

    def add_pt(nid: str, x: float, y: float, kind: str = "waypoint") -> None:
        pt = (round(x, 1), round(y, 1))
        node_coords[nid] = pt
        g.add_node(nid, pos=pt, kind=kind)

    def connect(a: str, b: str) -> None:
        pa, pb = node_coords[a], node_coords[b]
        dist = math.hypot(pa[0] - pb[0], pa[1] - pb[1])
        g.add_edge(a, b, weight=dist)

    room_nav_nodes: Dict[str, List[str]] = {}

    for rm in storey.rooms:
        if len(rm.polygon_mm) < 3:
            continue
        poly = Polygon(rm.polygon_mm)
        if not poly.is_valid or poly.area <= 0:
            continue
        minx, miny, maxx, maxy = poly.bounds
        c = poly.centroid
        cid = f"room_center:{rm.id}"
        add_pt(cid, c.x, c.y, kind="room")
        room_nav_nodes[rm.id] = [cid]

        if rm.is_exit_stair or rm.is_exit_discharge or rm.room_type == "staircase":
            exit_node_ids.append(cid)

        # For elongated corridors, sample centerline spine points spaced at most 2000mm
        # maintaining at least wall_offset_mm clearance from walls.
        dx = maxx - minx
        dy = maxy - miny
        if rm.room_type == "corridor" or max(dx, dy) > 4000.0:
            spine_ids: List[str] = []
            if dx >= dy:
                ymid = 0.5 * (miny + maxy)
                x_start = minx + min(wall_offset_mm, dx * 0.25)
                x_end = maxx - min(wall_offset_mm, dx * 0.25)
                steps = max(2, int(math.ceil((x_end - x_start) / 2000.0)))
                for i in range(steps + 1):
                    px = x_start + (x_end - x_start) * (i / steps)
                    nid = f"spine:{rm.id}:{i}"
                    add_pt(nid, px, ymid, kind="corridor_spine")
                    spine_ids.append(nid)
            else:
                xmid = 0.5 * (minx + maxx)
                y_start = miny + min(wall_offset_mm, dy * 0.25)
                y_end = maxy - min(wall_offset_mm, dy * 0.25)
                steps = max(2, int(math.ceil((y_end - y_start) / 2000.0)))
                for i in range(steps + 1):
                    py = y_start + (y_end - y_start) * (i / steps)
                    nid = f"spine:{rm.id}:{i}"
                    add_pt(nid, xmid, py, kind="corridor_spine")
                    spine_ids.append(nid)

            for i in range(len(spine_ids) - 1):
                connect(spine_ids[i], spine_ids[i + 1])
            for sid in spine_ids:
                room_nav_nodes[rm.id].append(sid)
            # Link room centroid to nearest spine node
            nearest = min(
                spine_ids,
                key=lambda s: math.hypot(node_coords[s][0] - c.x, node_coords[s][1] - c.y),
            )
            connect(cid, nearest)

    # Add door portals connecting rooms
    for door in storey.doors:
        did = f"door:{door.id}"
        dx, dy = door.position_mm[0], door.position_mm[1]
        add_pt(did, dx, dy, kind="door")
        if door.is_exit_door:
            exit_node_ids.append(did)

        connected = list(door.connects_room_ids)
        if not connected:
            dpt = Point(dx, dy)
            for rm in storey.rooms:
                if len(rm.polygon_mm) >= 3:
                    poly = Polygon(rm.polygon_mm)
                    if poly.distance(dpt) <= 800.0:
                        connected.append(rm.id)

        for rid in connected:
            candidates = room_nav_nodes.get(rid, [])
            if candidates:
                nearest = min(
                    candidates,
                    key=lambda n: math.hypot(node_coords[n][0] - dx, node_coords[n][1] - dy),
                )
                connect(did, nearest)

    # Also add exit staircase flight centers as exit nodes if no exit doors matched
    for sf in storey.stair_flights:
        if sf.is_exit_stair:
            sid = f"stair:{sf.id}"
            sx, sy = sf.position_mm[0], sf.position_mm[1]
            add_pt(sid, sx, sy, kind="exit_stair")
            exit_node_ids.append(sid)
            # Connect to nearest door or room node within 2500mm
            best_other = None
            best_d = 2500.0
            for nid, pt in node_coords.items():
                if nid == sid:
                    continue
                d = math.hypot(pt[0] - sx, pt[1] - sy)
                if d < best_d:
                    best_d = d
                    best_other = nid
            if best_other:
                connect(sid, best_other)

    return g, node_coords, list(dict.fromkeys(exit_node_ids))


def run_check(
    cbg: CanonicalBuildingGraph,
    context: ProjectContext,
    skill_pack: Any,
    run_id: str,
) -> Dict[str, Any]:
    """Run SCDF Fire Code 2023 Cl. 2.2.6 travel distance analysis."""
    table = skill_pack.tables["table_2_2a_travel"]
    pg_row = table["purpose_groups"].get(context.purpose_group, table["purpose_groups"]["PG_IV"])
    wall_offset_mm = float(table.get("wall_offset_mm", 400.0))
    direct_factor = float(table.get("direct_distance_factor", 0.6667))

    one_way_limit_m = (
        float(pg_row["one_way_sprinklered_m"])
        if context.is_sprinklered
        else float(pg_row["one_way_unsprinklered_m"])
    )
    two_way_limit_m = (
        float(pg_row["two_way_sprinklered_m"])
        if context.is_sprinklered
        else float(pg_row["two_way_unsprinklered_m"])
    )
    sprinkler_label = "Sprinklered" if context.is_sprinklered else "Non-Sprinklered"

    findings: List[ComplianceFinding] = []
    exemptions: List[ComplianceFinding] = []
    travel_paths: List[Dict[str, Any]] = []
    tier = _verification_tier_for_precision(cbg.source_precision, cbg.topology_confirmed)

    # Check if IfcSpace corridor data is missing on BIM models
    if cbg.file_type == "ifc" and cbg.ifc_space_audit and not cbg.ifc_space_audit.has_corridor_space:
        findings.append(
            ComplianceFinding(
                finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                run_id=run_id,
                agency="SCDF",
                skill_id=skill_pack.skill_id,
                skill_version=skill_pack.version,
                code_edition=skill_pack.active_edition_label(context.target_submission_date),
                clause_id="FC2023-CL-2.2.6",
                table_ref="FC2023-TABLE-2.2A",
                severity=Severity.WARNING,
                verification_tier=VerificationTier.TIER3_MISSING_DATA,
                measured_value="Missing corridor IfcSpace",
                required_threshold=f"<= {one_way_limit_m:.1f} m one-way / <= {two_way_limit_m:.1f} m two-way",
                element_refs=[],
                summary="Corridor IfcSpace is missing from the BIM model; deterministic fire escape navmesh cannot verify continuous travel paths.",
                suggested_fixes=[
                    "Model enclosed IfcSpace rooms for all escape corridors and lobbies before CORENET X submission.",
                    "Re-export IFC4 with Room/Space boundary geometry enabled.",
                ],
            )
        )

    for storey in cbg.storeys:
        if not storey.rooms:
            continue
        g, node_coords, exit_nodes = _build_storey_navgraph(storey, wall_offset_mm)
        if not exit_nodes:
            continue

        # Determine distinct exit clusters (stairs separated by > 3000mm represent distinct exit routes)
        distinct_exits: List[str] = []
        for en in exit_nodes:
            pe = node_coords[en]
            if all(math.hypot(pe[0] - node_coords[o][0], pe[1] - node_coords[o][1]) > 3000.0 for o in distinct_exits):
                distinct_exits.append(en)
        has_two_way = len(distinct_exits) >= 2

        for rm in storey.rooms:
            if rm.is_exit_stair or rm.is_exit_discharge or rm.room_type in ("staircase", "corridor"):
                continue
            start_nid = f"room_center:{rm.id}"
            if start_nid not in g:
                continue

            # Find shortest path to each reachable exit
            best_path_nodes: Optional[List[str]] = None
            best_len_mm: Optional[float] = None
            reachable_distinct = 0

            for ex in distinct_exits:
                try:
                    path = nx.shortest_path(g, source=start_nid, target=ex, weight="weight")
                    plen = nx.shortest_path_length(g, source=start_nid, target=ex, weight="weight")
                    reachable_distinct += 1
                    if best_len_mm is None or plen < best_len_mm:
                        best_len_mm = plen
                        best_path_nodes = path
                except nx.NetworkXNoPath:
                    continue

            if not best_path_nodes or best_len_mm is None:
                continue

            # Add segment from the room's most remote corner (400mm inset) to room's first door/centroid
            first_exit_step = node_coords[best_path_nodes[1]] if len(best_path_nodes) > 1 else node_coords[best_path_nodes[0]]
            remote_pt = _most_remote_point_in_room(rm, first_exit_step, wall_offset_mm)
            centroid_pt = node_coords[start_nid]

            # Build polyline: remote_pt -> (if path starts at room_center, replace room_center with remote_pt->door if closer)
            poly_pts: List[List[float]] = [[remote_pt[0], remote_pt[1]]]
            for nid in best_path_nodes[1:]:
                p = node_coords[nid]
                poly_pts.append([p[0], p[1]])

            # Recompute exact polyline distance in mm
            total_mm = 0.0
            for i in range(len(poly_pts) - 1):
                total_mm += math.hypot(
                    poly_pts[i + 1][0] - poly_pts[i][0],
                    poly_pts[i + 1][1] - poly_pts[i][1],
                )
            total_m = round(total_mm / 1000.0, 2)

            # Determine one-way vs two-way (a dead-end room with only 1 door into a single-ended corridor or 1 distinct exit is one-way)
            is_one_way = (not has_two_way) or (reachable_distinct < 2)
            # Also check if room is open-plan (apply 2/3 direct distance rule!)
            if rm.is_open_plan:
                base_limit = two_way_limit_m if not is_one_way else one_way_limit_m
                direct_limit_m = round(base_limit * direct_factor, 2)
                exit_pt = poly_pts[-1]
                direct_m = round(math.hypot(exit_pt[0] - remote_pt[0], exit_pt[1] - remote_pt[1]) / 1000.0, 2)
                is_fail = direct_m > direct_limit_m
                travel_paths.append(
                    {
                        "room_id": rm.id,
                        "room_name": rm.name,
                        "storey_name": storey.name,
                        "mode": "open_plan_direct_2_3",
                        "distance_m": direct_m,
                        "limit_m": direct_limit_m,
                        "compliant": not is_fail,
                        "polyline_world_mm": [[remote_pt[0], remote_pt[1]], [exit_pt[0], exit_pt[1]]],
                    }
                )
                if is_fail:
                    findings.append(
                        ComplianceFinding(
                            finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                            run_id=run_id,
                            agency="SCDF",
                            skill_id=skill_pack.skill_id,
                            skill_version=skill_pack.version,
                            code_edition=skill_pack.active_edition_label(context.target_submission_date),
                            clause_id="FC2023-CL-2.2.6-DIRECT",
                            table_ref="FC2023-TABLE-2.2A",
                            severity=Severity.CRITICAL,
                            verification_tier=tier,
                            measured_value=f"{direct_m:.1f} m (direct distance)",
                            required_threshold=f"<= {direct_limit_m:.1f} m (2/3 of {base_limit:.1f} m, {pg_row['label']}, {sprinkler_label})",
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
                                    point_world_mm=[remote_pt[0], remote_pt[1], storey.elevation_mm],
                                    path_polyline_world_mm=[[remote_pt[0], remote_pt[1]], [exit_pt[0], exit_pt[1]]],
                                )
                            ],
                            summary=f"Open-plan direct distance from {rm.name} ({direct_m:.1f} m) exceeds the 2/3 direct distance limit of {direct_limit_m:.1f} m.",
                            suggested_fixes=[
                                f"Add a second exit staircase to establish two-way travel or shorten the open-plan span by {direct_m - direct_limit_m:.1f} m.",
                                "If the building is protected with an automatic sprinkler system, enable Sprinklered in Project Context to evaluate against the sprinklered Table 2.2A limit.",
                            ],
                        )
                    )
                continue

            limit_m = one_way_limit_m if is_one_way else two_way_limit_m
            mode_label = "One-Way" if is_one_way else "Two-Way"
            is_fail = total_m > limit_m

            travel_paths.append(
                {
                    "room_id": rm.id,
                    "room_name": rm.name,
                    "storey_name": storey.name,
                    "mode": "one_way" if is_one_way else "two_way",
                    "distance_m": total_m,
                    "limit_m": limit_m,
                    "compliant": not is_fail,
                    "polyline_world_mm": poly_pts,
                }
            )

            if is_fail:
                excess_m = round(total_m - limit_m, 2)
                findings.append(
                    ComplianceFinding(
                        finding_id=f"fnd_{uuid.uuid4().hex[:8]}",
                        run_id=run_id,
                        agency="SCDF",
                        skill_id=skill_pack.skill_id,
                        skill_version=skill_pack.version,
                        code_edition=skill_pack.active_edition_label(context.target_submission_date),
                        clause_id="FC2023-CL-2.2.6",
                        table_ref="FC2023-TABLE-2.2A",
                        severity=Severity.CRITICAL,
                        verification_tier=tier,
                        measured_value=f"{total_m:.1f} m",
                        required_threshold=f"<= {limit_m:.1f} m ({pg_row['label']}, {sprinkler_label}, {mode_label})",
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
                                point_world_mm=[remote_pt[0], remote_pt[1], storey.elevation_mm],
                                path_polyline_world_mm=poly_pts,
                            )
                        ],
                        summary=f"{mode_label} travel path from {rm.name} ({total_m:.1f} m) exceeds the {limit_m:.1f} m {sprinkler_label.lower()} limit by {excess_m:.1f} m.",
                        suggested_fixes=[
                            "Provide a second remote exit staircase to convert the dead-end corridor into two-way escape travel.",
                            f"Relocate the furthest room door or partition at least {excess_m + 0.5:.1f} m closer to the exit staircase.",
                            "If the building is fully sprinklered, toggle Sprinklered in Project Context to evaluate against the higher Table 2.2A threshold.",
                        ],
                    )
                )

    return {
        "findings": findings,
        "exemptions": exemptions,
        "travel_paths": travel_paths,
    }
