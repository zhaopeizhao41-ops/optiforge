<div align="center">

<img src="assets/banner.svg" alt="OptiForge 光匠 — 双引擎光学工程工作台与 MCP 平台" width="100%">

**双引擎 AI 原生光学工程工作台与 70 工具 MCP 平台：支持内置 Optiland（零 Zemax 依赖）与原生 Zemax ZOS-API 双引擎并行运行，从一句设计需求到衍射极限光学系统、公差验证、三维装配与工程图纸全闭环。**

[![Version](https://img.shields.io/badge/Release-v3.0.0-0F172A.svg)](https://github.com/zhaopeizhao41-ops/optiforge/releases)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Built-in Engine](https://img.shields.io/badge/Engine-Optiland%20Zero--Dep-059669.svg)](#双引擎调用与区分指南)
[![OpticStudio](https://img.shields.io/badge/OpticStudio-ZOS--API%20(可选)-1D4ED8.svg)](https://www.ansys.com/products/optics/ansys-zemax-opticstudio)
[![MCP](https://img.shields.io/badge/MCP-70%20Tools-2F6396.svg)](https://modelcontextprotocol.io/)
[![Studio](https://img.shields.io/badge/Studio-Electron%20%2B%20React%2019-149ECA.svg?logo=react&logoColor=white)](frontend/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[English](README.md) · **简体中文**

<br>

<a href="assets/showcase/optiforge-studio-tour.mp4">
  <img src="assets/showcase/optiforge-studio-tour.gif" alt="OptiForge Studio v3.0 双引擎光学工程平台动效演示" width="100%">
</a>

<sub>21 秒 6 幕 60 FPS 高清导览（点击播放 1280×720 H.264 MP4）。包含<b>内置 Optiland 引擎</b>零 Zemax 实机桌面运行实拍（<code>0 OpticStudio.exe</code>）、交互式 2D/3D 光追、多智能体 ACP 编排、隐藏敏感图层的 <code>D45-M00</code> 图纸预览、<code>SO(3)</code> 公差收敛及双引擎 MCP 调用矩阵。</sub>

</div>

---

## 双引擎调用与区分指南

OptiForge v3.0 在同一套 **70 工具 MCP 契约** 与 **OptiForge Studio 桌面工作台** 之下，提供**两个并列的一等光学引擎**：

- **内置 Optiland 物理引擎（`OPTILAND`）**：纯 Python 运行，集成 PyTorch Adam + 阻尼最小二乘优化、薄膜传输矩阵 (TMM) 鬼像审计、衍射 MTF/波前分析、蒙特卡洛公差、国标 GB/T 13323 / ISO 10110 `.dxf` 出图与 OpenCASCADE `STEP AP214` 三维实体导出——**完全无需安装 Zemax OpticStudio**。
- **原生 Zemax ZOS-API（`ZEMAX`）**：直连本地 Ansys Zemax OpticStudio（`Standalone` / `Interactive`），保留行业权威软件的 Hammer 全局搜索、原生公差分析与 `.zmx` 闭环复核能力。

### 1. 五种运行形态一目了然

| 运行形态 | 启动入口 / MCP 服务名 | 计算引擎 | 需要 Zemax 授权？ | 同步桌面界面？ | 运行时识别标志 |
| :--- | :--- | :--- | :---: | :---: | :--- |
| **桌面端 · Optiland** | `start-desktop-optiland.bat`<br>`start-desktop.ps1 -Engine optiland` | **Optiland 内置引擎** | 否 | 内置桌面端 | 窗口标题：`OptiForge Studio · Optiland`<br>界面徽章：绿色 `OPTILAND` |
| **桌面端 · Zemax** | `start-desktop.bat`<br>`start-desktop.ps1` | **Zemax ZOS-API** | 是 | 内置桌面端 | 窗口标题：`OptiForge Studio · Zemax`<br>界面徽章：蓝色 `ZEMAX` |
| **无头 MCP · Optiland** | `server.py --engine optiland`<br>服务名：`optiforge-optiland` | **Optiland 内置引擎** | 否 | 纯无头后端 | `zemax_system_info().engine == "optiland"`<br>stderr：`engine=optiland` |
| **无头 MCP · Zemax** | `server.py --engine zemax`<br>服务名：`optiforge-zemax` | **Zemax ZOS-API** | 是 | 纯无头后端 | `zemax_system_info().engine == "zemax"`<br>stderr：`engine=zemax` |
| **智能桥接联动** | `mcp_bridge.py`（支持 `--engine optiland\|zemax` 离线回退）<br>服务名：`optiforge` | 跟随当前桌面端 | 随桌面端 | 实时双端同步 | `/api/health` 返回当前 `engine` |

### 2. 并排注册双引擎 MCP（推荐用法）

一条命令即可为 **Claude Desktop、Claude Code、Cursor、VS Code、Codex CLI、Gemini CLI** 生成并排配置，在同一个对话里明确点名调用 Optiland 或 Zemax：

```powershell
# 同时打印 optiforge-optiland 与 optiforge-zemax 并排无头配置：
python -B connect_agent.py --mode headless --engine both `
  --python-optiland "D:\optiland\.venv\Scripts\python.exe" `
  --python-zemax "D:\optiforge\.venv\Scripts\python.exe"

# 或生成自动桥接配置（桌面端开哪个引擎就自动同步到哪个引擎）：
python -B connect_agent.py --mode bridge --engine optiland
```

`mcpServers` 配置示例（`claude_desktop_config.json` / `.cursor/mcp.json` / `.mcp.json`）：

```json
{
  "mcpServers": {
    "optiforge-optiland": {
      "command": "<OPTILAND_PYTHON_PATH>",
      "args": ["-B", "<REPO_PATH>/server.py", "--engine", "optiland"],
      "env": { "OPTIFORGE_ENGINE": "optiland" }
    },
    "optiforge-zemax": {
      "command": "<ZEMAX_PYTHON_PATH>",
      "args": ["-B", "<REPO_PATH>/server.py", "--engine", "zemax"],
      "env": { "OPTIFORGE_ENGINE": "zemax" }
    }
  }
}
```

### 3. 四重运行时身份区分

1. **桌面窗口标题与顶部徽章**：绿色 **`OPTILAND`**（`OptiForge Studio · Optiland`）、蓝色 **`ZEMAX`**（`OptiForge Studio · Zemax`）、琥珀色 **`SIM`**（演示模式）。
2. **像质分析卡片来源徽章**：每次运行分析都会在规格卡片与导出的 Markdown 报告中明确标注 `OPTILAND` / `ZEMAX` / `SIM`。
3. **MCP 工具返回值**：调用 `zemax_system_info()` 会显式返回 `"engine": "optiland"` 或 `"engine": "zemax"`。
4. **工作台健康接口与内置 Agent 上下文**：`GET /api/health` 返回 `"engine"` 字段，桌面端内置 Agent 对话前缀会自动声明当前所使用的计算引擎。

---

## 实战展示一：内置 Optiland 引擎零 Zemax 桌面闭环（真实端到端实测）

通过 `start-desktop-optiland.bat` 启动 **OptiForge Studio · Optiland**，由桌面内置 `Antigravity` 多智能体独立完成经典 **50 mm F/4.5 Cooke Triplet（库克三片物镜）** 闭环设计（全过程 **0 个 `OpticStudio.exe` 进程**）：

- **全自动五步闭环与优化**：经历需求审查、方案登记与 Step 4 人工门禁确认（累计 `27 + 135` 次工具调用），DLS 优化收敛至 **`EFL = 49.999 mm`**、**`BFL = 46.547 mm`**、**`TOTR = 66.777 mm`**，全视场 **`min MTF @ 30 lp/mm = 0.6467`（F1 0.8676 / F2 0.8009 / F3 0.6467）**。
- **跨软件开放交付物**：同步输出标准 `.zmx` 与 `.json` 处方、4 张纯净 **GB/T 13323** 矢量工程图（`drawing_assembly.dxf` + 3 片单镜零件图 + PNG/MD 规格书）及带光线的 **STEP AP214** 三维实体装配体。

<table>
<tr>
<td width="50%"><img src="assets/showcase/optiland-cooke-2d-light.png" alt="OptiForge Studio Optiland 桌面端 2D 库克三片物镜光路与 LDE 处方表"></td>
<td width="50%"><img src="assets/showcase/optiland-cooke-analysis.png" alt="OptiForge Studio Optiland 桌面端像质总览与 OPTILAND 徽章"></td>
</tr>
<tr>
<td><b>桌面端 · 顶部绿色 <code>OPTILAND</code> 徽章 + 2D 库克三片实测光路</b><br>无需启动 OpticStudio，直接在纯 Python 环境下实时追迹三视场 F-d-C 光线、展示单元件近轴焦点（<code>L1 Biconvex f +36.4 mm</code>）、DFM 检查与 8 面 LDE 处方表。</td>
<td><b>像质总览 · 双重 <code>OPTILAND</code> 来源标记</b><br>展示各视场波前 RMS、估算 Strehl、30 lp/mm MTF 及点列图诊断半径，严格区分门禁指标与诊断信息。</td>
</tr>
</table>

---

## 实战展示二：5E/5G 全分离纯球面同轴光机总成

以典型 **5 片 5 组（5E/5G）全分离纯球面同轴物镜**（`EFL 45 mm`、`F/2.25`、`2ω 10.97°`、`F-d-C` 可见光波段 `486.1–656.3 nm`）与全封闭落入式光机结构为例，展示 OptiForge 的公差与光机交付闭环：

- **纯球面光学架构**：全部采用 CDGM 优选工业玻璃（`H-FK61`、`H-ZF4A`、`H-ZLAF50D`、`H-ZF4A`、`H-LAK53A`）匹配外部瞳面共轭。
- **公差驱动全封闭结构**：无侧孔 `6061-T6` 铝镜筒、防铝咬死前端单 `H62` 发黑黄铜压圈、一体后止口基准肩、凸面切向锥座与 `-10°C` Bayar 低温径向间隙校核——使 200 次 `SO(3)` 蒙特卡洛良率（`MTF@30 ≥ 0.60`）稳定达到 **99.0%**。
- **跨引擎三维校准**：`SolidWorks 2025` 与 `Blender 5.2.2 LTS` 共同校核 **11 个全封闭实体**、**20 个解析球面**（AP214 STEP），实现 **0/55 对干涉**。

> **知识产权与图纸保护声明**：为保护工程设计资产，本公开仓库**不包含**完整光学处方、加工公差明细表、源文件（`.zmx`/`.step`/`.dxf`）及整张工程图纸，界面中仅展示过滤敏感图层后的局部轮廓预览与总体指标摘要。

<p align="center">
  <img src="assets/showcase/optiforge-studio-poster.png" alt="OptiForge Studio v3.0 — 双引擎可视化工作台与光机闭环海报" width="100%">
</p>

<table>
<tr>
<td width="50%"><img src="assets/showcase/studio-2d-light.png" alt="OptiForge Studio 浅色 2D 光路与机械包络"></td>
<td width="50%"><img src="assets/showcase/studio-3d-dark.png" alt="OptiForge Studio 深色 3D 剖切与多智能体面板"></td>
</tr>
<tr>
<td><b>Porcelain 浅色 · 2D 实时光路与机械包络</b><br>按真实比例绘制多视场光线轨迹、<code>CA+3</code> 机械外径虚拟包络框与逐面 DFM 健康度检查，保持界面冷静克制、零视觉噪点。</td>
<td><b>Obsidian 深色 · 3D 3/4 剖切与多智能体 ACP 抽屉</b><br>内置三维玻璃实体/3/4 剖切视角，右侧支持一键切换 <code>Antigravity / Codex / Claude</code>，并直接调节模型与推理<b>强度（Low–XHigh）</b>。</td>
</tr>
<tr>
<td width="50%"><img src="assets/showcase/studio-analysis-overview.png" alt="OptiForge Studio 像质总览与 PASS/WARN/FAIL 门禁"></td>
<td width="50%"><img src="assets/showcase/studio-analysis-glass-paraxial.png" alt="OptiForge Studio 阿贝玻璃图与元件光焦度分解"></td>
</tr>
<tr>
<td><b>像质总览与分级门禁判定</b><br>一键聚合 MTF、OPD 波前误差、点列图、光线像差与场曲畸变，严格区分<i>验收门禁指标</i>与<i>诊断参考信息</i>。</td>
<td><b>CDGM 阿贝玻璃图与光焦度分解</b><br>交互式 <code>nd</code>–<code>Vd</code> 玻璃散点图直观呈现五片选型分布、Petzval 和 <code>Σ(φ/n)</code> 及单元件焦距/光焦度分配。</td>
</tr>
<tr>
<td width="50%"><img src="assets/showcase/studio-deliverables-dxf-partial.png" alt="OptiForge Studio DXF 蓝图局部图层预览"></td>
<td width="50%"><img src="assets/showcase/studio-deliverables-step.png" alt="OptiForge Studio STEP AP214 三维 B-Rep 着色实体剖切预览"></td>
</tr>
<tr>
<td><b>交互式 DXF 蓝图查看器（隐藏敏感图层局部预览）</b><br>手动隐藏 <code>0_FRAME</code>、<code>1_TABLE</code>、<code>5_DIMENSION</code> 与 <code>6_TEXT</code> 后，仅保留高精度 <code>2_CONTOUR</code> 轮廓、<code>4_HATCH</code> 剖面线与 <code>3_AXIS</code> 光轴，直观审阅装配关系而不泄露尺寸明细。</td>
<td><b>STEP AP214 三维着色实体查看器</b><br>解析几何曲面直面片化全部 191 个圆柱、圆锥、球面与环形平面（<b>10,024</b> 个着色三角面 + <b>386</b> 条空间边线），内置深度缓冲消隐、<b>实体剖切 / 完整实体 / 线框</b>三模切换、SolidWorks 零件原色与一键显隐镜筒。</td>
</tr>
</table>

<p align="center">
  <img src="assets/showcase/optomech-3d-cutaway-exploded.png" alt="5E/5G 270 度全封闭镜筒剖视与单向落入式爆炸装配三维验证" width="100%">
  <br><sub><b>跨引擎光机三维闭环验证</b>：Blender 5.2.2 LTS 270° 阶梯剖视与单向落入式 11 实体爆炸图，经 SolidWorks 2025 B-Rep 校准（0/55 干涉、20 解析球面、99.0% 蒙特卡洛良率；完整尺寸与图纸未公开）。</sub>
</p>

---

## 核心工程底座

1. **强制执行五步闭环光学设计 SOP（人工决策门禁）**
   - **Step 0 需求完备性审查**：`zemax_audit_requirements` 严禁在参数缺失时盲目猜测，自动追问关键规格并附带行业推荐默认值。
   - **Step 1 初始结构检索**：先对标成熟专利与经典文献架构，拒绝凭空编造曲率。
   - **Step 2 一阶推演与边界约束**：分配光焦度与赛德尔平衡，严格控制内部空气间隔（`MXCA ≤ 12 mm`）。
   - **Step 3 &amp; 4 方案登记与用户确认门禁**：所有建模与优化工具（`zemax_apply_prescription`、`zemax_run_optimization` 等）在用户显式确认方案前全部锁定（`PROPOSAL_NOT_CONFIRMED`）。
2. **把可制造性（DFM）写进软件前门禁**
   - 在写入任何表面前调用 `OpticalRuleCheck` 整表预检：按真实净口径评估边缘厚度（`ET`）、Karow 钟罩自动定心因子、样板检验陡度比（`|R| ≥ 0.7 × D`）、禁止超半球与近平面、入射角钝化（`RAID`）、折叠镜 `CB(θ)→MIRROR→CB(-θ)` 自动反转厚度及光阑前偏折强制开启 Real Ray Aiming。
3. **稳健优化防呆与多镜组解耦协议**
   - 优化前自动做光线可行性预检（拦截全反射与漏面），停滞时提前收敛退出（`ΔMF/MF < 0.5%`）；复杂中继系统强制执行光瞳共轭、双远心、无限远准直及全光束包络四大契约。
4. **单标准纯净图纸与跨软件兼容导出**
   - `zemax_export_optical_drawing` 严格隔离单一标准输出 **GB/T 13323 / 14689** 或 **ISO 10110** 可编辑 `.dxf` 与预览，内建碰撞与文字重叠双重零容忍审计。
   - `zemax_save_file`、`zemax_export_cad`、`zemax_export_prescription_for_cad` 与 `zemax_export_solidworks_assembly` 输出开放 `.zmx`/`.json` 与 AP214 分色实体总成，可在 OpticStudio、Optiland、SolidWorks 或 FreeCAD 中直接打开复核。

<details>
<summary><b>工具总览（70 个 MCP 工具 · 14 项资源 · 3 套工作流 Prompt · 7 大工程模块）</b></summary>

| 模块分类 | 数量 | 核心工具清单 |
| :--- | :---: | :--- |
| **工作台与工程协作流** | 15 | `optiforge_workbench_view`、`optiforge_workbench_status`、`optiforge_workbench_desktop_diagnostics`、`optiforge_workbench_events`、`optiforge_workbench_wait_for_task`、`optiforge_workbench_navigate`、`zemax_get_workbench_snapshot`、`zemax_design_workflow`、`zemax_claim_design_task`、`zemax_list_design_tasks`、`zemax_update_design_task`、`zemax_register_design_proposal`、`zemax_confirm_design_proposal`、`zemax_audit_requirements`、`zemax_system_info` |
| **工程项目与模型管理** | 8 | `zemax_new_file`、`zemax_load_file`、`zemax_save_file`、`zemax_load_template`、`zemax_get_system_data`、`zemax_set_project`、`zemax_get_project`、`zemax_list_projects` |
| **光学设置与原子处方写入** | 16 | `zemax_apply_prescription`、`zemax_set_aperture`、`zemax_set_fields`、`zemax_set_wavelengths`、`zemax_set_ray_aiming`、`zemax_surface_operations`、`zemax_insert_surface`、`zemax_delete_surface`、`zemax_set_solve`、`zemax_set_surface_type`、`zemax_set_surface_params`、`zemax_add_fold_mirror`、`zemax_add_scan_mirror`、`zemax_mce_setup`、`zemax_mce_set_operand`、`zemax_mce_get` |
| **评价函数与全局优化** | 6 | `zemax_setup_merit_function`、`zemax_add_operand`、`zemax_add_operands`、`zemax_quick_focus`、`zemax_run_optimization`、`zemax_run_hammer` |
| **像质分析与特种光学审计** | 14 | `zemax_run_analysis_suite`、`zemax_run_spot_diagram`、`zemax_run_fft_mtf`、`zemax_run_ray_fan`、`zemax_run_wavefront_map`、`zemax_run_field_curvature_distortion`、`zemax_run_huygens_psf`、`zemax_export_spot_diagram_plot`、`zemax_get_envelope`、`zemax_setup_tissue_stack`、`zemax_confocal_response`、`zemax_fiber_coupling`、`zemax_scan_pupil_check`、`zemax_audit_retroreflection` |
| **规则校验、手册与公差** | 3 | `zemax_validate_design_rules`、`zemax_lookup_manual`、`zemax_run_tolerance_analysis` |
| **光机结构、图纸与 CAD** | 8 | `zemax_generate_barrel_assembly`、`zemax_compute_optomech_spacing`、`zemax_generate_mount_interface`、`zemax_generate_folded_drawing`、`zemax_export_optical_drawing`、`zemax_export_cad`、`zemax_export_prescription_for_cad`、`zemax_export_solidworks_assembly` |

</details>

---

<a name="快速开始"></a>
## 快速开始

### 运行环境要求

- **操作系统**：Windows 10 / 11 x64
- **Python**：3.10+（`pip install -r requirements.txt`）
- **内置 Optiland 引擎** *(零 Zemax 依赖)*：在 Optiland 运行环境中安装 `optiland`（支持 PyTorch 自动微分、DLS 优化、TMM 鬼像与 `.agf` 玻璃库）
- **Zemax OpticStudio** *(可选，仅使用原生 ZOS-API 引擎时需要)*：Ansys Zemax OpticStudio 2021+ 且具备 ZOS-API 授权（Premium / Professional / Enterprise）
- **Node.js 20.19+** *(仅从源码编译桌面端前端时必需)*

```powershell
git clone https://github.com/zhaopeizhao41-ops/optiforge.git
cd optiforge
pip install -r requirements.txt
```

### 方式一：启动 OptiForge Studio（可视化桌面端 + 内置多智能体）

```powershell
cd frontend; npm ci; npm run build; cd ..
.\start-desktop-optiland.bat # 内置 Optiland 独立计算引擎（无需安装 Zemax）
.\start-desktop.bat          # 原生 Zemax ZOS-API 引擎 + 内置多 Agent 抽屉
.\start-desktop-demo.bat     # 零 Zemax 隔离体验模式（离线体验全部交互界面）
```

或使用 PowerShell 脚本显式指定引擎：

```powershell
.\start-desktop.ps1 -Engine optiland -SkipBuild   # Optiland 独立计算引擎桌面模式
.\start-desktop.ps1 -SkipBuild                    # 连接本地 Zemax OpticStudio 启动完整桌面端
.\start-desktop.ps1 -Demo -SkipBuild              # 离线演示模式
```

### 方式二：接入 OptiForge MCP（纯无头双引擎或双端同步）

一键生成适用于 **Claude Code、Claude Desktop、Cursor、VS Code、Codex CLI、Gemini CLI** 的配置片段：

```powershell
python -B connect_agent.py --mode headless --engine both --check
```

- **双引擎无头并排注册**：同时输出 `optiforge-optiland`（`server.py --engine optiland`）与 `optiforge-zemax`（`server.py --engine zemax`）两个服务，点名切换互不干扰。
- **桌面实时联动桥接**：使用 `python -B connect_agent.py --mode bridge`，由 `mcp_bridge.py` 自动侦测并转发至当前打开的桌面工作台（无论桌面运行的是 Optiland 还是 Zemax）。

### 方式三：一键分包打包干净的公开版（Studio / MCP 双形态）

仓库自带白名单清理打包脚本，严格遵循公共库发布红线（自动剔除 `output/`、本地 `.mcp.json`、`.venv`、缓存及隐私文件）：

```powershell
.\scripts\stage-release.ps1 -Edition all
```

脚本将在仓库外的 `%TEMP%\optiforge-releases\` 下生成干净的 `optiforge-studio` 与 `optiforge-mcp` 两个发行目录并自动完成纯净度审计。

---

## 目录结构

```text
server.py                   70 工具 FastMCP 服务入口（支持 --engine optiland|zemax）
mcp_bridge.py               外部 Agent 到桌面工作台的实时引擎转发桥接（自动识别当前引擎）
connect_agent.py            为 6 类主流 MCP 客户端生成单引擎/双引擎/桥接配置
workbench_v2.py             OptiForge Studio ASGI + WebSocket 服务入口（--engine optiland|zemax）
workbench_v2/               多智能体 ACP/HTTP 桥接、DXF/STEP 解析引擎、DFM 体检与交付物接口
frontend/                   React 19 + Vite + ECharts + Tailwind 工作台前端（含双引擎状态徽章）
desktop/                    Electron 桌面壳与自定义 Porcelain 品牌图标（按引擎区分标题与文件过滤器）
core/engines/               内置 Optiland 独立物理引擎、AGF 玻璃库、TMM 鬼像与开放 .zmx 读写
core/                       ZOS-API 会话池、状态机、质量门禁与光线追迹适配层
domain/                     经典初始模板、Karow/DFM 制造规则、操作数知识库与专家手册
tools/                      70 个光学、公差、图纸、CAD 与 SolidWorks MCP 工具实现
scripts/                    双形态纯净发行版分包脚本 (stage-release.ps1)
assets/                     品牌图标、极简横幅与展示素材（Optiland 实拍 + 5E/5G）
```

---

## 联系与交流

- **邮箱**：[zhaopeizhao41@gmail.com](mailto:zhaopeizhao41@gmail.com)
- **问题反馈**：[GitHub Issues](https://github.com/zhaopeizhao41-ops/optiforge/issues)
- **微信** *（光学工程交流、MCP 工具集成与开源协作）*：

<p>
  <img src="assets/wechat-qr.jpg" alt="微信二维码 — 哼咕噜（OptiForge）" width="175">
</p>

---

## 开源协议

基于 [MIT License](LICENSE) 开源发布。
