---
name: optical-turnkey-rfq
description: >-
  Prepare turnkey optical-mechanical outsourcing (RFQ) packages, lean
  acceptance specifications, full GB/T 13323 or ISO 10110 drawing booklets
  (assembly + doublets + split singlets), two-round supplier handoff checklists,
  and Zemax/OptiForge tolerance audits/translations. Use when the user asks to
  prepare an optical RFQ, outsource lens fabrication and mechanical assembly
  (光机总包 / 外发询价 / 外包验收标准 / 图纸打包), evaluate Zemax tolerance
  reports, or convert TDE tolerances into shop-ready single-standard drawings.
---

# Optical Turnkey Outsourcing & RFQ Skill (OptiForge)

Standardized workflow for taking a verified optical design in OptiForge / Zemax OpticStudio to **turnkey optical-mechanical outsourcing** (supplier owns lens fabrication, mechanical barrel/spacer design, assembly, and factory testing).

## 1. Scope & Mode Confirmation (Do Not Skip)

Before drafting deliverables, confirm only the missing inputs concisely (never invent specs or inject unrequested clauses):

1. **Outsourcing mode**:
   - **Turnkey (光机总包)**: Supplier owns optics + mechanics + assembly + testing. Lock **finished-lens results** and **only the external interfaces actually frozen**. If the user states external mounting/interfaces will be decided later, mark them TBD—do not invent an ICD.
   - **Split subcontract (分件加工)**: Separate lens house + machine shop with locked mechanical part drawings.
2. **Supplier region & standard**: Domestic China → **pure `GB/T 13323-2009`** (`GB/T 2831`, `GB/T 1185`, `GB/T 1800.2`); international → **pure `ISO 10110`**.
3. **Volume, temperature & compliance**: Prototype vs batch tier (e.g., 5 sets prototyping vs mass production), operating/storage temperature range, and whether optional certifications (`RoHS/REACH`, etc.) are actually needed—**never add unrequested compliance items**.

## 2. Seven Non-Negotiable Turnkey & Blueprint Rules

1. **Contract Results, Pure Optical Language (No Host-Device Noise)**:
   - Lens shops do **not** care about host cameras, LEDs, housings, or downstream module names. Express optical references purely in optical terms (e.g., `"stop located X mm in front of L1 vertex"`), stripping host-device jargon (`机芯`, `LED`, `组织帽`, model names) from drawings and lens specs unless the user explicitly asks for a mechanical host ICD.
   - Do **not** hard-lock internal workshop craft (centering method, tangent-conical spacer geometry, specific glue brand, rear drop-in sequence, or single-vendor test-plate IDs) into drawings or turnkey contracts.
   - Keep outward-facing documents in neutral, human engineering language (zero internal/AI phrases such as `"红线"` or `"必执行"`, and no stiff corporate boilerplate in quoting letters).
2. **Lean, Human Quoting Letters & Markdown Deliverable Format**:
   - Write Round-1 inquiry letters like a **real human engineer/buyer**, not a stiff AI template: state only essential information **not already inside the attachments** (one sentence pointing to attachments suffices), drop unnecessary parenthetical explanations, and ask 4 crisp questions.
   - Always save text deliverables (inquiry letter, acceptance spec, Round-2 pre-production checklist) as **editable Markdown (`.md`) files** inside the package directory so the user can edit them directly—**do not generate Word (`.docx`) files** unless explicitly requested. (Optical drawings remain full PDF booklet + DXF.)
3. **Lean Blueprint Notes (2–3 Lines Max, Zero Table Duplication)**:
   - Drawing technical notes must contain **only** information not already shown in the top-left tolerance table, title block, or view dimensions:
     1. **Coating spec**: band, `R_avg`, `R_max`, AOI range, uncoated cemented interfaces (plus alcohol-wipe durability on exposed outer faces if applicable);
     2. **Essential fabrication details**: concave flat-land diameter vs full continuous spheres, cemented bond thickness (`0.01–0.02 mm`) & doublet concentricity, thermal-shock-sensitive glass handling (e.g., `H-FK61`), or assembly WD/barrel length/blackening/temperature;
     3. **Reference wavelengths**: focal length wavelength and surface-form wavelength (`λ = 632.8 nm`).
   - **Never** repeat `N / ΔN / B / χ / 2C / material / chamfer / Ra 1.6 / Φ g6 / GB/T 1800.2` in the notes when already drawn on the sheet.
4. **Full Drawing Booklet First (Not CSV Prescription Tables)**:
   - For practical domestic/turnkey quoting, deliver a **complete single-standard drawing booklet PDF** (`Assembly + Cemented Doublets + All Individual Singlets` via `zemax_export_optical_drawing(..., split_cemented=True, od_source="model")`) plus `DXF` source folder. Do **not** force a standalone CSV prescription table unless the vendor or user explicitly requests one.
5. **Single-Standard Isolation & GB/T 4458.4 Geometry Integrity**:
   - Strictly one standard per package (`GB/T 13323-2009` **or** `ISO 10110`; never mix `MIL-PRF-13830B` `60-40` with `GB/T` `B=IV`).
   - Every spherical radius center cross (`+`) must lie strictly on the optical axis (`|Δy| = 0`); short radii whose true center fits in-frame connect straight to the true center, while out-of-frame radii use parallel Z-jogs ordered monotonically by `|R|`.
6. **Traceable, Raytraced Acceptance Floors Only**:
   - Tie every acceptance threshold to the **exact frozen `.zmx` version, full field (including off-axis/corners—never `0°` on-axis only), and verified T2/realistic tolerance Monte Carlo**.
   - For surrogate test wavelengths (e.g., `632.8 nm` interferometer test on a visible APO lens), always raytrace at **`632.8 nm` best focus (de-tilt + de-focus)** rather than locking the `587.6 nm` focal plane (avoids chromatic-defocus pseudo-gates).
7. **Obsolete National Test-Plate Warning & Interferometer-First Strategy**:
   - China's legacy radius series (`GB 3158-1982` → `JB/T 10570-2006`) and test-plate standard (`JB/T 10568-2006`) were **abolished in 2017 with no replacement**. Never pre-snap radii to obsolete national tables before vendor selection.
   - Instead, round nominal radii/thicknesses cleanly (`0.01 mm`), state acceptance of **non-contact laser interferometer metrology (zero test-plate fee)** or **post-selection refitting to the chosen vendor's own stock test-plate list**, and flag steep faces (`|R| / (2·y_CA) < 0.75`) to confirm the vendor's reference sphere `F/#`.

## 3. Pre-Release Tolerance Audit & Report Interpretation

Before exporting drawings or sending RFQs:

1. **Model hygiene**: Clear optimization solves/pickups, fix semi-diameters (`U`), verify multi-configuration (`MCE`) operating configs (and note whether a commercial zoom host has a shifting entrance pupil axial position), and confirm zero truncated convex steps (`DIAM == MEMA` on convex faces in OpticStudio).
2. **OpticStudio tolerancing setup checks (5 frequent default traps)**:
   - Criterion: **`RMS Wavefront`** or **`Diffraction MTF Average`** (not `RMS Spot Radius`).
   - Compensator: **`Optimize All (DLS)`** (not `Paraxial Focus`, which ignores `COMP` bounds).
   - Configuration: run each primary imaging config individually (do not accidentally evaluate Config `1` wide/finder mode!).
   - Fields: **`XY-Symmetric`** (exposes asymmetric coma from decenter/tilt).
   - Monte Carlo runs: **`200–500`** (not default `20`), verify `100%` traceable trials.
3. **How to judge tolerance results & hand them to a vendor**:
   - Remember OpticStudio's `90% > X` means *90% better than X* (`≤ X` for RMS wavefront; `≥ X` for MTF).
   - Check degradation vs nominal, worst-vs-p90 spread (guards against nonlinear cliffs), and Worst Offenders composition (glass `TABB` at the top is healthy and fixable via melt-data refit; huge assembly `TEDX/TETX/TTHI` at the top indicates a fragile mechanical design).
   - **Never send raw Zemax TDE screenshots to a shop**; translate every operand into the `GB/T 13323` / `ISO 10110` drawings and lean acceptance spec.

See [tolerance_translation_and_qa.md](./references/tolerance_translation_and_qa.md) for the full TDE translation table, 5-step report judgment rubric, and four-way QA checks.

## 4. Two-Round Turnkey Handoff Workflow (Lightweight for Prototyping)

### Round 1: Multi-Vendor Quoting Package (3–5 Suppliers, IP-Safe)

For small-batch prototyping (e.g., 3–10 sets), avoid bloated corporate RFP binders. Send a **2-PDF + short message** package:

1. **Complete Optical Drawing Booklet PDF + DXF Folder**: Single-standard `GB/T 13323-2009` (or `ISO 10110`) assembly + cemented doublets + all split singlets, lean 2–3 line notes, zero host-device noise.
2. **2-Page Lean Technical & Acceptance Spec (`.md`, plus PDF only if requested)**: Pure lens parameters, physical AR coating spec, verified MTF or `632.8 nm` interferometer acceptance floor (either/or), temperature range, interferometer/stock-test-plate policy, and concise melt-data note. *(Include a separate external ICD only if host mounting interfaces are already frozen.)*
3. **Standalone Lean Inquiry Letter (`.md`, No `.docx`)**: Saved as an editable Markdown file (also copy-ready for email/WeChat). Write in a natural human tone—never repeat specs, filenames, or test rules already covered in the attachments, avoid unnecessary parenthetical notes, state TBD mounting / flexible test-plate policy in one plain sentence, and keep the ask to 4 concise items (prototype cost breakdown + batch tiers, lead time, preferred FAT method & included reports, stock/new test-plate needs & estimate).

### Round 2: Shortlisted Deep Review & Pre-Production Gate (1–2 Suppliers, Post-NDA)

After NDA execution, release:

4. **Frozen `.zmx` optical model** (with embedded TDE, fixed apertures, rounded `0.01 mm` values).
5. **3D Lens Solids + Traced-Ray Envelope STEP** (`zemax_export_cad(..., surfaces_as_solids=True, export_rays=True)`) so supplier mechanical engineers treat rays as a keep-out zone.
6. *(Optional)* Reference optomechanical STEP — explicitly stamped **"Reference Only; supplier retains mechanical design and assembly liability."**

**Pre-Production Sign-Off Gate** — before releasing fabrication PO, review **3 returned supplier items**:
- **Mechanical Review Drawing** (external interfaces if frozen, zero ray clipping, focus shim travel, thermal cold-pinch clearance);
- **Test-Plate Substitution Table + Glass Melt Sheet (`nd / Vd`)** (re-optimize air gaps / shim in Zemax/OptiForge);
- **Factory Acceptance Test (FAT) Procedure** (instrument, wavelength, center + off-axis fields, pass/fail thresholds).

See [rfq_templates.md](./references/rfq_templates.md) for lean ready-to-use templates.

## 5. Pre-Release 6-Point Verification Checklist

- [ ] **Single-standard purity**: Pure `GB/T 13323-2009` or pure `ISO 10110`; zero cross-standard mixing, zero raw `I.995` codes, zero unrequested certifications (`RoHS/REACH` only if requested).
- [ ] **Pure lens scope & lean human tone**: Zero host-device jargon (`机芯/LED/组织帽`) on drawings; every drawing sheet has ≤ 3 concise note items with zero repetition of table/title-block/OD tolerances and zero workshop-craft micromanagement. Inquiry letter is saved as an editable `.md` (no `.docx`), reads naturally like a human (no AI/boilerplate phrasing), drops redundant attachment details and unnecessary parentheses, and asks only 4 concise items.
- [ ] **Drawing geometry & collision gate**: `audit_dxf_drawing_collisions` returns **0** issues (including `radial_center_off_axis == 0`, `radius_leader_crossing == 0`, `dim_extension_text_collision == 0` including `1.6` on thin singlets).
- [ ] **Verified acceptance floors**: Raytraced at actual test wavelength/focus (e.g., `632.8 nm` best focus de-tilt/de-focus) and full off-axis/corner fields under realistic tolerance grade.
- [ ] **Test-plate & melt-data neutrality**: No obsolete `JB/T 10570` / `GB 3158` pre-snapping and no single-vendor test-plate lock-in; interferometer non-contact testing or stock test-plate refit explicitly permitted.
- [ ] **Four-way consistency (`.zmx` ↔ Drawings ↔ 2-Page Spec ↔ 3D STEP)**: Radii, thicknesses, ODs, stack length, `WD`, and exact `GB/T 1800.2 / ISO 286-2` band boundaries (`Ø30.00` ∈ `>18–30 mm`, `Ø34/Ø36` ∈ `>30–50 mm`) match 100%.
