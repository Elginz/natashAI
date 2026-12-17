"""Pure deterministic PyMuPDF (fitz) preprocessor for 2D PDF and PNG/JPG sheets.

Zero LLM calls live inside this module. Vision draft extraction is decoupled
into backend/app/agents/draft_vision_extractor.py.
"""
from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import pymupdf as fitz  # PyMuPDF
from PIL import Image

from app.schemas.cbg import (
    CanonicalBuildingGraph,
    DoorNode,
    PdfPageMeta,
    RoomNode,
    SourcePrecision,
    StoreyData,
    ViewportScaleBox,
)

PT_TO_MM_PAPER = 25.4 / 72.0


def _detect_viewport_boxes_from_text(
    text_labels: List[Dict[str, Any]],
    page_num: int,
) -> List[ViewportScaleBox]:
    """Detect candidate multi-scale viewports from drawing title labels (e.g., 1:100, 1:20)."""
    scale_labels: List[Tuple[str, str, List[float]]] = []
    seen_ratios = set()
    for item in text_labels:
        txt = item.get("text", "")
        bb = item["bbox_norm"]
        # Skip sheet title banners at the very top margin
        if bb[1] < 0.07:
            continue
        m = re.search(r"1\s*:\s*(\d{2,3})", txt)
        if m:
            ratio = f"1:{m.group(1)}"
            if ratio not in seen_ratios:
                seen_ratios.add(ratio)
                scale_labels.append((txt, ratio, bb))

    if len(scale_labels) >= 2:
        # Sort left to right to partition multi-scale drawing sheets cleanly
        scale_labels.sort(key=lambda x: x[2][0])
        viewports: List[ViewportScaleBox] = []
        left_txt, left_ratio, _ = scale_labels[0]
        right_txt, right_ratio, right_bb = scale_labels[1]
        split_x = max(0.55, min(0.68, right_bb[0] - 0.02))
        viewports.append(
            ViewportScaleBox(
                viewport_id=f"vp_p{page_num}_main",
                label=left_txt[:48] or f"Main Plan ({left_ratio})",
                page_num=page_num,
                bbox_norm=[0.03, 0.08, round(split_x, 3), 0.92],
                scale_ratio_label=left_ratio,
                confirmed=False,
            )
        )
        viewports.append(
            ViewportScaleBox(
                viewport_id=f"vp_p{page_num}_detail",
                label=right_txt[:48] or f"Detail Inset ({right_ratio})",
                page_num=page_num,
                bbox_norm=[round(split_x + 0.01, 3), 0.08, 0.97, 0.92],
                scale_ratio_label=right_ratio,
                confirmed=False,
            )
        )
        return viewports

    ratio_hint = scale_labels[0][1] if scale_labels else None
    return [
        ViewportScaleBox(
            viewport_id=f"vp_p{page_num}_main",
            label=f"Sheet Viewport ({ratio_hint})" if ratio_hint else "Main Plan Viewport",
            page_num=page_num,
            bbox_norm=[0.03, 0.06, 0.97, 0.92],
            scale_ratio_label=ratio_hint,
            confirmed=False,
        )
    ]


def calibrate_viewport_scale(
    viewport: ViewportScaleBox,
    page_meta: PdfPageMeta,
    point_a_norm: List[float],
    point_b_norm: List[float],
    known_distance_mm: float,
) -> ViewportScaleBox:
    """Compute exact per-viewport scale transform from a 2-point calibration bar."""
    if known_distance_mm <= 0:
        raise ValueError("known_distance_mm must be positive")

    dx_pt = (point_b_norm[0] - point_a_norm[0]) * page_meta.width_pt
    dy_pt = (point_b_norm[1] - point_a_norm[1]) * page_meta.height_pt
    dist_pt = math.hypot(dx_pt, dy_pt)
    if dist_pt < 1e-4:
        raise ValueError("Calibration points must be distinct")

    mm_per_pt = known_distance_mm / dist_pt
    mm_per_norm_x = round(mm_per_pt * page_meta.width_pt, 3)
    mm_per_norm_y = round(mm_per_pt * page_meta.height_pt, 3)

    paper_mm = dist_pt * PT_TO_MM_PAPER
    approx_scale = max(1, int(round(known_distance_mm / paper_mm))) if paper_mm > 0 else 100

    viewport.point_a_norm = [round(point_a_norm[0], 5), round(point_a_norm[1], 5)]
    viewport.point_b_norm = [round(point_b_norm[0], 5), round(point_b_norm[1], 5)]
    viewport.known_distance_mm = round(known_distance_mm, 1)
    viewport.mm_per_norm_x = mm_per_norm_x
    viewport.mm_per_norm_y = mm_per_norm_y
    viewport.scale_ratio_label = f"1:{approx_scale}"
    viewport.confirmed = True
    return viewport


def apply_viewport_calibration_to_cbg(
    cbg: CanonicalBuildingGraph,
    viewport: ViewportScaleBox,
) -> CanonicalBuildingGraph:
    """Recompute world mm coordinates for rooms and doors inside a calibrated viewport."""
    if not viewport.confirmed or not viewport.mm_per_norm_x or not viewport.mm_per_norm_y:
        return cbg

    vx0, vy0, vx1, vy1 = viewport.bbox_norm
    mx = viewport.mm_per_norm_x
    my = viewport.mm_per_norm_y

    for st in cbg.storeys:
        for rm in st.rooms:
            if rm.viewport_id == viewport.viewport_id and rm.bbox_norm and len(rm.bbox_norm) == 4:
                x0, y0, x1, y1 = rm.bbox_norm
                wx0 = round((x0 - vx0) * mx, 1)
                wy0 = round((y0 - vy0) * my, 1)
                wx1 = round((x1 - vx0) * mx, 1)
                wy1 = round((y1 - vy0) * my, 1)
                dx = abs(wx1 - wx0)
                dy = abs(wy1 - wy0)
                rm.polygon_mm = [[wx0, wy0], [wx1, wy0], [wx1, wy1], [wx0, wy1]]
                rm.clear_width_mm = round(min(dx, dy), 1)
                rm.clear_length_mm = round(max(dx, dy), 1)
                rm.max_depth_mm = rm.clear_length_mm
                rm.area_sqm = round((dx * dy) / 1_000_000.0, 2)
                rm.source_precision = SourcePrecision.PDF_VECTOR_CALIBRATED

        for door in st.doors:
            if door.viewport_id == viewport.viewport_id and door.bbox_norm and len(door.bbox_norm) == 4:
                x0, y0, x1, y1 = door.bbox_norm
                cx = round(((x0 + x1) * 0.5 - vx0) * mx, 1)
                cy = round(((y0 + y1) * 0.5 - vy0) * my, 1)
                span_mm = round(max(abs(x1 - x0) * mx, abs(y1 - y0) * my), 1)
                door.position_mm = [cx, cy, 0.0]
                if span_mm > 200.0:
                    door.clear_width_mm = span_mm
                    door.clear_width_method = "calibrated_2d"
                door.source_precision = SourcePrecision.PDF_VECTOR_CALIBRATED

    all_confirmed = all(
        vp.confirmed
        for p in cbg.pdf_pages
        for vp in p.viewports
    )
    if all_confirmed and cbg.pdf_pages:
        cbg.source_precision = SourcePrecision.PDF_VECTOR_CALIBRATED
        cbg.topology_confirmed = True
    return cbg


def preprocess_pdf_or_image_to_cbg(
    file_path: str,
    project_id: str,
    render_output_dir: str,
    filename: Optional[str] = None,
    dpi: int = 150,
) -> CanonicalBuildingGraph:
    """Deterministically render PDF pages or raster images and extract vector metadata."""
    os.makedirs(render_output_dir, exist_ok=True)
    fname = filename or os.path.basename(file_path)
    ext = os.path.splitext(fname)[1].lower()
    pdf_pages: List[PdfPageMeta] = []
    parse_warnings: List[str] = []

    if ext == ".pdf":
        doc = fitz.open(file_path)
        for idx, page in enumerate(doc):
            pnum = idx + 1
            rect = page.rect
            pix = page.get_pixmap(dpi=dpi)
            img_path = os.path.join(render_output_dir, f"page_{pnum}.png")
            pix.save(img_path)

            drawings = page.get_drawings()
            vec_segments = sum(len(d.get("items", [])) for d in drawings)
            vec_rects_norm: List[List[float]] = []
            for d in drawings:
                r = d.get("rect")
                if r is None:
                    continue
                rw = (r.x1 - r.x0) / rect.width
                rh = (r.y1 - r.y0) / rect.height
                if 0.02 <= rw <= 0.70 and 0.02 <= rh <= 0.70:
                    vec_rects_norm.append(
                        [
                            round(r.x0 / rect.width, 4),
                            round(r.y0 / rect.height, 4),
                            round(r.x1 / rect.width, 4),
                            round(r.y1 / rect.height, 4),
                        ]
                    )

            text_labels: List[Dict[str, Any]] = []
            td = page.get_text("dict")
            for block in td.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    txt = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                    if not txt:
                        continue
                    bx0, by0, bx1, by1 = line["bbox"]
                    text_labels.append(
                        {
                            "text": txt,
                            "bbox_norm": [
                                round(bx0 / rect.width, 4),
                                round(by0 / rect.height, 4),
                                round(bx1 / rect.width, 4),
                                round(by1 / rect.height, 4),
                            ],
                        }
                    )

            viewports = _detect_viewport_boxes_from_text(text_labels, pnum)
            pdf_pages.append(
                PdfPageMeta(
                    page_num=pnum,
                    width_pt=round(float(rect.width), 2),
                    height_pt=round(float(rect.height), 2),
                    width_px=pix.width,
                    height_px=pix.height,
                    dpi=dpi,
                    image_url=f"/api/projects/{project_id}/pages/{pnum}.png",
                    has_vector_paths=vec_segments > 0,
                    vector_segment_count=vec_segments,
                    vector_rects_norm=vec_rects_norm,
                    text_labels=text_labels,
                    viewports=viewports,
                )
            )
        doc.close()
        parse_warnings.append(
            "2D PDF sheet uploaded. Confirm each viewport scale bar (e.g. 1:100 main plan vs 1:20 washroom detail) to upgrade observations to TIER2_HUMAN_CONFIRMED_2D."
        )
    else:
        img = Image.open(file_path)
        w_px, h_px = img.size
        out_path = os.path.join(render_output_dir, "page_1.png")
        img.save(out_path)
        pdf_pages.append(
            PdfPageMeta(
                page_num=1,
                width_pt=round(w_px * 72.0 / dpi, 2),
                height_pt=round(h_px * 72.0 / dpi, 2),
                width_px=w_px,
                height_px=h_px,
                dpi=dpi,
                image_url=f"/api/projects/{project_id}/pages/1.png",
                has_vector_paths=False,
                vector_segment_count=0,
                text_labels=[],
                viewports=[
                    ViewportScaleBox(
                        viewport_id="vp_p1_main",
                        label="Main Plan Viewport",
                        page_num=1,
                        bbox_norm=[0.02, 0.02, 0.98, 0.98],
                        confirmed=False,
                    )
                ],
            )
        )
        parse_warnings.append(
            "Raster image uploaded. Calibrate viewport scale before relying on 2D distances; 3D vertical rules remain unverified (TIER3_MISSING_DATA)."
        )

    storey = StoreyData(name="Sheet 01", elevation_mm=0.0)
    return CanonicalBuildingGraph(
        project_id=project_id,
        filename=fname,
        file_type="pdf" if ext == ".pdf" else "png",
        source_precision=SourcePrecision.PDF_RASTER_UNCONFIRMED,
        building_name=os.path.splitext(fname)[0],
        storeys=[storey],
        pdf_pages=pdf_pages,
        topology_confirmed=False,
        parse_warnings=parse_warnings,
        source_file_path=os.path.abspath(file_path),
    )
