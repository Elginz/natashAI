export type SourcePrecision =
  | 'bim_exact'
  | 'cad_layered'
  | 'pdf_vector_calibrated'
  | 'pdf_raster_unconfirmed'

export type VerificationTier =
  | 'TIER1_DETERMINISTIC'
  | 'TIER2_HUMAN_CONFIRMED_2D'
  | 'TIER2_VISUAL_FLAG'
  | 'TIER3_MISSING_DATA'
  | 'CHECKER_ERROR'
  | 'UNVERIFIED_CITATION'
  | 'EXEMPT'

export type Severity = 'CRITICAL' | 'WARNING' | 'INFO' | 'PASS'

export interface ElementRef {
  ifc_guid?: string | null
  element_name?: string | null
  element_type?: string | null
  revit_element_id?: number | null
  revit_unique_id?: string | null
  revit_parent_id?: string | null
  dxf_handle?: string | null
  storey_name?: string | null
  viewport_id?: string | null
  page_num?: number | null
  bbox_norm?: number[] | null
  bbox_world_mm?: number[] | null
  point_world_mm?: number[] | null
  path_polyline_world_mm?: number[][] | null
}

export interface RoomNode {
  id: string
  ifc_guid?: string | null
  dxf_handle?: string | null
  name: string
  room_type: string
  storey_name: string
  polygon_mm: number[][]
  area_sqm?: number | null
  clear_width_mm?: number | null
  clear_length_mm?: number | null
  is_air_conditioned: boolean
  is_mechanically_ventilated: boolean
  is_accessible_washroom: boolean
  is_exit_stair: boolean
  viewport_id?: string | null
  page_num?: number | null
  bbox_norm?: number[] | null
  source_precision: SourcePrecision
}

export interface DoorNode {
  id: string
  ifc_guid?: string | null
  dxf_handle?: string | null
  name: string
  storey_name: string
  position_mm: number[]
  overall_width_mm?: number | null
  clear_width_mm?: number | null
  clear_width_method: string
  is_exit_door: boolean
  is_accessible_route: boolean
  fire_rating?: string | null
  is_self_closing: boolean
  viewport_id?: string | null
  page_num?: number | null
  bbox_norm?: number[] | null
  bbox_world_mm?: number[] | null
}

export interface StairFlightNode {
  id: string
  ifc_guid?: string | null
  name: string
  storey_name: string
  position_mm: number[]
  width_mm?: number | null
  riser_height_mm?: number | null
  tread_length_mm?: number | null
  headroom_mm?: number | null
  bbox_world_mm?: number[] | null
}

export interface WallSegment {
  id: string
  ifc_guid?: string | null
  name: string
  storey_name: string
  start_mm: number[]
  end_mm: number[]
  thickness_mm: number
  is_external: boolean
}

export interface MeshPart {
  ifc_guid: string
  ifc_type: string
  name: string
  storey_name: string
  color_hex: string
  opacity: number
  bbox_mm: number[]
  vertices: number[]
  indices: number[]
}

export interface IfcSpaceAudit {
  total_spaces: number
  has_corridor_space: boolean
  has_washroom_space: boolean
  overlapping_space_pairs: string[][]
  centerline_modeled_warnings: string[]
  missing_space_warnings: string[]
  unit_scale_to_mm: number
  original_length_unit: string
}

export interface DxfAudit {
  insunits_code: number
  insunits_name: string
  unit_scale_to_mm: number
  xref_blocks: string[]
  anonymous_blocks: string[]
  exploded_door_warnings: string[]
  layers: string[]
  layer_mapping: Record<string, string>
  layer_mapping_confirmed: boolean
}

export interface ViewportScaleBox {
  viewport_id: string
  label: string
  page_num: number
  bbox_norm: number[]
  point_a_norm?: number[] | null
  point_b_norm?: number[] | null
  known_distance_mm?: number | null
  mm_per_norm_x?: number | null
  mm_per_norm_y?: number | null
  scale_ratio_label?: string | null
  confirmed: boolean
}

export interface PdfPageMeta {
  page_num: number
  width_pt: number
  height_pt: number
  width_px: number
  height_px: number
  dpi: number
  image_url?: string | null
  has_vector_paths: boolean
  vector_segment_count: number
  viewports: ViewportScaleBox[]
}

export interface StoreyData {
  name: string
  elevation_mm: number
  bounds_mm: number[]
  rooms: RoomNode[]
  doors: DoorNode[]
  stair_flights: StairFlightNode[]
  walls: WallSegment[]
}

export interface RevisionMarkup {
  markup_id: string
  finding_id: string
  label: string
  bbox_norm: number[]
  note: string
}

export interface PatchOperation {
  op_id: string
  finding_id: string
  clause_id: string
  agency: string
  target_guid?: string | null
  target_name: string
  action_type: string
  field_label: string
  before_value: string
  after_value: string
  params: Record<string, unknown>
  auto_applicable: boolean
  rationale: string
}

export interface RemediationProposal {
  proposal_id: string
  run_id: string
  project_id: string
  title: string
  summary: string
  file_format: string
  operations: PatchOperation[]
  estimated_findings_resolved: number
  status: 'PROPOSED' | 'APPLIED' | 'REVERTED'
}

export interface RemediationApplyResponse {
  project_id: string
  cbg: CanonicalBuildingGraph
  project_context: ProjectContext
  run_result: ComplianceRunResult
  revision: number
  can_undo: boolean
  before_count: number
  after_count: number
  resolved_count: number
  applied_op_ids?: string[]
  download_patched_url?: string | null
}

export interface CanonicalBuildingGraph {
  project_id: string
  filename: string
  file_type: string
  source_precision: SourcePrecision
  building_name: string
  storeys: StoreyData[]
  meshes: MeshPart[]
  ifc_space_audit?: IfcSpaceAudit | null
  dxf_audit?: DxfAudit | null
  pdf_pages: PdfPageMeta[]
  draft_overlays: Array<Record<string, unknown>>
  revision_markups?: RevisionMarkup[]
  topology_confirmed: boolean
  parse_warnings: string[]
}

export interface ProjectContext {
  purpose_group: string
  purpose_group_label: string
  is_sprinklered: boolean
  is_new_erection: boolean
  gfa_sqm: number
  target_submission_date: string
  active_skills: string[]
  corenet_x_mandatory: boolean
}

export interface AmendmentAlert {
  skill_id: string
  agency: string
  batch: string
  status: 'IN_EFFECT' | 'GRACE_PERIOD' | 'UPCOMING'
  mandatory_effective_from: string
  message: string
}

export interface TraceEvent {
  timestamp: string
  stage: string
  agent: string
  status: 'running' | 'done' | 'warning' | 'error'
  message: string
  details?: Record<string, unknown>
}

export interface ComplianceFinding {
  finding_id: string
  run_id: string
  agency: string
  skill_id: string
  skill_version: string
  code_edition: string
  clause_id: string
  table_ref?: string | null
  verbatim_quote: string
  clause_checksum?: string | null
  severity: Severity
  verification_tier: VerificationTier
  measured_value: string
  required_threshold: string
  element_refs: ElementRef[]
  summary: string
  suggested_fixes: string[]
  exemption_reason?: string | null
  cross_agency_conflict_ids: string[]
  status: string
}

export interface TravelPathOverlay {
  room_id: string
  room_name: string
  storey_name: string
  mode: string
  distance_m: number
  limit_m: number
  compliant: boolean
  polyline_world_mm: number[][]
}

export type LLMProvider = 'gemini' | 'anthropic' | 'openai_compatible'

export type ThinkingLevel = 'low' | 'medium' | 'high'

export interface ModelCatalogEntry {
  model_id: string
  provider: LLMProvider
  label: string
  tier: string
  default: boolean
  supports_thinking_effort: boolean
}

export interface EnvProvidersConfigured {
  gemini: boolean
  anthropic: boolean
  openai_compatible: boolean
  vertex_ai: boolean
}

export interface ModelsCatalogResponse {
  default_model: string
  models: ModelCatalogEntry[]
  env_providers_configured: EnvProvidersConfigured
}

export interface LLMConfigPayload {
  provider?: LLMProvider
  model_id?: string
  api_key?: string
  base_url?: string
  thinking_level?: ThinkingLevel
  custom_model_id?: string
}

export interface ByokSessionSettings {
  geminiApiKey: string
  anthropicApiKey: string
  openaiApiKey: string
  openaiBaseUrl: string
  openaiCustomModelId: string
}

export interface ComplianceRunResult {
  run_id: string
  project_id: string
  created_at: string
  status: string
  project_context: ProjectContext
  skill_versions: Record<string, string>
  amendment_alerts: AmendmentAlert[]
  findings: ComplianceFinding[]
  exemptions: ComplianceFinding[]
  trace: TraceEvent[]
  summary_counts: Record<string, number>
  travel_paths: TravelPathOverlay[]
  agent_notes: Record<string, string>
  active_model_id?: string | null
  active_model_label?: string | null
  active_provider?: string | null
  llm_mode?: string
}

export interface SkillSummary {
  skill_id: string
  version: string
  agency: string
  code_name: string
  edition: string
  clause_count: number
  table_count: number
  checker_count: number
  has_ids: boolean
}

export interface SampleCatalogItem {
  sample_id: string
  title: string
  file_type: string
  filename: string
  description: string
  available: boolean
}
