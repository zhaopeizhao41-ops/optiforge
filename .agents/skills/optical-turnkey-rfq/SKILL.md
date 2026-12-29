---
name: optical-turnkey-rfq
description: >-
  Prepare turnkey optical-mechanical outsourcing (RFQ) packages, acceptance
  specifications, two-round supplier handoff checklists, and Zemax/OptiForge
  tolerance translations. Use when the user asks to prepare an optical RFQ,
  outsource lens fabrication plus mechanical design and assembly to a turnkey
  supplier (光机总包 / 外发询价 / 外包验收标准 / 图纸打包), audit Zemax
  tolerances before release, or convert TDE tolerances into single-standard
  GB/T 13323 or ISO 10110 deliverables.
---

# Optical Turnkey Outsourcing & RFQ Skill (OptiForge)

Standardized workflow for taking a verified optical design in OptiForge / Zemax OpticStudio to **turnkey optical-mechanical outsourcing** (supplier owns lens fabrication, mechanical barrel/spacer design, assembly, and factory testing).

## 1. Scope & Mode Confirmation (Do Not Skip)

Before drafting an RFQ or acceptance document, confirm:

1. **Outsourcing mode**:
   - **Turnkey (光机总包)**: Supplier owns optics + mechanics + assembly + testing. Follow this skill's *result-and-interface* protocol; do **not** over-constrain internal workshop processes.
   - **Split subcontract (分件加工)**: Separate lens house + machine shop. Requires full single-element drawings (`GB/T 13323` or `ISO 10110`) and locked mechanical tolerances in addition to the assembly drawing.
2. **Missing inputs to ask concisely** (never fabricate):
   - External mechanical interface (ICD): sensor/core datum distance, mount style (barrel OD / flange / thread), envelope limits, anti-vignetting clear opening.
   - Operating & storage temperature range, special environmental needs (e.g., alcohol wipe, vibration, RoHS/REACH).
   - Target supplier region (selects **pure `GB/T 13323-2009`** vs **pure `ISO 10110`**) and prototype / annual volume tiers.

## 2. Five Non-Negotiable Turnkey Rules

1. **Contract Results & Interfaces, Not Shop Craft**:
   - Lock **external mechanical interfaces (ICD)** and **finished-assembly optical acceptance floors** with explicit test methods.
   - Do **not** hard-lock tightest element tolerances, specific adhesive brands, single-vendor test-plate IDs, or non-interface spacer details into the turnkey contract. Provide reference tolerances and require the supplier to back-calculate and submit internal tolerances for review.
   - Keep outward-facing documents in neutral, professional engineering language (strip internal/AI phrasing such as "红线" or "必执行").
2. **Single-Standard Drawing Isolation**:
   - Use strictly **one** drawing standard per RFQ package: pure `GB/T 13323-2009` (`GB/T 2831`, `GB/T 1185`, `GB/T 1800.2`) **or** pure `ISO 10110`. Never mix `GB/T`, `ISO 10110`, and `MIL-PRF-13830B` annotations on the same sheet.
3. **Traceable, Raytraced Acceptance Floors Only**:
   - Every numerical spec must trace to the **exact same `.zmx` version, full field (including corners for rectangular/square FOVs—never `0°` on-axis only), and realistic tolerance grade** (verified across T1/T2/T3 multi-field Monte Carlo including surface decenter and skewed CT).
   - Any surrogate test condition (e.g., `632.8 nm` interferometer test or alternate conjugate) must be raytraced first to verify theoretical and toleranced pass rates.
   - Explicitly label unmeasured third-party commercial component assumptions as engineering estimates.
4. **Multi-Vendor Neutrality + Test-Plate & Melt-Data Loop**:
   - Specify standard fringe form tolerances (`N / ΔN @ 632.8 nm`), invite vendors to match stock test plates, and require pre-production submission of a **Test-Plate Substitution Table + Glass Melt Sheet (`nd / Vd`)** for optical re-verification and air-gap/shim re-optimization.
5. **Translate Ideal Model Codes to Physical Specs**:
   - Never pass raw Zemax coating names (e.g., `I.995`) to a supplier. Specify wavelength band, `R_avg`, `R_max`, AOI range, environmental durability, and uncoated cemented surfaces.
   - Round workshop radii and thicknesses cleanly (typically `0.01 mm`) and re-verify zero image degradation before release.

## 3. Pre-Release Tolerance Audit (Zemax / OptiForge)

Before translating tolerances into RFQ documents, verify the model and tolerance analysis:

1. **Model hygiene**: Remove active optimization solves/pickups, fix semi-diameters (`U`), verify multi-configuration (`MCE`) operating states, and verify concave-only flat lands (zero stepped/truncated convex surfaces).
2. **Tolerancing dialog checks** (5 frequent default traps in OpticStudio):
   - Criterion: switch from default `RMS Spot Radius` to **`RMS Wavefront`** or **`MTF`** for diffraction-limited systems.
   - Compensator: switch from `Paraxial Focus` to **`Optimize All (DLS)`** so physical shims (`COMP`) optimize properly.
   - Configuration: select each operating config (do not accidentally leave at Config `1/N` finder/wide mode).
   - Fields: use **`XY-Symmetric`** so decenter/tilt operands expose asymmetric coma/astigmatism.
   - Monte Carlo runs: raise from default `20` to **`200–500`**.
3. **Report reading order**:
   - Inspect **Worst Offenders** first → tighten only the top few sensitivity drivers (e.g., selective melt control on top `TABB` glasses), keeping non-sensitive items at economical grades.
   - Check **RSS** estimate and **Monte Carlo percentiles** (remember OpticStudio's `90% > X` means *90% better than X*, i.e., `≤ X` for RMS wavefront and `≥ X` for MTF).
   - Check **Compensator Statistics** (and skewed-CT assembly-order MC if available) to size physical focus shims.
   - Audit **thermal cold-pinch clearance** over the full temperature range so barrel material and ISO bore/shaft fit (`H7/g6` vs `H7/f7`) match the element decenter budget (`TEDX/TEDY`).

For full operand mapping, standard conversions (`GB/T` / `ISO 10110` / `Optimax` 3-tier), and detailed QA rules, read [tolerance_translation_and_qa.md](./references/tolerance_translation_and_qa.md).

## 4. Two-Round Turnkey Handoff Workflow

### Round 1: Multi-Vendor Quoting Package (3–5 Suppliers, IP-Safe)

Assemble 4 items so suppliers can price accurately without exposing full native design files:

1. **Lean Turnkey Technical & Acceptance Specification** (PDF/MD): first-order specs, tiered primary/secondary acceptance floors with explicit test methods, coating curve spec, temperature/environmental bounds, test-plate & melt-data re-check clause, and concise fabrication risk notes.
2. **External Mechanical Interface & Envelope Drawing (ICD)** (2D PDF): sensor/core datum and tolerance, mounting interface, max OD and length envelope, anti-vignetting clear openings, focus-adjustment interface.
3. **Workshop-Rounded Surface Prescription (CSV/Excel) + Single-Standard 2D Optical Assembly Drawing (PDF)** (via `zemax_export_optical_drawing`): sequence, air gaps, overall stack length, reference ODs/tolerances. *(Skip individual element workshop drawings in turnkey mode.)*
4. **Commercial RFQ Email**: prototype and annual volume tiers, target lead time, requested cost breakdown (NRE/tooling/test plates vs unit cost), and required FAT/certification deliverables.

### Round 2: Shortlisted Deep Review & Pre-Production Gate (2–3 Suppliers, Post-NDA)

After NDA execution, release:

5. **Clean `.zmx` optical model** (verified TDE, fixed apertures, rounded workshop values).
6. **3D Lens + Traced-Ray Envelope STEP** (via `zemax_export_cad(..., surfaces_as_solids=True, export_rays=True)`) so supplier mechanical engineers treat the ray envelope as a keep-out zone.
7. *(Optional)* Reference optomechanical STEP — explicitly marked **"Reference Only; supplier retains full mechanical design and assembly responsibility."**

**Mandatory Pre-Production Freeze Gate** — require the supplier to return **3 sign-off documents** before releasing fabrication PO:

- **Mechanical Design Review Drawing**: confirm ICD compliance, zero ray clipping, focus shim travel, and thermal clearance.
- **Test-Plate Substitution Table + Glass Melt Sheet (`nd / Vd`)**: re-run in Zemax/OptiForge and approve air-gap/shim adjustments.
- **Factory Acceptance Test (FAT) Procedure**: align fixture, wavelengths, field points (including off-axis/corners), de-tilt/de-focus rules, and pass/fail limits.

For ready-to-fill templates of the specification, RFQ email, and sign-off checklist, read [rfq_templates.md](./references/rfq_templates.md).

## 5. Pre-Release 6-Point Verification Checklist

Run this audit before sending any file externally:

- [ ] **Single-standard purity**: 2D drawings and RFQ text strictly follow one standard (`GB/T 13323` or `ISO 10110`) with zero cross-standard mixing.
- [ ] **Coating & material completeness**: Ideal Zemax coating tags translated to real `R_avg / R_max / band / AOI`; glass quality (index, Abbe, striae, stress birefringence, bubbles) and special glass handling (e.g., thermal-shock sensitivity, optical centering for Karow `Z < 0.56`) stated clearly.
- [ ] **Rounded & re-verified prescription**: Radii and thicknesses rounded to workshop resolution (`0.01 mm`) and confirmed in the `.zmx` model.
- [ ] **Verified acceptance floors**: Tiered primary vs auxiliary specs, off-axis/corner fields included, all surrogate test wavelengths raytraced, no unverified pseudo-gates.
- [ ] **Result-only turnkey boundary**: External ICD and temperature bounds locked; internal mechanical details, adhesive brands, and extreme element tolerances left non-binding or reference-only; zero internal/AI jargon.
- [ ] **Four-way consistency check (`.zmx` ↔ CSV ↔ 2D Drawing ↔ 3D STEP)**: Zero discrepancies in radii, thicknesses, ODs, threads, or `ISO 286-2 / GB/T 1800.2` diameter band limits (e.g., nominal `Ø30.00 mm` belongs to the `>18–30 mm` band, not `>30–50 mm`).
