<div align="center">

<img src="assets/banner.svg" alt="OptiForge 光匠 — 光学工程工作台与 MCP 平台" width="100%">

**基于 Ansys Zemax ZOS-API 的 AI 原生光学工程工作台与 70 工具 MCP 平台：从一句设计需求，到衍射极限光学系统、公差预算、三维装配与工程图纸闭环。**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](https://www.python.org/)
[![Studio](https://img.shields.io/badge/Studio-Electron%20%2B%20React%2019-149ECA.svg?logo=react&logoColor=white)](frontend/)
[![OpticStudio](https://img.shields.io/badge/OpticStudio-ZOS--API-C8102E.svg)](https://www.ansys.com/products/optics/ansys-zemax-opticstudio)
[![MCP](https://img.shields.io/badge/MCP-70%20Tools-2F6396.svg)](https://modelcontextprotocol.io/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6.svg?logo=windows&logoColor=white)](#快速开始)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[English](README.md) · **简体中文**

<br>

<a href="assets/showcase/optiforge-studio-tour.mp4">
  <img src="assets/showcase/optiforge-studio-tour.gif" alt="OptiForge Studio v2 与双形态光学工程平台动效演示" width="100%">
</a>

<sub>16 秒 60 FPS 动效演示（点击查看 MP4 高清视频）。下文工作台内的 2D/3D 光线追迹与像质预览由仓库隔离的离线模拟引擎生成（<code>SIM</code>，不启动 Zemax）；SolidWorks 2025 / Blender 5.2.2 三维光机渲染与 <code>SO(3)</code> 蒙特卡洛良率来自实测工程闭环数据。</sub>

</div>

---

## 双形态发布：一个内核，两种使用方式

OptiForge 基于同一套光学工程内核与规范引擎，支持以**两种互补发行形态**使用与分发，也可同时运行并实时同步状态：

| 发布形态 | 适用人群 | 界面与智能体集成方式 | 启动与打包入口 |
| :--- | :--- | :--- | :--- |
| **1. OptiForge Studio** *(可视化桌面客户端 + 多智能体面板)* | 光学工程师与结构工程师：需要直观查看 2D/3D 光路剖视、阿贝玻璃图、DXF/STEP 预览并直接操控各类 Agent | **Electron + React 19** 桌面工作台，内置 **ACP 与 HTTP 多智能体对话抽屉**（支持 `Antigravity`、`Codex CLI`、`Claude Code`、`Gemini CLI` 及 OpenAI 兼容接口），支持模型切换与推理**强度（Effort）**调节 | `start-desktop.bat`<br>`start-desktop-demo.bat`<br>`scripts/stage-release.ps1 -Edition studio` |
| **2. OptiForge MCP** *(纯无头 MCP 服务)* | 习惯在编程 IDE 或终端中直接让 AI Agent 自动执行全流程设计的用户 | 轻量级零界面 **Model Context Protocol** 服务端，将 **70 个光学/公差/图纸/CAD 工具**、14 项资源与 3 套流程 Prompt 暴露给任意 MCP 客户端 | `server.py`<br>`connect_agent.py`<br>`scripts/stage-release.ps1 -Edition mcp` |
| **混合双端协同** *(实时同源引擎)* | 一边用外部 IDE Agent 编码/排错，一边在桌面工作台实时看光路收敛与三维剖面 | 通过 `connect_agent.py` 生成的 `mcp_bridge.py` 配置接入运行中的 Studio 后端（`OPTIFORGE_SERVICE_URL`），两侧共享同一引擎状态与审批门禁 | `start-desktop.ps1` + `connect_agent.py` |

---

## 可视化案例展示：5E/5G 全分离纯球面同轴光机总成

以典型 **5 片 5 组（5E/5G）全分离纯球面同轴物镜**（`EFL 45 mm`、`F/2.25`、`2ω 10.97°`、`F-d-C` 可见光波段 `486.1–656.3 nm`）与全封闭落入式光机结构为例，展示 OptiForge v2 的多阶段可视化闭环：

- **纯球面光学架构**：全部采用 CDGM 优选工业玻璃（`H-FK61`、`H-ZF4A`、`H-ZLAF50D`、`H-ZF4A`、`H-LAK53A`）匹配外部瞳面共轭。
- **公差驱动全封闭结构**：无侧孔 `6061-T6` 铝镜筒、防铝咬死前端单 `H62` 发黑黄铜压圈、一体后止口基准肩、凸面切向锥座与 `-10°C` Bayar 低温径向间隙校核——使 200 次 `SO(3)` 蒙特卡洛良率（`MTF@30 ≥ 0.60`）稳定达到 **99.0%**。
- **跨引擎三维校准**：`SolidWorks 2025` 与 `Blender 5.2.2 LTS` 共同校核 **11 个全封闭实体**、**20 个解析球面**（AP214 STEP），实现 **0/55 对干涉**。

> **知识产权与图纸保护声明**：为保护工程设计资产，本公开仓库**不包含**完整光学处方、加工公差明细表、源文件（`.zmx`/`.step`/`.dxf`）及整张工程图纸，界面中仅展示过滤敏感图层后的局部轮廓预览与总体指标摘要。

<p align="center">
  <img src="assets/showcase/optiforge-studio-poster.png" alt="OptiForge Studio v2 — 5E/5G 三维 B-Rep 着色实体剖切、F-d-C 光追与局部图纸海报" width="100%">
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
4. **单标准纯净图纸与 SolidWorks 联动**
   - `zemax_export_optical_drawing` 严格隔离单一标准输出 **GB/T 13323 / 14689** 或 **ISO 10110** 可编辑 `.dxf` 与预览，内建碰撞与文字重叠双重零容忍审计。
   - `zemax_export_cad`、`zemax_export_prescription_for_cad` 与 `zemax_export_solidworks_assembly` 直接导出 AP214 分色实体总成。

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
- **Zemax OpticStudio** *(实机仿真模式必需)*：Ansys Zemax OpticStudio 2021+ 且具备 ZOS-API 授权（Premium / Professional / Enterprise）
- **Node.js 20.19+** *(仅从源码编译桌面端前端时必需)*

```powershell
git clone https://github.com/zhaopeizhao41-ops/optiforge.git
cd optiforge
pip install -r requirements.txt
```

### 方式一：启动 OptiForge Studio（可视化桌面端 + 内置多智能体）

```powershell
cd frontend; npm ci; npm run build; cd ..
.\start-desktop.bat          # 正式模式（对接原生 Zemax + 内置多 Agent 抽屉）
.\start-desktop-optiland.bat # 独立计算模式（Optiland 物理引擎，脱离 Zemax 完成全流程计算与出图）
.\start-desktop-demo.bat     # 零 Zemax 隔离体验模式（离线体验全部交互界面）
```

或使用 PowerShell 脚本传参启动：

```powershell
.\start-desktop.ps1 -Demo -SkipBuild               # 离线演示模式
.\start-desktop.ps1 -Engine optiland -SkipBuild    # Optiland 独立计算引擎桌面模式
.\start-desktop.ps1                                # 连接本地 Zemax OpticStudio 启动完整桌面端
```

### 方式二：接入 OptiForge MCP（纯无头或双端同步）

一键生成适用于 **Claude Code、Claude Desktop、Cursor、VS Code、Codex CLI、Gemini CLI** 的配置片段：

```powershell
python -B connect_agent.py --check
```

- **已打开桌面工作台时**：`connect_agent.py` 会通过 `mcp_bridge.py` 把外部 Agent 请求实时转发到工作台同一引擎，实现人机双端同步。
- **纯无头命令行 / IDE 模式**：直接在 MCP 客户端配置 `server.py` 即可独立运行（无需启动任何界面）：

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

### 方式三：一键分包打包干净的公开版（Studio / MCP 双形态）

仓库自带白名单清理打包脚本，严格遵循公共库发布红线（自动剔除 `output/`、本地 `.mcp.json`、`.venv`、缓存及隐私文件）：

```powershell
.\scripts\stage-release.ps1 -Edition all
```

脚本将在仓库外的 `%TEMP%\optiforge-releases\` 下生成干净的 `optiforge-studio` 与 `optiforge-mcp` 两个发行目录并自动完成纯净度审计。

---

## 目录结构

```text
server.py              70 工具 FastMCP 服务入口、14 项资源与 3 套工程 Prompt
mcp_bridge.py          外部 Agent 到桌面工作台的实时引擎转发桥接
connect_agent.py       为 6 类主流 MCP 客户端自动生成接入配置
workbench_v2.py        OptiForge Studio v2 ASGI + WebSocket 服务入口
workbench_v2/          多智能体 ACP/HTTP 桥接、DXF/STEP 解析引擎、DFM 体检与交付物接口
frontend/              React 19 + Vite + ECharts + Tailwind 工作台前端
desktop/               Electron 桌面壳与自定义 Porcelain 品牌图标
core/                  ZOS-API 会话池、状态机、质量门禁与光线追迹适配层
domain/                经典初始模板、Karow/DFM 制造规则、操作数知识库与专家手册
tools/                 70 个光学、公差、图纸、CAD 与 SolidWorks MCP 工具实现
scripts/               双形态纯净发行版分包脚本 (stage-release.ps1)
assets/                新版品牌图标、极简横幅与脱敏 5E/5G 可视化展示素材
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
