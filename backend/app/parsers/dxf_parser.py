"""Deterministic 2D DXF parser using ezdxf with $INSUNITS check, XREF and
anonymous *U block audit, exploded-door detection, and interactive layer mapping.
"""
from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import ezdxf
from shapely.geometry import Point, Polygon

from app.schemas.cbg import (
    CanonicalBuildingGraph,
    DoorNode,
    DxfAudit,
    RoomNode,
    SourcePrecision,
    StairFlightNode,
    StoreyData,
    WallSegment,
)

INSUNITS_MAP: Dict[int, Tuple[str, float]] = {
    0: ("Unitless (Assumed Millimeters)", 1.0),
    1: ("Inches", 25.4),
    2: ("Feet", 304.8),
    4: ("Millimeters", 1.0),
    5: ("Centimeters", 10.0),
    6: ("Meters", 1000.0),
}


def _guess_layer_role(layer_name: str) -> str:
    up = layer_name.upper()
    if any(k in up for k in ("WALL", "PART", "A-WAL")):
        return "walls"
    if any(k in up for k in ("DOOR", "A-DOR")):
        return "doors"
    if any(k in up for k in ("ROOM", "AREA", "SPACE", "ZONE")):
        return "rooms"
    if any(k in up for k in ("STAIR", "EXIT", "STR")):
        return "stairs"
    if any(k in up for k in ("ANNO", "TEXT", "DIM", "LABEL")):
        return "annotations"
    return "other"


def _infer_room_type(name: str) -> str:
    low = name.lower()
    if "accessible" in low and ("washroom" in low or "toilet" in low or "wc" in low):
        return "accessible_washroom"
    if "washroom" in low or "toilet" in low or "wc" in low:
        return "washroom"
    if "corridor" in low or "passage" in low:
        return "corridor"
    if "stair" in low or "exit" in low:
        return "staircase"
    if "server" in low or "ahu" in low:
        return "server_room"
    if "meeting" in low:
        return "meeting_room"
    if "office" in low or "open" in low:
        return "office"
    return "general"


def parse_dxf_to_cbg(
    dxf_path: str,
    project_id: str,
    filename: Optional[str] = None,
    layer_mapping_override: Optional[Dict[str, str]] = None,
    layer_mapping_confirmed: bool = False,
) -> CanonicalBuildingGraph:
    """Parse a 2D DXF file into a CanonicalBuildingGraph with CAD audit metadata."""
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    fname = filename or os.path.basename(dxf_path)

    insunits_code = int(doc.header.get("$INSUNITS", 4))
    insunits_name, scale_to_mm = INSUNITS_MAP.get(insunits_code, ("Unknown (Assumed Millimeters)", 1.0))

    # Audit blocks for XREFs and anonymous/dynamic *U blocks
    xref_blocks: List[str] = []
    anonymous_blocks: List[str] = []
    for blk in doc.blocks:
        bname = blk.name
        if bname.startswith("*Model_Space") or bname.startswith("*Paper_Space"):
            continue
        is_xref = getattr(blk, "is_xref", False) or bool(blk.block.dxf.flags & 4)
        if is_xref:
            xref_blocks.append(bname)
        if bname.startswith("*U") or bname.startswith("*D"):
            anonymous_blocks.append(bname)

    # Collect layers
    layers = sorted({layer.dxf.name for layer in doc.layers} | {e.dxf.layer for e in msp})
    layer_mapping: Dict[str, str] = {}
    for lyr in layers:
        if layer_mapping_override and lyr in layer_mapping_override:
            layer_mapping[lyr] = layer_mapping_override[lyr]
        else:
            layer_mapping[lyr] = _guess_layer_role(lyr)

    parse_warnings: List[str] = []
    if insunits_code == 0:
        parse_warnings.append(
            "DXF $INSUNITS is 0 (Unitless); assumed millimeters. Confirm drawing units before relying on measurements."
        )
    if xref_blocks:
        parse_warnings.append(
            f"Detected {len(xref_blocks)} external reference (XREF) block(s): {', '.join(xref_blocks)}. Bind XREFs in AutoCAD to ensure complete geometry."
        )
    if anonymous_blocks:
        parse_warnings.append(
            f"Detected {len(anonymous_blocks)} dynamic/anonymous block(s) ({', '.join(anonymous_blocks[:5])}); verify door swings and schedules."
        )

    walls: List[WallSegment] = []
    rooms: List[RoomNode] = []
    doors: List[DoorNode] = []
    stairs: List[StairFlightNode] = []
    exploded_door_warnings: List[str] = []

    # Collect text annotations first for room & door matching
    text_items: List[Tuple[str, float, float, str]] = []
    for ent in msp:
        etype = ent.dxftype()
        if etype in ("TEXT", "MTEXT"):
            txt = ent.dxf.text if etype == "TEXT" else ent.plain_text()
            ins = ent.dxf.insert
            text_items.append(
                (
                    txt.strip(),
                    round(float(ins.x) * scale_to_mm, 1),
                    round(float(ins.y) * scale_to_mm, 1),
                    ent.dxf.layer,
                )
            )

    wall_idx = 0
    room_idx = 0
    door_idx = 0
    stair_idx = 0

    for ent in msp:
        etype = ent.dxftype()
        lyr = ent.dxf.layer
        role = layer_mapping.get(lyr, "other")
        handle = str(getattr(ent.dxf, "handle", ""))

        if role == "walls":
            if etype == "LINE":
                wall_idx += 1
                s = ent.dxf.start
                e = ent.dxf.end
                walls.append(
                    WallSegment(
                        id=f"dxf_wall_{wall_idx}",
                        dxf_handle=handle,
                        name=f"Wall {wall_idx}",
                        storey_name="Level 01",
                        start_mm=[round(float(s.x) * scale_to_mm, 1), round(float(s.y) * scale_to_mm, 1)],
                        end_mm=[round(float(e.x) * scale_to_mm, 1), round(float(e.y) * scale_to_mm, 1)],
                        thickness_mm=150.0,
                        height_mm=3000.0,
                    )
                )
            elif etype == "LWPOLYLINE":
                pts = [(round(float(p[0]) * scale_to_mm, 1), round(float(p[1]) * scale_to_mm, 1)) for p in ent.get_points()]
                if ent.closed and len(pts) >= 3:
                    pts.append(pts[0])
                for i in range(len(pts) - 1):
                    wall_idx += 1
                    walls.append(
                        WallSegment(
                            id=f"dxf_wall_{wall_idx}",
                            dxf_handle=handle,
                            name=f"Wall {wall_idx}",
                            storey_name="Level 01",
                            start_mm=[pts[i][0], pts[i][1]],
                            end_mm=[pts[i + 1][0], pts[i + 1][1]],
                            thickness_mm=150.0,
                            height_mm=3000.0,
                        )
                    )

        elif role == "rooms" and etype == "LWPOLYLINE":
            pts = [[round(float(p[0]) * scale_to_mm, 1), round(float(p[1]) * scale_to_mm, 1)] for p in ent.get_points()]
            if len(pts) >= 3:
                poly = Polygon(pts)
                if poly.is_valid and poly.area > 0:
                    room_idx += 1
                    minx, miny, maxx, maxy = poly.bounds
                    dx = maxx - minx
                    dy = maxy - miny
                    # Find text label inside polygon
                    rname = f"Zone {room_idx}"
                    for txt, tx, ty, _ in text_items:
                        if poly.contains(Point(tx, ty)) and len(txt) > 1:
                            rname = txt.splitlines()[0].strip()
                            break
                    rtype = _infer_room_type(rname)
                    rooms.append(
                        RoomNode(
                            id=f"dxf_room_{room_idx}",
                            dxf_handle=handle,
                            name=rname,
                            room_type=rtype,
                            storey_name="Level 01",
                            polygon_mm=pts,
                            area_sqm=round(poly.area / 1_000_000.0, 2),
                            clear_width_mm=round(min(dx, dy), 1),
                            clear_length_mm=round(max(dx, dy), 1),
                            max_depth_mm=round(max(dx, dy), 1),
                            is_accessible_washroom=(rtype == "accessible_washroom"),
                            is_exit_stair=(rtype == "staircase"),
                            is_air_conditioned=("ac" in rname.lower() or "server" in rname.lower()),
                            source_precision=SourcePrecision.CAD_LAYERED,
                        )
                    )

        elif role == "doors":
            if etype == "ARC":
                door_idx += 1
                cx = round(float(ent.dxf.center.x) * scale_to_mm, 1)
                cy = round(float(ent.dxf.center.y) * scale_to_mm, 1)
                rad_mm = round(float(ent.dxf.radius) * scale_to_mm, 1)
                exploded_door_warnings.append(
                    f"Door swing ARC handle {handle} at ({cx}, {cy}) appears as exploded CAD geometry (not a block INSERT)."
                )
                # Search nearby label for door name / fire rating / clear width note
                dname = f"Door D{door_idx}"
                fire_rating = None
                is_exit = False
                is_self_closing = False
                for txt, tx, ty, _ in text_items:
                    if math.hypot(tx - cx, ty - cy) <= 1800.0:
                        if re.search(r"\bD\d+\b|DOOR|EXIT", txt, re.IGNORECASE):
                            dname = txt.splitlines()[0].strip()
                        if "FR" in txt.upper() or "FIRE" in txt.upper():
                            fire_rating = "1 HR"
                            is_self_closing = True
                        if "EXIT" in txt.upper() or "STAIR" in txt.upper():
                            is_exit = True
                # Estimate clear width from leaf radius minus typical 60mm stop/panel allowance
                clear_w = round(max(0.0, rad_mm - 50.0), 1)
                doors.append(
                    DoorNode(
                        id=f"dxf_door_{door_idx}",
                        dxf_handle=handle,
                        name=dname,
                        storey_name="Level 01",
                        position_mm=[cx, cy, 0.0],
                        overall_width_mm=round(rad_mm + 90.0, 1),
                        clear_width_mm=clear_w,
                        clear_width_method="cad_measured",
                        is_exit_door=is_exit,
                        is_accessible_route=True,
                        fire_rating=fire_rating,
                        is_self_closing=is_self_closing,
                        source_precision=SourcePrecision.CAD_LAYERED,
                    )
                )
            elif etype == "INSERT":
                door_idx += 1
                ins = ent.dxf.insert
                cx = round(float(ins.x) * scale_to_mm, 1)
                cy = round(float(ins.y) * scale_to_mm, 1)
                xscale = abs(float(getattr(ent.dxf, "xscale", 1.0)))
                # Inspect block attributes or name for width
                dname = ent.dxf.name or f"Door D{door_idx}"
                clear_w: Optional[float] = None
                fire_rating = None
                is_exit = "exit" in dname.lower()
                is_self_closing = False
                for attrib in getattr(ent, "attribs", []):
                    tag = attrib.dxf.tag.upper()
                    val = attrib.dxf.text.strip()
                    if tag in ("CLEAR_WIDTH", "CLEARWIDTH", "WIDTH"):
                        try:
                            clear_w = round(float(val) * (1.0 if float(val) > 20 else 1000.0), 1)
                        except ValueError:
                            pass
                    elif tag in ("NAME", "MARK", "TAG"):
                        dname = val
                    elif tag in ("FIRE_RATING", "FIRERATING"):
                        fire_rating = val
                        is_self_closing = True
                    elif tag == "IS_EXIT":
                        is_exit = val.lower() in ("true", "1", "yes")
                if clear_w is None:
                    m = re.search(r"(\d{3,4})", dname)
                    if m:
                        clear_w = float(m.group(1))
                    else:
                        clear_w = round(900.0 * xscale, 1)
                doors.append(
                    DoorNode(
                        id=f"dxf_door_{door_idx}",
                        dxf_handle=handle,
                        name=dname,
                        storey_name="Level 01",
                        position_mm=[cx, cy, 0.0],
                        overall_width_mm=round(clear_w + 90.0, 1),
                        clear_width_mm=clear_w,
                        clear_width_method="cad_measured",
                        is_exit_door=is_exit,
                        is_accessible_route=True,
                        fire_rating=fire_rating,
                        is_self_closing=is_self_closing,
                        source_precision=SourcePrecision.CAD_LAYERED,
                    )
                )

        elif role == "stairs" and etype == "LWPOLYLINE":
            pts = [[round(float(p[0]) * scale_to_mm, 1), round(float(p[1]) * scale_to_mm, 1)] for p in ent.get_points()]
            if len(pts) >= 3:
                poly = Polygon(pts)
                if poly.is_valid and poly.area > 0:
                    stair_idx += 1
                    minx, miny, maxx, maxy = poly.bounds
                    width_mm = round(min(maxx - minx, maxy - miny), 1)
                    cx = round(0.5 * (minx + maxx), 1)
                    cy = round(0.5 * (miny + maxy), 1)
                    stairs.append(
                        StairFlightNode(
                            id=f"dxf_stair_{stair_idx}",
                            name=f"Staircase S{stair_idx}",
                            storey_name="Level 01",
                            position_mm=[cx, cy, 0.0],
                            width_mm=width_mm,
                            is_exit_stair=True,
                            headroom_mm=None,
                            headroom_method="unverified",
                            source_precision=SourcePrecision.CAD_LAYERED,
                        )
                    )

    # Connect doors to adjacent rooms
    for door in doors:
        dpt = Point(door.position_mm[0], door.position_mm[1])
        for rm in rooms:
            if len(rm.polygon_mm) >= 3:
                try:
                    if Polygon(rm.polygon_mm).distance(dpt) <= 750.0:
                        door.connects_room_ids.append(rm.id)
                except Exception:
                    pass

    if exploded_door_warnings:
        parse_warnings.append(
            f"{len(exploded_door_warnings)} door swing(s) detected as exploded ARC geometry rather than blocks."
        )

    xs: List[float] = []
    ys: List[float] = []
    for rm in rooms:
        for p in rm.polygon_mm:
            xs.append(p[0])
            ys.append(p[1])
    for w in walls:
        xs.extend([w.start_mm[0], w.end_mm[0]])
        ys.extend([w.start_mm[1], w.end_mm[1]])
    bounds = (
        [round(min(xs) - 1000.0, 1), round(min(ys) - 1000.0, 1), round(max(xs) + 1000.0, 1), round(max(ys) + 1000.0, 1)]
        if xs and ys
        else [0.0, 0.0, 30000.0, 20000.0]
    )

    storey = StoreyData(
        name="Level 01",
        elevation_mm=0.0,
        bounds_mm=bounds,
        rooms=rooms,
        doors=doors,
        stair_flights=stairs,
        walls=walls,
    )

    dxf_audit = DxfAudit(
        insunits_code=insunits_code,
        insunits_name=insunits_name,
        unit_scale_to_mm=scale_to_mm,
        xref_blocks=xref_blocks,
        anonymous_blocks=anonymous_blocks,
        exploded_door_warnings=exploded_door_warnings,
        layers=layers,
        layer_mapping=layer_mapping,
        layer_mapping_confirmed=layer_mapping_confirmed,
    )

    return CanonicalBuildingGraph(
        project_id=project_id,
        filename=fname,
        file_type="dxf",
        source_precision=SourcePrecision.CAD_LAYERED,
        building_name=os.path.splitext(fname)[0],
        storeys=[storey],
        dxf_audit=dxf_audit,
        topology_confirmed=layer_mapping_confirmed or bool(rooms),
        parse_warnings=parse_warnings,
        source_file_path=os.path.abspath(dxf_path),
    )
