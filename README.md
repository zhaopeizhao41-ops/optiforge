<div align="center">

<img src="assets/banner.svg" alt="OptiForge — Dual-Engine Optical Engineering Studio &amp; MCP Platform" width="100%">

**Dual-Engine AI-Native Optical Engineering Studio &amp; 70-Tool MCP Platform — run zero-dependency physics with Built-in Optiland or native Ansys Zemax OpticStudio ZOS-API, from a single prompt to diffraction-limited optics, tolerance verification, 3D STEP CAD, and engineering drawings.**

[![Version](https://img.shields.io/badge/Release-v3.0.0-0F172A.svg)](https://github.com/zhaopeizhao41-ops/optiforge/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Built-in Engine](https://img.shields.io/badge/Engine-Optiland%20Zero--Dep-059669.svg)](#dual-engine-invocation--differentiation)
[![OpticStudio](https://img.shields.io/badge/OpticStudio-ZOS--API%20(Optional)-1D4ED8.svg)](https://www.ansys.com/products/optics/ansys-zemax-opticstudio)
[![MCP](https://img.shields.io/badge/MCP-70%20Tools-2F6396.svg)](https://modelcontextprotocol.io/)
[![Studio](https://img.shields.io/badge/Studio-Electron%20%2B%20React%2019-149ECA.svg?logo=react&logoColor=white)](frontend/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

<br>

<a href="assets/showcase/optiforge-studio-tour.mp4">
  <img src="assets/showcase/optiforge-studio-tour.gif" alt="OptiForge Studio v3.0 — Dual-Engine Kinetic Tour (Built-in Optiland + Native Zemax ZOS-API)" width="100%">
</a>

<sub>21-second 60 FPS kinetic walkthrough across 6 acts (click to open full 1280×720 H.264 MP4). Features the live <b>Built-in Optiland Engine</b> desktop capture (<code>0 OpticStudio.exe</code>), interactive 2D/3D ray tracing, multi-agent ACP orchestration, layer-filtered <code>D45-M00</code> blueprint vectors, <code>SO(3)</code> tolerancing, and dual-engine MCP routing.</sub>

</div>

---

## Dual-Engine Invocation &amp; Differentiation

OptiForge v3.0 ships **two first-class optical engines** behind the exact same **70-tool MCP contract** and **OptiForge Studio Desktop UI**:

- **Built-in Optiland Engine (`OPTILAND`)** — pure Python + PyTorch Adam / DLS optimization, thin-film TMM ghost analysis, Huygens/FFT MTF, tolerance Monte Carlo, GB/T 13323 / ISO 10110 DXF drawings, and OpenCASCADE STEP AP214 export with **zero Zemax OpticStudio installation required**.
- **Native Zemax ZOS-API (`ZEMAX`)** — full integration with Ansys Zemax OpticStudio ZOS-API (`Standalone` / `Interactive`) for industry-authoritative sign-off, Hammer optimization, and native OpticStudio deliverables.

### 1. Five Entry Modes at a Glance

| Mode | Command / Server Name | Engine Backend | Zemax Required? | Syncs Desktop UI? | Runtime Identifier |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **Desktop · Optiland** | `start-desktop-optiland.bat`<br>`start-desktop.ps1 -Engine optiland` | **Optiland** (Built-in) | No | Built-in Desktop | Title: `OptiForge Studio · Optiland`<br>Badge: green `OPTILAND` |
| **Desktop · Zemax** | `start-desktop.bat`<br>`start-desktop.ps1` | **Zemax ZOS-API** | Yes | Built-in Desktop | Title: `OptiForge Studio · Zemax`<br>Badge: blue `ZEMAX` |
| **Headless MCP · Optiland** | `server.py --engine optiland`<br>MCP name: `optiforge-optiland` | **Optiland** (Built-in) | No | Headless | `zemax_system_info().engine == "optiland"`<br>stderr: `engine=optiland` |
| **Headless MCP · Zemax** | `server.py --engine zemax`<br>MCP name: `optiforge-zemax` | **Zemax ZOS-API** | Yes | Headless | `zemax_system_info().engine == "zemax"`<br>stderr: `engine=zemax` |
| **Live Auto-Bridge** | `mcp_bridge.py` (`--engine optiland\|zemax` fallback)<br>MCP name: `optiforge` | Matches open Desktop | Follows Desktop | Yes (Real-time) | `/api/health` → `engine` (`optiland` / `zemax`) |

### 2. Side-by-Side Dual-Engine MCP Configuration

Register **both** engines simultaneously in Claude Desktop, Cursor, VS Code, Codex CLI, Gemini CLI, or Antigravity so you can explicitly choose which backend an agent invokes:

```powershell
# Generate side-by-side optiforge-optiland + optiforge-zemax configs for all 6 supported hosts:
python -B connect_agent.py --mode headless --engine both `
  --python-optiland "D:\optiland\.venv\Scripts\python.exe" `
  --python-zemax "D:\optiforge\.venv\Scripts\python.exe"

# Or generate an auto-bridge config that syncs with whichever Desktop window is open:
python -B connect_agent.py --mode bridge --engine optiland
```

Example `mcpServers` block (`claude_desktop_config.json` / `.cursor/mcp.json` / `.mcp.json`):

```json
{
  "mcpServers": {
    "optiforge-optiland": {
      "command": "<PATH_TO_OPTILAND_PYTHON>",
      "args": ["-B", "<PATH_TO_REPO>/server.py", "--engine", "optiland"],
      "env": { "OPTIFORGE_ENGINE": "optiland" }
    },
    "optiforge-zemax": {
      "command": "<PATH_TO_ZEMAX_PYTHON>",
      "args": ["-B", "<PATH_TO_REPO>/server.py", "--engine", "zemax"],
      "env": { "OPTIFORGE_ENGINE": "zemax" }
    }
  }
}
```

### 3. Four-Layer Runtime Provenance

You can always verify which engine is active without ambiguity:
1. **Desktop Window Title &amp; Titlebar Pill**: Green **`OPTILAND`** (`OptiForge Studio · Optiland`) vs. Blue **`ZEMAX`** (`OptiForge Studio · Zemax`) vs. Amber **`SIM`** (`OptiForge Studio · Demo`).
2. **Analysis Overview Provenance Badge**: Every diffraction run stamps `OPTILAND`, `ZEMAX`, or `SIM` inside the Analysis Specs card and copied Markdown report.
3. **MCP Tool Response**: Calling `zemax_system_info()` returns `"engine": "optiland"` or `"engine": "zemax"` alongside paraxial telemetry.
4. **HTTP Health &amp; Embedded Agent Context**: `GET /api/health` returns `"engine"`, and the Desktop's embedded ACP agent receives the active engine name in its context prefix.

---

## Visual Showcase I — Built-in Optiland Engine (Zero Zemax, Live Desktop E2E)

Executed completely inside **OptiForge Studio · Optiland** (`start-desktop-optiland.bat`) driven by the built-in `Antigravity` ACP agent on a classic **50 mm F/4.5 Cooke Triplet** (`±12°` field, `F-d-C` polychromatic wavelengths) with **0 `OpticStudio.exe` processes running**:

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
<summary><b>Tool Catalog (70 MCP Tools, 14 Resources, 3 Prompts Across 7 Engineering Modules)</b></summary>

| Module | Count | Representative Tools |
| :--- | :---: | :--- |
| **Workbench &amp; Collaboration** | 15 | `optiforge_workbench_view`, `optiforge_workbench_status`, `optiforge_workbench_desktop_diagnostics`, `optiforge_workbench_events`, `optiforge_workbench_wait_for_task`, `optiforge_workbench_navigate`, `zemax_get_workbench_snapshot`, `zemax_design_workflow`, `zemax_claim_design_task`, `zemax_list_design_tasks`, `zemax_update_design_task`, `zemax_register_design_proposal`, `zemax_confirm_design_proposal`, `zemax_audit_requirements`, `zemax_system_info` |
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
- **Python**: 3.10+ (`pip install -r requirements.txt`)
- **Built-in Optiland Engine** *(zero Zemax required)*: `pip install optiland` in your Optiland Python runtime (supports PyTorch autodiff, DLS, TMM ghosts, and `.agf` glass catalogs)
- **Zemax OpticStudio** *(optional — only needed for the Native ZOS-API engine)*: Ansys Zemax OpticStudio 2021+ with ZOS-API license (Premium / Professional / Enterprise)
- **Node.js 20.19+** *(only needed if building the Studio Desktop UI from source)*

```powershell
git clone https://github.com/zhaopeizhao41-ops/optiforge.git
cd optiforge
pip install -r requirements.txt
```

### Option A — Launch OptiForge Studio (Desktop Visual Workbench + Multi-Agent Hub)

```powershell
cd frontend; npm ci; npm run build; cd ..
.\start-desktop-optiland.bat # Standalone Optiland engine (zero Zemax license required)
.\start-desktop.bat          # Native Zemax ZOS-API engine + built-in Agent Drawer
.\start-desktop-demo.bat     # Isolated offline SIM demo preview
```

Or via PowerShell with explicit engine &amp; catalog arguments:

```powershell
.\start-desktop.ps1 -Engine optiland -SkipBuild   # Built-in Optiland + Desktop UI
.\start-desktop.ps1 -SkipBuild                    # Native Zemax ZOS-API + Desktop UI
.\start-desktop.ps1 -Demo -SkipBuild              # Offline SIM preview
```

### Option B — Connect OptiForge MCP (Headless Dual-Engine or Live Bridge)

Generate ready-to-paste configurations for **Claude Code, Claude Desktop, Cursor, VS Code, Codex CLI, and Gemini CLI**:

```powershell
python -B connect_agent.py --mode headless --engine both --check
```

- **Explicit Headless Dual-Engine**: Configure `optiforge-optiland` (`server.py --engine optiland`) and `optiforge-zemax` (`server.py --engine zemax`) side by side.
- **Hybrid Live Bridge**: Use `python -B connect_agent.py --mode bridge` so `mcp_bridge.py` forwards external MCP tool calls into whichever Desktop Studio window (`Optiland` or `Zemax`) is currently running.

### Option C — Stage Clean Release Packages for Both Editions

Use the built-in allowlist staging script to package clean public distributions (strictly excluding `output/`, local `.mcp.json`, virtual environments, credentials, and scratch artifacts):

```powershell
.\scripts\stage-release.ps1 -Edition all
```

Artifacts are written outside the repo to `%TEMP%\optiforge-releases\optiforge-studio` and `%TEMP%\optiforge-releases\optiforge-mcp` with an automated hygiene verification pass.

---

## Repository Structure

```text
server.py                   70-tool FastMCP entry point (--engine optiland|zemax)
mcp_bridge.py               Live MCP-to-Workbench bridge with automatic engine detection
connect_agent.py            Generates single, bridged, or side-by-side dual-engine MCP configs
workbench_v2.py             Starlette + WebSocket ASGI backend (--engine optiland|zemax)
workbench_v2/               Agent ACP/HTTP bridge, CAD/DXF/STEP preview engine, DFM auditor
frontend/                   React 19 + Vite + ECharts + Tailwind Studio UI (OPTILAND/ZEMAX badges)
desktop/                    Electron desktop host with engine-aware titles and file filters
core/engines/               Built-in Optiland engine, AGF catalog adapter, TMM ghosts, .zmx I/O
core/                       ZOS-API session pool, state machine, quality gates, real-ray tracer
domain/                     Design templates, manufacturing rules (Karow/DFM), operand KB
tools/                      70 MCP tool implementations across optical, tolerance, drawing, and CAD
scripts/                    Clean release staging utility (stage-release.ps1)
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
