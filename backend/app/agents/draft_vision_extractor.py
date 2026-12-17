"""Decoupled 2D Draft Vision Extractor for PDF/PNG uploads.

Kept strictly outside backend/app/parsers/ so pdf_preprocessor.py remains 100%
deterministic with zero LLM coupling. Produces editable candidate room/door
overlays linked to each detected viewport box; unconfirmed results stay labeled
PDF_RASTER_UNCONFIRMED (TIER2_VISUAL_FLAG) until calibrated by the architect.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from app.schemas.cbg import (
    CanonicalBuildingGraph,
    DoorNode,
    PdfPageMeta,
    RoomNode,
    SourcePrecision,
    ViewportScaleBox,
)


def _find_viewport_for_point(viewports: List[ViewportScaleBox], cx: float, cy: float) -> Optional[ViewportScaleBox]:
    for vp in viewports:
        x0, y0, x1, y1 = vp.bbox_norm
        if x0 <= cx <= x1 and y0 <= cy <= y1:
            return vp
    return viewports[0] if viewports else None


def _smallest_enclosing_rect(
    rects: List[List[float]],
    cx: float,
    cy: float,
    vp_bbox: List[float],
) -> Optional[List[float]]:
    """Snap a room label to the smallest vector rectangle enclosing it inside its viewport."""
    vx0, vy0, vx1, vy1 = vp_bbox
    vp_area = max(1e-6, (vx1 - vx0) * (vy1 - vy0))
    best = None
    best_area = float("inf")
    for r in rects:
        rx0, ry0, rx1, ry1 = r
        if rx0 <= cx <= rx1 and ry0 <= cy <= ry1:
            area = (rx1 - rx0) * (ry1 - ry0)
            # Exclude outer viewport border frame itself (> 65% of viewport area)
            if 0.001 < area < 0.65 * vp_area and area < best_area:
                best_area = area
                best = r
    return best


def extract_draft_overlays(cbg: CanonicalBuildingGraph) -> CanonicalBuildingGraph:
    """Build candidate editable room & door overlays from PDF page text/vectors.

    Snaps room boundaries to actual extracted vector rectangles where available
    so per-viewport 2-point scale calibration yields real-world millimeter geometry.
    """
    if cbg.file_type not in ("pdf", "png") or not cbg.pdf_pages:
        return cbg

    storey = cbg.storeys[0]
    overlays: List[Dict[str, Any]] = []
    rooms: List[RoomNode] = []
    doors: List[DoorNode] = []

    room_idx = 0
    door_idx = 0

    for page in cbg.pdf_pages:
        for lbl in page.text_labels:
            txt = lbl.get("text", "").strip()
            bb = lbl.get("bbox_norm", [0, 0, 0, 0])
            cx = 0.5 * (bb[0] + bb[2])
            cy = 0.5 * (bb[1] + bb[3])
            if cy < 0.08:
                continue
            vp = _find_viewport_for_point(page.viewports, cx, cy)
            vp_id = vp.viewport_id if vp else f"vp_p{page.page_num}_main"
            vp_bb = vp.bbox_norm if vp else [0.02, 0.02, 0.98, 0.98]
            low = txt.lower()

            if any(skip in low for skip in ("scale", "viewport", "calibration", "sheet", "drawing", "verify")):
                continue

            # Check doors BEFORE rooms (so "D1 Meeting Door" is classified as DoorNode!)
            if re.search(r"\bD\d+\b", txt) or "door" in low:
                door_idx += 1
                cw_hint = None
                m_w = re.search(r"(\d{3,4})\s*mm", txt)
                if m_w:
                    cw_hint = float(m_w.group(1))
                # Size door bbox to reflect nominal door span (~0.019 norm width at 1:100)
                cand_bb = [
                    round(max(0.02, cx - 0.0095), 4),
                    round(max(0.02, cy - 0.006), 4),
                    round(min(0.98, cx + 0.0095), 4),
                    round(min(0.98, cy + 0.006), 4),
                ]
                door = DoorNode(
                    id=f"pdf_door_{door_idx}",
                    name=txt.split("(")[0].strip(),
                    storey_name=storey.name,
                    clear_width_mm=cw_hint,
                    clear_width_method="visual_label_draft" if cw_hint else "unverified",
                    is_exit_door=("exit" in low or "stair" in low),
                    is_accessible_route=True,
                    viewport_id=vp_id,
                    page_num=page.page_num,
                    bbox_norm=cand_bb,
                    source_precision=SourcePrecision.PDF_RASTER_UNCONFIRMED,
                )
                doors.append(door)
                overlays.append(
                    {
                        "overlay_id": door.id,
                        "kind": "door",
                        "label": door.name,
                        "viewport_id": vp_id,
                        "page_num": page.page_num,
                        "bbox_norm": cand_bb,
                        "confirmed": False,
                    }
                )
                continue

            if any(k in low for k in ("corridor", "washroom", "office", "meeting", "stair", "lobby")):
                room_idx += 1
                if "accessible" in low and ("washroom" in low or "wc" in low):
                    rtype = "accessible_washroom"
                elif "corridor" in low:
                    rtype = "corridor"
                elif "stair" in low:
                    rtype = "staircase"
                elif "meeting" in low:
                    rtype = "meeting_room"
                elif "office" in low:
                    rtype = "office"
                else:
                    rtype = "general"

                snapped = _smallest_enclosing_rect(page.vector_rects_norm, cx, cy, vp_bb)
                if snapped is not None:
                    cand_bb = snapped
                elif rtype == "corridor":
                    cand_bb = [
                        round(max(vp_bb[0] + 0.02, cx - 0.19), 4),
                        round(max(vp_bb[1] + 0.05, cy - 0.023), 4),
                        round(min(vp_bb[2] - 0.02, cx + 0.19), 4),
                        round(min(vp_bb[3] - 0.05, cy + 0.023), 4),
                    ]
                else:
                    cand_bb = [
                        round(max(vp_bb[0] + 0.02, cx - 0.08), 4),
                        round(max(vp_bb[1] + 0.05, cy - 0.08), 4),
                        round(min(vp_bb[2] - 0.02, cx + 0.08), 4),
                        round(min(vp_bb[3] - 0.05, cy + 0.08), 4),
                    ]

                cw_hint = None
                cl_hint = None
                m_box = re.search(r"(\d{3,4})\s*[xX]\s*(\d{3,4})\s*mm", txt)
                if m_box:
                    cw_hint = float(min(int(m_box.group(1)), int(m_box.group(2))))
                    cl_hint = float(max(int(m_box.group(1)), int(m_box.group(2))))
                else:
                    m_w = re.search(r"(\d{3,4})\s*mm", txt)
                    if m_w:
                        cw_hint = float(m_w.group(1))
                        cl_hint = cw_hint * 6.0 if rtype == "corridor" else cw_hint

                rm = RoomNode(
                    id=f"pdf_room_{room_idx}",
                    name=txt.split("(")[0].strip(),
                    room_type=rtype,
                    storey_name=storey.name,
                    clear_width_mm=cw_hint,
                    clear_length_mm=cl_hint,
                    is_accessible_washroom=(rtype == "accessible_washroom"),
                    is_exit_stair=(rtype == "staircase"),
                    viewport_id=vp_id,
                    page_num=page.page_num,
                    bbox_norm=cand_bb,
                    source_precision=SourcePrecision.PDF_RASTER_UNCONFIRMED,
                )
                rooms.append(rm)
                overlays.append(
                    {
                        "overlay_id": rm.id,
                        "kind": "room",
                        "label": rm.name,
                        "room_type": rtype,
                        "viewport_id": vp_id,
                        "page_num": page.page_num,
                        "bbox_norm": cand_bb,
                        "confirmed": False,
                    }
                )

    storey.rooms = rooms
    storey.doors = doors
    cbg.draft_overlays = overlays
    return cbg
