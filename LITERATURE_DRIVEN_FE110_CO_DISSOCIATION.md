# Fe(110) 上 CO 首次断键的文献驱动研究

**负责人审阅状态：参考模型已运行，真实 Fe(110) 的 CATKINAS/Zacros 原生动力学验收仍受阻。** 在 Yin 等人同一 4H 预覆盖晶胞的能量剖面上，600 K、独立构型、共同前因子和单位简并度给出直接断键 91.08%、经 HCO 断键 8.92%、经 COH 约 1.06×10⁻¹³（比例）。HCO 两步的前因子相对提高约 10.21 倍，直接与 HCO 路径的贡献即相等。优先补充的数据是 HCO 返回 CO 与继续断键的相对速率。当前证据不足以给出真实表面三条路径的绝对通量排序。[Yin 原文](https://doi.org/10.1016/j.jcat.2019.03.007) · [同源补充图 S4](https://ars.els-cdn.com/content/image/1-s2.0-S0021951719301095-mmc1.docx)

## 1. 研究问题与范围

研究对象是预先投料后、封闭的铁磁 bcc Fe(110) 台面。Yin 算例取 p(4×4) 原胞超结构，每个已投料区域有 1 CO 和 4 H，按每个表面原胞一个参考位点折算为 1/16 和 4/16 ML。Gong 的独立算例为 1 CO 和 2 H，对应 1/16 和 2/16 ML。模型均选 600 K，无气体持续进料。通过改变已投料区域比例考察平均初始覆盖度；局部构型内的 H 数固定。主要观察量为每个已投料区域**首次发生 C–O 断裂**的分支、每个表面原胞的正反通量以及吸附原子 C*、O* 的覆盖度。CH* 和 OH* 单列。[模型配置](research/fe110_transient/kinetics/model-input.json)

本地基线为 `codex/stage1-stage2-readiness`，提交 `452d948bfa1d8a9b29ddcf27bc9ea2968bcfecd6`，树 `b8e15970dac074a822f09a2241b54c7065b3f8f2`，初始工作树干净。其 origin 为本地 `D:/ae52-3249712/src`。新建本地子分支 `codex/fe110-literature-transient`。既有科研工作区 `C:/Users/86177/Desktop/work` 提供原始资产和既有模块，运行所用模块与软件的摘要保存在验证记录中。[模块及可执行文件摘要](research/fe110_transient/kinetics/gates/native-gates.json)

## 2. 文献检索与原始资料

先用项目白名单校验 11 条不重复记录，再用 BM25 和本机 MiniLM 嵌入联合排序。首位为 Fe(211)，其余也缺目标速率。原始论文与 SI 随后按晶面、氢数、反应物、能量参考核验。机器清单含 8 项来源、19 条已发表或派生的记录；另附 Yin 全剖面。原始文件的访问方式、摘要和取值位置均可追溯。Yin SI 原件保存在本机 `D:/SBQ123_fe110_literature_run/primary/yin-si.docx`，SHA-256 为 `d92d66a21e3725485c6406f6728535a9a3332e8421299c6e97a74ae7afedbf83`。[白名单排序](research/fe110_transient/literature/whitelist_rank.json) · [来源与参数清单](research/fe110_transient/literature/evidence.json)

| 来源 | 取证位置及用途 |
|---|---|
| Yin 等，2019 | 方法 §2、SI 图 S4 第 S18 页，同一预覆盖 Fe(110) 剖面包含全部五步。表 S4 原印直接步反应能 0.68 eV，图 S4 两端相减为 −0.67 eV，本次保留两处原值并只用图内差。 [原文](https://doi.org/10.1016/j.jcat.2019.03.007) |
| Gong 等，2020 | 本文表 3 和 SI 图 S5。裸 Fe(110) 的 600 K 正向速率及另一套直接/HCO 同源剖面。未将 K₂O 促进表面或 Fe(211) 数值带入。 [原文与表 3](https://www.mdpi.com/2073-4344/10/5/527) · [SI](https://mdpi-res.com/d_attachment/catalysts/catalysts-10-00527/article_deploy/catalysts-10-00527-s001.pdf) |
| Wang 等，2014 | 表 2 第 1997 页、SI 图 S12。无 H 的 Fe(110) 首次断键覆盖度序列，用于检验覆盖度趋势。 [原文](https://doi.org/10.1021/cs500287r) |
| Li 等，2019 | 表 1 和 §3 的出版商预览给出 HCO 形成随覆盖度变化的势垒。完整 SI 与各氢构型未核验。 [原文](https://doi.org/10.1016/j.susc.2019.121456) |
| Jiang 与 Carter，2004 | 图 5 的纯 Fe(110) 直接断键剖面，末态涉及嵌入 C，需先核对盆地。 [原文](https://doi.org/10.1016/j.susc.2004.07.035) |
| Amaya-Roncancio 等、Elahifard 等、Broos 等 | Fe(100) 的 MKM/KMC 与 DFT 工作为机制对照，θ-Fe₃C 是另一物相。其数值均未进入 Fe(110) 速率模型。 [MKM/KMC](https://doi.org/10.1016/j.molstruc.2019.127188) · [Fe(100)](https://doi.org/10.1002/cphc.201100759) · [θ-Fe₃C](https://doi.org/10.1016/j.cattod.2019.02.015) |

## 3. 参数提取与 4. 适用性审查

下表为从 Yin 图 S4 的原始能级相减得到的值，单位 eV。该论文默认含 ZPE 修正，使用自旋极化 PAW-PBE、400 eV、四层 p(4×4) 铁磁 Fe(110)，固定底层。图中初始 CO+4H 为 −5.00 eV。五步共享一个组成、一个参考和一个 slab，适用于该局部构型的势能比较。将这些能差用于动力学属于有明确假设的外推；热力学标准态和有限温度活化熵仍须独立取得。[逐点原始能量、出处与计算条件](research/fe110_transient/director/yin_profile.json)

| 路径与方向 | 正向势垒 | 逆向势垒 | 产物减反应物 |
|---|---:|---:|---:|
| A：CO → C + O | 1.47 | 2.14 | −0.67 |
| B1：CO + H → HCO | 1.28 | 0.32 | +0.96 |
| B2：HCO → CH + O | 0.63 | 1.71 | −1.08 |
| C1：CO + H → COH | 3.01 | 2.11 | +0.90 |
| C2：COH → C + OH | 1.23 | 2.19 | −0.96 |

Gong 表 3 给出的 600 K 正向速率依次为 7.12、3.69×10⁸、2.24×10⁶ s⁻¹，对应原文 CO+2H → CHO+H → CH+O+H → C+O+2H 的三个步。沿这条限定序列可用物理秒计算。逆速率、其他竞争路径和任意覆盖度的速率不能从这三个数直接得到。Gong 图 S5 的 A、B1、B2 正向势垒为 1.51、1.31、0.46 eV。[原文表 3](https://www.mdpi.com/2073-4344/10/5/527) · [补充图 S5](https://mdpi-res.com/d_attachment/catalysts/catalysts-10-00527/article_deploy/catalysts-10-00527-s001.pdf)

Wang 的 H-free 表 2 在 CO 初始覆盖度 1/12、2/12、3/12、4/12、5/12 ML 下，首个断键势垒分别是 1.51、1.48、1.57、1.53、1.70 eV。Li 的 HCO 形成在 0.04、0.06、0.11、0.25、0.50、0.75 ML 下为 0.95、1.06、1.11、0.61、1.07、0.74 eV。这些数据提示覆盖度趋势可以非单调。它们没有共同的局部旁观 H 排列，因此没有跨表拟合统一的覆盖度校正。[Wang](https://doi.org/10.1021/cs500287r) · [Li](https://doi.org/10.1016/j.susc.2019.121456)

SBQ123 的本地直接电子能垒 1.35020905 eV 只出现在本地科学资产清单。其直接三联作业为 9558184 / 9656664 / 9622455，独立能量分支和五层 slab 均有来源。该值对本地电子能问题已有资格，本轮两套文献模型的参数表均未使用它。[本地资格与原始记录](STAGE1_STAGE2_READINESS.md)

## 5. 最小反应网络

以 * 表示空位，单占位近似下五个可逆步为 CO* + * ⇌ C* + O*、CO* + H* ⇌ HCO* + *、HCO* + * ⇌ CH* + O*、CO* + H* ⇌ COH* + *、COH* + * ⇌ C* + OH*。每步 H、C、O 和参考位点守恒。旁观 H 在区域能量剖面中逐点保存，化学计量方程中相互抵消。模型没有水、甲烷或氧去除循环；得到的是封闭初始剂量的瞬态。真实的吸附位型、齿数、邻接和空位组合仍影响可发生的事件数。[机器可读网络](research/fe110_transient/kinetics/gates/network-definition.json) · [五步共享数据集](research/fe110_transient/kinetics/gates/shared-native-dataset.json)

## 6–7. CATKINAS 与 Zacros 的输入、输出和运行边界

两个原生适配器分别读取同一份五步物理数据集，均返回 `Kinetic dataset is blocked for export`。CATKINAS 的项目网络映射 CLI 退出 2。已查到 CATKINAS.p、MATLAB R2025b 和 Zacros 4.0 并核对二进制摘要。阻断发生在组装阶段，两个求解器均未启动，本轮没有 Fe 原生 MAT、事件日志、独立 Zacros 种子或原生 MKM/KMC 对照结果。[两个引擎的实际返回](research/fe110_transient/kinetics/gates/native-gates.json) · [CATKINAS 映射](research/fe110_transient/kinetics/gates/catkinas-mapping.json)

另将同一个 Yin 无量纲独立区域模型送入现有两个文本渲染和回读接口。CATKINAS 读回五个可逆方程和初态，Zacros 读回十个定向事件和类型。两侧系数逐一相符。一个格点代表一个完整的 CO+4H 反应区域，没有指定真实 Fe 位点长度或扩散事件。原生格式中的数值时钟均为同一个无量纲单位。这个检验覆盖传参，原生物理资格仍由上一段的出口决定。[CATKINAS 输入](research/fe110_transient/native_preview/catkinas/INPUT_phase25.m) · [Zacros 输入](research/fe110_transient/native_preview/zacros/) · [双端回读](research/fe110_transient/native_preview/readback.json)

## 8. 覆盖度和通量随时间变化

下图来自实际运行的参考模型。Yin 的时钟为无量纲 u = t ν exp[−1.28 eV/(kBT)]，ν 未知；Gong 子模型按配好的初态使用原文速率，以秒计时。两种横轴不可直接换算。

![参考模型的实际通量及覆盖度](research/fe110_transient/kinetics/observables/transient.png)

全部区域预投料时，Gong 子模型在 0.05 s 给出 θ(C*) = 0.01872032 ML、θ(O*) = 0.01872046 ML，正向 C–O 断裂通量为 0.31171032 次/(表面原胞·s)。在 0.20 s，通量降为 0.10713335，原因是有限的 CO 初始剂量逐步耗尽。它是只允许文献正向序列的预测。将已投料区域比例改为 1/4、1/2、1，使初始剂量和总响应按比例变化；真实表面改变 H 或 CO 排列时可能偏离这种缩放。[Gong 完整时间序列](research/fe110_transient/kinetics/observables/gong-forward.csv) · [Yin 各步正向、逆向和净断裂通量](research/fe110_transient/kinetics/observables/yin-reversible.csv)

## 9. 均值和随机参考比较

Yin 的可逆主方程保留了 HCO、COH 返回 CO 的几率，最大概率归一残差 3.11×10⁻¹⁵。Gong 的正向独立区域模型另用随机等待时间采样；样本量 64、256、1024、4096，每种规模 16 个独立种子，各检查 0.05、0.2、1 s。相对解析期望，断键比例的最大偏差为 1.48 个理论标准误。这些结果验证独立区域参考问题的数值实现。空间相关、真实 Fe 有限晶格收敛以及两个原生引擎间的数值误差仍无实测结论。[随机种子与样本](research/fe110_transient/kinetics/observables/gong-independent-samples.csv) · [规模和窗口](research/fe110_transient/kinetics/observables/gong-size-window.csv)

## 10. 敏感性与替代解释

共同前因子假设下，HCO 第一阶段较容易发生，但 HCO 返回 CO 的势垒仅 0.32 eV，小于继续断键的 0.63 eV。按首次形成 HCO 计数会高估 HCO 对断裂的贡献。每次只移动一个鞍点 ±0.05 eV，直接路径比例范围为 79.52%–96.41%。以相同倍数调节 HCO 两个步骤的正逆前因子可保持各步平衡比，倍数为 10 时 A 与 B 约为 50.52% 与 49.48%，为 20 时约为 33.80% 与 66.20%。这两组扰动是情景，没有给它们赋予统计置信度。这里的 COH 值取决于 Yin 图中 3.01 eV 的入口势垒，单一强抑制结果不足以否定真实表面的 COH 机理。[鞍点敏感性](research/fe110_transient/kinetics/observables/yin-first-cleavage-sensitivity.csv) · [前因子敏感性](research/fe110_transient/kinetics/observables/yin-prefactor-sensitivity.csv)

## 11–12. 研究状态、限制与缺失证据

现有 Research Session 已暂停，UUID 为 `412e6069-ce3b-43fe-9e19-cbb9165c3997`。Director 保存了假设、支持及相反的解释、待查证据和任务状态。既有 Atomistic Specialist 对真实来源运行两轮脚本式委派，完成一次受限读取，返回 `authorization_required`。宿主把这个委派终态记为 `failed`。准备包单列 `AWAITING_APPROVAL`。文献与动力学职责由本轮协作角色调用现有模块完成，当前发行版 CLI 仅提供 Atomistic 的具名专业委派入口。其 adaptive case 限于 synthetic 协调记录，真实文献与科学裁决存于单独的哈希绑定文件。当前没有三位软件内置 Specialist 完成原生闭环的证据。[Session 快照](research/fe110_transient/director/session-snapshot.json) · [证据与决策](research/fe110_transient/director/scientific_decision.json)

影响结论的缺口依次为：① 同一 4H 预覆盖下的 HCO 回到 CO 与走向 CH+O 的熵、简并度及彼此可比的正逆速率。② 可审查的初态占位、可用空位、真实近邻与横向相互作用。③ 同参考态下的反应自由能、逆向参数和适用温区。④ 来自两个原生引擎的同定义可观测量与独立样本。两篇论文氢数不同，二者间的差别不能单独归因为 H 覆盖度。

项目 RSI 本轮执行只读科研资料审阅，选用 0 条已采纳经验。其建议是先核实版本和原始文献输入。本轮已完成本地 Git 身份检查、原始 SI 取值和速率来源核验。[RSI 原记录](D:/SBQ123_fe110_literature_run/rsi/review.md) · [看板](C:/Users/86177/Desktop/fe110_rsi_experiments/rsi_runtime_policy_20261030/policy_store/dashboard/index.html)

## 13. VASP/NEB 准备包

1. **先恢复已做的端点。** 作业 9606914–9606917 仍有远端来源位置，部分 formyl 起点已有技术收敛。此次只读 SSH 在握手时被重置，尚缺 CONTCAR/OUTCAR 的现时哈希。须核对氢实际与 C 还是 O 成键、原子顺序、旁观 H、初始覆盖度及末态，避免把吸附朝向当作异构体。
2. **直接路径的两套有限位移输入已生成。** 使用已验收的 IS、FS 坐标、元素顺序与既有 TS 的 C/O 局部活性集。两套各有 INCAR、KPOINTS、POSCAR 和赝势元素清单，八份文件独立重建一致。TS 解析为 6 个活性模，唯一虚频 −537.451689 cm⁻¹。电子能分支 SIGMA=0.20 eV；局部 Hessian 复用原 TS 的 SIGMA=0.10 eV，只供热校正审查。两端合计约 370 核时，估算基于已有 TS 频率作业。[IS、FS 与验证记录](research/fe110_transient/atomistic/direct_vfa/validation.json)
3. **优先解决 HCO 能否继续断键。** 先审查同一初态、氢映射和热校正，成对区分 B1 逆向与 B2 正向。C1/C2 保留独立状态；四个鞍点按能否改变排序分步批准。每条路径需要兼容的 IS/FS、受审查的 NEB 初带、Dimer 模式、VFA 方向与连接、同活性集热化学。缺少匹配坐标的步骤只提供输入契约。含 H 的新原子顺序须重绑赝势哈希。未提交任何作业。[CatalystModelSpec、分步成本、闸门与批准状态](research/fe110_transient/atomistic/preparation.json)

## 14. 可复查命令与最终验收

在 PowerShell 中重放时，选择新的输出目录。下面命令恢复检查、重建输入、运行参考计算。正式数据集资格一旦补全，再由同一网络映射和两个适配器生成可批准的原生输入。

```powershell
$case = 'D:/sbq32-fe110-literature-transient/research/fe110_transient'
$work = 'C:/Users/86177/Desktop/work'
$py = 'C:/Anaconda/python.exe'
$agent = 'D:/SBQ123_stage1_stage2_readiness_acf5ecc/verification/venv/Scripts/python.exe'
$db = 'D:/SBQ123_fe110_literature_run/session.db'
$out = Join-Path $env:TEMP ('fe110-replay-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $out | Out-Null
& $agent -I -B -m sbq123.common.research_agent session inspect --db $db
& $py -B "$case/kinetics/transient.py" --out "$out/observables"
& $py -B "$case/kinetics/formal_gates.py" --owner $work --out "$out/gates"
& $py -B "$case/director/native_preview.py" $work "$out/native-preview"
& $py -B "$case/atomistic/prepare_vfa.py" $work "$out/direct-vfa"
Set-Location $work
& $py -B -m scripts.baseline_mkm.network_mapping "$out/gates/network.json" --dataset "$out/gates/shared-native-dataset.json" --report "$out/mapping.json"
```

现有数据运行最后一条会返回退出码 2。收到负责人决定后，用 `& $agent -I -B -m sbq123.common.research_agent session resume --db $db` 恢复研究记录。端点恢复的精确 SSH 命令与后续建带模板保存在准备包的 `resume_after_owner_review_powershell` 和 `post_endpoint_plan_command_template`。真实执行命令依赖尚未签发的数据集、端点和计划摘要。

本轮 Windows 回归按运行分别为：已安装父版 common wheel 的 Research Agent 180 项通过；科研模块的检索、反应网络、原生输入和映射 101 项通过；独立适配器回归 59 项通过；输入与热化学 68 项通过。测试有交集。工作区状态同步另以退出码 2 报告 `evidence hash changed: configs/kinetics/scientific_intake.schema.json`。本轮未修改那份绑定。以上测试和既有原生软件对照均不计入本次 Fe 原生计算结果。[Agent JUnit](D:/SBQ123_fe110_literature_run/agent.xml) · [科研模块](D:/SBQ123_fe110_literature_run/owners.xml) · [适配器](D:/SBQ123_fe110_literature_run/adapter-regression.xml) · [VASP 输入/热化学](D:/SBQ123_fe110_literature_run/atomistic-tests.xml) · [状态同步日志](D:/SBQ123_fe110_literature_run/workstation-sync.log)
