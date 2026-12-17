import type {
  CanonicalBuildingGraph,
  ComplianceRunResult,
  LLMConfigPayload,
  ModelsCatalogResponse,
  ProjectContext,
  RemediationApplyResponse,
  RemediationProposal,
  SampleCatalogItem,
  SkillSummary,
  ViewportScaleBox,
} from '../types'

const BASE = ''

async function jsonOrThrow<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    const txt = await resp.text()
    throw new Error(txt || `HTTP ${resp.status}`)
  }
  return resp.json() as Promise<T>
}

export async function fetchSamples(): Promise<SampleCatalogItem[]> {
  const data = await jsonOrThrow<{ samples: SampleCatalogItem[] }>(
    await fetch(`${BASE}/api/samples`)
  )
  return data.samples
}

export async function fetchSkills(): Promise<SkillSummary[]> {
  const data = await jsonOrThrow<{ skills: SkillSummary[] }>(
    await fetch(`${BASE}/api/skills`)
  )
  return data.skills
}

export async function fetchModels(): Promise<ModelsCatalogResponse> {
  return jsonOrThrow<ModelsCatalogResponse>(await fetch(`${BASE}/api/models`))
}

export async function loadSampleProject(sampleId: string): Promise<{
  project_id: string
  cbg: CanonicalBuildingGraph
  project_context: ProjectContext
}> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/load-sample/${encodeURIComponent(sampleId)}`, {
      method: 'POST',
    })
  )
}

export async function uploadProjectFile(file: File): Promise<{
  project_id: string
  cbg: CanonicalBuildingGraph
  project_context: ProjectContext
}> {
  const fd = new FormData()
  fd.append('file', file)
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/upload`, {
      method: 'POST',
      body: fd,
    })
  )
}

export async function calibrateViewport(
  projectId: string,
  payload: {
    viewport_id: string
    page_num: number
    point_a_norm: [number, number]
    point_b_norm: [number, number]
    known_distance_mm: number
  }
): Promise<{
  project_id: string
  viewport: ViewportScaleBox
  cbg: CanonicalBuildingGraph
}> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/${encodeURIComponent(projectId)}/calibrate-viewport`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  )
}

export async function confirmDxfLayers(
  projectId: string,
  layerMapping: Record<string, string>
): Promise<{ project_id: string; cbg: CanonicalBuildingGraph }> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/${encodeURIComponent(projectId)}/confirm-layers`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ layer_mapping: layerMapping }),
    })
  )
}

export async function runComplianceAudit(
  projectId: string,
  context: ProjectContext,
  llmConfig?: LLMConfigPayload
): Promise<ComplianceRunResult> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/${encodeURIComponent(projectId)}/run`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        project_context: context,
        llm_config: llmConfig ?? null,
      }),
    })
  )
}

export async function sendRemediationChat(
  runId: string,
  message: string,
  selectedFindingId?: string | null,
  llmConfig?: LLMConfigPayload
): Promise<{
  reply: string
  cited_clauses: string[]
  mode: string
  model_used?: string
  provider_used?: string
  selected_model?: string
  active_model_label?: string
  remediation_proposal?: RemediationProposal | null
}> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/runs/${encodeURIComponent(runId)}/chat`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        message,
        selected_finding_id: selectedFindingId ?? null,
        llm_config: llmConfig ?? null,
      }),
    })
  )
}

export async function proposeRemediation(
  runId: string,
  payload: { finding_ids?: string[]; instruction?: string; llm_config?: LLMConfigPayload }
): Promise<RemediationProposal> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/runs/${encodeURIComponent(runId)}/remediate/propose`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    })
  )
}

export async function applyRemediation(
  runId: string,
  proposalId: string,
  opIds?: string[],
  llmConfig?: LLMConfigPayload
): Promise<RemediationApplyResponse> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/runs/${encodeURIComponent(runId)}/remediate/apply`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        proposal_id: proposalId,
        op_ids: opIds,
        llm_config: llmConfig ?? null,
      }),
    })
  )
}

export async function undoRemediation(projectId: string): Promise<RemediationApplyResponse> {
  return jsonOrThrow(
    await fetch(`${BASE}/api/projects/${encodeURIComponent(projectId)}/remediate/undo`, {
      method: 'POST',
    })
  )
}

export function getDownloadPatchedUrl(projectId: string): string {
  return `${BASE}/api/projects/${encodeURIComponent(projectId)}/download-patched`
}

export function getExportUrl(runId: string, format: 'bcf' | 'pdf' | 'xlsx'): string {
  return `${BASE}/api/runs/${encodeURIComponent(runId)}/export/${format}`
}
