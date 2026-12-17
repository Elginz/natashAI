import React, { useEffect, useMemo, useRef, useState } from 'react'
import * as THREE from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { Box, Eye, EyeOff, RotateCcw } from 'lucide-react'
import type {
  CanonicalBuildingGraph,
  ComplianceFinding,
  TravelPathOverlay,
} from '../types'

interface Viewer3DProps {
  cbg: CanonicalBuildingGraph
  findings: ComplianceFinding[]
  travelPaths: TravelPathOverlay[]
  focusedGuids: string[]
  selectedFindingId: string | null
  darkMode: boolean
  onSelectFinding: (finding: ComplianceFinding) => void
}

export const Viewer3D: React.FC<Viewer3DProps> = ({
  cbg,
  findings,
  travelPaths,
  focusedGuids,
  selectedFindingId,
  darkMode,
  onSelectFinding,
}) => {
  const mountRef = useRef<HTMLDivElement | null>(null)
  const [selectedStorey, setSelectedStorey] = useState<string>('ALL')
  const [translucentWalls, setTranslucentWalls] = useState<boolean>(true)
  const [hoveredName, setHoveredName] = useState<string | null>(null)

  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null)
  const controlsRef = useRef<OrbitControls | null>(null)
  const meshMapRef = useRef<Map<string, THREE.Mesh[]>>(new Map())
  const flyTargetRef = useRef<{ pos: THREE.Vector3; lookAt: THREE.Vector3 } | null>(null)
  const initialBoundsRef = useRef<THREE.Box3 | null>(null)

  const storeys = useMemo(
    () => Array.from(new Set(cbg.meshes.map((m) => m.storey_name))),
    [cbg.meshes]
  )

  const failingGuidSet = useMemo(() => {
    const s = new Set<string>()
    findings.forEach((f) => {
      f.element_refs.forEach((r) => {
        if (r.ifc_guid) s.add(r.ifc_guid)
      })
    })
    return s
  }, [findings])

  // Build Three.js scene whenever CBG, storey filter, wall translucency, or dark mode changes
  useEffect(() => {
    const container = mountRef.current
    if (!container) return

    const scene = new THREE.Scene()
    scene.background = new THREE.Color(darkMode ? '#0B0C0E' : '#F7F7F5')

    const width = container.clientWidth || 800
    const height = container.clientHeight || 600
    const camera = new THREE.PerspectiveCamera(45, width / height, 0.1, 400)
    cameraRef.current = camera

    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: 'high-performance' })
    renderer.setSize(width, height)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2))
    container.innerHTML = ''
    container.appendChild(renderer.domElement)

    const controls = new OrbitControls(camera, renderer.domElement)
    controls.enableDamping = true
    controls.dampingFactor = 0.08
    controls.maxPolarAngle = Math.PI * 0.49
    controlsRef.current = controls

    // Crisp architectural studio lighting
    const hemi = new THREE.HemisphereLight(0xffffff, darkMode ? 0x191b20 : 0xd0d2cb, 1.05)
    scene.add(hemi)
    const keyLight = new THREE.DirectionalLight(0xffffff, 0.92)
    keyLight.position.set(28, 36, 24)
    scene.add(keyLight)
    const fillLight = new THREE.DirectionalLight(darkMode ? 0x9fb8ff : 0xdce6ff, 0.35)
    fillLight.position.set(-20, 18, -16)
    scene.add(fillLight)

    const modelGroup = new THREE.Group()
    const meshByGuid = new Map<string, THREE.Mesh[]>()
    const totalBox = new THREE.Box3()

    // Convert IFC Z-up mm -> Three.js Y-up meters: (x, y, z) -> (x/1000, z/1000, -y/1000)
    for (const part of cbg.meshes) {
      if (selectedStorey !== 'ALL' && part.storey_name !== selectedStorey) continue
      if (!part.vertices.length || !part.indices.length) continue

      const geom = new THREE.BufferGeometry()
      const posArr = new Float32Array(part.vertices.length)
      for (let i = 0; i < part.vertices.length; i += 3) {
        posArr[i] = part.vertices[i] / 1000.0
        posArr[i + 1] = part.vertices[i + 2] / 1000.0
        posArr[i + 2] = -part.vertices[i + 1] / 1000.0
      }
      geom.setAttribute('position', new THREE.BufferAttribute(posArr, 3))
      geom.setIndex(part.indices)
      geom.computeVertexNormals()

      const isWall = part.ifc_type.includes('Wall')
      const isFailing = failingGuidSet.has(part.ifc_guid)
      const baseColor = isFailing ? '#B54708' : part.color_hex
      const opacity = isWall && translucentWalls ? 0.32 : part.opacity

      const mat = new THREE.MeshStandardMaterial({
        color: new THREE.Color(baseColor),
        roughness: 0.68,
        metalness: 0.06,
        transparent: opacity < 0.99,
        opacity,
        side: THREE.DoubleSide,
      })

      const mesh = new THREE.Mesh(geom, mat)
      mesh.userData = {
        ifc_guid: part.ifc_guid,
        name: part.name,
        ifc_type: part.ifc_type,
        baseColor,
        baseOpacity: opacity,
      }

      // Crisp architectural wireframe outlines
      const edges = new THREE.EdgesGeometry(geom, 24)
      const edgeMat = new THREE.LineBasicMaterial({
        color: darkMode ? 0x3f4452 : 0x3b3f47,
        transparent: true,
        opacity: isWall && translucentWalls ? 0.24 : 0.42,
      })
      mesh.add(new THREE.LineSegments(edges, edgeMat))

      modelGroup.add(mesh)
      const arr = meshByGuid.get(part.ifc_guid) || []
      arr.push(mesh)
      meshByGuid.set(part.ifc_guid, arr)
      totalBox.expandByObject(mesh)
    }

    // 3D Fire Escape Travel Path Ribbons (elevated 350mm above slab)
    for (const tp of travelPaths) {
      if (!tp.polyline_world_mm || tp.polyline_world_mm.length < 2) continue
      const pts3 = tp.polyline_world_mm.map(
        ([x, y]) => new THREE.Vector3(x / 1000.0, 0.35, -y / 1000.0)
      )
      const curve = new THREE.CatmullRomCurve3(pts3, false, 'catmullrom', 0.05)
      const tubeGeom = new THREE.TubeGeometry(curve, Math.max(16, pts3.length * 8), 0.1, 8, false)
      const tubeMat = new THREE.MeshBasicMaterial({
        color: tp.compliant ? 0x067647 : 0xd92d20,
      })
      modelGroup.add(new THREE.Mesh(tubeGeom, tubeMat))
    }

    // Floating 3D sphere pins for findings with world coordinates
    findings.forEach((f) => {
      const pt = f.element_refs.find((r) => r.point_world_mm)?.point_world_mm
      if (!pt) return
      const sGeom = new THREE.SphereGeometry(0.28, 16, 16)
      const sMat = new THREE.MeshStandardMaterial({
        color: f.severity === 'CRITICAL' ? 0xd92d20 : 0xb54708,
        emissive: f.severity === 'CRITICAL' ? 0x7a1c14 : 0x6b2b05,
      })
      const sphere = new THREE.Mesh(sGeom, sMat)
      sphere.position.set(pt[0] / 1000.0, (pt[2] ?? 1600) / 1000.0 + 1.1, -pt[1] / 1000.0)
      sphere.userData = { findingId: f.finding_id, name: `${f.clause_id}: ${f.summary}` }
      modelGroup.add(sphere)
    })

    scene.add(modelGroup)
    meshMapRef.current = meshByGuid

    // Center grid & camera
    const center = new THREE.Vector3(12, 1.2, -7)
    let radius = 16
    if (!totalBox.isEmpty()) {
      totalBox.getCenter(center)
      const size = new THREE.Vector3()
      totalBox.getSize(size)
      radius = Math.max(8, size.length() * 0.72)
      initialBoundsRef.current = totalBox.clone()
    }

    const grid = new THREE.GridHelper(
      Math.max(40, Math.ceil(radius * 2.5)),
      40,
      darkMode ? 0x2b2f3a : 0xc6c8c1,
      darkMode ? 0x1f222a : 0xd8dad4
    )
    grid.position.set(center.x, -0.25, center.z)
    scene.add(grid)

    camera.position.set(center.x + radius * 0.82, center.y + radius * 0.72, center.z + radius * 0.88)
    controls.target.copy(center)
    controls.update()

    // Raycaster for hover + click selection
    const raycaster = new THREE.Raycaster()
    const pointer = new THREE.Vector2()

    const onPointerMove = (ev: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hits = raycaster.intersectObjects(modelGroup.children, false)
      if (hits.length > 0 && hits[0].object.userData?.name) {
        setHoveredName(String(hits[0].object.userData.name))
      } else {
        setHoveredName(null)
      }
    }

    const onClick = (ev: MouseEvent) => {
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((ev.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((ev.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hits = raycaster.intersectObjects(modelGroup.children, false)
      if (!hits.length) return
      const ud = hits[0].object.userData
      if (ud?.findingId) {
        const match = findings.find((f) => f.finding_id === ud.findingId)
        if (match) onSelectFinding(match)
        return
      }
      if (ud?.ifc_guid) {
        const match = findings.find((f) =>
          f.element_refs.some((r) => r.ifc_guid === ud.ifc_guid)
        )
        if (match) onSelectFinding(match)
      }
    }

    renderer.domElement.addEventListener('pointermove', onPointerMove)
    renderer.domElement.addEventListener('click', onClick)

    const onResize = () => {
      if (!container) return
      const w = container.clientWidth || 800
      const h = container.clientHeight || 600
      camera.aspect = w / h
      camera.updateProjectionMatrix()
      renderer.setSize(w, h)
    }
    window.addEventListener('resize', onResize)
    const resizeObserver = new ResizeObserver(onResize)
    resizeObserver.observe(container)

    const prefersReducedMotion =
      typeof window !== 'undefined' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let rafId = 0
    const animate = () => {
      rafId = requestAnimationFrame(animate)
      if (flyTargetRef.current) {
        if (prefersReducedMotion) {
          camera.position.copy(flyTargetRef.current.pos)
          controls.target.copy(flyTargetRef.current.lookAt)
          flyTargetRef.current = null
        } else {
          camera.position.lerp(flyTargetRef.current.pos, 0.1)
          controls.target.lerp(flyTargetRef.current.lookAt, 0.12)
          if (
            camera.position.distanceTo(flyTargetRef.current.pos) < 0.08 &&
            controls.target.distanceTo(flyTargetRef.current.lookAt) < 0.05
          ) {
            flyTargetRef.current = null
          }
        }
      }
      controls.update()
      renderer.render(scene, camera)
    }
    animate()

    return () => {
      cancelAnimationFrame(rafId)
      resizeObserver.disconnect()
      window.removeEventListener('resize', onResize)
      renderer.domElement.removeEventListener('pointermove', onPointerMove)
      renderer.domElement.removeEventListener('click', onClick)
      controls.dispose()
      renderer.dispose()
    }
  }, [cbg.meshes, selectedStorey, translucentWalls, darkMode, travelPaths, findings, failingGuidSet])

  // Highlight and fly camera smoothly to focused IfcGuid(s)
  useEffect(() => {
    const map = meshMapRef.current
    if (!map.size) return
    const focusSet = new Set(focusedGuids)

    const focusBox = new THREE.Box3()
    map.forEach((meshes, guid) => {
      const isFocused = focusSet.has(guid)
      meshes.forEach((mesh) => {
        const mat = mesh.material as THREE.MeshStandardMaterial
        if (isFocused) {
          mat.color.set('#D92D20')
          mat.emissive.set('#7A1C14')
          mat.opacity = 1.0
          mat.transparent = false
          focusBox.expandByObject(mesh)
        } else {
          mat.color.set(mesh.userData.baseColor)
          mat.emissive.set('#000000')
          const op =
            focusSet.size > 0
              ? Math.min(mesh.userData.baseOpacity, 0.28)
              : mesh.userData.baseOpacity
          mat.opacity = op
          mat.transparent = op < 0.99
        }
        mat.needsUpdate = true
      })
    })

    if (!focusBox.isEmpty()) {
      const target = new THREE.Vector3()
      const size = new THREE.Vector3()
      focusBox.getCenter(target)
      focusBox.getSize(size)
      const dist = Math.max(4.5, size.length() * 1.9)
      flyTargetRef.current = {
        lookAt: target,
        pos: new THREE.Vector3(target.x + dist * 0.8, target.y + dist * 0.72, target.z + dist * 0.8),
      }
    }
  }, [focusedGuids, selectedFindingId])

  const resetCamera = () => {
    const box = initialBoundsRef.current
    if (!box) return
    const center = new THREE.Vector3()
    const size = new THREE.Vector3()
    box.getCenter(center)
    box.getSize(size)
    const r = Math.max(8, size.length() * 0.72)
    flyTargetRef.current = {
      lookAt: center,
      pos: new THREE.Vector3(center.x + r * 0.82, center.y + r * 0.72, center.z + r * 0.88),
    }
  }

  if (!cbg.meshes.length) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center gap-2.5 blueprint-grid p-6 text-center">
        <Box className="h-7 w-7 text-[#6E737D] dark:text-[#7A808D]" />
        <p className="text-sm font-semibold text-[#111214] dark:text-[#F5F6F8]">
          3D BIM viewport available for IFC4 models
        </p>
        <p className="max-w-md text-xs leading-relaxed text-[#52565E] dark:text-[#A0A6B2]">
          2D DXF and PDF drawings render in the 2D Plan canvas. Load an IFC sample or upload an .ifc file to inspect server-tessellated 3D geometry.
        </p>
      </div>
    )
  }

  return (
    <div className="relative h-full w-full overflow-hidden">
      <div ref={mountRef} className="h-full w-full" />

      {/* Single Clean Floating Studio Control Bar */}
      <div className="absolute left-3.5 top-3.5 z-10 flex items-center gap-1 rounded-lg border border-[#E4E5E0] dark:border-[#252830] bg-white/95 dark:bg-[#121316]/95 px-2 py-1 text-xs shadow-sm backdrop-blur-sm">
        <span className="whitespace-nowrap px-1.5 font-mono text-xs font-medium tabular-nums text-[#52565E] dark:text-[#A0A6B2]">
          {cbg.meshes.length} meshes
        </span>
        {storeys.length > 1 && (
          <>
            <div className="h-3.5 w-px bg-[#E4E5E0] dark:bg-[#252830]" aria-hidden="true" />
            <select
              aria-label="Filter 3D storey"
              value={selectedStorey}
              onChange={(e) => setSelectedStorey(e.target.value)}
              className="rounded border border-[#D0D2CB] dark:border-[#353945] bg-[#F7F7F5] dark:bg-[#20232A] px-1.5 py-0.5 text-xs text-[#111214] dark:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
            >
              <option value="ALL">All storeys</option>
              {storeys.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </>
        )}
        <div className="h-3.5 w-px bg-[#E4E5E0] dark:bg-[#252830]" aria-hidden="true" />
        <button
          type="button"
          aria-pressed={translucentWalls}
          aria-label="Toggle X-Ray walls"
          onClick={() => setTranslucentWalls((v) => !v)}
          className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium transition-colors duration-150 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF] ${
            translucentWalls
              ? 'bg-[#F1F2EF] dark:bg-[#20232A] text-[#111214] dark:text-[#F5F6F8]'
              : 'text-[#52565E] dark:text-[#A0A6B2] hover:bg-[#F1F2EF] dark:hover:bg-[#191B20]'
          }`}
        >
          {translucentWalls ? <Eye className="h-3.5 w-3.5" /> : <EyeOff className="h-3.5 w-3.5" />}
          <span>X-Ray walls</span>
        </button>
        <div className="h-3.5 w-px bg-[#E4E5E0] dark:bg-[#252830]" aria-hidden="true" />
        <button
          type="button"
          aria-label="Reset 3D camera view"
          onClick={resetCamera}
          className="inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1 text-xs font-medium text-[#52565E] dark:text-[#A0A6B2] transition-colors duration-150 ease-out hover:bg-[#F1F2EF] hover:text-[#111214] dark:hover:bg-[#191B20] dark:hover:text-[#F5F6F8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#1F5EFF]"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          <span>Reset view</span>
        </button>
      </div>

      {/* Hover Element Tooltip */}
      {hoveredName && (
        <div className="pointer-events-none absolute bottom-3.5 left-3.5 z-10 max-w-[80%] truncate rounded-md border border-[#252830] bg-[#111214]/92 dark:bg-[#191B20]/95 px-2.5 py-1 font-mono text-xs text-[#F5F6F8] shadow-sm">
          {hoveredName}
        </div>
      )}
    </div>
  )
}
