import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  BookOpen,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  FileSpreadsheet,
  FileText,
  GitCompare,
  MessageSquare,
  RotateCcw,
  Send,
  ShieldCheck,
  Wand2,
  Wrench,
  X,
} from 'lucide-react'
import { getExportUrl, proposeRemediation, sendRemediationChat } from '../lib/api'
import { hostBridge } from '../lib/hostBridge'
import type {
  ComplianceFinding,
  ComplianceRunResult,
  LLMConfigPayload,
  RemediationApplyResponse,
  RemediationProposal,
  TraceEvent,
  VerificationTier,
} from '../types'

interface ComplianceChatProps {
  projectId: string | null
  fileType: string
  runResult: ComplianceRunResult | null
  liveTrace: TraceEvent[]
  running: boolean
  selectedFindingId: string | null
  revision: number
  canUndo: boolean
  lastDeltaSummary?: string | null
  downloadPatchedUrl: string | null
  llmConfig?: LLMConfigPayload
  agencyFilter?: 'ALL' | 'SCDF' | 'BCA'
  onAgencyFilterChange?: (agency: 'ALL' | 'SCDF' | 'BCA') => void
  onSelectFinding: (finding: ComplianceFinding) => void
  onApplyRemediation: (
    proposal: RemediationProposal,
    opIds: string[]
  ) => Promise<RemediationApplyResponse>
  onUndoRemediation: () => Promise<void>
}

interface ChatMessage {
  id: string
  role: 'user' | 'assistant'
  text: string
  citedClauses?: string[]
  modelUsed?: string
  mode?: string
  proposal?: RemediationProposal | null
  appliedResult?: {
    beforeCount: number
    afterCount: number
    resolvedCount: number
    revision: number
  } | null
  dismissed?: boolean
}

const QUICK_PROMPTS = [
  'Fix all narrow doors and stairs',
  'Fix everything you can',
  'What if we add sprinklers?',
  'How to fix fire door vs BCA conflict?',
]

const TIER_STYLES: Record<VerificationTier, { label: string; cls: string }> = {
  TIER1_DETERMINISTIC: {
    label: 'Deterministic',
    cls: 'border-[#E4E5E0] bg-[#F1F2EF] text-[#52565E] dark:border-[#252830] dark:bg-[#191B20] dark:text-[#A0A6B2]',
  },
  TIER2_HUMAN_CONFIRMED_2D: {
    label: 'Confirmed 2D',
    cls: 'border-[#1F5EFF]/25 bg-[#F1F5FF] text-[#1F5EFF] dark:border-[#1F5EFF]/40 dark:bg-[#141D33] dark:text-[#8FB0FF]',
  },
  TIER2_VISUAL_FLAG: {
    label: 'Visual flag',
    cls: 'border-[#B54708]/30 bg-[#FEF6EE] text-[#B54708] dark:border-[#B54708]/40 dark:bg-[#2B1D12] dark:text-[#F7B27A]',
  },
  TIER3_MISSING_DATA: {
    label: 'Missing data',
    cls: 'border-[#B54708]/30 bg-[#FEF6EE] text-[#B54708] dark:border-[#B54708]/40 dark:bg-[#2B1D12] dark:text-[#F7B27A]',
  },
  CHECKER_ERROR: {
    label: 'Checker error',
    cls: 'border-[#D92D20]/30 bg-[#FEF3F2] text-[#D92D20] dark:border-[#D92D20]/40 dark:bg-[#2C1514] dark:text-[#FDA29B]',
  },
  UNVERIFIED_CITATION: {
    label: 'Unverified',
    cls: 'border-[#B54708]/30 bg-[#FEF6EE] text-[#B54708] dark:border-[#B54708]/40 dark:bg-[#2B1D12] dark:text-[#F7B27A]',
  },
  EXEMPT: {
    label: 'Exempt',
    cls: 'border-[#067647]/30 bg-[#ECFDF3] text-[#067647] dark:border-[#067647]/40 dark:bg-[#0D261C] dark:text-[#6CE9A6]',
  },
}

export const ComplianceChat: React.FC<ComplianceChatProps> = ({
  projectId,
  fileType,
  runResult,
  liveTrace,
  running,
  selectedFindingId,
  revision,
  canUndo,
  lastDeltaSummary,
  downloadPatchedUrl,
  llmConfig,
  agencyFilter,
  onAgencyFilterChange,
  onSelectFinding,
  onApplyRemediation,
  onUndoRemediation,
}) => {
  const [activeTab, setActiveTab] = useState<'findings' | 'chat'>('findings')
  const [localAgencyFilter, setLocalAgencyFilter] = useState<'ALL' | 'SCDF' | 'BCA'>('ALL')
  const [traceOpen, setTraceOpen] = useState(false)
  const [conflictsOpen, setConflictsOpen] = useState(false)
  const [exemptionsOpen, setExemptionsOpen] = useState(false)
  const [drawerFinding, setDrawerFinding] = useState<ComplianceFinding | null>(null)
  const [chatInput, setChatInput] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [proposingBusy, setProposingBusy] = useState(false)
  const [applyingProposalId, setApplyingProposalId] = useState<string | null>(null)
  const [undoBusy, setUndoBusy] = useState(false)
  const [selectedOpsByProposal, setSelectedOpsByProposal] = useState<Record<string, string[]>>({})
  const [messages, setMessages] = useState<ChatMessage[]>([])

  const chatScrollRef = useRef<HTMLDivElement | null>(null)

  const effectiveAgency = agencyFilter ?? localAgencyFilter
  const setEffectiveAgency = (next: 'ALL' | 'SCDF' | 'BCA') => {
    if (onAgencyFilterChange) {
      onAgencyFilterChange(next)
    } else {
      setLocalAgencyFilter(next)
    }
  }

  // Auto-expand execution trace only while running; auto-collapse as soon as audit completes
  useEffect(() => {
    setTraceOpen(running)
  }, [running])

  // Close Verbatim Clause Drawer on Escape key
  useEffect(() => {
    if (!drawerFinding) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setDrawerFinding(null)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [drawerFinding])

  // Reset chat thread only when switching projects (preserve Diff Cards across re-audits)
  useEffect(() => {
    setMessages([])
    setSelectedOpsByProposal({})
    setDrawerFinding(null)
    setConflictsOpen(false)
  }, [projectId])

  // Close stale clause drawer when a new audit run completes
  useEffect(() => {
    setDrawerFinding(null)
  }, [runResult?.run_id])

  // Keep chat scrolled to newest message without scrolling outer containers
  useEffect(() => {
    if (activeTab === 'chat' && messages.length > 0 && chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight
    }
  }, [messages, activeTab])

  const traceList = liveTrace.length > 0 ? liveTrace : runResult?.trace ?? []
  const allFindings = runResult?.findings ?? []
  const exemptions = runResult?.exemptions ?? []
  const conflictNote = runResult?.agent_notes?.cross_agency_conflicts

  const conflictCount = useMemo(() => {
    const conflictPairs = allFindings.filter(
      (f) => f.cross_agency_conflict_ids && f.cross_agency_conflict_ids.length > 0
    ).length
    if (conflictPairs > 0) return Math.max(1, Math.ceil(conflictPairs / 2))
    return conflictNote ? 1 : 0
  }, [allFindings, conflictNote])

  const scdfCount = useMemo(
    () => allFindings.filter((f) => f.agency === 'SCDF').length,
    [allFindings]
  )
  const bcaCount = useMemo(
    () => allFindings.filter((f) => f.agency === 'BCA').length,
    [allFindings]
  )

  const displayedFindings = useMemo(() => {
    if (effectiveAgency === 'ALL') return allFindings
    return allFindings.filter((f) => f.agency === effectiveAgency)
  }, [allFindings, effectiveAgency])

  const selectedFinding = useMemo(
    () => allFindings.find((f) => f.finding_id === selectedFindingId) ?? null,
    [allFindings, selectedFindingId]
  )

  const handleCardClick = (f: ComplianceFinding) => {
    hostBridge.focusFinding(f)
    onSelectFinding(f)
  }

  const registerProposalSelection = (proposal: RemediationProposal) => {
    const defaultIds = proposal.operations
      .filter((op) => op.auto_applicable)
      .map((op) => op.op_id)
    setSelectedOpsByProposal((prev) => ({
      ...prev,
      [proposal.proposal_id]: defaultIds,
    }))
  }

  const toggleProposalOp = (proposalId: string, opId: string) => {
    setSelectedOpsByProposal((prev) => {
      const current = prev[proposalId] ?? []
      const exists = current.includes(opId)
      const next = exists ? current.filter((id) => id !== opId) : [...current, opId]
      return { ...prev, [proposalId]: next }
    })
  }

  const handleAsk = async (question?: string, overrideFindingId?: string | null) => {
    const text = (question ?? chatInput).trim()
    if (!text || !runResult) return
    setActiveTab('chat')
    setMessages((prev) => [
      ...prev,
      { id: `u_${Date.now()}_${Math.random()}`, role: 'user', text },
    ])
    setChatInput('')
    setChatBusy(true)
    try {
      const resp = await sendRemediationChat(
        runResult.run_id,
        text,
        overrideFindingId !== undefined ? overrideFindingId : selectedFindingId,
        llmConfig
      )
      if (resp.remediation_proposal) {
        registerProposalSelection(resp.remediation_proposal)
      }
      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: resp.reply,
          citedClauses: resp.cited_clauses,
          modelUsed: resp.model_used ?? (resp.mode === 'deterministic_offline' ? 'deterministic' : undefined),
          mode: resp.mode,
          proposal: resp.remediation_proposal ?? null,
        },
      ])
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: `Error querying remediation assistant: ${String(err)}`,
        },
      ])
    } finally {
      setChatBusy(false)
    }
  }

  const handleProposeFinding = async (f: ComplianceFinding) => {
    if (!runResult || proposingBusy) return
    hostBridge.focusFinding(f)
    onSelectFinding(f)
    setDrawerFinding(null)
    setActiveTab('chat')
    setProposingBusy(true)
    const userLabel = `Propose fix for ${f.clause_id} (${f.element_refs[0]?.element_name || 'element'})`
    setMessages((prev) => [
      ...prev,
      { id: `u_${Date.now()}_${Math.random()}`, role: 'user', text: userLabel },
    ])
    try {
      const proposal = await proposeRemediation(runResult.run_id, {
        finding_ids: [f.finding_id],
        llm_config: llmConfig,
      })
      registerProposalSelection(proposal)
      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: proposal.summary,
          citedClauses: [f.clause_id],
          modelUsed: 'deterministic',
          mode: 'remediation_proposal',
          proposal: proposal.operations.length > 0 ? proposal : null,
        },
      ])
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: `Could not generate remediation proposal: ${String(err)}`,
        },
      ])
    } finally {
      setProposingBusy(false)
    }
  }

  const handleProposeAll = async () => {
    if (!runResult || proposingBusy) return
    setActiveTab('chat')
    setProposingBusy(true)
    setMessages((prev) => [
      ...prev,
      {
        id: `u_${Date.now()}_${Math.random()}`,
        role: 'user',
        text: 'Auto-fix all open compliance findings',
      },
    ])
    try {
      const proposal = await proposeRemediation(runResult.run_id, {
        instruction: 'Fix all open compliance findings',
        llm_config: llmConfig,
      })
      registerProposalSelection(proposal)
      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: proposal.summary,
          modelUsed: 'deterministic',
          mode: 'remediation_proposal',
          proposal: proposal.operations.length > 0 ? proposal : null,
        },
      ])
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: `Could not generate batch remediation plan: ${String(err)}`,
        },
      ])
    } finally {
      setProposingBusy(false)
    }
  }

  const handleApplyCard = async (messageId: string, proposal: RemediationProposal) => {
    const selectedIds = selectedOpsByProposal[proposal.proposal_id] ?? []
    if (!selectedIds.length || applyingProposalId) return
    setApplyingProposalId(proposal.proposal_id)
    try {
      hostBridge.applyRevitPatch(proposal, selectedIds)
      const applied = await onApplyRemediation(proposal, selectedIds)
      setMessages((prev) =>
        prev.map((m) =>
          m.id === messageId
            ? {
                ...m,
                appliedResult: {
                  beforeCount: applied.before_count,
                  afterCount: applied.after_count,
                  resolvedCount: applied.resolved_count,
                  revision: applied.revision,
                },
              }
            : m
        )
      )
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        {
          id: `e_${Date.now()}_${Math.random()}`,
          role: 'assistant',
          text: `Failed to apply remediation patch: ${String(err)}`,
        },
      ])
    } finally {
      setApplyingProposalId(null)
    }
  }

  const handleDismissCard = (messageId: string) => {
    setMessages((prev) =>
      prev.map((m) => (m.id === messageId ? { ...m, dismissed: true } : m))
    )
  }

  const handleUndoClick = async () => {
    if (!canUndo || undoBusy) return
    setUndoBusy(true)
    try {
      await onUndoRemediation()
    } finally {
      setUndoBusy(false)
    }
  }

  const handleAskAboutFinding = (f: ComplianceFinding) => {
    hostBridge.focusFinding(f)
    onSelectFinding(f)
    setDrawerFinding(null)
    setActiveTab('chat')
    const prompt = `How can we remediate ${f.clause_id} (${f.measured_value} vs ${f.required_threshold})?`
    void handleAsk(prompt, f.finding_id)
  }

  return (
    <div className="relative flex h-full min-h-0 w-full flex-col overflow-hidden border-l border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#121316]">
      {/* Right Pane Header */}
      <div className="flex h-[52px] shrink-0 items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] px-3.5">
        <div className="flex min-w-0 items-center gap-2">
          <ShieldCheck className="h-4 w-4 shrink-0 text-[#111214] dark:text-[#F5F6F8]" />
          <span className="truncate text-sm font-semibold tracking-tight text-[#111214] dark:text-[#F5F6F8]">
            <span translate="no">natashAI</span> Inspector
          </span>
        </div>

        {runResult && (
          <div className="flex shrink-0 items-center gap-1">
            <a
              href={getExportUrl(runResult.run_id, 'bcf')}
              aria-label="Export BCF 2.1 issue package"
              title="Export BCF 2.1 (.bcfzip)"
              className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:border-[#D0D2CB] hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:border-[#353945] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <Download className="h-3.5 w-3.5" />
              <span>BCF</span>
            </a>
            <a
              href={getExportUrl(runResult.run_id, 'pdf')}
              aria-label="Export annotated redline PDF"
              title="Export annotated redline PDF"
              className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:border-[#D0D2CB] hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:border-[#353945] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <FileText className="h-3.5 w-3.5" />
              <span>PDF</span>
            </a>
            <a
              href={getExportUrl(runResult.run_id, 'xlsx')}
              aria-label="Export Excel QP register"
              title="Export Excel QP register"
              className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:border-[#D0D2CB] hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:border-[#353945] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <FileSpreadsheet className="h-3.5 w-3.5" />
              <span>XLSX</span>
            </a>
          </div>
        )}
      </div>

      {/* Compact Revision & Undo Bar (visible whenever revision > 0) */}
      {revision > 0 && (
        <div
          aria-label="Model revision controls"
          className="flex shrink-0 items-center justify-between gap-2 border-b border-[#067647]/25 bg-[#ECFDF3]/80 dark:border-[#067647]/35 dark:bg-[#0D261C]/75 px-3.5 py-2 text-xs"
        >
          <div className="flex min-w-0 items-center gap-2">
            <span className="inline-flex items-center rounded border border-[#067647]/35 bg-white dark:bg-[#121316] px-1.5 py-0.5 font-mono text-xs font-semibold tabular-nums text-[#067647] dark:text-[#6CE9A6]">
              Rev {revision}
            </span>
            {lastDeltaSummary && (
              <span className="truncate font-mono text-xs tabular-nums text-[#067647] dark:text-[#6CE9A6]">
                {lastDeltaSummary}
              </span>
            )}
          </div>
          <div className="flex shrink-0 items-center gap-1.5">
            {canUndo && (
              <button
                type="button"
                disabled={undoBusy || running}
                aria-label="Undo last remediation"
                onClick={handleUndoClick}
                className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#20232A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
              >
                <RotateCcw className="h-3.5 w-3.5" />
                <span>{undoBusy ? 'Undoing…' : 'Undo'}</span>
              </button>
            )}
            {downloadPatchedUrl && (
              <a
                href={downloadPatchedUrl}
                aria-label={`Download patched .${fileType} model`}
                className="inline-flex items-center gap-1 whitespace-nowrap rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-2 py-1 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-colors duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
              >
                <Download className="h-3.5 w-3.5" />
                <span>Patched .{fileType}</span>
              </a>
            )}
          </div>
        </div>
      )}

      {/* Collapsible 1-Line Execution Trace Strip (auto-collapses once audit finishes) */}
      <div className="shrink-0 border-b border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/70 dark:bg-[#191B20]/60">
        <button
          type="button"
          aria-expanded={traceOpen}
          onClick={() => setTraceOpen((v) => !v)}
          className="flex w-full items-center justify-between gap-2 px-3.5 py-2 text-left text-xs transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#191B20] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF]"
        >
          <span className="flex min-w-0 items-center gap-2">
            <span
              className={`h-2 w-2 shrink-0 rounded-full ${
                running
                  ? 'bg-[#1F5EFF] animate-pulse'
                  : traceList.length > 0
                    ? 'bg-[#067647]'
                    : 'bg-[#6E737D]'
              }`}
              aria-hidden="true"
            />
            <span className="truncate font-medium text-[#111214] dark:text-[#F5F6F8] tabular-nums">
              {running
                ? `Auditing… · ${traceList.length} ${traceList.length === 1 ? 'step' : 'steps'}`
                : traceList.length > 0
                  ? `Audit complete · ${traceList.length} ${traceList.length === 1 ? 'step' : 'steps'}`
                  : 'Agent execution trace'}
            </span>
          </span>
          <span className="flex shrink-0 items-center gap-1 text-xs text-[#6E737D] dark:text-[#7A808D]">
            <span>{traceOpen ? 'Hide' : 'Trace'}</span>
            {traceOpen ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
          </span>
        </button>

        {traceOpen && (
          <div className="scroll-pane max-h-48 overflow-y-auto border-t border-[#E4E5E0] dark:border-[#252830] bg-white/80 dark:bg-[#121316] px-3.5 py-2.5 space-y-2">
            {traceList.length === 0 ? (
              <p className="text-xs text-[#52565E] dark:text-[#A0A6B2]">
                Select Run audit to launch deterministic checks and parallel agency specialists.
              </p>
            ) : (
              traceList.map((ev, i) => (
                <div key={`${ev.timestamp}-${i}`} className="flex items-start gap-2 text-xs">
                  <span
                    className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${
                      ev.status === 'error'
                        ? 'bg-[#D92D20]'
                        : ev.status === 'warning'
                          ? 'bg-[#B54708]'
                          : ev.status === 'running'
                            ? 'bg-[#1F5EFF] animate-pulse'
                            : 'bg-[#067647]'
                    }`}
                  />
                  <div className="min-w-0 leading-snug">
                    <span className="font-semibold text-[#111214] dark:text-[#F5F6F8]">
                      {ev.agent}:{' '}
                    </span>
                    <span className="text-[#52565E] dark:text-[#A0A6B2]">{ev.message}</span>
                  </div>
                </div>
              ))
            )}
          </div>
        )}
      </div>

      {/* 2-Tab Segmented Switcher: Findings | Copilot chat */}
      <div
        role="tablist"
        aria-label="Inspector views"
        className="flex shrink-0 items-center border-b border-[#E4E5E0] dark:border-[#252830] px-3.5"
      >
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'findings'}
          onClick={() => setActiveTab('findings')}
          className={`relative -mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-1 py-2.5 mr-5 text-[13px] font-semibold transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
            activeTab === 'findings'
              ? 'border-[#1F5EFF] text-[#111214] dark:text-[#F5F6F8]'
              : 'border-transparent text-[#52565E] dark:text-[#A0A6B2] hover:text-[#111214] dark:hover:text-[#F5F6F8]'
          }`}
        >
          <span>Findings</span>
          <span className="font-mono text-xs tabular-nums text-[#6E737D] dark:text-[#7A808D]">
            ({allFindings.length})
          </span>
        </button>

        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'chat'}
          onClick={() => setActiveTab('chat')}
          className={`relative -mb-px inline-flex items-center gap-1.5 whitespace-nowrap border-b-2 px-1 py-2.5 text-[13px] font-semibold transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
            activeTab === 'chat'
              ? 'border-[#1F5EFF] text-[#111214] dark:text-[#F5F6F8]'
              : 'border-transparent text-[#52565E] dark:text-[#A0A6B2] hover:text-[#111214] dark:hover:text-[#F5F6F8]'
          }`}
        >
          <MessageSquare className="h-3.5 w-3.5" />
          <span>Copilot chat</span>
          {messages.length > 0 && (
            <span className="rounded-full bg-[#F1F2EF] dark:bg-[#20232A] px-1.5 py-0.5 font-mono text-xs tabular-nums text-[#111214] dark:text-[#F5F6F8]">
              {messages.length}
            </span>
          )}
        </button>
      </div>

      {/* TAB 1: FINDINGS */}
      {activeTab === 'findings' && (
        <div role="tabpanel" className="scroll-pane flex-1 overflow-y-auto">
          {/* Inline Agency Filter Row */}
          {runResult && (
            <div className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] bg-white/95 dark:bg-[#121316]/95 px-3.5 py-2 backdrop-blur-sm">
              <div className="inline-flex items-center rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-[#F1F2EF] dark:bg-[#191B20] p-0.5">
                {(
                  [
                    { key: 'ALL', label: 'All', count: allFindings.length },
                    { key: 'SCDF', label: 'SCDF', count: scdfCount },
                    { key: 'BCA', label: 'BCA', count: bcaCount },
                  ] as const
                ).map((item) => {
                  const active = effectiveAgency === item.key
                  return (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setEffectiveAgency(item.key)}
                      className={`inline-flex items-center gap-1 whitespace-nowrap rounded px-2 py-1 text-xs font-medium tabular-nums transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
                        active
                          ? 'bg-white dark:bg-[#20232A] text-[#111214] dark:text-[#F5F6F8] shadow-sm'
                          : 'text-[#52565E] dark:text-[#A0A6B2] hover:text-[#111214] dark:hover:text-[#F5F6F8]'
                      }`}
                    >
                      <span>{item.label}</span>
                      <span className="font-mono text-xs opacity-75">{item.count}</span>
                    </button>
                  )
                })}
              </div>
              {allFindings.length > 0 ? (
                <button
                  type="button"
                  disabled={proposingBusy || running}
                  aria-label="Propose batch remediation for all open findings"
                  onClick={handleProposeAll}
                  className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-2.5 py-1 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
                >
                  <Wand2 className="h-3.5 w-3.5" />
                  <span>{proposingBusy ? 'Drafting…' : 'Auto-fix all'}</span>
                </button>
              ) : (
                <span className="text-xs font-medium text-[#067647] dark:text-[#6CE9A6]">
                  All clear
                </span>
              )}
            </div>
          )}

          {/* Collapsible Cross-Agency Conflicts Row */}
          {conflictNote && (
            <div className="border-b border-[#E4E5E0] dark:border-[#252830]">
              <button
                type="button"
                aria-expanded={conflictsOpen}
                onClick={() => setConflictsOpen((v) => !v)}
                className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-[13px] font-medium text-[#B54708] dark:text-[#F7B27A] transition-colors duration-150 ease-out hover:bg-[#FEF6EE]/80 dark:hover:bg-[#2B1D12]/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF]"
              >
                <span className="flex items-center gap-2 tabular-nums">
                  <GitCompare className="h-4 w-4 shrink-0" />
                  <span>Cross-agency conflicts ({conflictCount})</span>
                </span>
                {conflictsOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
              </button>
              {conflictsOpen && (
                <div className="border-t border-[#E4E5E0] dark:border-[#252830] bg-[#FEF6EE]/70 dark:bg-[#2B1D12]/60 px-3.5 py-2.5">
                  <p className="text-xs leading-relaxed text-[#7A2E0E] dark:text-[#F9DBAF]">
                    {conflictNote}
                  </p>
                </div>
              )}
            </div>
          )}

          {/* Collapsible Exemptions Row */}
          {exemptions.length > 0 && (
            <div className="border-b border-[#E4E5E0] dark:border-[#252830]">
              <button
                type="button"
                aria-expanded={exemptionsOpen}
                onClick={() => setExemptionsOpen((v) => !v)}
                className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-[13px] font-medium text-[#067647] dark:text-[#6CE9A6] transition-colors duration-150 ease-out hover:bg-[#ECFDF3]/60 dark:hover:bg-[#0D261C]/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF]"
              >
                <span className="flex items-center gap-2 tabular-nums">
                  <ShieldCheck className="h-4 w-4 shrink-0" />
                  <span>Exemptions ({exemptions.length})</span>
                </span>
                {exemptionsOpen ? (
                  <ChevronDown className="h-4 w-4" />
                ) : (
                  <ChevronRight className="h-4 w-4" />
                )}
              </button>
              {exemptionsOpen && (
                <div className="divide-y divide-[#E4E5E0] dark:divide-[#252830] border-t border-[#E4E5E0] dark:border-[#252830] bg-[#ECFDF3]/40 dark:bg-[#0D261C]/40">
                  {exemptions.map((ex) => (
                    <div key={ex.finding_id} className="px-3.5 py-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <span
                          translate="no"
                          className="font-mono text-xs font-semibold text-[#067647] dark:text-[#6CE9A6]"
                        >
                          {ex.clause_id}
                        </span>
                        <button
                          type="button"
                          onClick={() => setDrawerFinding(ex)}
                          className="whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium text-[#067647] dark:text-[#6CE9A6] underline underline-offset-2 transition-colors duration-150 ease-out hover:bg-[#067647]/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                        >
                          Clause
                        </button>
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-[#111214] dark:text-[#F5F6F8]">
                        {ex.summary}
                      </p>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Findings List Separated by Hairlines */}
          {displayedFindings.length > 0 ? (
            <div className="divide-y divide-[#E4E5E0] dark:divide-[#252830]">
              {displayedFindings.map((f, idx) => {
                const tierInfo = TIER_STYLES[f.verification_tier] ?? TIER_STYLES.TIER1_DETERMINISTIC
                const active = selectedFindingId === f.finding_id
                return (
                  <div
                    key={f.finding_id}
                    className={`border-l-2 transition-colors duration-150 ease-out ${
                      active
                        ? 'border-l-[#1F5EFF] bg-[#F1F2EF]/80 dark:bg-[#191B20]'
                        : 'border-l-transparent hover:bg-[#F7F7F5] dark:hover:bg-[#191B20]/60'
                    }`}
                  >
                    <button
                      type="button"
                      onClick={() => handleCardClick(f)}
                      className="block w-full px-3.5 pt-3 pb-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#1F5EFF]"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex min-w-0 items-center gap-2">
                          <span
                            className={`flex h-5 w-5 shrink-0 items-center justify-center rounded-full font-mono text-xs font-semibold tabular-nums text-white ${
                              f.severity === 'CRITICAL'
                                ? 'bg-[#D92D20]'
                                : f.severity === 'WARNING'
                                  ? 'bg-[#B54708]'
                                  : 'bg-[#1F5EFF]'
                            }`}
                          >
                            {idx + 1}
                          </span>
                          <span
                            translate="no"
                            className="truncate font-mono text-xs font-semibold text-[#111214] dark:text-[#F5F6F8]"
                          >
                            {f.clause_id}
                          </span>
                          <span className="shrink-0 font-mono text-xs text-[#6E737D] dark:text-[#7A808D]">
                            {f.agency}
                          </span>
                        </div>
                        <span
                          className={`shrink-0 whitespace-nowrap rounded border px-1.5 py-0.5 text-xs font-medium ${tierInfo.cls}`}
                        >
                          {tierInfo.label}
                        </span>
                      </div>

                      <p className="mt-2 text-sm leading-snug text-[#111214] dark:text-[#F5F6F8]">
                        {f.summary}
                      </p>
                    </button>

                    <div className="flex flex-wrap items-center justify-between gap-2 px-3.5 pb-3 pt-1">
                      <div className="font-mono text-xs tabular-nums">
                        <span className="font-semibold text-[#D92D20] dark:text-[#FDA29B]">
                          {f.measured_value}
                        </span>
                        <span className="mx-1.5 text-[#6E737D] dark:text-[#7A808D]">vs</span>
                        <span className="text-[#52565E] dark:text-[#A0A6B2]">
                          {f.required_threshold}
                        </span>
                      </div>
                      <div className="flex items-center gap-1">
                        {active && (
                          <button
                            type="button"
                            onClick={() => handleAskAboutFinding(f)}
                            className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-[#1F5EFF] dark:text-[#8FB0FF] transition-colors duration-150 ease-out hover:bg-[#1F5EFF]/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                          >
                            <MessageSquare className="h-3.5 w-3.5" />
                            <span>Ask <span translate="no">natashAI</span></span>
                          </button>
                        )}
                        <button
                          type="button"
                          disabled={proposingBusy || running}
                          onClick={() => handleProposeFinding(f)}
                          aria-label={`Propose automated fix for ${f.clause_id}`}
                          className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#111214] dark:border-[#F5F6F8] bg-[#111214] dark:bg-[#F5F6F8] px-2 py-1 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
                        >
                          <Wrench className="h-3.5 w-3.5" />
                          <span>Fix</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => setDrawerFinding(f)}
                          aria-label={`View statutory clause ${f.clause_id}`}
                          className="inline-flex items-center gap-1 whitespace-nowrap rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#20232A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                        >
                          <BookOpen className="h-3.5 w-3.5" />
                          <span>Clause</span>
                        </button>
                      </div>
                    </div>
                  </div>
                )
              })}
            </div>
          ) : (
            <div className="px-4 py-10 text-center">
              <p className="text-sm font-medium text-[#111214] dark:text-[#F5F6F8]">
                {running
                  ? 'Running compliance checks…'
                  : runResult
                    ? 'No findings match the current agency filter.'
                    : 'Run an audit to inspect statutory findings.'}
              </p>
              <p className="mt-1 text-xs text-[#6E737D] dark:text-[#7A808D]">
                Deterministic SCDF and BCA checks will populate here with verbatim clauses.
              </p>
            </div>
          )}
        </div>
      )}

      {/* TAB 2: COPILOT CHAT */}
      {activeTab === 'chat' && (
        <div role="tabpanel" className="flex min-h-0 flex-1 flex-col overflow-hidden">
          {/* Active Finding Context Strip */}
          {selectedFinding && (
            <div className="flex shrink-0 items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-3.5 py-2 text-xs">
              <div className="min-w-0 truncate">
                <span className="text-[#6E737D] dark:text-[#7A808D]">Focused: </span>
                <span
                  translate="no"
                  className="font-mono font-semibold text-[#111214] dark:text-[#F5F6F8]"
                >
                  {selectedFinding.clause_id}
                </span>
                <span className="text-[#52565E] dark:text-[#A0A6B2]">
                  {' '}
                  · {selectedFinding.measured_value}
                </span>
              </div>
              <button
                type="button"
                onClick={() => setDrawerFinding(selectedFinding)}
                className="shrink-0 whitespace-nowrap font-medium text-[#1F5EFF] dark:text-[#8FB0FF] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] rounded"
              >
                Clause
              </button>
            </div>
          )}

          {/* Conversation Messages */}
          <div
            ref={chatScrollRef}
            className="scroll-pane min-h-0 flex-1 overflow-y-auto px-3.5 py-3.5 space-y-3"
          >
            {messages.length === 0 ? (
              <div className="space-y-3 pt-2">
                <div>
                  <p className="text-sm font-semibold text-[#111214] dark:text-[#F5F6F8]">
                    What-If compliance copilot
                  </p>
                  <p className="mt-1 text-xs leading-relaxed text-[#52565E] dark:text-[#A0A6B2]">
                    Test design changes, resolve SCDF vs BCA conflicts, or explore clause-grounded remediation paths.
                  </p>
                </div>

                {runResult && (
                  <div className="space-y-1.5 pt-1">
                    <div className="text-xs font-medium text-[#6E737D] dark:text-[#7A808D]">
                      Suggested prompts
                    </div>
                    {QUICK_PROMPTS.map((q) => (
                      <button
                        key={q}
                        type="button"
                        disabled={chatBusy || proposingBusy}
                        onClick={() => handleAsk(q)}
                        className="block w-full rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-3 py-2 text-left text-[13px] font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:border-[#D0D2CB] hover:bg-[#F1F2EF] dark:hover:border-[#353945] dark:hover:bg-[#20232A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              messages.map((m) => {
                const prop = m.proposal
                const selectedIds = prop ? selectedOpsByProposal[prop.proposal_id] ?? [] : []
                const isApplying = Boolean(prop && applyingProposalId === prop.proposal_id)
                return (
                  <div
                    key={m.id}
                    className={`rounded-lg px-3.5 py-2.5 text-sm leading-relaxed whitespace-pre-line ${
                      m.role === 'user'
                        ? 'ml-6 bg-[#111214] text-white dark:bg-[#F5F6F8] dark:text-[#0B0C0E]'
                        : 'mr-1 border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] text-[#111214] dark:text-[#F5F6F8]'
                    }`}
                  >
                    {m.role === 'assistant' && m.modelUsed && (
                      <div className="mb-1.5 flex items-center justify-between gap-2 whitespace-normal">
                        <span
                          translate="no"
                          className="inline-flex items-center rounded border border-[#E4E5E0] dark:border-[#353945] bg-white dark:bg-[#20232A] px-1.5 py-0.5 font-mono text-xs text-[#52565E] dark:text-[#A0A6B2]"
                        >
                          {m.modelUsed}
                        </span>
                      </div>
                    )}
                    {m.text}
                    {m.citedClauses && m.citedClauses.length > 0 && (
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {m.citedClauses.map((cid) => (
                          <span
                            key={cid}
                            translate="no"
                            className="rounded border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2 py-0.5 font-mono text-xs text-[#111214] dark:text-[#F5F6F8]"
                          >
                            {cid}
                          </span>
                        ))}
                      </div>
                    )}

                    {/* Interactive Remediation Diff & Apply Card */}
                    {prop && prop.operations.length > 0 && !m.dismissed && (
                      <div className="mt-3 overflow-hidden rounded-lg border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#121316] whitespace-normal">
                        <div className="flex items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/90 dark:bg-[#191B20]/90 px-3 py-2">
                          <span className="truncate text-xs font-semibold text-[#111214] dark:text-[#F5F6F8]">
                            {prop.title}
                          </span>
                          <span className="shrink-0 rounded border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#20232A] px-1.5 py-0.5 font-mono text-xs uppercase text-[#52565E] dark:text-[#A0A6B2]">
                            {prop.file_format}
                          </span>
                        </div>

                        <div className="max-h-60 overflow-y-auto scroll-pane divide-y divide-[#E4E5E0] dark:divide-[#252830]">
                          {prop.operations.map((op) => {
                            const checked = selectedIds.includes(op.op_id)
                            const locked = Boolean(m.appliedResult) || isApplying
                            return (
                              <label
                                key={op.op_id}
                                className={`flex items-start gap-2.5 px-3 py-2.5 text-xs ${
                                  locked ? 'opacity-80' : 'cursor-pointer hover:bg-[#F7F7F5] dark:hover:bg-[#191B20]/60'
                                }`}
                              >
                                <input
                                  type="checkbox"
                                  aria-label={`Select patch ${op.target_name} (${op.clause_id})`}
                                  checked={checked}
                                  disabled={locked || !op.auto_applicable}
                                  onChange={() => toggleProposalOp(prop.proposal_id, op.op_id)}
                                  className="sr-only"
                                />
                                <span
                                  aria-hidden="true"
                                  className={`mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded border transition-colors duration-150 ease-out ${
                                    checked
                                      ? 'border-[#111214] bg-[#111214] text-white dark:border-[#F5F6F8] dark:bg-[#F5F6F8] dark:text-[#0B0C0E]'
                                      : 'border-[#D0D2CB] dark:border-[#353945] bg-transparent'
                                  }`}
                                >
                                  {checked && <Check className="h-3 w-3 stroke-[2.5]" />}
                                </span>
                                <div className="min-w-0 flex-1 space-y-1">
                                  <div className="flex flex-wrap items-center justify-between gap-1.5">
                                    <span className="font-semibold text-[#111214] dark:text-[#F5F6F8]">
                                      {op.target_name}
                                    </span>
                                    <span
                                      translate="no"
                                      className="font-mono text-xs text-[#6E737D] dark:text-[#7A808D]"
                                    >
                                      {op.clause_id}
                                    </span>
                                  </div>
                                  <div className="text-xs text-[#52565E] dark:text-[#A0A6B2]">
                                    {op.field_label}
                                  </div>
                                  <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs tabular-nums">
                                    <span className="line-through text-[#D92D20]/85 dark:text-[#FDA29B]/85">
                                      {op.before_value}
                                    </span>
                                    <span className="text-[#6E737D] dark:text-[#7A808D]">→</span>
                                    <span className="font-semibold text-[#067647] dark:text-[#6CE9A6]">
                                      {op.after_value}
                                    </span>
                                  </div>
                                </div>
                              </label>
                            )
                          })}
                        </div>

                        <div className="flex items-center justify-between gap-2 border-t border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/70 dark:bg-[#191B20]/70 px-3 py-2">
                          {m.appliedResult ? (
                            <div className="flex w-full items-center justify-between gap-2">
                              <span className="inline-flex items-center gap-1.5 font-mono text-xs font-semibold tabular-nums text-[#067647] dark:text-[#6CE9A6]">
                                <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                                <span>
                                  Applied · Findings: {m.appliedResult.beforeCount} to{' '}
                                  {m.appliedResult.afterCount}
                                </span>
                              </span>
                              <button
                                type="button"
                                onClick={() => setActiveTab('findings')}
                                className="whitespace-nowrap text-xs font-medium text-[#1F5EFF] dark:text-[#8FB0FF] hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] rounded"
                              >
                                View findings
                              </button>
                            </div>
                          ) : (
                            <>
                              <button
                                type="button"
                                disabled={isApplying || selectedIds.length === 0}
                                aria-label={`Apply ${selectedIds.length} remediation edits and re-audit`}
                                onClick={() => handleApplyCard(m.id, prop)}
                                className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-3 py-1.5 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-45"
                              >
                                <Wand2 className="h-3.5 w-3.5" />
                                <span>
                                  {isApplying
                                    ? 'Applying…'
                                    : `Apply & re-audit (${selectedIds.length})`}
                                </span>
                              </button>
                              <button
                                type="button"
                                disabled={isApplying}
                                aria-label="Dismiss remediation proposal"
                                onClick={() => handleDismissCard(m.id)}
                                className="whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#20232A] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-45"
                              >
                                Dismiss
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                )
              })
            )}
            {(chatBusy || proposingBusy) && (
              <div className="mr-2 rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-3.5 py-2.5 text-xs text-[#52565E] dark:text-[#A0A6B2]">
                {proposingBusy ? 'Drafting deterministic model patches…' : 'Reviewing statutory clauses…'}
              </div>
            )}
          </div>

          {/* Chat Composer */}
          <div className="shrink-0 border-t border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/70 dark:bg-[#121316] p-3">
            {runResult && messages.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-1.5">
                {QUICK_PROMPTS.map((q) => (
                  <button
                    key={q}
                    type="button"
                    disabled={chatBusy || proposingBusy}
                    onClick={() => handleAsk(q)}
                    className="rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:border-[#D0D2CB] hover:text-[#111214] dark:hover:border-[#353945] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                  >
                    {q}
                  </button>
                ))}
              </div>
            )}
            <form
              onSubmit={(e) => {
                e.preventDefault()
                void handleAsk()
              }}
              className="flex items-center gap-2"
            >
              <label htmlFor="copilot-chat-input" className="sr-only">
                Ask natashAI a What-If or remediation question
              </label>
              <input
                id="copilot-chat-input"
                type="text"
                value={chatInput}
                disabled={!runResult || chatBusy}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder={
                  runResult
                    ? 'Ask natashAI a What-If question…'
                    : 'Run an audit first to unlock chat…'
                }
                className="flex-1 rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-3 py-2 text-[13px] text-[#111214] dark:text-[#F5F6F8] placeholder:text-[#6E737D] dark:placeholder:text-[#7A808D] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25 disabled:opacity-60"
              />
              <button
                type="submit"
                aria-label="Send message"
                disabled={!runResult || chatBusy || !chatInput.trim()}
                className="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-[#111214] dark:bg-[#F5F6F8] text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-40"
              >
                <Send className="h-4 w-4" />
              </button>
            </form>
          </div>
        </div>
      )}

      {/* Slide-Over Verbatim Statutory Clause Drawer */}
      {drawerFinding && (
        <div
          role="dialog"
          aria-modal="true"
          aria-label={`Statutory clause ${drawerFinding.clause_id}`}
          className="absolute inset-0 z-30 flex flex-col bg-white dark:bg-[#121316]"
        >
          <div className="flex shrink-0 items-start justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] px-4 py-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span
                  translate="no"
                  className="font-mono text-sm font-semibold text-[#111214] dark:text-[#F5F6F8]"
                >
                  {drawerFinding.clause_id}
                </span>
                <span className="rounded border border-[#E4E5E0] dark:border-[#252830] bg-[#F1F2EF] dark:bg-[#191B20] px-1.5 py-0.5 font-mono text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]">
                  {drawerFinding.agency}
                </span>
              </div>
              <p className="mt-0.5 text-xs text-[#52565E] dark:text-[#A0A6B2]">
                {drawerFinding.code_edition}
              </p>
            </div>
            <button
              type="button"
              aria-label="Close statutory clause drawer"
              onClick={() => setDrawerFinding(null)}
              className="rounded-md p-1.5 text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="scroll-pane flex-1 overflow-y-auto p-4 space-y-5">
            {/* Measured vs Required Strip */}
            <div className="grid grid-cols-2 divide-x divide-[#E4E5E0] dark:divide-[#252830] rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20]">
              <div className="p-3">
                <div className="text-xs text-[#6E737D] dark:text-[#7A808D]">Measured</div>
                <div className="mt-1 font-mono text-sm font-semibold tabular-nums text-[#D92D20] dark:text-[#FDA29B]">
                  {drawerFinding.measured_value}
                </div>
              </div>
              <div className="p-3">
                <div className="text-xs text-[#6E737D] dark:text-[#7A808D]">Required</div>
                <div className="mt-1 font-mono text-sm font-semibold tabular-nums text-[#111214] dark:text-[#F5F6F8]">
                  {drawerFinding.required_threshold}
                </div>
              </div>
            </div>

            {/* Verbatim Statutory Text */}
            <div>
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  Verbatim statutory text
                </span>
                {drawerFinding.clause_checksum && (
                  <span className="font-mono text-xs tabular-nums text-[#067647] dark:text-[#6CE9A6]">
                    sha:{drawerFinding.clause_checksum}
                  </span>
                )}
              </div>
              <blockquote className="rounded-r-lg border-l-2 border-[#1F5EFF] bg-[#F7F7F5] dark:bg-[#191B20] p-3.5 text-sm leading-relaxed text-[#111214] dark:text-[#F5F6F8]">
                {drawerFinding.verbatim_quote}
              </blockquote>
            </div>

            {/* Remediation Options */}
            {drawerFinding.suggested_fixes.length > 0 && (
              <div>
                <div className="mb-2 text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  Actionable remediation options
                </div>
                <ul className="divide-y divide-[#E4E5E0] dark:divide-[#252830] rounded-lg border border-[#E4E5E0] dark:border-[#252830]">
                  {drawerFinding.suggested_fixes.map((fx, i) => (
                    <li
                      key={i}
                      className="flex items-start gap-2.5 p-3 text-sm leading-snug text-[#111214] dark:text-[#F5F6F8]"
                    >
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-[#067647] dark:text-[#6CE9A6]" />
                      <span>{fx}</span>
                    </li>
                  ))}
                </ul>
              </div>
            )}

            {/* Linked Model Elements */}
            {drawerFinding.element_refs.length > 0 && (
              <div>
                <div className="mb-2 text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  Linked model elements
                </div>
                <div className="divide-y divide-[#E4E5E0] dark:divide-[#252830] rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20]">
                  {drawerFinding.element_refs.map((r, i) => (
                    <div key={i} className="px-3 py-2 font-mono text-xs">
                      <div className="font-semibold text-[#111214] dark:text-[#F5F6F8]">
                        {r.element_name || r.element_type || 'Element'}
                      </div>
                      {r.ifc_guid && (
                        <div className="mt-0.5 text-[#52565E] dark:text-[#A0A6B2]">
                          IfcGuid: {r.ifc_guid}
                        </div>
                      )}
                      {r.dxf_handle && (
                        <div className="mt-0.5 text-[#52565E] dark:text-[#A0A6B2]">
                          DXF handle: {r.dxf_handle}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>

          {/* Drawer Footer Quick Actions */}
          <div className="flex shrink-0 items-center gap-2 border-t border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-4 py-3">
            <button
              type="button"
              disabled={proposingBusy || running}
              onClick={() => handleProposeFinding(drawerFinding)}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-3 py-2 text-[13px] font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
            >
              <Wrench className="h-4 w-4" />
              <span>Propose fix</span>
            </button>
            <button
              type="button"
              onClick={() => handleAskAboutFinding(drawerFinding)}
              className="inline-flex items-center justify-center gap-1.5 rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-3 py-2 text-[13px] font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#262A33] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <MessageSquare className="h-4 w-4" />
              <span>Ask</span>
            </button>
          </div>
        </div>
      )}
    </div>
  )
}
