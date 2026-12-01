# SBQ123 Stage 1 收口与 Stage 2 Fe(110) 准备审查

**就绪裁定：可复用 Fe(110) 直接 CO 解离的电子能垒，真实 C1 双闭环尚未就绪。** 优先核对 H 辅助端点与直接路径热化学，再由负责人选择工况和可观测量。本轮只读盘点在实施前完成。Benchmark A 需要至少一轮真实、合格的新计算回写及动力学重算。Benchmark B 需要至少两个有来源边界的竞争模型及能区分它们的观测。

## A　基线与证据边界

| 来源 | 已核实的身份与用途 |
|---|---|
| 冻结候选 C | `D:/sbq32-structure-assessment-closure`，分支 `codex/generic-structure-assessment-audit-closure`，提交 `acf5ecc5fb1c9f2ec154c984b2796c447a8b47f3`，树 `13701a20ab76e7d8ce563e7e70c84939bb71a918`，父 `aa1bf5fce39b85069f1682c74a3c42db673302a0`。开始时工作树干净。Git 通用目录为 `D:/ui32-5479249/src/.git`。该候选的 `origin` 是 `D:/ae52-3249712/src`，后者指向本地 `replacement.bundle`。 |
| 科研工作区 W | `C:/Users/86177/Desktop/work`，分支 `refactor/v2-architecture-repair`，有既有未提交改动。这里的 `sbq123` 远端为 `https://github.com/q2214299493/sbq123.git`，`origin` 为另一个 `sbq.git`。仅从 W 读取原始输出、Registry 和业主审核。文件摘要约束本次观察；本地分支关系不能证明远端合并或发布。 |
| 规则来源 | `D:/SBQ123_计算科研智能体_完整交接与开发规范_v2.0.1.docx`，SHA-256 `4b6ffbd87887ebfd30a865b905f55cb727ebb4b93e2800388d670868bc63008d`，§5、§8、§10。沿用三平面、一个 Director、按需三位 Specialist、共享状态、证据治理与 Proposer–Critic–Gate；五种知识记忆机制、三层上下文及内外科研循环仍是目标契约。 |
| 既有软件验证 | Windows 审查在 `D:/SBQ123_structure_assessment_closure_review/delivery/AUDIT_RESPONSE.md`。Linux 在 `D:/SBQ123_linux_launcher_acf5ecc/delivery/FINAL_VERIFICATION.md`：结构 121 通过、可靠性 4 通过，Agent 178 通过及一个具名 Windows 专属跳过；三个 wheel 独立重建一致。规范中“Linux 待验”已由该后续回执更新。本报告单列新执行检查。 |

只读查询远端 heads 时，`main` 为 `1e899d0d91e0948ed3739b9d623dbbe9e31de637`，未返回同名候选分支。本地提交图确认该 main 是冻结候选的祖先，反向检查退出 1。此检查只覆盖所查的两个分支。

## B　Stage 1 能力复用与缺口

“已验证”限于对应操作；“部分实现”表示仍有未满足的契约；“缺失”限于本次检索的候选实现；“本基准暂不需要”表示可先推进其他有证据支撑的步骤。下表代码路径相对 C，Agent 模块均在 `src/sbq123/common/research_agent/`。

| 能力及判定 | 复用与直接证据 | 实际缺口、影响及退出条件 |
|---|---|---|
| ContextBuilder · 部分实现 | `planning.model_input` 传目标、前提、观察与历史；`atomistic.run` 传任务目标、条件、依赖、证据 ID；两个 Specialist loop 有动作反馈、快照和时间/回合/动作边界。Session SQLite 可恢复已提交状态。 | 全局锚点、角色任务切片和短时执行窗口各有部分数据；统一组装入口、输入 token 预算和 P0 超限显式阻断缺失。token 用量记录不等于输入限制。现有整轮结束日志不足以证明中途断电后精确恢复 Specialist。反证、审查否决和 stale 警示尚未在所有切片上验证。已复现的否决丢失见 E。 |
| 共享科学知识库 · 部分实现 | `skills/catalysis-data-retrieval/references/sources.yaml`、`src/sbq123/common/workflow/catalysis_retrieval/{records,ranking,workflow}.py` 复用白名单、BM25 和可用语义向量。来源、适用范围及目标匹配由 `adsmind_lite/evidence_lifecycle.py` 的 `assess_evidence/require_transferable` 把关。 | Windows Python 3.13.9 / SQLite 3.51.0 内存 FTS5 探针成功；精确范围过滤只召回 Fe(110) 测试行。未找到生产 FTS5 共用索引，亦未证明文献、方法与已批准失败经验可统一按角色召回。阅读/检索不能提升科学资格。新建数据库、通用向量平台对当前资产查验暂不需要。 |
| 假设生命周期 · 部分实现 | `planning_contract.hypothesis` 与 `planning.revise` 保留正反证据、未决前提及版本；状态有 unresolved/supported/challenged/contested，`session.rows` 叠加人工 rejected、理由、原 evidence_status。 | proposed/active 的管理阶段、科学 falsified 与证据不足 inconclusive 缺少完整独立表达。人工否决可能是范围不适用，不能自动解释成科学证伪。Benchmark B 需保留 θ-Fe₃C、χ-Fe₅C₂、ε-carbide 等相互竞争的模型，至少两个有证据边界的 ModelSpec、一个区分性观测及前后版本。 |
| 方法适用性 · 部分实现 | `qualification_registry.{compatibility,comparison_conditions,adsorption_energy}` 和 `qualification.comparisons` 约束参考、磁态、占据、晶胞等；`workflow/aqcat25_calibration.py` 标注 OOD/单模型限制；`workflow` 及原 TS owner 分别把关模式、分支、连通性和执行。 | 可按用途复用这些分立规则。未证明一个跨操作策略能够为“几何筛选/合格鞍点/自由能/定量速率”自动选择保真度。A 先复用已验 DFT；MLIP/Committee/Sella 只对新缺口做有域检查的筛选，OOD 不作永久剪枝。 |
| 来源及依赖 · 部分实现 | 现有 Evidence、Calculation Registry、兼容性指纹、态/参考结果 ID、原文件哈希；`session.verify/rows` 与 `session_tasks` 检验直接依赖、局部阻塞，`evidence/kinetic_data/project_inspection.py` 可在读取时检查绑定。 | 历史计算完成与当前资格分开。没有证明已完成上游参数撤销会沿 DFT→热校正→速率→两个引擎→发现建议全链自动标 stale。第一条链应以有版本的消费记录复核哈希；替换上游后测试受影响链失效、独立支路保留、历史可重放。 |
| 风险门 · 部分实现 | W `configs/skill_routing.yaml`、`scripts/ts_strategy_engine/execution_gate.py` 的 `require_action`、持久任务审批及 Registry 业主审核已有分工；测试覆盖拒绝无授权或变化的证据。 | 已验证单项执行门；覆盖所有操作的统一风险等级、费用及可逆性策略尚未证实。只读准备、可写草案、提交计算、登记结果、科学接受分别授权。已有资格优先使用原门，新的全局权限系统暂不需要。 |

## C　Fe(110) 科学资产清单

主记录为 W 的 `data/project_registry.sqlite3`，本次以 SQLite URI `mode=ro` 查询。本次观察的主库文件 SHA-256 为 `258f4ce1a103971721c9c085eca07ac5fb1b2461fb61370fba1fc726eeaabd61`。数据表状态和逐项文件绑定才决定资格。区分原字节复核、历史远端审计回执和未重验候选。

| 资产 | 身份及实际复核 | 可用于何种判断 |
|---|---|---|
| 裸板、气相及吸附 CO | 五层 3×3 Fe45，底部固定 18 个 Fe，真空 15 Å。裸板 9557161、气相 CO 9733110、CO 顶位 9558184 的最终 TOTEN 为 −355.28228943、−14.81006485、−372.01291708 eV。裸板/气相原 OUTCAR SHA-256 分别为 `a1746da51a6faa0a87e272ab760f2dab135fadcdc288850b51a5528e82453849` / `678de013d90d983cfc638cb63cbe7fddba330630c63c7cc44ac907dbd2870fc7`。 | 按已审三项之差，顶位 CO 吸附电子能 −1.92056280 eV。闭壳层 CO 气相按独立参考协议使用 ISPIN=1。 |
| 吸附库 | 接受的三项参考记录 19 条。CO 三个位点 −1.920563～−1.709049，H 四个 −2.969514～−2.288586，O 四个 −6.751338～−5.176405，OH 四个 −4.132513～−3.227458，H₂O 顶位 −0.322320，C 三个 −8.001408～−5.537022，单位 eV。逐条算术复核误差小于 10⁻⁷ eV。H/O/C 为相应原子参考。 | 五项迁移后重复结构不另计独立吸附态。18 个历史吸附 OUTCAR 本次依据既有远端审计哈希，非本轮远端重新解析。回执 W `calculations/fe110_step12a_registry_backfill_20260828/provenance/step12a_remote_audit.json`，SHA-256 `da01f34aa3608be8be71a4859b14efc590ed4ce9419342de4bb202cdf0f5f635`。 |
| 直接 CO 解离端点/鞍点 | IS 9558184、Dimer TS 9656664、FS 9622455；三态原始 TOTEN 为 −372.01291708、−370.66270803、−372.71928137 eV。CONTCAR SHA-256 依次 `6ed0dcc7bc57e30bce0eca23a94e6b8823dfc543a6bc943dccffcda531daadbf`、`bc2d62ba76177adaaee688d13e3d10b6305b79b7fe87258bdbc353f494a3e348`、`08ab46f9210e7f2e810eacaa0481c8e1ad3bbf64fc729f21fd66f5ef6ef88d6a`。 | W `calculations/fe110_co_dissociation_neb_20260718/diagnostics/formal_barrier_sigma0p20_20260807/formal_barrier_manifest.json` 摘要 `9fa49b0b3dffc481154b13d835502e77a3f27e64a4d7d43f9ca3ee0e530753c2`；同目录 `formal_ts_acceptance_review.json` 摘要 `392c9d8cefdb17a91b7d4f9d2bc37d85e6481b1ff35fc7971407019966e77329`。 |
| NEB、Dimer、VFA | 直接路径已有路径和正式 Dimer/振动审核。Fmax 0.016036 eV/Å、曲率 −17.98604 eV/Å²；VFA 9694935 的第 6 模为 −537.451689 cm⁻¹，方向投影 0.983742。业主 Grade A。 | 按已审范围复用电子鞍点。该记录未提供已验证的双向下坡结果，原审核未要求；C/O 局部 Hessian 尚不能证明热化学活性集收敛。另一条 INT06→MID 的 CI-NEB 9796856 与 VFA 9798421 属于 C₂HO。 |
| H 辅助候选 | HCO/formyl 的 C 端 9606914、9606915 与 O 端 9606917 有技术收敛记录；9606916 在 300 步后未达离子收敛。HCO 与 COH 的气相参考 9606863 / 9606898 分开。 | 初始结构/历史线索。未在六组正式能垒中找到 C₁ 的 HCO 或 COH 断键能垒。原远端文件本轮 SSH 在认证前因连接重置未复核；既不能判为遗失，也不能据此重算。 |
| Benchmark B 对照 | `D:/SBQ123_stage1_fe3c_co_review/delivery/README.md` 和结构审查包 `cases/carbide/request.json` 对应 θ-Fe₃C (010) cut 0 裸板，分组后 slab SHA-256 为 `cb1c4d57cc4c862bbaa9d41b7fbb356a305c807a87e97d04c3b4cdd563a70e19`。三个待审位点只有支撑原子。 | 尚无这三处正式 CO 坐标、吸附能或操作条件下活性相资格。该记录不足以给 χ/ε 或其他终止面定论。 |

**电子能垒复核。** 读取 Registry 六组记录，按 18 个 IS/TS/FS 角色核对 17 个不同 OUTCAR 的哈希和末步 TOTEN，重新计算正向、反向和反应能，18 项差值均在 10⁻⁷ eV 内。11 月 17 日盘点的四组是较早快照；11 月 18 日新增两组有独立登记回执。每一行在本行分支内计算。

| 归属与反应 | IS / TS / FS 作业 | 正向 / 逆向 / 反应能，eV |
|---|---|---|
| C₁，CO* → C* + O* | 9558184 / 9656664 / 9622455 | 1.35020905 / 2.05657334 / −0.70636429 |
| C₁，C* + H* → CH* | 9715450 / 9720181 / 9573951 | 0.88769187 / 0.74146691 / +0.14622496 |
| C₁，CH* + H* → CH₂* | 9701350 / 9709074 / 9622444 | 0.55454713 / 0.06974204 / +0.48480509 |
| C₂HO，MID → FS-A 成 O–H 键 | 9737143 / 9746548 / 9725471 | 1.28582718 / 0.89481705 / +0.39101013 |
| C₂，CH* + CO* → CHCO* | 9839757 / 9998592 / 9842136 | 0.97360174 / 0.31429371 / +0.65930803 |
| C₂HO，INT06 → MID，表面 H 迁移 | 9748648 / 9796856 / 9737143 | 0.16732341 / 0.09964185 / +0.06768156 |

直接路径为 PAW-PBE、ENCUT 400 eV、Γ 中心 5×5×1、ISPIN=2、铁磁种子 `45*2.2 1*0 1*0`、ISMEAR=1、SIGMA=0.20 eV、LDIPOL=false；三态最终磁矩分别为 106.3088516、105.639627、105.2254169 μB。依据 W `docs/01_METHOD_PROTOCOL.md` 的 `fe110_converged_toten_sigma0p20_v1`。旧 clean static 9574228 的 σ=0.10 eV 不进入此差分。C₂ 两项后续证据见 W `outputs/c1_c2_barrier_registration_20261118_v1/registration_verification.json`。

**路径与原始记录。** 直接路径父 ordinary NEB 9640399（image 04）用于产生 Dimer 起点。W `calculations/fe110_co_dissociation_neb_20260718/diagnostics/dimer_handoff_job9640399_image04_20260803/` 中的 `dimer_analysis.json` 和 `dimer_soft_gate_review_ts_acceptance_20260806.json` 保留 DIMCAR 力 0.05994、力矩 0.14817 的软警告及审查；上述正式力值属于相应验收口径。不可用 2.4 μB/Fe 初始种子的 NEB 能量替换正式 2.2 μB/Fe 种子三联。直接 VFA 已绑定 OUTCAR 的 SHA-256 为 `c3b12bc0b11dcd225ce162950511aa6e23d2b54169b4d754fa7be661a8959210`，位于 `diagnostics/ts_validation_review_dimer9656664_mode6_20260806/`。HCO 线索见 W `configs/fe110_adsorbates_oxygenated_main_pilot.yaml`（SHA-256 `20ed15cb556057f5b1d448c5516b68872f47f03a9a89d4fdf76c3e25c9b40171`）及 `docs/02_CURRENT_STATE.md` 的 pilot 段。原始路径 `~/sbq/Fe110/adsorption/pilot_oxygenated_main_20260708`、`~/sbq/Fe110/gas/{CHO,COH}/relax/` 留待恢复。气相回执见 W `calculations/fe110_step12a_gas_references_20260828/provenance/registry_completion_receipt.json`。H、O、OH、C 和水的气相参考分别为 9733111、9733112、9733121、9733114、9558015。原子 H 参考不能按化学式直接当作半个气相 H₂ 的化学势。

## D　阻断条件

1. 直接路径缺同一活性集、约束和参考的 IS/TS/FS 热校正、温度、气相标准态及可审查的速率模型。Registry 中 Gibbs/free_energy/ZPE/entropy 对应结果名的查询未命中；另有局部频率文件及其他反应的 TS 局部 ZPE，应逐件查验。缺登记不能推出缺原始数据。
2. 直接解离 FS 含旁观 O，而 C+H 路径的 IS 不含 O。单独 CO*、H* 或 C* 的能量不能替代相应共吸附端点。9573951 的能量归档缺同目录末态 CONTCAR，先回查关联位置。C₂HO 9833429 的数值力及负曲率通过，末态方向/软残差仍需审查。
3. W `reports/multiphase/phase2_4/fe110_parameters.json` 的版本 `a4191054a20d601a73afadd410d3cf69d3df524b14278f0edff92c7a33870b72` 是 CH+CO 的 C₂ 草案，export_eligible=false。原生映射报告定位到分子 footprint、电荷/位点平衡、可逆性、ΔG、动力学和归一化缺口。不能借用其反应 ID 来声称直接 CO 或 H 辅助 C₁ 网络可运行。

## E　最小实现决定

基线真实 `construct-atomistic` 入口已复现：Session 把 `path.compatible` 裁决为 `rejected`，底层 `evidence_status=contested`；支持 `review`、反证 `crosscheck` 同时保留。构型 Specialist 的实际 `turns.json` 输入却只显示 `contested`，丢失否决及其理由。原因是 `atomistic.run` 在一个任务视图中使用 `session.rows`，在汇总假设时又直接读取原始 decisions。Benchmark B 的跨任务相/路径选择会因此漏读已有裁决。现已在 `src/sbq123/common/research_agent/atomistic.py` 中让两处读取复用同一次 Session 投影。新增 `test_construction_delegation_retains_reviewed_and_unreviewed_hypotheses` 对比委派实收内容与 Session 记录，覆盖否决理由、支持与反对的证据以及独立任务。其余缺口留到对应基准触发，不新增数据库、角色或通用引擎。

本次新执行的验证覆盖以下范围。

- 冻结版已安装 wheel 运行新增回归，退出 1，准确复现 Session 中的 `rejected` 在委派中退回 `contested`。子候选源码的相关测试 35 项通过，修改文件 Ruff 通过。
- 独立构建 common wheel，安装到隔离的 Windows Python 3.13.9 环境后，完整 Research Agent 套件 **180 项通过，0 跳过**。修改模块的源码、wheel 成员和安装文件逐字节一致，SHA-256 为 `6ecc3c2cfd9c3737cd7ccfd7f2da665ba61895e8967a4eb5cf5f9fbf80ca2ba8`。wheel SHA-256 为 `e6af05b2b03ca76c92686336a72f187d24ab74f0044ebd021d821fa6f39bb1ee`。A 节的 Linux 和结构套件结果属于冻结父候选，本轮未在子候选重跑这两项。[原版失败日志](D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/baseline-red.log) · [子候选 JUnit](D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/agent.xml) · [wheel 核对](D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/integrity.log)
- 科研工作区 W 起始审计退出 0，有 106 条既有警告。结束时 `repo-state sync --safe-only` 退出 2，提示 `evidence hash changed: configs/kinetics/scientific_intake.schema.json`。W 的状态投影同步待原绑定复核，此错误独立于子候选的 wheel 测试。[同步日志](D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/workstation-sync.log)

## F　直接与 H 辅助 C₁ 准备

优先用给定覆盖度下的短时观测（例如净 C–O 断裂通量及初始 C/O 覆盖变化）校准最小模型。直接臂为 CO(g) ⇄ CO*、CO* ⇄ C* + O*。另选一条已审核的 H 辅助臂：CO* + H* ⇄ HCO* ⇄ CH* + O*，或 CO* + H* ⇄ COH* ⇄ C* + OH*。每个箭头需要独立的态映射、H 原子去向、邻位、吸附齿数和空位系数；不同构型对应同一物种时先审归并或保留。已有 C+H→CH 只用于后续 C 氢化，不能填 HCO 的 C–O 断键势垒。

若目标改为持续 CO/H₂ 进料稳态，增加 H₂⇄2H*、O*→OH*→H₂O*→H₂O(g) 的排氧、以及与目标产物一致的碳出口。CH₂ 不是甲烷出口；若主张 CH₄ 选择性，需补齐剩余氢化、脱附及竞争产物。先核查归档，再决定需要几组端点校正或 TS；没有证据的环节不赋零能垒、默认可逆率或借用 C₂ 数据。

**最小补项的条件计数。** 对直接臂，先寻找已存在的 IS 与 FS 稳定态局部谱；若两者均无可复用谱，即优先申请两套稳定态频率，并单独评估直接 TS 是否需要扩展活性集。对选定的一条 H 辅助臂，先绑定一个共吸附起点、一个 HCO 或 COH 中间态、一个成对产物端点；最多有两个尚需寻找或验证的基元鞍点。每个端点和 TS 先做历史记录查重。任何需要额外扩散、气体通量或旁观物参考转换的连接都单列，未获连接证据前不把“两步”当作已闭合模型。瞬态只固定初始覆盖度和物种库，并跟踪占位随时间的变化；固定覆盖度条件率与真实进料稳态 TOF 分别说明。

## G　原生 MKM/KMC 最小联调

| 环节 | 已有接口/证据与 Fe 退出标准 |
|---|---|
| 共同化学与条件 | 冻结 network_version、species/atom map、每步方向、质量/电荷/位点守恒、表面面积和参考位点数、T、分压、覆盖度、误差来源。同一标准态下每个可逆步的正逆速率符合详细平衡，单位从每压力/每参考位点到每匹配事件有明确换算。 |
| CATKINAS | C `src/sbq123/mkm/catkinas/{export,local}.py` 和 `compat/baseline_mkm/network_mapping.py`。本地均场根、参数导出、原生执行和已收敛物理解分别验收。W `reports/multiphase/stage_b2_3_1/validation.json` 的历史 Ni/Cu 四步输入及 MAT/log 可作正控。需 Fe 专属映射、正确的分子/空位 footprint、覆盖相关率模型、已绑定原生输入/可执行版本、方向通量、物种收支和稳态残差/分支或适用的瞬态窗口。 |
| Zacros | C `src/sbq123/kmc/zacros/export.py` 对每步校验 initial/final、邻居方向和 patterns_per_reference_site；有条件有效速率表的 activ_eng_eV=0 是系数已在该工况求值，不能解释为物理零能垒。W `reports/multiphase/stage_b2_3_2_1/evidence.json` 和 `stage_b1_4/zacros_qualification.json` 为历史工具对照。需 Fe 晶格、对称/方向简并、单/多齿实体、边界、横向相互作用证据或有范围的无相互作用假设及敏感性对照。 |
| 原生结果对齐 | 用同一初态/工况和分母对比 CO 消耗、正反向断裂事件通量、H/C/O 覆盖和守恒残差。保存可执行及输入/输出哈希。先在共同极限比较，再开启关联/相互作用；逐项排查单位、位点密度、事件重数和取样。独立种子与重启段分别标识，增大晶格及模拟时长，检查热化、分块均值/误差、稀有事件计数；按预先约定的目标精度判定可比较性，不能以一次无事件轨迹判零速率。 |

**接口证据实查。** 在 W，CATKINAS 合成闭环 400 K 记录的 configuration、native log、normalization、receipt、reference、result_record 六项内容哈希与封存记录一致；Ni/Cu 的每参考位点对与每单独位点相差一个因子二，不能直接平移这个分母到 Fe。Zacros 审计索引中 mono、dent、full、interacting、attractive、continuous、split、resume 八个原生归档 ZIP 的 SHA-256 均匹配。split/resume 属同轨迹；称作两个独立种子会低估不确定性。C 的 `kmc/zacros/compat/surface_kmc/study.py` 使用 seed_precision、窗口和尺寸检查，`discovery/ranking/scientific_priority/returned_result.py` 接收经审的新版本；这些接口可复用，本轮没有产生 Fe 原生运行回执。

## H　两个工作流的依赖

Stage 2 提供可核查的结构、能量、反证和资格记录。Stage 1 在委派时传递这些记录的身份、适用范围及业主裁决。若科学输入发生变化，需要重新核对所有依赖它的速率、预测和原生运行回执。该流程允许团队先复查直接解离电子能垒，同时保留 HCO/COH 两条尚待区分的路径。

## I　一条执行计划与退出条件

| 顺序 | 动作 | 可检查的退出条件 |
|---|---|---|
| 1 | Director 在共享状态绑定直接链、已有 C₁/C₂ 记录、竞争 HCO/COH 假设和否决原因，分别标电子/几何/热力学/原生资格。 | 原始 ID/摘要可重放；反证、人工拒绝和缺失信息在委派/恢复后可见；阶段 1 的未完项不会阻断合格的只读分析。 |
| 2 | 负责人确认观测目标、工况、活性集和第二条 C₁ 路径；回查已有端点、稳定态频率和参考。 | 每个所选 IS/TS/FS 有同分支的来源、原子映射和覆盖度；缺项列成唯一任务，与在途/历史任务去重。 |
| 3 | 只对核实缺失的端点、局部谱或区分性鞍点提出最小补算。需要筛选时保留竞争构型和 OOD 警告，经正式门、单独授权后再走 DFT/VTST、模式与连接资格。 | 所选反应分支的 ΔG°、ΔG‡、气体化学势/标准态、率及误差均可追溯；稳定态和 TS 局部活性集一致，虚频处置经审查。 |
| 4 | 用同一已审数据集分别生成并回读两个引擎的输入，获授权后执行最小条件点。 | 计量/位点/详细平衡通过；获得两个真实 Fe 原生回执、独立采样和同定义可观测量。不以 Ni/Cu 控制或局部 Python 解代替。 |
| 5 | 比较不确定性、DRC/敏感度与计算成本，选择能区分竞争解释的一项新计算。 | 记录旧预测/误差与选项；新结果经业主资格门后写入有父版本的参数集，旧派生量标过期，重放两个引擎；用同一指标比较变更前后，记录改善、未改善或推翻假设。此时方可验收真实闭环。 |

## J　需要负责人或 Gemini 判定的问题

1. **基准预注册**：首轮观测量是指定覆盖度下的断裂通量，还是连续 CO/H₂ 进料的稳态周转？请给出 T、分压/初态、归一化分母和期望精度。这决定是否必须补碳、氧出口及其逆反应。
2. **H 辅助路径**：现有 C/O 端 formyl 与 COH 记录中，哪一组有相同覆盖度与旁观物、可验证氢映射和末态的原始证据？如证据不足，保留两条竞争假设，优先做哪一个能区分它们的端点/频率检查？
3. **热化学与空间效应**：C/O-only 直接 TS 的局部谱是否可与所选 IS/FS 共用？哪些表面 Fe 必须纳入活性集，低频、气体参考、位点 footprint 及横向相互作用各采用什么已审依据？以上问题仅准备给审阅者，未向外部发送。

## K　下一阶段可直接复查的命令（PowerShell）

以下命令使用 W 的科研 owner，在原工作目录只读运行。第一组已实测。intake 和映射使用既有 C₂ 负对照。intake 退出 0 并报告缺项，映射退出 2，表示参数资格受阻。申请生产算力须待步骤 2–3 得到新的、绑定输入的单独授权。

```powershell
Set-Location 'C:/Users/86177/Desktop/work'
$py = 'C:/Anaconda/python.exe'
$vfa = 'calculations/fe110_co_dissociation_neb_20260718/diagnostics/vfa_diagnostic_from_dimer9656664_co_only_20260805'
& $py -B -m scripts.thermochemistry parse "$vfa/OUTCAR" "$vfa/POSCAR"
& $py -B -m scripts.scientific_intake reports/multiphase/ch_co_intake_20261119.json --operation thermochemistry
& $py -B -m scripts.baseline_mkm.network_mapping reports/multiphase/networks/network-2a80b67c31201600a1858780bbe6c176b03f489fe24383441fca4f195b395483.json --dataset reports/multiphase/phase2_4/fe110_parameters.json
```

从同一目录读取当前正式能垒，核对电子能量、验证 ID 和兼容性指纹。不要把空热力学查询当作原文件不存在。

```powershell
@'
import sqlite3
from pathlib import Path
db = sqlite3.connect(Path("data/project_registry.sqlite3").resolve().as_uri()+"?mode=ro", uri=True)
for row in db.execute("SELECT reaction_id,ts_validation_id,forward_barrier_ev,reverse_barrier_ev,reaction_energy_ev,compatibility_fingerprint FROM ts_barriers WHERE validation_status='accepted' ORDER BY reaction_id"):
    print(*row, sep=" | ")
db.close()
'@ | & $py -B -
```

审核后的 Fe 数据集与两个引擎各自的配置才可进入原生装配。以下为约定的**未来交付路径**，三个 JSON 尚不是已验收输入；输出目录须新建。该命令只装配文件。实际 native 调度命令依赖后续批准的二进制、场地、预算和回执要求。

```powershell
$case = 'D:/SBQ123_Fe110_C1_owner_approved'
& $py -B -m scripts.native_model catkinas "$case/dataset.json" "$case/catkinas-config.json" "$case/catkinas-input"
& $py -B -m scripts.native_model zacros "$case/dataset.json" "$case/zacros-config.json" "$case/zacros-input"
```

本次 RSI 只读分析为 3 回合、8 次只读宿主动作，选中 0 条已采纳经验，建议先核对原始能量、旁观 O 和合成原生控制的适用范围。上述结论采用 Registry/原文件/业主合同独立核查。[RSI 记录](D:/SBQ123_stage1_stage2_readiness_acf5ecc/rsi/review.md) · [本机看板](C:/Users/86177/Desktop/fe110_rsi_experiments/rsi_runtime_policy_20261030/policy_store/dashboard/index.html)
