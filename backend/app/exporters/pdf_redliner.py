"""Annotated PDF Redline & QP Statutory Compliance Annex Exporter."""
from __future__ import annotations

import io
from typing import List, Tuple

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph

from app.schemas.cbg import CanonicalBuildingGraph
from app.schemas.finding import ComplianceRunResult, Severity


SEV_COLOR = {
    Severity.CRITICAL: colors.HexColor("#dc2626"),
    Severity.WARNING: colors.HexColor("#d97706"),
    Severity.INFO: colors.HexColor("#0284c7"),
    Severity.PASS: colors.HexColor("#16a34a"),
}


def _draw_floorplan_redline(
    c: canvas.Canvas,
    cbg: CanonicalBuildingGraph,
    run_result: ComplianceRunResult,
    page_w: float,
    page_h: float,
) -> None:
    """Render Page 1: Title block + annotated 2D plan with numbered compliance pins."""
    c.setFillColor(colors.HexColor("#0f172a"))
    c.rect(0, page_h - 22 * mm, page_w, 22 * mm, stroke=0, fill=1)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(12 * mm, page_h - 10 * mm, f"natashAI Redline Compliance Report: {cbg.building_name}")
    c.setFont("Helvetica", 9)
    ctx = run_result.project_context
    c.drawString(
        12 * mm,
        page_h - 16 * mm,
        f"File: {cbg.filename} | Precision: {cbg.source_precision.value} | {ctx.purpose_group_label} | "
        f"Sprinklered: {'Yes' if ctx.is_sprinklered else 'No'} | Target Submission: {ctx.target_submission_date}",
    )

    # Plan frame
    plan_x = 12 * mm
    plan_y = 20 * mm
    plan_w = page_w - 24 * mm
    plan_h = page_h - 48 * mm
    c.setStrokeColor(colors.HexColor("#cbd5e1"))
    c.setFillColor(colors.HexColor("#f8fafc"))
    c.rect(plan_x, plan_y, plan_w, plan_h, stroke=1, fill=1)

    storey = cbg.storeys[0] if cbg.storeys else None
    if storey and (storey.rooms or storey.walls):
        minx, miny, maxx, maxy = storey.bounds_mm
        span_x = max(1000.0, maxx - minx)
        span_y = max(1000.0, maxy - miny)
        scale = min((plan_w - 20 * mm) / span_x, (plan_h - 20 * mm) / span_y)
        off_x = plan_x + (plan_w - span_x * scale) * 0.5
        off_y = plan_y + (plan_h - span_y * scale) * 0.5

        def to_pdf(wx: float, wy: float) -> Tuple[float, float]:
            return off_x + (wx - minx) * scale, off_y + (wy - miny) * scale

        # Draw rooms
        for rm in storey.rooms:
            if len(rm.polygon_mm) >= 3:
                p = c.beginPath()
                x0, y0 = to_pdf(rm.polygon_mm[0][0], rm.polygon_mm[0][1])
                p.moveTo(x0, y0)
                for pt in rm.polygon_mm[1:]:
                    px, py = to_pdf(pt[0], pt[1])
                    p.lineTo(px, py)
                p.close()
                fill_hex = "#e0f2fe" if rm.is_accessible_washroom else "#e2e8f0" if rm.room_type == "corridor" else "#ffffff"
                c.setFillColor(colors.HexColor(fill_hex))
                c.setStrokeColor(colors.HexColor("#94a3b8"))
                c.setLineWidth(0.7)
                c.drawPath(p, stroke=1, fill=1)
                cx = sum(pt[0] for pt in rm.polygon_mm) / len(rm.polygon_mm)
                cy = sum(pt[1] for pt in rm.polygon_mm) / len(rm.polygon_mm)
                lx, ly = to_pdf(cx, cy)
                c.setFillColor(colors.HexColor("#334155"))
                c.setFont("Helvetica", 7)
                c.drawCentredString(lx, ly, rm.name[:24])

        # Draw walls
        c.setStrokeColor(colors.HexColor("#1e293b"))
        c.setLineWidth(1.6)
        for w in storey.walls:
            sx, sy = to_pdf(w.start_mm[0], w.start_mm[1])
            ex, ey = to_pdf(w.end_mm[0], w.end_mm[1])
            c.line(sx, sy, ex, ey)

        # Draw fire travel paths
        for tp in run_result.travel_paths:
            pts = tp.get("polyline_world_mm") or []
            if len(pts) >= 2:
                c.setStrokeColor(colors.HexColor("#dc2626") if not tp.get("compliant") else colors.HexColor("#16a34a"))
                c.setLineWidth(1.8)
                c.setDash(4, 2)
                for i in range(len(pts) - 1):
                    p1 = to_pdf(pts[i][0], pts[i][1])
                    p2 = to_pdf(pts[i + 1][0], pts[i + 1][1])
                    c.line(p1[0], p1[1], p2[0], p2[1])
                c.setDash()

        # Draw numbered compliance pins
        for idx, f in enumerate(run_result.findings, start=1):
            pt = None
            for ref in f.element_refs:
                if ref.point_world_mm and len(ref.point_world_mm) >= 2:
                    pt = to_pdf(ref.point_world_mm[0], ref.point_world_mm[1])
                    break
            if pt is None:
                pt = (plan_x + 12 * mm + ((idx - 1) * 9 * mm) % (plan_w - 24 * mm), plan_y + 10 * mm)
            col = SEV_COLOR.get(f.severity, colors.HexColor("#dc2626"))
            c.setFillColor(col)
            c.setStrokeColor(colors.white)
            c.setLineWidth(1.2)
            c.circle(pt[0], pt[1], 3.8 * mm, stroke=1, fill=1)
            c.setFillColor(colors.white)
            c.setFont("Helvetica-Bold", 7.5)
            c.drawCentredString(pt[0], pt[1] - 2.5, str(idx))
    else:
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica", 11)
        c.drawCentredString(
            plan_x + plan_w * 0.5,
            plan_y + plan_h * 0.5,
            "2D Sheet Preview (See QP Compliance Register Annex on following pages)",
        )

    # Footer legend
    c.setFillColor(colors.HexColor("#334155"))
    c.setFont("Helvetica", 8)
    counts = run_result.summary_counts
    c.drawString(
        12 * mm,
        10 * mm,
        f"Summary: {counts.get('critical', 0)} Critical | {counts.get('warning', 0)} Warning | "
        f"{counts.get('exemptions', 0)} Verified Exemptions | {counts.get('tier3_missing_data', 0)} Missing Data | "
        f"Run ID: {run_result.run_id}",
    )


def export_annotated_pdf_bytes(
    run_result: ComplianceRunResult,
    cbg: CanonicalBuildingGraph,
) -> bytes:
    """Build an annotated redline PDF + QP statutory annex."""
    buf = io.BytesIO()
    page_w, page_h = landscape(A4)
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
    c.setTitle(f"natashAI Compliance Report - {cbg.building_name}")
    c.setAuthor("natashAI")
    c.setSubject("Singapore Architecture Compliance Report")

    # Page 1: Redline Plan
    _draw_floorplan_redline(c, cbg, run_result, page_w, page_h)
    c.showPage()

    # Subsequent pages: QP Compliance Register & Verbatim Clauses
    styles = getSampleStyleSheet()
    body_style = ParagraphStyle(
        "BodySmall",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.2,
        leading=10.5,
        textColor=colors.HexColor("#1e293b"),
    )
    quote_style = ParagraphStyle(
        "QuoteStyle",
        parent=styles["Normal"],
        fontName="Helvetica-Oblique",
        fontSize=7.8,
        leading=9.8,
        textColor=colors.HexColor("#475569"),
    )

    def _start_annex_page(page_title: str) -> float:
        c.setFillColor(colors.HexColor("#0f172a"))
        c.rect(0, page_h - 16 * mm, page_w, 16 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 11)
        c.drawString(12 * mm, page_h - 10.5 * mm, page_title)
        return page_h - 24 * mm

    y = _start_annex_page(f"QP Compliance Register & Statutory Clauses ({run_result.run_id})")

    # Amendment Batch Alerts block
    if run_result.amendment_alerts:
        c.setFont("Helvetica-Bold", 9)
        c.setFillColor(colors.HexColor("#92400e"))
        c.drawString(12 * mm, y, "Active Singapore Code Editions & Staggered Amendment Batch Notices:")
        y -= 4.5 * mm
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#334155"))
        for alert in run_result.amendment_alerts:
            if y < 22 * mm:
                c.showPage()
                y = _start_annex_page("QP Compliance Register (Continued)")
            c.drawString(14 * mm, y, f"[{alert.status}] {alert.message[:140]}")
            y -= 4.2 * mm
        y -= 3 * mm

    for idx, f in enumerate(run_result.findings, start=1):
        if y < 38 * mm:
            c.showPage()
            y = _start_annex_page("QP Compliance Register (Continued)")

        col = SEV_COLOR.get(f.severity, colors.HexColor("#334155"))
        c.setFillColor(col)
        c.rect(12 * mm, y - 4 * mm, 3 * mm, 16 * mm, stroke=0, fill=1)

        c.setFillColor(colors.HexColor("#0f172a"))
        c.setFont("Helvetica-Bold", 9)
        elem_names = ", ".join(r.element_name or r.ifc_guid or "Model" for r in f.element_refs[:2]) or "Project"
        c.drawString(
            17 * mm,
            y + 8 * mm,
            f"#{idx} [{f.severity.value}] {f.agency} {f.clause_id} | {f.verification_tier.value} | Element: {elem_names}",
        )
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#334155"))
        c.drawString(
            17 * mm,
            y + 3.5 * mm,
            f"Measured: {f.measured_value}   |   Required: {f.required_threshold}   |   Edition: {f.code_edition}",
        )

        p_sum = Paragraph(f"<b>Summary:</b> {f.summary}", body_style)
        w_s, h_s = p_sum.wrap(page_w - 30 * mm, 24 * mm)
        p_sum.drawOn(c, 17 * mm, y + 1.5 * mm - h_s)

        p_q = Paragraph(f"<b>Statutory Text:</b> {f.verbatim_quote}", quote_style)
        w_q, h_q = p_q.wrap(page_w - 30 * mm, 26 * mm)
        p_q.drawOn(c, 17 * mm, y - h_s - h_q)

        y -= max(24 * mm, h_s + h_q + 12 * mm)

    if cbg.revision_markups:
        if y < 35 * mm:
            c.showPage()
            y = _start_annex_page("Non-Destructive Sheet Revision Markups")
        c.setFont("Helvetica-Bold", 9.5)
        c.setFillColor(colors.HexColor("#067647"))
        c.drawString(12 * mm, y, f"Applied Sheet Revision Markups ({len(cbg.revision_markups)}):")
        y -= 5 * mm
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#334155"))
        for mk in cbg.revision_markups:
            if y < 18 * mm:
                c.showPage()
                y = _start_annex_page("Non-Destructive Sheet Revision Markups (Continued)")
            c.drawString(14 * mm, y, f"[MARKUP] {mk.label}: {mk.note[:125]}")
            y -= 4.5 * mm
        y -= 3 * mm

    if run_result.exemptions:
        if y < 35 * mm:
            c.showPage()
            y = _start_annex_page("Verified Statutory Exemptions")
        c.setFont("Helvetica-Bold", 9.5)
        c.setFillColor(colors.HexColor("#15803d"))
        c.drawString(12 * mm, y, f"Verified Statutory Exemptions ({len(run_result.exemptions)}):")
        y -= 5 * mm
        c.setFont("Helvetica", 8)
        c.setFillColor(colors.HexColor("#334155"))
        for ex in run_result.exemptions:
            if y < 18 * mm:
                c.showPage()
                y = _start_annex_page("Verified Statutory Exemptions (Continued)")
            c.drawString(14 * mm, y, f"[EXEMPT] {ex.clause_id} - {ex.summary[:130]}")
            y -= 4.5 * mm

    c.save()
    return buf.getvalue()
