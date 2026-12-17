import React, { useEffect, useState } from 'react'
import { Eye, EyeOff, KeyRound, Lock, Trash2, X } from 'lucide-react'
import type {
  ByokSessionSettings,
  EnvProvidersConfigured,
  LLMProvider,
  ThinkingLevel,
} from '../types'

interface ModelSettingsModalProps {
  open: boolean
  activeProvider: LLMProvider
  thinkingLevel: ThinkingLevel
  byok: ByokSessionSettings
  envConfigured: EnvProvidersConfigured
  onClose: () => void
  onSave: (nextByok: ByokSessionSettings, nextThinking: ThinkingLevel) => void
  onClearKeys: () => void
}

const PROVIDER_TABS: Array<{ id: LLMProvider; label: string }> = [
  { id: 'gemini', label: 'Google Gemini' },
  { id: 'anthropic', label: 'Anthropic Claude' },
  { id: 'openai_compatible', label: 'OpenAI / Custom' },
]

const THINKING_LEVELS: Array<{ id: ThinkingLevel; label: string; hint: string }> = [
  { id: 'low', label: 'Low', hint: 'Fast checks' },
  { id: 'medium', label: 'Medium', hint: 'Balanced' },
  { id: 'high', label: 'High', hint: 'Deep reasoning' },
]

export const ModelSettingsModal: React.FC<ModelSettingsModalProps> = ({
  open,
  activeProvider,
  thinkingLevel,
  byok,
  envConfigured,
  onClose,
  onSave,
  onClearKeys,
}) => {
  const [tab, setTab] = useState<LLMProvider>(activeProvider)
  const [draft, setDraft] = useState<ByokSessionSettings>(byok)
  const [draftThinking, setDraftThinking] = useState<ThinkingLevel>(thinkingLevel)
  const [showKey, setShowKey] = useState(false)

  useEffect(() => {
    if (!open) return
    setTab(activeProvider)
    setDraft(byok)
    setDraftThinking(thinkingLevel)
    setShowKey(false)
  }, [open, activeProvider, byok, thinkingLevel])

  useEffect(() => {
    if (!open) return
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, onClose])

  if (!open) return null

  const getServerStatus = (provider: LLMProvider): { configured: boolean; text: string } => {
    if (provider === 'gemini') {
      if (envConfigured.gemini) return { configured: true, text: 'Server key active' }
      if (envConfigured.vertex_ai) return { configured: true, text: 'Vertex AI active' }
      return { configured: false, text: 'Enter BYOK key' }
    }
    if (provider === 'anthropic') {
      return envConfigured.anthropic
        ? { configured: true, text: 'Server key active' }
        : { configured: false, text: 'Enter BYOK key' }
    }
    return envConfigured.openai_compatible
      ? { configured: true, text: 'Server key active' }
      : { configured: false, text: 'Enter BYOK key' }
  }

  const activeStatus = getServerStatus(tab)

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()
    onSave(draft, draftThinking)
    onClose()
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="model-settings-title"
    >
      <div
        className="fixed inset-0 bg-[#111214]/45 backdrop-blur-[1px]"
        onClick={onClose}
        aria-hidden="true"
      />
      <div className="relative z-10 flex max-h-[90dvh] w-full max-w-lg flex-col overflow-hidden rounded-xl border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#121316] shadow-2xl">
        {/* Modal Header */}
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[#E4E5E0] dark:border-[#252830] px-5 py-3.5">
          <div className="flex items-center gap-2.5">
            <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] text-[#111214] dark:text-[#F5F6F8]">
              <KeyRound className="h-4 w-4" />
            </span>
            <div>
              <h2
                id="model-settings-title"
                className="text-sm font-semibold text-[#111214] dark:text-[#F5F6F8]"
              >
                AI Provider Keys & Reasoning
              </h2>
              <p className="text-xs text-[#6E737D] dark:text-[#7A808D]">
                Bring your own key (BYOK) or rely on server environment credentials
              </p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Close AI provider settings"
            onClick={onClose}
            className="rounded-md p-1.5 text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Modal Body */}
        <form onSubmit={handleSubmit} className="flex min-h-0 flex-1 flex-col">
          <div className="scroll-pane min-h-0 flex-1 overflow-y-auto px-5 py-4 space-y-4">
            {/* Privacy Guarantee Banner */}
            <div className="flex items-start gap-2.5 rounded-lg border border-[#067647]/30 bg-[#ECFDF3]/75 dark:border-[#067647]/40 dark:bg-[#0D261C]/70 px-3 py-2.5 text-xs text-[#067647] dark:text-[#6CE9A6]">
              <Lock className="mt-0.5 h-3.5 w-3.5 shrink-0" />
              <p className="leading-snug">
                Keys stay in browser session memory only and are sent directly per request. Never saved to disk or Git.
              </p>
            </div>

            {/* Provider Segmented Tabs */}
            <div
              role="tablist"
              aria-label="AI provider configuration"
              className="grid grid-cols-3 gap-1 rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F1F2EF] dark:bg-[#191B20] p-1"
            >
              {PROVIDER_TABS.map((item) => {
                const selected = tab === item.id
                const st = getServerStatus(item.id)
                const hasByok =
                  item.id === 'gemini'
                    ? Boolean(draft.geminiApiKey.trim())
                    : item.id === 'anthropic'
                      ? Boolean(draft.anthropicApiKey.trim())
                      : Boolean(draft.openaiApiKey.trim())
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => {
                      setTab(item.id)
                      setShowKey(false)
                    }}
                    className={`flex items-center justify-center gap-1.5 rounded-md px-2 py-1.5 text-xs font-medium transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
                      selected
                        ? 'bg-white dark:bg-[#20232A] text-[#111214] dark:text-[#F5F6F8] shadow-sm'
                        : 'text-[#52565E] dark:text-[#A0A6B2] hover:text-[#111214] dark:hover:text-[#F5F6F8]'
                    }`}
                  >
                    <span
                      className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                        hasByok || st.configured ? 'bg-[#067647]' : 'bg-[#9CA3AF] dark:bg-[#52565E]'
                      }`}
                      aria-hidden="true"
                    />
                    <span className="truncate">{item.label}</span>
                  </button>
                )
              })}
            </div>

            {/* Active Provider Configuration Panel */}
            <div className="space-y-3 rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/65 dark:bg-[#191B20]/60 p-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  {tab === 'gemini'
                    ? 'Google Gemini API Key'
                    : tab === 'anthropic'
                      ? 'Anthropic Claude API Key'
                      : 'OpenAI / Custom API Credentials'}
                </span>
                <span
                  className={`whitespace-nowrap rounded border px-2 py-0.5 font-mono text-xs font-medium ${
                    activeStatus.configured
                      ? 'border-[#067647]/30 bg-[#ECFDF3] text-[#067647] dark:border-[#067647]/40 dark:bg-[#0D261C] dark:text-[#6CE9A6]'
                      : 'border-[#D0D2CB] bg-white text-[#52565E] dark:border-[#353945] dark:bg-[#20232A] dark:text-[#A0A6B2]'
                  }`}
                >
                  {activeStatus.text}
                </span>
              </div>

              <div>
                <label
                  htmlFor="provider-api-key-input"
                  className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
                >
                  API key (optional override if server key is active)
                </label>
                <div className="relative flex items-center">
                  <input
                    id="provider-api-key-input"
                    type={showKey ? 'text' : 'password'}
                    autoComplete="off"
                    spellCheck={false}
                    value={
                      tab === 'gemini'
                        ? draft.geminiApiKey
                        : tab === 'anthropic'
                          ? draft.anthropicApiKey
                          : draft.openaiApiKey
                    }
                    onChange={(e) => {
                      const val = e.target.value
                      setDraft((prev) =>
                        tab === 'gemini'
                          ? { ...prev, geminiApiKey: val }
                          : tab === 'anthropic'
                            ? { ...prev, anthropicApiKey: val }
                            : { ...prev, openaiApiKey: val }
                      )
                    }}
                    placeholder={
                      tab === 'gemini'
                        ? 'AIza...'
                        : tab === 'anthropic'
                          ? 'sk-ant-...'
                          : 'sk-...'
                    }
                    className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] pl-3 pr-9 py-2 font-mono text-xs text-[#111214] dark:text-[#F5F6F8] placeholder:text-[#6E737D] dark:placeholder:text-[#7A808D] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
                  />
                  <button
                    type="button"
                    aria-label={showKey ? 'Hide API key' : 'Show API key'}
                    onClick={() => setShowKey((s) => !s)}
                    className="absolute right-2 rounded p-1 text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:text-[#111214] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                  >
                    {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                  </button>
                </div>
              </div>

              {tab === 'openai_compatible' && (
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1">
                  <div>
                    <label
                      htmlFor="openai-base-url-input"
                      className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
                    >
                      Base URL
                    </label>
                    <input
                      id="openai-base-url-input"
                      type="url"
                      value={draft.openaiBaseUrl}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, openaiBaseUrl: e.target.value }))
                      }
                      placeholder="https://api.openai.com/v1"
                      className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2.5 py-1.5 font-mono text-xs text-[#111214] dark:text-[#F5F6F8] placeholder:text-[#6E737D] dark:placeholder:text-[#7A808D] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
                    />
                  </div>
                  <div>
                    <label
                      htmlFor="openai-custom-model-input"
                      className="mb-1 block text-xs font-medium text-[#52565E] dark:text-[#A0A6B2]"
                    >
                      Custom model ID
                    </label>
                    <input
                      id="openai-custom-model-input"
                      type="text"
                      value={draft.openaiCustomModelId}
                      onChange={(e) =>
                        setDraft((prev) => ({ ...prev, openaiCustomModelId: e.target.value }))
                      }
                      placeholder="gpt-5"
                      className="w-full rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2.5 py-1.5 font-mono text-xs text-[#111214] dark:text-[#F5F6F8] placeholder:text-[#6E737D] dark:placeholder:text-[#7A808D] focus:border-[#1F5EFF] focus:outline-none focus:ring-2 focus:ring-[#1F5EFF]/25"
                    />
                  </div>
                </div>
              )}
            </div>

            {/* Gemini 4 Neon / Carbon Thinking Effort */}
            <div className="space-y-2 border-t border-[#E4E5E0] dark:border-[#252830] pt-3.5">
              <div className="flex items-center justify-between gap-2">
                <span className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
                  Gemini 4 Thinking Effort
                </span>
                <span className="font-mono text-xs text-[#6E737D] dark:text-[#7A808D]">
                  Carbon / Neon / Hydrogen
                </span>
              </div>
              <div
                role="group"
                aria-label="Gemini 4 thinking effort"
                className="grid grid-cols-3 gap-2"
              >
                {THINKING_LEVELS.map((lvl) => {
                  const active = draftThinking === lvl.id
                  return (
                    <button
                      key={lvl.id}
                      type="button"
                      aria-pressed={active}
                      onClick={() => setDraftThinking(lvl.id)}
                      className={`rounded-lg border px-3 py-2 text-left transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
                        active
                          ? 'border-[#1F5EFF] bg-[#F1F5FF] dark:bg-[#141D33] text-[#111214] dark:text-[#F5F6F8]'
                          : 'border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] text-[#52565E] dark:text-[#A0A6B2] hover:border-[#D0D2CB] dark:hover:border-[#353945]'
                      }`}
                    >
                      <div className="text-xs font-semibold">{lvl.label}</div>
                      <div className="mt-0.5 text-xs opacity-80">{lvl.hint}</div>
                    </button>
                  )
                })}
              </div>
            </div>
          </div>

          {/* Modal Footer */}
          <div className="flex shrink-0 items-center justify-between gap-2 border-t border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5] dark:bg-[#191B20] px-5 py-3">
            <button
              type="button"
              onClick={() => {
                setDraft({
                  geminiApiKey: '',
                  anthropicApiKey: '',
                  openaiApiKey: '',
                  openaiBaseUrl: 'https://api.openai.com/v1',
                  openaiCustomModelId: 'gpt-5',
                })
                onClearKeys()
              }}
              className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium text-[#D92D20] dark:text-[#FDA29B] transition-colors duration-150 ease-out hover:bg-[#FEF3F2] dark:hover:bg-[#2C1514] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <Trash2 className="h-3.5 w-3.5" />
              <span>Clear session keys</span>
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-3 py-1.5 text-xs font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#262A33] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
              >
                Cancel
              </button>
              <button
                type="submit"
                className="rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-3.5 py-1.5 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-[background-color,transform] duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
              >
                Save settings
              </button>
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
