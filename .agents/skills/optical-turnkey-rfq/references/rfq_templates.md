# Turnkey RFQ Templates & Pre-Production Sign-Off Checklists

Copy and adapt these three templates for outward-facing turnkey optical-mechanical RFQs. Keep language crisp, neutral, and engineering-standard (no internal review jargon).

---

## Template A: Lean Turnkey Technical & Acceptance Specification

```markdown
# [Product Name] 光学镜头光机总包技术与验收规范（V1.0）

## 1. 合作模式与交付物
- 合作模式：光机总包（由供方负责镜片加工、镜筒与隔圈机械设计、装配调校及出厂检验）。
- 交付物：组装调校合格的镜头成品，以及按机身编号一一对应的随货出厂检验报告。

## 2. 系统光学核心参数（依据模型：[model_name].zmx）
- 光学结构：[如 X 片 Y 组全标准球面，材料体系 CDGM / Schott]
- 工作波段：[如 435.8 ~ 656.3 nm]
- 有效焦距 f'：[如 31.98 mm ±1.0%]
- 工作距离 WD：[如 20.06 ±0.50 mm，预留垫片/螺纹调焦补偿]
- 视场与相对孔径：[列出主考核档位及辅助定位档位]
- 增透膜要求：[如 全部 N 个空气面镀 435~660 nm 宽带增透膜，单面 R_avg ≤ 0.5%，R_max ≤ 0.8%（0°~30° 入射角）；胶合面不镀膜；整组主波长透过率 ≥ XX%]

## 3. 整组成品验收标准（分主次与明确测法）
- 【主光路核心档位】：
  - 测试条件：[明确测试设备（MTF 仪 / 干涉仪 / 实机分辨率板）、测试波长、测试视场点（须覆盖中心 + 0.7/边缘或四角视场）、调焦补偿口径（如单次锁定 WD 后测多档；干涉测量是否单点去倾斜/去离焦）]
  - 验收底线：[填写经目标公差档位多视场蒙特卡洛实算验证的高良率底线]
- 【辅助定位/广角档位（如有）】：
  - 验收底线：[如 全视场四角无机械切光暗角、无明显杂散光鬼影；不按核心档衍射极限考核]
- 【外观与消光】：镜片通光区无划痕崩边超标、无气泡脱胶与脱膜，镜筒内壁消光发黑（反射率 < 3%）。

## 4. 外部机械接口与包络约束（详见附图 ICD）
- 对接机芯/主体：[型号、光阑/法兰基准距及允差]
- 外部固定接口：[外圆夹持公差 / 安装法兰孔位 / 连接螺纹]
- 最大机械包络：最大外径 ≤ [XX.X mm]，镜筒总长 ≤ [XX.X mm]
- 避光与净通光口：[物端/像端结构净通光口径下限，确保全视场零切光]

## 5. 环境与可靠性
- 工作/存储温度：[如 -10°C ~ +50°C；高低温存放 2 小时恢复常温后镜片无裂纹、无脱胶、成像无不可逆退化]
- 表面耐候：[如 外露空气面耐医用酒精擦拭，膜层通过常规胶带附着力检验；符合 RoHS / REACH]

## 6. 样板替换、熔炼批回算与工艺风险参考
- 多供应商中立：本规范不绑定特定厂家样板库；欢迎优先匹配供方自有现货样板半径。
- 投产前签认门禁：投产前供方须提交以下三份资料，经需方复核签字后方可投产：
  1) 机械结构评审图（核对外部接口、光线净空、调焦行程与高低温间隙）；
  2) 样板半径替代表 + 玻璃炉号 nd/Vd 实测单（由需方复核并确认空气间隔/垫片微调量）；
  3) 出厂检验方案与测试记录表模板。
- 已知工艺风险参考（内部元件与结构公差由供方按成品验收底线反推后回传签认）：
  1) [列出 Top-N 色散/偏心敏感镜片，提示熔炼批实测回算或定选]；
  2) [列出难自动钟罩定心片（Karow Z < 0.56），提示光学定心磨边]；
  3) [列出热敏/低软化点玻璃防热震温变控制提示]；
  4) [列出高低温下镜筒材料与玻璃热膨胀冷夹校核提示]。
```

---

## Template B: Round-1 Multi-Vendor RFQ Email

```text
主题：【光机总包询价】[产品名称] 镜头总成（打样 [5] 套 / 预估年量 [500] 套）

您好！
我司有一款 [产品名称，如 X 片 Y 组球面物镜] 计划寻找光机总包供应商（由贵司负责镜片冷加工、镜筒与隔圈机械设计、装配调校及出厂检验，交付合格镜头成品）。

附件为第一轮询价资料包：
1. 《光机总包技术与验收规范（V1.0）》
2. 《外部机械接口与包络图（ICD）》
3. 《逐面光学加工处方表（CSV）》及《2D 光学总装图（PDF）》

烦请贵司评估并回复分项报价（含税）：
1. 打样阶段（[3 / 5 / 10] 套）：结构设计/NRE/样板工装费 + 单套价格；
2. 批量阶梯价（[100 / 500] 套/年）；
3. 预计交期：打样周期（含结构评审与样板/炉号确认）及批量交期；
4. 测试与随货资料确认：报价是否包含镀膜反射率实测曲线、玻璃炉号质保书及每套成品出厂检测报告。

如初步评估匹配，我方可在签署 NDA 后立即提供 Zemax (.zmx) 源文件及含真实光线包络的 3D STEP 供贵司深度评审。期待回复！
```

---

## Template C: Pre-Production Supplier Return Review Checklist

Before signing off production after Round 2, verify all 3 returned supplier deliverables:

1. **Mechanical Design Review Drawing**
   - [ ] All external ICD datums, mount fits, max OD, and overall length match our host assembly.
   - [ ] Traced ray envelope has positive radial clearance (`≥ +0.25–0.40 mm`) against every barrel bore, spacer ID, and retaining ring.
   - [ ] Concave seats vs convex tangent-conical seats properly matched (no `90°` sharp corner loading convex glass, no truncated convex steps).
   - [ ] Thermal clearance audited at minimum operating temperature (no cold pinch) and maximum temperature (decenter stays within optical budget).
   - [ ] Focus compensator travel covers `≥ 3×` Monte Carlo compensator standard deviation plus skewed-CT mean shift.
2. **Test-Plate Substitution Table + Melt Data (`nd / Vd`)**
   - [ ] Every substituted radius and actual melt `nd / Vd` re-entered into the `.zmx` model.
   - [ ] Air gaps / shim re-optimized and verified to restore nominal wavefront/MTF and zero vignetting across all configurations.
   - [ ] Updated edge thicknesses and spacer axial clearances re-checked after radius/gap adjustments.
3. **Factory Acceptance Test (FAT) Procedure**
   - [ ] Exact test wavelength(s), conjugate/object distance, and field points (including off-axis/corners) documented.
   - [ ] Pass/fail thresholds match the signed specification and account for actual measurement repeatability.
   - [ ] Deliverable report template includes serial number, measured focal length/WD, optical image quality data, coating curve, and melt certificate.
