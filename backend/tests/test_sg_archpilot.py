"""Comprehensive pytest suite for natashAI parsers, IDS 1.0, checkers,
Non-Dropping Citation Guard, exporters, and FastAPI endpoints.
"""
from __future__ import annotations

import asyncio
import io
import os
import sys
import zipfile
import xml.etree.ElementTree as ET

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

os.environ["NATASHAI_OFFLINE"] = "1"

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FIXTURES_DIR = os.path.join(REPO_ROOT, "evals", "fixtures")
SKILLS_DIR = os.path.join(REPO_ROOT, "skills")

from app.agents.draft_vision_extractor import extract_draft_overlays
from app.agents.orchestrator import (
    apply_non_dropping_citation_guard,
    run_compliance_orchestration,
)
from app.engine.skill_loader import SkillRegistry
from app.exporters import export_annotated_pdf_bytes, export_bcf_bytes, export_xlsx_bytes
from app.main import app
from app.parsers.dxf_parser import parse_dxf_to_cbg
from app.parsers.ifc_parser import parse_ifc_to_cbg
from app.parsers.pdf_preprocessor import (
    apply_viewport_calibration_to_cbg,
    calibrate_viewport_scale,
    preprocess_pdf_or_image_to_cbg,
)
from app.schemas.finding import ComplianceFinding, ProjectContext, Severity, VerificationTier


@pytest.fixture(scope="module")
def registry() -> SkillRegistry:
    return SkillRegistry(SKILLS_DIR)


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(app)


def test_skill_registry_loads_all_three_pinned_packs(registry: SkillRegistry):
    summaries = registry.list_skill_summaries()
    ids = {s["skill_id"] for s in summaries}
    assert ids == {"scdf_fire_code_2023", "bca_accessibility_2025", "bca_approved_doc"}
    for s in summaries:
        assert s["version"] == "1.0.0"
        assert s["clause_count"] >= 6
        assert s["has_ids"] is True


def test_ifc_parser_3step_door_resolver_and_3d_meshes():
    cbg = parse_ifc_to_cbg(os.path.join(FIXTURES_DIR, "sg_office_tower_level3.ifc"), project_id="t_ifc")
    assert len(cbg.storeys) == 1
    assert len(cbg.meshes) > 10

    doors = {d.name: d for d in cbg.storeys[0].doors}
    # Step 2: 900 - 2*40 - 45 = 775 mm (never trusts rough frame 900 mm!)
    assert doors["Door D-301 (Meeting 3B)"].clear_width_mm == 775.0
    assert doors["Door D-301 (Meeting 3B)"].clear_width_method == "lining_panel_calc"
    # Step 1: Explicit SGPset clear width
    assert doors["Door D-302 (Exit Stair S1)"].clear_width_mm == 910.0
    assert doors["Door D-302 (Exit Stair S1)"].clear_width_method == "sgpset_explicit"


def test_dirty_bim_metre_scaling_missing_space_and_unverified_door():
    cbg = parse_ifc_to_cbg(os.path.join(FIXTURES_DIR, "sg_dirty_regression.ifc"), project_id="t_dirty")
    assert cbg.ifc_space_audit is not None
    assert abs(cbg.ifc_space_audit.unit_scale_to_mm - 1000.0) < 1.0
    assert cbg.ifc_space_audit.has_corridor_space is False
    door = cbg.storeys[0].doors[0]
    assert door.overall_width_mm == 900.0
    assert door.clear_width_mm is None
    assert door.clear_width_method == "unverified"


def test_dxf_parser_audit_and_extraction():
    cbg = parse_dxf_to_cbg(os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.dxf"), project_id="t_dxf")
    assert cbg.dxf_audit is not None
    assert cbg.dxf_audit.insunits_code == 4
    assert "*U12" in cbg.dxf_audit.anonymous_blocks
    assert len(cbg.dxf_audit.exploded_door_warnings) >= 2
    assert len(cbg.storeys[0].rooms) >= 3
    assert len(cbg.storeys[0].doors) >= 2


def test_pdf_preprocessor_multiscale_calibration(tmp_path):
    cbg = preprocess_pdf_or_image_to_cbg(
        os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.pdf"),
        project_id="t_pdf",
        render_output_dir=str(tmp_path),
    )
    cbg = extract_draft_overlays(cbg)
    assert len(cbg.pdf_pages) == 1
    page = cbg.pdf_pages[0]
    assert len(page.viewports) == 2

    # Calibrate 1:100 main viewport and 1:20 detail viewport separately
    vp_main = next(v for v in page.viewports if "main" in v.viewport_id)
    vp_detail = next(v for v in page.viewports if "detail" in v.viewport_id)
    calibrate_viewport_scale(vp_main, page, [0.0504, 0.887], [0.2885, 0.887], 10000.0)
    calibrate_viewport_scale(vp_detail, page, [0.6594, 0.887], [0.7784, 0.887], 1000.0)
    assert vp_main.scale_ratio_label == "1:100"
    assert vp_detail.scale_ratio_label == "1:20"
    apply_viewport_calibration_to_cbg(cbg, vp_main)
    apply_viewport_calibration_to_cbg(cbg, vp_detail)
    assert cbg.topology_confirmed is True


def test_non_dropping_citation_guard_hydrates_and_quarantines(registry: SkillRegistry):
    packs = registry.get_skills()
    valid_f = ComplianceFinding(
        finding_id="f1",
        run_id="r1",
        agency="SCDF",
        skill_id="scdf_fire_code_2023",
        skill_version="1.0.0",
        code_edition="Fire Code 2023",
        clause_id="FC2023-CL-2.2.6",
        verbatim_quote="LLM paraphrased text that must be overwritten",
        severity=Severity.CRITICAL,
        verification_tier=VerificationTier.TIER1_DETERMINISTIC,
        measured_value="20.0 m",
        required_threshold="<= 15.0 m",
        summary="Travel distance failure",
    )
    bad_f = ComplianceFinding(
        finding_id="f2",
        run_id="r1",
        agency="SCDF",
        skill_id="scdf_fire_code_2023",
        skill_version="1.0.0",
        code_edition="Fire Code 2023",
        clause_id="FC2023-NONEXISTENT-99",
        verbatim_quote="Made up quote",
        severity=Severity.WARNING,
        verification_tier=VerificationTier.TIER2_VISUAL_FLAG,
        measured_value="5 m",
        required_threshold="<= 3 m",
        summary="Hallucinated rule",
    )
    guarded, _, stats = apply_non_dropping_citation_guard([valid_f, bad_f], [], packs)
    assert len(guarded) == 2  # Never drops!
    assert stats["hydrated"] == 1
    assert stats["quarantined"] == 1
    assert "400 mm from walls" in guarded[0].verbatim_quote
    assert guarded[1].verification_tier == VerificationTier.UNVERIFIED_CITATION
    assert "[UNVERIFIED CITATION QUARANTINED]" in guarded[1].verbatim_quote


def test_full_orchestration_fail_closed_and_exporters(registry: SkillRegistry):
    cbg = parse_ifc_to_cbg(os.path.join(FIXTURES_DIR, "sg_office_tower_level3.ifc"), project_id="t_full")
    ctx = ProjectContext(purpose_group="PG_IV", is_sprinklered=False, target_submission_date="2026-12-16")

    def _boom(_cbg, _ctx, _sp, _rid):
        raise ValueError("Intentional checker failure test")

    res = asyncio.run(
        run_compliance_orchestration(
            cbg,
            ctx,
            registry,
            extra_checkers=[("boom_checker", _boom, registry.get_skill("scdf_fire_code_2023"))],
        )
    )
    assert any(f.verification_tier == VerificationTier.CHECKER_ERROR for f in res.findings)
    assert any(e.clause_id == "AD-G.3.2.1" for e in res.exemptions)
    assert any(e.clause_id == "AD-H.3.2.1" for e in res.exemptions)
    assert any(f.cross_agency_conflict_ids for f in res.findings)

    # BCF 2.1 validation
    bcf_bytes = export_bcf_bytes(res, cbg)
    with zipfile.ZipFile(io.BytesIO(bcf_bytes), "r") as zf:
        names = zf.namelist()
        assert "bcf.version" in names
        assert any(n.endswith("markup.bcf") for n in names)
        assert any(n.endswith("viewpoint.bcfv") for n in names)
        ET.fromstring(zf.read("bcf.version"))

    # Annotated PDF validation
    pdf_bytes = export_annotated_pdf_bytes(res, cbg)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 2000

    # Excel QP Register validation
    xlsx_bytes = export_xlsx_bytes(res, cbg)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert set(wb.sheetnames) == {"Executive Summary", "Compliance Findings", "Verified Exemptions"}
    assert wb["Executive Summary"]["A1"].value == "natashAI QP Compliance Register"
    assert wb["Compliance Findings"].max_row > 5


def test_fastapi_end_to_end_endpoints(client: TestClient):
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"
    assert r_health.json()["service"] == "natashAI"

    r_samples = client.get("/api/samples")
    assert r_samples.status_code == 200
    assert len(r_samples.json()["samples"]) == 4

    r_load = client.post("/api/projects/load-sample/sg_office_tower_level3")
    assert r_load.status_code == 200
    pid = r_load.json()["project_id"]

    r_run = client.post(f"/api/projects/{pid}/run", json={})
    assert r_run.status_code == 200
    run_data = r_run.json()
    run_id = run_data["run_id"]
    assert run_data["summary_counts"]["critical"] >= 10
    assert run_data["summary_counts"]["exemptions"] >= 2

    r_chat = client.post(
        f"/api/runs/{run_id}/chat",
        json={"message": "What happens if we add sprinklers to this office floor?"},
    )
    assert r_chat.status_code == 200
    assert "30" in r_chat.json()["reply"] or "sprinkler" in r_chat.json()["reply"].lower()

    for fmt in ("bcf", "pdf", "xlsx"):
        r_exp = client.get(f"/api/runs/{run_id}/export/{fmt}")
        assert r_exp.status_code == 200
        assert len(r_exp.content) > 500


def test_ingest_code_pdf_cli(tmp_path):
    """Verify official statutory PDF ingestion CLI extracts numbered clauses with SHA-256 provenance."""
    from reportlab.pdfgen import canvas as rl_canvas

    sample_code_pdf = str(tmp_path / "sample_code.pdf")
    c = rl_canvas.Canvas(sample_code_pdf)
    c.drawString(50, 750, "2.2.6 Maximum travel distance shall not exceed 15 m for one-way escape.")
    c.drawString(50, 720, "2.3.9 Every exit door shall provide at least 850 mm clear opening width.")
    c.save()

    out_jsonl = str(tmp_path / "ingested_clauses.jsonl")
    sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
    from ingest_code_pdf import ingest_pdf_to_clauses

    rows = ingest_pdf_to_clauses(
        pdf_path=sample_code_pdf,
        output_jsonl=out_jsonl,
        clause_prefix="FC2023-CL",
        edition="Fire Code 2023",
        source_ref="Unit Test Official PDF",
    )
    assert len(rows) == 2
    assert rows[0]["clause_id"] == "FC2023-CL-2.2.6"
    assert len(rows[0]["source_pdf_sha256"]) == 64
    assert os.path.exists(out_jsonl)


def test_remediation_batch_ifc_apply_download_and_undo(client: TestClient):
    """Propose -> Apply real IFC4 mutations -> Verify disk IFC & live re-audit drop -> Download -> Undo."""
    import ifcopenshell
    from app.main import PROJECTS

    r_load = client.post("/api/projects/load-sample/sg_office_tower_level3")
    assert r_load.status_code == 200
    pid = r_load.json()["project_id"]

    r_run = client.post(f"/api/projects/{pid}/run", json={})
    assert r_run.status_code == 200
    before_run = r_run.json()
    run_id = before_run["run_id"]
    before_count = len(before_run["findings"])
    assert before_count >= 16

    # Propose full batch remediation
    r_prop = client.post(
        f"/api/runs/{run_id}/remediate/propose",
        json={"instruction": "Fix all open findings"},
    )
    assert r_prop.status_code == 200
    prop = r_prop.json()
    assert prop["status"] == "PROPOSED"
    assert prop["file_format"] == "ifc"
    assert len(prop["operations"]) >= 8
    op_actions = {op["action_type"] for op in prop["operations"]}
    assert {
        "raise_overhead_beam",
        "adjust_stair_flight",
        "widen_door",
        "add_door_hold_open",
        "resize_washroom_space",
        "adjust_ramp_geometry",
        "widen_corridor",
        "increase_window_ventilation",
        "adjust_railing_height",
        "add_secondary_exit_door",
    }.issubset(op_actions)

    # Apply all proposed operations
    r_apply = client.post(
        f"/api/runs/{run_id}/remediate/apply",
        json={"proposal_id": prop["proposal_id"]},
    )
    assert r_apply.status_code == 200
    applied = r_apply.json()
    assert applied["revision"] == 1
    assert applied["can_undo"] is True
    assert applied["before_count"] == before_count
    assert applied["resolved_count"] >= 12
    assert applied["after_count"] <= before_count - 12
    assert applied["download_patched_url"] == f"/api/projects/{pid}/download-patched"

    # Verify real patched IFC file exists on disk and re-parses cleanly via IfcOpenShell
    patched_path = PROJECTS[pid].source_file_path
    assert patched_path is not None and os.path.exists(patched_path)
    assert f"{pid}_rev1.ifc" in patched_path
    reopened = ifcopenshell.open(patched_path)
    assert len(reopened.by_type("IfcDoor")) >= 7  # Original 6 + secondary exit door
    assert len(PROJECTS[pid].ifc_space_audit.overlapping_space_pairs) == 0

    # Verify exemptions preserved
    assert len(applied["run_result"]["exemptions"]) >= 2

    # Verify download patched .ifc returns valid ISO-10303-21 IFC bytes
    r_dl = client.get(f"/api/projects/{pid}/download-patched")
    assert r_dl.status_code == 200
    assert r_dl.content.startswith(b"ISO-10303-21;")
    assert "rev1.ifc" in r_dl.headers.get("content-disposition", "")

    # Verify undo restores exact original findings count
    r_undo = client.post(f"/api/projects/{pid}/remediate/undo")
    assert r_undo.status_code == 200
    undone = r_undo.json()
    assert undone["revision"] == 0
    assert undone["can_undo"] is False
    assert undone["after_count"] == before_count
    assert len(undone["run_result"]["findings"]) == before_count


def test_remediation_ids_firerating_dirty_bim(client: TestClient):
    """Apply IDS 1.0 FireRating fix on metre-scaled sg_dirty_regression.ifc -> IDS violation disappears."""
    r_load = client.post("/api/projects/load-sample/sg_dirty_regression")
    assert r_load.status_code == 200
    pid = r_load.json()["project_id"]

    r_run = client.post(f"/api/projects/{pid}/run", json={})
    assert r_run.status_code == 200
    run_data = r_run.json()
    ids_findings = [f for f in run_data["findings"] if f["clause_id"] == "FC2023-IDS-DOOR-FR"]
    assert len(ids_findings) == 1

    r_prop = client.post(
        f"/api/runs/{run_data['run_id']}/remediate/propose",
        json={"finding_ids": [ids_findings[0]["finding_id"]]},
    )
    assert r_prop.status_code == 200
    prop = r_prop.json()
    assert len(prop["operations"]) == 1
    assert prop["operations"][0]["action_type"] == "set_door_fire_rating"

    r_apply = client.post(
        f"/api/runs/{run_data['run_id']}/remediate/apply",
        json={"proposal_id": prop["proposal_id"]},
    )
    assert r_apply.status_code == 200
    remaining_ids = [
        f for f in r_apply.json()["run_result"]["findings"] if f["clause_id"] == "FC2023-IDS-DOOR-FR"
    ]
    assert len(remaining_ids) == 0


def test_chat_remediation_intent_returns_diff_proposal(client: TestClient):
    """Natural-language fix request in chat returns a grounded remediation_proposal with matching ops."""
    r_load = client.post("/api/projects/load-sample/sg_office_tower_level3")
    pid = r_load.json()["project_id"]
    run_data = client.post(f"/api/projects/{pid}/run", json={}).json()

    r_chat = client.post(
        f"/api/runs/{run_data['run_id']}/chat",
        json={"message": "Fix the stair riser and narrow doors"},
    )
    assert r_chat.status_code == 200
    payload = r_chat.json()
    assert "remediation_proposal" in payload and payload["remediation_proposal"] is not None
    ops = payload["remediation_proposal"]["operations"]
    actions = {op["action_type"] for op in ops}
    assert "adjust_stair_flight" in actions
    assert "widen_door" in actions


def test_remediation_dxf_and_pdf_markups(client: TestClient):
    """Verify DXF real geometry mutation + PDF non-destructive revision markups and undo."""
    # DXF remediation
    r_dxf = client.post("/api/projects/load-sample/sg_office_floorplan_2d")
    pid_dxf = r_dxf.json()["project_id"]
    run_dxf = client.post(f"/api/projects/{pid_dxf}/run", json={}).json()
    before_dxf = len(run_dxf["findings"])
    prop_dxf = client.post(
        f"/api/runs/{run_dxf['run_id']}/remediate/propose",
        json={"instruction": "Fix all issues"},
    ).json()
    assert len(prop_dxf["operations"]) >= 4
    app_dxf = client.post(
        f"/api/runs/{run_dxf['run_id']}/remediate/apply",
        json={"proposal_id": prop_dxf["proposal_id"]},
    ).json()
    assert app_dxf["after_count"] < before_dxf
    dl_dxf = client.get(f"/api/projects/{pid_dxf}/download-patched")
    assert dl_dxf.status_code == 200
    assert len(dl_dxf.content) > 500

    # PDF non-destructive markups
    r_pdf = client.post("/api/projects/load-sample/sg_office_floorplan_2d_pdf")
    pid_pdf = r_pdf.json()["project_id"]
    run_pdf = client.post(f"/api/projects/{pid_pdf}/run", json={}).json()
    prop_pdf = client.post(
        f"/api/runs/{run_pdf['run_id']}/remediate/propose",
        json={"instruction": "Fix all"},
    ).json()
    assert all(op["action_type"] == "pdf_revision_markup" for op in prop_pdf["operations"])
    app_pdf = client.post(
        f"/api/runs/{run_pdf['run_id']}/remediate/apply",
        json={"proposal_id": prop_pdf["proposal_id"]},
    ).json()
    assert len(app_pdf["cbg"]["revision_markups"]) == len(prop_pdf["operations"])
    # Verify redline PDF export succeeds with revision markups attached
    r_exp = client.get(f"/api/runs/{app_pdf['run_result']['run_id']}/export/pdf")
    assert r_exp.status_code == 200
    assert r_exp.content.startswith(b"%PDF")
    # Verify undo clears revision markups
    undo_pdf = client.post(f"/api/projects/{pid_pdf}/remediate/undo").json()
    assert undo_pdf["cbg"]["revision_markups"] == []


def test_models_endpoint_lists_catalog_without_leaking_keys(client: TestClient, monkeypatch):
    """GET /api/models returns full multi-provider catalog and booleans only (zero secret leakage)."""
    fake_gem = "AIza-super-secret-gemini-key-999"
    fake_ant = "sk-ant-super-secret-anthropic-key-888"
    fake_oai = "sk-openai-super-secret-key-777"
    monkeypatch.setenv("GEMINI_API_KEY", fake_gem)
    monkeypatch.setenv("ANTHROPIC_API_KEY", fake_ant)
    monkeypatch.setenv("OPENAI_API_KEY", fake_oai)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)

    resp = client.get("/api/models")
    assert resp.status_code == 200
    raw_text = resp.text
    for secret in (fake_gem, fake_ant, fake_oai):
        assert secret not in raw_text

    data = resp.json()
    assert data["default_model"] == "gemini-4-carbon"
    model_ids = {m["model_id"] for m in data["models"]}
    assert {
        "gemini-4-carbon",
        "gemini-4-neon",
        "gemini-4-hydrogen",
        "gemini-2.5-flash",
        "claude-sonnet-5-5",
        "claude-opus-5-5",
        "claude-fable-5-2",
        "claude-haiku-5-5",
        "openai-custom",
    }.issubset(model_ids)
    assert data["env_providers_configured"] == {
        "gemini": True,
        "anthropic": True,
        "openai_compatible": True,
        "vertex_ai": False,
    }


def test_mocked_multi_provider_dispatch_and_secret_hygiene(client: TestClient, monkeypatch):
    """Verify Anthropic, OpenAI-compatible, and Gemini Carbon/Neon dispatch + zero API key leakage."""
    import json
    import httpx
    from app.agents import llm_client

    monkeypatch.setenv("NATASHAI_OFFLINE", "0")

    # 1. Anthropic Claude dispatch (x-api-key + /v1/messages)
    captured_http = []

    class _FakeHttpResponse:
        def __init__(self, payload: dict):
            self._payload = payload

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return self._payload

    class _FakeHttpxClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, headers=None, json=None):
            captured_http.append({"url": url, "headers": dict(headers or {}), "body": dict(json or {})})
            if url.endswith("/v1/messages"):
                return _FakeHttpResponse({"content": [{"type": "text", "text": "Claude grounded answer on FC2023-CL-2.2.6."}]})
            return _FakeHttpResponse(
                {"choices": [{"message": {"content": "OpenAI-compatible grounded answer on BCA-ACC2025-4.4.1."}}]}
            )

    monkeypatch.setattr(httpx, "Client", _FakeHttpxClient)

    ant_secret = "sk-ant-test-secret-do-not-leak"
    ant_text, ant_meta = llm_client.generate_grounded_with_metadata(
        prompt="Summarize stair compliance.",
        system_instruction="Stay grounded.",
        llm_config=llm_client.LLMConfig(
            provider="anthropic",
            model_id="claude-sonnet-5-5",
            api_key=ant_secret,
        ),
    )
    assert ant_text == "Claude grounded answer on FC2023-CL-2.2.6."
    assert ant_meta["provider_used"] == "anthropic"
    assert ant_meta["model_used"] == "claude-sonnet-5-5"
    assert ant_secret not in json.dumps(ant_meta)
    assert captured_http[0]["url"] == "https://api.anthropic.com/v1/messages"
    assert captured_http[0]["headers"]["x-api-key"] == ant_secret
    assert captured_http[0]["headers"]["anthropic-version"] == "2023-06-01"
    assert captured_http[0]["body"]["model"] == "claude-sonnet-5-5"

    # 2. OpenAI-compatible BYOK dispatch (Bearer + /chat/completions)
    oai_secret = "sk-oai-test-secret-do-not-leak"
    oai_text, oai_meta = llm_client.generate_grounded_with_metadata(
        prompt="Check door width.",
        system_instruction="Be concise.",
        llm_config=llm_client.LLMConfig(
            provider="openai_compatible",
            model_id="openai-custom",
            custom_model_id="gpt-5",
            base_url="https://custom.gateway.example/v1",
            api_key=oai_secret,
        ),
    )
    assert oai_text == "OpenAI-compatible grounded answer on BCA-ACC2025-4.4.1."
    assert oai_meta["provider_used"] == "openai_compatible"
    assert oai_meta["model_used"] == "gpt-5"
    assert oai_secret not in json.dumps(oai_meta)
    assert captured_http[1]["url"] == "https://custom.gateway.example/v1/chat/completions"
    assert captured_http[1]["headers"]["Authorization"] == f"Bearer {oai_secret}"
    assert captured_http[1]["body"]["model"] == "gpt-5"

    # 3. Gemini 4.0 Carbon & Gemini 4 Neon dispatch (plus 404 fallback to gemini-2.5-flash)
    gemini_calls = []

    class _FakeModels:
        def generate_content(self, model, contents, config):
            gemini_calls.append({"model": model, "contents": contents, "config": config})
            if model == "gemini-4-neon":
                raise RuntimeError("404 NOT_FOUND: model gemini-4-neon not enabled")
            return type("Resp", (), {"text": f"Gemini response from {model}"})()

    class _FakeGenaiClient:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.models = _FakeModels()

    from google import genai
    monkeypatch.setattr(genai, "Client", _FakeGenaiClient)

    gem_secret = "AIza-test-secret-do-not-leak"
    c_text, c_meta = llm_client.generate_grounded_with_metadata(
        prompt="Audit office travel paths.",
        system_instruction="Cite clauses.",
        llm_config=llm_client.LLMConfig(
            provider="gemini",
            model_id="gemini-4-carbon",
            thinking_level="high",
            api_key=gem_secret,
        ),
    )
    assert c_text == "Gemini response from gemini-4-carbon"
    assert c_meta["model_used"] == "gemini-4-carbon"
    assert c_meta["provider_used"] == "gemini"
    assert gem_secret not in json.dumps(c_meta)
    assert gemini_calls[0]["model"] == "gemini-4-carbon"

    # Verify Neon cleanly falls back to gemini-2.5-flash on 404 without crashing
    n_text, n_meta = llm_client.generate_grounded_with_metadata(
        prompt="Deep check exit stairs.",
        llm_config=llm_client.LLMConfig(
            provider="gemini",
            model_id="gemini-4-neon",
            thinking_level="high",
            api_key=gem_secret,
        ),
    )
    assert n_text == "Gemini response from gemini-2.5-flash"
    assert n_meta["selected_model"] == "gemini-4-neon"
    assert n_meta["model_used"] == "gemini-2.5-flash"
    assert gem_secret not in json.dumps(n_meta)

    # 4. End-to-end API route check: /run and /chat expose model metadata and never leak api_key
    r_load = client.post("/api/projects/load-sample/sg_office_tower_level3")
    pid = r_load.json()["project_id"]
    r_run = client.post(
        f"/api/projects/{pid}/run",
        json={
            "llm_config": {
                "provider": "anthropic",
                "model_id": "claude-sonnet-5-5",
                "api_key": ant_secret,
            }
        },
    )
    assert r_run.status_code == 200
    assert ant_secret not in r_run.text
    run_body = r_run.json()
    assert run_body["active_model_id"] == "claude-sonnet-5-5"
    assert run_body["active_provider"] == "anthropic"

    r_chat = client.post(
        f"/api/runs/{run_body['run_id']}/chat",
        json={
            "message": "Summarize the top door issue",
            "llm_config": {
                "provider": "anthropic",
                "model_id": "claude-sonnet-5-5",
                "api_key": ant_secret,
            },
        },
    )
    assert r_chat.status_code == 200
    assert ant_secret not in r_chat.text
    chat_body = r_chat.json()
    assert chat_body["model_used"] == "claude-sonnet-5-5"
    assert chat_body["provider_used"] == "anthropic"
    assert chat_body["mode"] == "anthropic_live"



