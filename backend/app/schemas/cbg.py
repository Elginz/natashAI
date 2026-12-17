"""Canonical Building Graph (CBG) schema definitions."""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from app.schemas.remediation import RevisionMarkup


class SourcePrecision(str, Enum):
    BIM_EXACT = "bim_exact"
    CAD_LAYERED = "cad_layered"
    PDF_VECTOR_CALIBRATED = "pdf_vector_calibrated"
    PDF_RASTER_UNCONFIRMED = "pdf_raster_unconfirmed"


class ElementRef(BaseModel):
    ifc_guid: Optional[str] = None
    element_name: Optional[str] = None
    element_type: Optional[str] = None
    revit_element_id: Optional[int] = None
    revit_unique_id: Optional[str] = None
    revit_parent_id: Optional[str] = None
    dxf_handle: Optional[str] = None
    storey_name: Optional[str] = None
    viewport_id: Optional[str] = None
    page_num: Optional[int] = None
    bbox_norm: Optional[List[float]] = None
    bbox_world_mm: Optional[List[float]] = None
    point_world_mm: Optional[List[float]] = None
    path_polyline_world_mm: Optional[List[List[float]]] = None


class RoomNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    dxf_handle: Optional[str] = None
    name: str
    room_type: str = "general"
    storey_name: str = "Level 01"
    polygon_mm: List[List[float]] = Field(default_factory=list)
    area_sqm: Optional[float] = None
    clear_width_mm: Optional[float] = None
    clear_length_mm: Optional[float] = None
    max_depth_mm: Optional[float] = None
    height_mm: Optional[float] = None
    is_air_conditioned: bool = False
    is_mechanically_ventilated: bool = False
    is_accessible_washroom: bool = False
    is_open_plan: bool = False
    is_exit_stair: bool = False
    is_exit_discharge: bool = False
    scupper_drain_width_mm: Optional[float] = None
    scupper_drain_depth_mm: Optional[float] = None
    scupper_drain_flush_to_wall: Optional[bool] = None
    viewport_id: Optional[str] = None
    page_num: Optional[int] = None
    bbox_norm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class DoorNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    dxf_handle: Optional[str] = None
    name: str
    storey_name: str = "Level 01"
    position_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    overall_width_mm: Optional[float] = None
    overall_height_mm: Optional[float] = None
    lining_thickness_mm: Optional[float] = None
    panel_depth_mm: Optional[float] = None
    clear_width_mm: Optional[float] = None
    clear_width_method: str = "unverified"
    is_external: bool = False
    is_exit_door: bool = False
    is_accessible_route: bool = True
    fire_rating: Optional[str] = None
    is_self_closing: bool = False
    pull_side_latch_clearance_mm: Optional[float] = None
    push_side_latch_clearance_mm: Optional[float] = None
    opening_force_n: Optional[float] = None
    connects_room_ids: List[str] = Field(default_factory=list)
    viewport_id: Optional[str] = None
    page_num: Optional[int] = None
    bbox_norm: Optional[List[float]] = None
    bbox_world_mm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class StairFlightNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    parent_stair_guid: Optional[str] = None
    name: str
    storey_name: str = "Level 01"
    position_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    number_of_risers: Optional[int] = None
    number_of_treads: Optional[int] = None
    riser_height_mm: Optional[float] = None
    tread_length_mm: Optional[float] = None
    riser_heights_mm: List[float] = Field(default_factory=list)
    tread_lengths_mm: List[float] = Field(default_factory=list)
    is_tapered: bool = False
    tapered_tread_at_500mm: Optional[float] = None
    width_mm: Optional[float] = None
    has_intermediate_handrail: bool = False
    is_exit_stair: bool = True
    stair_category: str = "general"
    headroom_mm: Optional[float] = None
    headroom_method: str = "unverified"
    bbox_world_mm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class RampFlightNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    name: str
    storey_name: str = "Level 01"
    position_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    run_length_mm: Optional[float] = None
    rise_mm: Optional[float] = None
    gradient_ratio: Optional[float] = None  # 1:X where X = run_length_mm / rise_mm
    width_mm: Optional[float] = None
    top_landing_length_mm: Optional[float] = None
    bottom_landing_length_mm: Optional[float] = None
    is_kerb_ramp: bool = False
    has_handrails_both_sides: bool = True
    bbox_world_mm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class RailingNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    name: str
    storey_name: str = "Level 01"
    position_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    height_mm: Optional[float] = None
    max_gap_mm: Optional[float] = None
    has_climbable_horizontal_rails: bool = False
    location_type: str = "standard"  # standard, window_sill, fixed_seating_gallery, stair_flight
    drop_height_mm: Optional[float] = None
    bbox_world_mm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class WindowNode(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    name: str
    storey_name: str = "Level 01"
    room_id: Optional[str] = None
    position_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0])
    width_mm: Optional[float] = None
    height_mm: Optional[float] = None
    window_type: str = "casement"  # casement, top_hung, sliding, fixed_louver, fixed
    opening_angle_deg: Optional[float] = None
    sill_height_mm: Optional[float] = None
    effective_openable_area_sqm: Optional[float] = None
    bbox_world_mm: Optional[List[float]] = None
    source_precision: SourcePrecision = SourcePrecision.BIM_EXACT
    properties: Dict[str, Any] = Field(default_factory=dict)


class WallSegment(BaseModel):
    id: str
    ifc_guid: Optional[str] = None
    dxf_handle: Optional[str] = None
    name: str = "Wall"
    storey_name: str = "Level 01"
    start_mm: List[float]
    end_mm: List[float]
    thickness_mm: float = 150.0
    height_mm: float = 3000.0
    is_external: bool = False
    fire_rating: Optional[str] = None


class MeshPart(BaseModel):
    ifc_guid: str
    ifc_type: str
    name: str
    storey_name: str
    color_hex: str = "#cbd5e1"
    opacity: float = 1.0
    bbox_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0, 0.0, 0.0])
    vertices: List[float] = Field(default_factory=list)
    indices: List[int] = Field(default_factory=list)


class IfcSpaceAudit(BaseModel):
    total_spaces: int = 0
    has_corridor_space: bool = False
    has_washroom_space: bool = False
    overlapping_space_pairs: List[List[str]] = Field(default_factory=list)
    centerline_modeled_warnings: List[str] = Field(default_factory=list)
    missing_space_warnings: List[str] = Field(default_factory=list)
    unit_scale_to_mm: float = 1.0
    original_length_unit: str = "MILLIMETRE"


class DxfAudit(BaseModel):
    insunits_code: int = 4
    insunits_name: str = "Millimeters"
    unit_scale_to_mm: float = 1.0
    xref_blocks: List[str] = Field(default_factory=list)
    anonymous_blocks: List[str] = Field(default_factory=list)
    exploded_door_warnings: List[str] = Field(default_factory=list)
    layers: List[str] = Field(default_factory=list)
    layer_mapping: Dict[str, str] = Field(default_factory=dict)
    layer_mapping_confirmed: bool = False


class ViewportScaleBox(BaseModel):
    viewport_id: str
    label: str
    page_num: int = 1
    bbox_norm: List[float]  # [x0, y0, x1, y1] in 0..1
    point_a_norm: Optional[List[float]] = None
    point_b_norm: Optional[List[float]] = None
    known_distance_mm: Optional[float] = None
    mm_per_norm_x: Optional[float] = None
    mm_per_norm_y: Optional[float] = None
    scale_ratio_label: Optional[str] = None
    confirmed: bool = False


class PdfPageMeta(BaseModel):
    page_num: int
    width_pt: float
    height_pt: float
    width_px: int
    height_px: int
    dpi: int = 150
    image_url: Optional[str] = None
    has_vector_paths: bool = False
    vector_segment_count: int = 0
    vector_rects_norm: List[List[float]] = Field(default_factory=list)
    text_labels: List[Dict[str, Any]] = Field(default_factory=list)
    viewports: List[ViewportScaleBox] = Field(default_factory=list)


class StoreyData(BaseModel):
    name: str
    elevation_mm: float = 0.0
    floor_to_floor_mm: float = 3600.0
    bounds_mm: List[float] = Field(default_factory=lambda: [0.0, 0.0, 30000.0, 20000.0])
    rooms: List[RoomNode] = Field(default_factory=list)
    doors: List[DoorNode] = Field(default_factory=list)
    stair_flights: List[StairFlightNode] = Field(default_factory=list)
    ramps: List[RampFlightNode] = Field(default_factory=list)
    railings: List[RailingNode] = Field(default_factory=list)
    windows: List[WindowNode] = Field(default_factory=list)
    walls: List[WallSegment] = Field(default_factory=list)


class CanonicalBuildingGraph(BaseModel):
    project_id: str
    filename: str
    file_type: str  # ifc, dxf, pdf, png
    source_precision: SourcePrecision
    building_name: str = "Untitled Singapore Project"
    storeys: List[StoreyData] = Field(default_factory=list)
    meshes: List[MeshPart] = Field(default_factory=list)
    ifc_space_audit: Optional[IfcSpaceAudit] = None
    dxf_audit: Optional[DxfAudit] = None
    pdf_pages: List[PdfPageMeta] = Field(default_factory=list)
    draft_overlays: List[Dict[str, Any]] = Field(default_factory=list)
    revision_markups: List[RevisionMarkup] = Field(default_factory=list)
    topology_confirmed: bool = True
    parse_warnings: List[str] = Field(default_factory=list)
    source_file_path: Optional[str] = None
