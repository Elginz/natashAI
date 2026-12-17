---
name: bca-approved-doc
description: Evaluates Singapore BCA Approved Document Acceptable Solutions covering Section C headroom, Section E staircases, Section G natural ventilation with SS 553 AC/MV exemptions, and Section H safety barriers with 900 mm sill allowance.
---

# BCA Approved Document (Acceptable Solutions) Specialist Skill

## Scope
Evaluates Singapore Building Control Regulations Acceptable Solutions across:
- **Section C (Headroom):** Minimum 2.0 m clear vertical headroom along circulation routes and stair pitch lines (Cl. C.3.2.1).
- **Section E (Staircases):** Maximum 175 mm riser (Cl. E.3.4.1), minimum tread depth by building category (Cl. E.3.4.2), tapered tread at 500 mm from narrower end (Cl. E.3.4.3), and <= 5 mm riser/tread uniformity within a flight (Cl. E.3.4.4).
- **Section G (Ventilation):** Minimum 5% effective openable window area using angular reduction (`W * H * sin(theta)` when opening angle >= 30 deg, 0% when < 30 deg, 50% for fixed louvers) and maximum 12 m room depth (Cl. G.3.2.1, G.3.2.3). Air-conditioned or mechanically ventilated spaces complying with SS 553 are explicitly marked `EXEMPT`.
- **Section H (Safety from Falling):** Minimum 1.0 m barrier height with statutory 900 mm allowance for window lower edges and fixed-seating galleries (Cl. H.3.2.1), maximum 100 mm gap sphere test (Cl. H.3.4), and anti-climbing footholds check (Cl. H.3.4A).

## 2D Precision Rule
On 2D floorplans lacking calibrated section drawings, vertical 3D metrics (headroom, riser uniformity, barrier height, window opening angles) are not guessed as Tier 1 passes and are surfaced as `TIER3_MISSING_DATA` where required.
