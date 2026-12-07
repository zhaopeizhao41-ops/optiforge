<div align="center">

<img src="assets/banner.svg" alt="OptiForge — Optical Engineering Studio &amp; MCP Platform" width="100%">

**AI-Native Optical Engineering Studio &amp; 70-Tool MCP Platform over the Ansys Zemax ZOS-API — from a single spec to diffraction-limited optics, manufacturing audits, 3D CAD, and engineering drawings.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Studio](https://img.shields.io/badge/Studio-Electron%20%2B%20React%2019-149ECA.svg?logo=react&logoColor=white)](frontend/)
[![OpticStudio](https://img.shields.io/badge/OpticStudio-ZOS--API-C8102E.svg)](https://www.ansys.com/products/optics/ansys-zemax-opticstudio)
[![MCP](https://img.shields.io/badge/MCP-70%20Tools-2F6396.svg)](https://modelcontextprotocol.io/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg?logo=windows&logoColor=white)](#quickstart)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

<br>

<a href="assets/showcase/optiforge-studio-tour.mp4">
  <img src="assets/showcase/optiforge-studio-tour.gif" alt="OptiForge Studio v2 &amp; Dual-Edition Optical Engineering Tour" width="100%">
</a>

<sub>16-second 60 FPS kinetic walkthrough (click to play MP4). Live 2D/3D Studio viewport previews shown below use OptiForge's isolated offline simulator (<code>SIM</code>, without opening OpticStudio); SolidWorks 2025 / Blender 5.2.2 3D optomechanical renders and <code>SO(3)</code> tolerancing metrics come from verified closed-loop assembly runs.</sub>

</div>

---

## Two Editions, One Unified Engine

OptiForge ships from one codebase in **two official distributions**, letting teams choose either a standalone visual workbench or a lightweight headless MCP backend — or link both to the same live optical engine:

| Edition | Built For | Interface &amp; Agent Integration | Entry Points |
| :--- | :--- | :--- | :--- |
| **1. OptiForge Studio** *(Desktop App + Multi-Agent Hub)* | Optical &amp; optomechanical engineers who want interactive 2D/3D inspection, CAD previews, and visual control over AI Agents | Packaged **Electron + React 19** desktop workbench with built-in **ACP &amp; HTTP Agent Drawer** (`Antigravity`, `Codex CLI`, `Claude Code`, `Gemini CLI`, OpenAI-compatible) featuring per-model **Reasoning Effort** selection | `start-desktop.bat`<br>`start-desktop-demo.bat`<br>`scripts/stage-release.ps1 -Edition studio` |
| **2. OptiForge MCP** *(Headless Server)* | Agent-first IDE / CLI workflows driven from existing coding assistants without opening a desktop window | Pure stdio **Model Context Protocol** server exposing **70 tools**, 14 resources, and 3 workflow prompts directly to external MCP clients | `server.py`<br>`connect_agent.py`<br>`scripts/stage-release.ps1 -Edition mcp` |
| **Hybrid Live Sync** | Teams running an external IDE Agent alongside the visual Studio viewport | `mcp_bridge.py` forwards every external MCP tool call to the running Workbench v2 engine (`OPTIFORGE_SERVICE_URL`) so UI, CAD previews, and approval gates stay synchronized in real time | `start-desktop.ps1` + `connect_agent.py` |

---

## Visual Showcase: 5E/5G Coaxial Optical-Mechanical Assembly

This showcase demonstrates OptiForge's closed-loop workflow on a **5-element, 5-group (5E/5G) all-spherical coaxial objective** (`EFL 45 mm`, `F/2.25`, `2ω 10.97°`, `F-d-C` band `486.1–656.3 nm`) paired with a sealed unidirectional drop-in optomechanical barrel:

- **Glass &amp; Optical Architecture**: Five separated spherical CDGM elements (`H-FK61`, `H-ZF4A`, `H-ZLAF50D`, `H-ZF4A`, `H-LAK53A`) with external exit/relay pupil match.
- **Tolerance-Driven Sealed Mechanics**: Zero-side-port sealed `6061-T6` aluminum barrel, single blackened `H62` brass front retaining ring (preventing aluminum galling), integral rear stop shoulder, tangent-conical convex seats, and `-10°C` Bayar radial clearance margins — lifting 200-trial `SO(3)` Monte Carlo yield (`MTF@30 ≥ 0.60`) to **99.0%**.
- **Multi-Engine 3D Verification**: **11 closed B-Rep solids** with **20 analytical spheres** (`STEP AP214`), **0/55 interference pairs** in SolidWorks 2025 Parasolid checks, and matching Blender 5.2.2 LTS renders.

> **IP &amp; Drawing Protection Notice**: Complete optical prescriptions, surface tolerances, CAD assemblies (`.zmx`/`.step`/`.dxf`), and full engineering drawing sheets are **intentionally excluded** from this public repository. Only partial layer-filtered previews and high-level telemetry are displayed below.

<p align="center">
  <img src="assets/showcase/optiforge-studio-poster.png" alt="OptiForge Studio v2 — 5E/5G 3D Shaded B-Rep Cutaway, F-d-C Ray Trace &amp; Partial D45-M00 Poster" width="100%">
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
   - Full-table atomic pre-check via `OpticalRuleCheck` *before* writing surfaces into OpticStudio: minimum center/edge thickness evaluated at clear aperture, Karow bell-clamping centering factor, test-plate steepness limits (`|R| ≥ 0.7 × D`), hemispheric/flat bans, mirror/grating type discipline, and Real Ray Aiming enforcement.
3. **Resilient Optimization &amp; Tolerance Loop**
   - Pre-flight ray feasibility scan catches TIR or missed surfaces before DLS/Hammer runs; stagnation detection halts wasted cycles when `ΔMF/MF < 0.5%`; multi-module systems enforce pupil conjugation and double telecentricity via barrier operands (`EFLA`, `REAA`, `REAY`, `RAID`, `MNEG`, `MNEA`).
4. **Pure Single-Standard Drawings &amp; SolidWorks Bridge**
   - `zemax_export_optical_drawing` emits pure single-standard **GB/T 13323 / 14689** or **ISO 10110** vector `.dxf` drawings + previews with automated collision and text-overlap auditing.
   - `zemax_export_cad`, `zemax_export_prescription_for_cad`, and `zemax_export_solidworks_assembly` bridge directly to SolidWorks AP214 solid assemblies.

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
- **OpticStudio** *(for live optical simulation &amp; ZOS-API tools)*: Ansys Zemax OpticStudio 2021+ with ZOS-API license (Premium / Professional / Enterprise)
- **Node.js 20.19+** *(only needed if building the Studio Desktop UI from source)*

```powershell
git clone https://github.com/zhaopeizhao41-ops/optiforge.git
cd optiforge
pip install -r requirements.txt
```

### Option A — Launch OptiForge Studio (Desktop Visual Workbench + Multi-Agent Hub)

```powershell
cd frontend; npm ci; npm run build; cd ..
.\start-desktop.bat          # Production mode (connects to Zemax ZOS-API + built-in Agent Drawer)
.\start-desktop-optiland.bat # Standalone Optiland physics engine mode (full calculation without Zemax)
.\start-desktop-demo.bat     # Simulated offline demo mode (no Zemax license required)
```

Or via PowerShell with options:

```powershell
.\start-desktop.ps1 -Demo -SkipBuild               # Offline SIM preview
.\start-desktop.ps1 -Engine optiland -SkipBuild    # Standalone Optiland engine + Studio desktop
.\start-desktop.ps1                                # Full OpticStudio + Studio desktop session
```

### Option B — Connect OptiForge MCP (Headless Mode or Live Sync)

Generate ready-to-paste configurations for **Claude Code, Claude Desktop, Cursor, VS Code, Codex CLI, and Gemini CLI**:

```powershell
python -B connect_agent.py --check
```

- **With OptiForge Studio already open**: `connect_agent.py` points MCP clients at `mcp_bridge.py`, forwarding tool calls into the live Studio engine.
- **Headless without UI**: Point your MCP client directly at `server.py`:

```json
{
  "mcpServers": {
    "optiforge": {
      "command": "python",
      "args": ["-B", "<PATH_TO_REPO>/server.py"]
    }
  }
}
```

### Option C — Stage Clean Release Packages for Both Editions

Use the built-in allowlist staging script to package clean public distributions (strictly excluding `output/`, local `.mcp.json`, virtual environments, credentials, and scratch artifacts):

```powershell
.\scripts\stage-release.ps1 -Edition all
```

Artifacts are written outside the repo to `%TEMP%\optiforge-releases\optiforge-studio` and `%TEMP%\optiforge-releases\optiforge-mcp` with an automated hygiene verification pass.

---

## Repository Structure

```text
server.py              70-tool FastMCP entry point, 14 resources, and 3 workflow prompts
mcp_bridge.py          Live MCP-to-Workbench engine forwarder
connect_agent.py       Generates MCP config snippets for 6 IDE/CLI agent hosts
workbench_v2.py        Starlette + WebSocket ASGI backend for OptiForge Studio v2
workbench_v2/          Agent ACP/HTTP bridge, CAD/DXF/STEP preview engine, DFM auditor, deliverables API
frontend/              React 19 + Vite + ECharts + Tailwind Studio UI
desktop/               Electron desktop host with native window controls and Icon B branding
core/                  ZOS-API session pool, state machine, quality gates, real-ray tracer
domain/                Design templates, manufacturing rules (Karow/DFM), operand KB, expert manuals
tools/                 70 MCP tool implementations across optical, tolerance, drawing, and SolidWorks bridges
scripts/               Clean release staging utility (stage-release.ps1)
assets/                Brand identity & IP-safe 5E/5G showcase media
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
