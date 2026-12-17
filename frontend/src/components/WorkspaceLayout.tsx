import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Building2,
  CalendarClock,
  Check,
  Columns2,
  FileUp,
  KeyRound,
  Map,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  Play,
  Sun,
  X,
} from 'lucide-react'
import {
  applyRemediation,
  calibrateViewport,
  confirmDxfLayers,
  fetchModels,
  fetchSamples,
  fetchSkills,
  loadSampleProject,
  runComplianceAudit,
  undoRemediation,
  uploadProjectFile,
} from '../lib/api'
import { hostBridge } from '../lib/hostBridge'
import type {
  ByokSessionSettings,
  CanonicalBuildingGraph,
  ComplianceFinding,
  ComplianceRunResult,
  EnvProvidersConfigured,
  LLMConfigPayload,
  LLMProvider,
  ModelCatalogEntry,
  ProjectContext,
  RemediationApplyResponse,
  RemediationProposal,
  SampleCatalogItem,
  SkillSummary,
  ThinkingLevel,
  TraceEvent,
} from '../types'
import { ComplianceChat } from './ComplianceChat'
import { ModelSettingsModal } from './ModelSettingsModal'
import { Viewer2D } from './Viewer2D'
import { Viewer3D } from './Viewer3D'

const MODEL_STORAGE_KEY = 'natashai_model_id'
const THINKING_STORAGE_KEY = 'natashai_thinking_level'
const BYOK_SESSION_KEY = 'natashai_byok_session'

const DEFAULT_BYOK: ByokSessionSettings = {
  geminiApiKey: '',
  anthropicApiKey: '',
  openaiApiKey: '',
  openaiBaseUrl: 'https://api.openai.com/v1',
  openaiCustomModelId: 'gpt-5',
}

const FALLBACK_MODELS: ModelCatalogEntry[] = [
  {
    model_id: 'gemini-4-carbon',
    provider: 'gemini',
    label: 'Gemini 4.0 Carbon',
    tier: 'Frontier · Default',
    default: true,
    supports_thinking_effort: true,
  },
  {
    model_id: 'gemini-4-neon',
    provider: 'gemini',
    label: 'Gemini 4 Neon',
    tier: 'Deep Reasoning',
    default: false,
    supports_thinking_effort: true,
  },
  {
    model_id: 'gemini-4-hydrogen',
    provider: 'gemini',
    label: 'Gemini 4 Hydrogen',
    tier: 'Fast Agentic',
    default: false,
    supports_thinking_effort: true,
  },
  {
    model_id: 'gemini-2.5-flash',
    provider: 'gemini',
    label: 'Gemini 2.5 Flash',
    tier: 'Stable Fast',
    default: false,
    supports_thinking_effort: false,
  },
  {
    model_id: 'claude-sonnet-5-5',
    provider: 'anthropic',
    label: 'Claude Sonnet 5.5',
    tier: 'Balanced · Fast',
    default: false,
    supports_thinking_effort: false,
  },
  {
    model_id: 'claude-opus-5-5',
    provider: 'anthropic',
    label: 'Claude Opus 5.5',
    tier: 'Flagship Agentic',
    default: false,
    supports_thinking_effort: false,
  },
  {
    model_id: 'claude-fable-5-2',
    provider: 'anthropic',
    label: 'Claude Fable 5.2',
    tier: 'Deep Reasoning',
    default: false,
    supports_thinking_effort: false,
  },
  {
    model_id: 'claude-haiku-5-5',
    provider: 'anthropic',
    label: 'Claude Haiku 5.5',
    tier: 'Low Latency',
    default: false,
    supports_thinking_effort: false,
  },
  {
    model_id: 'openai-custom',
    provider: 'openai_compatible',
    label: 'OpenAI / Custom Endpoint',
    tier: 'BYOK · Any OpenAI-Compatible API',
    default: false,
    supports_thinking_effort: false,
  },
]

function loadStoredModelId(): string {
  try {
    return window.localStorage.getItem(MODEL_STORAGE_KEY) || 'gemini-4-carbon'
  } catch {
    return 'gemini-4-carbon'
  }
}

function loadStoredThinkingLevel(): ThinkingLevel {
  try {
    const v = window.localStorage.getItem(THINKING_STORAGE_KEY)
    if (v === 'low' || v === 'medium' || v === 'high') return v
  } catch {
    // ignore storage errors
  }
  return 'medium'
}

function loadSessionByok(): ByokSessionSettings {
  try {
    const raw = window.sessionStorage.getItem(BYOK_SESSION_KEY)
    if (!raw) return { ...DEFAULT_BYOK }
    const parsed = JSON.parse(raw) as Partial<ByokSessionSettings>
    return {
      geminiApiKey: parsed.geminiApiKey ?? '',
      anthropicApiKey: parsed.anthropicApiKey ?? '',
      openaiApiKey: parsed.openaiApiKey ?? '',
      openaiBaseUrl: parsed.openaiBaseUrl || 'https://api.openai.com/v1',
      openaiCustomModelId: parsed.openaiCustomModelId || 'gpt-5',
    }
  } catch {
    return { ...DEFAULT_BYOK }
  }
}

const PURPOSE_GROUPS: Array<{ code: string; label: string }> = [
  { code: 'PG_I', label: 'PG I · Small Residential' },
  { code: 'PG_II', label: 'PG II · Other Residential' },
  { code: 'PG_III', label: 'PG III · Institutional' },
  { code: 'PG_IV', label: 'PG IV · Office' },
  { code: 'PG_V', label: 'PG V · Shop' },
  { code: 'PG_VI', label: 'PG VI · Factory' },
  { code: 'PG_VII', label: 'PG VII · Public Resort' },
  { code: 'PG_VIII', label: 'PG VIII · Storage' },
]

const PRECISION_BADGE: Record<string, { label: string; cls: string }> = {
  bim_exact: {
    label: 'BIM Exact · IFC4',
    cls: 'border-[#067647]/30 bg-[#ECFDF3] text-[#067647] dark:border-[#067647]/40 dark:bg-[#0D261C] dark:text-[#6CE9A6]',
  },
  cad_layered: {
    label: 'CAD Layered · DXF',
    cls: 'border-[#D0D2CB] bg-[#F1F2EF] text-[#52565E] dark:border-[#353945] dark:bg-[#191B20] dark:text-[#A0A6B2]',
  },
  pdf_vector_calibrated: {
    label: '2D Calibrated',
    cls: 'border-[#067647]/30 bg-[#ECFDF3] text-[#067647] dark:border-[#067647]/40 dark:bg-[#0D261C] dark:text-[#6CE9A6]',
  },
  pdf_raster_unconfirmed: {
    label: '2D Uncalibrated',
    cls: 'border-[#B54708]/30 bg-[#FEF6EE] text-[#B54708] dark:border-[#B54708]/40 dark:bg-[#2B1D12] dark:text-[#F7B27A]',
  },
}

const StudioAxisMark: React.FC = () => (
  <svg
    width="22"
    height="22"
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
    className="shrink-0 text-[#111214] dark:text-[#F5F6F8]"
  >
    <rect
      x="2.5"
      y="2.5"
      width="19"
      height="19"
      rx="3.5"
      stroke="currentColor"
      strokeWidth="1.6"
    />
    <line x1="12" y1="5.5" x2="12" y2="18.5" stroke="currentColor" strokeWidth="1.4" />
    <line x1="5.5" y1="12" x2="18.5" y2="12" stroke="currentColor" strokeWidth="1.4" />
    <circle cx="12" cy="12" r="2.25" fill="#1F5EFF" />
  </svg>
)

export const WorkspaceLayout: React.FC = () => {
  const [darkMode, setDarkMode] = useState(false)
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const [mobileDrawerOpen, setMobileDrawerOpen] = useState(false)
  const [dragOverUpload, setDragOverUpload] = useState(false)

  const [samples, setSamples] = useState<SampleCatalogItem[]>([])
  const [skills, setSkills] = useState<SkillSummary[]>([])
  const [models, setModels] = useState<ModelCatalogEntry[]>(FALLBACK_MODELS)
  const [envProviders, setEnvProviders] = useState<EnvProvidersConfigured>({
    gemini: false,
    anthropic: false,
    openai_compatible: false,
    vertex_ai: false,
  })
  const [selectedModelId, setSelectedModelId] = useState<string>(() => loadStoredModelId())
  const [thinkingLevel, setThinkingLevel] = useState<ThinkingLevel>(() => loadStoredThinkingLevel())
  const [byokSettings, setByokSettings] = useState<ByokSessionSettings>(() => loadSessionByok())
  const [modelSettingsOpen, setModelSettingsOpen] = useState(false)
  const [activeSampleId, setActiveSampleId] = useState<string | null>(null)

  const [projectId, setProjectId] = useState<string | null>(null)
  const [cbg, setCbg] = useState<CanonicalBuildingGraph | null>(null)
  const [context, setContext] = useState<ProjectContext>({
    purpose_group: 'PG_IV',
    purpose_group_label: 'Purpose Group IV (Office)',
    is_sprinklered: false,
    is_new_erection: true,
    gfa_sqm: 18500,
    target_submission_date: '2026-12-16',
    active_skills: ['scdf_fire_code_2023', 'bca_accessibility_2025', 'bca_approved_doc'],
    corenet_x_mandatory: true,
  })

  const [runResult, setRunResult] = useState<ComplianceRunResult | null>(null)
  const [liveTrace, setLiveTrace] = useState<TraceEvent[]>([])
  const [loadingProject, setLoadingProject] = useState(false)
  const [runningAudit, setRunningAudit] = useState(false)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  // Default to spacious 2D floorplan on initial load
  const [viewMode, setViewMode] = useState<'2d' | '3d' | 'split'>('2d')
  const [agencyFilter, setAgencyFilter] = useState<'ALL' | 'SCDF' | 'BCA'>('ALL')
  const [selectedFindingId, setSelectedFindingId] = useState<string | null>(null)
  const [focusedGuids, setFocusedGuids] = useState<string[]>([])
  const [revision, setRevision] = useState<number>(0)
  const [canUndo, setCanUndo] = useState<boolean>(false)
  const [downloadPatchedUrl, setDownloadPatchedUrl] = useState<string | null>(null)
  const [lastDeltaSummary, setLastDeltaSummary] = useState<string | null>(null)

  const fileInputRef = useRef<HTMLInputElement | null>(null)
  const wsRef = useRef<WebSocket | null>(null)

  // Plugin mode renders only ComplianceChat full-bleed inside Revit/AutoCAD WebView2
  const pluginMode = hostBridge.isPluginMode()

  // Sync dark mode class, native colorScheme, and theme-color meta tag
  useEffect(() => {
    document.documentElement.classList.toggle('dark', darkMode)
    document.documentElement.style.colorScheme = darkMode ? 'dark' : 'light'
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) {
      meta.setAttribute('content', darkMode ? '#0B0C0E' : '#F7F7F5')
    }
  }, [darkMode])

  // Close mobile sidebar drawer on Escape
  useEffect(() => {
    if (!mobileDrawerOpen) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setMobileDrawerOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [mobileDrawerOpen])

  useEffect(() => {
    const unsub = hostBridge.onFocusFinding((payload) => {
      setSelectedFindingId(payload.findingId)
      setFocusedGuids(payload.ifcGuids)
    })
    return unsub
  }, [])

  const selectedModelEntry = useMemo(
    () => models.find((m) => m.model_id === selectedModelId) ?? models[0] ?? FALLBACK_MODELS[0],
    [models, selectedModelId]
  )

  const activeProvider: LLMProvider = selectedModelEntry?.provider ?? 'gemini'

  const activeLlmConfig = useMemo<LLMConfigPayload>(() => {
    const provider = activeProvider
    const apiKey =
      provider === 'gemini'
        ? byokSettings.geminiApiKey.trim()
        : provider === 'anthropic'
          ? byokSettings.anthropicApiKey.trim()
          : byokSettings.openaiApiKey.trim()

    const payload: LLMConfigPayload = {
      provider,
      model_id: selectedModelId,
    }
    if (apiKey) payload.api_key = apiKey
    if (selectedModelEntry?.supports_thinking_effort) {
      payload.thinking_level = thinkingLevel
    }
    if (provider === 'openai_compatible') {
      if (byokSettings.openaiBaseUrl.trim()) {
        payload.base_url = byokSettings.openaiBaseUrl.trim()
      }
      if (byokSettings.openaiCustomModelId.trim()) {
        payload.custom_model_id = byokSettings.openaiCustomModelId.trim()
      }
    }
    return payload
  }, [activeProvider, byokSettings, selectedModelId, selectedModelEntry, thinkingLevel])

  const activeLlmConfigRef = useRef<LLMConfigPayload>(activeLlmConfig)
  activeLlmConfigRef.current = activeLlmConfig

  const activeProviderReady = useMemo(() => {
    if (activeProvider === 'gemini') {
      return Boolean(byokSettings.geminiApiKey.trim() || envProviders.gemini || envProviders.vertex_ai)
    }
    if (activeProvider === 'anthropic') {
      return Boolean(byokSettings.anthropicApiKey.trim() || envProviders.anthropic)
    }
    return Boolean(byokSettings.openaiApiKey.trim() || envProviders.openai_compatible)
  }, [activeProvider, byokSettings, envProviders])

  const handleModelChange = (nextModelId: string) => {
    setSelectedModelId(nextModelId)
    try {
      window.localStorage.setItem(MODEL_STORAGE_KEY, nextModelId)
    } catch {
      // ignore storage errors
    }
  }

  const handleSaveModelSettings = (
    nextByok: ByokSessionSettings,
    nextThinking: ThinkingLevel
  ) => {
    setByokSettings(nextByok)
    setThinkingLevel(nextThinking)
    try {
      window.localStorage.setItem(THINKING_STORAGE_KEY, nextThinking)
      window.sessionStorage.setItem(BYOK_SESSION_KEY, JSON.stringify(nextByok))
    } catch {
      // ignore storage errors
    }
  }

  const handleClearSessionKeys = () => {
    const cleared = { ...DEFAULT_BYOK }
    setByokSettings(cleared)
    try {
      window.sessionStorage.removeItem(BYOK_SESSION_KEY)
    } catch {
      // ignore storage errors
    }
  }

  // Bootstrap samples + skills + models and auto-load default SG Office Tower IFC model
  useEffect(() => {
    let active = true
    ;(async () => {
      try {
        const [smp, sk, mdl] = await Promise.all([
          fetchSamples(),
          fetchSkills(),
          fetchModels().catch(() => null),
        ])
        if (!active) return
        setSamples(smp)
        setSkills(sk)
        if (mdl && mdl.models.length > 0) {
          setModels(mdl.models)
          setEnvProviders(mdl.env_providers_configured)
          const saved = loadStoredModelId()
          const validSaved = mdl.models.some((m) => m.model_id === saved)
          if (!validSaved) {
            setSelectedModelId(mdl.default_model || 'gemini-4-carbon')
          }
        }
        const defaultSample = smp.find(
          (s) => s.sample_id === 'sg_office_tower_level3' && s.available
        )
        if (defaultSample) {
          await handleLoadSample(defaultSample.sample_id, true)
        }
      } catch (err) {
        if (active) setErrorMsg(String(err))
      }
    })()
    return () => {
      active = false
    }
  }, [])

  // Connect live project WebSocket for streamed agent traces
  useEffect(() => {
    if (!projectId) return
    if (wsRef.current) {
      wsRef.current.close()
      wsRef.current = null
    }
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = new WebSocket(`${proto}//${window.location.host}/ws/projects/${projectId}`)
    ws.onmessage = (ev) => {
      try {
        const parsed = JSON.parse(ev.data)
        if (parsed.type === 'trace' && parsed.event) {
          setLiveTrace((prev) => [...prev, parsed.event as TraceEvent])
        }
      } catch {
        // ignore non-JSON keepalives
      }
    }
    wsRef.current = ws
    return () => {
      ws.close()
    }
  }, [projectId])

  const executeRun = async (pid: string, ctx: ProjectContext) => {
    setRunningAudit(true)
    setErrorMsg(null)
    setLiveTrace([])
    setSelectedFindingId(null)
    setFocusedGuids([])
    try {
      const res = await runComplianceAudit(pid, ctx, activeLlmConfigRef.current)
      setRunResult(res)
      setLiveTrace(res.trace)
    } catch (err) {
      setErrorMsg(String(err))
    } finally {
      setRunningAudit(false)
    }
  }

  const handleLoadSample = async (sampleId: string, autoRun = true) => {
    setLoadingProject(true)
    setErrorMsg(null)
    setMobileDrawerOpen(false)
    try {
      const data = await loadSampleProject(sampleId)
      setActiveSampleId(sampleId)
      setProjectId(data.project_id)
      setCbg(data.cbg)
      setContext(data.project_context)
      setRunResult(null)
      setLiveTrace([])
      setAgencyFilter('ALL')
      setRevision(0)
      setCanUndo(false)
      setDownloadPatchedUrl(null)
      setLastDeltaSummary(null)
      if (data.cbg.meshes.length === 0) {
        setViewMode('2d')
      }
      if (autoRun) {
        await executeRun(data.project_id, data.project_context)
      }
    } catch (err) {
      setErrorMsg(String(err))
    } finally {
      setLoadingProject(false)
    }
  }

  const handleUpload = async (file: File) => {
    setLoadingProject(true)
    setErrorMsg(null)
    setMobileDrawerOpen(false)
    try {
      const data = await uploadProjectFile(file)
      setActiveSampleId(null)
      setProjectId(data.project_id)
      setCbg(data.cbg)
      setContext(data.project_context)
      setRunResult(null)
      setLiveTrace([])
      setAgencyFilter('ALL')
      setRevision(0)
      setCanUndo(false)
      setDownloadPatchedUrl(null)
      setLastDeltaSummary(null)
      if (data.cbg.meshes.length === 0) {
        setViewMode('2d')
      }
      await executeRun(data.project_id, data.project_context)
    } catch (err) {
      setErrorMsg(String(err))
    } finally {
      setLoadingProject(false)
    }
  }

  const handleApplyRemediation = async (
    proposal: RemediationProposal,
    opIds: string[]
  ): Promise<RemediationApplyResponse> => {
    if (!runResult) {
      throw new Error('No active compliance run.')
    }
    setRunningAudit(true)
    setErrorMsg(null)
    try {
      const resp = await applyRemediation(
        runResult.run_id,
        proposal.proposal_id,
        opIds,
        activeLlmConfigRef.current
      )
      setCbg(resp.cbg)
      setContext(resp.project_context)
      setRunResult(resp.run_result)
      setLiveTrace(resp.run_result.trace)
      setRevision(resp.revision)
      setCanUndo(resp.can_undo)
      setDownloadPatchedUrl(resp.download_patched_url ?? null)
      setLastDeltaSummary(`${resp.before_count} to ${resp.after_count} findings`)
      setSelectedFindingId(null)
      setFocusedGuids([])
      return resp
    } catch (err) {
      setErrorMsg(String(err))
      throw err
    } finally {
      setRunningAudit(false)
    }
  }

  const handleUndoRemediation = async (): Promise<void> => {
    if (!projectId) return
    setRunningAudit(true)
    setErrorMsg(null)
    try {
      const resp = await undoRemediation(projectId)
      setCbg(resp.cbg)
      setContext(resp.project_context)
      setRunResult(resp.run_result)
      setLiveTrace(resp.run_result.trace)
      setRevision(resp.revision)
      setCanUndo(resp.can_undo)
      setDownloadPatchedUrl(resp.download_patched_url ?? null)
      setLastDeltaSummary(resp.revision > 0 ? `${resp.after_count} open findings` : null)
      setSelectedFindingId(null)
      setFocusedGuids([])
    } catch (err) {
      setErrorMsg(String(err))
    } finally {
      setRunningAudit(false)
    }
  }

  const handleCalibrateViewport = async (payload: {
    viewport_id: string
    page_num: number
    point_a_norm: [number, number]
    point_b_norm: [number, number]
    known_distance_mm: number
  }) => {
    if (!projectId) return
    const resp = await calibrateViewport(projectId, payload)
    setCbg(resp.cbg)
    await executeRun(projectId, context)
  }

  const handleConfirmDxfLayers = async (layerMapping: Record<string, string>) => {
    if (!projectId) return
    const resp = await confirmDxfLayers(projectId, layerMapping)
    setCbg(resp.cbg)
    await executeRun(projectId, context)
  }

  const toggleSkill = (skillId: string) => {
    setContext((prev) => {
      const exists = prev.active_skills.includes(skillId)
      const next = exists
        ? prev.active_skills.filter((s) => s !== skillId)
        : [...prev.active_skills, skillId]
      return { ...prev, active_skills: next.length ? next : prev.active_skills }
    })
  }

  const filteredFindings = useMemo(() => {
    const all = runResult?.findings ?? []
    if (agencyFilter === 'ALL') return all
    return all.filter((f) => f.agency === agencyFilter)
  }, [runResult, agencyFilter])

  const graceAlerts = useMemo(
    () => (runResult?.amendment_alerts ?? []).filter((a) => a.status === 'GRACE_PERIOD'),
    [runResult]
  )

  const summaryStats = useMemo(() => {
    if (!runResult) return null
    const critical =
      runResult.summary_counts.critical ??
      runResult.findings.filter((f) => f.severity === 'CRITICAL').length
    const warnings =
      runResult.summary_counts.warning ??
      runResult.findings.filter((f) => f.severity === 'WARNING').length
    const exemptions = runResult.exemptions.length
    const conflictPairs = runResult.findings.filter(
      (f) => f.cross_agency_conflict_ids && f.cross_agency_conflict_ids.length > 0
    ).length
    const conflicts =
      conflictPairs > 0
        ? Math.max(1, Math.ceil(conflictPairs / 2))
        : runResult.agent_notes?.cross_agency_conflicts
          ? 1
          : 0
    return { critical, warnings, exemptions, conflicts }
  }, [runResult])

  const handleSelectFinding = (f: ComplianceFinding) => {
    setSelectedFindingId(f.finding_id)
    const guids = f.element_refs.map((r) => r.ifc_guid).filter((g): g is string => Boolean(g))
    setFocusedGuids(guids)
  }

  const handleToggleSidebar = () => {
    if (typeof window !== 'undefined' && window.innerWidth < 1024) {
      setMobileDrawerOpen((v) => !v)
    } else {
      setSidebarOpen((v) => !v)
    }
  }

  if (pluginMode) {
    return (
      <div className="h-[100dvh] w-screen overflow-hidden bg-white dark:bg-[#121316]">
        <ComplianceChat
          projectId={projectId}
          fileType={cbg?.file_type ?? 'ifc'}
          runResult={runResult}
          liveTrace={liveTrace}
          running={runningAudit}
          selectedFindingId={selectedFindingId}
          revision={revision}
          canUndo={canUndo}
          lastDeltaSummary={lastDeltaSummary}
          downloadPatchedUrl={downloadPatchedUrl}
          llmConfig={activeLlmConfig}
          agencyFilter={agencyFilter}
          onAgencyFilterChange={setAgencyFilter}
          onSelectFinding={handleSelectFinding}
          onApplyRemediation={handleApplyRemediation}
          onUndoRemediation={handleUndoRemediation}
        />
      </div>
    )
  }

  const precisionBadge = cbg ? PRECISION_BADGE[cbg.source_precision] : null

  const sidebarContent = (
    <div className="scroll-pane flex h-full flex-col overflow-y-auto px-3.5 py-3.5 space-y-4">
      {/* Compact Project Selector + Semantic Upload Button */}
      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h2 className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
            Projects
          </h2>
          <span className="font-mono text-xs text-[#6E737D] dark:text-[#7A808D]">SG fixtures</span>
        </div>

        <div className="divide-y divide-[#E4E5E0] dark:divide-[#252830] rounded-lg border border-[#E4E5E0] dark:border-[#252830] overflow-hidden">
          {samples.map((s) => {
            const active = activeSampleId === s.sample_id
            return (
              <button
                key={s.sample_id}
                type="button"
                disabled={!s.available || loadingProject}
                title={s.description}
                onClick={() => handleLoadSample(s.sample_id, true)}
                className={`flex h-9 w-full items-center justify-between gap-2 border-l-2 px-2.5 text-left transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF] disabled:opacity-50 ${
                  active
                    ? 'border-l-[#1F5EFF] bg-[#F1F2EF] dark:bg-[#191B20] text-[#111214] dark:text-[#F5F6F8]'
                    : 'border-l-transparent bg-white dark:bg-[#121316] text-[#52565E] dark:text-[#A0A6B2] hover:bg-[#F7F7F5] hover:text-[#111214] dark:hover:bg-[#191B20]/70 dark:hover:text-[#F5F6F8]'
                }`}
              >
                <span className="truncate text-[13px] font-medium">{s.title}</span>
                <span className="shrink-0 font-mono text-xs uppercase text-[#6E737D] dark:text-[#7A808D]">
                  {s.file_type}
                </span>
              </button>
            )
          })}
        </div>

        <input
          ref={fileInputRef}
          type="file"
          accept=".ifc,.dxf,.pdf,.png,.jpg,.jpeg"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0]
            if (f) handleUpload(f)
            e.target.value = ''
          }}
        />
        <button
          type="button"
          aria-label="Upload IFC4, DXF, PDF, or PNG drawing"
          onClick={() => fileInputRef.current?.click()}
          onDragOver={(e) => {
            e.preventDefault()
            setDragOverUpload(true)
          }}
          onDragLeave={() => setDragOverUpload(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragOverUpload(false)
            const f = e.dataTransfer.files?.[0]
            if (f) handleUpload(f)
          }}
          className={`flex w-full items-center justify-center gap-2 rounded-lg border border-dashed px-3 py-2 text-[13px] font-medium transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
            dragOverUpload
              ? 'border-[#1F5EFF] bg-[#F1F5FF] text-[#1F5EFF] dark:bg-[#141D33] dark:text-[#8FB0FF]'
              : 'border-[#D0D2CB] dark:border-[#353945] bg-[#F7F7F5]/80 dark:bg-[#191B20]/60 text-[#111214] dark:text-[#F5F6F8] hover:border-[#111214] dark:hover:border-[#A0A6B2]'
          }`}
        >
          <FileUp className="h-3.5 w-3.5 shrink-0 text-[#52565E] dark:text-[#A0A6B2]" />
          <span className="whitespace-nowrap">Upload IFC / DXF / PDF</span>
        </button>
      </section>

      {/* Audit Summary Strip (Hairline-Separated, No Nested Card Cages) */}
      {summaryStats && (
        <section
          aria-label="Audit summary"
          className="border-t border-[#E4E5E0] dark:border-[#252830] pt-3.5"
        >
          <div className="grid grid-cols-4 divide-x divide-[#E4E5E0] dark:divide-[#252830] text-center">
            <div className="px-1">
              <div className="font-mono text-sm font-semibold tabular-nums text-[#D92D20] dark:text-[#FDA29B]">
                {summaryStats.critical}
              </div>
              <div className="mt-0.5 text-xs text-[#6E737D] dark:text-[#7A808D]">Crit</div>
            </div>
            <div className="px-1">
              <div className="font-mono text-sm font-semibold tabular-nums text-[#B54708] dark:text-[#F7B27A]">
                {summaryStats.warnings}
              </div>
              <div className="mt-0.5 text-xs text-[#6E737D] dark:text-[#7A808D]">Warn</div>
            </div>
            <div className="px-1">
              <div className="font-mono text-sm font-semibold tabular-nums text-[#067647] dark:text-[#6CE9A6]">
                {summaryStats.exemptions}
              </div>
              <div className="mt-0.5 text-xs text-[#6E737D] dark:text-[#7A808D]">Exempt</div>
            </div>
            <div className="px-1">
              <div className="font-mono text-sm font-semibold tabular-nums text-[#111214] dark:text-[#F5F6F8]">
                {summaryStats.conflicts}
              </div>
              <div className="mt-0.5 text-xs text-[#6E737D] dark:text-[#7A808D]">Confl</div>
            </div>
          </div>
        </section>
      )}

      {/* Project Parameters (Explicit Accessible Labels) */}
      <section className="space-y-2.5 border-t border-[#E4E5E0] dark:border-[#252830] pt-3.5">
        <div className="flex items-center justify-between gap-2">
          <h2 className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
            Project parameters
          </h2>
          <span
            className={`whitespace-nowrap font-mono text-xs tabular-nums ${
              context.gfa_sqm >= 5000
                ? 'text-[#111214] dark:text-[#F5F6F8] font-medium'
                : 'text-[#6E737D] dark:text-[#7A808D]'
            }`}
          >
            {context.gfa_sqm >= 5000 ? 'CORENET X req' : 'Voluntary'}
          </span>
        </div>

        <div>
          <label
            htmlFor="purpose-group-select"
            className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
          >
            Purpose group
          </label>
          <select
            id="purpose-group-select"
            value={context.purpose_group}
            onChange={(e) => {
              const pg = PURPOSE_GROUPS.find((p) => p.code === e.target.value)
              setContext((prev) => ({
                ...prev,
                purpose_group: e.target.value,
                purpose_group_label: pg?.label ?? e.target.value,
              }))
            }}
            className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2.5 py-1.5 text-[13px] text-[#111214] dark:text-[#F5F6F8] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
          >
            {PURPOSE_GROUPS.map((pg) => (
              <option key={pg.code} value={pg.code}>
                {pg.label}
              </option>
            ))}
          </select>
        </div>

        <div className="grid grid-cols-[86px_1fr] gap-2">
          <div className="min-w-0">
            <label
              htmlFor="gfa-sqm-input"
              className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
            >
              GFA (sqm)
            </label>
            <input
              id="gfa-sqm-input"
              type="number"
              value={context.gfa_sqm}
              onChange={(e) => {
                const val = Number(e.target.value) || 0
                setContext((prev) => ({
                  ...prev,
                  gfa_sqm: val,
                  corenet_x_mandatory: val >= 5000,
                }))
              }}
              className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2.5 py-1.5 font-mono text-[13px] tabular-nums text-[#111214] dark:text-[#F5F6F8] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
            />
          </div>
          <div className="min-w-0">
            <label
              htmlFor="submission-date-input"
              className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
            >
              Submission date
            </label>
            <input
              id="submission-date-input"
              type="date"
              value={context.target_submission_date}
              onChange={(e) =>
                setContext((prev) => ({ ...prev, target_submission_date: e.target.value }))
              }
              className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2 py-1.5 font-mono text-xs tabular-nums text-[#111214] dark:text-[#F5F6F8] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
            />
          </div>
        </div>

        <div className="flex items-center justify-between pt-0.5">
          <label
            htmlFor="sprinklered-switch"
            className="text-[13px] font-medium text-[#111214] dark:text-[#F5F6F8]"
          >
            Sprinklered building
          </label>
          <button
            id="sprinklered-switch"
            type="button"
            role="switch"
            aria-checked={context.is_sprinklered}
            onClick={() =>
              setContext((prev) => ({ ...prev, is_sprinklered: !prev.is_sprinklered }))
            }
            className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] focus-visible:ring-offset-1 ${
              context.is_sprinklered
                ? 'border-[#067647] bg-[#067647]'
                : 'border-[#D0D2CB] dark:border-[#353945] bg-[#E4E5E0] dark:bg-[#20232A]'
            }`}
          >
            <span
              className={`inline-block h-3.5 w-3.5 rounded-full bg-white shadow-sm transition-transform duration-150 ease-out ${
                context.is_sprinklered ? 'translate-x-4' : 'translate-x-0.5'
              }`}
            />
          </button>
        </div>

        {graceAlerts.map((alert) => (
          <div
            key={`${alert.skill_id}-${alert.batch}`}
            className="flex items-start gap-2 rounded-md border border-[#B54708]/35 bg-[#FEF6EE] dark:bg-[#2B1D12] px-2.5 py-2 text-xs text-[#7A2E0E] dark:text-[#F9DBAF]"
          >
            <CalendarClock className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#B54708] dark:text-[#F7B27A]" />
            <div className="min-w-0 leading-snug">
              <div className="font-semibold text-[#B54708] dark:text-[#F7B27A] tabular-nums">
                {alert.agency} {alert.batch} · {alert.mandatory_effective_from}
              </div>
              <div className="mt-0.5">{alert.message}</div>
            </div>
          </div>
        ))}
      </section>

      {/* Singapore Code Skill Packs */}
      <section className="space-y-1.5 border-t border-[#E4E5E0] dark:border-[#252830] pt-3.5">
        <h2 className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
          Singapore code skill packs
        </h2>
        <div className="divide-y divide-[#E4E5E0] dark:divide-[#252830] rounded-lg border border-[#E4E5E0] dark:border-[#252830] overflow-hidden">
          {skills.map((sk) => {
            const on = context.active_skills.includes(sk.skill_id)
            return (
              <button
                key={sk.skill_id}
                type="button"
                aria-pressed={on}
                onClick={() => toggleSkill(sk.skill_id)}
                className={`flex w-full items-center gap-2.5 px-2.5 py-2 text-left transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF] ${
                  on
                    ? 'bg-white dark:bg-[#121316]'
                    : 'bg-[#F7F7F5]/60 dark:bg-[#191B20]/40 opacity-60 hover:opacity-85'
                }`}
              >
                <span
                  className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors duration-150 ease-out ${
                    on
                      ? 'border-[#111214] bg-[#111214] text-white dark:border-[#F5F6F8] dark:bg-[#F5F6F8] dark:text-[#0B0C0E]'
                      : 'border-[#D0D2CB] dark:border-[#353945] bg-transparent'
                  }`}
                >
                  {on && <Check className="h-3 w-3 stroke-[2.5]" />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center justify-between gap-1.5">
                    <span className="truncate text-[13px] font-medium text-[#111214] dark:text-[#F5F6F8]">
                      {sk.agency} {sk.edition}
                    </span>
                    <span className="shrink-0 font-mono text-xs tabular-nums text-[#6E737D] dark:text-[#7A808D]">
                      {sk.clause_count}c
                    </span>
                  </div>
                </div>
              </button>
            )
          })}
        </div>
      </section>

      {/* Model Pre-Check Notices */}
      {(cbg?.parse_warnings ?? []).length > 0 && (
        <section className="border-t border-[#E4E5E0] dark:border-[#252830] pt-3.5">
          <div className="rounded-md border border-[#B54708]/30 bg-[#FEF6EE] dark:bg-[#2B1D12] p-2.5 text-xs text-[#7A2E0E] dark:text-[#F9DBAF]">
            <div className="mb-1 flex items-center gap-1.5 font-semibold text-[#B54708] dark:text-[#F7B27A]">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
              <span>Model pre-check notices</span>
            </div>
            <ul className="list-disc space-y-1 pl-4 leading-snug">
              {cbg!.parse_warnings.slice(0, 3).map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </div>
        </section>
      )}
    </div>
  )

  return (
    <div className="flex h-[100dvh] w-screen flex-col overflow-hidden bg-[#F7F7F5] dark:bg-[#0B0C0E] text-[#111214] dark:text-[#F5F6F8]">
      {/* Polite Live Region for Audit Status Announcements */}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {runningAudit
          ? 'Running Singapore compliance audit…'
          : runResult && summaryStats
            ? `Audit complete: ${summaryStats.critical} critical, ${summaryStats.warnings} warnings, ${summaryStats.exemptions} exemptions.`
            : ''}
      </div>

      {/* Single-Line Top Studio Bar (52px) */}
      <header className="flex h-[52px] shrink-0 items-center justify-between gap-3 border-b border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#121316] px-3.5">
        <div className="flex min-w-0 items-center gap-2.5">
          <button
            type="button"
            aria-label="Toggle project sidebar"
            aria-expanded={sidebarOpen}
            onClick={handleToggleSidebar}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          >
            {sidebarOpen ? (
              <PanelLeftClose className="h-4 w-4" />
            ) : (
              <PanelLeftOpen className="h-4 w-4" />
            )}
          </button>

          <div className="flex shrink-0 items-center gap-2">
            <StudioAxisMark />
            <span
              translate="no"
              className="text-base font-bold tracking-tight text-[#111214] dark:text-[#F5F6F8]"
            >
              natashAI
            </span>
          </div>

          {cbg && (
            <div className="hidden xl:flex min-w-0 items-center gap-2 border-l border-[#E4E5E0] dark:border-[#252830] pl-3">
              <span className="max-w-[220px] truncate rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-2 py-0.5 font-mono text-xs font-medium text-[#111214] dark:text-[#F5F6F8]">
                {cbg.filename}
              </span>
              {precisionBadge && (
                <span
                  className={`whitespace-nowrap rounded-md border px-2 py-0.5 text-xs font-medium ${precisionBadge.cls}`}
                >
                  {precisionBadge.label}
                </span>
              )}
            </div>
          )}
        </div>

        <div className="flex shrink-0 items-center gap-2">
          {/* Connected View Mode Segmented Control */}
          <div
            role="group"
            aria-label="Viewport layout"
            className="flex items-center rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F1F2EF] dark:bg-[#191B20] p-0.5"
          >
            {(
              [
                { id: '2d', label: '2D Plan', icon: Map },
                { id: '3d', label: '3D BIM', icon: Building2 },
                { id: 'split', label: 'Split', icon: Columns2 },
              ] as const
            ).map(({ id, label, icon: Icon }) => {
              const active = viewMode === id
              return (
                <button
                  key={id}
                  type="button"
                  aria-pressed={active}
                  onClick={() => setViewMode(id)}
                  className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 py-1 text-[13px] font-medium transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
                    active
                      ? 'bg-white dark:bg-[#20232A] text-[#111214] dark:text-[#F5F6F8] shadow-sm'
                      : 'text-[#52565E] dark:text-[#A0A6B2] hover:text-[#111214] dark:hover:text-[#F5F6F8]'
                  }`}
                >
                  <Icon className="h-3.5 w-3.5 shrink-0" />
                  <span>{label}</span>
                </button>
              )
            })}
          </div>

          {/* Compact Multi-Provider AI Model Picker + BYOK Keys Button */}
          <div className="flex shrink-0 items-center gap-1.5">
            <select
              aria-label="Select AI model"
              value={selectedModelId}
              onChange={(e) => handleModelChange(e.target.value)}
              className="h-8 w-[166px] xl:w-[192px] truncate rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 text-xs font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:border-[#D0D2CB] dark:hover:border-[#353945] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
            >
              <optgroup label="Google Gemini">
                {models
                  .filter((m) => m.provider === 'gemini')
                  .map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.label}
                    </option>
                  ))}
              </optgroup>
              <optgroup label="Anthropic Claude">
                {models
                  .filter((m) => m.provider === 'anthropic')
                  .map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.label}
                    </option>
                  ))}
              </optgroup>
              <optgroup label="OpenAI / Custom">
                {models
                  .filter((m) => m.provider === 'openai_compatible')
                  .map((m) => (
                    <option key={m.model_id} value={m.model_id}>
                      {m.label}
                    </option>
                  ))}
              </optgroup>
            </select>

            <button
              type="button"
              aria-label="Configure AI provider API keys"
              title="Configure AI provider API keys & thinking effort"
              onClick={() => setModelSettingsOpen(true)}
              className="relative inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <KeyRound className="h-4 w-4" />
              <span
                aria-hidden="true"
                className={`absolute top-1 right-1 h-1.5 w-1.5 rounded-full ${
                  activeProviderReady ? 'bg-[#067647]' : 'bg-[#B54708]'
                }`}
              />
            </button>
          </div>

          {/* Primary Monochrome CTA */}
          <button
            type="button"
            disabled={!projectId || runningAudit}
            onClick={() => projectId && executeRun(projectId, context)}
            className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-3.5 py-1.5 text-[13px] font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] focus-visible:ring-offset-1 disabled:opacity-50"
          >
            <Play className="h-3.5 w-3.5 fill-current" />
            <span>{runningAudit ? 'Auditing…' : 'Run audit'}</span>
          </button>

          {/* Icon-Only Theme Toggle */}
          <button
            type="button"
            aria-label="Toggle studio theme"
            title="Toggle studio theme"
            onClick={() => setDarkMode((d) => !d)}
            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          >
            {darkMode ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
        </div>
      </header>

      {errorMsg && (
        <div
          role="alert"
          className="flex items-center justify-between gap-3 border-b border-[#D92D20]/30 bg-[#FEF3F2] dark:bg-[#2C1514] px-4 py-2 text-xs text-[#D92D20] dark:text-[#FDA29B]"
        >
          <span className="truncate">{errorMsg}</span>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            className="shrink-0 font-medium underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] rounded"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Main 3-Pane Studio Workspace */}
      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {/* Desktop Collapsible Left Rail (264px) */}
        {sidebarOpen && (
          <aside className="hidden lg:flex w-[264px] shrink-0 flex-col border-r border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#121316]">
            {sidebarContent}
          </aside>
        )}

        {/* Mobile / Tablet Slide-Over Drawer (< lg) */}
        {mobileDrawerOpen && (
          <div className="fixed inset-0 z-40 flex lg:hidden">
            <div
              className="fixed inset-0 bg-[#111214]/40 backdrop-blur-[1px]"
              onClick={() => setMobileDrawerOpen(false)}
              aria-hidden="true"
            />
            <aside
              role="dialog"
              aria-modal="true"
              aria-label="Project sidebar"
              className="relative z-10 flex h-full w-[280px] max-w-[85vw] flex-col border-r border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#121316] shadow-xl"
            >
              <div className="flex h-[52px] shrink-0 items-center justify-between border-b border-[#E4E5E0] dark:border-[#252830] px-3.5">
                <span className="text-sm font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  Project settings
                </span>
                <button
                  type="button"
                  aria-label="Close project sidebar"
                  onClick={() => setMobileDrawerOpen(false)}
                  className="rounded-md p-1.5 text-[#52565E] dark:text-[#A0A6B2] hover:bg-[#F1F2EF] dark:hover:bg-[#191B20] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                >
                  <X className="h-4 w-4" />
                </button>
              </div>
              <div className="min-h-0 flex-1">{sidebarContent}</div>
            </aside>
          </div>
        )}

        {/* Center Drafting & BIM Stage */}
        <main className="relative flex min-w-0 flex-1 flex-col overflow-hidden">
          {!cbg ? (
            <div className="flex h-full items-center justify-center blueprint-grid text-sm text-[#52565E] dark:text-[#A0A6B2]">
              {loadingProject ? 'Parsing architectural model…' : 'Select a sample project to begin.'}
            </div>
          ) : viewMode === '2d' ? (
            <Viewer2D
              cbg={cbg}
              findings={filteredFindings}
              travelPaths={runResult?.travel_paths ?? []}
              selectedFindingId={selectedFindingId}
              darkMode={darkMode}
              onSelectFinding={handleSelectFinding}
              onCalibrateViewport={handleCalibrateViewport}
              onConfirmDxfLayers={handleConfirmDxfLayers}
            />
          ) : viewMode === '3d' ? (
            <Viewer3D
              cbg={cbg}
              findings={filteredFindings}
              travelPaths={runResult?.travel_paths ?? []}
              focusedGuids={focusedGuids}
              selectedFindingId={selectedFindingId}
              darkMode={darkMode}
              onSelectFinding={handleSelectFinding}
            />
          ) : (
            <div className="grid h-full w-full grid-rows-2 2xl:grid-cols-2 2xl:grid-rows-1 divide-y 2xl:divide-y-0 2xl:divide-x divide-[#E4E5E0] dark:divide-[#252830]">
              <div className="relative min-h-0 min-w-0">
                <Viewer2D
                  cbg={cbg}
                  findings={filteredFindings}
                  travelPaths={runResult?.travel_paths ?? []}
                  selectedFindingId={selectedFindingId}
                  darkMode={darkMode}
                  onSelectFinding={handleSelectFinding}
                  onCalibrateViewport={handleCalibrateViewport}
                  onConfirmDxfLayers={handleConfirmDxfLayers}
                />
              </div>
              <div className="relative min-h-0 min-w-0">
                <Viewer3D
                  cbg={cbg}
                  findings={filteredFindings}
                  travelPaths={runResult?.travel_paths ?? []}
                  focusedGuids={focusedGuids}
                  selectedFindingId={selectedFindingId}
                  darkMode={darkMode}
                  onSelectFinding={handleSelectFinding}
                />
              </div>
            </div>
          )}
        </main>

        {/* Right Pane: Compliance Findings & What-If Copilot */}
        <section className="w-[380px] shrink-0 overflow-hidden">
          <ComplianceChat
            projectId={projectId}
            fileType={cbg?.file_type ?? 'ifc'}
            runResult={runResult}
            liveTrace={liveTrace}
            running={runningAudit}
            selectedFindingId={selectedFindingId}
            revision={revision}
            canUndo={canUndo}
            lastDeltaSummary={lastDeltaSummary}
            downloadPatchedUrl={downloadPatchedUrl}
            llmConfig={activeLlmConfig}
            agencyFilter={agencyFilter}
            onAgencyFilterChange={setAgencyFilter}
            onSelectFinding={handleSelectFinding}
            onApplyRemediation={handleApplyRemediation}
            onUndoRemediation={handleUndoRemediation}
          />
        </section>
      </div>

      <ModelSettingsModal
        open={modelSettingsOpen}
        activeProvider={activeProvider}
        thinkingLevel={thinkingLevel}
        byok={byokSettings}
        envConfigured={envProviders}
        onClose={() => setModelSettingsOpen(false)}
        onSave={handleSaveModelSettings}
        onClearKeys={handleClearSessionKeys}
      />
    </div>
  )
}
