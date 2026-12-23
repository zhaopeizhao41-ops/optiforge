<div align="center">

<img src="assets/banner.svg" alt="OptiForge — Dual-Engine Optical Engineering Studio &amp; MCP Platform" width="100%">

**Dual-Engine AI-Native Optical Engineering Studio &amp; 69-Tool MCP Platform — built-in zero-dependency Optiland physics kernel (`core/optics_kernel`), optional native Ansys Zemax OpticStudio ZOS-API with one-click UI hot-switching, zero-SolidWorks Sculta 3D optomechanical CAD, and AutoCAD-fidelity GB/T 13323 / ISO 10110 drawings.**

[![Version](https://img.shields.io/badge/Release-v3.1.0-0F172A.svg)](https://github.com/zhaopeizhao41-ops/optiforge/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Built-in Engine](https://img.shields.io/badge/Engine-Embedded%20Optiland-059669.svg)](#dual-engine-invocation--differentiation)
[![OpticStudio](https://img.shields.io/badge/OpticStudio-ZOS--API%20(Optional)-1D4ED8.svg)](https://www.ansys.com/products/optics/ansys-zemax-opticstudio)
[![MCP](https://img.shields.io/badge/MCP-69%20Tools-2F6396.svg)](https://modelcontextprotocol.io/)
[![Studio](https://img.shields.io/badge/Studio-Electron%20%2B%20React%2019-149ECA.svg?logo=react&logoColor=white)](frontend/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

**OptiForge Studio in 48 seconds** · Mandarin narration

</div>

https://github.com/user-attachments/assets/ae3adc7f-8f74-4c9c-b44b-4e0fc728e17e

<div align="center">

**[Download the 1080p60 MP4](https://github.com/zhaopeizhao41-ops/optiforge/raw/refs/heads/main/assets/showcase/optiforge-studio-tour.mp4)** · English and Chinese subtitles · Mandarin or music only

<sub>Trace rays through a Cooke triplet and compare image quality across three fields. Then explore a five-element lens assembly, from tolerance trials to DXF drawings and 3D STEP models.</sub>

</div>

---

## Dual-Engine Invocation &amp; Differentiation

OptiForge ships **OptiForge Studio** as its primary visual engineering application backed by **two first-class optical engines** behind the same **69-tool MCP contract** — with **one-click hot-switching** right from the top-left `OPTILAND ⌄ / ZEMAX ⌄` titlebar badge:

- **Embedded Optiland Physics Kernel (`OPTILAND`, default)** — vendored directly inside `core/optics_kernel/` (MIT, 2,095 compressed glass catalogs, zero external `optiland` or Zemax installation required) with real ray tracing, DLS optimization, thin-film TMM ghost analysis, Huygens/FFT MTF, tolerance Monte Carlo, AutoCAD-fidelity GB/T 13323 / ISO 10110 DXF drawings, and zero-SolidWorks **Sculta Rust 3D CAD** sidecar (`STEP AP214`, `STL`, `GLB`, `OBJ`, `3MF`).
- **Native Zemax ZOS-API (`ZEMAX`, optional)** — full integration with Ansys Zemax OpticStudio ZOS-API (`Standalone` / `Interactive`) for industry-authoritative sign-off, Hammer optimization, and native OpticStudio deliverables.

### 1. Entry Modes at a Glance

| Mode | Command / Entry | Engine Backend | Zemax Required? | Syncs Studio UI? | Runtime Identifier |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **Studio Desktop (Default)** | `OptiForge Studio.exe` *(via `install-studio-entry.ps1`)*<br>`python optiforge.py` | **Embedded Optiland** *(hot-switchable to Zemax in UI)* | No | Native Electron Desktop | Badge: green `OPTILAND ⌄`<br>Click badge to hot-switch |
| **Studio Desktop · Zemax** | `python optiforge.py --engine zemax`<br>`.\start-desktop.ps1 -Engine zemax` | **Zemax ZOS-API** *(hot-switchable to Optiland in UI)* | Yes | Native Electron Desktop | Badge: blue `ZEMAX ⌄`<br>Click badge to hot-switch |
| **Studio Web (Auto-Auth)** | `python optiforge.py --web` | **Embedded Optiland** *(or `--engine zemax`)* | No | Authenticated Local Browser | One-time `#bootstrap=` → `HttpOnly` cookie |
| **Headless MCP (Secondary)** | `python optiforge.py mcp`<br>`server.py --engine optiland\|zemax` | **Optiland** (default) or **Zemax** | Optional | Headless | `zemax_system_info().engine` |
| **Live Auto-Bridge** | `python optiforge.py bridge`<br>`mcp_bridge.py` | Matches open Studio | Follows Studio | Yes (Real-time) | `/api/health` → `engine` |

### 2. Side-by-Side Dual-Engine MCP Configuration

Register **both** engines simultaneously in Claude Desktop, Cursor, VS Code, Codex CLI, Gemini CLI, or Antigravity using the **same single `.venv`**:

```powershell
# Generate side-by-side optiforge-optiland + optiforge-zemax configs for all 6 supported hosts:
python -B connect_agent.py --mode headless --engine both

# Or generate an auto-bridge config that syncs with whichever Studio window is open:
python -B connect_agent.py --mode bridge --engine optiland
```

Example `mcpServers` block (`claude_desktop_config.json` / `.cursor/mcp.json` / `.mcp.json`):

```json
{
  "mcpServers": {
    "optiforge-optiland": {
      "command": "<PATH_TO_VENV_PYTHON>",
      "args": ["-B", "<PATH_TO_REPO>/server.py", "--engine", "optiland"],
      "env": { "OPTIFORGE_ENGINE": "optiland" }
    },
    "optiforge-zemax": {
      "command": "<PATH_TO_VENV_PYTHON>",
      "args": ["-B", "<PATH_TO_REPO>/server.py", "--engine", "zemax"],
      "env": { "OPTIFORGE_ENGINE": "zemax" }
    }
  }
}
```

### 3. Security &amp; Local Privacy Defaults

OptiForge Studio is hardened by default for safe local operation:
- **Authenticated Local Access**: Every API/WebSocket endpoint binds strictly to `127.0.0.1` and enforces Host/Origin checks plus session authentication (`403 AUTH_REQUIRED` without Desktop IPC token or one-time `#bootstrap=` cookie handshake).
- **Safe-by-Default Assistant**: Embedded shell terminal (`/ws/terminal`), custom ACP CLI commands, and ACP terminal creation are **disabled by default** — pass `--allow-shell` only when you explicitly want local shell execution. External AI IDE history scanning is opt-in only.
- **Four-Layer Runtime Provenance**: Clickable **`OPTILAND ⌄ / ZEMAX ⌄`** header switcher, per-analysis provenance badges, `zemax_system_info().engine`, and `GET /api/health` + embedded Agent context.

---

## Visual Showcase I — Built-in Optiland Engine (Zero Zemax, Live Desktop E2E)

Executed completely inside **OptiForge Studio · Optiland** (`python optiforge.py`) driven by the built-in `Antigravity` ACP agent on a classic **50 mm F/4.5 Cooke Triplet** (`±12°` field, `F-d-C` polychromatic wavelengths) with **0 `OpticStudio.exe` processes running**:

- **Closed-Loop Convergence**: Completed Step 0–4 proposal gate (`27 + 135` MCP tool calls), DLS optimization, and diffraction verification to **`EFL = 49.999 mm`**, **`BFL = 46.547 mm`**, **`TOTR = 66.777 mm`**, and **`min MTF @ 30 lp/mm = 0.6467` (`F1 0.8676` / `F2 0.8009` / `F3 0.6467`)**.
- **Cross-Software Manufacturing Deliverables**: Exported portable `.zmx` + `.json`, 4 single-standard **GB/T 13323** engineering drawings (`drawing_assembly.dxf` + `drawing_element_{1..3}.dxf` + PNG/MD specs), and **STEP AP214** solid CAD with traced rays.

<table>
<tr>
<td width="50%"><img src="assets/showcase/optiland-cooke-2d-light.png" alt="OptiForge Studio Optiland 2D Cooke Triplet Ray Trace and LDE"></td>
<td width="50%"><img src="assets/showcase/optiland-cooke-analysis.png" alt="OptiForge Studio Optiland Diffraction Analysis Overview"></td>
</tr>
<tr>
<td><b>Desktop · <code>OPTILAND</code> Titlebar Badge + Live 2D Cooke Triplet</b><br>Shows real 3-field polychromatic rays, paraxial element breakdown (<code>L1 Biconvex f +36.4 mm</code>), DFM health alerts, and live 8-surface LDE table — all calculated in Python without OpticStudio.</td>
<td><b>Diffraction Analysis · Dual <code>OPTILAND</code> Provenance Badges</b><br>Polychromatic FFT MTF, wavefront RMS, Est. Strehl, and spot radii per field with clear separation between gating metrics and diagnostic <code>INFO</code> rows.</td>
</tr>
</table>

---

## Visual Showcase II — 5E/5G Coaxial Optical-Mechanical Assembly

Demonstrating OptiForge's closed-loop optomechanical workflow on a **5-element, 5-group (5E/5G) all-spherical coaxial objective** (`EFL 45 mm`, `F/2.25`, `2ω 10.97°`, `F-d-C` band `486.1–656.3 nm`) paired with a sealed unidirectional drop-in barrel:

- **Glass &amp; Optical Architecture**: Five separated spherical CDGM elements (`H-FK61`, `H-ZF4A`, `H-ZLAF50D`, `H-ZF4A`, `H-LAK53A`) with external exit/relay pupil match.
- **Tolerance-Driven Sealed Mechanics**: Zero-side-port sealed `6061-T6` aluminum barrel, single blackened `H62` brass front retaining ring (preventing aluminum galling), integral rear stop shoulder, tangent-conical convex seats, and `-10°C` Bayar radial clearance margins — lifting 200-trial `SO(3)` Monte Carlo yield (`MTF@30 ≥ 0.60`) to **99.0%**.
- **Multi-Engine 3D Verification**: **11 closed B-Rep solids** with **20 analytical spheres** (`STEP AP214`), **0/55 interference pairs** in SolidWorks 2025 Parasolid checks, and matching Blender 5.2.2 LTS renders.

> **IP &amp; Drawing Protection Notice**: Complete optical prescriptions, surface tolerances, CAD assemblies (`.zmx`/`.step`/`.dxf`), and full engineering drawing sheets are **intentionally excluded** from this public repository. Only partial layer-filtered previews and high-level telemetry are displayed below.

<p align="center">
  <img src="assets/showcase/optiforge-studio-poster.png" alt="OptiForge Studio v3.0 — Dual-Engine Poster (Built-in Optiland + Native Zemax ZOS-API)" width="100%">
</p>

<table>
<tr>
<td width="50%"><img src="assets/showcase/studio-2d-light.png" alt="OptiForge Studio 2D Ray Layout &amp; Mechanical Envelope (Porcelain Light)"></td>
<td width="50%"><img src="assets/showcase/studio-3d-dark.png" alt="OptiForge Studio 3D Cutaway &amp; Multi-Agent ACP Drawer (Obsidian Dark)"></td>
</tr>
<tr>
<td><b>Porcelain Light · 2D Ray Layout &amp; Barrel Envelope</b><br>Proportional cross-section with real multi-field ray fans, dashed <code>CA+3</code> mechanical envelope guards, surface telemetry, and instant DFM health indicators.</td>
<td><b>Obsidian Dark · 3D 3/4 Cutaway &amp; Multi-Agent ACP</b><br>Interactive WebGL/3D cutaway paired with the built-in ACP drawer supporting Agent switching, model selection, and granular <b>Reasoning Effort</b> (<code>Low–XHigh</code>).</td>
</tr>
<tr>
<td width="50%"><img src="assets/showcase/studio-analysis-overview.png" alt="OptiForge Studio Analysis Quality Gates &amp; Field Table"></td>
<td width="50%"><img src="assets/showcase/studio-analysis-glass-paraxial.png" alt="OptiForge Studio CDGM Abbe Glass Map &amp; Power Allocation"></td>
</tr>
<tr>
<td><b>Diffraction &amp; Image-Quality Overview</b><br>One-click evaluation across MTF, OPD wavefront, spot radii, ray fans, and field curvature/distortion, separating <i>gating metrics</i> from <i>diagnostic INFO</i>.</td>
<td><b>Abbe Glass Map &amp; First-Order Power Breakdown</b><br>Interactive Schott / CDGM <code>nd</code>–<code>Vd</code> catalog map highlighting all five active glasses, Petzval contribution <code>Σ(φ/n)</code>, and per-element power balance.</td>
</tr>
<tr>
<td width="50%"><img src="assets/showcase/studio-deliverables-dxf-partial.png" alt="OptiForge Studio DXF Blueprint Viewer (Layer-Filtered Partial D45-M00 Section)"></td>
<td width="50%"><img src="assets/showcase/studio-deliverables-step.png" alt="OptiForge Studio 3D Shaded B-Rep Solid Cutaway STEP AP214 Viewer"></td>
</tr>
<tr>
<td><b>Interactive DXF Viewer (Partial <code>D45-M00</code> Section)</b><br>Layer toggles hide <code>0_FRAME</code>, <code>1_TABLE</code>, <code>5_DIMENSION</code>, and <code>6_TEXT</code> while rendering crisp <code>2_CONTOUR</code>, <code>4_HATCH</code>, and <code>3_AXIS</code> cross-section + front view vectors with zero exposed dimensions or BOM.</td>
<td><b>STEP AP214 3D Shaded B-Rep Solid Inspector</b><br>Analytically tessellates all 191 cylinders, cones, spheres, and annular planes (<b>10,024</b> shaded facets + <b>386</b> crisp edges) with live <b>Cutaway Solid / Full Solid / Wireframe</b> switching, SolidWorks part colors, and clickable solid pills.</td>
</tr>
</table>

<p align="center">
  <img src="assets/showcase/optomech-3d-cutaway-exploded.png" alt="5E/5G Sealed Barrel 270° Cutaway and Unidirectional Drop-In Exploded Assembly" width="100%">
  <br><sub><b>Cross-Engine 3D Optomechanical Verification</b>: Blender 5.2.2 LTS 270° cutaway &amp; unidirectional drop-in exploded stack verified against SolidWorks 2025 B-Rep geometry (11 solids, 0/55 interference, 99.0% MC yield; full dimensions withheld).</sub>
</p>

---

## Core Engineering Capabilities

1. **Mandatory 5-Stage Human-Gated Design SOP**
   - **Step 0 — Spec Completeness Audit**: `zemax_audit_requirements` halts blind guessing and requests missing specs with industry defaults attached.
   - **Step 1 — Literature &amp; Patent Search**: Ground starting topologies in classical forms or published patents.
   - **Step 2 — First-Order &amp; Seidel Reasoning**: Allocate element powers, control angles of incidence, and enforce compact internal air-gap budgets (`MXCA ≤ 12 mm`).
   - **Step 3 &amp; 4 — Proposal Registration &amp; Explicit Approval Gate**: Every modeling tool (`zemax_apply_prescription`, optimization, ray trace) stays locked (`PROPOSAL_NOT_CONFIRMED`) until the engineer explicitly confirms the proposal.
2. **Fabrication Rules Enforced as Pre-Flight Gates**
   - Full-table atomic pre-check via `OpticalRuleCheck` *before* writing surfaces: minimum center/edge thickness evaluated at clear aperture, Karow bell-clamping centering factor, test-plate steepness limits (`|R| ≥ 0.7 × D`), hemispheric/flat bans, mirror/grating type discipline, and Real Ray Aiming enforcement.
3. **Resilient Optimization &amp; Tolerance Loop**
   - Pre-flight ray feasibility scan catches TIR or missed surfaces before DLS/Hammer runs; stagnation detection halts wasted cycles when `ΔMF/MF < 0.5%`; multi-module systems enforce pupil conjugation and double telecentricity via barrier operands (`EFLA`, `REAA`, `REAY`, `RAID`, `MNEG`, `MNEA`).
4. **Pure Single-Standard Drawings &amp; Cross-Software Deliverables**
   - `zemax_export_optical_drawing` emits pure single-standard **GB/T 13323 / 14689** or **ISO 10110** vector `.dxf` drawings + previews with automated collision and text-overlap auditing.
   - `zemax_save_file`, `zemax_export_cad`, `zemax_export_prescription_for_cad`, and `zemax_export_solidworks_assembly` export open `.zmx` / `.json` prescriptions and AP214 solid assemblies verifiable in Zemax OpticStudio, Optiland, SolidWorks, or FreeCAD.

<details>
<summary><b>Tool Catalog (69 MCP Tools, 15 Resources, 3 Prompts Across 7 Engineering Modules)</b></summary>

| Module | Count | Representative Tools |
| :--- | :---: | :--- |
| **Workbench &amp; Collaboration** | 14 | `optiforge_workbench_view`, `optiforge_workbench_status`, `optiforge_workbench_events`, `optiforge_workbench_wait_for_task`, `optiforge_workbench_navigate`, `zemax_get_workbench_snapshot`, `zemax_design_workflow`, `zemax_claim_design_task`, `zemax_list_design_tasks`, `zemax_update_design_task`, `zemax_register_design_proposal`, `zemax_confirm_design_proposal`, `zemax_audit_requirements`, `zemax_system_info` |
| **Project &amp; File Lifecycle** | 8 | `zemax_new_file`, `zemax_load_file`, `zemax_save_file`, `zemax_load_template`, `zemax_get_system_data`, `zemax_set_project`, `zemax_get_project`, `zemax_list_projects` |
| **Optical Setup &amp; Prescription** | 16 | `zemax_apply_prescription`, `zemax_set_aperture`, `zemax_set_fields`, `zemax_set_wavelengths`, `zemax_set_ray_aiming`, `zemax_surface_operations`, `zemax_insert_surface`, `zemax_delete_surface`, `zemax_set_solve`, `zemax_set_surface_type`, `zemax_set_surface_params`, `zemax_add_fold_mirror`, `zemax_add_scan_mirror`, `zemax_mce_setup`, `zemax_mce_set_operand`, `zemax_mce_get` |
| **Optimization &amp; Merit Control** | 6 | `zemax_setup_merit_function`, `zemax_add_operand`, `zemax_add_operands`, `zemax_quick_focus`, `zemax_run_optimization`, `zemax_run_hammer` |
| **Analysis &amp; Specialized Audits** | 14 | `zemax_run_analysis_suite`, `zemax_run_spot_diagram`, `zemax_run_fft_mtf`, `zemax_run_ray_fan`, `zemax_run_wavefront_map`, `zemax_run_field_curvature_distortion`, `zemax_run_huygens_psf`, `zemax_export_spot_diagram_plot`, `zemax_get_envelope`, `zemax_setup_tissue_stack`, `zemax_confocal_response`, `zemax_fiber_coupling`, `zemax_scan_pupil_check`, `zemax_audit_retroreflection` |
| **Validation, Rules &amp; Tolerance** | 3 | `zemax_validate_design_rules`, `zemax_lookup_manual`, `zemax_run_tolerance_analysis` |
| **Optomechanics, Drawings &amp; CAD** | 8 | `zemax_generate_barrel_assembly`, `zemax_compute_optomech_spacing`, `zemax_generate_mount_interface`, `zemax_generate_folded_drawing`, `zemax_export_optical_drawing`, `zemax_export_cad`, `zemax_export_prescription_for_cad`, `zemax_export_solidworks_assembly` |

</details>

---

<a name="quickstart"></a>
## Quickstart

### Prerequisites

- **OS**: Windows 10 / 11 x64
- **Python**: 3.10+ (`pip install -r requirements.txt`) — **Optiland physics kernel is already embedded** in `core/optics_kernel/` (single environment, zero external Optiland or Zemax install required)
- **3D Optomechanical CAD (Zero SolidWorks)**: Automatically uses the open-source Rust CLI sidecar [`sculta-3d`](https://github.com/wrong-nebula/sculta) (`cad_backend="auto"` / `"sculta"`, via `sculta` on PATH or `npx --yes sculta-3d`) to export colored `STEP AP214`, `STL`, `GLB`, `OBJ`, and `3MF`
- **Zemax OpticStudio** *(optional — only needed when switching to Native ZOS-API)*: Ansys Zemax OpticStudio 2021+ with ZOS-API license
- **Node.js 20.19+** *(needed to build the Studio UI and run Electron Desktop or `npx sculta-3d`)*

```powershell
git clone https://github.com/zhaopeizhao41-ops/optiforge.git
cd optiforge
pip install -r requirements.txt
```

### Option A — Launch OptiForge Studio (Primary Visual Application + One-Click Engine Switcher)

```powershell
cd frontend; npm ci; npm run build; cd ..

# Install native zero-console OptiForge Studio.exe + Desktop / Start Menu shortcuts (Windows):
.\scripts\install-studio-entry.ps1

# Or launch directly via unified Python entry point:
python optiforge.py                       # Built-in Optiland Studio Desktop (click top-left badge to hot-switch to Zemax)
python optiforge.py lens.zmx              # Open a model directly in Studio Desktop
python optiforge.py --web                 # Launch authenticated Studio in system browser
python optiforge.py --engine zemax        # Start directly on Native Zemax ZOS-API
python optiforge.py --demo                # Isolated offline SIM demo preview
python optiforge.py --allow-shell         # Opt-in to embedded terminal / custom CLI commands
```

### Option B — Connect OptiForge MCP (Secondary Headless Dual-Engine or Live Bridge)

Generate ready-to-paste configurations for **Claude Code, Claude Desktop, Cursor, VS Code, Codex CLI, and Gemini CLI**:

```powershell
python -B connect_agent.py --mode headless --engine both --check
```

- **Explicit Headless Dual-Engine**: Run `python optiforge.py mcp` (or configure `optiforge-optiland` &amp; `optiforge-zemax` side by side).
- **Hybrid Live Bridge**: Use `python optiforge.py bridge` (`connect_agent.py --mode bridge`) so external MCP calls sync live with your open Studio window.

### Option C — Stage Clean Release Packages for Both Editions

Use the built-in allowlist staging script to package clean public distributions (strictly excluding `output/`, local `.mcp.json`, virtual environments, credentials, and scratch artifacts):

```powershell
.\scripts\stage-release.ps1 -Edition all
```

Artifacts are written outside the repo to `%TEMP%\optiforge-releases\optiforge-studio` and `%TEMP%\optiforge-releases\optiforge-mcp` with an automated hygiene verification pass.

---

## Repository Structure

```text
optiforge.py                Primary unified CLI entry (Studio Desktop / --web / mcp / bridge)
server.py                   69-tool declarative FastMCP server (--engine optiland|zemax)
mcp_bridge.py               Live MCP-to-Workbench bridge with automatic engine detection
connect_agent.py            Generates single, bridged, or side-by-side dual-engine MCP configs
workbench_v2.py             Hardened Starlette + WebSocket ASGI backend (--engine optiland|zemax)
workbench_v2/               Authenticated Agent ACP/HTTP bridge, CAD/DXF/STEP viewer, DFM auditor
frontend/                   React 19 + Vite + ECharts + Tailwind Studio UI (in-UI engine switcher)
desktop/                    Electron desktop host + native zero-console launcher (launcher.cs)
core/optics_kernel/         Embedded MIT sequential Optiland physics kernel + compressed glass DB
core/cad/                   Pure-Python STEP exporter + MIT-safe Sculta Rust 3D CAD CLI sidecar
core/engines/               OptilandEngine + ZemaxEngine adapters, AGF catalogs, TMM ghosts, .zmx I/O
core/                       ZOS-API session pool, state machine, quality gates, real-ray tracer
domain/                     Design templates, manufacturing rules (Karow/DFM), operand KB
tools/                      69 MCP tool implementations across optical, tolerance, AutoCAD-safe DXF &amp; 3D CAD
scripts/                    Native shortcut installer (install-studio-entry.ps1) &amp; release stager
assets/                     Brand identity &amp; IP-safe showcase media (Optiland + 5E/5G)
```

---

## Contact

- **Email**: [zhaopeizhao41@gmail.com](mailto:zhaopeizhao41@gmail.com)
- **GitHub Issues**: [zhaopeizhao41-ops/optiforge/issues](https://github.com/zhaopeizhao41-ops/optiforge/issues)
- **WeChat** *(Optical engineering, MCP integration, and open-source collaboration)*:

<p>
  <img src="assets/wechat-qr.jpg" alt="WeChat QR — Heng Gulu (OptiForge)" width="175">
</p>

---

## License

Released under the [MIT License](LICENSE).
