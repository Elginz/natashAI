/**
 * Unified Host Bridge decoupling ComplianceChat.tsx from the active canvas host.
 *
 * - Phase 1 (Standalone Browser): dispatches focus/selection callbacks directly
 *   to Viewer2D and Viewer3D in React state.
 * - Phase 2 (Embedded Revit / AutoCAD WebView2 pane via ?mode=plugin): forwards
 *   structured selection payloads to window.chrome.webview.postMessage(...) so
 *   native Revit ExternalEvent or AutoCAD Editor.SetCurrentView zooms straight
 *   to the failing IfcGuid or coordinate.
 */
import type { ComplianceFinding, ElementRef, RemediationProposal } from '../types'

declare global {
  interface Window {
    chrome?: {
      webview?: {
        postMessage: (message: unknown) => void
        addEventListener?: (type: string, listener: (ev: { data: unknown }) => void) => void
      }
    }
  }
}

export interface FocusPayload {
  findingId: string
  clauseId: string
  agency: string
  elementRefs: ElementRef[]
  ifcGuids: string[]
  dxfHandles: string[]
  worldPointMm?: number[] | null
}

type FocusListener = (payload: FocusPayload) => void

class HostBridge {
  private listeners: Set<FocusListener> = new Set()

  public isPluginMode(): boolean {
    if (typeof window === 'undefined') return false
    const params = new URLSearchParams(window.location.search)
    return params.get('mode') === 'plugin' || Boolean(window.chrome?.webview)
  }

  public onFocusFinding(listener: FocusListener): () => void {
    this.listeners.add(listener)
    return () => {
      this.listeners.delete(listener)
    }
  }

  public focusFinding(finding: ComplianceFinding): void {
    const ifcGuids = finding.element_refs
      .map((r) => r.ifc_guid)
      .filter((g): g is string => Boolean(g))
    const dxfHandles = finding.element_refs
      .map((r) => r.dxf_handle)
      .filter((h): h is string => Boolean(h))
    const worldPointMm =
      finding.element_refs.find((r) => r.point_world_mm)?.point_world_mm ?? null

    const payload: FocusPayload = {
      findingId: finding.finding_id,
      clauseId: finding.clause_id,
      agency: finding.agency,
      elementRefs: finding.element_refs,
      ifcGuids,
      dxfHandles,
      worldPointMm,
    }

    // Phase 2 WebView2 native bridge (Revit DockablePane / AutoCAD PaletteSet)
    if (typeof window !== 'undefined' && window.chrome?.webview?.postMessage) {
      window.chrome.webview.postMessage({
        type: 'NATASHAI_FOCUS_ELEMENT',
        payload,
      })
    }

    // Phase 1 Browser 2D/3D Viewer subscribers
    this.listeners.forEach((fn) => fn(payload))
  }

  public requestNativeExport(): void {
    if (typeof window !== 'undefined' && window.chrome?.webview?.postMessage) {
      window.chrome.webview.postMessage({
        type: 'NATASHAI_REQUEST_MODEL_SYNC',
      })
    }
  }

  public applyRevitPatch(proposal: RemediationProposal, selectedOpIds: string[]): void {
    const selectedSet = new Set(selectedOpIds)
    const operations = proposal.operations.filter((op) => selectedSet.has(op.op_id))
    if (typeof window !== 'undefined' && window.chrome?.webview?.postMessage) {
      window.chrome.webview.postMessage({
        type: 'NATASHAI_APPLY_PATCH',
        payload: {
          proposalId: proposal.proposal_id,
          runId: proposal.run_id,
          projectId: proposal.project_id,
          fileFormat: proposal.file_format,
          operations,
        },
      })
    }
  }
}

export const hostBridge = new HostBridge()
