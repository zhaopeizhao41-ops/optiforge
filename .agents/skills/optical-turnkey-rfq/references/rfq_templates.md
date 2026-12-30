# Lean Turnkey RFQ Templates & Pre-Production Sign-Off Checklists

Designed for real optical shops—especially domestic small-batch prototyping (3–10 sets)—where a **full optical drawing booklet PDF + 2-page lean spec (`.md`) + concise human inquiry letter (`.md`)** gets faster, cleaner, and more comparable quotes than heavy corporate binders.

> **Deliverable format rule**: Save all text deliverables (spec, inquiry letter, Round-2 review checklist) as standalone editable **Markdown (`.md`) files** inside the package folder so the user can edit them directly. **Do not generate Word (`.docx`) files** unless explicitly requested.

---

## Template A: 2-Page Lean Turnkey Technical & Acceptance Spec (Pure Lens Scope)

> Strip host-device names (camera cores, LEDs, housings) unless external mounting interfaces are already frozen and explicitly requested. Omit `RoHS/REACH` unless required by the user.

```markdown
# [镜头名称] 光学镜头光机总包技术与验收规范（V1.0）

## 1. 交付范围
- 合作模式：光机总包（供方负责镜片加工、镜筒与隔圈结构设计、装配调校及出厂检验）。
- 交付物：组装调校合格的镜头成品，以及按编号对应的随货出厂检测记录。

## 2. 镜头核心光学参数（对应模型：[model_name].zmx）
- 光学架构：[如 7 片 5 组全标准球面，CDGM 常规优选玻璃]
- 工作波段：[如 435.8 ~ 656.3 nm]；主参考波长：[如 587.6 nm]
- 有效焦距 f'：[如 32.49 mm ±1.0%]；后工作距 WD：[如 20.04 ±0.50 mm，预留垫片调焦]
- 镜筒参考包络：最大镜片外径 [如 Φ36 mm]，镜筒总长 ≤ [如 50.0 mm]，内壁消光发黑（反射率 < 3%）
- 外部固定接口：[若已冻结则附 ICD；若后续确定则注明“本次打样外部固定方式待定，先按光圆镜筒报价，接口尺寸后续联调冻结”]
- 镀膜要求：全部 [N] 个空气面镀 [435~660 nm] 宽带增透膜，单面 R_avg ≤ 0.5%，R_max ≤ 0.8%（0°~30°）；胶合面不镀膜；外露面耐 75% 酒精擦拭。

## 3. 整组成品验收底线（方案 A / B 二选一，覆盖中心与边缘视场）
> 测试光阑位于首片前顶点物方 [X.XX mm] 处（纯光学基准，不依赖整机附件）。

- **主成像档位（二选一）**：
  - 方案 A（MTF 仪实测，白光/复色，单次最佳对焦后锁定 WD）：
    - [档位 1] @50 lp/mm 中心 ≥ [XX]，边缘 ≥ [XX]；
    - [档位 2] @50 lp/mm 中心 ≥ [XX]，边缘 ≥ [XX]；
  - 方案 B（632.8 nm 激光干涉仪单通透射波前，按 **632.8 nm 最佳焦点对准**，单点去倾斜 + 去离焦）：
    - [档位 1] 全视场 RMS ≤ [0.085 λ]；[档位 2] 全视场 RMS ≤ [0.075 λ]；
- **辅助定位档位（如有）**：全通光视场无机械渐晕与明显鬼影，不按主档衍射极限考核。
- **环境与外观**：工作/存储温度 [-10°C ~ +50°C]（高低温存放 2 h 恢复常温后无裂纹、脱胶与像质不可逆退化）；无崩边、气泡脱胶与脱膜。

## 4. 检测方式、样板与炉号协同
- **无样板优先**：接受使用激光干涉仪非接触测半径与面形（零样板费）；如需使用物理样板，欢迎优先匹配供方自有现货样板，投产前提交《样板半径替代表 + 玻璃炉号 nd/Vd 实测单》，由需方免费在 Zemax 中复核微调空气间隔/垫片后投产（不另行支付新开样板费）。
- **投产前确认**：定厂签 NDA 后，需方提供 `.zmx` 与含光线包络 3D STEP；投料前供方回传①结构评审图、②样板与玻璃炉号实测单、③出厂检验方案，双方确认后投产。
- **特殊工艺提醒（供参考）**：[仅列 2~3 条真正易踩坑项，如：含 H-FK61 易热震玻璃须控温；某陡面需确认干涉仪 F/0.65 标准镜；-10°C 低温需校核镜筒与玻璃热膨胀间隙]。
```

---

## Template B: Standalone Round-1 Inquiry Letter (`.md`, Natural Human Tone)

> **Writing rules**:
> - Save as an editable `.md` file (e.g., `03_第一轮询价函_打样X套.md`), **not** `.docx`—and never only paste it in chat without writing the file.
> - **Zero repetition**: Do not repeat parameters, full attachment names, or acceptance details already written in the attachments; one line pointing to the attachments is enough.
> - **No unnecessary parentheses**: Strip helper parenthetical explanations that clutter the read.
> - **Sound like a real person**, not an AI or stiff corporate template (avoid phrases like “我司有一款……拟找……烦请评估并按以下 X 项回复……初步匹配后我方可……”); use plain, direct engineering communication.

```markdown
主题：[X片Y组]全球面镜头光机总包询价（打样[5]套）

您好，

我们有一款[X片Y组]全球面镜头需要找光机总包厂打样[5]套，由贵司统筹镜片加工、镜筒结构设计、装调及出厂检测，直接交付成品。具体光学图纸和技术验收要求见附件。

外部安装接口目前还没定死，报价先按常规外圆/法兰结构估算即可；样板没有绑定要求，优先走干涉仪检测或者套贵司现货样板，能省开模费最好。

麻烦帮忙评估一下含税报价，回复下面几项就行：
1. 打样[5]套的费用拆分：结构设计/NRE、样板工装费、成品单价，以及[50/200]套的参考单价；
2. 打样和批量的预计交期；
3. 出厂全检贵司习惯走附件里的 MTF 还是 632.8nm 干涉仪，报价是否含随货检测报告、镀膜曲线和玻璃炉号单；
4. 有没有需要套贵司现货样板或单开样板的面，大概费用多少。

初步评估合适的话，签完保密协议我们直接发 Zemax 原文件和 3D 光线模型过去，方便贵司结构工程师细化评审。

感谢，盼复！
```

---

## Template C: Lean Drawing Notes Style Guide (2–3 Lines Per Sheet)

Use this exact brevity standard when setting `technical_notes` on `GB/T 13323-2009` drawings (never repeat `N / ΔN / B / χ / 2C / material / chamfer / Ra 1.6 / Φ g6` already shown on the sheet):

- **Standard Singlet**:
  1. `1、两面镀 435~660nm 宽带增透膜（Ravg≤0.5%，Rmax≤0.8%，0°~30°）；` *(add `，前/后外露面耐 75% 酒精擦拭` only on outer exposed lenses)*
  2. `2、前后完整球面直达外径，棱边无崩边；焦距对应 587.6nm，面形按 λ=632.8nm。` *(or specify concave flat-land diameter, e.g. `仅前凹面留平直台（Φ19.60），后凸面完整球面直达外径`)*
- **Split Singlet from Cemented Doublet**:
  1. `1、带 ⊕ 面镀 435~660nm 宽带增透膜（Ravg≤0.5%，Rmax≤0.8%，0°~30°），胶合面不镀膜；`
  2. *(only if thermal-shock glass)* `2、H-FK61 易热震，冷加工、镀膜烘烤及清洗须控制温变梯度；`
  3. `3、前后完整球面直达外径，棱边无崩边；焦距对应 587.6nm，面形按 λ=632.8nm。`
- **Cemented Doublet**:
  1. `1、两侧空气面镀 435~660nm 宽带增透膜（Ravg≤0.5%，Rmax≤0.8%，0°~30°），胶合面不镀膜；`
  2. `2、胶层厚 0.01~0.02mm，无气泡脱胶，胶合同轴度 ≤0.02mm；`
  3. `3、焦距对应 587.6nm，面形按 λ=632.8nm。` *(add `H-FK61` thermal-shock caution if present)*
- **Assembly Drawing**:
  1. `1、全部 N 个空气面镀 435~660nm 宽带增透膜（Ravg≤0.5%，Rmax≤0.8%，0°~30°），胶合面不镀膜；`
  2. `2、后工作距 WD=XX.XX±0.50mm（垫片调焦），镜筒总长 ≤XX.Xmm，内壁消光发黑（反射率 <3%）；`
  3. `3、仅 [指定凹面] 留平直台，其余面完整球面；工作温度 -10~+50℃，面形按 λ=632.8nm。`

---

## Template D: Pre-Production Supplier Return Review Checklist (Internal Only)

1. **Mechanical Design Review Drawing**:
   - [ ] External interfaces (if frozen) and envelope match host requirements.
   - [ ] Traced ray envelope has `≥ +0.25–0.40 mm` radial clearance against all barrel bores, spacers, and retaining rings.
   - [ ] Concave seats vs convex tangent-conical seats properly matched (no `90°` edge loading on convex glass).
   - [ ] Thermal clearance positive at `T_min` (no cold pinch) and decenter within optical budget at `T_max`.
   - [ ] Focus shim travel covers `≥ 3×` MC compensator std plus skewed-CT mean shift.
2. **Test-Plate Substitution Table + Melt Data (`nd / Vd`)**:
   - [ ] Re-entered into `.zmx`; air gaps / shim re-optimized; wavefront/MTF, vignetting, ET, and spacer clearances re-verified.
3. **Factory Acceptance Test (FAT) Procedure**:
   - [ ] Test instrument, wavelength, best-focus / de-tilt / de-focus rule, center + off-axis field points, and pass/fail limits match signed spec.
