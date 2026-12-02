# Fe(110) CO 首次断键：原生动力学与生产计算前审查

**最终状态为 `AWAITING_APPROVAL`。** 在 600 K、封闭初始剂量、统一前因子、独立反应区域的模型下，Zacros 4.0 实测首次断键分配与确定性模型相符。最大的样本中，3,451 个已断键区域有 3,136 个走直接路径，315 个经 HCO，COH 为 0。CATKINAS 两次读取正确的五步网络，均在速率方程生成阶段失败。已用 MATLAB 自带的刚性 ODE 求解器完成同一输入的动力学比较。物理 Fe(110) 的有限温度通量仍缺资格；生产 VASP/NEB 已提交 0 项。[运行索引与独立种子](research/fe110_preexecution/kmc/results/native-runs.csv) · [CATKINAS 与 MATLAB 证据](research/fe110_preexecution/mkm/execution.json)

## 1. 问题、基线与观测量

本轮从本地 `D:/sbq32-fe110-literature-transient` 的 `codex/fe110-literature-transient` 开始。提交 `1d0c5dc671800fc7090675c7f100a9b8239cad79`，树 `2fea7903b3c216a7231216c72b613ac69245be3e`，父提交 `452d948bfa1d8a9b29ddcf27bc9ea2968bcfecd6`，起始工作树干净，48 个基线文件均与原 SHA-256 清单一致。origin 为本地 `D:/ae52-3249712/src`。本轮使用子分支 `codex/fe110-complete-preexecution`。既有科研工作区提供原始证据与科学模块。[父候选报告](LITERATURE_DRIVEN_FE110_CO_DISSOCIATION.md)

选用 Yin 等人的铁磁 Fe(110) 四层 p(4×4) 表面。每个初始区域 1 CO、4 H，分别为 1/16、4/16 ML，无持续进料。A 为 CO 直接断裂；B 经 HCO 形成 CH+O；C 经 COH 形成 C+OH。化学计量含相应空位及旁观 H。区域内 C/O/H 总数始终为 1/1/4。可逆过程报告正反通量，另用首次断键即停止该区域的统计模型判定路径归属。原子 C* 与 CH*、原子 O* 与 OH* 分别计数。[五步原始网络](research/fe110_transient/kinetics/gates/network-definition.json)

## 2. 文献证据与参数来源

复用上轮八篇文献和原始数值，核对 10 份来源文件的字节哈希。来源清单逐项记录 DOI、页码、晶面、覆盖度、计算方法、原始参考及不可转用的条件。Yin 补充图 S4 是此次三路可逆计算的唯一剖面，默认含 ZPE；600 K 活化熵及各步可比频率因子尚不完整。表 S4 的直接反应能符号与图内作差有出入，模型始终在图 S4 内作差。[八来源复核](research/fe110_preexecution/branching/evidence-review.json) · [Yin 原文](https://doi.org/10.1016/j.jcat.2019.03.007) · [补充图 S4 与表 S5](https://ars.els-cdn.com/content/image/1-s2.0-S0021951719301095-mmc1.docx)

| 步骤（正向） | 正向 / 逆向势垒，eV | 关键边界 |
|---|---:|---|
| A，CO → C + O | 1.47 / 2.14 | 全路径从 CO+4H 起算 |
| B1，CO + H → HCO | 1.28 / 0.32 | HCO 带三个旁观 H |
| B2，HCO → CH + O | 0.63 / 1.71 | 这一步才发生 C–O 断裂 |
| C1，CO + H → COH | 3.01 / 2.11 | 与 HCO 的氢连接不同 |
| C2，COH → C + OH | 1.23 / 2.19 | O 留在表面 OH 中 |

Yin 表 S5 的行缺少显式晶面标签，600 K 第二行按顺序及吸附能可**有条件**归属 Fe(110)。其 1.09 s⁻¹ 可用于一个持续具备空位、只发生直接断键的条件算例，半衰期约 0.636 s。表内两项覆盖度未严格归一，并且该表假设气相 CO 吸附平衡。它不能给四氢五步可逆模型定时。Gong 的 600 K 已发表正向速率适用于另一 1 CO+2H 局部环境。Wang 与 Li 的覆盖度序列用于检查转移条件；其他晶面、碳化物和本地 1.35020905 eV 电子能垒均未混入本次模型。[直接步条件计时](research/fe110_preexecution/branching/direct-only-conditional.csv) · [Gong 表 3](https://doi.org/10.3390/catal10050527)

## 3. HCO 两个出口与全网络的区别

在单次进入 HCO 的条件下，令 R 为断键对返回的**总**前因子比，包括尚未计入频率因子的构型简并或活化熵。则断键相对返回的速率比为 R exp[−(0.63−0.32)/(kBT)]，局部断键概率为该比值除以一加该比值。R=1 时只有 **0.2483%** 的访问继续断键。两出口达到等概率需要 R≈**401.68**；纯熵等效差为 **+49.85 J mol⁻¹ K⁻¹**。同一源频率因子若已含熵或简并度，只计一次。[定义与 38 个情景](research/fe110_preexecution/branching/sensitivity.csv)

全网络的首次断键允许反复进入 HCO。按每个起始 CO 区域计算，A/B/C 的确定性比例为 0.910795755、0.089204245、约 1.06×10⁻¹³。只放大 TS7 的正逆过程，A=B 的阈值为 **10.45 倍**；同步放大 B1、B2 两对速率时仅需 **10.21 倍**。改变 HCO 井深可改变停留时间，在两出口采用同一 HCO 参考时井深会从局部分支比中相消。[阈值与推导结果](research/fe110_preexecution/branching/results.json)

## 4–7. CATKINAS、Zacros 与阻塞诊断

正式 Fe 数据集 `15be40bec83c836dd4b4b8038b9ef51f427ce976c85525e93cf646313d629046` 仍处于草案。CATKINAS 映射的 11 类具体消息已逐一复现。显式补入 600 K、空进料和初始覆盖后，“缺运行配置”消失，其余问题保留。两个引擎的机器记录逐项列出字段、函数、原因、可接受近似、影响、必需动作和审批范围。[映射实测差异](research/fe110_preexecution/mkm/mapping-diagnosis.json) · [CATKINAS 逐项记录](research/fe110_preexecution/mkm/blockers.json) · [Zacros 逐项记录](research/fe110_preexecution/kmc/qualification.json)

| 类别 | 适用于本研究的判断 |
|---|---|
| A，科学或授权硬条件 | 同一物理条件下的反应方向、H 的连接、旁观 H 与空位身份、物质/位点守恒、兼容的正逆速率及其标准态是物理结果的前提。物理 KMC 还需明确 Fe 位点、邻接、占位腿、事件计数和分母。生产执行另需绑定作业与主机的授权。 |
| B，证据有限但可探索 | 同源势垒可以按共同前因子、单位路径简并建立约化时钟。每个格点代表完整 4×4 构型，没有跨区域扩散；跨区域相互作用置零。在这个有限问题内，无需吸附/脱附化学势。所得不是逐 Fe 位点的空间相关或真实每秒速率。未知相互作用没有凭空赋值，本轮对更直接影响排序的 HCO 前因子做了实测扰动。 |
| C，接口限制 | 通用动力学出口要求 Gibbs 参数记录。CATKINAS 项目单点接口只接受现有已验证的表面表示和运行设置；配置缺失与热力学缺失有不同成因。允许回读的独立区域输入保留了两向系数。原生程序自身是否能解此网络由下节两次运行判定。 |
| D，对瞬态过严的既有规则 | 固定气相周转模板和“一对两类独立位点”的分母对历史稳态工作流有明确作用，封闭初值问题只需守恒的区域分母。局部改进建议是按观测量选择输入映射，并用同一个封闭六状态算例验证可逆速率往返、初态和守恒，同时验证该算例仍不能进入稳态 TOF 发布。维持现有全局门，无需给网络添加虚构反应。 |

探索模型的晶格是独立区域的数值索引，周期复制只改变样本数。单位图嵌入只有一个可用区域，对应一次区域内转换。模型没有为真实 Fe(110) 声明方格近邻、方向数、相互作用系数或扩散。此定义使 8²、16²、24² 的比较能检验抽样误差，同时保留物理晶格问题待查。

## 8. CATKINAS 实测与瞬态均值解

使用已登记的 CATKINAS 分发二进制和 MATLAB R2025b，进行了两次有界本地运行。原始 deck 含同一分母下的 5 个可逆步骤和 6 个表面状态；输入回显逐行一致。第一次按已验证的单点参数运行，第二次按二进制发出的 ReadMe 显式设置 `PlotMode=1`、`PlotType=4`、`PlotOdeTime=240`。两次均读出六个中间体、零气相反应物/产物，在生成速率方程时提示 `No total reaction found`、五步均为 off-line，随后 `函数或变量 'sr' 无法识别`，退出码 1，未生成 MAT 或瞬态曲线。绘图开关没有解决方程生成问题。[两次原始运行及哈希](research/fe110_preexecution/mkm/execution.json)

在相同 MATLAB 安装中，用 `ode15s` 独立积分从同一 CATKINAS 文本反读的十个系数。时钟 u = t × k(B1 正向)，未知共同尝试频率保留在该定义内。检验初态、非负性和 C/O/H 守恒；收紧容差后最大状态概率差 1.94×10⁻⁹，原子守恒最大残差 8.61×10⁻¹⁶/原胞。另对各向通量积分，以便与 KMC 的区间计数比较。这是实际执行的确定性瞬态结果。[全时序与正反通量](research/fe110_preexecution/mkm/closed_transient.csv) · [区间平均通量](research/fe110_preexecution/mkm/window_flux.csv)

## 9. Zacros 原生结果

Zacros 4.0 完成 36 条基准轨迹（可逆和首次断键吸收模型各 18 条），另完成 12 条 HCO 前因子敏感性轨迹。三种尺寸各有六个独立种子。保留了成功的先导运行及一次原生输入错误：输出步长写作整数时收到 1019，改用实数表示后重跑。正式基准输出 u=0…240 共 241 个采样位置，审查 8,676 个采样点的事件计数、状态人口、区域数及原子账本。4008 警告对应以独立定向事件编码正逆过程，吸收模型的 801002 记录活性区域耗尽。首次断键样本不拿来计算可逆通量。[逐轨迹输入、种子与回执](research/fe110_preexecution/kmc/results/native-runs.csv) · [采样窗与规模](research/fe110_preexecution/kmc/results/seed-windows.csv)

| 尺寸，每种六种子 | 首次断键中直接路径占比 |
|---|---:|
| 8×8 | 89.30% |
| 16×16 | 91.66% |
| 24×24 | 90.87% |

24² 的 3,456 个区域中 5 个到 u=240 仍未断键，3,451 个已断键区域里直接路径的 Wilson 95% 区间为 **89.87%–91.79%**。COH 零计数对应的单侧 95% 上限为 **0.0868%**，远高于参考模型的极小预测。局部 HCO 去向记录为 315 次断键、125,092 次返回，对应 0.2512%。该有限样本能分辨直接和 HCO 的主要份额，对 COH 的数量级没有统计分辨力。[首次事件与删失](research/fe110_preexecution/kmc/results/first-cleavage.json)

![Zacros 原生覆盖度和首次断键随时间与规模的变化](research/fe110_preexecution/kmc/results/native-transient.png)

## 10–11. 同口径比较、不确定性与机制判断

下表采用可逆 24² 六种子组；覆盖度为每个原胞的物种数。通量为同一区间内每原胞、每 u 的净断键数。表中确定性结果来自 MATLAB ODE。完整对照包括全部 10 个方向及 HCO、COH 人口。[逐观测量对照](research/fe110_preexecution/mkm/comparison.csv)

| 可观测量 | MATLAB ode15s | Zacros |
|---|---:|---:|
| θ(C*)，u=10 | 0.013833 | 0.013690 |
| θ(O*)，u=10 | 0.015186 | 0.015173 |
| θ(C*)，u=40 | 0.038237 | 0.038827 |
| θ(O*)，u=40 | 0.041961 | 0.042535 |
| 净断键通量，u=10–40 | 0.00089250 | 0.00091206 |

同一窗口的 Zacros 总正向和逆向断键通量分别为 0.00091266 和 0.000000603。早期 C* 比 O* 少，与经 HCO 断键时 C 留在 CH* 中相符。HCO 和 COH 人口极低时，按固定时刻读到零不等于从未形成，局部分支应从实际事件计数估计。独立区域假设下两种方法接近，尚不能验证真正的横向作用、真实几何简并或实验机理。

| 改动（均为情景） | 与路径判断有关的结果 |
|---|---|
| 单独对两个 HCO 出口 TS 各取相反的 ±0.05 eV 偏移 | 单次 HCO 断键概率范围约 0.036%–1.69%。该范围没有统计置信度。 |
| TS7 活化熵相对增加 20 J mol⁻¹ K⁻¹ | 在其余因素相同的情景中，B 的全路径贡献约 51.43%，单次 HCO 断键约 2.69%。 |
| TS7 事件简并提高 4 倍 | 单次 HCO 断键约 0.99%，全路径 B 约 28%。真实简并数待反应位点映射。 |
| B1/B2 每步正逆前因子同步提高 10 倍、20 倍 | 保持每步平衡比。六种子、每种 64 区域的实际 Zacros 首次 A/B 计数分别为 179/205 与 133/251。10 倍接近翻转点，不能据 384 个样本判定优势；20 倍时 HCO 占 65.36%，确定性解为 66.20%。[逐种子](research/fe110_preexecution/kmc/results/native-prefactor-seeds.csv) |

## 12. 下一项最能减少不确定性的工作

先找同一 CO+4H 区域的 TS6、TS7 谱、特征向量、H 映射、可实现的等价路径数，同时定位直接断键 TS1 的对应记录。TS6/TS7 回答 HCO 会返回还是断键，TS1/TS7 对全网络首次断键分配更敏感。已有的有限种子误差小于前因子扰动造成的排序变化，增加同一模型的 KMC 种子不会给出缺少的活化熵。只有来源核查仍不能区分主导路径，才值得立项同一覆盖度的成对鞍点/振动计算。[决策依据与优先级](research/fe110_preexecution/branching/next-calculations.json)

## 13–15. VASP/NEB 准备、验证与批准边界

**新的结构证据。** 从本地档案找回作业 9606914 的 48 原子 CONTCAR，SHA-256 为 `f42638ddcdc12d99a6ee801a5106285f0dc62952cbb114140364b640a715d5b9`；与历史 OUTCAR 第 119 个离子步逐原子核对，最大分量差约 0.000005 Å。C–H 1.11143 Å，O–H 2.02809 Å，C–O 1.31207 Å，活动原子最大力 0.01582 eV/Å。该局部极小值候选支持 H 在 C 上的 formyl 连接。它属于本地五层 Fe45 的 3×3 面，没有额外旁观 H。局部谱和模式资格仍待验证。[结构、磁性与 PAW 来源](research/fe110_preexecution/atomistic/formyl_validation.json) · [CatalystModelSpec](research/fe110_preexecution/atomistic/HCO_9606914/CatalystModelSpec.json)

| 未来计算 | 已备妥 | 尚缺与状态 |
|---|---|---|
| 本地直接 IS、FS 局部 Hessian | 两套已绑定坐标、C/O 活性集、INCAR、KPOINTS、PAW 元素清单及同一历史 TS 谱；两端合计约 370 核时，仅为预算估计 | 两套均需局部 Hessian 政策、活性集与审核身份绑定，尚不可提交。 |
| 本地 HCO 9606914 局部 Hessian | 新的具体模型规格、原始构型、C/O/H 活性集及完整输入草案；三活动原子中心差分为 18 个位移，加参考力 | 同样缺少签署与主机授权；只解决 3×3 局部结构问题，不能单独决定 4H 的两出口比例。 |
| 同源 4×4 CO+4H、HCO+3H、COH+3H 及两个断裂末态；TS6/7/1 与备选 COH TS | 已列组成、旁观物、原子映射、位点与空位合同、磁性分支、NEB/Dimer/VFA/连接和同活性集热化学要求 | 缺可验证的完整坐标、局部占位以及匹配鞍点。需要先恢复来源；若无法恢复，再提出新结构准备并经审查。生产路径或图像未生成。 |

实际预检对 IS、FS、HCO 均返回 `VFA_HARD_GATE_FAILED`。各自失败项为 `partial_hessian_policy_bound`、`scope_review_accepted`、`scope_review_identity`，允许动作列表均为空。CPU 集群 SSH 被重置，未核实实时配额、重复作业和远端 POTCAR，批准核时为 0。本地诊断与生产使用不同的电子/振动展宽口径，热校正与原电子能须维持各自绑定。**生产输入有三套可供审核，当前可提交 0 套。** [逐作业预检及文件摘要](research/fe110_preexecution/atomistic/preflight_summary.json) · [资源、缺项及执行门](research/fe110_preexecution/atomistic/qualification.json)

## 16. 复现、状态与交付

以下 PowerShell 命令重放原生结果解析、确定性积分、观测量比较和本地输入预检。选择新的输出目录。Zacros 原始文件保存在 `D:/SBQ123_fe110_preexecution_run/kmc`，其中有每个种子的 deck、plan、receipt、general、specnum 和 procstat；原生结果的 hash 在对应回执中。原始 MATLAB 日志、输入回显和错误记录分别保存在同级的 `catkinas-01`、`catkinas-02-ode`，完整 ODE MAT 在 `matlab-ode15s-windows`。[证据清单](research/fe110_preexecution/SHA256SUMS)

```powershell
$repo = 'D:/sbq32-fe110-preexecution'
$study = "$repo/research/fe110_preexecution"
$work = 'C:/Users/86177/Desktop/work'
$raw = 'D:/SBQ123_fe110_preexecution_run'
$py = 'C:/Anaconda/python.exe'
$matlab = 'D:/BaiduNetdiskDownload/bin/matlab.exe'
$fresh = Join-Path $env:TEMP ('fe110-preexecution-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $fresh | Out-Null
& $py -B "$study/mkm/check_mapping.py" $work "$fresh/mapping.json"
& $py -B "$study/kmc/analyze.py" --root "$raw/kmc" --owner $work --out "$fresh/kmc"
& $matlab -batch "addpath('$study/mkm'); closed_transient('$repo/research/fe110_transient/native_preview/catkinas/INPUT_phase25.m','$fresh/ode')"
& $py -B "$study/mkm/compare.py" "$fresh/ode" "$fresh/kmc/native-ensemble.csv" "$fresh/comparison.csv"
& $py -B "$study/atomistic/prepare.py" $work "$fresh/vasp"
```

现有 Research Session 通过同一 SQLite 实例恢复，未新建科学数据库。恢复时没有待协调的运行作业，结束时再次暂停。文献、原生动力学和结构审核的具体证据归入各自专业记录。辅助 RSI 入口本次因完整请求超过自然语言目标长度限制而拒绝，未产出本轮建议或已应用经验；专业模块、原始文献和求解器的上述实际证据仍可逐项复查。[Session 审阅记录](research/fe110_preexecution/director/state.json) · [本机 RSI 看板](C:/Users/86177/Desktop/fe110_rsi_experiments/rsi_runtime_policy_20261030/policy_store/dashboard/index.html)

负责人确认后，先运行 `& 'D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/venv/Scripts/python.exe' -I -B -m sbq123.common.research_agent session resume --db 'D:/SBQ123_fe110_literature_run/session.db'`。每套 VASP 工作分别绑定审核后的范围、确定的结构/PAW 哈希、主机、预算和用户授权。准备包的 `run_commands_powershell` 已给出从 preflight、执行门检查直至将来获准后提交的完整命令与退出条件。当前没有 `START_VFA` 授权；没有生产作业执行。[负责人批准后使用的命令](research/fe110_preexecution/atomistic/qualification.json)

本轮相关接口回归 90 通过、1 跳过（需单独批准的历史原生基准）；VASP 输入、NEB 执行门及热化学回归 113 通过；KMC 模块回归 43 通过。各套件单列，历史验证不计入本轮运行。[接口 JUnit](D:/SBQ123_fe110_preexecution_run/native-regression.xml) · [原子计算准备 JUnit](D:/SBQ123_fe110_preexecution_run/atomistic/tests.xml) · [KMC JUnit](D:/SBQ123_fe110_preexecution_run/kmc/adapter-regression.xml)

本轮另有 5 项首次断键分析专项测试全部通过。50 次 Zacros 进程调用中，首次 deck 格式错误已保留，后续 1 次试跑、36 条主轨迹和 12 条敏感性轨迹均正常结束。完整原生输入输出已打包，逐文件读回核对。Zacros 压缩包 SHA-256 为 `c3ea5333d48e528b76074210570bbd43680ac360d5644681bcf9294b895424e9`，CATKINAS、MATLAB 与回归日志压缩包为 `1f3474c6b396be9a7c44c9490acefad711c462ea29d91063f36e74bfce123822`。[Zacros 原始证据](D:/SBQ123_fe110_preexecution_run/kmc-native-raw.zip) · [MKM 与测试日志](D:/SBQ123_fe110_preexecution_run/FE110_solver_logs_and_MKM.zip) · [原生执行核验记录](research/fe110_preexecution/kmc/verification.json)

主工作区的 `repo-state sync --safe-only` 退出码为 2。工具检测到 `configs/kinetics/scientific_intake.schema.json` 的证据哈希发生变化，状态投影未同步。保留此项供主工作区负责人核对。独立进程已读回本轮科研会话及四份执行回执，生产任务仍为 `awaiting_approval`。[同步日志](D:/SBQ123_fe110_preexecution_run/workstation-sync.log)
