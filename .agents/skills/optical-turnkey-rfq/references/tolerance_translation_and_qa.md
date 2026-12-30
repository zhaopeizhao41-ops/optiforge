# Zemax Tolerance Translation, Report Judgment & Four-Way QA Reference

## 1. Zemax TDE Operands ↔ Drawing Standards ↔ Shop Delivery Location

Reference benchmarks: **Ansys Zemax OpticStudio**, **Optimax Manufacturing Tolerance Chart**, **GB/T 13323-2009 / GB/T 2831-2009 / GB/T 1185-2006 / GB/T 1800.2-2020 (ISO 286-2)**, and **ISO 10110-1/-5/-6/-7/-10**.

> **Never send raw Zemax TDE tables or screenshots (`TFRN / TIRR / TEDX / TABB`) to a lens shop.** Translate every operand into a **single** drawing standard (`GB/T 13323-2009` for domestic China shops, or `ISO 10110` for international shops—never mix with `MIL-PRF-13830B`).

| Parameter | Zemax TDE Operand | GB/T 13323-2009 | ISO 10110 | Where It Goes in RFQ Package | Commercial | Precision (Baseline) | High Precision |
|---|---|---|---|---|---|---|---|
| **Test Wavelength** | `TWAV` (`0.6328 µm`) | `λ = 632.8 nm` | `; 632.8 nm` | Drawing note (line 3) | `632.8 nm` | `632.8 nm` | `632.8 nm` |
| **Power / Radius** | `TFRN` (fr) / `TRAD` (mm) | `N` (fringes) | `3/ A(-)` | Singlet top-left table (`N`) | `±5 fr` (`±0.2%`) | `±3 fr` (`±0.1%`) | `±1 fr` (`±0.025%`) |
| **Irregularity** | `TIRR` (fr) / `TEZI` | `ΔN` (fringes) | `3/ -(B)` | Singlet top-left table (`ΔN`) | `1.0–2.0 fr` | `0.5 fr` (`0.25 λ PV`) | `0.1–0.2 fr` (`0.05 λ PV`) |
| **Center Thickness & Air Gap** | `TTHI` (mm) | `CT ±tol` / gap `±tol` | `CT ±tol` | Singlet bottom CT & assembly gap | `±0.10–0.15 mm` | `±0.03–0.05 mm` | `±0.01–0.02 mm` |
| **Surface Wedge / Centering** | `TSTX / TSTY` (**deg**, `×60 = arcmin`) | `χ ≤ X′` (beam dev.) | `4/ X'` | Singlet top-left table (`χ`) | `3′–5′` (ETD `0.05`) | `1′–1.5′` (ETD `0.01`) | `≤ 0.5′` (ETD `0.005`) |
| **Element Assembly Decenter** | `TEDX / TEDY` (`s1..s2`, mm) | Lens OD `g6` (`GB/T 1800.2`) | `4/` + OD fit | Singlet OD dim (`Φxx g6`); barrel fit left to turnkey supplier | `+0 / -0.05` | `+0 / -0.025` (`g6`) | `+0 / -0.010` |
| **Element Assembly Tilt** | `TETX / TETY` (**deg**, `×60 = arcmin`) | Governed by finished MTF/WFE in turnkey mode | Tilt `≤ X'` | Covered by finished-lens acceptance floor | `3′–5′` | `1′–1.5′` | `≤ 0.5′` |
| **Cemented Internal Decenter** | `TSDX / TSDY` (mm) | Doublet concentricity `≤ X mm` | Doublet centering | Doublet drawing note (line 2) | `±0.05 mm` | `±0.02 mm` | `±0.01 mm` |
| **Refractive Index / Abbe** | `TIND` / `TABB` (%) | Glass class `2C` + melt-data refit | `nd ±`, `Vd ±%` | Singlet table (`Δnd / Δ(nF-nC)`) + 2-page spec melt-data loop | `±0.001 / ±0.8%` | `±0.0005 / ±0.5%` | `±0.0002 / ±0.2%` |
| **Bulk Glass Quality** *(not in TDE)* | — | Stress `1`, Bubbles `1`, Striae `1` | `0/ 10`, `1/ N×A`, `2/ A;B` | Singlet top-left table | Standard | Precision grade | Laser / precision annealed |
| **Surface Imperfections** *(not in TDE)* | — | `B = IV` *(≈ `60-40`)* / `III` *(≈ `40-20`)* | `5/ N×A` | Singlet top-left table (`B`) | `V` (`80-50`) | `IV` (`60-40`) – `III` | `II` (`20-10` / `10-5`) |
| **AR Coating** *(never ship `I.995`)* | LDE `COAT` | Band + `R_avg` + `R_max` + AOI | Same | Drawing note (line 1) + 2-page spec | Single MgF₂ | Multi-layer BBAR (`R_avg ≤ 0.5%`) | Ultra-low R (`≤ 0.2%`) |

> **Cost discipline**: Commercial → Precision adds ~50% cost; Precision → High Precision adds another ~50%. Tighten **only** top Worst Offenders—and remember `TABB` (glass dispersion) errors can usually be recovered for **free** via melt-data (`nd/Vd`) air-gap/shim re-optimization before paying for custom-selected glass!

---

## 2. Five-Step Rubric: How to Judge a Zemax Tolerance Report

1. **Audit Setup First (Eliminate False Alarms)**:
   - Verify the header shows the **actual primary imaging configuration** (not Config `1` wide/finder mode!).
   - Verify compensator mode is **`Optimize All (DLS)`**—if the report says *"Paraxial Focus only"* or *"bounds on compensators will be ignored"*, the run is invalid for physical shim budgeting.
   - Confirm **`XY-Symmetric`** fields, `TWAV = 0.6328 µm`, Monte Carlo runs `≥ 200`, and **`100%` traceable MC trials** (ray failures indicate marginal clipping or edge crossover).
2. **Read `90% > X` Correctly (Classic Chinese/English OpticStudio Trap)**:
   - `>` means **"better than"**, **never** mathematical greater-than.
   - For **RMS Wavefront / Spot** (smaller = better): `90% > 0.126 λ` means **90% of builds are `≤ 0.126 λ`**.
   - For **MTF** (larger = better): `90% > 0.75` means **90% of builds are `≥ 0.75`**.
3. **Check Degradation & Tail Spread (Stability)**:
   - Compare `p90` vs `nominal`: healthy diffraction-limited systems typically degrade `< 0.02–0.03 λ` monochromatic RMS (or `< 20–30%` polychromatic RMS, or `≤ 0.03–0.05` MTF drop at target frequency).
   - Compare `worst` vs `p90`: if close, the design is linearly stable; if `worst` spikes multiple times higher, check for nonlinear sensitivity cliffs or grazing-incidence surfaces.
4. **Diagnose Worst Offenders Composition (Manufacturability)**:
   - **Dangerous pattern**: mechanical alignment (`TEDX/TEDY/TETX/TETY`) or air gaps (`TTHI`) dominating the top slots with large jumps → painful barrel machining and low assembly yield.
   - **Healthy pattern**: curvature/thickness/decenter/tilt each contribute only `0.001–0.006 λ`, while top slots are glass `TABB` (recoverable via pre-production melt-data re-optimization).
5. **Decide Final Yield on MTF (Not Polychromatic RMS Alone)**:
   - Polychromatic RMS wavefront depends heavily on field/wavelength weighting. Before freezing acceptance floors, run OpticStudio with **`Diffraction MTF Average`** at target spatial frequency (`30` or `50 lp/mm`) and confirm the `90%` percentile clears the factory acceptance threshold cleanly.

---

## 3. Chinese Optical Test-Plate Status & Surrogate Test-Wavelength Traps

1. **Obsolete National Test-Plate Standards (Verified 2026-12)**:
   - `JB/T 10570-2006` (formerly `GB 3158-1982`, spherical radius series) and `JB/T 10568-2006` (formerly `GB 1240-1976`, optical test plates) were **abolished in 2017 with no replacement**.
   - **Rule**: Do **not** pre-snap radii to abolished national tables. Modern precision shops test spheres non-contact with Zygo/Fizeau laser interferometers + radius benches (zero test-plate cost). Only run Test-Plate Fitting after selecting a vendor that supplies its own stock test-plate list.
   - **Steep-face F/# check**: If any surface has `|R| / (2·y_CA) < 0.75`, ask the vendor during quoting whether their interferometer carries an `F/0.65` transmission sphere (or matching stock test plate).
2. **Surrogate Wavelength (`632.8 nm`) Interferometer Trap**:
   - When specifying `632.8 nm` single-pass transmission wavefront as an optional factory test on a visible polychromatic lens, **always raytrace at `632.8 nm` best focus (de-tilt + de-focus)**. Locking the `587.6 nm` focal plane injects residual chromatic defocus (`+0.02–0.04 mm`) that can fail even a zero-error nominal lens.

---

## 4. Four-Way Pre-Release & Blueprint Quality Checks

1. **ISO 286-2 / GB/T 1800.2 Exact Band Boundaries (Upper Bound Inclusive!)**:
   - `>18 to 30 mm` (includes `Ø26`, `Ø30.00`!): `H7 = +0.021 / 0`, `g6 = -0.007 / -0.020`, `f7 = -0.020 / -0.041`.
   - `>30 to 50 mm` (starts above `30.00`, includes `Ø34`, `Ø36`, `Ø40`): `H7 = +0.025 / 0`, `g6 = -0.009 / -0.025`, `f7 = -0.025 / -0.050`.
2. **GB/T 4458.4 Curvature Dimension & Thin-Rim Roughness Audit**:
   - Every spherical radius center cross (`+`) lies strictly on the optical axis (`|y_cross - axis_y| <= 0.15 mm`).
   - Short radii whose true center fits in-frame connect straight to the true center (no fake Z-jogs overshooting center); same-side foreshortened Z-jog centers order monotonically by `|R|`.
   - On thin singlets (`ET ~ 1.5–3.0 mm`), verify rim roughness `▽ 1.6` sits cleanly off the `(ET)` extension lines (`audit_dxf_drawing_collisions` `issue_count == 0`).
3. **Thermal Cold-Pinch & Centering Manufacturability**:
   - Check minimum radial clearance at `T_min` (e.g., `-10°C`) across barrel CTE (`6061-T6 23.1 ppm/K`, `416SS 10.5 ppm/K`, `Ti-6Al-4V 8.6 ppm/K`) vs low-CTE glass (`H-LAF50B 5.8 ppm/K`); if widening fit to `H7/f7`, re-run MC with matching `TEDX/TEDY`.
   - Check Karow factor $Z = |D_1/R_1 + D_2/R_2|$ on powered singlets (flat plates exempt); note elements with `Z < 0.56` internally without dictating shop method on the blueprint.
4. **Zoom-Host Real Entrance Pupil Caveat**:
   - For converter/attachment lenses mounted in front of commercial zoom cameras, never assume a constant Stop-to-L1 distance across zoom ratios without bench/prescription verification—use variable `THIC` in MCE or validate with physical aperture stop tests to prevent real-world wide-angle vignetting.
