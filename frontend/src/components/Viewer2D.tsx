import React, { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Crosshair,
  Grid2x2,
  Layers,
  Maximize2,
  Ruler,
  ZoomIn,
  ZoomOut,
} from 'lucide-react'
import type {
  CanonicalBuildingGraph,
  ComplianceFinding,
  TravelPathOverlay,
  ViewportScaleBox,
} from '../types'

interface Viewer2DProps {
  cbg: CanonicalBuildingGraph
  findings: ComplianceFinding[]
  travelPaths: TravelPathOverlay[]
  selectedFindingId: string | null
  darkMode?: boolean
  onSelectFinding: (finding: ComplianceFinding) => void
  onCalibrateViewport: (payload: {
    viewport_id: string
    page_num: number
    point_a_norm: [number, number]
    point_b_norm: [number, number]
    known_distance_mm: number
  }) => Promise<void>
  onConfirmDxfLayers: (mapping: Record<string, string>) => Promise<void>
}

const ROOM_FILL_LIGHT: Record<string, string> = {
  corridor: '#ECEEE8',
  accessible_washroom: '#E6EFFA',
  washroom: '#EBF2FA',
  staircase: '#F5EFE2',
  server_room: '#E8F3EC',
  meeting_room: '#F2F3EE',
  office: '#FFFFFF',
  general: '#FAFAF8',
}

const ROOM_FILL_DARK: Record<string, string> = {
  corridor: '#1A1D24',
  accessible_washroom: '#152033',
  washroom: '#161F2E',
  staircase: '#241F17',
  server_room: '#14231C',
  meeting_room: '#191C22',
  office: '#14161B',
  general: '#13151A',
}

const SEV_COLOR: Record<string, string> = {
  CRITICAL: '#D92D20',
  WARNING: '#B54708',
  INFO: '#1F5EFF',
  PASS: '#067647',
}

export const Viewer2D: React.FC<Viewer2DProps> = ({
  cbg,
  findings,
  travelPaths,
  selectedFindingId,
  darkMode = false,
  onSelectFinding,
  onCalibrateViewport,
  onConfirmDxfLayers,
}) => {
  const [zoom, setZoom] = useState(1)
  const [pan, setPan] = useState({ x: 0, y: 0 })
  const [svgPanMm, setSvgPanMm] = useState({ x: 0, y: 0 })
  const [stageSize, setStageSize] = useState({ w: 960, h: 640 })
  const [dragging, setDragging] = useState(false)
  const stageRef = useRef<HTMLDivElement | null>(null)
  const dragStart = useRef({ x: 0, y: 0, panX: 0, panY: 0, mmPerPx: 1 })

  // PDF 2-point scale calibration state
  const [calibratingVp, setCalibratingVp] = useState<string | null>(null)
  const [pointA, setPointA] = useState<[number, number] | null>(null)
  const [pointB, setPointB] = useState<[number, number] | null>(null)
  const [knownMm, setKnownMm] = useState<string>('10000')
  const [calBusy, setCalBusy] = useState(false)

  // DXF layer mapper state
  const [showLayerMapper, setShowLayerMapper] = useState(false)
  const [draftLayerMap, setDraftLayerMap] = useState<Record<string, string>>(
    cbg.dxf_audit?.layer_mapping ?? {}
  )
  const [layerBusy, setLayerBusy] = useState(false)

  // Track drafting stage pixel dimensions so SVG viewBox pan/zoom maps 1:1 to screen pixels
  useEffect(() => {
    const el = stageRef.current
    if (!el) return
    const updateSize = () => {
      const rect = el.getBoundingClientRect()
      if (rect.width > 0 && rect.height > 0) {
        setStageSize({ w: rect.width, h: rect.height })
      }
    }
    updateSize()
    const observer = new ResizeObserver(updateSize)
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  // Reset viewport pan/zoom & transient drawers when switching projects
  useEffect(() => {
    setZoom(1)
    setPan({ x: 0, y: 0 })
    setSvgPanMm({ x: 0, y: 0 })
    setCalibratingVp(null)
    setPointA(null)
    setPointB(null)
    setShowLayerMapper(false)
    setDraftLayerMap(cbg.dxf_audit?.layer_mapping ?? {})
  }, [cbg.project_id, cbg.dxf_audit?.layer_mapping])

  const storey = cbg.storeys[0]
  const isPdfMode = (cbg.file_type === 'pdf' || cbg.file_type === 'png') && cbg.pdf_pages.length > 0
  const page1 = isPdfMode ? cbg.pdf_pages[0] : null

  const svgViewport = useMemo(() => {
    if (!storey) {
      return {
        bMinX: 0,
        bMinY: 0,
        bMaxX: 24000,
        bMaxY: 14000,
        vbX: -2400,
        vbY: -1400,
        vbW: 28800,
        vbH: 17600,
        scaleBarMm: 5000,
        padBottom: 2200,
      }
    }
    const [bMinX, bMinY, bMaxX, bMaxY] = storey.bounds_mm
    const bw = Math.max(4000, bMaxX - bMinX)
    const bh = Math.max(4000, bMaxY - bMinY)
    const padX = Math.round(bw * 0.1)
    const padTop = Math.round(bh * 0.1)
    const padBottom = Math.round(bh * 0.17)
    const scaleBarMm = bw < 11000 ? 2000 : 5000
    return {
      bMinX,
      bMinY,
      bMaxX,
      bMaxY,
      vbX: bMinX - padX,
      vbY: bMinY - padTop,
      vbW: bw + padX * 2,
      vbH: bh + padTop + padBottom,
      scaleBarMm,
      padBottom,
    }
  }, [storey])

  // Flip Y for architectural world coordinates (Y-up in BIM/CAD -> Y-down in SVG)
  const toSvgY = (worldY: number) => svgViewport.bMaxY - worldY + svgViewport.bMinY

  const baseMmPerPx = useMemo(() => {
    const w = Math.max(1, stageSize.w)
    const h = Math.max(1, stageSize.h)
    return Math.max(svgViewport.vbW / w, svgViewport.vbH / h)
  }, [svgViewport.vbW, svgViewport.vbH, stageSize.w, stageSize.h])

  const currentMmPerPx = baseMmPerPx / zoom

  const activeViewBox = useMemo(() => {
    const w = stageSize.w * currentMmPerPx
    const h = stageSize.h * currentMmPerPx
    const baseCenterX = svgViewport.vbX + svgViewport.vbW / 2
    const baseCenterY = svgViewport.vbY + svgViewport.vbH / 2
    const cx = baseCenterX - svgPanMm.x
    const cy = baseCenterY - svgPanMm.y
    return {
      x: cx - w / 2,
      y: cy - h / 2,
      w,
      h,
    }
  }, [
    stageSize.w,
    stageSize.h,
    currentMmPerPx,
    svgViewport.vbX,
    svgViewport.vbY,
    svgViewport.vbW,
    svgViewport.vbH,
    svgPanMm.x,
    svgPanMm.y,
  ])

  const resetView = () => {
    setZoom(1)
    setPan({ x: 0, y: 0 })
    setSvgPanMm({ x: 0, y: 0 })
  }

  const handleMouseDown = (e: React.MouseEvent) => {
    if (calibratingVp) return
    setDragging(true)
    if (isPdfMode) {
      dragStart.current = { x: e.clientX, y: e.clientY, panX: pan.x, panY: pan.y, mmPerPx: 1 }
    } else {
      dragStart.current = {
        x: e.clientX,
        y: e.clientY,
        panX: svgPanMm.x,
        panY: svgPanMm.y,
        mmPerPx: currentMmPerPx,
      }
    }
  }

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!dragging) return
    const dx = e.clientX - dragStart.current.x
    const dy = e.clientY - dragStart.current.y
    if (isPdfMode) {
      setPan({
        x: dragStart.current.panX + dx,
        y: dragStart.current.panY + dy,
      })
    } else {
      setSvgPanMm({
        x: dragStart.current.panX + dx * dragStart.current.mmPerPx,
        y: dragStart.current.panY + dy * dragStart.current.mmPerPx,
      })
    }
  }

  const handleMouseUp = () => setDragging(false)

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault()
    const factor = e.deltaY < 0 ? 1.12 : 0.89
    setZoom((z) => Math.max(0.45, Math.min(5.0, Number((z * factor).toFixed(3)))))
  }

  const startCalibration = (vp: ViewportScaleBox) => {
    setCalibratingVp(vp.viewport_id)
    setPointA(null)
    setPointB(null)
    setKnownMm(vp.viewport_id.includes('detail') ? '1000' : '10000')
  }

  const handlePdfImageClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!calibratingVp) return
    const rect = e.currentTarget.getBoundingClientRect()
    const nx = Number(((e.clientX - rect.left) / rect.width).toFixed(4))
    const ny = Number(((e.clientY - rect.top) / rect.height).toFixed(4))
    if (!pointA) {
      setPointA([nx, ny])
    } else if (!pointB) {
      setPointB([nx, ny])
    } else {
      setPointA([nx, ny])
      setPointB(null)
    }
  }

  const submitCalibration = async () => {
    if (!calibratingVp || !pointA || !pointB || !page1) return
    const mmVal = Number(knownMm)
    if (!Number.isFinite(mmVal) || mmVal <= 0) return
    setCalBusy(true)
    try {
      await onCalibrateViewport({
        viewport_id: calibratingVp,
        page_num: page1.page_num,
        point_a_norm: pointA,
        point_b_norm: pointB,
        known_distance_mm: mmVal,
      })
      setCalibratingVp(null)
      setPointA(null)
      setPointB(null)
    } finally {
      setCalBusy(false)
    }
  }

  const quickSnapDemoBar = async (vp: ViewportScaleBox) => {
    if (!page1) return
    setCalBusy(true)
    try {
      const isMain = vp.viewport_id.includes('main')
      await onCalibrateViewport({
        viewport_id: vp.viewport_id,
        page_num: page1.page_num,
        point_a_norm: isMain ? [0.0504, 0.887] : [0.6594, 0.887],
        point_b_norm: isMain ? [0.2885, 0.887] : [0.7784, 0.887],
        known_distance_mm: isMain ? 10000 : 1000,
      })
    } finally {
      setCalBusy(false)
    }
  }

  const roomFills = darkMode ? ROOM_FILL_DARK : ROOM_FILL_LIGHT
  const inkPrimary = darkMode ? '#F5F6F8' : '#111214'
  const inkSecondary = darkMode ? '#A0A6B2' : '#52565E'
  const inkSubtle = darkMode ? '#7A808D' : '#6E737D'
  const roomStroke = darkMode ? '#2B2F3A' : '#D0D2CB'
  const wallOuterExt = darkMode ? '#D8DCE3' : '#111214'
  const wallOuterInt = darkMode ? '#9CA3B2' : '#2E3138'
  const wallInnerExt = darkMode ? '#2A2E38' : '#D5D7D0'
  const wallInnerInt = darkMode ? '#1C1F26' : '#ECEEE8'
  const canvasBg = darkMode ? '#0B0C0E' : '#F7F7F5'
  const pinHalo = darkMode ? '#0B0C0E' : '#FFFFFF'
  const gridMinorStroke = darkMode ? 'rgba(245, 246, 248, 0.05)' : 'rgba(17, 18, 20, 0.055)'
  const gridMajorStroke = darkMode ? 'rgba(245, 246, 248, 0.1)' : 'rgba(17, 18, 20, 0.105)'
  const gridOriginX = svgViewport.bMinX
  const gridOriginY = toSvgY(svgViewport.bMinY)

  const scaleX = svgViewport.bMinX
  const scaleY = svgViewport.bMaxY + Math.round(svgViewport.padBottom * 0.48)
  const scaleLen = svgViewport.scaleBarMm
  const northX = svgViewport.bMaxX - 550
  const northY = scaleY + 40

  return (
    <div className="relative flex h-full w-full flex-col overflow-hidden bg-[#F7F7F5] dark:bg-[#0B0C0E] select-none">
      {/* DXF Audit & Layer Mapper Bar */}
      {cbg.dxf_audit && (
        <div className="z-20 flex flex-wrap items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] bg-white/95 dark:bg-[#121316]/95 px-3.5 py-2 text-xs backdrop-blur-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1 rounded border border-[#E4E5E0] dark:border-[#252830] bg-[#F1F2EF] dark:bg-[#191B20] px-2 py-0.5 font-mono text-xs font-medium text-[#111214] dark:text-[#F5F6F8] tabular-nums">
              $INSUNITS: {cbg.dxf_audit.insunits_name}
            </span>
            {cbg.dxf_audit.anonymous_blocks.length > 0 && (
              <span className="inline-flex items-center gap-1.5 rounded border border-[#B54708]/30 bg-[#FEF6EE] dark:bg-[#2B1D12] px-2 py-0.5 text-xs font-medium text-[#B54708] dark:text-[#F7B27A] tabular-nums">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
                {cbg.dxf_audit.anonymous_blocks.length} *U dynamic block(s)
              </span>
            )}
            {cbg.dxf_audit.exploded_door_warnings.length > 0 && (
              <span className="inline-flex items-center gap-1.5 rounded border border-[#B54708]/30 bg-[#FEF6EE] dark:bg-[#2B1D12] px-2 py-0.5 text-xs font-medium text-[#B54708] dark:text-[#F7B27A] tabular-nums">
                {cbg.dxf_audit.exploded_door_warnings.length} exploded door arc(s)
              </span>
            )}
          </div>
          <button
            type="button"
            aria-label={showLayerMapper ? 'Hide DXF layer mapper' : 'Map DXF layers'}
            onClick={() => {
              setDraftLayerMap(cbg.dxf_audit?.layer_mapping ?? {})
              setShowLayerMapper((v) => !v)
            }}
            className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#191B20] px-2.5 py-1 text-xs font-medium text-[#111214] dark:text-[#F5F6F8] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] dark:hover:bg-[#20232A] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          >
            <Layers className="h-3.5 w-3.5" />
            {showLayerMapper ? 'Hide layer mapper' : 'Map DXF layers'}
          </button>
        </div>
      )}

      {showLayerMapper && cbg.dxf_audit && (
        <div className="z-20 border-b border-[#E4E5E0] dark:border-[#252830] bg-[#F7F7F5]/95 dark:bg-[#121316]/95 px-3.5 py-3 text-xs backdrop-blur-sm">
          <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
              Confirm CAD layer roles
            </span>
            <button
              type="button"
              disabled={layerBusy}
              aria-label="Confirm layers and re-extract"
              onClick={async () => {
                setLayerBusy(true)
                try {
                  await onConfirmDxfLayers(draftLayerMap)
                  setShowLayerMapper(false)
                } finally {
                  setLayerBusy(false)
                }
              }}
              className="whitespace-nowrap rounded-md bg-[#111214] dark:bg-[#F5F6F8] px-3 py-1 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-colors duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
            >
              {layerBusy ? 'Re-extracting…' : 'Confirm layers & re-extract'}
            </button>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            {cbg.dxf_audit.layers.map((lyr) => (
              <label
                key={lyr}
                className="flex items-center justify-between gap-2 rounded-md border border-[#E4E5E0] dark:border-[#252830] bg-white dark:bg-[#191B20] px-2.5 py-1.5"
              >
                <span className="truncate font-mono text-xs text-[#111214] dark:text-[#F5F6F8]">
                  {lyr}
                </span>
                <select
                  aria-label={`Layer role for ${lyr}`}
                  value={draftLayerMap[lyr] ?? 'other'}
                  onChange={(e) =>
                    setDraftLayerMap((prev) => ({ ...prev, [lyr]: e.target.value }))
                  }
                  className="rounded border border-[#D0D2CB] dark:border-[#353945] bg-[#F7F7F5] dark:bg-[#20232A] px-1.5 py-0.5 text-xs text-[#111214] dark:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
                >
                  <option value="walls">walls</option>
                  <option value="doors">doors</option>
                  <option value="rooms">rooms</option>
                  <option value="stairs">stairs</option>
                  <option value="annotations">annotations</option>
                  <option value="other">other</option>
                </select>
              </label>
            ))}
          </div>
        </div>
      )}

      {/* Multi-Scale PDF Per-Viewport Calibration Bar */}
      {isPdfMode && page1 && (
        <div className="z-20 flex flex-wrap items-center justify-between gap-2 border-b border-[#E4E5E0] dark:border-[#252830] bg-white/95 dark:bg-[#121316]/95 px-3.5 py-2 text-xs backdrop-blur-sm">
          <div className="flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-[13px] font-semibold text-[#111214] dark:text-[#F5F6F8]">
              <Ruler className="h-3.5 w-3.5 text-[#52565E] dark:text-[#A0A6B2]" />
              Viewport scale boxes
            </span>
            {page1.viewports.map((vp) => (
              <div
                key={vp.viewport_id}
                className={`inline-flex items-center gap-2 rounded-md border px-2.5 py-1 text-xs tabular-nums ${
                  vp.confirmed
                    ? 'border-[#067647]/30 bg-[#ECFDF3] text-[#067647] dark:bg-[#0D261C] dark:text-[#6CE9A6]'
                    : 'border-[#B54708]/30 bg-[#FEF6EE] text-[#B54708] dark:bg-[#2B1D12] dark:text-[#F7B27A]'
                }`}
              >
                {vp.confirmed ? (
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                ) : (
                  <Crosshair className="h-3.5 w-3.5 shrink-0" />
                )}
                <span className="font-medium whitespace-nowrap">
                  {vp.viewport_id.includes('detail') ? 'Inset' : 'Main'} (
                  {vp.scale_ratio_label || 'Uncalibrated'})
                </span>
                <button
                  type="button"
                  aria-label={`2-point calibrate ${vp.viewport_id}`}
                  onClick={() => startCalibration(vp)}
                  className="whitespace-nowrap font-medium underline underline-offset-2 transition-colors duration-150 ease-out hover:text-[#1F5EFF] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] rounded"
                >
                  2-Pt pick
                </button>
                {!vp.confirmed && (
                  <button
                    type="button"
                    disabled={calBusy}
                    aria-label={`Snap scale bar for ${vp.viewport_id}`}
                    onClick={() => quickSnapDemoBar(vp)}
                    className="whitespace-nowrap rounded bg-[#111214] dark:bg-[#F5F6F8] px-2 py-0.5 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-colors duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-50"
                  >
                    Snap scale bar
                  </button>
                )}
              </div>
            ))}
          </div>

          {calibratingVp && (
            <div className="flex flex-wrap items-center gap-2 rounded-md border border-[#1F5EFF]/30 bg-[#F1F5FF] dark:bg-[#141D33] px-2.5 py-1.5">
              <span className="text-xs font-medium text-[#111214] dark:text-[#F5F6F8]">
                {!pointA
                  ? 'Click point A on scale bar'
                  : !pointB
                    ? 'Click point B on scale bar'
                    : 'Known distance:'}
              </span>
              <input
                type="number"
                aria-label="Known distance in millimeters"
                value={knownMm}
                onChange={(e) => setKnownMm(e.target.value)}
                className="w-20 rounded border border-[#D0D2CB] dark:border-[#353945] bg-white dark:bg-[#20232A] px-2 py-0.5 font-mono text-xs tabular-nums text-[#111214] dark:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
              />
              <span className="font-mono text-xs text-[#52565E] dark:text-[#A0A6B2]">mm</span>
              <button
                type="button"
                disabled={!pointA || !pointB || calBusy}
                aria-label="Apply 2-point calibration"
                onClick={submitCalibration}
                className="whitespace-nowrap rounded bg-[#111214] dark:bg-[#F5F6F8] px-2.5 py-0.5 text-xs font-semibold text-white dark:text-[#0B0C0E] transition-colors duration-150 ease-out hover:bg-[#27292E] dark:hover:bg-[#E2E4E9] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] disabled:opacity-40"
              >
                {calBusy ? 'Applying…' : 'Apply'}
              </button>
              <button
                type="button"
                aria-label="Cancel calibration"
                onClick={() => {
                  setCalibratingVp(null)
                  setPointA(null)
                  setPointB(null)
                }}
                className="whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:text-[#111214] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
              >
                Cancel
              </button>
            </div>
          )}
        </div>
      )}

      {/* Floating Zoom & Fit Toolbar */}
      <div className="absolute right-3.5 bottom-3.5 z-20 flex items-center gap-0.5 rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-white/95 dark:bg-[#121316]/95 p-1 shadow-sm backdrop-blur-sm">
        {!isPdfMode && storey && (
          <>
            <span
              className="inline-flex items-center gap-1.5 whitespace-nowrap px-2 py-1 font-mono text-xs font-medium tabular-nums text-[#52565E] dark:text-[#A0A6B2]"
              title="World-space metric grid: 1 m minor, 5 m major"
            >
              <Grid2x2 className="h-3.5 w-3.5 shrink-0" />
              <span>1 m grid</span>
            </span>
            <div className="mx-0.5 h-4 w-px bg-[#E4E5E0] dark:bg-[#252830]" aria-hidden="true" />
          </>
        )}
        <button
          type="button"
          onClick={() => setZoom((z) => Math.max(0.45, Number((z * 0.83).toFixed(2))))}
          className="inline-flex items-center justify-center whitespace-nowrap rounded-md p-1.5 text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          aria-label="Zoom out"
          title="Zoom out"
        >
          <ZoomOut className="h-3.5 w-3.5" />
        </button>
        <span className="min-w-[46px] text-center font-mono text-xs font-medium tabular-nums text-[#111214] dark:text-[#F5F6F8]">
          {Math.round(zoom * 100)}%
        </span>
        <button
          type="button"
          onClick={() => setZoom((z) => Math.min(5, Number((z * 1.2).toFixed(2))))}
          className="inline-flex items-center justify-center whitespace-nowrap rounded-md p-1.5 text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          aria-label="Zoom in"
          title="Zoom in"
        >
          <ZoomIn className="h-3.5 w-3.5" />
        </button>
        <div className="mx-0.5 h-4 w-px bg-[#E4E5E0] dark:bg-[#252830]" aria-hidden="true" />
        <button
          type="button"
          onClick={resetView}
          className="inline-flex items-center gap-1 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
          aria-label="Fit plan to canvas"
          title="Fit plan"
        >
          <Maximize2 className="h-3.5 w-3.5" />
          <span>Fit plan</span>
        </button>
      </div>

      {/* Main Pan/Zoom Drafting Stage */}
      <div
        ref={stageRef}
        className={`relative flex-1 overflow-hidden ${
          calibratingVp ? 'cursor-crosshair' : dragging ? 'cursor-grabbing' : 'cursor-grab'
        }`}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
        onWheel={handleWheel}
      >
        {isPdfMode && page1 ? (
          <div
            className="flex h-full w-full items-center justify-center p-2 sm:p-4"
            style={{
              transform: `translate(${pan.x}px, ${pan.y}px) scale(${zoom})`,
              transformOrigin: 'center center',
              transition: dragging ? 'none' : 'transform 120ms ease-out',
            }}
          >
            <div
              className="relative inline-block max-h-full max-w-full rounded border border-[#D0D2CB] dark:border-[#353945] bg-white shadow-sm"
              onClick={handlePdfImageClick}
            >
              <img
                src={page1.image_url || ''}
                alt={`Page ${page1.page_num}`}
                draggable={false}
                className="block max-h-[82vh] w-auto object-contain"
              />
              {/* Viewport scale boxes overlay */}
              {page1.viewports.map((vp) => {
                const [x0, y0, x1, y1] = vp.bbox_norm
                return (
                  <div
                    key={vp.viewport_id}
                    style={{
                      left: `${x0 * 100}%`,
                      top: `${y0 * 100}%`,
                      width: `${(x1 - x0) * 100}%`,
                      height: `${(y1 - y0) * 100}%`,
                    }}
                    className={`pointer-events-none absolute border-2 border-dashed ${
                      vp.confirmed ? 'border-[#067647]/80' : 'border-[#1F5EFF]/75'
                    }`}
                  >
                    <span
                      className={`inline-block px-2 py-0.5 font-mono text-xs font-medium text-white tabular-nums ${
                        vp.confirmed ? 'bg-[#067647]' : 'bg-[#1F5EFF]'
                      }`}
                    >
                      {vp.scale_ratio_label || 'Scale'} · {vp.confirmed ? 'Confirmed' : 'Pending'}
                    </span>
                  </div>
                )
              })}

              {/* 2-point calibration pins */}
              {pointA && (
                <div
                  style={{ left: `${pointA[0] * 100}%`, top: `${pointA[1] * 100}%` }}
                  className="pointer-events-none absolute -ml-2 -mt-2 h-4 w-4 rounded-full border-2 border-white bg-[#1F5EFF] shadow"
                />
              )}
              {pointB && (
                <div
                  style={{ left: `${pointB[0] * 100}%`, top: `${pointB[1] * 100}%` }}
                  className="pointer-events-none absolute -ml-2 -mt-2 h-4 w-4 rounded-full border-2 border-white bg-[#1F5EFF] shadow"
                />
              )}

              {/* Non-destructive Revision Markups on PDF/PNG sheets */}
              {(cbg.revision_markups ?? []).map((mk) => {
                if (!mk.bbox_norm || mk.bbox_norm.length !== 4) return null
                const [mx0, my0, mx1, my1] = mk.bbox_norm
                return (
                  <div
                    key={mk.markup_id}
                    title={mk.note}
                    style={{
                      left: `${mx0 * 100}%`,
                      top: `${my0 * 100}%`,
                      width: `${Math.max(4, (mx1 - mx0) * 100)}%`,
                      height: `${Math.max(4, (my1 - my0) * 100)}%`,
                    }}
                    className="pointer-events-none absolute rounded border-2 border-dashed border-[#067647] bg-[#067647]/10"
                  >
                    <span className="inline-block max-w-full truncate bg-[#067647] px-1.5 py-0.5 font-mono text-xs font-semibold text-white">
                      {mk.label}
                    </span>
                  </div>
                )
              })}

              {/* Finding pins on PDF */}
              {findings.map((f, idx) => {
                const ref = f.element_refs.find((r) => r.bbox_norm && r.bbox_norm.length === 4)
                if (!ref?.bbox_norm) return null
                const cx = (ref.bbox_norm[0] + ref.bbox_norm[2]) * 0.5 * 100
                const cy = (ref.bbox_norm[1] + ref.bbox_norm[3]) * 0.5 * 100
                const active = selectedFindingId === f.finding_id
                return (
                  <button
                    key={f.finding_id}
                    type="button"
                    aria-label={`Finding ${idx + 1}: ${f.clause_id} ${f.summary}`}
                    onClick={(ev) => {
                      ev.stopPropagation()
                      onSelectFinding(f)
                    }}
                    style={{
                      left: `${cx}%`,
                      top: `${cy}%`,
                      backgroundColor: SEV_COLOR[f.severity] || '#D92D20',
                    }}
                    className={`absolute -ml-3.5 -mt-3.5 flex h-7 w-7 items-center justify-center rounded-full border-2 border-white font-mono text-xs font-semibold tabular-nums text-white shadow-sm transition-transform duration-150 ease-out hover:scale-110 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
                      active ? 'scale-125 ring-4 ring-[#1F5EFF]/60' : ''
                    }`}
                    title={`${f.clause_id}: ${f.summary}`}
                  >
                    {idx + 1}
                  </button>
                )
              })}
            </div>
          </div>
        ) : storey ? (
          <svg
            viewBox={`${activeViewBox.x} ${activeViewBox.y} ${activeViewBox.w} ${activeViewBox.h}`}
            preserveAspectRatio="xMidYMid meet"
            role="img"
            aria-label={`2D architectural floorplan for ${storey.name}`}
            className="block h-full w-full"
          >
            <defs>
              <pattern
                id="metric-grid-1m"
                x={gridOriginX}
                y={gridOriginY}
                width={1000}
                height={1000}
                patternUnits="userSpaceOnUse"
              >
                <rect
                  x={0}
                  y={0}
                  width={1000}
                  height={1000}
                  fill="none"
                  stroke={gridMinorStroke}
                  strokeWidth={1}
                  vectorEffect="non-scaling-stroke"
                />
              </pattern>
              <pattern
                id="metric-grid-5m"
                x={gridOriginX}
                y={gridOriginY}
                width={5000}
                height={5000}
                patternUnits="userSpaceOnUse"
              >
                <rect
                  x={0}
                  y={0}
                  width={5000}
                  height={5000}
                  fill="none"
                  stroke={gridMajorStroke}
                  strokeWidth={1}
                  vectorEffect="non-scaling-stroke"
                />
              </pattern>
            </defs>

            {/* World-space 1 m minor & 5 m major metric drafting grid anchored to building origin */}
            <rect
              x={gridOriginX - 250000}
              y={gridOriginY - 250000}
              width={750000}
              height={750000}
              fill="url(#metric-grid-1m)"
              pointerEvents="none"
            />
            <rect
              x={gridOriginX - 250000}
              y={gridOriginY - 250000}
              width={750000}
              height={750000}
              fill="url(#metric-grid-5m)"
              pointerEvents="none"
            />

            {/* Room Polygons */}
              {storey.rooms.map((rm) => {
                if (rm.polygon_mm.length < 3) return null
                const pts = rm.polygon_mm.map(([x, y]) => `${x},${toSvgY(y)}`).join(' ')
                const cx = rm.polygon_mm.reduce((acc, p) => acc + p[0], 0) / rm.polygon_mm.length
                const cy = rm.polygon_mm.reduce((acc, p) => acc + p[1], 0) / rm.polygon_mm.length
                return (
                  <g key={rm.id}>
                    <polygon
                      points={pts}
                      fill={roomFills[rm.room_type] ?? roomFills.general}
                      stroke={roomStroke}
                      strokeWidth={45}
                    />
                    <text
                      x={cx}
                      y={toSvgY(cy) - 40}
                      textAnchor="middle"
                      fill={inkPrimary}
                      fontSize={360}
                      fontWeight={600}
                      fontFamily="'Plus Jakarta Sans', system-ui, sans-serif"
                    >
                      {rm.name}
                    </text>
                    {rm.area_sqm != null && (
                      <text
                        x={cx}
                        y={toSvgY(cy) + 370}
                        textAnchor="middle"
                        fill={inkSecondary}
                        fontSize={255}
                        fontWeight={500}
                        fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                      >
                        {rm.area_sqm.toFixed(1)} sqm
                        {rm.is_air_conditioned ? ' · AC' : ''}
                      </text>
                    )}
                  </g>
                )
              })}

              {/* Double-Stroke Architectural Walls (structural cut + inner poche fill) */}
              {storey.walls.map((w) => {
                const outerW = Math.max(170, w.thickness_mm)
                const innerW = Math.max(65, outerW - 95)
                const x1 = w.start_mm[0]
                const y1 = toSvgY(w.start_mm[1])
                const x2 = w.end_mm[0]
                const y2 = toSvgY(w.end_mm[1])
                return (
                  <g key={w.id}>
                    <line
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      stroke={w.is_external ? wallOuterExt : wallOuterInt}
                      strokeWidth={outerW}
                      strokeLinecap="square"
                    />
                    <line
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      stroke={w.is_external ? wallInnerExt : wallInnerInt}
                      strokeWidth={innerW}
                      strokeLinecap="butt"
                    />
                  </g>
                )
              })}

              {/* Architectural Door Swing Quarter-Arcs & Threshold Ticks */}
              {storey.doors.map((d) => {
                const cx = d.position_mm[0]
                const cy = toSvgY(d.position_mm[1])
                let isHorizontal = true
                let span = Math.max(
                  750,
                  Math.min(1200, d.overall_width_mm ?? d.clear_width_mm ?? 900)
                )
                if (d.bbox_world_mm && d.bbox_world_mm.length >= 6) {
                  const dx = Math.abs(d.bbox_world_mm[3] - d.bbox_world_mm[0])
                  const dy = Math.abs(d.bbox_world_mm[4] - d.bbox_world_mm[1])
                  isHorizontal = dx >= dy
                  const measured = isHorizontal ? dx : dy
                  if (measured > 300) {
                    span = Math.max(700, Math.min(1400, measured))
                  }
                }
                const half = span / 2
                const tick = 140

                if (isHorizontal) {
                  const x0 = cx - half
                  const x1 = cx + half
                  const openY = cy - span
                  return (
                    <g key={d.id}>
                      {/* Wall opening break */}
                      <line
                        x1={x0}
                        y1={cy}
                        x2={x1}
                        y2={cy}
                        stroke={canvasBg}
                        strokeWidth={250}
                        strokeLinecap="butt"
                      />
                      {/* Threshold line */}
                      <line
                        x1={x0}
                        y1={cy}
                        x2={x1}
                        y2={cy}
                        stroke={inkSubtle}
                        strokeWidth={30}
                        strokeDasharray="80 60"
                      />
                      {/* Jamb ticks */}
                      <line
                        x1={x0}
                        y1={cy - tick}
                        x2={x0}
                        y2={cy + tick}
                        stroke={inkPrimary}
                        strokeWidth={55}
                      />
                      <line
                        x1={x1}
                        y1={cy - tick}
                        x2={x1}
                        y2={cy + tick}
                        stroke={inkPrimary}
                        strokeWidth={55}
                      />
                      {/* 90-degree swing quarter-arc */}
                      <path
                        d={`M ${x1} ${cy} A ${span} ${span} 0 0 0 ${x0} ${openY}`}
                        fill="none"
                        stroke={inkSubtle}
                        strokeWidth={45}
                        strokeDasharray="110 70"
                      />
                      {/* Door leaf */}
                      <line
                        x1={x0}
                        y1={cy}
                        x2={x0}
                        y2={openY}
                        stroke={inkPrimary}
                        strokeWidth={75}
                        strokeLinecap="round"
                      />
                    </g>
                  )
                }

                const y0 = cy - half
                const y1 = cy + half
                const openX = cx - span
                return (
                  <g key={d.id}>
                    {/* Wall opening break */}
                    <line
                      x1={cx}
                      y1={y0}
                      x2={cx}
                      y2={y1}
                      stroke={canvasBg}
                      strokeWidth={250}
                      strokeLinecap="butt"
                    />
                    {/* Threshold line */}
                    <line
                      x1={cx}
                      y1={y0}
                      x2={cx}
                      y2={y1}
                      stroke={inkSubtle}
                      strokeWidth={30}
                      strokeDasharray="80 60"
                    />
                    {/* Jamb ticks */}
                    <line
                      x1={cx - tick}
                      y1={y0}
                      x2={cx + tick}
                      y2={y0}
                      stroke={inkPrimary}
                      strokeWidth={55}
                    />
                    <line
                      x1={cx - tick}
                      y1={y1}
                      x2={cx + tick}
                      y2={y1}
                      stroke={inkPrimary}
                      strokeWidth={55}
                    />
                    {/* 90-degree swing quarter-arc */}
                    <path
                      d={`M ${cx} ${y1} A ${span} ${span} 0 0 1 ${openX} ${y0}`}
                      fill="none"
                      stroke={inkSubtle}
                      strokeWidth={45}
                      strokeDasharray="110 70"
                    />
                    {/* Door leaf */}
                    <line
                      x1={cx}
                      y1={y0}
                      x2={openX}
                      y2={y0}
                      stroke={inkPrimary}
                      strokeWidth={75}
                      strokeLinecap="round"
                    />
                  </g>
                )
              })}

              {/* Fire Escape Travel Polylines */}
              {travelPaths.map((tp) => {
                if (!tp.polyline_world_mm || tp.polyline_world_mm.length < 2) return null
                const pts = tp.polyline_world_mm.map(([x, y]) => `${x},${toSvgY(y)}`).join(' ')
                const mid = tp.polyline_world_mm[Math.floor(tp.polyline_world_mm.length / 2)]
                const strokeCol = tp.compliant ? '#067647' : '#D92D20'
                return (
                  <g key={`${tp.room_id}-${tp.mode}`}>
                    <polyline
                      points={pts}
                      fill="none"
                      stroke={strokeCol}
                      strokeWidth={150}
                      strokeLinejoin="round"
                      strokeLinecap="round"
                      className="travel-dash"
                    />
                    <rect
                      x={mid[0] - 1480}
                      y={toSvgY(mid[1]) - 540}
                      width={2960}
                      height={520}
                      rx={140}
                      fill={strokeCol}
                      stroke={pinHalo}
                      strokeWidth={55}
                    />
                    <text
                      x={mid[0]}
                      y={toSvgY(mid[1]) - 190}
                      textAnchor="middle"
                      fill="#FFFFFF"
                      fontSize={265}
                      fontWeight={600}
                      fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                    >
                      {tp.distance_m.toFixed(1)}m / {tp.limit_m.toFixed(0)}m
                    </text>
                  </g>
                )
              })}

              {/* Numbered Severity Redline Pins */}
              {findings.map((f, idx) => {
                const pt = f.element_refs.find((r) => r.point_world_mm)?.point_world_mm
                if (!pt) return null
                const sx = pt[0]
                const sy = toSvgY(pt[1])
                const active = selectedFindingId === f.finding_id
                const col = SEV_COLOR[f.severity] || '#D92D20'
                const angle = (idx % 6) * (Math.PI / 3)
                const ox = sx + Math.cos(angle) * 260
                const oy = sy + Math.sin(angle) * 260
                return (
                  <g
                    key={f.finding_id}
                    className="cursor-pointer"
                    role="button"
                    tabIndex={0}
                    aria-label={`Finding ${idx + 1}: ${f.clause_id} ${f.summary}`}
                    onClick={() => onSelectFinding(f)}
                    onKeyDown={(ev) => {
                      if (ev.key === 'Enter' || ev.key === ' ') {
                        ev.preventDefault()
                        onSelectFinding(f)
                      }
                    }}
                  >
                    {active && (
                      <circle
                        cx={ox}
                        cy={oy}
                        r={720}
                        fill="none"
                        stroke="#1F5EFF"
                        strokeWidth={120}
                        className="pin-focus-ring"
                      />
                    )}
                    <circle
                      cx={ox}
                      cy={oy}
                      r={445}
                      fill={col}
                      stroke={pinHalo}
                      strokeWidth={110}
                    />
                    <text
                      x={ox}
                      y={oy + 125}
                      textAnchor="middle"
                      fill="#FFFFFF"
                      fontSize={340}
                      fontWeight={700}
                      fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                    >
                      {idx + 1}
                    </text>
                  </g>
                )
              })}

              {/* Architectural Scale Bar (0 — 5 m or 0 — 2 m in true mm units) */}
              <g aria-label={`Graphic scale bar 0 to ${scaleLen / 1000} meters`}>
                <rect
                  x={scaleX}
                  y={scaleY}
                  width={scaleLen * 0.25}
                  height={160}
                  fill={inkPrimary}
                  stroke={inkPrimary}
                  strokeWidth={35}
                />
                <rect
                  x={scaleX + scaleLen * 0.25}
                  y={scaleY}
                  width={scaleLen * 0.25}
                  height={160}
                  fill="none"
                  stroke={inkPrimary}
                  strokeWidth={35}
                />
                <rect
                  x={scaleX + scaleLen * 0.5}
                  y={scaleY}
                  width={scaleLen * 0.5}
                  height={160}
                  fill="none"
                  stroke={inkPrimary}
                  strokeWidth={35}
                />
                <line
                  x1={scaleX + scaleLen * 0.5}
                  y1={scaleY}
                  x2={scaleX + scaleLen * 0.5}
                  y2={scaleY + 260}
                  stroke={inkPrimary}
                  strokeWidth={35}
                />
                <text
                  x={scaleX}
                  y={scaleY + 520}
                  textAnchor="start"
                  fill={inkSecondary}
                  fontSize={280}
                  fontWeight={500}
                  fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                >
                  0
                </text>
                <text
                  x={scaleX + scaleLen * 0.5}
                  y={scaleY + 520}
                  textAnchor="middle"
                  fill={inkSecondary}
                  fontSize={280}
                  fontWeight={500}
                  fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                >
                  {(scaleLen / 2000).toFixed(scaleLen === 5000 ? 1 : 0)}
                </text>
                <text
                  x={scaleX + scaleLen}
                  y={scaleY + 520}
                  textAnchor="end"
                  fill={inkSecondary}
                  fontSize={280}
                  fontWeight={500}
                  fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                >
                  {scaleLen / 1000} m
                </text>
              </g>

              {/* Minimal Architectural North Arrow */}
              <g aria-label="North arrow">
                <circle
                  cx={northX}
                  cy={northY}
                  r={460}
                  fill="none"
                  stroke={inkSubtle}
                  strokeWidth={35}
                />
                <polygon
                  points={`${northX},${northY - 370} ${northX},${northY + 260} ${northX - 180},${northY + 260}`}
                  fill={inkPrimary}
                />
                <polygon
                  points={`${northX},${northY - 370} ${northX + 180},${northY + 260} ${northX},${northY + 260}`}
                  fill="none"
                  stroke={inkPrimary}
                  strokeWidth={35}
                />
                <text
                  x={northX}
                  y={northY - 560}
                  textAnchor="middle"
                  fill={inkPrimary}
                  fontSize={290}
                  fontWeight={600}
                  fontFamily="'IBM Plex Mono', ui-monospace, monospace"
                >
                  N
                </text>
              </g>
          </svg>
        ) : (
          <div className="flex h-full w-full items-center justify-center p-4 text-sm text-[#52565E] dark:text-[#A0A6B2]">
            Select a sample project or upload a drawing to begin.
          </div>
        )}
      </div>
    </div>
  )
}
