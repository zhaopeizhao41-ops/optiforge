# OptiForge · 光学设计工程行为规范 (Workspace Operating Guidelines)

> 本文件（`AGENTS.md`）是本仓库**唯一**的智能体行为规范来源，任何 MCP 客户端（Claude、Gemini、Antigravity、Codex、Cursor 等）都以此为准。

## 软件开发准确性与权限

- 外部事实必须联网读原文，记录来源、时间和版本；数值计算必须执行代码，保留输入、单位、脚本和输出，关键结果独立核验。
- 所有智能体（不限模型与 Agent 应用）均可在遵守本规范前提下直接规划、实现、测试、复审，并执行本地 Git 提交（commit）、合并（merge）及用户授权范围内的云端推送（push）；推送云端公开库时须从干净克隆仅同步代码与文档，严禁包含 output/ 或任何私人/内部数据。
- 先读本规范和当前任务，核对基线、改动范围与验收条件。不擅改规则/验收标准，不覆盖已有工作。
- 交付差异及真实日志；未运行不得记通过。证据绑定候选版本，区分软件、模拟、浏览器、MCP和原生验证；代码变化使相关验收失效。
- 密钥和内部证据不上传。计划只留当前任务。软件测试不授权光学仿真，仍遵守下述门禁。

## ⚠️ 强制执行五步闭环光学设计工作流 (Mandatory 5-Stage Protocol)

在当前工程中，当用户提出任何光学系统设计、镜头建模、像差优化或结构改进任务时，智能体**必须强制执行**以下五步流程，严禁跳过：

---

### Step 0: 需求完备性审查与交互追问 (Specification Completeness Audit & Requirements Refinement)
- **核心原则**：当用户提出初始需求时，往往缺少关键参数（如只说“设计一个50mm镜头”而未指定光圈、像面大小、像元尺寸、工作谱段、后截距或机械包络）。**严禁在参数模糊或缺失的情况下自行凭空盲目假设参数启动设计**！
- **强制调用审查工具**：必须首先调用 `zemax_audit_requirements`（传入当前识别到的参数或用户原始描述），核对光学系统关键参数完整度。
- **主动追问与行业默认值**：
  - 若审查结果判定为 `NEEDS_CLARIFICATION`，智能体**必须立即停下来向用户提出针对性追问**；
  - 提问必须清晰专业，并**显式附带行业经典推荐默认值 (Recommended Defaults)**（例如：F/# 默认 2.8；传感器默认 2/3" 靶面对角线 11mm；像元默认 3.45μm；工作谱段默认可见光 400-700nm）；
  - 告知用户：“若您对某项参数没有特殊限定，可回复'按推荐默认值'，我们将采用行业基准值启动设计”；
  - 与用户多轮确认，直至核心规格指标形成闭环后，方可进入 Step 1。

---

### Step 1: 联网检索成熟初始结构 (Web Search Initial Structure)
- **禁止盲目设计**：光学设计高度依赖优质初始架构，严禁随意凭空捏造曲率或盲设参数。
- **强制联网检索**：必须使用网络搜索工具（检索 USPTO、Google Patents、知网/万方、光学手册如 Smith *Modern Lens Design*, Kingslake *Lens Design Fundamentals*, Fischer *Optical System Design* 等）。
- **对齐指标**：寻找在焦距 (EFL)、F 数或数值孔径 (NA)、视场角 (FOV) 及工作波长上最为接近的经典成熟专利或文献初始结构（如 Cooke Triplet, Double Gauss, Petzval, 远摄/反远摄, 显微物镜, 扫描平场透镜等）。

---

### Step 2: 深度光学推演与专家工程规则 (Deep Optical Thinking & Engineering Principles)
- **一阶高斯光学计算**：
  - 计算入瞳直径 $EPD = EFL / F\#$
  - 拉格朗日不变量 $H = n \cdot u \cdot y$
  - 透镜组光焦度分配 $\Phi = \sum \phi_i$
- **初级与高级像差平衡分析**：
  - 球差与彗差平衡：利用带区负球差平衡边缘正球差（$W_{040} = -W_{060}$，边缘双零点平衡）；
  - 场曲与像散平衡：当 Petzval 和无法拉平时，合理引入像散分离子午/弧矢像面，使最小弥散斑落在平直传感器上。
- **工业首选玻璃与二级光谱消除**：
  - 优先从 CDGM / Schott 常用优选目录中选型（H-K9L/N-BK7, H-ZF4A/N-SF11, H-LaK53A/N-LAK9, H-ZLaF50D/N-LAF21, H-FK61/N-PK52A）；
  - 严禁在裸露外表面使用耐酸耐候性差的软玻璃；
  - 复消色差（APO）反常相对部分色散玻璃（如 H-FK61, CaF2）**必须置于轴上边缘光线高度 $y$ 最大的正透镜上**，以最大化校正力臂。
- **严格内部空气间隔与紧凑装配预算**：
  - **严禁优化器逃逸**：内部镜片间空气间隔中心厚度必须严格限制在 $t_{\text{air}} \le 12.0\,\text{mm}$（极限 $\le 15.0\,\text{mm}$），杜绝优化器通过拉大空气间隙偷懒消除 Petzval 场曲；
  - 纯镜组叠层总长 $L_{\text{barrel}} = \sum(t_g + t_a) \le 0.35 \sim 0.6 \times EFL$；镜筒深径比 $L/D \le 2.5$；
  - 空气中心间隔 $MNCA \ge 0.5\,\text{mm}$，边缘净空间隔 $MNEA \ge 0.8\,\text{mm}$（预留隔圈 Flat Land 支撑面）。
- **可制造性 (DFM) 与公差低敏感设计**：
  - 玻璃中心厚度 $CT \ge 1.0\,\text{mm}$（且 $CT / D \ge 0.08$）；
  - 玻璃边缘厚度 $ET \ge 1.2 \sim 1.5\,\text{mm}$（严格杜绝刀口 Edge Knife 与崩边）；
  - 球面检验样板拟合陡度比 $|R| \ge 1.2 \sim 1.5 \times \text{Semi-Diameter}$（杜绝超半球深凹面）；
  - 入射角钝化：单表面主光线与边缘光线最大入射角控制在 $\le 30^\circ \sim 45^\circ$ 以内（使用 `RAID` 监控），若偏折角过大必须拆分透镜（Element Splitting）。
- **非球面使用纪律**：
  - 位置：靠近光阑校正球差/彗差，远离光阑校正像散/畸变/场曲；
  - 阶数释放：仅允许释放圆锥常数 $k$、4阶项与6阶项，**严禁开放8阶以上项**，杜绝中频空间波纹振荡。
- **递进式四阶段优化路径**：
  - Stage 1: 冻结厚度，RMS Spot 搜索基础拓扑曲率；
  - Stage 2: 预埋硬边界（`MNCA`, `MXCA`, `MNEA`, `TTHI`, `MNEG`），释放厚度；
  - Stage 3: Spot 接近 $1.5\times$ 艾里斑时切换 RMS Wavefront，代换优选玻璃；
  - Stage 4: 边界权重加倍，Hammer 深度寻优与公差钝化。

- **批量建模与批量评价（回合数经济性红线）**：
  - **建面型表必须用 `zemax_apply_prescription` 一次写入**（Complete Surface Table in ONE Call）：把 Object→Image 全部面元（半径/厚度/材料/通光孔径/圆锥常数/Comment/面型/params）、视场、波长、光阑、孔径与光线瞄准在一次调用内写成闭环。**严禁**退回 `zemax_surface_operations` 逐面循环（每面 4 次回合）；后者仅用于对既有模型的单点微调。
  - **提案门禁仍然生效**：`zemax_apply_prescription` 属建模工具，未解禁前调用返回 `PROPOSAL_NOT_CONFIRMED`。
  - **门禁前置校验**：该工具在写入任何数据之前先用与 `zemax_validate_design_rules` 同一套规则（`OpticalRuleCheck`）整体预检，凡有 CRITICAL 级问题即**整体拒绝**并原样返回问题清单——什么都没写入，因此没有回滚、没有 recovery 文件；按清单修正后重新调用即可。WARNING 级可用 `allow_warnings=True` 放行。
  - **像质评价必须用 `zemax_run_analysis_suite` 一套跑完**：Round 内一次性给出 wavefront / spot / mtf / ray_fan / field_curvature 的 PASS-WARN-FAIL 判定表；仅当某一行 FAIL 且需要看细节时，才下钻到单点分析工具。
  - **判据纪律**：波前 RMS、Strehl、MTF 为**门禁行**；点列斑半径与艾里斑对比一律为 **INFO 行（诊断用，不作为验收依据）**，不得把 INFO 行读成 FAIL。MTF 行仅在传入 `mtf_min_at_30lp_mm` 时参与判定。
  - `zemax_run_spot_diagram` 的逐波长分解（`include_wavelength_detail`）**默认关闭**：它按波长数成倍追加完整 `Apply()` 周期，仅在需要定位“哪个波长拖累某视场”时才显式开启。

---

### Step 3: 输出《光学设计提案报告》并审阅 (Proposal Review)
- 将上述调研与推导整合成结构化《光学设计与仿真提案报告》，调用 `zemax_register_design_proposal` 登记，并以 Markdown 呈现给用户：
  1. **设计需求指标拆解表**（EFL, F/#, FOV, 谱段, TOTR, WD, 像元尺寸）
  2. **专利/文献初始结构来源与拓扑结构**（组数、片数、光阑 Stop 位置）
  3. **理论光焦度分配与像差平衡策略**
  4. **拟选用玻璃材料清单及选型依据**
  5. **紧凑度与光机装配边界预算**（最大单段空气隙、叠层厚度、镜筒深径比）
  6. **评价函数控制与分阶段优化路径**
  7. **公差敏感度与工艺风险预警**

---

### Step 4: 用户决策门禁 (User Confirmation Gate)
- **强制暂停**：呈报方案后，**必须停下来明确向用户询问**：
  > *"以上设计方案已根据文献检索与深度光学推演完成。请审阅该方案，是否同意以此方案启动 Zemax 仿真与自动优化？"*
- **严禁擅自调用**：在用户明确输入“同意”、“确认”、“开始仿真”或类似确认指令之前，**严禁私自调用** `zemax_new_file`, `zemax_load_template`, `zemax_surface_operations`, `zemax_apply_prescription`, `zemax_run_analysis_suite`, `zemax_setup_merit_function`, `zemax_run_optimization`, `zemax_run_hammer`。
- **用户确认后的放行动作（必需）**：Step 3 登记提案时门禁默认关闭（`user_confirmed_to_simulate=False`）。收到用户明确确认后，**必须调用** `zemax_confirm_design_proposal(user_confirmed_to_simulate=True)` 解除门禁，然后才能开始建模；**无需**重新登记提案。若跳过这一步，所有建模工具都会返回 `PROPOSAL_NOT_CONFIRMED`，流程会卡死在这一步。
- 若用户提出修改意见，返回 Step 2 调整方案，并重新调用 `zemax_register_design_proposal` 登记（登记会重新关闭门禁）。
- 注意：`zemax_load_file` 载入既有模型**不会**自动授权仿真；载入后仍需按上述流程确认。

---

## 🧩 复杂结构与多镜组/模块化设计强制工作流规范 (Mandatory Multi-Group & Modular Protocol)

当设计任务涉及多镜组、中继系统（如激光扫描显微镜：振镜 + 扫描镜 + 筒镜 + 物镜，内窥镜中继系统，投影光机等）时，智能体**必须严格执行模块化解耦工作流，严禁进行“跨模块一锅端盲目优化”**：

### 1. 四大接口解耦契约 (The 4 Interface Decoupling Contracts)
- **契约一：光瞳共轭契约 (Pupil Conjugation Contract)**：
  - 振镜偏转中心（Galvo Pivot / 系统光阑）必须与显微物镜后焦面（BFP / 入瞳）**严格光学共轭**；
  - 必须通过光瞳放大率 $M_{\text{pupil}} = \frac{f_{\text{tube}}}{f_{\text{scan}}} = \frac{D_{\text{BFP}}}{D_{\text{galvo}}}$ 精准匹配口径，确保物镜后焦面达到 100% 满瞳照明（Overfill 1.0~1.1x）；
  - 严禁光瞳轴向脱节，彻底杜绝光瞳走位（Pupil Walking）引发的边缘视场剧烈渐晕与荧光衰减。
- **契约二：中间像面与双远心契约 (Intermediate Image & Double Telecentricity Contract)**：
  - **扫描透镜必须像方远心**：全视场主光线在中间像面的入射倾角（CRA）必须 $\le 0.5^\circ$；
  - **筒镜必须物方远心**：筒镜以平行主光线接收中间像面的发散光束；
  - **中间像面自洽性**：中间像面必须是一个**独立的平场、低像差像面（RMS 波前像差 $\le 0.04\lambda$）**，严禁在中间像面遗留巨大场曲/像散并指望后组反向抵消！
- **契约三：无限远准直光束契约 (Infinity Space Contract)**：
  - 筒镜出射光束必须是**绝对平行准直光（倾角 $\theta \le 0.001^\circ$）**，杜绝汇聚/发散光破坏物镜固有的球差平衡。
- **契约四：全光束包络与通光孔径安全余量契约 (Beam Envelope & Clear Aperture Clearance Contract)**：
  - 在顶层高斯与近轴布局阶段，必须定量核算筒镜处全光束包络直径：$D_{\text{beam\_TL}} = 2 \cdot (f_{\text{scan}} \cdot \tan\theta_{\text{scan}} + \frac{D_{\text{obj\_pupil}}}{2}) = 2 \cdot f_{\text{scan}} \cdot \tan\theta_{\text{scan}} + D_{\text{obj\_pupil}}$；
  - 强制要求筒镜及各中继元件机械通光口径预留 $\ge 15\%$ 安全余量：$CA_{\text{TL\_mech}} \ge \frac{D_{\text{beam\_TL}}}{0.85}$；
  - 若采用工业标准 1 英寸（$\Phi 25.4\,\text{mm}$，镜框机械净通光 $CA_{\text{mech}} \le 21.5\,\text{mm}$）筒镜，针对 $\pm 8.4^\circ$ 扫描角与 $7.2\,\text{mm}$ 物镜光瞳，扫描透镜焦距必须严格控制在 $f_{\text{scan}} \le 35 \sim 37.5\,\text{mm}$，彻底杜绝光束边缘切光溢出；若 $f_{\text{scan}} \ge 40\,\text{mm}$，必须强制升级筒镜口径至 $\Phi 30\,\text{mm}$ 或 2 英寸（$\Phi 50.8\,\text{mm}$）；
  - **手持/便携总长压缩预算**：针对紧凑手持探头，杜绝长焦组合（$f_{\text{SL}} \ge 50\,\text{mm}, f_{\text{TL}} \ge 100\,\text{mm}$），优选短焦组合（$f_{\text{SL}} \approx 35 \sim 37.5\,\text{mm}, f_{\text{TL}} \approx 70 \sim 75\,\text{mm}$），将全系统总轨长严格控制在 $260 \sim 280\,\text{mm}$ 以内。

### 2. 标准化五阶段闭环工作流 (Standard 5-Stage Modular Workflow)
1. **Stage 1: 顶层高斯光学计算与拉格朗日不变量切分 (Paraxial Layout)**：
   - 严禁直接盲目插镜片！必须先计算物镜入瞳 $D_{\text{BFP}} = 2 \cdot f_{\text{obj}} \cdot NA$、振镜口径 $D_{\text{galvo}}$、中继放大比 $M_{\text{pupil}}$，以及独立焦距 $f_{\text{scan}}$ 与 $f_{\text{tube}}$。
2. **Stage 2: 像差预算按方和根 (RSS) 切分 (Aberration Budget Allocation)**：
   - 全系统衍射极限 $\sigma_{\text{total}} \le 0.070\lambda$ 分解为：物镜 $\le 0.045\lambda$、扫描镜 $\le 0.035\lambda$、筒镜 $\le 0.030\lambda$、装配对准 $\le 0.030\lambda$。
3. **Stage 3: 子模块独立离线自洽设计 (Offline Isolated Design)**：
   - 扫描透镜、筒镜、物镜必须在**各自独立的 `.zmx` 文件中单独优化设计**，在其各自边界契约内达到指标。
4. **Stage 4: 理想近轴透镜 (Paraxial Lens) 隔离替代测试法**：
   - 联调前必须进行近轴隔离验证：用理想近轴透镜替换其他镜组，测试待测单模块（如真实扫描镜 + 理想筒镜 + 理想物镜），100% 隔离像差来源，精准定位缺陷。
5. **Stage 5: 阶梯式四步联调释放法 (Progressive Staged Release)**：
   - 第 1 步：全系统所有透镜曲率与厚度 **100% 冻结（Fixed）**，写入操作数硬屏障；
   - 第 2 步：**仅释放模块间的机械空气间隙**，微调消除共轭位置匹配引起的初级离焦（$W_{020} \to 0$）；
   - 第 3 步：限制透镜曲率浮动在原值 $\pm 5\%$ 以内，阻尼微调平滑高级残差；
   - 第 4 步：切换 RMS Wavefront，锁定公差钝化态。

### 3. 跨模块像差防代偿红线与评价函数“铁幕硬屏障” (The Operand Barrier Matrix)
- **严禁跨模块“幽灵代偿”**：严禁后组拿负球差去抵消前组的正球差！这会导致离轴视场激发巨额三阶彗差，且使装配公差敏感度暴增数千倍。
- **评价函数必须预埋操作数硬屏障**：
  - `EFLA Surf_start Surf_end`：分别锁死扫描透镜和筒镜的独立有效焦距（Target = 标称值，Weight $\ge 100$）；
  - `REAA Surf_TL_Exit`：锁定筒镜出射边缘光线倾角为 $0.000^\circ$（Weight $\ge 1000$）；
  - `REAY Surf_Obj_Entrance`：锁定物镜入瞳光束半口径为 $D_{\text{BFP}}/2$（Weight $\ge 1000$）；
  - `RAID Surf_IIP`：锁定中间像面主光线入射角 $\le 0.5^\circ$（Weight $\ge 200$）；
  - `REAY Surf_BFP Field=Max Py=0`：锁定边缘视场主光线在物镜光瞳高度归零（消除光瞳走位，Weight $\ge 500$）；
  - **`MXCA`**：**强制单段空气间隙上限 $\le 8.0 \sim 12.0\,\text{mm}$（权重 500，红线）**，彻底扼杀优化器通过拉长轴向空气间隙偷懒消除场曲的逃逸企图；
  - **`MNEG`**：**强制玻璃边缘厚度 $ET \ge 1.2 \sim 1.5\,\text{mm}$（权重 500，红线）**，严禁刀口尖角与胶合面矢高崩穿（Sag Crossover）；
  - **`MNEA`**：**强制边缘空气净空 $\ge 0.8 \sim 1.0\,\text{mm}$（权重 200）**，预留机械隔圈支撑台阶。

### 4. DFM 面向制造与机械装配纪律 (DFM & Drop-in Assembly)
- **单镜筒深径比**：单段镜筒深径比严格控制在 $L/D \le 2.0 \sim 2.5 : 1$。总长超标时必须分段独立制造，采用精密定位止口法兰（配合间隙 $< 5\,\mu\text{m}$）螺栓对接。
- **边缘平直台阶 (Flat Land)**：透镜机械外径必须满足 $D_{\text{mech}} \ge \text{CA} + 2.0 \sim 3.0\,\text{mm}$，预留平直圆柱支撑面（宽度 $W \ge 0.8 \sim 1.5\,\text{mm}$）与 $0.3\text{mm}\times 45^\circ$ 倒角，**严禁曲面边缘与金属隔圈产生线接触**。
- **模数化外径与单向直通装配**：同一镜筒内透镜统一采用标准系列外径（如 $\Phi 16.0\text{mm}, \Phi 25.4\text{mm}, \Phi 30.0\text{mm}$），采用单向直通精密落入式装配（Drop-in Assembly），保证装配同轴度 $< 1.5\,\mu\text{m}$。

---

## 📏 行业行为规范红线（联网检索汇总）

> 完整版见 `domain/optical_expert_manual.md §11`。以下为不可违反的红线，已由代码门禁强制。

### A. 反射 / 折叠 / 光栅纪律

- ⛔ **折叠镜必须用折叠镜工具生成**（`zemax_add_fold_mirror` / `zemax_add_scan_mirror`），
  得到 `CB(θ) → MIRROR → CB(-θ)` 并**自动取负镜后厚度**。绝不用裸 CoordinateBreak 倾角手搓折叠：
  CB 只旋转坐标轴、**不反转光束**，会得到"看起来折了、实际直穿"的布局，文件能存能开但像面永不收敛。
- ⛔ **平面折叠镜不需要 decenter**（decenter 属离轴镜，是公差成本项，必须显式论证）。
- ⛔ **光栅必须是 `DiffractionGrating` 面型**，Par1 = 线/µm、Par2 = 级次，反射式另设 `Material=MIRROR`。
  Comment 写 "grating" 的 Standard 面只是平面镜——**光谱仪退化为单点成像且零报错**。
  Zemax 不建模光栅效率，效率假设须另行声明。
- ⛔ **光阑前存在 CoordinateBreak（或光阑本身倾斜/偏心）时必须开启 Real Ray Aiming**，
  否则近轴入瞳已非真实入瞳，各视场光束全部错位而无任何提示。

### B. 可制造性红线（Edmund Optics DFM / Karow 2004）

- ⛔ **边缘厚度在「净口径 + 1 mm」直径处评估，ET ≥ 0.7 mm**（不是在全口径处评估）。
- ⛔ **ET ≤ 0（刀口/自交）视为几何不成立**，绝不允许保存。
- ⚠️ **Karow 定心因子 Z = |D1/R1 + D2/R2| > 0.56** 才能自动钟罩定心；低于此需人工定心（成本与交期风险）。
- ⚠️ **同轴度余量**：同号半径时 |R1−R2∓CT| > 2 mm，否则定心需磨掉过多材料。
- ⚠️ **禁止半球面**（|R| ≤ 0.7 × D）与**近平面**（矢高 ≤ 100 µm）：前者抛光模具无法均匀接触边缘，
  后者无法用样板检验半径。
- ⚠️ **D:CT > 10:1 成本上升，> 15:1 显著劣化**（薄毛坯在抛光压力下变形出楔形）。
- **核心认知：光学软件不会提示一个设计做不出来**，上述判据必须在软件之外显式检查。

### C. 评价与公差纪律

- ⛔ **优化前必须布置边界操作数**：厚度 `MNCT/MXCT/MNET`，玻璃 `MNCG/MXCG/MNEG`，总长 `FTGT/FTLT`。
- ⛔ **以 MTF / RMS 波前误差 / Strehl 判定像质**，不得以"几何点列斑 vs 艾里斑"作为验收依据。
  瑞利 λ/4 P-V；马雷夏尔 λ/14 RMS → Strehl ≈ 0.82；衍射受限 Strehl ≥ 0.8。
- ⛔ **每个元件都要给公差**，再按灵敏度分析只收紧敏感项；禁止一律给最紧公差。
- ⚠️ **公差叠加按装配顺序**逐级累积；**蒙特卡洛中心厚分布是偏斜的**，对称假设会高估合格率。
- ⚠️ 面型不规则度必须声明模型（50/50 或 100% 像散 / Zernike）及编号体系（Standard / Fringe）。
- ⚠️ 补偿器（后焦、像面倾斜）与足够蒙特卡洛采样为交付前提；**跳过公差分析的设计不算完成**。

---

## 🛠️ 光机协同设计与 SolidWorks MCP 联动规程 (Optomechanical Integration with SolidWorks MCP)

当光学设计通过 Step 4 用户门禁并完成最终仿真验证后，智能体可根据用户指示无缝切入光机工程协同，提供三大交付能力：

1. **3D CAD (STEP) 实体模型导出 (`zemax_export_cad`)**：
   - 默认启用 `surfaces_as_solids=True`，导出封闭实体模型（Solid Body），供 SolidWorks MCP 直接调用 `open_solidworks_document` 打开；
   - 针对需要空间干涉与遮挡检查的场景，启用 `export_rays=True`，将真实追迹的光线包络导出到 CAD 中，方便在 SolidWorks 中配合 `check_assembly_clearance` 检查切光。
2. **ISO 10110 标准光学零件图纸输出 (`zemax_export_optical_drawing`)**：
   - 为每个镜片生成标准加工图纸说明书（含通光口径、机械外径、平直安装台阶 Flat Land、倒角、公差等级 0/ 到 5/）及带尺寸标注的 2D 截面工程图（PNG）。
3. **SolidWorks MCP 一键建模数据桥接 (`zemax_export_prescription_for_cad`)**：
   - 自动生成完全兼容 SolidWorks MCP `build_system_from_prescription` 的参数；
   - 自动计算隔圈内外径与长度（直接对接 `create_3d_lens_spacer`）；
   - 自动计算压圈螺纹规格（直接对接 `create_3d_retaining_ring`）；
   - 自动生成镜筒阶梯沉孔尺寸（直接对接 `create_3d_lens_barrel`），实现光机一体化端到端落地；
   - 混合外径与凹面避让结构必须显式开启 `allow_stepped_spacers=True` 与 `od_source="model"`，同时输出前后隔圈台阶、凹面平直支撑台（Flat Land）及前后压圈规格，且默认 `external_threads=[]`。
4. **SolidWorks 2025 分色光机总成直接生成 (`zemax_export_solidworks_assembly`)**：
   - **仅保留功能必需的双端压圈细牙螺纹**（前压圈 + 后压圈 ISO 68-1 细牙），外镜筒保持平滑 `h6` 夹持外圆（严禁生成无意义的外部装饰/装配螺纹及薄壁切槽螺纹，隔圈保持实体整壁以杜绝振刀）；
   - **高低温热膨胀间隙校核**：`zemax_generate_barrel_assembly` 须校核铝合金镜筒（如 `6061-T6`，`23.1 ppm/K`）与低膨胀光学玻璃（如 `H-ZLAF50D`、`H-FK61`）在 $-10^\circ\text{C} \sim +50^\circ\text{C}$ 下的冷捏死风险与径向装配间隙；
   - **真实解析球面与多色实体导出**：优先使用 `Create3PointArc` 旋转生成解析球面透镜实体，通过 `IBody2.MaterialPropertyValues2` 为光学件、隔圈、压圈与镜筒赋予区分色（禁止纯白实体导致背景不可见）；
   - **纯 7-bit ASCII STEP AP214 与双模式回读门禁**：`cad/` 目录收敛为 `.SLDPRT` + 纯 ASCII `STEP AP214` 双文件交付，自动清洗 GBK/UTF-8 编码残留、`-16:00` 异常时区与临时路径，并通过 SolidWorks `LoadFile4`（关闭/开启 `3D Interconnect`）双模式回读零故障验收后 `ExitApp()` 清理 COM 进程。

---

## 📁 项目工程工作区独立隔离规程 (Project Workspace Directory Isolation)

为了杜绝所有输出文件散乱混杂在顶层 `output/` 目录中，MCP 严格执行**按项目独立文件夹隔离归档**的工程规范：

1. **标准化项目文件组织结构**：
   每个光学设计项目拥有唯一的项目文件夹 `output/<project_name>/`，并按工程交付物划分子目录：
   ```text
   output/<project_name>/
     ├── <project_name>.zmx / .zos  # 光学系统主模型文件
     ├── cad/                       # 3D 实体模型导出（STEP / IGES / SAT / STL）
     ├── drawings/                  # ISO 10110 零件制造图纸规格书与 2D 剖面 PNG
     ├── optomech/                  # SolidWorks MCP 结构桥接参数与沉孔/隔圈/压圈 JSON
     ├── reports/                   # 设计提案 (design_proposal.md)、MTF 与 Spot 像质图表
     └── project.json               # 项目元数据记录
   ```

2. **工作区工具协同流**：
   - `zemax_set_project(project_name)`：激活或创建当前项目工作区；
   - `zemax_get_project()`：查询当前活动项目及其各子目录路径；
   - `zemax_list_projects()`：查看已有项目工作区概况；
   - `zemax_register_design_proposal`：自动归档提案至 `output/<project_name>/reports/design_proposal.md` 并自动绑定该项目；
   - `zemax_save_file`、`zemax_export_cad`、`zemax_export_optical_drawing`、`zemax_export_prescription_for_cad`：默认将文件存入当前活动项目的对应子目录，严禁在 `output/` 根目录无序堆叠文件。

---

## 例外说明
查询当前已有设计状态、需求审查与项目列表的只读工具（`zemax_system_info`, `zemax_get_system_data`, `zemax_lookup_manual`, `zemax_audit_requirements`, `zemax_get_project`, `zemax_list_projects`）不受四步设计门禁限制。
详细工程手册可通过 MCP 资源 `zemax://manual/expert_design_guide` 或 `domain/optical_expert_manual.md` 随时查阅。

