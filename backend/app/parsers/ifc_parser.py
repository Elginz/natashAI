"""Deterministic IFC4 / IFC-SG parser with 3-step clear door resolver,
IfcSpace completeness audit, BVH stair headroom raycasting, and lightweight
server-side 3D mesh extraction.
"""
from __future__ import annotations

import math
import os
from typing import Any, Dict, List, Optional, Tuple

import ifcopenshell
import ifcopenshell.geom
import ifcopenshell.util.element as ifc_element
import ifcopenshell.util.placement as ifc_placement
import ifcopenshell.util.unit as ifc_unit
from shapely.geometry import Point, Polygon

from app.schemas.cbg import (
    CanonicalBuildingGraph,
    DoorNode,
    IfcSpaceAudit,
    MeshPart,
    RailingNode,
    RampFlightNode,
    RoomNode,
    SourcePrecision,
    StairFlightNode,
    StoreyData,
    WallSegment,
    WindowNode,
)

IFC_TYPE_STYLES: Dict[str, Tuple[str, float]] = {
    "IfcSlab": ("#cbd5e1", 1.0),
    "IfcWall": ("#94a3b8", 0.72),
    "IfcWallStandardCase": ("#94a3b8", 0.72),
    "IfcDoor": ("#d97706", 0.96),
    "IfcWindow": ("#0284c7", 0.55),
    "IfcStair": ("#475569", 0.95),
    "IfcStairFlight": ("#475569", 0.95),
    "IfcRamp": ("#0891b2", 0.92),
    "IfcRampFlight": ("#0891b2", 0.92),
    "IfcRailing": ("#334155", 0.98),
    "IfcColumn": ("#64748b", 0.95),
    "IfcBeam": ("#64748b", 0.90),
}


def _safe_float(val: Any) -> Optional[float]:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _safe_bool(val: Any, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        low = val.strip().lower()
        if low in {"true", "1", "yes", "y"}:
            return True
        if low in {"false", "0", "no", "n"}:
            return False
    return default


def _parse_float_list(val: Any) -> List[float]:
    if val is None:
        return []
    if isinstance(val, (list, tuple)):
        out = []
        for item in val:
            f = _safe_float(item)
            if f is not None:
                out.append(f)
        return out
    if isinstance(val, str):
        out = []
        for tok in val.replace(";", ",").split(","):
            f = _safe_float(tok.strip())
            if f is not None:
                out.append(f)
        return out
    return []


def _get_original_length_unit(model: ifcopenshell.file) -> str:
    try:
        projects = model.by_type("IfcProject")
        if not projects:
            return "UNKNOWN"
        units_ctx = projects[0].UnitsInContext
        if not units_ctx:
            return "UNKNOWN"
        for u in units_ctx.Units:
            if getattr(u, "UnitType", None) == "LENGTHUNIT":
                prefix = getattr(u, "Prefix", None) or ""
                name = getattr(u, "Name", None) or "METRE"
                return f"{prefix}{name}".upper()
    except Exception:
        pass
    return "UNKNOWN"


def _get_psets_flat(entity: Any) -> Dict[str, Dict[str, Any]]:
    try:
        return ifc_element.get_psets(entity) or {}
    except Exception:
        return {}


def _find_prop(
    psets: Dict[str, Dict[str, Any]],
    prop_names: List[str],
    pset_prefixes: Optional[List[str]] = None,
) -> Tuple[Optional[Any], Optional[str]]:
    for pset_name, props in psets.items():
        if not isinstance(props, dict):
            continue
        if pset_prefixes and not any(
            pset_name.startswith(pref) for pref in pset_prefixes
        ):
            continue
        for key in prop_names:
            if key in props and props[key] is not None:
                return props[key], pset_name
    return None, None


def _get_storey_name(entity: Any, default_storey: str) -> str:
    try:
        container = ifc_element.get_container(entity)
        while container is not None:
            if container.is_a("IfcBuildingStorey"):
                return container.Name or default_storey
            container = ifc_element.get_aggregate(container)
        agg = ifc_element.get_aggregate(entity)
        while agg is not None:
            if agg.is_a("IfcBuildingStorey"):
                return agg.Name or default_storey
            cont = ifc_element.get_container(agg)
            if cont and cont.is_a("IfcBuildingStorey"):
                return cont.Name or default_storey
            agg = ifc_element.get_aggregate(agg)
    except Exception:
        pass
    return default_storey


def _get_entity_origin_mm(entity: Any, scale_to_mm: float) -> List[float]:
    try:
        placement = getattr(entity, "ObjectPlacement", None)
        if placement is not None:
            mat = ifc_placement.get_local_placement(placement)
            return [
                round(float(mat[0][3]) * scale_to_mm, 2),
                round(float(mat[1][3]) * scale_to_mm, 2),
                round(float(mat[2][3]) * scale_to_mm, 2),
            ]
    except Exception:
        pass
    return [0.0, 0.0, 0.0]


def _extract_shape_mesh_mm(
    entity: Any, geom_settings: Any
) -> Tuple[List[float], List[int], Optional[List[float]]]:
    """Tessellate an IFC entity to flat vertices (in mm), triangle indices, and bbox_mm.

    IfcOpenShell geometry outputs SI meters by default, so we multiply by 1000.0
    to keep all Canonical Building Graph coordinates uniformly in millimeters.
    """
    try:
        shape = ifcopenshell.geom.create_shape(geom_settings, entity)
        verts_m = shape.geometry.verts
        faces = shape.geometry.faces
        if not verts_m or not faces:
            return [], [], None

        # Apply world placement matrix (shape.transformation.matrix is 4x4 column-major or flat 16 in m)
        mat = shape.transformation.matrix
        # ifcopenshell >=0.8 returns tuple of 16 floats or 4x4 matrix
        if hasattr(mat, "data"):
            m = list(mat.data)
        else:
            m = [float(x) for x in mat]

        verts_mm: List[float] = []
        minx = miny = minz = float("inf")
        maxx = maxy = maxz = float("-inf")

        # Determine whether matrix is 4x4 row-major (translation at 3,7,11) or column-major (12,13,14)
        # In ifcopenshell 0.8+, matrix is 4x4 row-major tuple of 16 floats: m[0..3], m[4..7], m[8..11], m[12..15]
        # Wait: when settings.USE_WORLD_COORDS is True, transformation is identity and verts are already world!
        use_world = False
        try:
            use_world = bool(geom_settings.get("use-world-coords"))
        except Exception:
            use_world = True

        if use_world or len(m) != 16:
            for i in range(0, len(verts_m), 3):
                x = round(float(verts_m[i]) * 1000.0, 1)
                y = round(float(verts_m[i + 1]) * 1000.0, 1)
                z = round(float(verts_m[i + 2]) * 1000.0, 1)
                verts_mm.extend([x, y, z])
                minx = min(minx, x)
                miny = min(miny, y)
                minz = min(minz, z)
                maxx = max(maxx, x)
                maxy = max(maxy, y)
                maxz = max(maxz, z)
        else:
            for i in range(0, len(verts_m), 3):
                vx, vy, vz = float(verts_m[i]), float(verts_m[i + 1]), float(verts_m[i + 2])
                wx = (m[0] * vx + m[1] * vy + m[2] * vz + m[3]) * 1000.0
                wy = (m[4] * vx + m[5] * vy + m[6] * vz + m[7]) * 1000.0
                wz = (m[8] * vx + m[9] * vy + m[10] * vz + m[11]) * 1000.0
                x, y, z = round(wx, 1), round(wy, 1), round(wz, 1)
                verts_mm.extend([x, y, z])
                minx = min(minx, x)
                miny = min(miny, y)
                minz = min(minz, z)
                maxx = max(maxx, x)
                maxy = max(maxy, y)
                maxz = max(maxz, z)

        if not math.isfinite(minx):
            return [], [], None
        bbox = [round(minx, 1), round(miny, 1), round(minz, 1), round(maxx, 1), round(maxy, 1), round(maxz, 1)]
        return verts_mm, [int(f) for f in faces], bbox
    except Exception:
        return [], [], None


def _resolve_door_clear_width_mm(
    door: Any,
    psets: Dict[str, Dict[str, Any]],
    scale_to_mm: float,
) -> Tuple[Optional[float], Optional[float], Optional[float], Optional[float], str]:
    """3-step 90-degree clear opening width resolver.

    Returns (overall_width_mm, lining_thickness_mm, panel_depth_mm, clear_width_mm, method).
    Never blindly treats OverallWidth as clear opening width.
    """
    overall_raw = _safe_float(getattr(door, "OverallWidth", None))
    overall_mm = round(overall_raw * scale_to_mm, 1) if overall_raw is not None else None

    # Step 1: Explicit CORENET X SGPset_* clear width property
    sg_clear, _ = _find_prop(
        psets,
        ["ClearOpeningWidth", "ClearWidth", "ClearWidthAt90Deg", "ClearWidth_mm"],
        pset_prefixes=["SGPset_"],
    )
    sg_clear_f = _safe_float(sg_clear)
    if sg_clear_f is not None and sg_clear_f > 0:
        # Normalize if author entered meters (< 10) vs mm
        clear_mm = sg_clear_f * 1000.0 if sg_clear_f < 10.0 else sg_clear_f
        return overall_mm, None, None, round(clear_mm, 1), "sgpset_explicit"

    # Step 2: OverallWidth - 2 * LiningThickness - PanelDepth
    lining_mm: Optional[float] = None
    panel_mm: Optional[float] = None

    # Inspect IFC4 IfcDoorLiningProperties / IfcDoorPanelProperties on door or its type
    prop_sets_raw: List[Any] = []
    for rel in getattr(door, "IsDefinedBy", []) or []:
        if rel.is_a("IfcRelDefinesByProperties"):
            prop_sets_raw.append(rel.RelatingPropertyDefinition)
    for rel in getattr(door, "IsTypedBy", []) or []:
        door_type = getattr(rel, "RelatingType", None)
        if door_type and getattr(door_type, "HasPropertySets", None):
            prop_sets_raw.extend(door_type.HasPropertySets)

    for pdef in prop_sets_raw:
        if pdef is None:
            continue
        if pdef.is_a("IfcDoorLiningProperties"):
            lt = _safe_float(getattr(pdef, "LiningThickness", None))
            if lt is not None:
                lining_mm = round(lt * scale_to_mm, 1)
        elif pdef.is_a("IfcDoorPanelProperties"):
            pd = _safe_float(getattr(pdef, "PanelDepth", None))
            if pd is not None:
                panel_mm = round(pd * scale_to_mm, 1)

    # Also check property sets for explicit lining/panel attributes
    if lining_mm is None:
        lt_val, _ = _find_prop(psets, ["LiningThickness", "FrameThickness"])
        lt_f = _safe_float(lt_val)
        if lt_f is not None:
            lining_mm = round(lt_f * 1000.0 if lt_f < 1.0 else lt_f, 1)
    if panel_mm is None:
        pd_val, _ = _find_prop(psets, ["PanelDepth", "LeafThickness", "DoorLeafThickness"])
        pd_f = _safe_float(pd_val)
        if pd_f is not None:
            panel_mm = round(pd_f * 1000.0 if pd_f < 1.0 else pd_f, 1)

    if overall_mm is not None and lining_mm is not None:
        effective_panel = panel_mm if panel_mm is not None else 45.0
        clear_mm = max(0.0, overall_mm - (2.0 * lining_mm) - effective_panel)
        return overall_mm, lining_mm, effective_panel, round(clear_mm, 1), "lining_panel_calc"

    # Step 3: Unstyled / B-Rep door with no lining or SGPset clear width -> unverified (TIER3_MISSING_DATA)
    return overall_mm, lining_mm, panel_mm, None, "unverified"


def _infer_room_type(name: str, psets: Dict[str, Dict[str, Any]]) -> str:
    explicit, _ = _find_prop(psets, ["RoomType", "SpaceUsage", "OccupancyType"])
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    low = name.lower()
    if "accessible" in low and ("washroom" in low or "toilet" in low or "wc" in low):
        return "accessible_washroom"
    if "washroom" in low or "toilet" in low or "wc" in low:
        return "washroom"
    if "corridor" in low or "passage" in low or "hallway" in low:
        return "corridor"
    if "stair" in low or "escape" in low:
        return "staircase"
    if "server" in low or "mdf" in low or "ahu" in low:
        return "server_room"
    if "meeting" in low or "conference" in low:
        return "meeting_room"
    if "lobby" in low or "foyer" in low:
        return "lobby"
    if "office" in low or "open plan" in low or "workspace" in low:
        return "office"
    return "general"


def _polygon_from_bbox_mm(bbox: List[float]) -> List[List[float]]:
    minx, miny, _, maxx, maxy, _ = bbox
    return [
        [round(minx, 1), round(miny, 1)],
        [round(maxx, 1), round(miny, 1)],
        [round(maxx, 1), round(maxy, 1)],
        [round(minx, 1), round(maxy, 1)],
    ]


def _compute_stair_headroom_mm(
    model: ifcopenshell.file,
    flight: Any,
    flight_bbox: Optional[List[float]],
    parent_stair_guid: Optional[str],
    overhead_obstacles: List[Tuple[str, str, List[float]]],
    geom_tree: Optional[Any],
    psets: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[float], str]:
    """Compute vertical pitch-line headroom above an IfcStairFlight.

    Priority:
      1. ifcopenshell.geom.tree BVH raycasting along the stair flight pitch line
         (filtering self-hits on stair flight, parent stair, railings, and spaces).
      2. Overhead slab / beam clearance check from tessellated bounding boxes.
      3. Explicit SGPset / Pset headroom property if geometry is absent.
    """
    excluded_guids = {flight.GlobalId}
    if parent_stair_guid:
        excluded_guids.add(parent_stair_guid)

    # 1. BVH Raycast via ifcopenshell.geom.tree when available
    if geom_tree is not None and flight_bbox is not None and hasattr(geom_tree, "select_ray"):
        minx, miny, minz, maxx, maxy, maxz = flight_bbox
        # Cast 3 upward rays along the flight centerline pitch line (bottom, mid, top)
        # Coordinates for geom_tree are in SI meters
        cx = (minx + maxx) / 2000.0
        cy_start = (miny + 0.2 * (maxy - miny)) / 1000.0
        cy_end = (miny + 0.8 * (maxy - miny)) / 1000.0
        if (maxx - minx) > (maxy - miny):
            sample_pts = [
                ((minx + frac * (maxx - minx)) / 1000.0, (miny + maxy) / 2000.0, (minz + frac * (maxz - minz)) / 1000.0)
                for frac in (0.25, 0.5, 0.75)
            ]
        else:
            sample_pts = [
                (cx, cy_start + frac * (cy_end - cy_start), (minz + frac * (maxz - minz)) / 1000.0)
                for frac in (0.25, 0.5, 0.75)
            ]

        min_hit_mm: Optional[float] = None
        for ox, oy, oz in sample_pts:
            try:
                hits = geom_tree.select_ray((ox, oy, oz + 0.15), (0.0, 0.0, 1.0), length=5.0)
                for hit in hits or []:
                    inst = getattr(hit, "instance", None)
                    hit_ent = model.by_id(inst.id()) if inst is not None and hasattr(inst, "id") else None
                    if hit_ent is None:
                        continue
                    if getattr(hit_ent, "GlobalId", None) in excluded_guids:
                        continue
                    if hit_ent.is_a("IfcRailing") or hit_ent.is_a("IfcSpace") or hit_ent.is_a("IfcStairFlight") or hit_ent.is_a("IfcStair"):
                        continue
                    dist_m = _safe_float(getattr(hit, "distance", None))
                    if dist_m is not None and dist_m > 0.2:
                        clear_mm = round((dist_m + 0.15) * 1000.0, 1)
                        if min_hit_mm is None or clear_mm < min_hit_mm:
                            min_hit_mm = clear_mm
            except Exception:
                continue
        if min_hit_mm is not None:
            return min_hit_mm, "bvh_raycast"

    # 2. Geometric overhead slab/beam clearance fallback using exact tessellated bboxes
    if flight_bbox is not None and overhead_obstacles:
        fminx, fminy, fminz, fmaxx, fmaxy, fmaxz = flight_bbox
        # Pitch line midpoint z is halfway between bottom & top of flight
        pitch_top_z = fmaxz
        min_clear: Optional[float] = None
        for obs_guid, obs_type, obb in overhead_obstacles:
            if obs_guid in excluded_guids:
                continue
            ominx, ominy, ominz, omaxx, omaxy, omaxz = obb
            # Check horizontal XY overlap
            overlap_x = min(fmaxx, omaxx) - max(fminx, ominx)
            overlap_y = min(fmaxy, omaxy) - max(fminy, ominy)
            if overlap_x > 100.0 and overlap_y > 100.0 and ominz > (fminz + 500.0):
                # Estimate pitch z at overlap centroid
                ov_cx = 0.5 * (max(fminx, ominx) + min(fmaxx, omaxx))
                ov_cy = 0.5 * (max(fminy, ominy) + min(fmaxy, omaxy))
                if (fmaxx - fminx) >= (fmaxy - fminy) and (fmaxx - fminx) > 1.0:
                    frac = max(0.0, min(1.0, (ov_cx - fminx) / (fmaxx - fminx)))
                elif (fmaxy - fminy) > 1.0:
                    frac = max(0.0, min(1.0, (ov_cy - fminy) / (fmaxy - fminy)))
                else:
                    frac = 0.5
                # If obstacle covers upper portion of flight, use high point of overlap
                pitch_z = fminz + frac * (pitch_top_z - fminz)
                clear_mm = round(ominz - pitch_z, 1)
                if clear_mm > 300.0:
                    if min_clear is None or clear_mm < min_clear:
                        min_clear = clear_mm
        if min_clear is not None:
            return min_clear, "slab_clearance"

    # 3. Property fallback
    hr_val, _ = _find_prop(psets, ["ClearHeadroom", "Headroom", "Headroom_mm"])
    hr_f = _safe_float(hr_val)
    if hr_f is not None and hr_f > 0:
        hr_mm = hr_f * 1000.0 if hr_f < 10.0 else hr_f
        return round(hr_mm, 1), "property"

    return None, "unverified"


def parse_ifc_to_cbg(
    ifc_path: str,
    project_id: str,
    filename: Optional[str] = None,
) -> CanonicalBuildingGraph:
    """Parse an IFC4 / IFC-SG model into a CanonicalBuildingGraph."""
    model = ifcopenshell.open(ifc_path)
    fname = filename or os.path.basename(ifc_path)

    unit_scale_m = ifc_unit.calculate_unit_scale(model) or 1.0
    scale_to_mm = round(unit_scale_m * 1000.0, 6)
    orig_unit = _get_original_length_unit(model)

    buildings = model.by_type("IfcBuilding")
    building_name = (
        buildings[0].Name
        if buildings and buildings[0].Name
        else os.path.splitext(fname)[0]
    )

    # Geometry settings: SI meters, world coords
    geom_settings = ifcopenshell.geom.settings()
    try:
        geom_settings.set("use-world-coords", True)
    except Exception:
        try:
            geom_settings.set(geom_settings.USE_WORLD_COORDS, True)
        except Exception:
            pass

    # Build storeys
    ifc_storeys = model.by_type("IfcBuildingStorey")
    storey_map: Dict[str, StoreyData] = {}
    if ifc_storeys:
        sorted_storeys = sorted(
            ifc_storeys,
            key=lambda s: _safe_float(getattr(s, "Elevation", 0.0)) or 0.0,
        )
        for st in sorted_storeys:
            sname = st.Name or f"Storey {st.id()}"
            elev_mm = round((_safe_float(getattr(st, "Elevation", 0.0)) or 0.0) * scale_to_mm, 1)
            storey_map[sname] = StoreyData(name=sname, elevation_mm=elev_mm)
        default_storey = sorted_storeys[0].Name or f"Storey {sorted_storeys[0].id()}"
    else:
        default_storey = "Level 01"
        storey_map[default_storey] = StoreyData(name=default_storey, elevation_mm=0.0)

    def ensure_storey(sname: str) -> StoreyData:
        if sname not in storey_map:
            storey_map[sname] = StoreyData(name=sname, elevation_mm=0.0)
        return storey_map[sname]

    meshes: List[MeshPart] = []
    entity_bboxes: Dict[str, List[float]] = {}
    overhead_obstacles: List[Tuple[str, str, List[float]]] = []
    parse_warnings: List[str] = []

    # Build BVH geom tree for headroom raycasting
    geom_tree: Optional[Any] = None
    try:
        geom_tree = ifcopenshell.geom.tree()
    except Exception:
        geom_tree = None

    # First pass: tessellate renderable building elements + populate BVH tree
    render_types = (
        "IfcSlab",
        "IfcWall",
        "IfcWallStandardCase",
        "IfcDoor",
        "IfcWindow",
        "IfcStairFlight",
        "IfcRampFlight",
        "IfcRamp",
        "IfcRailing",
        "IfcBeam",
        "IfcColumn",
    )
    seen_guids = set()
    for ifc_type in render_types:
        for ent in model.by_type(ifc_type):
            guid = getattr(ent, "GlobalId", None)
            if not guid or guid in seen_guids:
                continue
            seen_guids.add(guid)
            sname = _get_storey_name(ent, default_storey)
            verts, indices, bbox = _extract_shape_mesh_mm(ent, geom_settings)
            if bbox:
                entity_bboxes[guid] = bbox
            if verts and indices:
                color_hex, opacity = IFC_TYPE_STYLES.get(ifc_type, ("#94a3b8", 0.9))
                meshes.append(
                    MeshPart(
                        ifc_guid=guid,
                        ifc_type=ent.is_a(),
                        name=ent.Name or f"{ent.is_a()}_{ent.id()}",
                        storey_name=sname,
                        color_hex=color_hex,
                        opacity=opacity,
                        bbox_mm=bbox or [0, 0, 0, 0, 0, 0],
                        vertices=verts,
                        indices=indices,
                    )
                )
                if ent.is_a() in ("IfcSlab", "IfcBeam") and bbox:
                    overhead_obstacles.append((guid, ent.is_a(), bbox))
                if geom_tree is not None:
                    try:
                        shape = ifcopenshell.geom.create_shape(geom_settings, ent)
                        geom_tree.add_element(shape)
                    except Exception:
                        pass

    # Extract Walls
    wall_seen = set()
    for w_type in ("IfcWall", "IfcWallStandardCase"):
        for wall in model.by_type(w_type):
            if wall.GlobalId in wall_seen:
                continue
            wall_seen.add(wall.GlobalId)
            sname = _get_storey_name(wall, default_storey)
            st = ensure_storey(sname)
            psets = _get_psets_flat(wall)
            bbox = entity_bboxes.get(wall.GlobalId)
            if bbox:
                minx, miny, minz, maxx, maxy, maxz = bbox
                dx = maxx - minx
                dy = maxy - miny
                if dx >= dy:
                    ymid = round(0.5 * (miny + maxy), 1)
                    start_mm = [round(minx, 1), ymid]
                    end_mm = [round(maxx, 1), ymid]
                    thick = round(max(dy, 100.0), 1)
                else:
                    xmid = round(0.5 * (minx + maxx), 1)
                    start_mm = [xmid, round(miny, 1)]
                    end_mm = [xmid, round(maxy, 1)]
                    thick = round(max(dx, 100.0), 1)
                height = round(max(maxz - minz, 2400.0), 1)
            else:
                orig = _get_entity_origin_mm(wall, scale_to_mm)
                start_mm = [orig[0], orig[1]]
                end_mm = [orig[0] + 1000.0, orig[1]]
                thick = 150.0
                height = 3000.0
            is_ext, _ = _find_prop(psets, ["IsExternal"])
            fr, _ = _find_prop(psets, ["FireRating"])
            st.walls.append(
                WallSegment(
                    id=f"wall_{wall.id()}",
                    ifc_guid=wall.GlobalId,
                    name=wall.Name or f"Wall {wall.id()}",
                    storey_name=sname,
                    start_mm=start_mm,
                    end_mm=end_mm,
                    thickness_mm=thick,
                    height_mm=height,
                    is_external=_safe_bool(is_ext, False),
                    fire_rating=str(fr) if fr is not None else None,
                )
            )

    # Extract Rooms (IfcSpace) + run IfcSpace completeness & overlap audit
    space_polygons_by_storey: Dict[str, List[Tuple[str, Polygon]]] = {}
    all_rooms_index: Dict[str, RoomNode] = {}
    has_corridor_space = False
    has_washroom_space = False
    centerline_warnings: List[str] = []

    for space in model.by_type("IfcSpace"):
        sname = _get_storey_name(space, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(space)
        rname = space.LongName or space.Name or f"Space {space.id()}"
        rtype = _infer_room_type(rname, psets)
        if rtype == "corridor":
            has_corridor_space = True
        if rtype in ("washroom", "accessible_washroom"):
            has_washroom_space = True

        _, _, bbox = _extract_shape_mesh_mm(space, geom_settings)
        poly_mm: List[List[float]] = []
        area_sqm: Optional[float] = None
        clear_w: Optional[float] = None
        clear_l: Optional[float] = None
        height_mm: Optional[float] = None
        if bbox:
            poly_mm = _polygon_from_bbox_mm(bbox)
            dx = max(0.0, bbox[3] - bbox[0])
            dy = max(0.0, bbox[4] - bbox[1])
            clear_w = round(min(dx, dy), 1)
            clear_l = round(max(dx, dy), 1)
            area_sqm = round((dx * dy) / 1_000_000.0, 2)
            height_mm = round(max(0.0, bbox[5] - bbox[2]), 1)

        # Allow explicit SGPset overrides if present
        p_cw, _ = _find_prop(psets, ["ClearWidth", "ClearWidth_mm"])
        if _safe_float(p_cw) is not None:
            val = float(p_cw)
            clear_w = round(val * 1000.0 if val < 20.0 else val, 1)
        p_cl, _ = _find_prop(psets, ["ClearLength", "ClearLength_mm"])
        if _safe_float(p_cl) is not None:
            val = float(p_cl)
            clear_l = round(val * 1000.0 if val < 50.0 else val, 1)
        p_depth, _ = _find_prop(psets, ["MaxDepth", "RoomDepth", "RoomDepth_mm"])
        max_depth = None
        if _safe_float(p_depth) is not None:
            val = float(p_depth)
            max_depth = round(val * 1000.0 if val < 50.0 else val, 1)
        elif clear_l is not None:
            max_depth = clear_l

        p_ac, _ = _find_prop(psets, ["IsAirConditioned", "AirConditioned"])
        p_mv, _ = _find_prop(psets, ["IsMechanicallyVentilated", "MechanicallyVentilated"])
        p_aw, _ = _find_prop(psets, ["IsAccessibleWashroom", "AccessibleWashroom"])
        p_op, _ = _find_prop(psets, ["IsOpenPlan", "OpenPlan"])
        p_es, _ = _find_prop(psets, ["IsExitStair", "ExitStair"])
        p_ed, _ = _find_prop(psets, ["IsExitDischarge", "ExitDischarge"])
        p_sw, _ = _find_prop(psets, ["ScupperDrainWidth", "ScupperDrainWidth_mm"])
        p_sd, _ = _find_prop(psets, ["ScupperDrainDepth", "ScupperDrainDepth_mm"])
        p_sf, _ = _find_prop(psets, ["ScupperDrainFlushToWall"])
        p_cl_modeled, _ = _find_prop(psets, ["BoundaryMode"])
        if isinstance(p_cl_modeled, str) and "centerline" in p_cl_modeled.lower():
            centerline_warnings.append(
                f"{rname} ({space.GlobalId}) appears modeled to wall centerline rather than net internal wall face."
            )

        is_acc_wash = _safe_bool(p_aw, rtype == "accessible_washroom")
        is_exit_st = _safe_bool(p_es, rtype == "staircase")
        scup_w = _safe_float(p_sw)
        scup_d = _safe_float(p_sd)

        room = RoomNode(
            id=f"room_{space.id()}",
            ifc_guid=space.GlobalId,
            name=rname,
            room_type="accessible_washroom" if is_acc_wash else rtype,
            storey_name=sname,
            polygon_mm=poly_mm,
            area_sqm=area_sqm,
            clear_width_mm=clear_w,
            clear_length_mm=clear_l,
            max_depth_mm=max_depth,
            height_mm=height_mm,
            is_air_conditioned=_safe_bool(p_ac, False),
            is_mechanically_ventilated=_safe_bool(p_mv, False),
            is_accessible_washroom=is_acc_wash,
            is_open_plan=_safe_bool(p_op, False),
            is_exit_stair=is_exit_st,
            is_exit_discharge=_safe_bool(p_ed, False),
            scupper_drain_width_mm=round(scup_w, 1) if scup_w is not None else None,
            scupper_drain_depth_mm=round(scup_d, 1) if scup_d is not None else None,
            scupper_drain_flush_to_wall=_safe_bool(p_sf, True) if p_sf is not None else None,
            source_precision=SourcePrecision.BIM_EXACT,
            properties=psets,
        )
        st.rooms.append(room)
        all_rooms_index[room.id] = room
        if len(poly_mm) >= 3:
            try:
                poly = Polygon(poly_mm)
                if poly.is_valid and poly.area > 0:
                    space_polygons_by_storey.setdefault(sname, []).append((rname, poly))
            except Exception:
                pass

    # Detect overlapping IfcSpaces per storey
    overlapping_pairs: List[List[str]] = []
    for sname, poly_list in space_polygons_by_storey.items():
        for i in range(len(poly_list)):
            for j in range(i + 1, len(poly_list)):
                n1, p1 = poly_list[i]
                n2, p2 = poly_list[j]
                try:
                    inter_area = p1.intersection(p2).area
                    if inter_area > 50_000.0:  # > 0.05 sqm overlap
                        overlapping_pairs.append([n1, n2])
                except Exception:
                    pass

    missing_space_warnings: List[str] = []
    if len(all_rooms_index) == 0:
        missing_space_warnings.append(
            "Model contains zero IfcSpace entities; circulation, travel distance, and washroom clear-box checks require IfcSpace boundaries."
        )
    else:
        if not has_corridor_space:
            missing_space_warnings.append(
                "No corridor/circulation IfcSpace detected; corridor width and fire escape navmesh completeness may be degraded (TIER3_MISSING_DATA)."
            )
        if not has_washroom_space:
            missing_space_warnings.append(
                "No washroom IfcSpace detected; accessible washroom 1750x1750mm clear internal box check cannot be confirmed."
            )

    ifc_space_audit = IfcSpaceAudit(
        total_spaces=len(all_rooms_index),
        has_corridor_space=has_corridor_space,
        has_washroom_space=has_washroom_space,
        overlapping_space_pairs=overlapping_pairs,
        centerline_modeled_warnings=centerline_warnings,
        missing_space_warnings=missing_space_warnings,
        unit_scale_to_mm=scale_to_mm,
        original_length_unit=orig_unit,
    )
    parse_warnings.extend(missing_space_warnings)
    parse_warnings.extend(centerline_warnings)

    # Extract Doors
    for door in model.by_type("IfcDoor"):
        sname = _get_storey_name(door, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(door)
        overall_w, lining_mm, panel_mm, clear_w, cw_method = _resolve_door_clear_width_mm(
            door, psets, scale_to_mm
        )
        overall_h_raw = _safe_float(getattr(door, "OverallHeight", None))
        overall_h = round(overall_h_raw * scale_to_mm, 1) if overall_h_raw is not None else None

        bbox = entity_bboxes.get(door.GlobalId)
        if bbox:
            pos = [
                round(0.5 * (bbox[0] + bbox[3]), 1),
                round(0.5 * (bbox[1] + bbox[4]), 1),
                round(bbox[2], 1),
            ]
        else:
            pos = _get_entity_origin_mm(door, scale_to_mm)

        is_ext, _ = _find_prop(psets, ["IsExternal"])
        is_exit, _ = _find_prop(psets, ["IsExitDoor", "ExitDoor", "FireExit"])
        is_acc, _ = _find_prop(psets, ["IsAccessibleRoute", "AccessibleRoute", "HandicapAccessible"])
        fr, _ = _find_prop(psets, ["FireRating"])
        self_closing, _ = _find_prop(psets, ["SelfClosing", "IsSelfClosing"])
        pull_clr, _ = _find_prop(psets, ["PullSideLatchClearance", "PullSideLatchClearance_mm"])
        push_clr, _ = _find_prop(psets, ["PushSideLatchClearance", "PushSideLatchClearance_mm"])
        open_force, _ = _find_prop(psets, ["OpeningForceN", "OpeningForce"])

        # Connect rooms within 600mm of door position
        connected_rooms: List[str] = []
        d_pt = Point(pos[0], pos[1])
        for room in st.rooms:
            if len(room.polygon_mm) >= 3:
                try:
                    if Polygon(room.polygon_mm).distance(d_pt) <= 650.0:
                        connected_rooms.append(room.id)
                except Exception:
                    pass

        dname = door.Name or f"Door {door.id()}"
        is_exit_bool = _safe_bool(is_exit, "exit" in dname.lower() or "stair" in dname.lower())
        is_acc_bool = _safe_bool(is_acc, True)
        pull_f = _safe_float(pull_clr)
        push_f = _safe_float(push_clr)
        force_f = _safe_float(open_force)

        st.doors.append(
            DoorNode(
                id=f"door_{door.id()}",
                ifc_guid=door.GlobalId,
                name=dname,
                storey_name=sname,
                position_mm=pos,
                overall_width_mm=overall_w,
                overall_height_mm=overall_h,
                lining_thickness_mm=lining_mm,
                panel_depth_mm=panel_mm,
                clear_width_mm=clear_w,
                clear_width_method=cw_method,
                is_external=_safe_bool(is_ext, False),
                is_exit_door=is_exit_bool,
                is_accessible_route=is_acc_bool,
                fire_rating=str(fr) if fr is not None and str(fr).strip() else None,
                is_self_closing=_safe_bool(self_closing, False),
                pull_side_latch_clearance_mm=round(pull_f, 1) if pull_f is not None else None,
                push_side_latch_clearance_mm=round(push_f, 1) if push_f is not None else None,
                opening_force_n=round(force_f, 1) if force_f is not None else None,
                connects_room_ids=connected_rooms,
                bbox_world_mm=bbox,
                source_precision=SourcePrecision.BIM_EXACT,
                properties=psets,
            )
        )

    # Extract StairFlights (child level) + BVH headroom raycasting
    for flight in model.by_type("IfcStairFlight"):
        sname = _get_storey_name(flight, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(flight)
        parent = ifc_element.get_aggregate(flight)
        parent_guid = parent.GlobalId if parent and parent.is_a("IfcStair") else None
        bbox = entity_bboxes.get(flight.GlobalId)
        pos = (
            [round(0.5 * (bbox[0] + bbox[3]), 1), round(0.5 * (bbox[1] + bbox[4]), 1), round(bbox[2], 1)]
            if bbox
            else _get_entity_origin_mm(flight, scale_to_mm)
        )

        riser_raw = _safe_float(getattr(flight, "RiserHeight", None))
        tread_raw = _safe_float(getattr(flight, "TreadLength", None))
        riser_mm = round(riser_raw * scale_to_mm, 1) if riser_raw is not None else None
        tread_mm = round(tread_raw * scale_to_mm, 1) if tread_raw is not None else None

        riser_list_val, _ = _find_prop(psets, ["RiserHeights_mm", "RiserHeightsList"])
        tread_list_val, _ = _find_prop(psets, ["TreadLengths_mm", "TreadLengthsList"])
        riser_list = _parse_float_list(riser_list_val)
        tread_list = _parse_float_list(tread_list_val)

        width_val, _ = _find_prop(psets, ["ClearWidth", "Width", "StairWidth", "Width_mm"])
        width_f = _safe_float(width_val)
        if width_f is not None:
            width_mm = round(width_f * 1000.0 if width_f < 20.0 else width_f, 1)
        elif bbox:
            width_mm = round(min(bbox[3] - bbox[0], bbox[4] - bbox[1]), 1)
        else:
            width_mm = None

        inter_hr, _ = _find_prop(psets, ["HasIntermediateHandrail", "IntermediateHandrail"])
        is_exit_st, _ = _find_prop(psets, ["IsExitStair", "FireExit"])
        is_tapered, _ = _find_prop(psets, ["IsTapered", "WinderStair"])
        taper_500, _ = _find_prop(psets, ["TaperedTreadAt500mm"])
        cat_val, _ = _find_prop(psets, ["StairCategory"])

        headroom_mm, hr_method = _compute_stair_headroom_mm(
            model=model,
            flight=flight,
            flight_bbox=bbox,
            parent_stair_guid=parent_guid,
            overhead_obstacles=overhead_obstacles,
            geom_tree=geom_tree,
            psets=psets,
        )

        st.stair_flights.append(
            StairFlightNode(
                id=f"stairflight_{flight.id()}",
                ifc_guid=flight.GlobalId,
                parent_stair_guid=parent_guid,
                name=flight.Name or f"StairFlight {flight.id()}",
                storey_name=sname,
                position_mm=pos,
                number_of_risers=getattr(flight, "NumberOfRisers", None),
                number_of_treads=getattr(flight, "NumberOfTreads", None),
                riser_height_mm=riser_mm,
                tread_length_mm=tread_mm,
                riser_heights_mm=riser_list,
                tread_lengths_mm=tread_list,
                is_tapered=_safe_bool(is_tapered, False),
                tapered_tread_at_500mm=_safe_float(taper_500),
                width_mm=width_mm,
                has_intermediate_handrail=_safe_bool(inter_hr, False),
                is_exit_stair=_safe_bool(is_exit_st, True),
                stair_category=str(cat_val).lower() if cat_val else "general",
                headroom_mm=headroom_mm,
                headroom_method=hr_method,
                bbox_world_mm=bbox,
                source_precision=SourcePrecision.BIM_EXACT,
                properties=psets,
            )
        )

    # Extract RampFlights (or standalone IfcRamp without flights)
    ramp_entities = list(model.by_type("IfcRampFlight"))
    if not ramp_entities:
        ramp_entities = list(model.by_type("IfcRamp"))
    for ramp in ramp_entities:
        sname = _get_storey_name(ramp, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(ramp)
        bbox = entity_bboxes.get(ramp.GlobalId)
        pos = (
            [round(0.5 * (bbox[0] + bbox[3]), 1), round(0.5 * (bbox[1] + bbox[4]), 1), round(bbox[2], 1)]
            if bbox
            else _get_entity_origin_mm(ramp, scale_to_mm)
        )
        run_val, _ = _find_prop(psets, ["RunLength", "RunLength_mm", "Length"])
        rise_val, _ = _find_prop(psets, ["Rise", "Rise_mm", "Height"])
        grad_val, _ = _find_prop(psets, ["GradientRatio", "SlopeRatio"])
        width_val, _ = _find_prop(psets, ["ClearWidth", "Width", "Width_mm"])
        top_land, _ = _find_prop(psets, ["TopLandingLength", "TopLandingLength_mm"])
        bot_land, _ = _find_prop(psets, ["BottomLandingLength", "BottomLandingLength_mm"])
        is_kerb, _ = _find_prop(psets, ["IsKerbRamp", "KerbRamp"])
        both_hr, _ = _find_prop(psets, ["HasHandrailsBothSides"])

        run_mm = _safe_float(run_val)
        if run_mm is not None and run_mm < 50.0:
            run_mm *= 1000.0
        elif run_mm is None and bbox:
            run_mm = round(max(bbox[3] - bbox[0], bbox[4] - bbox[1]), 1)

        rise_mm = _safe_float(rise_val)
        if rise_mm is not None and rise_mm < 10.0:
            rise_mm *= 1000.0
        elif rise_mm is None and bbox:
            rise_mm = round(max(0.0, bbox[5] - bbox[2]), 1)

        grad_ratio = _safe_float(grad_val)
        if grad_ratio is None and run_mm and rise_mm and rise_mm > 0:
            grad_ratio = round(run_mm / rise_mm, 2)

        width_mm = _safe_float(width_val)
        if width_mm is not None and width_mm < 20.0:
            width_mm *= 1000.0
        elif width_mm is None and bbox:
            width_mm = round(min(bbox[3] - bbox[0], bbox[4] - bbox[1]), 1)

        st.ramps.append(
            RampFlightNode(
                id=f"ramp_{ramp.id()}",
                ifc_guid=ramp.GlobalId,
                name=ramp.Name or f"Ramp {ramp.id()}",
                storey_name=sname,
                position_mm=pos,
                run_length_mm=round(run_mm, 1) if run_mm is not None else None,
                rise_mm=round(rise_mm, 1) if rise_mm is not None else None,
                gradient_ratio=round(grad_ratio, 2) if grad_ratio is not None else None,
                width_mm=round(width_mm, 1) if width_mm is not None else None,
                top_landing_length_mm=_safe_float(top_land),
                bottom_landing_length_mm=_safe_float(bot_land),
                is_kerb_ramp=_safe_bool(is_kerb, "kerb" in (ramp.Name or "").lower()),
                has_handrails_both_sides=_safe_bool(both_hr, True),
                bbox_world_mm=bbox,
                source_precision=SourcePrecision.BIM_EXACT,
                properties=psets,
            )
        )

    # Extract Railings / Safety Barriers
    for rail in model.by_type("IfcRailing"):
        sname = _get_storey_name(rail, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(rail)
        bbox = entity_bboxes.get(rail.GlobalId)
        pos = (
            [round(0.5 * (bbox[0] + bbox[3]), 1), round(0.5 * (bbox[1] + bbox[4]), 1), round(bbox[2], 1)]
            if bbox
            else _get_entity_origin_mm(rail, scale_to_mm)
        )
        h_val, _ = _find_prop(psets, ["Height", "BarrierHeight", "Height_mm"])
        h_f = _safe_float(h_val)
        if h_f is not None:
            height_mm = round(h_f * 1000.0 if h_f < 10.0 else h_f, 1)
        elif bbox:
            height_mm = round(max(0.0, bbox[5] - bbox[2]), 1)
        else:
            height_mm = None

        gap_val, _ = _find_prop(psets, ["MaxGap", "MaxGap_mm", "ClearGap"])
        climb_val, _ = _find_prop(psets, ["HasClimbableHorizontalRails", "ClimbableHorizontalRails"])
        loc_val, _ = _find_prop(psets, ["LocationType", "BarrierLocation"])
        drop_val, _ = _find_prop(psets, ["DropHeight", "DropHeight_mm"])

        loc_type = str(loc_val).lower() if loc_val else "standard"
        if "sill" in (rail.Name or "").lower() or "window" in (rail.Name or "").lower():
            loc_type = "window_sill"

        st.railings.append(
            RailingNode(
                id=f"railing_{rail.id()}",
                ifc_guid=rail.GlobalId,
                name=rail.Name or f"Railing {rail.id()}",
                storey_name=sname,
                position_mm=pos,
                height_mm=height_mm,
                max_gap_mm=_safe_float(gap_val),
                has_climbable_horizontal_rails=_safe_bool(climb_val, False),
                location_type=loc_type,
                drop_height_mm=_safe_float(drop_val),
                bbox_world_mm=bbox,
                source_precision=SourcePrecision.BIM_EXACT,
                properties=psets,
            )
        )

    # Extract Windows
    for win in model.by_type("IfcWindow"):
        sname = _get_storey_name(win, default_storey)
        st = ensure_storey(sname)
        psets = _get_psets_flat(win)
        bbox = entity_bboxes.get(win.GlobalId)
        pos = (
            [round(0.5 * (bbox[0] + bbox[3]), 1), round(0.5 * (bbox[1] + bbox[4]), 1), round(bbox[2], 1)]
            if bbox
            else _get_entity_origin_mm(win, scale_to_mm)
        )
        w_raw = _safe_float(getattr(win, "OverallWidth", None))
        h_raw = _safe_float(getattr(win, "OverallHeight", None))
        width_mm = round(w_raw * scale_to_mm, 1) if w_raw is not None else None
        height_mm = round(h_raw * scale_to_mm, 1) if h_raw is not None else None

        wtype_val, _ = _find_prop(psets, ["WindowType", "OperationType"])
        angle_val, _ = _find_prop(psets, ["OpeningAngleDeg", "OpeningAngle"])
        sill_val, _ = _find_prop(psets, ["SillHeight", "SillHeight_mm"])
        room_ref, _ = _find_prop(psets, ["RoomName", "ServesSpace"])

        # Match window to nearest room on same storey
        matched_room_id: Optional[str] = None
        if isinstance(room_ref, str) and room_ref.strip():
            for rm in st.rooms:
                if room_ref.strip().lower() in rm.name.lower():
                    matched_room_id = rm.id
                    break
        if matched_room_id is None and st.rooms:
            w_pt = Point(pos[0], pos[1])
            best_dist = float("inf")
            for rm in st.rooms:
                if len(rm.polygon_mm) >= 3:
                    try:
                        d = Polygon(rm.polygon_mm).distance(w_pt)
                        if d < best_dist and d <= 1500.0:
                            best_dist = d
                            matched_room_id = rm.id
                    except Exception:
                        pass

        sill_f = _safe_float(sill_val)
        if sill_f is not None and sill_f < 10.0:
            sill_f *= 1000.0

        st.windows.append(
            WindowNode(
                id=f"window_{win.id()}",
                ifc_guid=win.GlobalId,
                name=win.Name or f"Window {win.id()}",
                storey_name=sname,
                room_id=matched_room_id,
                position_mm=pos,
                width_mm=width_mm,
                height_mm=height_mm,
                window_type=str(wtype_val).lower() if wtype_val else "casement",
                opening_angle_deg=_safe_float(angle_val),
                sill_height_mm=round(sill_f, 1) if sill_f is not None else None,
                bbox_world_mm=bbox,
                source_precision=SourcePrecision.BIM_EXACT,
                properties=psets,
            )
        )

    # Compute 2D bounds per storey
    for st in storey_map.values():
        xs: List[float] = []
        ys: List[float] = []
        for rm in st.rooms:
            for pt in rm.polygon_mm:
                xs.append(pt[0])
                ys.append(pt[1])
        for w in st.walls:
            xs.extend([w.start_mm[0], w.end_mm[0]])
            ys.extend([w.start_mm[1], w.end_mm[1]])
        for d in st.doors:
            xs.append(d.position_mm[0])
            ys.append(d.position_mm[1])
        if xs and ys:
            st.bounds_mm = [
                round(min(xs) - 1000.0, 1),
                round(min(ys) - 1000.0, 1),
                round(max(xs) + 1000.0, 1),
                round(max(ys) + 1000.0, 1),
            ]

    return CanonicalBuildingGraph(
        project_id=project_id,
        filename=fname,
        file_type="ifc",
        source_precision=SourcePrecision.BIM_EXACT,
        building_name=building_name,
        storeys=list(storey_map.values()),
        meshes=meshes,
        ifc_space_audit=ifc_space_audit,
        topology_confirmed=True,
        parse_warnings=parse_warnings,
        source_file_path=os.path.abspath(ifc_path),
    )
