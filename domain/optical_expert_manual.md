# 《光学设计专家工程手册：全生命周期设计、像差平衡与制造规程》
**Zemax OpticStudio Principal Optical Design & Engineering Manual**

---

## 0. 光学设计需求规格书 (ORS) 完备性审查与参数定义准则 (Requirements Specification Audit)

在开启任何光学设计之前，首要任务是**建立完备、无歧义的光学需求规格书（Optical Requirements Specification, ORS）**。
工业实践表明，80% 以上的光学设计返工或失败，根源都在于项目初期客户/用户遗漏了核心指标（如忘记给光圈、未定义传感器像元大小、忽略后截距或温度要求）。

### 0.1 需求五维盘点矩阵 (The 5-Dimension Audit Matrix)

| 维度 | 核心参数指标 | 为何不可或缺？(物理与工程原因) | 缺失时的追问话术与推荐默认值 |
| :--- | :--- | :--- | :--- |
| **1. 一阶成像特性** | **有效焦距 (EFL)** 或 **放大率 (M)** | 决定视场比例与物像共轭关系。 | *“请问期望的目标有效焦距（EFL）是多少毫米？”*（推荐默认：50 mm） |
| | **工作光圈数 (F/#)** 或 **数值孔径 (NA)** | 决定集光力、景深以及艾里斑极限尺寸（$r_{\text{Airy}} = 1.22 \lambda F/\#$）。 | *“请问光圈大小（F/#）是多少？”*（推荐默认：F/2.8） |
| | **视场角 (FOV)** 或 **像面圈直径** | 决定像差校正视场跨度及各视场主光线偏转力臂。 | *“搭配的传感器像面靶面多大或全视场角是多少？”*（推荐默认：2/3\" 靶面，对角线 11mm） |
| | **共轭状态** (无限远 / 有限远) | 决定光束入射形态（平行光入射 vs 点光源发散）。 | *“是物方无限远还是有限远物距？”*（推荐默认：无限远） |
| **2. 光谱与波长** | **工作波段 ($\lambda_{\min} \sim \lambda_{\max}$)** | 决定色差校正对（消初级色差）与是否需要 ED 反常色散玻璃。 | *“工作谱段是什么？”*（推荐默认：可见光 F-d-C 486.1~656.3nm） |
| | **主波长与参考权重** | 决定单色像差（球差/彗差）的基准优化波长。 | *“主工作波长是多少？”*（推荐默认：d 光 587.6 nm） |
| **3. 探测器接口** | **像元大小 (Pixel Pitch $p$)** | **极度关键！** 决定传感器 Nyquist 极限截止频率 $f_N = \frac{1000}{2p}\,\text{lp/mm}$，直接决定 MTF 考核指标（通常要求 $\text{MTF} \ge 0.2 \sim 0.3 @ f_N$）。 | *“传感器像元尺寸是多少微米？”*（推荐默认：3.45 μm，对应 $f_N = 145\,\text{lp/mm}$） |
| | **主光线入射角 (CRA) 匹配** | 防止传感器芯片微透镜边缘漏光、发暗（Shading）或像素串扰。 | *“传感器是否有 CRA 角度限制？”*（推荐默认：CRA $\le 15.0^\circ$ 或像方远心） |
| | **保护窗/滤光片厚度** | 聚光光束穿过平板玻璃会引入可观的正球差和轴向色差，大孔径下必须纳入优化。 | *“传感器前面是否有密封玻璃或红外截止滤光片？”*（推荐默认：1.0 mm N-BK7 等效片） |
| **4. 光机机械边界** | **最大光学总长 (TOTR)** | 限制镜头机械物理包络，杜绝系统无限伸展。 | *“是否有镜头最大总长限制？”*（推荐默认：$\le 1.5 \sim 2.0 \times \text{EFL}$） |
| | **最小后截距 (BFL) / 工作距 (WD)** | 保证机械接口螺纹（如 C 接口 17.526 mm）或物镜避免碰撞样品。 | *“最小后工作距或接口规范是什么？”*（推荐默认：$\ge 12.0\text{ mm}$） |
| | **最大机械外径 ($D_{\max}$)** | 避免与整机外壳或邻近镜头干涉。 | *“镜头外径是否有严格上限？”* |
| **5. 环境与公差** | **工作温度环境** | 决定是否需进行热差与无热化（Athermalization）联立方程求解。 | *“是室内常温还是宽温区环境？”*（推荐默认：常温 $20^\circ\text{C} \pm 5^\circ\text{C}$） |
| | **制造公差等级** | 决定公差钝化操作数（如 `RAID`）的压制力度。 | *“制造公差等级是什么？”*（推荐默认：商业级 Commercial / 精密级 Precision） |

### 0.2 智能体交互式追问标准话术模板
当审计发现缺失必填参数时，智能体**严禁擅自猜测**，必须以结构化列表向用户追问：
> “您好！为了为您设计出高像质、可精密装配的光学系统，我们需要明确以下关键参数指标。请您审阅并补充：
> 1. **有效焦距 (EFL)**：例如 50 mm *(推荐默认)*
> 2. **工作光圈 (F/#)**：例如 F/2.8 *(推荐默认)*
> 3. **传感器靶面 / 视场角 (FOV)**：例如 2/3\" 靶面（对角线 11 mm） *(推荐默认)*
> 4. **工作波段**：例如 可见光 400~700 nm *(推荐默认)*
> 5. **像元尺寸 (Pixel Pitch)**：例如 3.45 μm（对应 Nyquist 频率 145 lp/mm） *(推荐默认)*
> 
> *提示：若您对某项指标无特殊限定，可以直接回复'按推荐默认值'，我们将采用上述行业通用基准启动设计方案制定。*”

---

## 1. 经典光学架构拓扑选型树 (Starting Topology Selection Tree)

光学设计的首要原则是：**永远不要从零或随意猜测的单片透镜开始**，必须基于一阶光学参数（焦距 $f$、相对孔径 $D/f$ 或 F/#、视场角 $2\omega$ 或 FOV、工作谱段 $\lambda$）在经典成熟架构树中定位最优拓扑起点：

```
                    ┌─────────────────────────┐
                    │  系统规格指标输入       │
                    │  EFL, F/#, FOV, 谱段    │
                    └────────────┬────────────┘
                                 │
         ┌───────────────────────┴───────────────────────┐
         ▼                                               ▼
   【大孔径/小中视场】                              【大视场/广角】
(F/# ≤ 2.8, FOV ≤ 30°)                         (FOV ≥ 40° ~ 120°)
         │                                               │
   ┌─────┴──────────────┐                         ┌──────┴──────────────┐
   ▼                    ▼                         ▼                     ▼
双高斯 (Double Gauss)  珀兹伐 (Petzval)        反远摄 (Retrofocus)   对称广角 (Biogon/Topogon)
- F/1.4 ~ F/2.8        - F/1.2 ~ F/2.0         - 后截距 BFL > EFL    - 极低畸变
- 对称消彗差/畸变      - 长焦高速物镜          - 前负后正结构        - 前后对称弯月组
- 视场 20° ~ 30°       - 平场需后置平场镜      - 车载/安防/手机镜头   - 航测/机器视觉

         ┌───────────────────────────────────────────────┐
         ▼                                               ▼
   【中等视场与孔径】                              【专用工业/仪器光学】
(F/# 3.5~5.6, FOV 30°~50°)                               │
         │                                        ┌──────┴──────────────┐
   ┌─────┴──────────────┐                         ▼                     ▼
库克三片 (Cooke Triplet)天塞 (Tessar)          F-Theta 扫描透镜     显微筒镜/物镜 (Tube/Obj)
- 正-负-正基本型       - 后组胶合双胶          - 像方远心设计        - 无限远共轭系统
- 自由度刚好平衡初级   - 大幅提升轴上球色差    - 产生负桶畸 y=f*θ    - 严格平场+宽带消色差
- 紧凑、低成本         - 工业检测/标准镜头     - 激光振镜扫描物镜    - 荧光/双光子显微成像
```

### 1.1 光阑 (Stop) 位置的物理决定逻辑
1. **Bow-Sutton 对称性原理**：
   - 当系统关于中央光阑呈完全或准结构对称时（如双高斯、对称双微透镜、对称广角），所有**奇数阶像差（彗差 $W_{131}$、畸变 $W_{311}$、横向垂轴色差 Lateral Color）天然自动相互抵消为零**。
   - 凡对畸变和彗差有极其严苛要求的成像系统，应优先选用关于光阑对称的拓扑构型。
2. **光瞳匹配与出瞳距要求**：
   - 投影物镜、显微目镜：出瞳必须位于镜头外部后方指定距离（Eye Relief $\ge 15\sim 20\text{ mm}$），迫使光阑前移或设置中间中继瞳孔。
   - 图像传感器匹配（CRA 限制）：现代 CMOS 芯片主光线入射角（CRA）通常限制在 $< 15^\circ$ 或 $< 25^\circ$，超大广角必须后移光阑或采用像方远心光路，避免边缘像素严重暗角或比对串色。
3. **远心系统 (Telecentric Systems)**：
   - 物方远心：光阑置于后焦面上；像方远心：光阑置于前焦面上（如 F-Theta 扫描镜头置于振镜转轴处）；双远心：共用中间焦点光阑。

---

## 2. 透镜间空气间隔物理机理与紧凑装配规范 (Air Space & Compactness)

在 Zemax 阻尼最小二乘法（DLS）或正交下降（OD）优化过程中，如果未对镜片厚度施加硬性权重惩罚，优化器经常会将透镜之间的空气厚度推至数十毫米甚至 80~100 mm。这并非算法缺陷，而是数学优化器在缺乏光机边界约束时，逃避高难度像差平衡的“物理捷径”：

### 2.1 利用大间距消除 Petzval 场曲 (Breaking Petzval Sum with Distance)
根据薄透镜三阶 Petzval 像差公式：
$$P = \sum_{i} \frac{\phi_i}{n_i} = \frac{\phi_1}{n_1} + \frac{\phi_2}{n_2}$$
在紧密接触系统（$d \approx 0$）中，若要实现像面平坦（$P \to 0$），负透镜光焦度 $\phi_1$ 必须在数值上平衡正透镜 $\phi_2$，但这会导致系统总汇聚光焦度 $\Phi = \phi_1 + \phi_2$ 严重削弱，甚至无法对焦。

然而，当正负透镜组被较长的空气间隔 $d$ 分离时，组合光焦度公式变为：
$$\Phi = \phi_1 + \phi_2 - d \cdot \phi_1 \cdot \phi_2$$
- 前组负透镜可赋予极强的负光焦度（$\phi_1 \ll 0$），产生巨大的**负 Petzval 贡献**；
- 边缘光线经过前负组发散后，在超长空气间隔 $d$ 内传播，到达后组正透镜时的光线高度 $y_2$ 大幅抬升；
- 后组正透镜只需相对平缓的曲率（中等偏小的 $\phi_2 > 0$），即可将发散光束汇聚并达到系统所需的焦距；
- **优化器的偷懒路径**：拉长空气间隔 $d$，无需采用昂贵的高折射率特殊玻璃或复杂的透镜弯曲（Bending），即可在不损失系统总光焦度的前提下彻底消除 Petzval 场曲。

### 2.2 规避陡峭曲率引发的高级球差 (High-Order Aberration Evasion)
- 透镜三阶球差正比于光线孔径角和表面偏转角：$W_{040} \propto y^4 \phi^3$。
- 在紧凑镜头中，单个透镜承担的光折射角度大，曲率半径极小（陡面）。光线在折射界面入射角 $i$ 较大时，Snell 定律非线性项会激发极其严重的 5 阶和 7 阶高级球差。
- 当透镜间距拉开后，光线传播空间充裕，优化器可以利用长行程平缓弯折光线，将各透镜表面的偏转角减到最小，从而轻松避开高级像差。

### 2.3 利用光阑移动效应 (Stop Shift Leverage) 操控离轴像差与畸变
离轴像差（彗差、像散、畸变）高度取决于主光线高度 $\bar{y}$。间隙 $d$ 使得主光线在后组透镜上产生显著的偏轴投影高度：
$$\Delta \bar{y} = d \cdot \bar{u}$$
- 在 **F-Theta 扫描透镜**中，系统必须产生精准的桶形负畸变（像高满足 $y' = f \theta$ 而非 $y' = f \tan\theta$）。超长空气隙为优化器提供了巨大的光臂杠杆，使其能够仅凭极平缓的球面后组透镜自由合成该负畸变。
- 在远心系统中，全视场主光线在像面垂直入射（$\text{CRA} \le 1.0^\circ$）。若后组透镜距离主光阑过近，必须具备极大的偏转力；拉大空气间隔相当于放大了光学杠杆，使远心校正变得极其容易。

### 2.4 工业制造与机械装配边界 (Optomechanical Manufacturing Realities)
1. **偏心与倾斜敏感度的力臂放大效应 (Lever Arm Effect)**：
   镜片在镜筒内的机加工倾斜误差 $\theta_{\text{tilt}}$ 会随空气间隔 $d$ 线性放大为横向光轴位移：
   $$\delta = d \cdot \theta_{\text{tilt}}$$
   若 $d = 80\text{ mm}$，仅 1 弧分（约 0.3 mrad）的装配倾斜就会在下一透镜表面产生高达 **$24\,\mu\text{m}$** 的横向离轴，导致灾难性的像散非对称性与视场倾斜；若控制在 $d \le 8\text{ mm}$，离轴量仅 **$2.4\,\mu\text{m}$**，完全落在常规制造容差内。
2. **镜筒长径比与加工刚度失衡**：
   镜筒深孔单点车削的深径比应控制在 $L / D \le 2.5:1$。过长的镜筒会导致车刀杆刚度不足产生颤振，内孔两端各镜座同轴度无法保证达到 $< 3\,\mu\text{m}$。
3. **环境温度失焦 (Thermal Defocus)**：
   铝合金镜筒（$\text{CTE} \approx 23 \times 10^{-6}/\text{K}$）与玻璃（$\text{CTE} \approx 5 \sim 9 \times 10^{-6}/\text{K}$）存在巨大线膨胀失配。超长空气隙由长段铝材支撑，温变 $\Delta T$ 时轴向尺寸漂移巨大：$\Delta d = d \cdot \alpha_{\text{barrel}} \cdot \Delta T$，导致严重的离焦热漂移。
4. **后组口径膨胀与成本暴增**：
   发散光束经过大间距后口径扩大数倍，导致后组透镜毛坯成本和磨边难度指数级上升。

### 2.5 空气间隔量化设计矩阵 (Quantitative Spacing Matrix)

| 透镜通光孔径 $\phi$ | 推荐内部中心空气隙 $t_c$ | 边缘空气净空间隔 $t_e$ | 隔圈径向壁厚 $W_{\text{spacer}}$ | 镜筒单边跑合间隙 $\Delta r$ | 镜筒单段长径比 $L/D$ |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **$\phi \le 15\text{ mm}$** | 0.8 ~ 3.0 mm | $\ge 0.6\text{ mm}$ | 1.0 ~ 1.5 mm | 5 ~ 10 $\mu\text{m}$ | $\le 3.0$ |
| **$15 < \phi \le 35\text{ mm}$** | 1.5 ~ 6.0 mm | $\ge 0.8\text{ mm}$ | 1.5 ~ 2.2 mm | 8 ~ 15 $\mu\text{m}$ | $\le 2.5$ |
| **$35 < \phi \le 60\text{ mm}$** | 2.5 ~ 10.0 mm | $\ge 1.2\text{ mm}$ | 2.0 ~ 3.5 mm | 12 ~ 25 $\mu\text{m}$ | $\le 2.0$ |
| **$60 < \phi \le 120\text{ mm}$** | 4.0 ~ 15.0 mm | $\ge 1.8\text{ mm}$ | 3.5 ~ 6.0 mm | 20 ~ 40 $\mu\text{m}$ | $\le 1.8$ |

---

## 3. 高级像差平衡与折衷艺术 (Aberration Balancing & Trade-offs)

### 3.1 初级（3阶）与高级（5阶/7阶）像差的相互抵消
高水平光学设计师绝非追求所有表面的像差均为零，而是追求**全系统总和像差在孔径与视场全域内的最小极值波动**：
1. **球差平衡原则 (Marginal vs. Zonal Spherical)**：
   - 纵向球差曲线在孔径全开区（$y=1.0$）通常表现为过校正（正球差），在带区（$y=0.707$）表现为欠校正（负球差）；
   - 最优平衡点：使边缘光线球差与高斯焦点重合（$LA_{1.0} = 0$），此时带区最大负球差通常位于 $0.707$ 处，其量值满足 Rayleigh 四分之一波长准则；
   - 衍射极限制冷时，使边缘波前像差 $W_{040} = - W_{060}$（3阶与5阶等量反向），此时最佳焦面处的净残余波前减小到原来的 $1/16$。
2. **像散人为分离平衡场曲 (Astigmatic Splitting)**：
   - Petzval 场曲是系统材料折射率和光焦度的内秉属性。若透镜片数有限无法彻底拉平 Petzval 弯曲，专家通常故意引入负像散；
   - 使得切线焦面（Tangential）与矢状焦面（Sagittal）跨在平面传感器两侧：$x_t = 3 x_p + x_{\text{ast}}$，$x_s = x_p - x_{\text{ast}}$；
   - 将弥散斑最小的“最小弥散圆（Circle of Least Confusion）”精确锁定在平坦检测器平面上。

### 3.2 二级光谱消除与反常相对部分色散玻璃运用
1. **二级光谱的物理极限定律**：
   标准双胶合消色差透镜仅消除 F 线（486 nm）与 C 线（656 nm）的色差，其中间 d 线（587 nm）的残余色差为：
   $$\Delta f_{d-F} = - \frac{P_{1} - P_{2}}{V_{1} - V_{2}} \cdot f \approx - \frac{f}{2000}$$
2. **复消色差（Apochromat）黄金选型法则**：
   - 消除二级光谱必须满足：$\frac{P_1 - P_2}{V_1 - V_2} = 0$，即两块玻璃在 Abbe 图上的相对部分色散偏离标准线（Abnormal Partial Dispersion $\Delta P_{g,F} \ne 0$）；
   - **反常色散玻璃的唯一正确位置**：必须放置在**边缘光线高度 $y$ 最大的正透镜**上（如系统第一或第二片凸透镜）！
   - 选用材料：萤石（$\text{CaF}_2$）、CDGM H-FK61 ($V_d=81.6$)、Schott N-PK52A。
   - 若将昂贵的 ED 玻璃置于光阑附近或光线高度极小的负透镜上，对二级光谱的抑制作用几乎衰减为零，属于严重的低级设计失误。

### 3.3 宽温区光学无热化 (Optothermal Athermalization)
环境温度变化引起玻璃折射率漂移（$dn/dt$）、曲率半径改变（CTE 膨胀）以及铝镜筒长度改变（$\alpha_{\text{barrel}} \approx 23 \times 10^{-6}/\text{K}$）。
1. **单透镜光焦度温度系数 $\gamma$**：
   $$\gamma = \frac{1}{f} \frac{df}{dt} = \alpha_{\text{glass}} - \frac{1}{n - 1} \frac{dn}{dt}$$
2. **无热化三联方程组 (Athermal Achromat Equations)**：
   同时消除像差、色差与热差需解矩阵：
   $$\begin{cases}
   \sum_{i=1}^k \phi_i = \Phi_{\text{total}} & \text{(总光焦度)} \\
   \sum_{i=1}^k \frac{\phi_i}{V_i} = 0 & \text{(消初级色差)} \\
   \sum_{i=1}^k \phi_i \gamma_i = - \alpha_{\text{barrel}} \cdot \Phi_{\text{total}} & \text{(消除热离焦)}
   \end{cases}$$
   设计时优先利用正透镜正热漂与负透镜负热漂的自抵消，优选低 $dn/dt$ 的冕牌玻璃（如 H-K9L、N-BK7）。

---

## 4. 工业光学玻璃实用选型与制造友好性 (Industrial Glass Selection & DFM)

严禁在未核实加工性能的情况下随意选用冷僻玻璃。应优先从 CDGM（成都光明）与 Schott（肖特）的**首选/常备库存玻璃目录 (Preferred Glass Catalogs)** 中选择：

### 4.1 工业首选玻璃核心清单 (Preferred Materials)

| 类型与功能 | CDGM 首选牌号 | Schott 首选牌号 | 折射率 $n_d$ | 阿贝数 $V_d$ | 价格乘数 | 典型用途 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **标准低色散冕牌** | **H-K9L** | **N-BK7** | 1.5168 | 64.2 | 1.0x (基准) | 基础正透镜、保护窗、棱镜、平场镜 |
| **高性价比重火石** | **H-ZF4A** | **N-SF11** | 1.7283 | 28.3 | 1.3x | 标准双胶合负透镜、消色差配对 |
| **致密火石 (低成本)** | **H-ZF1** | **N-SF1** | 1.6475 | 33.8 | 1.2x | 中等色散色差校正 |
| **高折射率镧系火石** | **H-ZLaF50D** | **N-LASF44** | 1.8081 | 46.6 | 2.5x | 广角镜头前组、压制 Petzval 场曲 |
| **高折射率镧系冕牌** | **H-LaK53A** | **N-LAK9** | 1.6910 | 54.8 | 2.0x | 大孔径双高斯物镜、减小高级球差 |
| **超低色散 ED 玻璃** | **H-FK61** | **N-FK51A** | 1.4970 | 81.6 | 5.0x | 消除二级光谱（复消色差物镜第一正透镜） |
| **高透红外/激光波段** | **H-QK3L** | **N-PK51** | 1.4875 | 70.4 | 1.5x | 激光加工、红外准直透镜 |

### 4.2 玻璃冷加工与环境可靠性五大禁忌
1. **耐磨度 ($F_A$ / $A_H$)**：
   - 耐磨度 $< 60$ 的玻璃（极软玻璃）在抛光与超声波清洗时极易划伤或麻面；耐磨度 $> 180$ 的玻璃（极硬高镧玻璃）加工切削效率极低，报废率高。
2. **耐酸性与抗水斑性 ($S_R / F_R / C_R$)**：
   - 严禁在**外露第一面或最后一面**使用耐酸级为 4 或 5 的易腐蚀玻璃（如 P-SK57, N-PK52A，受空气湿度和指纹汗液侵蚀会发生表面蓝斑雾化）。外露面必须选用耐水抗酸 1 级材料（如 H-K9L）。
3. **热冲击敏感度 (Thermal Shock Fragility)**：
   - 重镧系玻璃膨胀系数较大且导热率低，镀膜烘烤时升温/降温速率严禁超过 $2^\circ\text{C}/\text{min}$，否则透镜直接炸裂。
4. **应力双折射与气泡度**：
   - 偏振光路与高功率激光系统，玻璃气泡度等级必须达到 $\le B0$，应力双折射必须达到 $\le 1$ 级（光程差 $\le 5\text{ nm/cm}$）。

---

## 5. 可制造性、可测性与公差低敏感设计 (DFM, Testability & Desensitization)

### 5.1 检验样板 (Test Plate) 匹配与曲率陡度比
- 球面透镜加工通常采用光学检验样板通过等厚干涉条纹（牛顿环）检验面型。
- **陡度比红线**：
  $$|R| \ge 1.2 \times \text{Semi-Diameter} \quad (\text{优选 } |R| \ge 1.5 \times \text{Semi-Diameter})$$
  严禁出现 $|R| \le 0.8 \times \text{Semi-Diameter}$ 的“深碗状”超陡曲面！这种曲面不仅无法用标准干涉仪打光测量，且边缘包角接近半球，镀膜机行星夹具无法均匀沉积膜层，边缘反射率极高。

### 5.2 入射角控制与公差钝化 (Angle of Incidence AOI Desensitization)
根据 Warren Smith 与 Fischer 的公差灵敏度理论，透镜对装配倾斜和偏心的像质衰退敏感度与光线在该表面的**偏折角 $\delta = I - I'$ 和入射角 $I$ 的平方成正比**：
$$\text{Tolerance Sensitivity} \propto \sum_{\text{surfaces}} (n' - n)^2 \cdot I^2 \cdot y$$
- **专家降敏设计法则**：
  1. 在评价函数中监控全视场最大入射角（利用操作数 `RAID` 或 `RAIX`），严格压制单面入射角不超过 $45^\circ$（最好 $\le 30^\circ$）；
  2. 若某单片透镜承担了过大的偏转角 $\delta$，必须**一分为二（Element Splitting）**，将单片大偏角分解为两片透镜的平缓折射，瞬间使公差敏感度下降一个数量级。

### 5.3 倒角、机械通光孔径与夹持外圆余量
1. **有效通光孔径 (Clear Aperture CA) 与外圆直径 ($D_{\text{mech}}$)**：
   $$D_{\text{mech}} \ge \text{CA} + 2.0\text{ mm} \quad (\text{小透镜至少 } \ge \text{CA} + 1.2\text{ mm})$$
   必须留出至少 $0.8 \sim 1.5\text{ mm}$ 的环形平坦基底面（Flat Land），供隔圈和压圈可靠刚性贴合，严禁将透镜光洁光学表面直接压在金属斜倒角上。
2. **保护倒角 (Protective Chamfer)**：
   所有凹面和凸面边缘必须标注 $0.2 \sim 0.5\text{ mm} \times 45^\circ$ 保护倒角，杜绝崩边（Chipping）及产生刀口效应。
3. **厚径比 (Aspect Ratio)**：
   中心厚度与直径比必须满足：$CT / D \ge 0.08$（优选 $0.10 \sim 0.15$）。严禁制造 $CT < 1.0\text{ mm}$ 或 $CT/D < 0.05$ 的薄片透镜，否则在上盘抛光时透镜受应力变形，下盘后立即弹回产生严重不规则像散。

---

## 6. 非球面 (Aspheric Surface) 专家引入规范

非球面拥有强大的高阶像差校正能力，但其加工（金刚石单点车削 SPDT、精密玻璃模压 PGM、磁流变抛光 MRF）和检测成本是球面的数倍至十倍。

### 6.1 引入非球面的准则
- **坚决用球面**：中低孔径（$F/\# \ge 3.5$）、对重量尺寸不敏感的工业镜头，依靠增加 1~2 片廉价球面透镜平衡像差，杜绝滥用非球面。
- **必须引入非球面**：大口径极轻量化系统（如手机镜头、潜望模组、激光大口径扩束镜、F-1.0 超快光学镜头、极低畸变 F-Theta 扫描物镜）。

### 6.2 非球面表面位置黄金法则
- **靠近光阑（Pupil-Near Surface）**：此处边缘光线高度 $y$ 极大，主光线高度 $\bar{y}$ 接近 0 $\implies$ **专门校正轴上球差与大孔径彗差**；
- **远离光阑/靠近像面（Field-Near Surface）**：此处主光线高度 $\bar{y}$ 极大，边缘光线收敛 $\implies$ **专门校正畸变、像散与视场弯曲**。

### 6.3 偶次非球面（Even Asphere）阶数释放与波纹抑制
偶次非球面面形方程：
$$z(r) = \frac{c r^2}{1 + \sqrt{1 - (1+k) c^2 r^2}} + \alpha_1 r^2 + \alpha_2 r^4 + \alpha_3 r^6 + \alpha_4 r^8 + \dots$$
1. **严禁同时放开高阶系数**：
   - **Step 1**：仅优化二次曲面圆锥常数 $k$（Conic）；
   - **Step 2**：若残余像差不足，仅解冻 4 阶项 $\alpha_2$（$r^4$）；
   - **Step 3**：仅在极端大孔径带区存在残余球差时，谨慎解冻 6 阶项 $\alpha_3$（$r^6$）；
   - **Step 4**：严禁无约束优化 8 阶、10 阶及以上系数！一旦高阶多项式符号交替（如 $+r^4, -r^6, +r^8, -r^{10}$），会在透镜表面诱发肉眼难以察觉但干涉仪极为敏感的**高频环状空间微波纹（Gull-wing Inflexion & Ripple）**，导致光斑衍射耀斑暴增、MTF 中频严重下陷，且模具根本无法抛光。
2. **拐点与斜率检查**：
   使用非球面必须在 Zemax 中运行 `Surface Sag` 与 `Surface Slope` 分析，确认一阶导数和二阶导数单调平滑，不存在局部反向凹陷拐点。

---

## 7. 评价函数 (Merit Function) 构造专家法则与分阶段优化流

### 7.1 核心操作数分类配置矩阵

| 分类 | 常用操作数 | 物理含义与专家控制要点 |
| :--- | :--- | :--- |
| **一阶与外形控制** | `EFFL` | 系统有效焦距（赋予高权重 50.0~100.0，锁定系统基础倍率） |
| | `TOTR` | 镜头光学总长（严格限制最长机械包络） |
| | `TTHI` | 组元间总叠层厚度（控制第一面玻璃至最后一面玻璃总长） |
| | `BFL` / `CTLT` | 后截距/单段中心厚度上限（避免后截距跑飞或干涉） |
| | `EXPP` / `ENPZ` | 出瞳/入瞳位置（匹配探测器 CRA 或激光振镜中心） |
| **装配与制造边界** | `MNCG` / `MXCG` | 玻璃中心厚度下限/上限（通常 $1.2 \le CT \le 12.0\text{ mm}$） |
| | `MNEG` / `MXEG` | 玻璃边缘厚度下限/上限（严格控制 $ET \ge 1.0\text{ mm}$ 杜绝刀口） |
| | `MNCA` / `MXCA` | 空气中心厚度下限/上限（内部空气隙严格限制 $\le 12.0\text{ mm}$） |
| | `MNEA` / `MXEA` | 空气边缘厚度下限/上限（边缘净空 $\ge 0.8\text{ mm}$ 防止镜片边缘相撞） |
| **单项几何像差** | `SPHA` / `SPH4` | 3阶/5阶球差（轴上大孔径微调） |
| | `COMA` | 彗差（非对称视场光斑修整） |
| | `ASTI` / `FCUR` | 像散与场曲（大视场平衡平坦像面） |
| | `DIST` / `DISG` | 畸变百分比（F-Theta 扫描透镜使用专用公式或 `REAY` 替代） |
| | `AXCL` / `LACS` | 轴向色差与横向垂轴色差（双波段/宽波段色差平衡） |
| **光线偏折与入射角**| `RAID` / `RAIX` | 指定面上的入射角度（控制最大入射角 $< 45^\circ$，实现公差钝化） |
| | `POWR` | 单个表面或镜片光焦度（避免单片承担过大光折射力） |

### 7.2 专家级四阶段递进优化法 (Four-Stage Progressive Optimization)

```mermaid
graph TD
    S1[Stage 1: 拓扑架构与一阶光焦度冻结] --> S2[Stage 2: 几何 RMS Spot 初修与边界硬约束]
    S2 --> S3[Stage 3: 玻璃代换 & 像差/色差高级精修]
    S3 --> S4[Stage 4: 衍射 RMS Wavefront & Hammer 深度寻优]
```

- **Stage 1: 拓扑架构与一阶参数锁定**
  - 使用求解器（Solve: Marginal Ray Angle, F-Number, Pickup）保持系统基本焦距和共轭对准；
  - 仅解冻少数核心曲率半径，验证光线能够全部平顺穿透且无全反射（TIR）。
- **Stage 2: 几何像差初修 + 严格光机边界**
  - Merit Function Wizard: `RMS Spot Size` + `Centroid`, Ring=3, Arm=6；
  - **同步写入全部光机边界硬约束**：`MNCA >= 0.5`, `MXCA <= 12.0`, `MNEA >= 0.8`, `MNCG >= 1.2`, `MNEG >= 1.0`, `TTHI <= MaxBarrel`；
  - 解冻全部曲率半径与内部厚度，执行 DLS 阻尼最小二乘法优化；在此阶段强行遏制优化器拉伸空气间隔的倾向。
- **Stage 3: 真实玻璃替代与非球面/高级像差微调**
  - 将虚拟模型玻璃（Model Glass）利用替代工具替换为 CDGM 或 Schott 常用优先推荐玻璃；
  - 检查二次光谱与横向色差，若有需要，在最大边缘光线处引入 ED 玻璃（H-FK61）；
  - 若系统孔径或体积极为严苛，在关键表面引入 Even Asphere（先仅开 $r^4$ 项）。
- **Stage 4: 衍射波前微调与公差钝化 (Diffraction & Hammering)**
  - 当弥散斑 RMS 半径接近艾里斑（Airy Disk）时，将 Merit Function Wizard 切换为 `RMS Wavefront` + `Centroid`, Ring=5, Arm=8；
  - 加入表面入射角操作数 `RAID` 抑制过陡偏折；
  - 运行 Hammer 全局微调寻找深坑局部极小值，锁定最终设计。

---

## 8. 复杂结构与多镜组/模块化系统设计工程规程 (Multi-Group & Modular Optical Engineering SOP)

在现代激光扫描显微镜（共聚焦/双光子）、高精度光学中继（Relay）、内窥镜、微纳投影以及航测遥感等复杂系统中，光路均由**多个相对独立但紧密协作的子光学系统（如：扫描镜 + 中间像面 + 筒镜 + 显微物镜）**串联构成。此类系统绝不能当作单镜头进行一锅端盲目优化，必须执行严格的模块化工程 SOP。

### 8.1 三大核心接口解耦契约 (The 3 Decoupling Contracts)

1. **光瞳共轭与放大率契约 (Pupil Conjugation Contract)**：
   - 振镜偏转转轴中心（系统物理光阑面）必须**严格光学共轭**于物镜后焦面（BFP / 入瞳面）；
   - 根据拉格朗日不变量，光瞳放大率严格满足：
     $$M_{\text{pupil}} = \frac{f_{\text{tube}}}{f_{\text{scan}}} = \frac{D_{\text{BFP}}}{D_{\text{galvo}}}$$
   - **工程红线**：光瞳若发生轴向漂移，振镜扫描时光束将在物镜后焦面发生横向走位（Pupil Walking），导致边缘视场发生高达 40%~60% 的严重几何渐晕（Vignetting / Shading）。
2. **中间像面与双远心契约 (Intermediate Image & Double Telecentricity Contract)**：
   - **扫描透镜像方远心**：在全扫描视场范围内，扫描透镜聚焦在中间像面的主光线入射角（CRA）必须 $\le 0.5^\circ$；
   - **筒镜物方远心**：筒镜必须以平行的主光线姿态（CRA $\le 0.5^\circ$）接收中间像面的发散光束；
   - **中间像面自洽独立性**：中间像面本身必须是独立的平场（Petzval 消除）且接近衍射极限（RMS 波前像差 $\le 0.04\lambda$），**严禁在中间像面遗留巨大畸变/场曲并指望后组反向抵消！**
3. **无限远准直空间契约 (Infinity Space Contract)**：
   - 筒镜出射进入物镜的光束必须是**绝对平行准直光（倾角 $\theta \le 0.001^\circ$）**；
   - 保证在该空间内自由插入二色镜、滤光片时，不引入任何附加球差与离焦。

### 8.2 工业界标准五阶段闭环工作流 (Standard 5-Stage Modular Workflow)

```mermaid
graph TD
    A["Stage 1: 一阶高斯拓扑与拉格朗日不变量切分 (Paraxial Layout)"] 
    --> B["Stage 2: 像差与公差预算切分 (RSS 方和根准则)"]
    B --> C1["Stage 3A: 扫描透镜离线自洽独立设计"]
    B --> C2["Stage 3B: 筒镜离线自洽独立反向设计"]
    C1 --> D["Stage 4: 理想近轴透镜 (Paraxial Lens) 隔离替代测试"]
    C2 --> D
    D --> E["Stage 5: 阶梯式四步联调释放法 (全锁定 -> 仅调空气距 -> 局部阻尼微调 -> 波前平衡)"]
```

1. **Stage 1 (一阶规划)**：严禁盲目插透镜，先用 Python/Excel 算定 $f_{\text{obj}}$、$D_{\text{BFP}}$、$D_{\text{galvo}}$、$M_{\text{pupil}}$，锁定 $f_{\text{scan}}$ 与 $f_{\text{tube}}$。
2. **Stage 2 (预算切分)**：全系统波前像差 $\le 0.070\lambda$ 分配为：物镜 $\le 0.045\lambda$、扫描镜 $\le 0.035\lambda$、筒镜 $\le 0.030\lambda$、装配对准 $\le 0.030\lambda$。
3. **Stage 3 (离线自洽)**：扫描透镜、筒镜、物镜在各自独立文件里设计并达到衍射极限，中间像面与光瞳均达标。
4. **Stage 4 (近轴替代测试)**：联调前用理想近轴透镜（Paraxial Surface）替换其他模块，100% 隔离像差来源，精准定位单一模块残差。
5. **Stage 5 (阶梯式联调)**：全透镜表面 100% 锁定，仅释放组间机械空气距以消除共轭离焦，随后限制曲率浮动 $\pm 5\%$ 阻尼微调，最后锁定波前。

### 8.3 跨模块像差防代偿红线与评价函数“铁幕硬屏障” (The Operand Barrier Matrix)

- **物理机理**：严禁后组拿负球差抵消前组正球差！轴上看似为零，但离轴光束投影错位会激发出**巨额的三阶彗差（Coma）**，且使温漂与轴向公差敏感度暴增数千倍。
- **评价函数硬屏障矩阵清单**：
  - `EFLA Surf_start Surf_end`：分段锁死扫描透镜和筒镜的独立有效焦距（Target = 标称值，Weight $\ge 100$）；
  - `REAA Surf_TL_Exit`：锁定筒镜出射边缘光线倾角为 $0.000^\circ$（Weight $\ge 1000$）；
  - `REAY Surf_Obj_Entrance`：锁定物镜入瞳光束半口径为 $D_{\text{BFP}}/2$（Weight $\ge 1000$）；
  - `RAID Surf_IIP`：锁定中间像面主光线入射角 $\le 0.5^\circ$（Weight $\ge 200$）；
  - `REAY Surf_BFP Field=Max Py=0`：锁定边缘视场主光线在物镜光瞳高度归零（消除光瞳走位，Weight $\ge 500$）；
  - `MXCA`：**强制单段内部空气间隙上限 $\le 8.0 \sim 12.0\,\text{mm}$（权重 500）**，彻底扼杀优化器通过拉长轴向空气间隙偷懒消除场曲的逃逸企图；
  - `MNEG`：**强制玻璃边缘厚度 $ET \ge 1.2 \sim 1.5\,\text{mm}$（权重 500）**，严禁刀口尖角与胶合面矢高崩穿（Sag Crossover）；
  - `MNEA`：**强制边缘空气净空 $\ge 0.8 \sim 1.0\,\text{mm}$（权重 200）**，预留机械隔圈支撑台阶。

### 8.4 DFM 面向制造与机械装配纪律 (DFM & Drop-in Assembly)

1. **单镜筒深径比**：单段镜筒深径比严格控制在 $L/D \le 2.0 \sim 2.5 : 1$。总长超标时必须分段独立制造，采用精密定位止口法兰（配合间隙 $< 5\,\mu\text{m}$）螺栓对接。
2. **边缘平直台阶 (Flat Land)**：透镜机械外径必须满足 $D_{\text{mech}} \ge \text{CA} + 2.0 \sim 3.0\,\text{mm}$，预留平直圆柱支撑面（宽度 $W \ge 0.8 \sim 1.5\,\text{mm}$）与 $0.3\text{mm}\times 45^\circ$ 倒角，**严禁曲面边缘与金属隔圈产生线接触**。
3. **模数化外径与单向直通装配**：同一镜筒内透镜统一采用标准系列外径（如 $\Phi 16.0\text{mm}, \Phi 25.4\text{mm}, \Phi 30.0\text{mm}$），采用单向直通精密落入式装配（Drop-in Assembly），保证装配同轴度 $< 1.5\,\mu\text{m}$。

### 8.5 多镜组全光束包络孔径核算与无渐晕装配准则 (Beam Envelope & Vignetting Clearance)

在 4f 扫描显微中继系统（振镜 + 扫描透镜 + 筒镜 + 显微物镜）中，最致命的机械与口径设计缺陷是**筒镜处光线溢出（Spillover / Vignetting）**。

#### 1. 筒镜处全视场光束包络解析公式
当扫描透镜满足像方远心（$CRA \approx 0^\circ$）时，全视场在筒镜入口处的光束最大半口径由两部分合成：
- **主光线高度**（由扫描角和扫描镜焦距决定）：$y_{\text{chief}} = f_{\text{scan}} \cdot \tan\theta_{\text{scan}}$
- **边缘光线发散半径**（由中间像面 NA 和筒镜焦距决定）：$\Delta y = f_{\text{tube}} \cdot NA_{\text{inter}} = \frac{D_{\text{obj\_pupil}}}{2}$

因此，筒镜入口处全视场光束包络总直径为：
$$D_{\text{beam\_TL}} = 2 \cdot (y_{\text{chief}} + \Delta y) = 2 \cdot f_{\text{scan}} \cdot \tan\theta_{\text{scan}} + D_{\text{obj\_pupil}}$$

#### 2. 机械通光口径安全裕量红线
为保证边缘视场 $100\%$ 无渐晕，且避开镜片倒角、漆边和螺纹压圈遮挡，必须严格满足 $\ge 15\%$ 的机械安全余量：
$$CA_{\text{TL\_mech}} \ge \frac{D_{\text{beam\_TL}}}{0.85}$$

#### 3. 典型选型准则与焦距约束
- 若选用**工业标准 1 英寸（$\Phi 25.4\,\text{mm}$）**商用消色差透镜，机械压圈后的净通光口径通常为 $CA_{\text{mech}} \approx 21.0 \sim 21.5\,\text{mm}$；
- 当物镜入瞳 $D_{\text{obj\_pupil}} = 7.2\,\text{mm}$、扫描角 $\pm 8.4^\circ$（$\tan\theta = 0.1473$）时，允许的最大光束包络为 $0.85 \times 21.5 = 18.27\,\text{mm}$；
- 由此推导扫描透镜焦距红线：
  $$f_{\text{scan}} \le \frac{18.27 - 7.20}{2 \times 0.1473} \approx 37.5\,\text{mm}$$
- **工程结论**：
  - 若采用 1 英寸筒镜，扫描透镜焦距必须控制在 $f_{\text{scan}} \le 35 \sim 37.5\,\text{mm}$（对应筒镜 $f_{\text{tube}} = 70 \sim 75\,\text{mm}$）；
  - 若 $f_{\text{scan}} \ge 40\,\text{mm}$，筒镜处光束将逼近或超过 $19 \sim 22\,\text{mm}$，必须强制升级筒镜为 $\Phi 30\,\text{mm}$ 或 2 英寸（$\Phi 50.8\,\text{mm}$）大口径镜片；
  - **总长压缩红利**：将焦距由 $50/100\,\text{mm}$ 压缩至 $37.5/75\,\text{mm}$，4f 中继总长直接由 $418\,\text{mm}$ 降至 $\approx 275\,\text{mm}$，单举即可同时解决“光线溢出”与“总长过长”两大瓶颈！

---

## 9. 上机仿真前专家级红线自检清单 (Pre-Simulation Check Matrix)

在生成任何 Zemax 设计或点击优化之前，AI 与设计师必须逐项核对以下 17 条工程红线：

1. **[ ] 初始结构来源核查**：是否来自已验证的专利或经典教科书拓扑？（严禁盲目凭空生成曲率）。
2. **[ ] 模块化接口解耦契约**：多镜组系统是否明确定义了光瞳共轭位置、数值孔径充满度与中间像面远心度？
3. **[ ] 内部单段空气间隔限制**：除外置后截距与前置工作距外，任意单段镜片间空气中心厚度是否严格满足 $t_c \le 12.0\text{ mm}$（极限 $\le 15.0\text{ mm}$）？
4. **[ ] 镜组叠层总厚度比**：镜组玻璃与空气叠层总厚度是否满足 $L_{\text{barrel}} \le 0.35 \sim 0.6 \times \text{EFL}$？
5. **[ ] 镜筒深径比限制**：单段镜筒有效装配深度与内径之比是否 $\le 2.5:1$？
6. **[ ] 边缘厚度防刀口**：所有透镜边缘厚度是否均满足 $ET \ge 1.2\text{ mm}$（塑料模压 $\ge 0.8\text{ mm}$）？
7. **[ ] 边缘碰撞净空裕量**：所有相邻透镜在全视场边缘处是否有 $t_{\text{air-edge}} \ge 0.8\text{ mm}$ 的物理间隙，防止边缘相碰？
8. **[ ] 玻璃中心厚径比**：所有玻璃元件是否满足 $CT \ge 1.0\text{ mm}$ 且 $CT / D \ge 0.08$？
9. **[ ] 检验样板陡度比**：所有球面曲率半径是否满足 $|R| \ge 1.2 \times \text{Semi-Diameter}$，无无法测量的深凹面？
10. **[ ] 玻璃选型可制造性**：是否全部采用 CDGM 或 Schott 常用优先推荐目录玻璃？外露面是否避开了耐酸级差的软玻璃？
11. **[ ] 非球面高阶项截断**：非球面是否仅放开 4 阶和 6 阶？是否排除了 8 阶以上系数导致的波纹拐点？
12. **[ ] 偏折角公差钝化**：单表面主光线与边缘光线最大入射角是否控制在 $\le 35^\circ \sim 45^\circ$ 以内？
13. **[ ] 严禁跨组像差代偿**：系统是否存在后组拿巨额负球差抵消前组正球差的危险倾向？
14. **[ ] 近轴透镜隔离验证**：多镜组联调前是否已通过理想近轴透镜验证了单模块自洽性？
15. **[ ] 评价函数硬屏障完备性**：Merit Function 中是否已显式包含 `EFLA`, `REAA`, `REAY`, `RAID`, `MNCG`, `MNEG`, `MNCA`, `MXCA`, `MNEA` 操作数，彻底锁死优化器逃跑路径？
16. **[ ] 筒镜全光束包络口径核算**：筒镜入口全光束直径是否严格满足 $D_{\text{beam\_TL}} \le 0.85 \times CA_{\text{TL\_mech}}$（杜绝光束边缘切光溢出）？
17. **[ ] 便携探头总轨长包络合规**：手持/便携共聚焦探头全系统总长是否严格满足整机外壳包络预算（$\le 280\text{ mm}$）？

---

## 10. 光机协同设计、ISO 10110 加工图纸与 3D CAD (STEP) 输出规范 (Optomechanics & SolidWorks MCP Linkage)

光学设计绝不仅停留在数学曲率与光线追迹，最终的交付物必须是**可制造的光学加工工程图纸 (ISO 10110 Element Drawings)** 与 **可装配的 3D CAD 实体模型 (STEP / IGES)**，以实现与机械设计软件（如 SolidWorks）的无缝闭环联动。

### 10.1 3D CAD (STEP) 实体导出规范
- **必须导出实体 (Solid Body)**：
  - 调用 `zemax_export_cad(surfaces_as_solids=True)`。
  - 在机械 CAD（如 SolidWorks）中，只有实体模型才能进行布尔剖切、自动质量属性（重心/转动惯量）核算，以及镜座与镜筒止口（Step Bore）的求交开槽；
  - 严禁导出单张曲面片（Surface Sheets），这会导致机械工程师无法在 SolidWorks 中对其赋予材料属性或建立装配配合（Mates）。
- **光线实体化与机械干涉诊断**：
  - 开启 `export_rays=True` 时，Zemax 会将边缘光线（Marginal Rays）和主光线（Chief Rays）作为 3D 几何线实体写入 CAD 模型；
  - 机械工程师导入 SolidWorks 后，可直接运行 `check_assembly_clearance`，直观检查光束包络是否与金属隔圈内孔或镜筒内壁发生切光碰撞。

### 10.2 ISO 10110 标准光学加工图纸规范
调用 `zemax_export_optical_drawing` 时，系统将为每一个透镜元件输出两项资产：
1. **尺寸公差与技术条件说明书 (`iso10110_drawing_element_X.md`)**：
   - **几何公称与装配台阶**：曲率半径 $R$、机械外径 $\varnothing_{\text{OD}}$（按 H7/g6 单向落入装配公差标注）、中心厚度 $CT$、边缘厚度 $ET$（杜绝刀口尖角）、平直安装面（Flat Land）宽度、全周保护倒角（$0.3 \sim 0.5\,\text{mm} \times 45^\circ$）。
   - **ISO 10110 标准技术公差框**：
     - `0/` **应力双折射 (Stress Birefringence)**：精密级 $\le 5\,\text{nm/cm}$；激光级 $\le 2\,\text{nm/cm}$；
     - `1/` **气泡与杂质 (Bubbles & Inclusions)**：精密级 `1/ 3x0.16`；
     - `2/` **材料条纹与光学均匀性 (Inhomogeneity & Striae)**：精密级 `2/ 1; 2`；
     - `3/` **面形公差 (Surface Form)**：光圈数与矢差 $N / \Delta N$（如 `3/ 3/1(0.5)`，RMS 波前差 $\le 0.05\,\mu\text{m}$）；
     - `4/` **偏心与倾斜偏角 (Centering & Wedge Angle)**：精密级 $\le 1'$（一弧分以内）；
     - `5/` **表面瑕疵与疵病 (Surface Imperfection)**：Scratch-Dig 40-20（`5/ 3x0.16; L 1x0.01`）；
     - **镀膜要求**：增透宽带膜 BBAR（$400 \sim 700\,\text{nm}, R_{\text{avg}} < 0.5\%$）。
2. **2D 截面工程标注图 (`drawing_element_X.png`)**：
   - 绘制剖面玻璃填充、中心光轴、有效通光孔径（CA）、机械安装台阶与曲率标注。

### 10.3 SolidWorks MCP 深度联动桥接流
通过调用 `zemax_export_prescription_for_cad`，系统将 Zemax 当前光学系统直接翻译为 SolidWorks MCP 专属的一键建模 Payload：

```mermaid
flowchart LR
    Zemax["Zemax OpticStudio MCP"] -- "zemax_export_cad" --> STEP["output/optical_assembly.step"]
    Zemax -- "zemax_export_prescription_for_cad" --> JSON["output/solidworks_prescription.json"]
    Zemax -- "zemax_export_optical_drawing" --> Drawings["output/drawings/ (ISO 10110)"]
    
    STEP --> SW_Open["SolidWorks MCP: open_solidworks_document"]
    JSON --> SW_Build["SolidWorks MCP: build_system_from_prescription"]
    JSON --> SW_Spacer["SolidWorks MCP: create_3d_lens_spacer"]
    JSON --> SW_Ring["SolidWorks MCP: create_3d_retaining_ring"]
    JSON --> SW_Barrel["SolidWorks MCP: create_3d_lens_barrel"]
```

1. **透镜 3D 实体生成**：将 `surfaces` 数组传入 SolidWorks MCP 的 `build_system_from_prescription`，自动拉伸回转生成每个单镜片的 `.sldprt` 文件；
2. **机械隔圈生成**：直接根据 `spacing_rings` 列表的 `inner_diameter_mm`、`outer_diameter_mm`、`length_mm` 调用 SolidWorks MCP 的 `create_3d_lens_spacer`；
3. **前端锁紧压圈生成**：根据 `retaining_ring` 数据调用 SolidWorks MCP 的 `create_3d_retaining_ring`；
4. **阶梯镜筒建模**：根据 `barrel_specification` 的阶梯内孔直径与深度列表，调用 SolidWorks MCP 的 `create_3d_lens_barrel`，实现一键光机模型自动装配！



---

## 11. 行业行为规范与注意事项（联网检索汇总）

本节汇总 Edmund Optics、Avantier、Ansys Zemax 官方文档、Shafer 经典论文（JOSA 54:879, 1964）
与 Proton Optics 设计流程等来源中的**行业行为规范**，并说明其在 MCP 中的落地位置。
凡标 ⛔ 者为**红线**（违反即视为设计无效）；标 ⚠️ 者为**成本/工序风险**（不阻断，但必须记录）。

### 11.1 反射式与折叠光路（Czerny-Turner 失败教训）

⛔ **折叠镜绝不可用裸 CoordinateBreak 手搓。**
CoordinateBreak 只旋转局部坐标轴，**不会反转光束传播方向**。真正实现折叠必须
`CB(θ) → MIRROR → CB(-θ)`，并且**镜面之后所有面（含像面）的厚度取负、曲率半径变号**，
直到遇到下一次反射为止。这正是 `RunTool_AddFoldMirror` 内部做的事；手搓 CB 倾角会得到一个
"看起来折了、实际直穿" 的布局——.zmx 可以正常保存、可以正常打开，但像面永远不收敛。

- MCP 落地：`core/quality_gates.py::check_fold_sign_consistency`（奇数次反射后出现正厚度即告警）；
  SOP 2.7；工具 `zemax_add_fold_mirror` / `zemax_add_scan_mirror`。
- 平面折叠镜**不需要 decenter**。decenter 只属于离轴使用的镜面，是公差成本项，必须显式论证。

⛔ **光栅必须是 `DiffractionGrating` 面型 + Par1=线/µm + Par2=级次；反射式光栅 Material=MIRROR。**
Comment 写 "grating" 的 Standard 面只是一个平面镜：**整个光谱仪变成单点成像**，文件完全合法，
没有任何报错。Zemax **不建模光栅效率**，效率假设必须另行声明。

- MCP 落地：`check_grating_surface`；参数别名 `{"lines_per_um": 1, "order": 2}`；SOP 2.7。

⛔ **反射式/倾斜/偏心光阑系统必须开启 Real Ray Aiming。**
当 CoordinateBreak 位于光阑之前时，近轴入瞳已经**不是**真实入瞳，各视场的光束全部错位而无任何提示。

- MCP 落地：`check_*` 与 `OpticalRuleCheck.validate_system` 的 "Ray Aiming for Tilted/Decentered Stop" 规则。

### 11.2 可制造性红线（Edmund Optics DFM / Karow 2004）

| 项目 | 判据 | 级别 |
|---|---|---|
| 边缘厚度 | 在**净口径 +1 mm** 的直径处评估，ET ≥ 0.7 mm | ⛔ |
| 中心比 | D:CT > 10:1 成本上升；> 15:1 显著劣化 | ⚠️ |
| Karow 定心因子 | Z = \|D1/R1 + D2/R2\| > 0.56 才能自动钟罩定心 | ⚠️ |
| 同轴度余量 | 同号半径时 \|R1−R2∓CT\| > 2 mm | ⚠️ |
| 半球面 | \|R\| ≤ 0.7 × D（抛光模具无法均匀接触边缘） | ⚠️ |
| 近平面 | 矢高 ≤ 100 µm（无法用样板检测半径） | ⚠️ |
| 叶片/锐边 | ET ≤ 0 时两曲面自交，几何上不成立 | ⛔ |

> 关键认知：**光学软件不会告诉你一个设计做不出来**（"Optical software does not warn that a design
> is impossible to make"）。上述判据必须在软件之外显式检查。

- MCP 落地：`check_manufacturability`（保存门禁告警）+ `OpticalRuleCheck` 的
  Karow / D:CT / 同心度 / 半球 / 近平面规则 + `zemax_validate_design_rules` 审计输出。

### 11.3 成本与公差工程

- D:CT < 10:1 属常规；机械直径 ≈ 净口径 + 3 mm（或放 10%~20%）。
- 玻璃相对成本（以 BK7 = 1 计）：SF11 ≈ 5，LaSFN30 ≈ 25 —— 选玻璃要计成本，不只是折射率。
- 双凸单透镜最省事；**每个元件都要给公差**，再根据灵敏度分析只对敏感项收紧。
- 抛光通常低配（面型偏松），等效**光焦度公差被折半**，不要重复计入。
- 公差等级参考（Avantier）：直径 100/25/6 µm，中心厚 200/50/10 µm，半径 0.2%/0.1%，
  同轴度 Class 1/2 = 0.1/0.05 mm。Ansys 默认中心厚公差 0.2 mm。

### 11.4 公差分析与装配顺序

- **公差叠加必须按装配顺序**：后装元件的倾斜/偏心叠加在前序误差之上，逐级累积。
- **蒙特卡洛的中心厚度分布是偏斜的**（真实研磨如此）；对称公差假设会高估合格率。
- 面型不规则度模型：50/50 或 100% 像散、或 Zernike；**Standard / Noll 与 Fringe 编号
  不通用**，报数据时必须声明用的是哪一套。
- 必须设置补偿器（后焦、像面倾斜）并给出足够的蒙特卡洛采样次数。

### 11.5 评价标准与像质判据

- 以 **MTF / RMS 波前误差 / Strehl** 判定，而不是"几何点列斑 vs 艾里斑"。
- 瑞利判据 λ/4 P-V；马雷夏尔判据 λ/14 RMS → Strehl ≈ 0.82；衍射受限 Strehl ≥ 0.8（λ/13.4）。
- 艾里斑半径 = 1.22·λ·F/#。
- 康拉迪二级光谱经验式 D²/10000λ。

### 11.6 评价函数边界操作数（强制）

⛔ 任何优化结果在采信之前，必须已布置边界操作数：

- 厚度：`MNCT` / `MXCT` / `MNET`
- 玻璃：`MNCG` / `MXCG` / `MNEG`
- 系统总长：`FTGT` / `FTLT`

（Sasian, *Getting Started with ZEMAX* §4.9.5）

### 11.7 光栅光谱仪（Czerny-Turner）专用公式

- 光路顺序：狭缝 → 准直镜 → 光栅 → 聚焦镜 → 探测器。
- 光栅方程：`d(sin i + sin θ) = mλ`。
- 固定偏向角配置：`2d·cos(Φ/2)·sin θ = mλ`。
- **Shafer 消彗差条件**（Shafer, Megill & Droppleman, JOSA 54:879, 1964）：

  ```
  sin I4 / sin I2 = (r4/r2)² · (cos³I4 / cos³I2) · (cos³i / cos³θ)
  ```

  在中心波长处消彗差；代价是像散增大，因此它是优化起点而非终点。
- 像散用 Coddington 方程：
  子午 `n′cos²I′/l′t = n·cos²I/lt + (n′cosI′ − n·cosI)/r`；
  弧矢 `n′/l′s = n/ls + (n′cosI′ − n·cosI)/r`。
- 探测器长度匹配：`f_focus = L·d·cosθ / (λ2 − λ1)`（L 为 CCD 总像素长度，d 为栅距）。
  先由探测器与光谱范围定焦长，而不是先定镜子再凑探测器。
- 球面镜球差上限：`WS(max) = ymax⁴/(8r³) ≤ λ/4`。
- 狭缝置于准直镜焦点（R/2）。
- 倒线色散 `dλ/dx = d·cosβ/(m·f)`；带通 = 狭缝宽度 × 倒线色散；
  分辨率 = 狭缝 ⊗ 像素 ⊗ 线扩散函数的 FWHM 卷积。
- 探测器倾斜可作为变量；LGL 用 Littrow 构型，另有 Fastie 平场条件。

- MCP 落地：`domain/zemax_rules.py` 的纯函数
  `grating_diffraction_angle_deg` / `reciprocal_linear_dispersion_nm_per_mm` /
  `spectral_bandpass_nm` / `detector_focal_length_mm` / `mirror_spherical_wavefront_waves` /
  `shafer_coma_free_angle_deg`。

### 11.8 设计流程（Proton Optics 十一阶段）

需求 → 初始结构 → 近轴 → 三级像差(Seidel) → 带约束优化 → 公差（灵敏度/蒙特卡洛/补偿器）
→ 杂散光 → 机械与热 → 镀膜 → 样机 → 量产。

> 流程顺序本身就是规范：**跳过公差分析的"完成"设计，不算完成。**

---

### 11.9 光机镜筒、精简螺纹与彩色 STEP AP214 交付规范

1. **热膨胀径向间隙预算（TCE Cold-Pinch Check）**：
   - 铝合金镜筒（`6061-T6`，$\alpha \approx 23.1\,\text{ppm/K}$）与低膨胀光学玻璃（如 `H-ZLAF50D` 等，低温收缩差约 $15 \sim 18\,\text{ppm/K}$）在 $-10^\circ\text{C} \sim +50^\circ\text{C}$ 温区下存在明显冷缩差异；
   - 必须在 `20°C` 标称孔径/外径公差下验算低温极限径向间隙，保证在最小孔径与最大镜片外径组合下低温不捏死（`cold_pinch == False`）。
2. **精简螺纹、单向落入一体止口与整壁隔圈原则（Integral Datum Shoulder vs Dual Retaining-Ring Threads）**：
   - **单向递减叠层采用镜筒一体后止口基准肩，单向递增叠层采用镜筒一体前止口基准肩**：当光学系统各片外径从前向后单调不增时，所有透镜与隔圈由镜筒前端开口单向直通落入装配，**取消冗余后端压圈 `RR2`**，直接在镜筒后段一次装夹 CNC 精车出**一体后止口基准肩 + DIN 509 F 型清根退刀槽**，仅在前端保留唯一 `RR1` 细牙螺纹压圈；对称地，当外径从前向后单调不减时由后端落入，采用**一体前止口基准肩 + 唯一后压圈 `RR2`**（`integral_front_shoulder`）；同时支持子镜组区间 `first_surface`/`last_surface` 与 `split_cemented=True` 独立光机总成建模；
   - **双向装配混径镜组才启用前后双压圈**：仅当中间元件外径大于前后元件、无法从单一方向落入时，才在前后两端沉孔区设置功能必需的 ISO 68-1 细牙压圈螺纹；
   - 严禁在镜筒外壁设置非功能性挂载螺纹或大螺距装饰螺纹，外镜筒保持平滑 `h6` 基准夹持面（`external_threads = []`）；
   - 内部隔圈（Spacer）必须保持完整支撑壁厚（Full Wall），严禁为追求所谓消杂散光而在薄壁隔圈上切削细小锯齿螺纹沟槽，防止车削振刀、毛刺与光学碎屑污染。
3. **混合外径、弯月口径与凹面支撑台**：
   - 弯月透镜通光口径与镜座孔径按前后表面通光半口径最大值 `max(front_sd, back_sd)` 判定，防止大外径凸面侧机械削边或被压圈压伤；
   - 混合外径叠层需采用阶梯隔圈（`allow_stepped_spacers=True`）衔接不同孔径；深凹面若平直支撑台窄，须给出可装配凹面平直台（Flat Land）校验。
4. **SolidWorks 2025 分色实体与纯 ASCII STEP AP214 门禁**：
   - 球面旋转草图采用 `Create3PointArc` 生成真实 `SPHERICAL_SURFACE`，禁止多段样条/折线近似；
   - 通过 `IBody2.MaterialPropertyValues2` 为镜片、隔圈、压圈与镜筒配置非纯白材质色，并以 `swStepAP=214` + `swStepExportAppearances=True` 导出带 `COLOUR_RGB` 的实体；
   - 所有导出的 `.step/.stp` 须经 `sanitize_and_validate_step_file` 清洗为纯 7-bit ASCII（清除系统 Locale 非法引号、`±16:00` 异常时区与本地绝对路径，检查无悬空 `#ID`），并通过 SolidWorks `LoadFile4`（关闭/开启 `3D Interconnect`）双模式回读及 `Body2.Check3 == 0` 零缺陷验证，结束时调用 `ExitApp()` 确保无残留后台进程。

---

### 11.10 凹凸面差异化支撑、3D 光线包络净空门禁与案例驱动自进化闭环

> **实践来源（Nikon 16×/0.50 5E5G 复盘）**：早期仅依赖通光口径 + 静态 2D 截面的机械建模方案，存在“对凸球面强加平直台阶导致破面”“隔圈 90° 刀口硬顶凸面”“Zemax 零余量 `DIAM` 导致变径隔圈 `SP3` 内孔剪切 `-0.235 mm` 边缘收敛光束”“换径台阶仅剩 `0.10 mm` 引发轴向公差挂台”等系统性风险。以下规则已固化为 `domain/zemax_rules.py` 与 `tools/solidworks_assembly_tools.py` 强制门禁。

1. **严格区分凹凸面支撑规则（Concave-Only Flat Land vs Convex Tangent-Conical Seat）**：
   - **仅凹面允许磨制平直安装台阶（Flat Land / Polish Cap）**：判定规则严格绑定曲率符号——仅当前表面 $c_1 < -10^{-9}\,\text{mm}^{-1}$（左凹）或后表面 $c_2 > +10^{-9}\,\text{mm}^{-1}$（右凹）时，允许在光学净口径之外截断矢高形成平直安装台阶；
   - **严禁凸面破面与直角刀口线接触**：凡属凸球面（前 $c_1 > 0$ 或后 $c_2 < 0$），必须保持连续完整球面弧直至外径倒角，严禁截断矢高或磨出垂直“破面”；与之接触的隔圈/压圈端面不得使用 $90^\circ$ 直角平端面，必须采用**相切圆锥支撑面（`convex_tangent_cone`）**，其锥角严格匹配球面在接触半径 $r_{\text{seat}}$ 处的法向斜率 $\tan\alpha = r_{\text{seat}} / \sqrt{R^2 - r_{\text{seat}}^2}$，并在软件建模与 STEP 导出时沿球面外法向退让 $2.5\,\mu\text{m}$ 气隙，既实现理论环带无应力贴合，又彻底消除 B-Rep 布尔干涉（`CheckInterference3 == 0`）。

2. **Zemax 源头机械余量预留与全轴向 3D 光线包络协同设计**：
   - **上游 Zemax 口径与余量红线（`domain/zemax_rules.py`）**：光学模型除满足轴上/边缘像质外，必须在上游 `.zmx` 中显式写入机械安装余量：`SemiDiameter`（`DIAM`/`FLAP`）须较全视场名义最高光线高度预留 $+0.35 \sim 0.50\,\text{mm}$ 净空，且 `MechanicalSemiDiameter`（`MEMA`）须较光学净半口径至少富余 $+0.60 \sim 0.85\,\text{mm}$（单侧距最高光线合计 $+1.1 \sim 1.6\,\text{mm}$，直径 $+2.2 \sim 3.2\,\text{mm}$）；同时必须校核机械外径处的边缘厚度 `et_mech > 0`（建议 $\ge 0.7\,\text{mm}$），避免磨外圆阶段边缘崩碎；
   - **下游 3D 光线包络追踪与多级隔圈硬门禁（`tools/solidworks_assembly_tools.py`）**：机械 CAD 与优化过程必须直接读取含 3D 追迹光线包络的 `.zmx`/ZOS 模型（`trace_sequential_ray_envelope`），在全视场与全孔径包络查找表（`eval_ray_envelope_r(z)`）基础上对前后压圈、每级变径隔圈斜孔段与镜筒内孔执行全轴向净空核算，强制要求最小径向净空 $\ge +0.25 \sim 0.40\,\text{mm}$（公差偏心+光瞳漂移安全余量）；一旦任何机械内壁入侵光线包络（`ray_clearance_audit` 出现 `CLIP`），直接阻断生成并报错。

3. **轴向装配公差栈与防“挂台”余量校核（Axial Stack-up Anti-Hangup Clearance）**：
   - 当镜片外径变化需要变径隔圈（如 $\Phi 39 \to \Phi 31 \to \Phi 22\,\text{mm}$）配合多级镜筒沉孔台阶时，隔圈外换径台阶与镜筒相邻沉孔台阶之间极易因透镜中心厚（$\pm 0.02\,\text{mm}$）、隔圈长度（$\pm 0.015\,\text{mm}$）及沉孔深（$\pm 0.02\,\text{mm}$）公差叠加发生“未压紧镜面先顶死镜筒台阶”的**挂台（Hang-up）失效**；
   - `axial_tolerance_audit` 强制校验所有变径隔圈外台阶轴向退让余量 $\ge 0.25 \sim 0.30\,\text{mm}$，确保在极限最坏公差叠加上下界内，轴向夹紧力 100% 落在光学玻璃接触环带上，而非悬空顶死镜筒金属台阶。

4. **单向落入镜筒一体基准肩与 DIN 509 退刀槽选型（Form E 纯径向 vs Form F）**：
   - 当各透镜外径从前向后单调递减或单调递增时，末片/首片透镜应直接落靠于一次装夹精车的镜筒一体基准肩上，而不应加装多余的另一端压圈；
   - 一体基准肩内孔与镜筒扩孔斜面必须同步满足 3D 光线包络净空门禁；止口根部清根退刀槽必须按支撑面形态区别选型：**平面或凹面平直支撑台采用 `DIN 509 Form F`（径向+轴向退刀）**，而**凸球面相切锥面基准肩必须采用 `DIN 509 Form E` 纯径向退刀（`axial_reentrant_hook == False`）**，严禁在窄孔底反向轴向倒扣钩入导致普通内孔镗刀无法入槽加工。

5. **案例驱动持续自进化四步闭环（Case-Driven Continuous Self-Evolution）**：
   - 每次实际光学-机械协同案例暴露的问题均须按“**① 双侧根因归因 → ② 核心工具与红线门禁升级 → ③ 离线回归测试用例锁定 → ④ `AGENTS.md` 与本手册同步**”执行永久升级闭环，禁止仅在单项目临时脚本中打一次性补丁，确保持续进化机制在全工作区内自动生效、长效拦截同类隐患。

---

### 11.11 光学制图标准纯净度、多语言切换与光机接触/无热化校核

> **权威文献与检索来源（检索日期：`2026-11-24`）**：GB/T 13323-2009、GB/T 14689-2008（装订栏标准字段为 `旧底图总号`，非 OCR 误字 `日底图总号`）、GB/T 10609.1-2008（标题栏单位值栏留空）、GB/T 2831-2009、GB/T 1185-2006、GB/T 903-2019；Optimax *Manufacturing Tolerance Chart* & *Surface Roughness*（<https://www.optimaxsi.com/manufacturing-tolerance-chart>）与 Edmund Optics ISO 10110 指南；GB/T 1800.2 / ISO 286-2；Paul R. Yoder, Jr. *Mounting Lenses in Optical Instruments* Ch. 5（SPIE, DOI `10.1117/3.2265075.ch5`）；Mete Bayar (1981) 无热化弹性垫胶公式；Daniel Vukobratovich 压圈拧紧力矩公式。

1. **严禁跨体系杂糅（Pure Single-Standard Isolation）**：
   - `zemax_export_optical_drawing(..., drawing_standard=..., language=...)` 每次仅按单一纯净标准出图：
     - **`drawing_standard="GB/T 13323"`**：纯国标体系（`GB/T 13323-2009` 光学图样、`GB/T 14689-2008` 图幅与 `旧底图总号` 装订栏、`GB/T 10609.1-2008` 标题栏、`GB/T 2831-2009` 表面疵病代号 `V`/`III`、`GB/T 1185-2006` 等级、`GB/T 903-2019` 无色光学玻璃），仅导出 `gbt13323_drawing_element_*.md`，**绝不混入** `ISO 10110` 编号或美标 `MIL-PRF-13830B` 划痕-麻点（如 `60-40`/`40-20`/`20-10`）；
     - **`drawing_standard="ISO 10110"`**：纯国际标准体系（`ISO 10110-1/-5/-6/-7:2017/-8/-10`），仅导出 `iso10110_drawing_element_*.md`；依据 Optimax / ISO 10110-5 规范，面形公差采用**单斜杠形式** `3/ A(B/C)`（例如 `3(1/0.5)`，严禁无效双斜杠 `3/ 3/1(0.5)`），表面疵病 `5/ N×A`（ISO 10110-7:2017，如 `5/ 3×0.16; L1×0.01`），定心 `4/ σ`，表面粗糙度 `Rq`。
   - **动态语言跟随（Language Switching）**：在固定 A4 横版（`297×210 mm`）模板坐标系与“单位 / Company”数值格留空前提下，`language="zh"` 输出中文图纸（`旧底图总号`、`图样名称`、中文技术要求），`language="en"` 输出纯英文图纸（`Prev. No.`、`Title`、`Company` 留空、纯英文技术要求与装配 BOM），严禁在英文图纸或 Markdown 中残留汉字。
2. **ISO 286-2 镜筒配合等级、Bayar 无热化胶厚与 Yoder 接触应力基准**：
   - **ISO 286-2 / GB/T 1800.2 配合等级（`tolerance_grade`）**：`Commercial -> H7/f7`、`Precision -> H7/g6`、`High-Precision -> H6/g5`，同步绑定光学图纸标题/特性与 CAD 镜筒装配桥接工具；
   - **Mete Bayar (1981) 径向弹性无热化胶层厚度**：
     $$t_e = \frac{D\,(\alpha_m - \alpha_g)}{2\,(\alpha_e - \alpha_m)}$$
     其中 $D$ 为镜片外径，$\alpha_m, \alpha_g, \alpha_e$ 分别为镜筒（如 `6061-T6` `23.1 ppm/K`）、光学玻璃与室温硫化硅胶（RTV，$\sim 270\,\text{ppm/K}$）线膨胀系数；当 $\alpha_e > \alpha_m > \alpha_g$ 且理论胶厚偏小时按可点胶下限 `0.15 mm` 取整建议；
   - **Yoder / Roark 轴向压紧赫兹接触应力与脆性晶体防护**：根据冲击载荷 $P = \text{shock\_g}\cdot m \cdot g$ 计算线载荷 $p = P / (\pi D_c)$ 与等效弹性常数 $K_2$；对尖角刀口接触（`r_c ≈ 0.05 mm`）与相切圆锥支撑（`tangent_conical`）分别核算赫兹接触应力（MPa），并估算 Vukobratovich 压圈拧紧力矩 $T \approx 0.20\,P\,D$；对 `CaF2`、`H-FK61`、`N-PK52A` 等脆性或低许用应力光学材料强制推荐使用相切圆锥/凹面平直台支撑；
   - **标准光学机械接口族**：`zemax_generate_mount_interface` 覆盖 `C-mount`、`CS-mount`、`SM1`、`SM2`、`RMS`、`M25x0.75`、`M26x0.706`、`M27x0.75`、`M32x0.75`、`M42x0.75`（T2）与 `M42x1` 共 11 种标准接口及所属 `standard_family`。

---

### 11.12 深孔车削退刀槽、灵敏元件内框调心与 2D 工程制图零碰撞门禁

> **实践来源（SL20+TL100 CNC 工艺与 19 张全套工程图全量核查）**：在将 `nikon16x_830nm_scan_relay_v5` 重构为可加工光机图纸过程中，排查并彻底修复了三类高发共性问题，现已全面回写固化至 `tools/solidworks_assembly_tools.py`、`tools/cad_export_tools.py` 与 `tests/test_optomech_and_solidworks_cad.py`：

1. **内螺纹 `GB/T 3` 可车削退刀槽宽与凸锥面 `DIN 509 Form E` 无倒扣纪律**：
   - 盲端内细牙螺纹（如 `M23×0.5`、`M33×0.5`）终点必须依据 `GB/T 3` 预留宽度 **$\ge 2.5 \sim 3P$（`P=0.5 mm` 时取 `1.3 \sim 1.4 mm`）** 的整幅退刀槽，严禁仅留 `0.1 \sim 0.25 mm` 不可车削微缝导致压圈旋不到位或螺纹刀撞肩；
   - 当镜筒内孔以相切锥面直接承靠凸球面时，因锥面本身向外扩开形成自然切线退出空间，只需车削纯径向 **`DIN 509 Form E` 退刀槽**（`undercut_form="DIN_509_Form_E_radial"`, `axial_reentrant_hook=False`），严禁人为向后做反向轴向钩槽；
   - 禁止在无需主动调心的镜片外围钻设无用径向孔，也严禁让硬质顶丝直接顶触裸玻璃边缘；仅当公差灵敏度分析确定特定敏感元件（如 `L2`）需主动定心时，方可采用“独立金属内框 + `4×90°` 细牙调心顶丝 + 环氧点胶固化后锁紧/退丝”结构。
2. **2D 矢量 DXF 工程图防碰撞与自动化审查门禁（`audit_dxf_drawing_collisions`）**：
   - **引出线智能横肩（`_draw_dxf_leader`）**：严禁按固定字符数估算中文/全角符号宽度；必须基于 `ezdxf.bbox.extents` 实测渲染包围盒令横肩长度 $\ge 1.2 + \max(w_{\text{up}}, w_{\text{low}}) + 1.6\,\text{mm}$，向左引出时自动锚定右侧距折点 `-1.2 mm`；
   - **小跨度竖直尺寸与混径总装外径公差（`_draw_dxf_vertical_od_dim` / `_export_gbt13323_assembly_dxf`）**：当上下界线间距不足以并行容纳主尺寸与偏差时，主尺寸居中置于箭头内侧、上下偏差自动移出至上箭头外延线处；多片混径总装图前/后片竖直外径须分别绑定各自 `od_tolerance`；
   - **中心线打断、技术要求避让与斜向 `R*` 标注避碰（`_postprocess_dxf_anti_collision`）**：水平 `3_AXIS` 点画线在穿过 `6_TEXT` 尺寸文字处自动断开；左下技术要求在纵坐标达 `Y >= 101 mm` 时自动右移避让 `X=28.5, Y=105.0` 图框对中线；与轮廓或箭头碰撞的倾斜 `R*` 标签沿其半径射线自动外移并延长尺寸线；
   - **GB/T 4458.2/4457.5 装配图清晰度纪律（`_draw_dxf_metal_hatch` / `_clip_polygon_z_band` / `_draw_dxf_section_cut_marks`）**：序号球标必须成水平整齐行/列单调排列，严禁引线互相交叉或斜穿长度尺寸线；金属 `ANSI31` 剖面线须扣除其原生 `45°` 倾角偏移（`angle=(target-45)%180`）以输出真正 `45°`/`135°` 斜线（严禁垂直 `90°` 或水平 `0°` 剖面线），相邻配对零件拉大 `hatch_scale` 疏密差并裁剪避开径向通孔与实心螺钉（保持空腔与紧固件留白）；存在局部/移出剖视图（如 `A-A`）时须在主视图标注标准 `GB/T 4458.1` 剖切粗短线、投影箭头及字母，并在移出剖面正确填充环形剖面线；
   - **TrueType 中文绕向渲染修复与蓝图技术用语纯净度红线（`_TrueTypeSafeMatplotlibBackend` & `unprofessional_note_chatter`）**：
     - `ezdxf` `MatplotlibBackend.draw_filled_paths` 默认启用 `detect_holes=True`，其内部 `orient_paths()` 会翻转 `STSONG.TTF`/`simfang.ttf` 等 TrueType 字体“配/图”多封闭环的绕向导致孔腔误填黑块；`_render_dxf_to_png` 必须通过 `_TrueTypeSafeMatplotlibBackend` 追踪实体类型，对 `TEXT`/`MTEXT`/`ATTRIB`/`ATTDEF` 禁用 `detect_holes`（保留原生 TrueType 绕向），仅对 CAD 几何实体 `HATCH`/`SOLID` 启用 `detect_holes=True`；
     - 下发车间的生产工程图纸（BOM、参数表、引出线、技术要求）**严禁出现**“已取消…孔/特征”“无用…”“做法 A/B”“原方案”“无倒扣”“防卡滞”或中英夹杂改版过程用语，必须统一使用正向标准工程表述（如“DIN 509 E型径向退刀槽”“按后端单向落入装配”），由 `unprofessional_note_chatter` 规则强制拦截；
   - **自动化碰撞与清晰度门禁（`audit_dxf_drawing_collisions`）**：统一拦截 `leader_shoulder_overhang`、`contour_collision`、`table_collision`、`axis_cross`、`centering_tick_collision`、`invalid_hatch_angle`、`border_overflow`、`balloon_leader_cross`、`unprofessional_note_chatter`、`mechanical_optical_roughness`（机械图禁用 `0.05` 粗糙度与 `光学材料` 表头，须传 `drawing_kind="mechanical"` 输出 `3.2` 与 `材料`）、`callout_dim_crossing`、`radius_leader_crossing` 与 `roughness_leader_collision` 全部 13 类制图缺陷。
3. **压圈材料摩擦副与跨视图几何一致性纪律（Brass Retainer Pairing & Schematic/3D Cutaway Consistency）**：
   - **细牙光学压圈必选发黑黄铜配阳极氧化铝合金镜筒**：当主镜筒为 `6061-T6` 阳极氧化铝合金且采用 `P ≤ 0.75 mm` 细牙内螺纹（如 `M23×0.5`、`M33×0.5`）时，可调/可拆端压圈应采用 **`H62` 或易切削 `HPb59-1` 化学发黑黄铜**（CTE ≈ `20.5 ppm/K` 接近 `6061-T6` 的 `23.1 ppm/K`、超薄铜氧化黑化层 `< 2 μm` 不涨牙且近红外消光优异），**禁止**采用同质 `6061-T6`（铝-铝细牙冷焊咬死且掉氧化渣）或高于镜筒硬度的不锈钢（`304` `~200 HV` 反复微调拆装极易拉伤基准镜筒内螺纹）；仅对受高扭矩内六角扳手驱紧的微型调心顶丝（如 `M2.5×0.35`）采用 **`304` 不锈钢螺杆 + 前端软铜/黄铜平头**；
   - **三维剖切展示图与二维原理剖视图一致性**：`270°` 剖视三维渲染的剖口象限必须精确朝向相机坐标系（并经凹多边形三角剖分正确封闭端面），全中继总图须显示光束包络；报告与 RFQ 中的 `2D` 原理剖面图必须直接消费同一套三维元件轮廓 JSON，按真实位置冲出镜筒径向螺孔/注胶孔并叠加紧定顶丝轮廓，严禁出现“总装图有孔而原理剖面/三维图外壳盲死无孔”的图文矛盾。
4. **外购成品紧固件优先、多供应商询价中立与示意图排版边界零溢出纪律（COTS Set Screws, Vendor-Neutral RFQ & Figure Bounds Audit）**：
   - **优先选用市售标准紧定螺钉（`build_cots_set_screw_profiles`）**：禁止为调心顶丝自设非标微细牙（如 `M2.5×0.35`）逼迫供应商小批量打样定制；必须从 `COTS_SET_SCREW_CATALOG`（`GB/T 77 / DIN 913 / ISO 4026` 粗牙平端内六角紧定螺钉，如 `M2.5×4` `P=0.45 mm`、`M3×4` `P=0.50 mm`，黄铜 `H59/C3604` 或 `304`+尼龙/铜平端现货）选型并校核埋深（严禁高出光滑 `h6` 外圆）；三维 SolidWorks/STEP 与 Blender 须按相位锁定的标准公制 `60°` 内外螺纹及内六角沉孔（`>= 0.025 mm` 牙侧间隙）实体化建模，杜绝光杆圆柱敷衍；
   - **多厂商 RFQ 禁止绑定单一供应商样板号**：对外报价技术书（RFQ）及通用光学零件图应以国标光圈/曲率公差（`N=3, ΔN=0.5`）为核心约束，明示“允许各厂家匹配自有现货样板并提交复核”，严禁写死单一供应商（如 `BTMT/创思致烨` 等）专有样板库编号；
   - **光学与光机示意图须标全透镜代号、完整轴向间隔链且通过边界防溢出审计（`audit_matplotlib_figure_text_bounds` / `fit_annotations_inside_axes`）**：所有剖面图与布局图必须清晰标注每片透镜代号（`L1..Ln`）及“顶点-空气隙-中心厚”连续标注链，并在保存前用 `fit_annotations_inside_axes` / `audit_matplotlib_figure_text_bounds` 强制校验全部引线与文字位于坐标框内部零裁剪。
5. **子午轮廓零壁厚顶穿前置门禁、SolidWorks COM 命名隔离与表格单元溢框审计（Nikon CFI75 LWD 16X W 案例升级）**：
   - **离线子午轮廓几何门禁（`validate_meridional_polygon` / `assert_valid_meridional_polygon` / `simplify_collinear_vertices`）**：在调用 SolidWorks `FeatureRevolve2` 之前离线拦截负半径、退化面积、微短边、自交与非相邻边零壁厚顶穿（例如内腔拐角恰好落在外锥斜面上导致零壁厚失败），并同步去除共线冗余顶点；
   - **SolidWorks COM 隔离与多轴支持**：`build_solidworks_assembly_files` 使用 `DispatchEx` 启动独立实例，旋转特征统一加 `Feat_` 前缀避免与 `IBody2.Name` 冲突并在末尾用 `GetBodies2` 重绑，且支持 `revolution_axis="x"` / `"y"`；
   - **接口与制图审计扩展**：`zemax_generate_mount_interface` 新增 `M32x0.75`（Nikon CFI75 大口径物镜标准接口，OD `35.0 mm`）；`tools/cad_export_tools.py` 将 Matplotlib `font.sans-serif` 首选切为 `Microsoft YaHei`（消除 `STSong` 粗体缺失告警，保留 DXF `STSONG.TTF` 国标字体），同时在 `audit_matplotlib_figure_text_bounds` 中新增 `ax.tables` 单元格文字边界溢框校验。
6. **SolidWorks 2025 COM 基准面偏置、特征切除极性与多轴包围盒自进化（SS9107-5Y / STRS8K 振镜与 CFI75 焦面复盘）**：
   - **偏置基准面反转标志与空草图防误删（`create_sw_offset_ref_plane` / `SW_REFPLANE_OPTION_FLIP = 256`）**：`IFeatureManager.InsertRefPlane` 中 `2` 为 `Parallel` 而非反转，传入 `8 | 2` 会失败且负距离 `InsertRefPlane(8, -d)` 会静默坍缩到 `0`（原 `CFI75_LWD_16X_W.SLDPRT` 中 `Focal_Plane_WD3mm` 因此滞留在 `Y=0` 而非 `Y=-75 mm`）；必须使用 `8 | 256` 并在 `ModelToSketchTransform.ArrayData` 中校验目标点残差 `< 1e-5 m`，同时在清理临时草图前判断 `GetTypeName2 == "ProfileFeature"`，避免 SolidWorks 自动销毁空草图后 `EditDelete()` 误删新建基准面；
   - **斜基准面、纯 NumPy 矩阵映射与切除方向极性统一（`create_sw_angled_ref_plane` / `decode_sw_math_transform` / `resolve_sw_feature_flip_dir`）**：3 参数 `CreatePlaneAtAngle3(angle_rad, flip, True)` 构建角度基准面；以纯 NumPy 解码 `IMathTransform.ArrayData` 绕开 `win32com` 下 `GetMathUtility()` 的 COM `RPC_E_SERVERFAULT`；严格区分 `FeatureExtrusion2`（`Dir=False` 沿 `+n_sk`）与 `FeatureCut4`（`Dir=False` 沿 `-n_sk`）相反极性；
   - **Y 轴旋转包围盒换算与三轴 AABB 裁剪（`extract_body_axis_bounds_mm` / `aabb_boxes_overlap` / `verify_sw_part_opendoc6`）**：修正 `build_solidworks_assembly_files(..., revolution_axis="y")` 的 `sw_z_bounds_mm` / `sw_r_outer_mm` 取用 Y 轴坐标、干涉检测补全 X/Y/Z 全三轴 AABB 裁剪，并固化中文路径 `.SLDPRT` 的 `OpenDoc6` 回读核验接口。

### 11.13 机械工程图审查规范与 ISO 286-2 / GB/T 1182 / GB/T 4458.4 自动化门禁（SL20/TL100 与 5E5G 机械工程师红线复盘）

1. **ISO 286-2:2010 / GB/T 1800.2 尺寸公差动态查表与混标拦截（`tools/mechanical_tools.py`）**：
   - 全仓库覆盖 `(0, 500] mm` 标准分段与 `IT5..IT8`、`H/h/g/f` 常用基孔/基轴制偏差表（`lookup_iso286_deviations_mm`、`format_iso286_deviation_str`、`validate_iso286_fit_notation`）；
   - **`>30~50 mm g5` 为 `-0.009/-0.020`**，**`g6` 为 `-0.009/-0.025`**，**`>18~30 mm g6` 为 `-0.007/-0.020`**。严禁在 `g5` 处错写 `g6` 偏差（反之亦然），且阶梯隔圈等双台阶零件须同时标注前后两端外径偏差；
   - `compute_thermal_radial_clearance` 支持 `od_tol_upper_mm=None, od_tol_lower_mm=None` 按 `fit_class_bore` / `fit_class_shaft` 自动查表动态计算高低温单边间隙，彻底杜绝静态 `-0.025` 写死导致热膨胀间隙失真。
2. **GB/T 1182 纯矢量形位公差与基准附着红线（`tools/cad_export_tools.py`）**：
   - 经 `fontTools` 实测，`STSONG.TTF` / `simfang.ttf` / `simhei.ttf` / `msyh.ttc` 均**不含** Unicode `⌭` (U+232D) 与 `⌖` (U+2316) 字形。所有形位公差符号在框格中必须通过 `_draw_dxf_gdt_frame` 以纯 CAD 矢量绘制（支持 `CONCENTRIC` / `CYLINDRICITY` / `PARALLEL` / `PERPENDICULAR` / `RUNOUT` / `TOTAL_RUNOUT` / `CIRCULARITY` / `FLATNESS`），在表格与技术要求文本中采用中文文字（如 `圆柱度 0.004`、`∥0.003 A`、`↗0.005 A`）输出，并由 `_fit_cell_text_height` 自动收缩行宽防溢框；
   - **基准纪律与防重名**：方向/位置/跳动公差（`CONCENTRIC`、`PARALLEL`、`PERPENDICULAR`、`RUNOUT`、`TOTAL_RUNOUT`）强制要求非空基准且须存在对应 `_draw_dxf_datum_flag`；形状公差（`CYLINDRICITY`、`CIRCULARITY`、`FLATNESS`）禁止挂接基准；同一图样中单个基准字母仅允许定义一个特征（严禁 `A` 同时挂在端面与圆柱外圆上）；
   - **轴线基准共线原则**：当同轴度、垂直度（如压圈端面对 `M40×0.5-6g` 螺纹中径基准 `A`）或跳动的基准为旋转轴线时，`_draw_dxf_datum_flag` 必须共线贴附在对应直径尺寸线、螺纹大/中径尺寸线或其直接外延线上，严禁悬空标在光秃轮廓或远端端面上；
   - **精密配合件必标圆柱度与表图 1:1 对账**：凡视图出现 `H6`/`h6`/`g5`/`g6` 等精密圆柱配合件，视图必须存在纯矢量 `CYLINDRICITY` 框格；参数表中声明的同轴度、平行度、垂直度、跳动、圆柱度要求必须全部在主视图上实际标出，不得“表有图无”。
3. **GB/T 4458.4 轴向尺寸链闭环与自动化六项新增审查门禁（`audit_dxf_drawing_collisions`）**：
   - `audit_dxf_drawing_collisions` 新增并默认强制执行 6 类机械工程图审查门禁：
     - `iso286_fit_deviation_mismatch`（尺寸带与实标上下偏差不一致）；
     - `gdt_missing_datum_reference` / `gdt_unexpected_datum_on_form` / `gdt_missing_datum_flag` / `gdt_duplicate_datum_letter`；
     - `gdt_table_view_mismatch`（参数表与视图形位公差不匹配）；
     - `gdt_datum_attachment_invalid`（轴线基准未附着在直径/螺纹尺寸线上）；
     - `mechanical_missing_cylindricity`（精密圆柱配合件缺圆柱度）；
     - `axial_dimension_chain_unclosed` / `axial_dimension_chain_overconstrained`（多段轴向尺寸加和不等于总长、或缺参考尺寸括号 `( )`；已支持狭小左/右肩引标注如 `(4.63)`、`(30.25)`、`(20.35)` 的分层端点精准匹配）。

---

### 11.14 供应商验收标准零捏造红线、低成本公差钝化与 Optiland/OpticStudio 内核自进化

> **实践来源（`SL20+TL100` 供应商验收标准复盘 + 宽场成像管镜 `6E/6G v4` 与 `5E/5G v2` 多重结构/公差钝化实战）**：针对外包验收文档“越界管过程、前提张冠李戴、测试角漏掉四角”、低成本镜头凸面台阶与商业公差良率塌陷，以及 OpticStudio 231205 导出告警、理想物镜折叠光路离轴波前炸裂、波前未去 Piston 等核心缺陷，已完成仓库级代码与门禁升级（`core/optics_kernel/interactions/thin_lens_interaction_model.py`、`core/optics_kernel/fileio/zemax/writer/`、`core/engines/zmx_extensions.py`、`core/engines/optiland_engine.py`、`core/diagnostics/checks.py`、`domain/zemax_rules.py`、`core/proposal_diagram.py`、`tools/cad_export_tools.py`、`tests/dxf_audit_helpers.py`、`tests/test_postmortem_regressions.py`）。

1. **外包镜头验收标准“结果导向 + 零捏造溯源 + 三档公差实跑”四条铁律**：
   - **只卡整组结果、不越界写死车间工艺**：当甲方仅交付光学图纸、乙方承担机械设计与装调时，验收条款仅规定成品关键指标（按主光路/辅助光路分清主次）与明确测量口径（如干涉仪单点去倾斜/去离焦），由乙方按自有工艺反推元件公差并回传甲方签认；严禁在合同中堆砌非接口结构细节、指定胶水牌号或 AI 书面腔；
   - **同版本、全视场、同档位严格溯源**：任何引用的良率与波前/MTF 均须核对至当前交付 `.zmx` 的**同一版本、同一完整视场（含方形/矩形视场四角，避免只测边中点漏检四角彗差）和同一公差档位**；凡经验估算（如未实测外购商用品波前）必须显式标注“经验估算”；
   - **所有测试条件先经实算校验**：严禁拍脑袋设置理论零误差镜片都无法达标的代测条款（例如对联调配对设计的 `TL100` 单组在 `632.8 nm` 提出 `≤ 0.040 λ`，而其单组球差本身为 `0.0452 λ`）；
   - **三档工厂公差扫描与敏感角拦截**：`OptilandEngine.run_tolerance` 现内置 **`T1`（高精密）/ `T2`（常规精密）/ `T3`（商业级）** 预设、面偏心（`surface_decenter`）、偏斜中心厚、多视场（含边缘视场）评估与 `provenance` 溯源，防止“只测 `0°` 轴上抓不出 `L2` 偏心”的假门槛。
2. **镜片零凸面台阶、软玻璃内移与净增量公差钝化**：
   - **机械外径（`MEMA`）全维度 DFM 门禁**：`domain/zemax_rules.py` 与 `core/diagnostics/checks.py` 现已统一校验：① 凸球面延展至 `MEMA` 处的连续球面边厚与防半球越界（严禁凸面破面台阶）；② 后表面 `r2` 深凹碗陡度比；③ 内部空气隙在机械外径处净空（`MNEA @ OD`）；④ 仅对有光焦度球面镜校验 Karow 钟罩定心因子，平片滤光片/窗口片（`R1=R2=∞`）自动豁免；
   - **材料布局与平面降本**：优先将软质、高热膨胀复消色差玻璃（如 `H-FK61`）内置于受保护的中后段较小口径位，裸露前片优先选硬质抗划伤低成本玻璃（如 `H-LAK52`）；将趋近无限大的曲率面锁定为标准平面（平凹/平凸），省去球面样板并便于隔圈平端面承靠；
   - **对称光瞳与净增量公差钝化**：采用完全旋转对称六边形光瞳（杜绝非对称采样导致的 T/S 偏置），并以“扰动净增量（Net-Perturbation）”抑制强反向球差对消，在不牺牲标称 MTF 起点的前提下显著提升商业级/经济分级蒙特卡洛良率。
3. **OpticStudio 231205 原生导出、理想薄透镜离轴相位与 DXF 中文字体门禁**：
   - **ZMX 兼容与完整元信息往返**：`ZemaxFileEncoder` 默认输出 `VERS 231205 1 20120530 20120530`（彻底消除 OpticStudio 2024 R1 “由更高版本创建”告警），并完整写出与回读 `MNUM` 原生 MCE、`RAIM`、`MEMA`、`COAT`、`COMM` 与实际波长权重；
   - **内核物理精度修复**：`ThinLensInteractionModel.interact_real_rays` 升级为共轭一致相位（对齐 Zemax `PARAXIAL OPD Mode 0`），彻底修复理想物镜 + 45° 二向色镜折叠全光路离轴 OPD 炸裂；`OptilandEngine` 波前分析严格去除 Piston（确保 `0 ≤ RMS ≤ PV/2`）并同步报告去倾斜 RMS；`add_fold_mirror` 完整保留 `Paraxial`/`EvenAsphere`/`OddAsphere`/`DiffractionGrating` 参数与 `MEMA`；
   - **DXF 中文防乱码与对齐审计**：`tools/cad_export_tools.py` 通过 `_cjk_safe_dxf_style` 自动将含汉字文本由 `GB_NUM`（`arial.ttf`）升级为 `GB_SONG`，`export_optical_plate_drawing` 将整角分平行度规范为 `3'` 而非 `180"`，`audit_dxf_drawing_collisions` 新增 `cjk_latin_only_font` 门禁并按 `halign` 方向准确展开 AutoCAD 安全字宽包围盒。

### 11.15 OpticStudio 原生 MFE/TDE 导出、凸面零台阶口径契约与公差优化防退化复盘（`5E/5G v2 → v2p1 → v2p2`）

> **实践来源（用户 OpticStudio 2024 R1.00 实测反馈）**：用户在 OpticStudio 2024 R1.00 打开 Optiland 导出的 `5E/5G` `.zmx` 时，先后暴露了三类真实交付缺陷：① TDE 公差编辑器与 MFE 评价函数均为空；② 凸面因 `DIAM < MEMA` 且无 Chip Zone 而在 OpticStudio 二维/三维布局图上全部长出垂直平肩台阶；③ `v2p1` 阶段因惩罚相对弥散斑增幅导致标称像质退化。现已全面回写至 `core/optics_kernel/fileio/zemax/{model.py,writer/encoder.py}`、`core/engines/{zmx_extensions.py,optiland_engine.py,m4_capabilities.py}`、`core/diagnostics/checks.py`、`domain/zemax_rules.py` 与 `tests/test_postmortem_regressions.py`。

1. **`.zmx` 原生 MFE + TDE 自动写出与无损往返（终结空编辑器）**：
   - `ZemaxDataModel` 与 `ZemaxFileEncoder` 按 OpticStudio 2024 R1.00 原生区段顺序输出 `HEADER → SURF → MFE → TDE (TOL/TCMM) → MCE (MNUM)`；
   - `OptilandEngine` 在执行 `setup_merit_function` / `add_operand` 与 `run_tolerance` / `run_standard_tolerance_bridge` 后自动生成/缓存原生 MFE 行与 TDE 行（OptiForge 专有伪操作数如 `KAROW_Z` 自动降级为安全 `BLNK [OptiForge]` 注释，确保零加载错误），调用 `save_file(".zmx")` 时自动写入；同时 `load_file(".zmx")` 通过 `read_zmx_extended_metadata` 完整保留既有 MFE/TDE，重存不再清空。
2. **OpticStudio 凸面零台阶口径契约与 `OFG008` 按面口径修复**：
   - **根因**：OpticStudio 规定 `DIAM`（+ Chip Zone）至 `MEMA` 之间强制绘制垂直于光轴的平肩台阶；若对凸面写 `DIAM < MEMA` 必然绘出禁止的凸面破面台阶，且若 `DIAM` 未锁固定标志 `1` 打开更新后仍会缩回；
   - **代码兜底**：`save_zemax_extended(..., enforce_convex_zero_step=True)`（默认开启，同时兼容直轴 `+z` 与反射镜后 `-z` 折叠系统）自动将凸面 `DIAM` 提升并锁定为 `MEMA`（`DIAM ... 1 0 0 1 ""`），将原光学通光半口径记入 `COMM`（`[CA_r=...]`），而**凹面保留 `DIAM < MEMA`** 以准确表达凹面平直安装肩（Flat Land）；配套 `audit_zmx_opticstudio_readiness(filepath)` 交付前一键审查 `VERS`、凸面台阶、MFE/TDE 非空与 UTF-16 CRLF；
   - **修复 `OFG008` 后表面口径误报**：`core/diagnostics/checks.py` 修正为按前后各面自身有效口径（`sd1` / `sd2`）分别校核半球面陡度（`|R| <= 0.7 * face_dia`）与近平面矢高，消除凹面已做平肩收口却被前表面大外径误判深碗的假警告。
3. **公差钝化防“相对差值离焦陷阱”与“锁平变量卡死陷阱”**：
   - **绝对实装门限取代相对差值**：公差钝化目标若只罚 `perturbed - nominal`，优化器会通过故意模糊标称轴上像质来缩小相对增量（导致 `v2p1` 复色 MTF 低于 `v2`）；必须以**绝对实装弥散斑/波前上限 + 标称核心像质不回退下限**联合优化（`v2p2` 据此在保留 `L2` 严平背、`L3` 减薄 18% 与零凸面台阶的同时，全线反超 `v2`）；
   - **自由变量剔除**：固定平面（`c = 0`）或固定厚度必须从 SciPy TRF/LM 变量向量中剔除，不得以极窄边界留在向量内阻塞信赖域步长；任何优化迭代版交付前须与基线同口径对照，不得默认交付标称核心 MTF 倒退的方案。

### 11.16 变焦机芯真实入瞳、已废止国标样板现状与全套单透镜工程图精简/几何门禁复盘

> **实践来源（变焦机芯附加物镜实测复盘与全套 10 张 `GB/T 13323-2009` 外发图纸实战）**：针对实机光阑遮挡暴露的固定入瞳假设偏差、已废止国标样板表误区、单透镜 DXF 曲率标注越界/球心漂浮/薄边 `▽ 1.6` 碰撞、默认备注冗长重复表格以及 `zos_api` 写 `IsStop=False` 导致光阑偏移等真实问题，已完成仓库级代码、Skill 与离线回归测试升级（`tools/cad_export_tools.py`、`tools/surface_tools.py`、`tests/dxf_audit_helpers.py`、`tests/test_drawing_radial_and_notes.py`、`tests/test_apply_prescription_stop.py`、`.agents/skills/optical-turnkey-rfq/`）。

1. **商业变焦机芯附加镜真实入瞳与物理验证**：
   - 商业变焦模组的真实入瞳轴向位置会随变焦倍率显著移动，严禁在无内部数据支撑时按固定光阑距建模并宣称广角零渐晕；须在 MCE 中引入可变光阑距 `THIC` 并通过实机光阑测试反算入瞳深度。
2. **国标光学样板现状与干涉仪优先询价**：
   - 原 `GB 3158-1982` → `JB/T 10570-2006`（球面半径系列）及 `JB/T 10568-2006`（光学样板）均已于 2017 年废止且无替代新标；定厂前**严禁按废止国标提前套样板**，应以 `0.01 mm` 圆整处方直接发包，优先采用激光干涉仪非接触无样板检测，或在定厂后按供方自有库存样板库重优化。
3. **外发全套光学图纸“纯镜头语言 + 极简 2–3 条备注”**：
   - 国内总包/打样询价以**全套单标准合集 PDF（总装 + 胶合组 + `split_cemented=True` 全部单透镜）+ 2 页极简技术验收规范**为主，不再强推难用的 CSV 处方表；图纸严格剔除整机端无关信息（机芯/LED/组织帽等）；
   - `tools/cad_export_tools.py` 已默认将 `I.995` 等 Zemax 理想膜层代号自动翻译为物理宽带增透指标（`Ravg≤0.5%`），并将默认备注精简至 2–3 条（仅写镀膜、必需加工细节与基准波长，不复述左上表/标题栏/外径公差，不越界指定胶水牌号或车间工艺）。
4. **`GB/T 4458.4` 曲率标注、`GB/T 131` 薄边粗糙度与 ZOS-API `IsStop` 固化修复**：
   - `_assign_auto_radial_configs` 与 `_draw_dxf_radial_dim_gbt` 改为图幅内直连光轴真实球心、超图幅反向 Z 折且 `+` 严格落回光轴（`|Δy|=0`），同侧双面短半径置上半部 `0.78`、长半径置下半部 `0.22` 并自动避让凹面平直台 `Φ` 标注，`_postprocess_dxf_anti_collision` 增加线段纵向投影范围校核防止远处 Z 折段生刺；
   - 薄边单透镜（纸面边宽 `< 10.5 mm`）外圆粗糙度 `▽ 1.6` 自动移至水平轮廓延长线避让 `(ET)` 界线；双胶合组默认倒角引出线自动改从前外缘 `118°` 左上引出以避让右侧分层 `(ET)` 尺寸线；`audit_dxf_drawing_collisions` 新增 `radial_center_off_axis` 强门禁；
   - `tools/surface_tools.py` 中 `zemax_apply_prescription` 仅对目标光阑面写 `IsStop = True`（绝不对其他面写 `IsStop = False`），彻底修复 ZOS-API 光阑漂移缺陷。




