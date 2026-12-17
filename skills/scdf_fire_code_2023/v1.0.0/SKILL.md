---
name: scdf-fire-code-2023
description: Evaluates Singapore SCDF Fire Code 2023 Chapter 2 means of escape, Table 2.2A travel distances, exit widths, and fire-rated door metadata.
---

# SCDF Fire Code 2023 Specialist Skill (Chapter 2 Means of Escape)

## Scope
Evaluates Singapore fire safety means of escape under SCDF Code of Practice for Fire Precautions in Buildings 2023 (including staggered amendment batches 4th, 5th, and 6th Batch).

## Deterministic Verification Rules
- **Table 2.2A Travel Distance (Cl. 2.2.6):** Measure natural escape path via a 400 mm inward wall-offset navigation graph from the most remote point of each occupiable room to the nearest exit staircase or final exit discharge. For open-plan spaces without fixed partitions, apply the direct distance rule (two-thirds of the Table 2.2A maximum travel distance).
- **Exit Door Clear Width (Cl. 2.2.11 / Cl. 2.3.9):** Measure clear opening width at 90 degrees (never raw frame `OverallWidth`). Minimum 850 mm clear width for exit doors. Flag unstyled doors lacking lining/panel or `SGPset_*` data as `TIER3_MISSING_DATA`.
- **Escape Corridor & Exit Staircase Width (Cl. 2.2.11 / Cl. 2.3.3):** Minimum 1200 mm escape corridor width (Purpose Group IV/V) and minimum 1000 mm clear exit staircase width. Any exit staircase wider than 2000 mm must provide an intermediate handrail.
- **Fire-Rated Door Metadata (IDS 1.0):** All internal `IfcDoor` elements on protected shafts or exit routes must carry `Pset_DoorCommon.FireRating` (`IFCLABEL`).

## Cross-Agency Conflict Checklist
- **SCDF Self-Closing Fire Door vs BCA Accessibility 2025 Opening Force & Maneuvering Clearance:** Self-closing fire doors required by SCDF Cl. 2.3.9 often generate opening forces exceeding BCA Accessibility 2025 limits (<= 30 N) or lack required pull-side latch clearance (>= 600 mm). Flag this tension explicitly and propose hold-open magnetic devices linked to the fire alarm or power-assisted closers.
- **SCDF Fire Compartmentation vs BCA Natural Ventilation:** Enclosing an office room with fire-rated partitions can cut off natural ventilation flow under Approved Document Section G unless mechanical ventilation to SS 553 is provided.
