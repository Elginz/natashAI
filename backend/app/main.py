"""natashAI Headless Compliance API & Single-Port Web Workspace Server."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import uuid
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.agents.draft_vision_extractor import extract_draft_overlays
from app.agents.llm_client import (
    LLMConfig,
    MODEL_CATALOG,
    get_default_model_id,
    get_env_providers_configured,
    load_dotenv_if_present,
)
from app.agents.orchestrator import answer_remediation_chat, run_compliance_orchestration
from app.engine.remediator import (
    apply_remediation_proposal,
    detect_remediation_intent,
    propose_remediation,
)
from app.engine.skill_loader import SkillRegistry
from app.exporters import export_annotated_pdf_bytes, export_bcf_bytes, export_xlsx_bytes
from app.parsers.dxf_parser import parse_dxf_to_cbg
from app.parsers.ifc_parser import parse_ifc_to_cbg
from app.parsers.pdf_preprocessor import (
    apply_viewport_calibration_to_cbg,
    calibrate_viewport_scale,
    preprocess_pdf_or_image_to_cbg,
)
from app.schemas.cbg import CanonicalBuildingGraph
from app.schemas.finding import ComplianceRunResult, ProjectContext, TraceEvent
from app.schemas.remediation import RemediationProposal

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
load_dotenv_if_present(REPO_ROOT)

SKILLS_ROOT = os.path.join(REPO_ROOT, "skills")
FIXTURES_DIR = os.path.join(REPO_ROOT, "evals", "fixtures")
DATA_DIR = os.path.join(REPO_ROOT, "backend", "data")
UPLOADS_DIR = os.path.join(DATA_DIR, "uploads")
FRONTEND_DIST = os.path.join(REPO_ROOT, "frontend", "dist")

os.makedirs(UPLOADS_DIR, exist_ok=True)

SAMPLE_CATALOG: Dict[str, Dict[str, Any]] = {
    "sg_office_tower_level3": {
        "sample_id": "sg_office_tower_level3",
        "title": "SG Office Tower L03 (IFC-SG)",
        "file_type": "ifc",
        "filename": "sg_office_tower_level3.ifc",
        "description": "Commercial office Level 03 IFC4 / IFC-SG model with SGPset properties, multi-flight stair, ramp, railings, windows, seeded violations, plus valid AC server room & 920mm window sill exemptions.",
        "default_context": {
            "purpose_group": "PG_IV",
            "purpose_group_label": "Purpose Group IV (Office)",
            "is_sprinklered": False,
            "is_new_erection": True,
            "gfa_sqm": 18500.0,
            "target_submission_date": "2026-12-16",
        },
    },
    "sg_dirty_regression": {
        "sample_id": "sg_dirty_regression",
        "title": "Dirty BIM Regression (IFC)",
        "file_type": "ifc",
        "filename": "sg_dirty_regression.ifc",
        "description": "Messy real-world regression IFC: missing corridor IfcSpace, unstyled B-Rep door without lining specs (TIER3_MISSING_DATA), and internal door missing Pset_DoorCommon.FireRating (IDS 1.0 failure).",
        "default_context": {
            "purpose_group": "PG_IV",
            "purpose_group_label": "Purpose Group IV (Office)",
            "is_sprinklered": False,
            "is_new_erection": True,
            "gfa_sqm": 8200.0,
            "target_submission_date": "2026-12-16",
        },
    },
    "sg_office_floorplan_2d": {
        "sample_id": "sg_office_floorplan_2d",
        "title": "Office Plan (DXF)",
        "file_type": "dxf",
        "filename": "sg_office_floorplan_2d.dxf",
        "description": "2D AutoCAD DXF floorplan ($INSUNITS=4 mm) with architectural layers, XREF/exploded-door audit, narrow corridor, and under-width door.",
        "default_context": {
            "purpose_group": "PG_IV",
            "purpose_group_label": "Purpose Group IV (Office)",
            "is_sprinklered": False,
            "is_new_erection": True,
            "gfa_sqm": 4200.0,
            "target_submission_date": "2026-12-16",
        },
    },
    "sg_office_floorplan_2d_pdf": {
        "sample_id": "sg_office_floorplan_2d_pdf",
        "title": "Multi-Scale Plan (PDF)",
        "file_type": "pdf",
        "filename": "sg_office_floorplan_2d.pdf",
        "description": "Multi-scale vector architectural PDF combining a 1:100 main office plan and a 1:20 accessible washroom inset box on one sheet for per-viewport 2-point scale calibration.",
        "default_context": {
            "purpose_group": "PG_IV",
            "purpose_group_label": "Purpose Group IV (Office)",
            "is_sprinklered": False,
            "is_new_erection": True,
            "gfa_sqm": 3800.0,
            "target_submission_date": "2026-12-16",
        },
    },
}


class CalibrateViewportRequest(BaseModel):
    viewport_id: str
    page_num: int = 1
    point_a_norm: List[float] = Field(..., min_length=2, max_length=2)
    point_b_norm: List[float] = Field(..., min_length=2, max_length=2)
    known_distance_mm: float = Field(..., gt=0)


class ConfirmLayersRequest(BaseModel):
    layer_mapping: Dict[str, str]


class RunComplianceRequest(BaseModel):
    project_context: Optional[ProjectContext] = None
    llm_config: Optional[LLMConfig] = None


class ChatRequest(BaseModel):
    message: str
    selected_finding_id: Optional[str] = None
    llm_config: Optional[LLMConfig] = None


class ProposeRemediationRequest(BaseModel):
    finding_ids: Optional[List[str]] = None
    instruction: Optional[str] = None
    llm_config: Optional[LLMConfig] = None


class ApplyRemediationRequest(BaseModel):
    proposal_id: str
    op_ids: Optional[List[str]] = None
    llm_config: Optional[LLMConfig] = None


app = FastAPI(
    title="natashAI Compliance Engine API",
    version="1.0.0",
    description="Singapore Neuro-Symbolic Architectural Compliance Workspace",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

registry = SkillRegistry(SKILLS_ROOT)

# In-memory active session store (local-first; zero external persistence required)
PROJECTS: Dict[str, CanonicalBuildingGraph] = {}
PROJECT_CONTEXTS: Dict[str, ProjectContext] = {}
PROJECT_REVISIONS: Dict[str, int] = {}
PROJECT_HISTORY: Dict[str, List[Dict[str, Any]]] = {}
PROPOSALS: Dict[str, RemediationProposal] = {}
RUNS: Dict[str, ComplianceRunResult] = {}
PROJECT_WS_SUBSCRIBERS: Dict[str, List[WebSocket]] = {}
RUN_WS_SUBSCRIBERS: Dict[str, List[WebSocket]] = {}


def _make_trace_broadcaster(project_id: str):
    async def broadcast_trace(ev: TraceEvent) -> None:
        payload = json.dumps({"type": "trace", "event": ev.model_dump()})
        dead: List[WebSocket] = []
        for ws in PROJECT_WS_SUBSCRIBERS.get(project_id, []):
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        for d in dead:
            if d in PROJECT_WS_SUBSCRIBERS.get(project_id, []):
                PROJECT_WS_SUBSCRIBERS[project_id].remove(d)

    return broadcast_trace


def _parse_file_into_project(file_path: str, project_id: str, filename: str) -> CanonicalBuildingGraph:
    ext = os.path.splitext(filename)[1].lower()
    if ext == ".ifc":
        cbg = parse_ifc_to_cbg(file_path, project_id=project_id, filename=filename)
    elif ext == ".dxf":
        cbg = parse_dxf_to_cbg(file_path, project_id=project_id, filename=filename)
    elif ext in (".pdf", ".png", ".jpg", ".jpeg"):
        render_dir = os.path.join(UPLOADS_DIR, project_id, "pages")
        cbg = preprocess_pdf_or_image_to_cbg(
            file_path,
            project_id=project_id,
            render_output_dir=render_dir,
            filename=filename,
        )
        cbg = extract_draft_overlays(cbg)
    else:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported file extension '{ext}'. Supported formats: .ifc, .dxf, .pdf, .png, .jpg",
        )
    PROJECTS[project_id] = cbg
    PROJECT_REVISIONS[project_id] = 0
    PROJECT_HISTORY[project_id] = []
    return cbg


@app.get("/api/health")
def health() -> Dict[str, Any]:
    return {
        "status": "ok",
        "service": "natashAI",
        "version": "1.0.0",
        "skills_loaded": len(registry.list_skill_summaries()),
        "frontend_built": os.path.isdir(FRONTEND_DIST),
    }


@app.get("/api/models")
def list_models() -> Dict[str, Any]:
    return {
        "default_model": get_default_model_id(),
        "models": MODEL_CATALOG,
        "env_providers_configured": get_env_providers_configured(),
    }


@app.get("/api/skills")
def list_skills() -> Dict[str, Any]:
    return {"skills": registry.list_skill_summaries()}


@app.get("/api/samples")
def list_samples() -> Dict[str, Any]:
    items = []
    for sid, meta in SAMPLE_CATALOG.items():
        fpath = os.path.join(FIXTURES_DIR, meta["filename"])
        items.append({**meta, "available": os.path.exists(fpath)})
    return {"samples": items}


@app.post("/api/projects/load-sample/{sample_id}")
def load_sample_project(sample_id: str) -> Dict[str, Any]:
    meta = SAMPLE_CATALOG.get(sample_id)
    if not meta:
        raise HTTPException(status_code=404, detail=f"Unknown sample_id '{sample_id}'")
    src_path = os.path.join(FIXTURES_DIR, meta["filename"])
    if not os.path.exists(src_path):
        raise HTTPException(
            status_code=404,
            detail=f"Fixture file missing at {src_path}. Run evals/generate_fixtures.py first.",
        )

    project_id = f"proj_{sample_id}_{uuid.uuid4().hex[:6]}"
    cbg = _parse_file_into_project(src_path, project_id=project_id, filename=meta["filename"])
    ctx = ProjectContext(**meta["default_context"])
    PROJECT_CONTEXTS[project_id] = ctx
    return {
        "project_id": project_id,
        "sample_id": sample_id,
        "cbg": cbg.model_dump(),
        "project_context": ctx.model_dump(),
    }


@app.post("/api/projects/upload")
async def upload_project(file: UploadFile = File(...)) -> Dict[str, Any]:
    filename = file.filename or "drawing.ifc"
    project_id = f"proj_{uuid.uuid4().hex[:10]}"
    proj_dir = os.path.join(UPLOADS_DIR, project_id)
    os.makedirs(proj_dir, exist_ok=True)
    dst_path = os.path.join(proj_dir, os.path.basename(filename))

    with open(dst_path, "wb") as out:
        shutil.copyfileobj(file.file, out)

    cbg = _parse_file_into_project(dst_path, project_id=project_id, filename=filename)
    ctx = ProjectContext()
    PROJECT_CONTEXTS[project_id] = ctx
    return {
        "project_id": project_id,
        "cbg": cbg.model_dump(),
        "project_context": ctx.model_dump(),
    }


@app.get("/api/projects/{project_id}")
def get_project(project_id: str) -> Dict[str, Any]:
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    ctx = PROJECT_CONTEXTS.get(project_id, ProjectContext())
    return {"project_id": project_id, "cbg": cbg.model_dump(), "project_context": ctx.model_dump()}


@app.get("/api/projects/{project_id}/pages/{page_num}.png")
def get_pdf_page_image(project_id: str, page_num: int):
    img_path = os.path.join(UPLOADS_DIR, project_id, "pages", f"page_{page_num}.png")
    if not os.path.exists(img_path):
        raise HTTPException(status_code=404, detail="Rendered page image not found")
    return FileResponse(img_path, media_type="image/png")


@app.post("/api/projects/{project_id}/calibrate-viewport")
def calibrate_viewport(project_id: str, req: CalibrateViewportRequest) -> Dict[str, Any]:
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    page = next((p for p in cbg.pdf_pages if p.page_num == req.page_num), None)
    if not page:
        raise HTTPException(status_code=404, detail=f"Page {req.page_num} not found")
    vp = next((v for v in page.viewports if v.viewport_id == req.viewport_id), None)
    if not vp:
        raise HTTPException(status_code=404, detail=f"Viewport {req.viewport_id} not found")

    try:
        calibrate_viewport_scale(
            viewport=vp,
            page_meta=page,
            point_a_norm=req.point_a_norm,
            point_b_norm=req.point_b_norm,
            known_distance_mm=req.known_distance_mm,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    apply_viewport_calibration_to_cbg(cbg, vp)
    return {"project_id": project_id, "viewport": vp.model_dump(), "cbg": cbg.model_dump()}


@app.post("/api/projects/{project_id}/confirm-layers")
def confirm_dxf_layers(project_id: str, req: ConfirmLayersRequest) -> Dict[str, Any]:
    cbg = PROJECTS.get(project_id)
    if not cbg or cbg.file_type != "dxf" or not cbg.source_file_path:
        raise HTTPException(status_code=404, detail="DXF project not found")

    updated = parse_dxf_to_cbg(
        dxf_path=cbg.source_file_path,
        project_id=project_id,
        filename=cbg.filename,
        layer_mapping_override=req.layer_mapping,
        layer_mapping_confirmed=True,
    )
    PROJECTS[project_id] = updated
    return {"project_id": project_id, "cbg": updated.model_dump()}


@app.post("/api/projects/{project_id}/run")
async def run_compliance(
    project_id: str,
    req: Optional[RunComplianceRequest] = None,
) -> Dict[str, Any]:
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")

    ctx = (req.project_context if req and req.project_context else None) or PROJECT_CONTEXTS.get(
        project_id, ProjectContext()
    )
    PROJECT_CONTEXTS[project_id] = ctx

    result = await run_compliance_orchestration(
        cbg=cbg,
        context=ctx,
        registry=registry,
        emit_trace=_make_trace_broadcaster(project_id),
        llm_config=req.llm_config if req else None,
    )
    RUNS[result.run_id] = result
    return result.model_dump()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> Dict[str, Any]:
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    return res.model_dump()


@app.post("/api/runs/{run_id}/chat")
def chat_with_run(run_id: str, req: ChatRequest) -> Dict[str, Any]:
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    cbg = PROJECTS.get(res.project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Associated project not found")

    proposal: Optional[RemediationProposal] = None
    if detect_remediation_intent(req.message):
        low = req.message.lower()
        broad_terms = (
            "all",
            "everything",
            "entire",
            "door",
            "stair",
            "headroom",
            "riser",
            "tread",
            "railing",
            "barrier",
            "ramp",
            "washroom",
            "toilet",
            "window",
            "ventilation",
            "corridor",
            "sprinkler",
            "fire",
            "conflict",
            "exit",
            "travel",
        )
        use_specific = bool(
            req.selected_finding_id
            and not any(t in low for t in broad_terms)
        )
        candidate_prop = propose_remediation(
            run_result=res,
            cbg=cbg,
            finding_ids=[req.selected_finding_id] if use_specific and req.selected_finding_id else None,
            instruction=req.message,
        )
        if candidate_prop.operations:
            PROPOSALS[candidate_prop.proposal_id] = candidate_prop
            proposal = candidate_prop

    return answer_remediation_chat(
        run_result=res,
        cbg=cbg,
        user_message=req.message,
        selected_finding_id=req.selected_finding_id,
        registry=registry,
        remediation_proposal=proposal,
        llm_config=req.llm_config,
    )


@app.post("/api/runs/{run_id}/remediate/propose")
def propose_run_remediation(run_id: str, req: ProposeRemediationRequest) -> Dict[str, Any]:
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    cbg = PROJECTS.get(res.project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Associated project not found")

    proposal = propose_remediation(
        run_result=res,
        cbg=cbg,
        finding_ids=req.finding_ids,
        instruction=req.instruction,
    )
    PROPOSALS[proposal.proposal_id] = proposal
    return proposal.model_dump()


@app.post("/api/runs/{run_id}/remediate/apply")
async def apply_run_remediation(run_id: str, req: ApplyRemediationRequest) -> Dict[str, Any]:
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    proposal = PROPOSALS.get(req.proposal_id)
    if not proposal:
        raise HTTPException(status_code=404, detail="Remediation proposal not found")
    project_id = res.project_id
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Associated project not found")
    ctx = PROJECT_CONTEXTS.get(project_id, res.project_context)

    current_rev = PROJECT_REVISIONS.get(project_id, 0)
    next_rev = current_rev + 1
    before_count = len(res.findings)

    # Snapshot current state onto revision history stack before mutating
    PROJECT_HISTORY.setdefault(project_id, []).append(
        {
            "revision": current_rev,
            "source_file_path": cbg.source_file_path,
            "filename": cbg.filename,
            "file_type": cbg.file_type,
            "project_context": ctx.model_copy(deep=True),
            "revision_markups": [m.model_copy(deep=True) for m in cbg.revision_markups],
            "cbg_snapshot": cbg.model_copy(deep=True) if cbg.file_type not in ("ifc", "dxf") else None,
            "dxf_layer_mapping": dict(cbg.dxf_audit.layer_mapping) if cbg.dxf_audit else None,
            "dxf_layer_confirmed": bool(cbg.dxf_audit.layer_mapping_confirmed) if cbg.dxf_audit else False,
            "findings_count": before_count,
            "proposal_id": proposal.proposal_id,
            "summary": proposal.title,
        }
    )

    try:
        applied = await apply_remediation_proposal(
            project_id=project_id,
            cbg=cbg,
            context=ctx,
            proposal=proposal,
            selected_op_ids=req.op_ids,
            registry=registry,
            revision_number=next_rev,
            before_findings_count=before_count,
            emit_trace=_make_trace_broadcaster(project_id),
            llm_config=req.llm_config,
        )
    except Exception as exc:
        # Roll back history snapshot on failure
        if PROJECT_HISTORY.get(project_id):
            PROJECT_HISTORY[project_id].pop()
        raise HTTPException(status_code=400, detail=f"Failed to apply remediation: {exc}")

    new_cbg: CanonicalBuildingGraph = applied["cbg"]
    new_ctx: ProjectContext = applied["project_context"]
    new_run: ComplianceRunResult = applied["run_result"]

    PROJECTS[project_id] = new_cbg
    PROJECT_CONTEXTS[project_id] = new_ctx
    PROJECT_REVISIONS[project_id] = next_rev
    RUNS[new_run.run_id] = new_run

    return {
        "project_id": project_id,
        "cbg": new_cbg.model_dump(),
        "project_context": new_ctx.model_dump(),
        "run_result": new_run.model_dump(),
        "revision": next_rev,
        "can_undo": len(PROJECT_HISTORY.get(project_id, [])) > 0,
        "before_count": applied["before_findings_count"],
        "after_count": applied["after_findings_count"],
        "resolved_count": applied["resolved_count"],
        "applied_op_ids": applied["applied_op_ids"],
        "download_patched_url": applied["download_patched_url"],
    }


@app.post("/api/projects/{project_id}/remediate/undo")
async def undo_project_remediation(project_id: str) -> Dict[str, Any]:
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    history = PROJECT_HISTORY.get(project_id, [])
    if not history:
        raise HTTPException(status_code=400, detail="No remediation revision to undo")

    prev = history.pop()
    prev_rev = int(prev["revision"])
    prev_ctx: ProjectContext = prev["project_context"]
    prev_prop_id = prev.get("proposal_id")
    if prev_prop_id and prev_prop_id in PROPOSALS:
        PROPOSALS[prev_prop_id].status = "REVERTED"

    # Re-parse prior IFC/DXF or restore non-destructive PDF/PNG snapshot
    file_type = prev["file_type"].lower()
    src_path = prev["source_file_path"]
    if file_type == "ifc" and src_path and os.path.exists(src_path):
        restored_cbg = parse_ifc_to_cbg(src_path, project_id=project_id, filename=prev["filename"])
    elif file_type == "dxf" and src_path and os.path.exists(src_path):
        restored_cbg = parse_dxf_to_cbg(
            src_path,
            project_id=project_id,
            filename=prev["filename"],
            layer_mapping_override=prev.get("dxf_layer_mapping"),
            layer_mapping_confirmed=bool(prev.get("dxf_layer_confirmed", False)),
        )
    elif prev.get("cbg_snapshot") is not None:
        restored_cbg = prev["cbg_snapshot"]
        restored_cbg.revision_markups = list(prev.get("revision_markups", []))
    else:
        restored_cbg = cbg.model_copy(deep=True)
        restored_cbg.revision_markups = list(prev.get("revision_markups", []))

    new_run = await run_compliance_orchestration(
        cbg=restored_cbg,
        context=prev_ctx,
        registry=registry,
        emit_trace=_make_trace_broadcaster(project_id),
    )

    PROJECTS[project_id] = restored_cbg
    PROJECT_CONTEXTS[project_id] = prev_ctx
    PROJECT_REVISIONS[project_id] = prev_rev
    RUNS[new_run.run_id] = new_run

    download_url = (
        f"/api/projects/{project_id}/download-patched"
        if prev_rev > 0 and file_type in ("ifc", "dxf")
        else None
    )

    return {
        "project_id": project_id,
        "cbg": restored_cbg.model_dump(),
        "project_context": prev_ctx.model_dump(),
        "run_result": new_run.model_dump(),
        "revision": prev_rev,
        "can_undo": len(history) > 0,
        "before_count": prev.get("findings_count", len(new_run.findings)),
        "after_count": len(new_run.findings),
        "resolved_count": 0,
        "download_patched_url": download_url,
    }


@app.get("/api/projects/{project_id}/download-patched")
def download_patched_model(project_id: str):
    cbg = PROJECTS.get(project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    rev = PROJECT_REVISIONS.get(project_id, 0)
    if cbg.file_type.lower() not in ("ifc", "dxf"):
        raise HTTPException(
            status_code=400,
            detail="Download patched model is available for IFC and DXF projects. Use Export PDF for marked-up PDF sheets.",
        )
    if not cbg.source_file_path or not os.path.exists(cbg.source_file_path):
        raise HTTPException(status_code=404, detail="Patched model file not found on disk")

    ext = os.path.splitext(cbg.filename)[1].lower() or f".{cbg.file_type.lower()}"
    base = os.path.splitext(os.path.basename(cbg.filename))[0]
    dl_name = f"natashAI_{base}_rev{rev}{ext}"
    media_type = "application/x-step" if ext == ".ifc" else "application/dxf"
    return FileResponse(
        cbg.source_file_path,
        media_type=media_type,
        filename=dl_name,
    )


@app.get("/api/runs/{run_id}/export/bcf")
def export_bcf(run_id: str):
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    cbg = PROJECTS.get(res.project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    data = export_bcf_bytes(res, cbg)
    return Response(
        content=data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="natashAI_{run_id}.bcfzip"'},
    )


@app.get("/api/runs/{run_id}/export/pdf")
def export_pdf(run_id: str):
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    cbg = PROJECTS.get(res.project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    data = export_annotated_pdf_bytes(res, cbg)
    return Response(
        content=data,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="natashAI_{run_id}_redline.pdf"'},
    )


@app.get("/api/runs/{run_id}/export/xlsx")
def export_xlsx(run_id: str):
    res = RUNS.get(run_id)
    if not res:
        raise HTTPException(status_code=404, detail="Compliance run not found")
    cbg = PROJECTS.get(res.project_id)
    if not cbg:
        raise HTTPException(status_code=404, detail="Project not found")
    data = export_xlsx_bytes(res, cbg)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="natashAI_{run_id}_register.xlsx"'},
    )


@app.websocket("/ws/runs/{run_id}")
async def ws_run_stream(websocket: WebSocket, run_id: str) -> None:
    await websocket.accept()
    RUN_WS_SUBSCRIBERS.setdefault(run_id, []).append(websocket)
    try:
        # Replay completed trace events if run already exists
        if run_id in RUNS:
            for ev in RUNS[run_id].trace:
                await websocket.send_text(json.dumps({"type": "trace", "event": ev.model_dump()}))
            await websocket.send_text(json.dumps({"type": "complete", "run_id": run_id}))
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in RUN_WS_SUBSCRIBERS.get(run_id, []):
            RUN_WS_SUBSCRIBERS[run_id].remove(websocket)


@app.websocket("/ws/projects/{project_id}")
async def ws_project_stream(websocket: WebSocket, project_id: str) -> None:
    await websocket.accept()
    PROJECT_WS_SUBSCRIBERS.setdefault(project_id, []).append(websocket)
    try:
        while True:
            msg = await websocket.receive_text()
            if msg == "ping":
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    finally:
        if websocket in PROJECT_WS_SUBSCRIBERS.get(project_id, []):
            PROJECT_WS_SUBSCRIBERS[project_id].remove(websocket)


# Single-port SPA serving for built frontend/dist
if os.path.isdir(os.path.join(FRONTEND_DIST, "assets")):
    app.mount("/assets", StaticFiles(directory=os.path.join(FRONTEND_DIST, "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/") or full_path.startswith("ws/"):
        raise HTTPException(status_code=404, detail="Not found")
    index_path = os.path.join(FRONTEND_DIST, "index.html")
    if os.path.exists(index_path):
        candidate = os.path.join(FRONTEND_DIST, full_path)
        if full_path and os.path.isfile(candidate):
            return FileResponse(candidate)
        return FileResponse(index_path)
    return {
        "service": "natashAI API",
        "status": "running",
        "note": "Frontend build not found yet at frontend/dist/index.html. Run npm run build in frontend/.",
    }
