# Zemax Tolerance Translation, Reading Pitfalls & Four-Way QA Reference

## 1. Zemax TDE Operands ↔ Drawing Standards ↔ Industry Tiers

Reference benchmarks: **Ansys Zemax OpticStudio**, **Optimax Manufacturing Tolerance Chart**, **GB/T 13323-2009 / GB/T 2831-2009 / GB/T 1185-2006 / GB/T 1800.2-2020 (ISO 286-2)**, and **ISO 10110-1/-5/-6/-7/-10**.

> **Single-Standard Rule**: Never mix `GB/T 13323`, `ISO 10110`, and `MIL-PRF-13830B` on the same drawing. Choose **pure GB/T 13323** for domestic China suppliers or **pure ISO 10110** for international suppliers.

| Parameter | Zemax TDE Operand | GB/T 13323 | ISO 10110 | Commercial (Low Cost) | Precision (Typical Baseline) | High Precision (High Cost) |
|---|---|---|---|---|---|---|
| **Test Wavelength** | `TWAV` (`0.6328 µm`) | `λ = 632.8 nm` | `; 632.8 nm` | `632.8 nm` | `632.8 nm` | `632.8 nm` |
| **Power / Radius** | `TFRN` (fr) / `TRAD` (mm) | `N` (fringes) | `3/ A(-)` | `±5 fr` (`±0.2%`) | `±3 fr` (`±0.1%`) | `±1 fr` (`±0.025%`) |
| **Irregularity** | `TIRR` (fr) / `TEZI` | `ΔN` (fringes) | `3/ -(B)` | `1.0–2.0 fr` | `0.5 fr` (`0.25 λ PV`) | `0.1–0.2 fr` (`0.05 λ PV`) |
| **Center Thickness & Air Gap** | `TTHI` (mm) | `CT ±tol` / gap `±tol` | `CT ±tol` | `±0.10–0.15 mm` | `±0.03–0.05 mm` | `±0.01–0.02 mm` |
| **Surface Wedge / Centering** | `TSTX / TSTY` (**deg**, `×60 = arcmin`) | `c ≤ X′` (or beam dev. `χ ≤ X′`) | `4/ X'` | `3′–5′` (ETD `0.05 mm`) | `1′–1.5′` (ETD `0.01 mm`) | `≤ 0.5′` (ETD `0.005 mm`) |
| **Element Assembly Decenter** | `TEDX / TEDY` (mm, surface `s1..s2`) | Concentricity / fit (`H7/g6` or `H7/f7`) | `4/` + OD fit | `+0 / -0.05 mm` | `+0 / -0.025 mm` (`g6`) | `+0 / -0.010 mm` |
| **Element Assembly Tilt** | `TETX / TETY` (**deg**, `×60 = arcmin`) | Assembly tilt `≤ X′` | Tilt `≤ X'` | `3′–5′` | `1′–1.5′` | `≤ 0.5′` |
| **Cemented Internal Decenter** | `TSDX / TSDY` (mm, cemented surf) | Cemented decenter `≤ X mm` | Doublet centering | `±0.05 mm` | `±0.02 mm` | `±0.01 mm` |
| **Refractive Index / Abbe** | `TIND` / `TABB` (%) | `Δnd`, `ΔVd (%)` | `nd ±`, `Vd ±%` | `±0.001 / ±0.8%` | `±0.0005 / ±0.5%` *(tighten Top-N only)* | `±0.0002 / ±0.2%` |
| **Bulk Glass Quality** *(not in TDE)* | — | Stress `≤10 nm/cm`, Bubbles `≤1`, Striae `1C` | `0/ 10`, `1/ N×A`, `2/ A;B` | Standard | Precision grade | Laser / precision annealed |
| **Surface Imperfections** *(not in TDE)* | — | `B = IV` *(approx. `60-40`)* / `B = III` *(approx. `40-20`)* | `5/ N×A` | `V` (`80-50`) | `IV` (`60-40`) – `III` (`40-20`) | `II` (`20-10` / `10-5`) |
| **AR Coating** *(never leave `I.995`)* | LDE `COAT` | Band + `R_avg` + `R_max` + AOI + environmental | Same | Single MgF₂ | Multi-layer BBAR (`R_avg ≤ 0.5%`) | Ultra-low R (`≤ 0.2%`) |

> **Cost discipline**: Stepping from Commercial to Precision typically adds ~50% cost, and Precision to High Precision adds another ~50%. Always tighten **only** the top sensitivity drivers identified by **Worst Offenders** (e.g., selective melt control on 2–3 high-dispersion elements), never uniformly across all operands.

---

## 2. OpticStudio Tolerance Analysis Pitfalls to Check

1. **Element (`E`) vs Surface (`S`) operands**:
   - `TEDX/TEDY/TETX/TETY` span surface `s1` to `s2` (whole singlet or cemented doublet) → maps to **mechanical barrel fit and assembly tilt**.
   - `TSTX/TSTY` (single surface tilt) → maps to **optical centering / wedge**; `TSDX/TSDY` on an internal cemented surface → maps to **cemented doublet decenter**.
2. **Angle unit conversion**: OpticStudio TDE stores tilts in **degrees (`°`)**, while optical drawings specify **arcminutes (`′`)**: `arcmin = deg × 60` (e.g., `0.025° = 1.5′`).
3. **Reading `90% > X` in OpticStudio reports (especially Chinese UI)**:
   - The `>` symbol means **"better than"**, **not** mathematical greater-than.
   - For **RMS Wavefront / RMS Spot** (smaller is better): `90% > 0.122 λ` means **90% of trials achieved `≤ 0.122 λ`**.
   - For **MTF** (larger is better): `90% > 0.45` means **90% of trials achieved `≥ 0.45`**.
4. **Irregularity & Skewed CT Modeling**:
   - Explicitly declare the irregularity basis used (`TIRR` default 50% astigmatism + 50% spherical vs Fringe/Standard Zernike `TEZI`).
   - Optical shops bias center thickness slightly positive (to allow rework). Symmetric normal CT distributions underestimate compensator mean shift; size physical focus shims with generous margin above the nominal MC range.
5. **Thermal Cold-Pinch Coupling**:
   - Always check minimum diametral clearance at `T_min` (e.g., `-10°C`) between barrel CTE (e.g., `6061-T6` at `23.1 ppm/K`, `416SS` at `10.5 ppm/K`, `Ti-6Al-4V` at `8.6 ppm/K`) and low-CTE glasses (e.g., `H-LAF50B` at `5.8 ppm/K`).
   - If switching from `H7/g6` to `H7/f7` to eliminate aluminum cold pinch, increase `TEDX/TEDY` in the TDE to match the wider radial play and re-run Monte Carlo before freezing the spec.

---

## 3. Four-Way Pre-Release Consistency Checks

Cross-check `.zmx` ↔ Prescription CSV ↔ 2D Assembly Drawing ↔ 3D STEP for:

1. **ISO 286-2 / GB/T 1800.2 exact diameter-band boundaries** (upper bound inclusive!):
   - `>18 to 30 mm` (includes `Ø30.00 mm`!): `H7 = +0.021 / 0`, `g6 = -0.007 / -0.020`, `f7 = -0.020 / -0.041`.
   - `>30 to 50 mm` (starts above `30.00`, includes `Ø36`, `Ø40`, `Ø50`): `H7 = +0.025 / 0`, `g6 = -0.009 / -0.025`, `f7 = -0.025 / -0.050`.
   - Never apply the `>30–50 mm` deviations to an exact `Ø30.00 mm` lens.
2. **Surface geometry & edge blackening**:
   - Confirm which concave faces (if any) have a blank flat land vs full continuous spheres, and verify edge-blackening dry film thickness (`≤ 5 µm`) cannot exceed the upper OD tolerance limit.
3. **Centering manufacturability (Karow factor)**:
   - Evaluate $Z = |D_1/R_1 + D_2/R_2|$ for powered spherical singlets (flat windows/filters exempt). Elements with `Z < 0.56` cannot rely on automatic bell clamping—flag them for reflection/laser optical centering in the RFQ risk notes.
4. **Thread, datum, and revision parity**:
   - Ensure barrel/retainer thread sizes (if referenced), working distance nominal/tolerance, and model revision filename match identically across every attachment in the RFQ package.
