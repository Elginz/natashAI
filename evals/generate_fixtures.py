#!/usr/bin/env python3
"""Generate 4 golden real-style architectural test fixtures for natashAI.

Outputs under evals/fixtures/:
  1. sg_office_tower_level3.ifc  (IFC4 / IFC-SG commercial office with seeded violations + exemptions)
  2. sg_dirty_regression.ifc     (Dirty BIM in METRE units: missing corridor IfcSpace, unstyled B-Rep door, missing FireRating)
  3. sg_office_floorplan_2d.dxf  (2D CAD DXF with $INSUNITS=4, *U anonymous block, exploded door arcs)
  4. sg_office_floorplan_2d.pdf  (Multi-scale 1:100 main plan + 1:20 washroom detail vector PDF)
"""
from __future__ import annotations

import os
from typing import Any, Dict, List, Tuple

import ezdxf
import ifcopenshell
import ifcopenshell.api
from reportlab.lib import colors
from reportlab.lib.pagesizes import A3, landscape
from reportlab.pdfgen import canvas

FIXTURES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def _make_box_rep(
    model: ifcopenshell.file,
    context: Any,
    dx: float,
    dy: float,
    dz: float,
) -> Any:
    """Create an IFC4 ExtrudedAreaSolid box from (0,0,0) to (dx,dy,dz) in file units."""
    rect = model.create_entity(
        "IfcRectangleProfileDef",
        ProfileType="AREA",
        Position=model.create_entity(
            "IfcAxis2Placement2D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(dx / 2.0, dy / 2.0)),
        ),
        XDim=float(dx),
        YDim=float(dy),
    )
    solid = model.create_entity(
        "IfcExtrudedAreaSolid",
        SweptArea=rect,
        Position=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(0.0, 0.0, 0.0)),
        ),
        ExtrudedDirection=model.create_entity("IfcDirection", DirectionRatios=(0.0, 0.0, 1.0)),
        Depth=float(dz),
    )
    return model.create_entity(
        "IfcShapeRepresentation",
        ContextOfItems=context,
        RepresentationIdentifier="Body",
        RepresentationType="SweptSolid",
        Items=[solid],
    )


def _place_entity(
    model: ifcopenshell.file,
    entity: Any,
    x: float,
    y: float,
    z: float,
    context: Any,
    dx: float,
    dy: float,
    dz: float,
) -> None:
    entity.ObjectPlacement = model.create_entity(
        "IfcLocalPlacement",
        RelativePlacement=model.create_entity(
            "IfcAxis2Placement3D",
            Location=model.create_entity("IfcCartesianPoint", Coordinates=(float(x), float(y), float(z))),
        ),
    )
    rep = _make_box_rep(model, context, dx, dy, dz)
    entity.Representation = model.create_entity("IfcProductDefinitionShape", Representations=[rep])


def _add_pset(model: ifcopenshell.file, entity: Any, pset_name: str, props: Dict[str, Any]) -> None:
    pset = ifcopenshell.api.run("pset.add_pset", model, product=entity, name=pset_name)
    ifcopenshell.api.run("pset.edit_pset", model, pset=pset, properties=props)


def _create_base_ifc(project_name: str, building_name: str, storey_name: str, use_meters: bool = False):
    model = ifcopenshell.api.run("project.create_file", version="IFC4")
    project = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcProject", name=project_name)
    if use_meters:
        ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "METERS"})
    else:
        ifcopenshell.api.run("unit.assign_unit", model, length={"is_metric": True, "raw": "MILLIMETERS"})

    ctx3d = ifcopenshell.api.run("context.add_context", model, context_type="Model")
    body_ctx = ifcopenshell.api.run(
        "context.add_context",
        model,
        context_type="Model",
        context_identifier="Body",
        target_view="MODEL_VIEW",
        parent=ctx3d,
    )
    site = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSite", name="Singapore Site")
    building = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuilding", name=building_name)
    storey = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcBuildingStorey", name=storey_name)
    storey.Elevation = 0.0

    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=project, products=[site])
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=site, products=[building])
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=building, products=[storey])
    return model, body_ctx, storey


def generate_sg_office_tower_level3_ifc(out_path: str) -> None:
    """Create rich commercial office IFC4/IFC-SG model in millimeters with seeded violations and exemptions."""
    model, body_ctx, storey = _create_base_ifc(
        project_name="natashAI Marina Office Tower",
        building_name="Marina Commercial Tower - Level 03",
        storey_name="Level 03",
        use_meters=False,
    )

    # 1. Floor Slab (24m x 14m) + Low Soffit Slab over Stair Flight 1 (creates 1820mm headroom clash!)
    floor_slab = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSlab", name="L03 Structural Floor Slab")
    _place_entity(model, floor_slab, 0, 0, -200, body_ctx, 24000, 14000, 200)
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[floor_slab])

    soffit_slab = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSlab", name="Overhead Mezzanine Soffit Above Stair S1")
    _place_entity(model, soffit_slab, 21400, 4200, 2550, body_ctx, 2600, 3200, 250)
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[soffit_slab])

    # 2. Architectural Walls (Perimeter + Internal Partitions)
    walls_spec: List[Tuple[str, float, float, float, float, bool]] = [
        ("North Perimeter Wall", 0, 13800, 24000, 200, True),
        ("South Perimeter Wall", 0, 0, 24000, 200, True),
        ("West Perimeter Wall", 0, 0, 200, 14000, True),
        ("East Perimeter Wall", 23800, 0, 200, 14000, True),
        ("South Corridor Wall", 200, 5500, 21300, 150, False),
        ("North Corridor Wall", 200, 6850, 21300, 150, False),
        ("Meeting 3B East Partition", 6000, 200, 150, 5300, False),
        ("Studio East Partition", 16000, 200, 150, 5300, False),
        ("Stair S1 West Fire Wall", 21500, 200, 200, 13600, False),
        ("Washroom East Wall", 1820, 7000, 150, 1800, False),
        ("Washroom North Wall", 200, 8650, 1770, 150, False),
    ]
    for wname, wx, wy, wdx, wdy, is_ext in walls_spec:
        w = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcWall", name=wname)
        _place_entity(model, w, wx, wy, 0, body_ctx, wdx, wdy, 3200)
        _add_pset(model, w, "Pset_WallCommon", {"IsExternal": is_ext, "FireRating": "2 HR" if "Fire" in wname else "1 HR"})
        ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[w])

    # 3. IfcSpace Rooms (Net internal boxes)
    spaces_spec: List[Tuple[str, float, float, float, float, Dict[str, Any]]] = [
        (
            "Corridor North",
            200, 5650, 21300, 1200,  # 1200mm wide: passes SCDF 1200mm, fails BCA Accessibility 1500mm!
            {
                "RoomType": "corridor",
                "ScupperDrainWidth_mm": 180.0,  # Fails BCA 4.3.1 (> 150mm)
                "ScupperDrainDepth_mm": 65.0,   # Fails BCA 4.3.1 (> 50mm)
                "ScupperDrainFlushToWall": False,
            },
        ),
        (
            "Meeting Room 3B",
            200, 200, 5800, 5300,  # Dead-end at west end -> ~21m travel path to Stair S1 (> 15m one-way!)
            {"RoomType": "meeting_room", "IsAirConditioned": True},
        ),
        (
            "Open Plan Studio",
            6150, 200, 9850, 5300,  # 52.2 sqm naturally ventilated -> Window W-01 at 22 deg yields 0% (< 5% -> AD-G.3.2.1 fail!)
            {"RoomType": "office", "IsAirConditioned": False, "IsMechanicallyVentilated": False},
        ),
        (
            "Server Room 3A (AC)",
            16150, 200, 5350, 5300,  # No windows, air-conditioned -> explicit EXEMPT for AD-G.3.2.1!
            {"RoomType": "server_room", "IsAirConditioned": True, "IsMechanicallyVentilated": True},
        ),
        (
            "Accessible Washroom L03",
            200, 7000, 1620, 1650,  # 1620 x 1650 mm -> fails BCA 5.3.1 (>= 1750 x 1750 mm!)
            {"RoomType": "accessible_washroom", "IsAccessibleWashroom": True, "IsMechanicallyVentilated": True},
        ),
        (
            "Executive Suite 3C",
            1970, 7000, 19530, 6800,
            {"RoomType": "office", "IsAirConditioned": True},
        ),
        (
            "Staircase S1 Core",
            21700, 3500, 2100, 6500,
            {"RoomType": "staircase", "IsExitStair": True, "IsMechanicallyVentilated": True},
        ),
    ]
    for sname, sx, sy, sdx, sdy, props in spaces_spec:
        sp = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSpace", name=sname)
        sp.LongName = sname
        _place_entity(model, sp, sx, sy, 0, body_ctx, sdx, sdy, 3000)
        _add_pset(model, sp, "SGPset_SpaceCommon", props)
        ifcopenshell.api.run("aggregate.assign_object", model, relating_object=storey, products=[sp])

    # 4. Doors with real Lining/Panel properties & SGPset properties
    # D-301: 900mm rough frame - 2*40mm lining - 45mm panel = 775mm clear width (< 850mm!)
    d301 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-301 (Meeting 3B)")
    d301.OverallWidth = 900.0
    d301.OverallHeight = 2100.0
    _place_entity(model, d301, 4600, 5480, 0, body_ctx, 900, 180, 2100)
    _add_pset(model, d301, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "1 HR"})
    _add_pset(model, d301, "SGPset_DoorCommon", {"IsExitDoor": False, "IsAccessibleRoute": True})
    lining301 = model.create_entity("IfcDoorLiningProperties", GlobalId=ifcopenshell.guid.new(), Name="D301 Lining", LiningThickness=40.0)
    panel301 = model.create_entity("IfcDoorPanelProperties", GlobalId=ifcopenshell.guid.new(), Name="D301 Panel", PanelDepth=45.0, PanelOperation="SWINGING", PanelPosition="LEFT")
    model.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[d301], RelatingPropertyDefinition=lining301)
    model.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[d301], RelatingPropertyDefinition=panel301)
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d301])

    # D-302: Exit Stair S1 Fire Door -> compliant 910mm clear width, but SelfClosing + 48N force + 420mm pull clearance
    # Triggers BCA-ACC2025-4.4.3 AND SCDF vs BCA Cross-Agency Conflict!
    d302 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-302 (Exit Stair S1)")
    d302.OverallWidth = 1020.0
    d302.OverallHeight = 2100.0
    _place_entity(model, d302, 21480, 5750, 0, body_ctx, 220, 1020, 2100)
    _add_pset(model, d302, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "2 HR", "SelfClosing": True})
    _add_pset(
        model,
        d302,
        "SGPset_DoorCommon",
        {
            "ClearOpeningWidth": 910.0,
            "IsExitDoor": True,
            "IsAccessibleRoute": True,
            "PullSideLatchClearance_mm": 420.0,
            "PushSideLatchClearance_mm": 350.0,
            "OpeningForceN": 48.0,
        },
    )
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d302])

    # D-303: Accessible Washroom Door (compliant 860mm clear width)
    d303 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-303 (Accessible Washroom)")
    d303.OverallWidth = 960.0
    d303.OverallHeight = 2100.0
    _place_entity(model, d303, 700, 6830, 0, body_ctx, 960, 180, 2100)
    _add_pset(model, d303, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "0 HR"})
    _add_pset(model, d303, "SGPset_DoorCommon", {"ClearOpeningWidth": 860.0, "IsAccessibleRoute": True})
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d303])

    # D-304: Open Plan Studio Door (compliant 900mm clear width)
    d304 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-304 (Open Plan Studio)")
    d304.OverallWidth = 1000.0
    d304.OverallHeight = 2100.0
    _place_entity(model, d304, 10500, 5480, 0, body_ctx, 1000, 180, 2100)
    _add_pset(model, d304, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "1 HR"})
    _add_pset(model, d304, "SGPset_DoorCommon", {"ClearOpeningWidth": 900.0, "IsAccessibleRoute": True})
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d304])

    # D-305: Executive Suite Door
    d305 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-305 (Executive Suite 3C)")
    d305.OverallWidth = 1000.0
    d305.OverallHeight = 2100.0
    _place_entity(model, d305, 11000, 6830, 0, body_ctx, 1000, 180, 2100)
    _add_pset(model, d305, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "1 HR"})
    _add_pset(model, d305, "SGPset_DoorCommon", {"ClearOpeningWidth": 900.0, "IsAccessibleRoute": True})
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d305])

    # D-306: Server Room Door
    d306 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-306 (Server Room 3A)")
    d306.OverallWidth = 1000.0
    d306.OverallHeight = 2100.0
    _place_entity(model, d306, 18500, 5480, 0, body_ctx, 1000, 180, 2100)
    _add_pset(model, d306, "Pset_DoorCommon", {"IsExternal": False, "FireRating": "2 HR"})
    _add_pset(model, d306, "SGPset_DoorCommon", {"ClearOpeningWidth": 900.0, "IsAccessibleRoute": False})
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d306])

    # 5. Multi-Flight Staircase (Parent IfcStair + 2 Child IfcStairFlights)
    stair_parent = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcStair", name="Exit Staircase S1")
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[stair_parent])

    sf1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcStairFlight", name="Stair S1 - Lower Flight")
    sf1.NumberOfRisers = 10
    sf1.NumberOfTreads = 9
    sf1.RiserHeight = 182.0   # Fails AD-E.3.4.1 (> 175mm)
    sf1.TreadLength = 260.0   # Fails AD-E.3.4.2 (< 275mm general)
    _place_entity(model, sf1, 21800, 4400, 0, body_ctx, 1200, 2600, 1820)
    _add_pset(
        model,
        sf1,
        "SGPset_StairCommon",
        {
            "Width_mm": 1200.0,
            "IsExitStair": True,
            "StairCategory": "general",
            "RiserHeights_mm": "175,175,184,175,175",  # 9mm variance -> fails AD-E.3.4.4 (> 5mm)
        },
    )
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=stair_parent, products=[sf1])

    sf2 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcStairFlight", name="Stair S1 - Grand Lobby Flight")
    sf2.NumberOfRisers = 10
    sf2.NumberOfTreads = 9
    sf2.RiserHeight = 165.0
    sf2.TreadLength = 280.0
    _place_entity(model, sf2, 21800, 7600, 1820, body_ctx, 2250, 2500, 1650)
    _add_pset(
        model,
        sf2,
        "SGPset_StairCommon",
        {
            "Width_mm": 2250.0,  # > 2000mm without intermediate handrail -> fails FC2023-CL-2.3.3!
            "HasIntermediateHandrail": False,
            "IsExitStair": True,
            "StairCategory": "general",
            "ClearHeadroom": 2400.0,
        },
    )
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=stair_parent, products=[sf2])

    # 6. Accessible Ramp (1:12 gradient with 10.2m run > 9.0m Table 5 limit)
    ramp1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcRampFlight", name="North Lobby Ramp R1")
    _place_entity(model, ramp1, 4000, 10200, 0, body_ctx, 10200, 1300, 850)
    _add_pset(
        model,
        ramp1,
        "SGPset_RampCommon",
        {
            "RunLength_mm": 10200.0,
            "Rise_mm": 850.0,
            "GradientRatio": 12.0,
            "Width_mm": 1300.0,
            "TopLandingLength_mm": 1600.0,
            "BottomLandingLength_mm": 1200.0,  # < 1500mm!
        },
    )
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[ramp1])

    # 7. Railings (1 failing balcony barrier + 1 valid 920mm window sill EXEMPT!)
    rail1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcRailing", name="Sky Terrace Barrier B1")
    _place_entity(model, rail1, 14500, 13400, 0, body_ctx, 5000, 100, 950)
    _add_pset(
        model,
        rail1,
        "SGPset_RailingCommon",
        {
            "Height_mm": 950.0,  # < 1000mm standard
            "MaxGap_mm": 115.0,  # > 100mm sphere test
            "HasClimbableHorizontalRails": True,  # fails AD-H.3.4A
            "LocationType": "standard",
            "DropHeight_mm": 3600.0,
        },
    )
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[rail1])

    rail2 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcRailing", name="Executive Window Sill Guard B2")
    _place_entity(model, rail2, 6000, 13450, 0, body_ctx, 4000, 100, 920)
    _add_pset(
        model,
        rail2,
        "SGPset_RailingCommon",
        {
            "Height_mm": 920.0,  # >= 900mm window sill statutory allowance -> explicit EXEMPT!
            "MaxGap_mm": 80.0,
            "HasClimbableHorizontalRails": False,
            "LocationType": "window_sill",
            "DropHeight_mm": 3600.0,
        },
    )
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[rail2])

    # 8. Window in Open Plan Studio with 22 deg casement angle -> 0% effective area
    win1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcWindow", name="Window W-01 (Open Plan Studio)")
    win1.OverallWidth = 2400.0
    win1.OverallHeight = 1400.0
    _place_entity(model, win1, 9500, 0, 950, body_ctx, 2400, 200, 1400)
    _add_pset(
        model,
        win1,
        "SGPset_WindowCommon",
        {
            "WindowType": "casement",
            "OpeningAngleDeg": 22.0,
            "SillHeight_mm": 950.0,
            "RoomName": "Open Plan Studio",
        },
    )
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[win1])

    model.write(out_path)


def generate_sg_dirty_regression_ifc(out_path: str) -> None:
    """Create a dirty BIM model in METRE units to verify unit scaling, missing IfcSpace,
    unstyled B-Rep door (TIER3_MISSING_DATA), and missing FireRating (IDS 1.0 failure).
    """
    model, body_ctx, storey = _create_base_ifc(
        project_name="SG Dirty BIM Regression Model",
        building_name="Dirty Regression Block B (Metre Units)",
        storey_name="Level 02",
        use_meters=True,
    )

    slab = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSlab", name="L02 Floor Slab")
    _place_entity(model, slab, 0.0, 0.0, -0.2, body_ctx, 16.0, 10.0, 0.2)
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[slab])

    w1 = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcWall", name="North Wall")
    _place_entity(model, w1, 0.0, 9.8, 0.0, body_ctx, 16.0, 0.2, 3.0)
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[w1])

    # Intentionally omit any corridor IfcSpace! Only include Office Pod A.
    sp = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcSpace", name="Office Pod A")
    sp.LongName = "Office Pod A"
    _place_entity(model, sp, 0.2, 0.2, 0.0, body_ctx, 8.0, 6.0, 3.0)
    _add_pset(model, sp, "SGPset_SpaceCommon", {"RoomType": "office", "IsAirConditioned": True})
    ifcopenshell.api.run("aggregate.assign_object", model, relating_object=storey, products=[sp])

    # Unstyled B-Rep Door: OverallWidth = 0.90 m, NO lining properties, NO SGPset clear width,
    # AND missing Pset_DoorCommon.FireRating -> triggers BOTH TIER3_MISSING_DATA and IDS 1.0 fail!
    d_dirty = ifcopenshell.api.run("root.create_entity", model, ifc_class="IfcDoor", name="Door D-Unstyled-NoFireRating")
    d_dirty.OverallWidth = 0.90
    d_dirty.OverallHeight = 2.10
    _place_entity(model, d_dirty, 8.2, 3.0, 0.0, body_ctx, 0.2, 0.9, 2.1)
    _add_pset(model, d_dirty, "Pset_DoorCommon", {"IsExternal": False})  # FireRating intentionally omitted!
    _add_pset(model, d_dirty, "SGPset_DoorCommon", {"IsExitDoor": True, "IsAccessibleRoute": True})
    ifcopenshell.api.run("spatial.assign_container", model, relating_structure=storey, products=[d_dirty])

    model.write(out_path)


def generate_sg_office_floorplan_dxf(out_path: str) -> None:
    """Create a 2D AutoCAD DXF office floorplan ($INSUNITS=4 mm) with seeded violations."""
    doc = ezdxf.new("R2010")
    doc.header["$INSUNITS"] = 4  # Millimeters
    for lyr in ("A-WALL", "A-DOOR", "A-ROOM", "A-STAIR", "A-ANNO"):
        if lyr not in doc.layers:
            doc.layers.add(lyr)

    # Seed an anonymous dynamic block (*U12) so DXF auditor detects it
    anon = doc.blocks.new(name="*U12")
    anon.add_line((0, 0), (900, 0))

    msp = doc.modelspace()

    # Exterior walls (22000 x 12000 mm)
    msp.add_lwpolyline([(0, 0), (22000, 0), (22000, 12000), (0, 12000)], close=True, dxfattribs={"layer": "A-WALL"})
    # Corridor walls creating an 1150 mm narrow corridor (fails SCDF 1200mm & BCA 1500mm!)
    msp.add_line((0, 5000), (19500, 5000), dxfattribs={"layer": "A-WALL"})
    msp.add_line((0, 6150), (19500, 6150), dxfattribs={"layer": "A-WALL"})
    msp.add_line((19500, 0), (19500, 12000), dxfattribs={"layer": "A-WALL"})

    # Room polylines on A-ROOM
    msp.add_lwpolyline([(200, 200), (5800, 200), (5800, 4900), (200, 4900)], close=True, dxfattribs={"layer": "A-ROOM"})
    msp.add_text("Meeting Room West", dxfattribs={"layer": "A-ANNO", "height": 250}).set_placement((1500, 2500))

    msp.add_lwpolyline([(200, 5000), (19500, 5000), (19500, 6150), (200, 6150)], close=True, dxfattribs={"layer": "A-ROOM"})
    msp.add_text("Main Office Corridor", dxfattribs={"layer": "A-ANNO", "height": 250}).set_placement((9000, 5500))

    msp.add_lwpolyline([(200, 6250), (1850, 6250), (1850, 7900), (200, 7900)], close=True, dxfattribs={"layer": "A-ROOM"})
    msp.add_text("Accessible Washroom", dxfattribs={"layer": "A-ANNO", "height": 200}).set_placement((400, 7100))

    msp.add_lwpolyline([(19600, 3800), (21800, 3800), (21800, 8200), (19600, 8200)], close=True, dxfattribs={"layer": "A-ROOM"})
    msp.add_text("Exit Staircase S1", dxfattribs={"layer": "A-ANNO", "height": 250}).set_placement((19800, 5800))

    # Stair polyline on A-STAIR
    msp.add_lwpolyline([(19800, 4200), (20750, 4200), (20750, 7800), (19800, 7800)], close=True, dxfattribs={"layer": "A-STAIR"})

    # Exploded door arcs on A-DOOR
    # D1 Meeting Room door: 820 mm radius -> ~770 mm clear (< 850mm!)
    msp.add_arc(center=(4500, 5000), radius=820, start_angle=0, end_angle=90, dxfattribs={"layer": "A-DOOR"})
    msp.add_text("D1 Meeting Door", dxfattribs={"layer": "A-ANNO", "height": 200}).set_placement((4300, 4600))

    # D2 Exit Stair door: 980 mm radius -> ~930 mm clear (compliant)
    msp.add_arc(center=(19500, 5550), radius=980, start_angle=90, end_angle=180, dxfattribs={"layer": "A-DOOR"})
    msp.add_text("D2 EXIT FR 2HR", dxfattribs={"layer": "A-ANNO", "height": 200}).set_placement((18400, 5600))

    doc.saveas(out_path)


def generate_sg_office_floorplan_pdf(out_path: str) -> None:
    """Create a multi-scale vector architectural PDF: 1:100 Main Plan + 1:20 Washroom Detail."""
    w, h = landscape(A3)  # 1190.55 x 841.89 pt
    c = canvas.Canvas(out_path, pagesize=(w, h))
    c.setTitle("SG Office Level 03 - Multi-Scale Architectural Sheet")

    # Outer border
    c.setStrokeColor(colors.HexColor("#1e293b"))
    c.setLineWidth(1.5)
    c.rect(24, 24, w - 48, h - 48)

    # Title bar
    c.setFillColor(colors.HexColor("#0f172a"))
    c.rect(24, h - 62, w - 48, 38, stroke=0, fill=1)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, h - 46, "SINGAPORE COMMERCIAL OFFICE L03 - MULTI-SCALE ARCHITECTURAL SHEET (1:100 & 1:20)")

    # Left Viewport (1:100 Main Plan)
    # At 1:100 on paper, 10000 mm = 100 mm = 283.465 pt
    scale_100 = (100.0 / 25.4 * 72.0) / 10000.0  # pt per mm
    c.setStrokeColor(colors.HexColor("#64748b"))
    c.setLineWidth(1.0)
    c.rect(40, 60, 700, h - 140)
    c.setFillColor(colors.HexColor("#0f172a"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(52, h - 98, "VIEWPORT A: MAIN OFFICE FLOORPLAN (SCALE 1:100)")

    # Draw 10.0m calibration scale bar inside Viewport A
    sb_x = 60
    sb_y = 95
    sb_len = 10000.0 * scale_100
    c.setStrokeColor(colors.HexColor("#0284c7"))
    c.setLineWidth(2.5)
    c.line(sb_x, sb_y, sb_x + sb_len, sb_y)
    c.line(sb_x, sb_y - 6, sb_x, sb_y + 6)
    c.line(sb_x + sb_len, sb_y - 6, sb_x + sb_len, sb_y + 6)
    c.setFillColor(colors.HexColor("#0369a1"))
    c.setFont("Helvetica-Bold", 9)
    c.drawString(sb_x + 4, sb_y + 10, "CALIBRATION BAR A: 10,000 mm (10.0 m)")

    # Draw Main Plan vector rooms at 1:100
    ox, oy = 70, 210
    c.setStrokeColor(colors.HexColor("#0f172a"))
    c.setLineWidth(2.0)
    c.rect(ox, oy, 22000 * scale_100, 12000 * scale_100)
    # Corridor (1350mm wide)
    c.setFillColor(colors.HexColor("#f1f5f9"))
    c.rect(ox, oy + 5000 * scale_100, 19500 * scale_100, 1350 * scale_100, stroke=1, fill=1)
    c.setFillColor(colors.HexColor("#1e293b"))
    c.setFont("Helvetica-Bold", 9)
    c.drawString(ox + 210, oy + 5450 * scale_100, "Main Office Corridor (1350 mm)")
    c.drawString(ox + 35, oy + 2200 * scale_100, "Meeting Room 3B")
    c.drawString(ox + 560, oy + 5600 * scale_100, "Exit Staircase S1")
    c.drawString(ox + 120, oy + 4600 * scale_100, "D1 Meeting Door (800 mm)")

    # Right Viewport (1:20 Accessible Washroom Detail)
    # At 1:20 on paper, 1000 mm = 50 mm = 141.732 pt
    scale_20 = (50.0 / 25.4 * 72.0) / 1000.0  # pt per mm
    c.setStrokeColor(colors.HexColor("#64748b"))
    c.setLineWidth(1.0)
    c.rect(760, 60, 390, h - 140)
    c.setFillColor(colors.HexColor("#0f172a"))
    c.setFont("Helvetica-Bold", 11)
    c.drawString(774, h - 98, "VIEWPORT B: ACCESSIBLE WASHROOM DETAIL (SCALE 1:20)")

    # Draw 1.0m calibration scale bar inside Viewport B
    sb2_x = 785
    sb2_y = 95
    sb2_len = 1000.0 * scale_20
    c.setStrokeColor(colors.HexColor("#0284c7"))
    c.setLineWidth(2.5)
    c.line(sb2_x, sb2_y, sb2_x + sb2_len, sb2_y)
    c.line(sb2_x, sb2_y - 6, sb2_x, sb2_y + 6)
    c.line(sb2_x + sb2_len, sb2_y - 6, sb2_x + sb2_len, sb2_y + 6)
    c.setFillColor(colors.HexColor("#0369a1"))
    c.setFont("Helvetica-Bold", 9)
    c.drawString(sb2_x + 4, sb2_y + 10, "CALIBRATION BAR B: 1,000 mm (1.0 m)")

    # Draw 1620 x 1650 mm washroom box at exact 1:20 scale
    wx, wy = 825, 290
    c.setFillColor(colors.HexColor("#e0f2fe"))
    c.setStrokeColor(colors.HexColor("#0f172a"))
    c.setLineWidth(2.2)
    c.rect(wx, wy, 1620 * scale_20, 1650 * scale_20, stroke=1, fill=1)
    c.setFillColor(colors.HexColor("#0f172a"))
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(wx + 24, wy + 115, "Accessible Washroom (1620 x 1650 mm)")
    c.setFont("Helvetica", 8.5)
    c.drawString(wx + 24, wy + 96, "WC & Grab Bar Detail - Verify 1750x1750mm Box")

    c.showPage()
    c.save()


def main() -> None:
    os.makedirs(FIXTURES_DIR, exist_ok=True)
    ifc_main = os.path.join(FIXTURES_DIR, "sg_office_tower_level3.ifc")
    ifc_dirty = os.path.join(FIXTURES_DIR, "sg_dirty_regression.ifc")
    dxf_path = os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.dxf")
    pdf_path = os.path.join(FIXTURES_DIR, "sg_office_floorplan_2d.pdf")

    generate_sg_office_tower_level3_ifc(ifc_main)
    generate_sg_dirty_regression_ifc(ifc_dirty)
    generate_sg_office_floorplan_dxf(dxf_path)
    generate_sg_office_floorplan_pdf(pdf_path)

    for p in (ifc_main, ifc_dirty, dxf_path, pdf_path):
        print(f"Generated fixture: {p} ({os.path.getsize(p):,} bytes)")


if __name__ == "__main__":
    main()
