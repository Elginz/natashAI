"""Excel (.xlsx) QP Compliance Register Exporter with Edition Stamps and Verbatim Quotes."""
from __future__ import annotations

import io
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.schemas.cbg import CanonicalBuildingGraph
from app.schemas.finding import ComplianceRunResult, Severity


def export_xlsx_bytes(
    run_result: ComplianceRunResult,
    cbg: CanonicalBuildingGraph,
) -> bytes:
    """Export a formatted multi-sheet Excel QP Compliance Register."""
    wb = Workbook()
    wb.properties.creator = "natashAI"
    wb.properties.title = f"natashAI QP Compliance Register - {cbg.building_name}"

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    crit_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    warn_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
    pass_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    wrap_align = Alignment(vertical="top", wrap_text=True)

    # Sheet 1: Executive Summary
    ws_sum = wb.active
    ws_sum.title = "Executive Summary"
    ctx = run_result.project_context
    meta_rows = [
        ("natashAI QP Compliance Register", ""),
        ("Project / Building", cbg.building_name),
        ("Source File", cbg.filename),
        ("Source Precision", cbg.source_precision.value),
        ("Run ID", run_result.run_id),
        ("Generated (UTC)", run_result.created_at),
        ("Purpose Group", ctx.purpose_group_label),
        ("Automatic Sprinklers", "Yes" if ctx.is_sprinklered else "No"),
        ("GFA (sqm)", ctx.gfa_sqm),
        ("CORENET X Mandatory", "Yes (>= 5,000 sqm)" if ctx.corenet_x_mandatory else "Voluntary (< 5,000 sqm)"),
        ("Target Submission Date", ctx.target_submission_date),
        ("Active Skill Pack Versions", ", ".join(f"{k} v{v}" for k, v in run_result.skill_versions.items())),
        ("", ""),
        ("Metric", "Count"),
    ]
    for r_idx, (k, v) in enumerate(meta_rows, start=1):
        ws_sum.cell(row=r_idx, column=1, value=k).font = Font(bold=(r_idx in (1, 14)))
        ws_sum.cell(row=r_idx, column=2, value=v)
    row_ptr = len(meta_rows) + 1
    for k, v in run_result.summary_counts.items():
        ws_sum.cell(row=row_ptr, column=1, value=k.replace("_", " ").title())
        ws_sum.cell(row=row_ptr, column=2, value=v)
        row_ptr += 1

    ws_sum.column_dimensions["A"].width = 34
    ws_sum.column_dimensions["B"].width = 62

    # Sheet 2: Compliance Findings
    ws_f = wb.create_sheet("Compliance Findings")
    headers = [
        "#",
        "Finding ID",
        "Agency",
        "Severity",
        "Verification Tier",
        "Clause ID",
        "Table Ref",
        "Code Edition",
        "Element / IFC GUID",
        "Measured Value",
        "Required Threshold",
        "Summary",
        "Verbatim Statutory Quote",
        "Suggested Fixes",
        "Cross-Agency Conflicts",
    ]
    ws_f.append(headers)
    ws_f.freeze_panes = "A2"
    for col_idx in range(1, len(headers) + 1):
        cell = ws_f.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(vertical="center", wrap_text=True)

    for idx, f in enumerate(run_result.findings, start=1):
        elem_str = ", ".join(
            f"{r.element_name or ''} ({r.ifc_guid or r.dxf_handle or r.storey_name or ''})".strip()
            for r in f.element_refs
        )
        row_vals = [
            idx,
            f.finding_id,
            f.agency,
            f.severity.value,
            f.verification_tier.value,
            f.clause_id,
            f.table_ref or "",
            f.code_edition,
            elem_str or "Project",
            f.measured_value,
            f.required_threshold,
            f.summary,
            f.verbatim_quote,
            "\n".join(f"- {fx}" for fx in f.suggested_fixes),
            ", ".join(f.cross_agency_conflict_ids),
        ]
        ws_f.append(row_vals)
        cur_row = ws_f.max_row
        for col_idx in range(1, len(headers) + 1):
            cell = ws_f.cell(row=cur_row, column=col_idx)
            cell.alignment = wrap_align
        sev_cell = ws_f.cell(row=cur_row, column=4)
        if f.severity == Severity.CRITICAL:
            sev_cell.fill = crit_fill
        elif f.severity == Severity.WARNING:
            sev_cell.fill = warn_fill

    col_widths = [5, 14, 10, 12, 24, 20, 22, 34, 28, 22, 28, 42, 52, 42, 22]
    for i, w in enumerate(col_widths, start=1):
        col_letter = ws_f.cell(row=1, column=i).column_letter
        ws_f.column_dimensions[col_letter].width = w

    # Sheet 3: Verified Exemptions
    ws_ex = wb.create_sheet("Verified Exemptions")
    ex_headers = ["Finding ID", "Agency", "Clause ID", "Code Edition", "Element", "Exemption Reason", "Summary", "Verbatim Statutory Quote"]
    ws_ex.append(ex_headers)
    ws_ex.freeze_panes = "A2"
    for col_idx in range(1, len(ex_headers) + 1):
        cell = ws_ex.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
    for ex in run_result.exemptions:
        elem_str = ", ".join(r.element_name or r.ifc_guid or "" for r in ex.element_refs)
        ws_ex.append([
            ex.finding_id,
            ex.agency,
            ex.clause_id,
            ex.code_edition,
            elem_str,
            ex.exemption_reason or "",
            ex.summary,
            ex.verbatim_quote,
        ])
        cur = ws_ex.max_row
        ws_ex.cell(row=cur, column=3).fill = pass_fill
        for c_i in range(1, len(ex_headers) + 1):
            ws_ex.cell(row=cur, column=c_i).alignment = wrap_align
    for i, w in enumerate([14, 10, 18, 32, 24, 34, 42, 52], start=1):
        ws_ex.column_dimensions[ws_ex.cell(row=1, column=i).column_letter].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
