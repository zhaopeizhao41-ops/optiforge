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
- **Zemax 源头预留机械余量（`DIAM` / `MEMA` Margin Reservation）**：光学设计阶段必须在口径处显式预留加工装夹与光线公差漂移余量——光学通光半口径 `DIAM/FLAP` 至少比名义全视场最高光线高度大 $+0.35 \sim 0.50\,\text{mm}$，机械外半口径 `MEMA` 至少比名义最高光线高度大 $+1.1 \sim 1.6\,\text{mm}$（双边余量 $\ge 2.2 \sim 3.2\,\text{mm}$），并同步校核机械外径处的边缘厚度（`ET_mech > 0`），严禁将 `DIAM` 与光线包络零间隙贴死导致后道结构无处支撑或切光。
- **严格区分凹凸面支撑规则（Strictly Concave-Only Flat Land vs Convex Tangent-Conical Seat）**：透镜机械外径须满足 $D_{\text{mech}} \ge D_{\text{ray,max}} + 2.2 \sim 3.2\,\text{mm}$；**仅凹面**（前表面曲率 $c_1 < 0$ 或后表面曲率 $c_2 > 0$）允许在通光口径外磨制平直安装台阶（Flat Land / Polish Cap）；**严禁对任何凸面截断矢高或强加平直台阶（禁止“破面”）**！凸球面必须保持连续完整球面弧直至外径倒角，并通过**斜率匹配的相切圆锥支撑面（Convex Tangent-Conical Seat）**与隔圈/压圈贴合，严禁使用 $90^\circ$ 直角平端面刀口硬顶凸球面。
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

### D. 供应商验收标准、低成本公差钝化与 OpticStudio 兼容红线（多案例复盘固化）

- ⛔ **外包验收标准“只卡成品结果、不越界管车间工艺”与去整机杂讯**：当用户仅提供光学文件、由厂家包干机械设计与装调时，验收条款仅写**整组镜头成品底线与主次优先级**（主光路保底 vs 辅助定位光路放宽）及明确测法口径（如 `632.8 nm` 干涉代测须按该波长最佳焦点对准并单点去倾斜/去离焦），**严禁把最紧元件公差、胶水牌号、非接口机械尺寸、极限 9 点波前及宿主整机无关信息（机芯/LED/组织帽等）塞进图纸或合同**（由厂家按成品指标反推元件公差回传签认，并剔除“红线/必执行”等 AI 书面腔）；国内小批打样询价优先交付**全套单标准光学图纸合集 PDF（总装+胶合组+拆分单透镜）+ 2 页极简技术规范**，不强塞未要求的 CSV 处方表或环保认证；严禁在定厂前按已于 2017 年废止的 `JB/T 10570-2006 / JB/T 10568-2006` 国标样板表提前套半径，优先声明接受激光干涉仪非接触无样板检测或定厂后按供方自有库存样板库重优化。
- ⚠️ **商业变焦机芯附加镜真实入瞳建模**：为商业变焦机芯设计前端附加/增倍镜时，严禁未经实测或内部光学参数确认即假设固定光阑距（变焦机芯真实入瞳轴向位置随倍率显著移动，易导致仿真零渐晕而实机广角严重切光），须在 MCE 中用可变 `THIC` 建模或经实机光阑遮挡反推入瞳深度。
- ⛔ **零捏造、严格同版本溯源与测试条件实算前置**：
  - 报价/合同/验收文档中的任何数据必须核对至**当前目标 `.zmx` 同一版本、同一完整视场（方形/矩形视场须覆盖四角如 `±8.05°`，不得只卡边中点 `±5.71°`）及同一公差档位**，严禁将紧公差（`T1 ±8 µm`）结果误述为常规精密落入（`T2 ±20 µm`）；
  - 凡属经验估算（如未实测外购商用品波前）必须显式标注“经验估算”，严禁混充文件实测；
  - 任何代测波长/单组验收条款（如 `632.8 nm` 干涉代测）必须先经光线追迹实算，杜绝写出理论零误差镜片都无法通过的伪门槛；
  - 定验收底线前必须跑通 **`T1`（高精密）/ `T2`（常规精密）/ `T3`（商业级）三档多视场公差扫描**（含面偏心 `surface_decenter` 与偏斜中心厚），验证目标档位高良率且测试视场真正能抓出主敏感元件偏心（`0°` 轴上抓不出偏心彗差）。
- ⛔ **全凸面零台阶、后表面陡度与机械外径空气边隙**：`OpticalRuleCheck` 与 `OFG008` 已统一强制校验：① 凸球面连续延展至机械外径 `MEMA` 处的边厚与防半球越界（严禁凸面破面台阶）；② 前后双面（含 `r2` 凹面深碗）陡度比；③ 内部空气隙在机械外径处净空（`MNEA @ OD`）；④ 仅对有光焦度球面镜检查 Karow 因子，**平片滤光片/窗口片（`R1=R2=∞`）自动豁免**。
- ⚠️ **低成本公差钝化与防优化陷阱**：
  - 定位/宽场类低成本纯球面镜头应优先将软质/高热膨胀复消色差玻璃（如 `H-FK61`）内置于镜筒中后段小口径保护位，外露前片优先选硬质抗划伤低成本玻璃（如 `H-LAK52`）；优先将趋近平面锁为标准平面（平凹/平凸省样板）；
  - **严禁“相对差值离焦陷阱”**：公差钝化严禁仅惩罚相对扰动增量（`perturbed - nominal`），否则优化器会故意模糊标称像质来显得增量小；必须采用**绝对实装弥散斑/波前门限 + 标称像质不回退下限**联合优化，且任何“优化收口版”不得在未获用户明示同意下交付核心 MTF 低于基线的版本；
  - **固定平面变量剔除**：将曲率锁死为绝对平面（`c = 0`）或固定厚度时，必须将其从 SciPy TRF/LM 自由变量向量中彻底剔除，严禁以极窄边界留在变量数组内导致信赖域提前停滞。
- ⛔ **OpticStudio 231205 兼容、零凸面台阶 `.zmx` 与原生 MFE/TDE 导出纪律**：
  - Optiland `.zmx` 导出默认采用 `VERS 231205 1 20120530 20120530`（杜绝 OpticStudio 2024 R1 “更高版本创建”告警），按原生区段顺序写出与往返保留 **LDE + MFE（评价函数）+ TDE（`TOL`/`TCMM` 公差编辑器）+ MCE（`MNUM` 多重结构）**，以及 `RAIM`、`MEMA`、`COAT`、`COMM` 与真实波长权重——终结“报告跑了公差但 Zemax 打开 MFE/TDE 为空”的脱节；
  - **OpticStudio 凸面零台阶导出契约**：OpticStudio 会在 `DIAM`（+ Chip Zone）至 `MEMA` 之间强行绘垂直平肩；因此凸球面在 `.zmx` 中必须令 `DIAM == MEMA == OD/2`（带固定标志 `1` 防打开时缩回，同时在 `COMM` 与工程图中记录真实 `CA`），仅对需要平直安装肩（Flat Land）的**凹面**设 `DIAM < MEMA`。`save_zemax_extended` 默认开启 `enforce_convex_zero_step=True` 自动处理并可通过 `audit_zmx_opticstudio_readiness` 交付前一键验收；
  - `ThinLensInteractionModel` 采用共轭一致相位（对齐 Zemax `PARAXIAL OPD Mode 0`），`OptilandEngine` 波前 RMS 严格去 Piston，`add_fold_mirror` 完整保留 `Paraxial`/`Asphere`/`Grating`/`MEMA`；`OFG008` 按各面自身有效通光径评估前后表面陡度与近平面矢高；DXF 文本助手全部经 `_cjk_safe_dxf_style` 自动升级含汉字文本为 `GB_SONG` 并由 `cjk_latin_only_font` 门禁强制拦截 `□□` 乱码。

---

## 🛠️ 光机协同设计与 SolidWorks MCP 联动规程 (Optomechanical Integration with SolidWorks MCP)

当光学设计通过 Step 4 用户门禁并完成最终仿真验证后，智能体可根据用户指示无缝切入光机工程协同，提供三大交付能力：

1. **3D CAD (STEP) 实体模型导出 (`zemax_export_cad`)**：
   - 默认启用 `surfaces_as_solids=True`，导出封闭实体模型（Solid Body），供 SolidWorks MCP 直接调用 `open_solidworks_document` 打开；
   - 针对需要空间干涉与遮挡检查的场景，启用 `export_rays=True`，将真实追迹的光线包络导出到 CAD 中，方便在 SolidWorks 中配合 `check_assembly_clearance` 检查切光。
2. **单标准纯净光学零件与装配图纸输出 (`zemax_export_optical_drawing`)**：
   - **单标准纯净隔离**：每次出图仅允许选择单一标准——`drawing_standard="GB/T 13323"`（纯国标 GB/T 13323-2009 / 14689-2008 / 10609.1-2008 / 2831 / 1185）或 `drawing_standard="ISO 10110"`（纯国际标准 ISO 10110-1/-5/-6/-7/-8/-10），**严禁跨体系杂糅**（不得在同一图纸或单次输出中混用 GB/T、ISO 与 US MIL-PRF-13830B 指标）；
   - **动态语言跟随**：`language` 参数必须根据用户当前对话语言设置为 `"zh"`（中文图纸）或 `"en"`（英文图纸），保持现有 A4 横版模板布局与标题栏“单位 / Company”数值格留空规范，生成 CAD 矢量 DXF、PNG 预览与单标准 Markdown 规格书；
   - **真实加工口径与凹面台阶**：混合外径与凹面避让结构可传 `od_source="model"`，同步按外径分级倒角并避免粗糙度、倒角引线与中心/边缘厚标注碰撞；
   - **2D 工程图零碰撞与国标制图清晰度门禁 (`audit_dxf_drawing_collisions` & TrueType 原生绕向渲染)**：引出线横肩必须基于 `ezdxf.bbox.extents` 实测中文/混合文本宽度动态包络，小跨度竖直孔/外径尺寸须将极限偏差移至上箭头外侧防压线，左侧技术要求避开 `X=28.5, Y=105.0` 对中线，水平 `3_AXIS` 中心线须在尺寸文字处打断，倾斜 `R*` 标注不得接触箭头/轮廓且不同 `R*` 尺寸线不得交叉（`radius_leader_crossing`），球面曲率标注须严格遵循 `GB/T 4458.4`（图幅内可容纳真实球心时直连光轴真实球心，超图幅采用反向 Z 折且 `+` 球心严格落回光轴 `|Δy| = 0`，由 `radial_center_off_axis` 门禁强制拦截，后处理移字不得误拉长远处 Z 折平行段），薄边单透镜外圆粗糙度 `▽ 1.6`（纸面边宽 `< 10.5 mm`）按 `GB/T 131` 自动移至水平延长线避让 `(ET)` 界线，双胶合组默认倒角引出线自动避让右侧分层 `(ET)` 尺寸线；默认图纸技术要求严格精简为 **2–3 条**（仅写物理镀膜指标——自动翻译 `I.995` 等理想膜层代号、必需加工细节与基准波长，严禁在备注中复述左上表/标题栏/外径已标公差或指定车间胶水与工艺）；混径总装左右片须各自绑定对应外径公差；装配图序号球标必须上下水平对齐且引线零交叉、严禁穿越尺寸线；`ANSI31` 剖面线须经 `_draw_dxf_metal_hatch`（`angle=(target-45)%180`）确保真实 `45°`/`135°` 交替并拉大相邻零件疏密间距、跳过径向通孔与紧固件，`A-A` 剖面须标注标准剖切符号且环形截面对齐剖切；机械零件与装配图纸必须传入 `drawing_kind="mechanical"`，使右上角其余粗糙度为 `3.2`、标题栏表头为 `材料`（`mechanical_optical_roughness` 门禁禁止机械图混用光学 `0.05`/`光学材料`），同时严禁引出线与线性尺寸/局部粗糙度符号碰撞（`callout_dim_crossing` / `roughness_leader_collision`）；DXF 转 PNG 必须通过 `_TrueTypeSafeMatplotlibBackend` 对文字实体关闭 `detect_holes` 防止“配/图”等封闭腔字形内框染黑；**工程图技术要求与参数表严禁出现已取消特征、历史改版说明、“做法 A/B”或自辩式备注（仅写最终正向制造/装配/检验要求，由 `unprofessional_note_chatter` 门禁强制拦截）**。
3. **SolidWorks MCP 一键建模数据桥接 (`zemax_export_prescription_for_cad`)**：
   - 自动生成完全兼容 SolidWorks MCP `build_system_from_prescription` 的参数；
   - 自动计算隔圈内外径与长度（直接对接 `create_3d_lens_spacer`）；
   - 自动计算压圈螺纹规格（直接对接 `create_3d_retaining_ring`）；
   - 自动生成镜筒阶梯沉孔尺寸（直接对接 `create_3d_lens_barrel`），实现光机一体化端到端落地；
   - 混合外径与凹面避让结构必须显式开启 `allow_stepped_spacers=True` 与 `od_source="model"`，同时输出前后隔圈台阶、凹面平直支撑台（Flat Land）及前后压圈规格，且默认 `external_threads=[]`。
4. **SolidWorks 2025 分色光机总成直接生成 (`zemax_export_solidworks_assembly`)**：
   - **单向递减/递增叠层一体止口优先 + 精简螺纹原则（`rear_retainer_mode="auto"`）**：当镜片外径从前向后单调不增（前端落入式装配，如 `Ø39 → Ø38.5 → Ø38 → Ø31 → Ø22`）时，**严禁冗余设置后压圈 `RR2`**，必须直接采用单次装夹车削而成的**镜筒一体后止口基准肩**承靠末片透镜，全镜筒仅在前端保留唯一功能性 `RR1` 压圈细牙螺纹；对称地，当镜片外径从前向后单调不减（后端落入式装配，如 `Ø13 → Ø18.5 → Ø18.5`）时自动采用**一体前止口基准肩 + 唯一后压圈 `RR2`**（零件数均减为 `2N+1`），并支持按子镜组区间（`first_surface`/`last_surface`）与 `split_cemented=True` 独立建模；仅当中间片外径大于前后片必须双向装入时才退回前后双压圈（`2N+2`）；外镜筒始终保持平滑 `h6` 夹持外圆（严禁外部装饰/装配螺纹，隔圈保持实体整壁以杜绝振刀）；
   - **可车削退刀槽选型与禁设盲凹倒扣（DIN 509 Form E vs Form F & GB/T 3）**：对平面或凹面平直支撑台阶采用 `DIN 509 Form F` 退刀槽；而**凡属凸球面相切锥面基准肩，仅允许使用纯径向清根退刀槽（`DIN 509 Form E`）**，**严禁在窄孔底反向向后车削轴向盲凹倒扣钩（Reverse Re-entrant Hook）** 导致内孔镗刀无法入槽；所有内螺纹盲端（`M0.5` 等）须遵循 **`GB/T 3` 退刀槽宽度 $\ge 2.5 \sim 3P$（`P=0.5 mm` 时 $\ge 1.3 \sim 1.4\,\text{mm}$）**，杜绝 `0.1~0.25 mm` 极窄不可车削沟槽；
   - **禁止无用径向孔 / 裸玻璃顶丝（Active vs Passive Radial Holes）**：严禁对已由定心锥面固定、无须调心的光学元件或裸玻璃外圆设置无用径向注胶孔或顶丝孔（易引发边缘碎裂）；灵敏定心元件的径向微调顶丝应**优先选用市售成品标准件（如 `GB/T 77 / DIN 913` 平端紧定螺钉 `M2.5×4` 或 `M3×4`，黄铜/铜头/尼龙平端现货，禁止自造非标细牙微丝要求打样定制）**，仅允许顶推**独立金属定心内框（Spacer Cell）**，并在三维 CAD/Blender/工程图中按真实公制螺牙与内六角沉孔结构建模；
   - **多供应商询价中立性与示意图完整性**：面向多厂家的外包询价书（RFQ）**禁止绑定单一供应商内部样板库编号**，须以标准光圈公差（如 `N=3, ΔN=0.5`）并声明允许按各厂自有现货样板微调复核；所有光学与光机原理图须清晰标注透镜代号（`L1..Ln`）、完整轴向中心厚与空气间隔尺寸链，并通过 `audit_matplotlib_figure_text_bounds` / `fit_annotations_inside_axes` 校验零边界溢字；
   - **凹凸面真实支撑匹配**：仅凹面磨制平直安装台阶（Flat Land），凸面保持连续完整球面弧（严禁截断产生“破面”）并采用相切圆锥支撑面贴合（移离玻璃边缘 $\ge 2.5\,\mu\text{m}$）；禁止子午截面零重合与多段硬碰穿；
   - **实追迹 3D 光线包络协同与硬门禁（3D Ray-Envelope Clearance Gate）**：机械设计及优化必须直接基于含真实光线包络的 `.zmx`/ZOS 模型展开，对前/后压圈、多级变径隔圈台阶及镜筒内孔执行全轴向/全视场光线净空校核（要求最小径向净空 $\ge +0.25 \sim 0.40\,\text{mm}$），出现负净空/切光立即报错拦截；
   - **轴向装配公差防“挂台”校核**：隔圈外换径台阶与镜筒沉孔台阶之间必须满足 $\text{stack-up clearance} \ge 0.25 \sim 0.30\,\text{mm}$，防止中心厚/隔圈长度/沉孔公差叠加引发轴向顶死或无法压紧；
   - **高低温热膨胀间隙校核**：`zemax_generate_barrel_assembly` 须校核铝合金镜筒（如 `6061-T6`，`23.1 ppm/K`）与低膨胀光学玻璃（如 `H-ZLAF50D`、`H-FK61`）在 $-10^\circ\text{C} \sim +50^\circ\text{C}$ 下的冷捏死风险与径向装配间隙；
   - **真实解析球面与多色实体导出**：优先使用 `Create3PointArc` 旋转生成解析球面透镜实体，通过 `IBody2.MaterialPropertyValues2` 为光学件、隔圈、压圈与镜筒赋予区分色（禁止纯白实体导致背景不可见）；
   - **子午轮廓前置几何门禁与 SolidWorks COM 命名隔离**：所有旋转草图须先通过 `validate_meridional_polygon` / `assert_valid_meridional_polygon` 离线拦截自交、负半径与非相邻边零壁厚顶穿（如锥面内角碰触外锥边）；SolidWorks 旋转特征须以 `Feat_` 前缀与 `IBody2.Name` 隔离并在末尾经 `GetBodies2` 重绑（支持 `"x"`/`"y"` 旋转轴与 `DispatchEx` 启动）；标准接口库涵盖 `M32x0.75`（Nikon CFI75 物镜）；Matplotlib 默认优先 `Microsoft YaHei` 以消除 `STSong` 粗体缺失告警，且 `audit_matplotlib_figure_text_bounds` 同步核验 `ax.tables` 单元格文字零溢框；
   - **SolidWorks 2025 基准面与布尔特征 COM 规范**：禁止使用 `InsertRefPlane(8 | 2, ...)` 或负距离创建反向偏置基准面（`2` 为平行约束而非反转，必须使用 `SW_REFPLANE_OPTION_FLIP = 256` 并经 `create_sw_offset_ref_plane` 通过 `ModelToSketchTransform.ArrayData` 实测残差 `< 1e-5 m`，关闭空草图后仅在 `GetTypeName2 == "ProfileFeature"` 时删除以防误删新建 `RefPlane`）；斜基准面统一使用 3 参数 `CreatePlaneAtAngle3`（`create_sw_angled_ref_plane`）；优先用纯 NumPy `decode_sw_math_transform` 替代易触发 COM 异常的 `GetMathUtility()`；`FeatureExtrusion2`（`Dir=False` 沿 `+n_sk`）与 `FeatureCut4`（`Dir=False` 沿 `-n_sk`）极性相反，必须经 `resolve_sw_feature_flip_dir` 解析，且中文路径 `.SLDPRT` 须经 `verify_sw_part_opendoc6` 回读验收；
   - **纯 7-bit ASCII STEP AP214 与双模式回读门禁**：`cad/` 目录收敛为 `.SLDPRT` + 纯 ASCII `STEP AP214` 双文件交付，自动清洗 GBK/UTF-8 编码残留、`-16:00` 异常时区与临时路径，并通过 SolidWorks `LoadFile4`（关闭/开启 `3D Interconnect`）双模式回读零故障验收后 `ExitApp()` 清理 COM 进程。
   - **ISO 286-2 / GB/T 1182 / GB/T 4458.4 机械工程图强门禁**：
     - **ISO 286-2:2010 / GB/T 1800.2 动态查表与强校核**：外圆/内孔公差与热膨胀间隙须调用 `lookup_iso286_deviations_mm` / `format_iso286_deviation_str`（如 `>30~50 mm` 轴配 `g5` 严格为 `-0.009/-0.020`，严禁混用 `g6` `-0.009/-0.025`），阶梯/双阶零件前后配合外径均须显式标注尺寸与公差；
     - **GB/T 1182 纯矢量形位公差框格与基准纪律**：统一调用 `_draw_dxf_gdt_frame` 与 `_draw_dxf_datum_flag` 绘制（禁止直接输出 Windows CAD 字体缺失的 Unicode `⌭`/`⌖` 造成方框乱码）；同轴度/垂直度/跳动等有基准公差必带有效基准，轴线基准（外圆/内孔/螺纹中径）须共线附着在直径或螺纹尺寸线延长线上，严禁基准字母一字多用或形状公差（如圆柱度）加注基准；精密圆柱配合机械单件图必标圆柱度，参数表所列形位公差须与视图 1:1 对账；
     - **GB/T 4458.4 轴向尺寸链闭环与参考尺寸纪律**：多段串联轴向尺寸加和须与总长闭环相等，且必须将其中一段或总长用圆括号 `( )` 标为参考尺寸（严禁过约束或漏段），由 `audit_dxf_drawing_collisions` 新增 6 项机械审核门禁自动拦截。

---

## 📁 项目工程工作区独立隔离规程 (Project Workspace Directory Isolation)

为了杜绝所有输出文件散乱混杂在顶层 `output/` 目录中，MCP 严格执行**按项目独立文件夹隔离归档**的工程规范：

1. **标准化项目文件组织结构**：
   每个光学设计项目拥有唯一的项目文件夹 `output/<project_name>/`，并按工程交付物划分子目录：
   ```text
   output/<project_name>/
     ├── <project_name>.zmx / .zos  # 光学系统主模型文件
     ├── cad/                       # 3D 实体模型导出（STEP / IGES / SAT / STL）
     ├── drawings/                  # 单标准光学工程制造图纸（纯 GB/T 13323 或纯 ISO 10110 的 DXF / PNG / MD）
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

## 🔄 案例驱动持续自进化与纠错闭环规程 (Mandatory Case-Driven Continuous Self-Evolution Protocol)

在整个 OptiForge 工作区内，**每一次真实工程案例中暴露的缺陷、干涉、切光或公差失配，都必须视为高价值工程反馈并触发系统级永久自进化**，任何智能体均须在无须用户额外提醒的前提下自动执行以下四步闭环：

1. **双侧根因剖析 (Dual-Side Root-Cause Attribution)**：不得停留在表面修补单张图纸或单个参数，必须向前后两端深挖根因——明确甄别缺陷来自**上游光学设计源头**（如 Zemax `DIAM`/`MEMA` 机械余量不足、边缘厚度过薄、公差光线漂移未预算）还是**下游核心工具与光机模型**（如凸面误削“破面”、90° 刀口支撑、变径隔圈未校核 3D 光线包络、轴向公差台阶“挂台”）。
2. **核心工具与自动化门禁升级 (Core Tool & Gate Upgrade)**：严禁只在单个项目的 `output/` 一次性脚本中“就事论事”打补丁。所有通用性物理/几何/工艺教训必须**直接回写升级核心仓库代码**（如 `domain/zemax_rules.py`, `tools/solidworks_assembly_tools.py`, `tools/cad_export_tools.py`, `tools/mechanical_tools.py`），并将人工踩坑经验固化为程序级强报错/预警门禁。
3. **离线自动化回归测试锁定 (Offline Regression Test Lock)**：每次修复实际案例漏洞后，必须在 `tests/` 中新增对应的可重复离线单元测试用例（覆盖故障复现边界与清零断言），确保后续任意代码重构都不会让同类缺陷死灰复燃。
4. **工程规范与专家手册同步 (Spec & Expert Manual Synchronization)**：同步更新 `AGENTS.md` 与 `domain/optical_expert_manual.md`（及 MCP 资源指南），将实战结论固化为全工作区后续所有智能体与设计任务的强制默认规范。

---

## 例外说明
查询当前已有设计状态、需求审查与项目列表的只读工具（`zemax_system_info`, `zemax_get_system_data`, `zemax_lookup_manual`, `zemax_audit_requirements`, `zemax_get_project`, `zemax_list_projects`）不受四步设计门禁限制。
详细工程手册可通过 MCP 资源 `zemax://manual/expert_design_guide` 或 `domain/optical_expert_manual.md` 随时查阅。

