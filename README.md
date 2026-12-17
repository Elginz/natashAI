# natashAI

**Neuro-Symbolic Singapore Architecture Compliance Studio** for pre-submission audits and interactive auto-remediation across **IFC4 / IFC-SG**, **2D AutoCAD DXF**, and **multi-scale 2D PDF/PNG** floorplans.

natashAI pairs deterministic geometric and schema checkers (IfcOpenShell, buildingSMART IDS 1.0, ezdxf, PyMuPDF, Shapely, NetworkX) with a selectable multi-provider AI reasoning layer and a Non-Dropping Citation Guard that hydrates verbatim statutory text directly from versioned Singapore code packs.

## Core Capabilities

- **Multi-Format Ingestion & Calibration**
  - **IFC4 / IFC-SG (3D BIM):** Parses 3D meshes, `SGPset_*` properties, 3-step clear door width resolution (never blindly trusting rough frame width), unit normalization, space overlap audits, and buildingSMART IDS 1.0 schema checks.
  - **2D AutoCAD DXF:** Audits `$INSUNITS`, anonymous blocks, XREFs, exploded door warnings, and confirms architectural layer mappings before checking geometry.
  - **Multi-Scale 2D PDF / PNG:** Detects multiple viewports on a single sheet (for example, 1:100 main plan + 1:20 washroom inset) with per-viewport 2-point scale calibration. Uncalibrated findings stay visibly labeled as visual flags until confirmed.
- **Versioned Singapore Skill Packs (`skills/`)**
  - **SCDF Fire Code 2023 (`scdf_fire_code_2023`):** Chapter 2 Means of Escape, Table 2.2A travel distance (400 mm wall-offset navmesh + 2/3 open-plan direct distance rule), staggered amendment batch grace-period alerts, and IDS 1.0 `FireRating` checks.
  - **BCA Code on Accessibility 2025 (`bca_accessibility_2025`):** 90-degree clear door width, approach clearances and 30 N opening force, accessible corridors and scupper drains, Table 5 ramps, kerb ramps, and 1750 x 1750 mm accessible washrooms.
  - **BCA Approved Document (`bca_approved_doc`):** Section C headroom, Section E stair risers/treads and 5 mm uniformity, Section G natural ventilation with explicit SS 553 AC/MV `EXEMPT` records, and Section H safety barriers with 900 mm window sill allowance.
- **Cross-Agency Conflict Synthesis & Zero Fabricated Quotes**
  - Detects and cross-links SCDF vs BCA tensions on shared elements (such as self-closing fire doors vs 30 N accessible opening force).
  - Programmatically overwrites every finding's `verbatim_quote` from pinned `clauses.jsonl` files and visibly quarantines any unknown clause ID as `UNVERIFIED_CITATION`.
- **Interactive Agentic Auto-Remediation**
  - Full closed loop inside the studio: `Propose -> Diff Card -> Apply -> Live Re-Audit -> Undo -> Download Patched IFC/DXF`.
  - Applies real IFC4 and DXF geometry/property mutations on disk (or non-destructive revision markups on PDFs), exports **BCF 2.1**, **annotated redline PDF**, and **Excel QP Registers**, and supports one-click revision rollback.

## Multi-Provider AI Engine

Switch models live from the Studio header bar or configure Bring-Your-Own-Key (BYOK) credentials in the **Keys** modal. BYOK keys stay in browser session memory only and are never logged, persisted to disk, or echoed back in API responses.

- **Google Gemini:** `Gemini 4.0 Carbon` (default, thinking effort), `Gemini 4 Neon` (deep reasoning, thinking effort), `Gemini 4 Hydrogen` (fast agentic, thinking effort), `Gemini 2.5 Flash` (stable fast). Supports `GEMINI_API_KEY` or optional Vertex AI via `GOOGLE_CLOUD_PROJECT`.
- **Anthropic Claude:** `Claude Sonnet 5.5`, `Claude Opus 5.5`, `Claude Fable 5.2`, `Claude Haiku 5.5` via direct REST (`ANTHROPIC_API_KEY`).
- **OpenAI / Custom Endpoint (BYOK):** Any OpenAI-compatible API (OpenAI, OpenRouter, LiteLLM, vLLM) with configurable Base URL and Custom Model ID (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_CUSTOM_MODEL`).
- **Deterministic Offline Fallback:** If `NATASHAI_OFFLINE=1` or no API credentials are configured for the selected provider, all deterministic checks and grounded What-If chat continue running cleanly with zero crashes.

## Quick Start

### Option 1: Docker Compose (Recommended)

```bash
cp .env.example .env
# Optional: add GEMINI_API_KEY, ANTHROPIC_API_KEY, or OPENAI_API_KEY in .env
docker compose up --build
```

Open `http://localhost:8785` in your browser.

### Option 2: Local Development

```bash
# 1. Configure environment (optional, runs in deterministic offline fallback without keys)
cp .env.example .env

# 2. Backend setup (Python 3.11+)
python3 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt

# 3. Generate golden IFC / DXF / multi-scale PDF fixtures (optional, pre-generated in evals/fixtures/)
backend/.venv/bin/python evals/generate_fixtures.py

# 4. Build the React + Three.js studio frontend (Node 22+)
(cd frontend && npm ci && npm run build)

# 5. Run unit tests and strict citation compliance evals
(cd backend && .venv/bin/pytest tests/ -v)
backend/.venv/bin/python evals/run_compliance_eval.py --strict-citations

# 6. Start the single-port studio server (API + WebSockets + SPA)
(cd backend && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8785)
```

Open `http://localhost:8785`.

## Ingesting Official Statutory Code PDFs

Import official BCA or SCDF PDF codebooks directly into any Skill Pack's `clauses.jsonl` with SHA-256 provenance checksums:

```bash
backend/.venv/bin/python scripts/ingest_code_pdf.py \
  --pdf /path/to/official_code.pdf \
  --output skills/scdf_fire_code_2023/v1.0.0/clauses.jsonl \
  --prefix FC2023-CL \
  --edition "Fire Code 2023" \
  --source-ref "SCDF Fire Code 2023 Official PDF"
```

## Phase 2 CAD & BIM Embedded Plugins

Native desktop plugin scaffolds share the exact same React compliance inspector (`?mode=plugin`) and `hostBridge.ts` WebView2 message protocol:

- **Autodesk Revit (`plugins/revit/`):** Multi-targeted (`net48` and `net8.0-windows`) dockable WebView2 pane with `IfcGuidMapper` selection and patch integration.
- **Autodesk AutoCAD (`plugins/autocad/`):** Multi-targeted (`net48` and `net8.0-windows`) palette set WebView2 host for 2D DWG/DXF compliance review.

## Qualified Person (QP) Compliance Disclaimer

natashAI is an automated pre-submission design review and engineering productivity assistant. All deterministic measurements, statutory clause citations, exemption checks, and auto-remediated BIM/CAD outputs must be independently verified and signed off by a registered Singapore Qualified Person (QP) prior to CORENET X, BCA, or SCDF regulatory submission.

## License & Copyright

Copyright (c) 2026 natashAI. All rights reserved.
