# M4 第三轮召回修复报告

沿用崩溃前未提交成果，完成规则 27 的保守确定性修复复验与严格双轮离线验证；**内容验收及全量测试均 BLOCKED**。不通过放宽证据、改金标、改分母或保留字段退步来换召回。

## 1. 冻结目标与输入

- 目标：关闭归因清单中可从明确原文结构恢复的遗漏，逐样例、维度不降低字段准确率，保留所有已配对条目及原正确字段。内容完成条件仍为三样例双轮较差值达到 95%/98%，并完成协议要求的复核。
- worktree：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3`；分支 `fix/m4-round3`；开始 HEAD 与 origin/main 均为 `dafd34344ec53abc00dda8b474a1de2b40c57aba`。开始时仅有用户的未跟踪 `.codex-out/`，未改动它。
- 实际基线：仓库外 `~/.yxdp2/m4-closeout-20261004/real-round2/run-{1,2}` 的 s1/s4/s5 snapshot、calls、facts。本次通过 `--baseline` 禁用唯一新增 recover 接线并恢复规则号 26，证明六组重放事实计数与全部指标和录制基线一致，missing_request=0、contract_drift=0。生产 diff 仅为这一接线及规则号。
- gold 与页面分组：仓库外 `evaluation/gold-candidates` 与 `transcript-coverage.json`；评分器和验收协议未修改。完整页分母仍为 529/1138/453；没有因缺答复排除任何页或维度。
- 提示中部分逐维度数字来自较早轮次；本报告所有前后比较使用同一最新 real-round2 输入。例如 s5 最新诊断召回为 127/152、129/152，手术/操作为 20/22、19/22，不混用历史 71–74%/23% 作为本次基线。
- 本次接续先检查 git status/diff 及 `.codex-out-crash1/codex.log`，保留已有生产与测试改动，没有从头重做。当前分支仍停在 #648 的上述 HEAD；可见 origin/main 已到 #653（`a037c32bb`），本分支尚不包含 #653 的测试隔离/fixture 修复。本次没有导出 main，没有 archive、pull、提交或合并，也没有修改主目录。

## 2. 观察到的链路与最小修复

原文有完整项目/报告 → 模型仅抽其他项目或判 no_fact → 原清单只记录 ITEM_OMITTED → 最终事实缺项。另有字面定性结果括号被模型移除，造成同一项目原值不能配对；报告正文换行时，首行的截短所见不能代表完整报告。

新增 `backend/app/services/patient_record_fact_literal_recovery.py`，在原有 repair_items/repair_splits 之后、覆盖冲突与证据校验之前补充确定性候选。所有候选仍经过 validate_fact，回放发布边界还经过 revalidate_stored_fact。只处理回答完整且没有矛盾的 refs；failed、needs_review、缺覆盖及实际字段与 no_fact 冲突不被提升。新增事实均为 needs_review。

生产接线仅在 `patient_record_facts.py` 增加一次调用并把规则 26 升为 27。保留原 work/atom/ref、模型输入、source_items/source_groups、提示词、模型路由、字段 schema 和来源验证。机构术语仍由 terminology_store/S2 与 S3 固定快照负责，本轮没有写入机构名称、科室、列号、模板栏目顺序或院内缩写。

## 3. 每条规则的通用依据与迁移判断

以下依据是通用结构与版式规律，**不是声称存在一个全国强制统一的电子病历模板**。本轮未引入医院专用词表。

| 新增/修改规则 | 依据 | 为什么现在需要 | 换医院判断 |
|---|---|---|---|
| 恢复项目后括号内定性结果，保留括号、符号和百分数；同一已返项目只补回丢失的括号，不复制事实 | 通用检验/病理报告的“项目名 + 字面结果”结构；括号与正负号属于原始显示，不作临床解释 | 最新录制中有原值但字面结果不完整，s4 本轮检验新增配对 12 条/轮 | 同结构可生效；其他定性写法继续交给语义抽取/术语快照，未证明异院命中率 |
| 明确冒号绑定的检验名称、数值/定性结果和单位，禁止元数据/参考值被当结果 | 通用检验报告结构；名称与结果间明确标点是局部配对依据 | no_fact/只抽同段部分项目掩盖明确原值 | 不依赖固定列位置或项目词典；无线分列但无完整字面配对时不猜值 |
| 明确并列项目的共享定性谓词逐项保留；有计划、分别、部分或例外时不分配 | 通用中文列表与明确共同谓词；来源仍是同一实写句 | 合并事实不足以表达每个明确项目 | 仅结构匹配；不把机构别名或模糊检查组展开为臆测单项 |
| 中文测量标签 + 明确数值/单位，排除条件句、目标、示例 | 全国通行的生命体征记录字段及通用标签—值结构 | 最新 s4 文字测量遗漏，本轮 +1/+2 条；非金标 +2 | 不识别未知缩写；院内简称留给 S2/S3，不从 T/P/R 等院内写法猜字段 |
| 明确日期 + 检查项目名 + 正文，恢复完整所见/结论；下一日期/栏目终止 | 通用报告标题与正文归属、连续换行规律；使用既有同页同文书几何链 | 报告单独首行 no_fact/截断正文；本轮 s4 +1/+2，s5 run-1 +3 | 不按医院模板顺序拼接；跨页/文书/不同报告编号不合并；无明确锚点仍待模型 |
| 完整连续链先于其截短首行；检查名在结论标签再出现时仍绑定唯一“日期+标题”锚点 | 通用版式中的连续正文和标题角色，不是相同字串可任意借用 | 避免首行候选抢占完整报告、标题在结论中复现导致漏绑定 | 原始物理块逐段可逆；发布时仍复验完整性、顺序与所属关系 |
| 新候选不覆盖已有同来源同名语义事实；只对严格相等的括号内值恢复显示符号 | 同一观测只保留一个解释，原始字段优先 | 防止新增条目置换已正确时间/名称，影响一对一配对 | 无同义归并、无医院名例外；不同值或歧义保留原门禁 |
| 规则号 27，同步版本及已改变行为的测试 | 已上线 ruleset 可追溯机制 | 使新发布代与旧规则分开 | 平台通用版本机制，无机构依赖 |

## 4. 严格离线验证与隐私

`m4_round3_counts.py` 实际调用既有 regress_m4.py main、closeout_m4.py main（diagnostic-single，仅重放评分，不伪装新真实运行）。仅输出 I/O 使用内存适配器：患者 facts、逐条不一致及核对 HTML 全部留在 RAM；磁盘仅写计数 JSON。offline_guard 在应用导入前启用，阻断 .env、网络和数据库；未用 --recorded-responses，严格哈希仍是默认规则。

原因：当前沙箱不允许写 ~/.yxdp2，而用户禁止把患者内容写入仓库或 /tmp。内存适配只改变输出位置，不改变请求匹配、原值、评分、金标、一对一配对或分母。仓库外原始证据只读，患者结果没有落盘。

| 轮次 | 样例 | 严格匹配调用 | 请求/提示漂移 | 缺录制 | 未重放单元 |
|---|---|---:|---:|---:|---:|
| run-1 | s1 | 189 | 0 | 0 | 0 |
| run-1 | s4 | 398 | 0 | 0 | 0 |
| run-1 | s5 | 255 | 0 | 0 | 0 |
| run-2 | s1 | 193 | 0 | 0 | 0 |
| run-2 | s4 | 465 | 0 | 0 | 0 |
| run-2 | s5 | 312 | 0 | 0 | 0 |

本次接续实际重新执行规则26和规则27各六组重放；六组调用数与规则 26 基线完全一致。提示词/模型可见上下文未修改，没有因提示变更导致某个样例录制失效。计数证据为 `m4-round3.before.counts.json`、`m4-round3.after.counts.json`。

## 5. 电子版完整页：每样例 × 维度前后表

召回和字段准确率各自在两轮中独立取较差值，并写明来自哪轮；不合并两轮事实。所有原始逐轮计数见 after.counts.json。

| 样例 | 维度 | 基线召回 | 规则27召回 | 基线字段准确率 | 规则27字段准确率 |
|---|---|---:|---:|---:|---:|
| s1 | all | 500/529（94.52%），run-2 | 500/529（94.52%），run-2 | 1603/1630（98.34%），run-1 | 1603/1630（98.34%），run-1 |
| s1 | basic_info | 112/118（94.92%），run-1 | 112/118（94.92%），run-1 | 222/224（99.11%），run-1 | 222/224（99.11%），run-1 |
| s1 | diagnosis | 37/41（90.24%），run-2 | 37/41（90.24%），run-2 | 63/63（100.00%），run-1 | 63/63（100.00%），run-1 |
| s1 | medication_order | 62/62（100.00%），run-1 | 62/62（100.00%），run-1 | 232/244（95.08%），run-1 | 232/244（95.08%），run-1 |
| s1 | lab_result | 91/96（94.79%），run-1 | 91/96（94.79%），run-1 | 408/408（100.00%），run-1 | 408/408（100.00%），run-1 |
| s1 | exam_report | 7/9（77.78%），run-2 | 7/9（77.78%），run-2 | 22/24（91.67%），run-1 | 22/24（91.67%），run-1 |
| s1 | vital_sign | 20/26（76.92%），run-1 | 20/26（76.92%），run-1 | 40/45（88.89%），run-1 | 40/45（88.89%），run-1 |
| s1 | procedure | 10/17（58.82%），run-1 | 10/17（58.82%），run-1 | 16/23（69.57%），run-2 | 16/23（69.57%），run-2 |
| s1 | billing | 160/160（100.00%），run-1 | 160/160（100.00%），run-1 | 601/601（100.00%），run-1 | 601/601（100.00%），run-1 |
| s4 | all | 918/1138（80.67%），run-2 | 934/1138（82.07%），run-2 | 2799/2861（97.83%），run-1 | 2829/2890（97.89%），run-1 |
| s4 | basic_info | 244/271（90.04%），run-1 | 244/271（90.04%），run-1 | 495/499（99.20%），run-1 | 495/499（99.20%），run-1 |
| s4 | diagnosis | 70/78（89.74%），run-2 | 70/78（89.74%），run-2 | 112/119（94.12%），run-2 | 112/119（94.12%），run-2 |
| s4 | medication_order | 73/75（97.33%），run-1 | 73/75（97.33%），run-1 | 223/230（96.96%），run-1 | 223/230（96.96%），run-1 |
| s4 | lab_result | 257/388（66.24%），run-2 | 269/388（69.33%），run-2 | 1050/1065（98.59%），run-1 | 1074/1089（98.62%），run-1 |
| s4 | exam_report | 19/48（39.58%），run-2 | 21/48（43.75%），run-2 | 47/50（94.00%），run-2 | 54/56（96.43%），run-1 |
| s4 | vital_sign | 33/52（63.46%），run-2 | 35/52（67.31%），run-1 | 80/82（97.56%），run-2 | 84/86（97.67%），run-1 |
| s4 | procedure | 15/18（83.33%），run-2 | 15/18（83.33%），run-2 | 22/29（75.86%），run-1 | 22/29（75.86%），run-1 |
| s4 | billing | 207/208（99.52%），run-1 | 207/208（99.52%），run-1 | 764/781（97.82%），run-1 | 764/781（97.82%），run-1 |
| s5 | all | 381/453（84.11%），run-1 | 384/453（84.77%），run-1 | 855/913（93.65%），run-1 | 861/919（93.69%），run-1 |
| s5 | basic_info | 84/92（91.30%），run-1 | 84/92（91.30%），run-1 | 182/184（98.91%），run-2 | 182/184（98.91%），run-2 |
| s5 | diagnosis | 127/152（83.55%），run-1 | 127/152（83.55%），run-1 | 203/221（91.86%），run-2 | 203/221（91.86%），run-2 |
| s5 | medication_order | 31/35（88.57%），run-2 | 31/35（88.57%），run-2 | 87/96（90.62%），run-1 | 87/96（90.62%），run-1 |
| s5 | lab_result | 7/10（70.00%），run-1 | 7/10（70.00%），run-1 | 18/18（100.00%），run-1 | 18/18（100.00%），run-1 |
| s5 | exam_report | 17/27（62.96%），run-1 | 20/27（74.07%），run-1 | 43/46（93.48%），run-1 | 49/52（94.23%），run-1 |
| s5 | vital_sign | 36/57（63.16%），run-2 | 36/57（63.16%），run-2 | 80/91（87.91%），run-2 | 80/91（87.91%），run-2 |
| s5 | procedure | 19/22（86.36%），run-2 | 19/22（86.36%），run-2 | 21/25（84.00%），run-1 | 21/25（84.00%），run-1 |
| s5 | billing | 57/58（98.28%），run-1 | 57/58（98.28%），run-1 | 220/233（94.42%），run-1 | 220/233（94.42%），run-1 |

### 逐轮收益与回退检查

| 轮次 | 样例 | 新增配对 | 已配对丢失 | 原正确字段丢失/变错 | 新配对字段错误 |
|---|---|---:|---:|---:|---:|
| run-1 | s1 | 0 | 0 | 0 | 0 |
| run-1 | s4 | 14 | 0 | 0 | 0 |
| run-1 | s5 | 3 | 0 | 0 | 0 |
| run-2 | s1 | 0 | 0 | 0 | 0 |
| run-2 | s4 | 16 | 0 | 0 | 0 |
| run-2 | s5 | 0 | 0 | 0 | 0 |

所有样例、轮次、维度及三个页面组均无字段准确率下降、已配对事实丢失或原正确字段退步；本轮新配对的可比较字段错误为 0。单边缺字段仍不计原协议字段准确率分母，**不把该指标当字段完整性证明**。新增条目仍需真实原页复核。

内容线剩余最低缺口：s1 至少再配对 3 条，s4 至少 148 条，s5 至少 47 条。s4/s5 字段准确率也仍低于 98%。不能把这一小步当作 M4 达标。

### 其他页面组（不合并验收）

| 轮次 | 样例 | 组 | 基线召回 | 规则27召回 | 基线字段准确率 | 规则27字段准确率 |
|---|---|---|---:|---:|---:|---:|
| run-1 | s1 | scan_complete | N/A | N/A | N/A | N/A |
| run-1 | s1 | incomplete | N/A | N/A | N/A | N/A |
| run-1 | s4 | scan_complete | N/A | N/A | N/A | N/A |
| run-1 | s4 | incomplete | 40/67（59.70%） | 40/67（59.70%） | 97/100（97.00%） | 97/100（97.00%） |
| run-1 | s5 | scan_complete | N/A | N/A | N/A | N/A |
| run-1 | s5 | incomplete | 77/100（77.00%） | 80/100（80.00%） | 157/172（91.28%） | 163/178（91.57%） |
| run-2 | s1 | scan_complete | N/A | N/A | N/A | N/A |
| run-2 | s1 | incomplete | N/A | N/A | N/A | N/A |
| run-2 | s4 | scan_complete | N/A | N/A | N/A | N/A |
| run-2 | s4 | incomplete | 39/67（58.21%） | 39/67（58.21%） | 97/100（97.00%） | 97/100（97.00%） |
| run-2 | s5 | scan_complete | N/A | N/A | N/A | N/A |
| run-2 | s5 | incomplete | 65/100（65.00%） | 68/100（68.00%） | 166/180（92.22%） | 172/186（92.47%） |

各维度完整明细继续保存在 counts.json，没有转移页面组或改变分母。

## 6. 同院非金标前后检查

只读连接本机库。真实录制版本位于 pharmacy_review_prp_dev；不能把默认 pharmacy_review 当作它的当前状态。按金标版本、PDF hash、原页病案/住院标识排除已知五份金标及重复上传，再要求医院元数据与原页机构标题同时匹配。没有在代码中硬编码机构名，身份和医院值仅留在 RAM。

当前源库 11 个已整理版本全部属于金标/重复 PDF；另一个本机库的 6 个已整理版本中，4 个排除为金标，1 个医院证据不足排除，剩下 **1 个同院独立非金标 PDF**。没有把同一病例的多次上传当作多个独立样本。

比较只运行确定性部分：固定本地 no_fact/semantic fallback stub，网络/数据库关闭，不调用模型；规则26部分通过禁用本轮唯一新增 recover 接线得到，规则27开启它。旧生产模块与基线一致，不重放/补造语义模型结果。

| 维度 | 确定性基线 | 规则27 | 增减 |
|---|---:|---:|---:|
| all | 1140 | 1151 | +11 |
| basic_info | 400 | 400 | +0 |
| diagnosis | 4 | 4 | +0 |
| medication_order | 0 | 0 | +0 |
| lab_result | 378 | 387 | +9 |
| exam_report | 0 | 0 | +0 |
| vital_sign | 149 | 151 | +2 |
| procedure | 1 | 1 | +0 |
| billing | 208 | 208 | +0 |

旧 1140 条事实原字段和来源全部保留，exact fact conservation 丢失数=0。新增/修改 11 条，固定种子 20261005 随机化检查顺序，全部 11 条均进行出处发布复验、局部原值配对和结构检查；structural_pass=11，possible_mis_split=0，evidence_failure=0。只输出这些计数，不输出患者内容、版本标识、PDF hash 或机构名。

接续时发现报告原来的 1275/+135/14 条抽样来自较早的中间版本，与崩溃前最终代码不符，已更正。最初抽查器标出 8 条可疑：重复相同配对被唯一次数条件误报，以及去掉换行后列表首项粘上上一行标题。检查器现保留列表换行边界；重复相同字面配对按是否存在判断（8 条带重复配对），不修改任何事实、生产解析、来源门或评分。全部检查后均通过。

限制：这是**确定性结构检查**，没有逐条临床判定，也不是全量无误拆分证明。样本只有一个医院、一个独立病例，不能估计异院准确率。证据：m4-round3.nongold.counts.json。

## 7. 测试与 main 比较

最终新规则/既有安全回归集中测试：56 tests，OK（其中本轮新增 14 项）。全部使用虚构原文。覆盖原值精度/单位、完整括号、唯一事实保留、伪结果与元数据拒绝、计划与条件句拒绝、共享谓词例外、failed/needs_review/缺覆盖/矛盾引用拒绝、跨行报告及发布顺序篡改、跨页/文书/报告号边界、长项目名、不识别未知缩写与未知表轴。

原有 round1 的三项测试更新为明确字面漏项可由规则产生 needs_review 事实；原正确 sibling 保持 confirmed、单次模型调用与原 source_items 保持不变。证据失败、矛盾拒绝、重复实例不能用一条事实抵两条等安全测试没有放宽。版本断言同步 27。

### 本次接续的全量结果：未通过

用户已告知 main/#653 全量通过，本次不再导出或运行 main；本分支仍是 #648 基线。相关修复分布在约百个测试/fixture 文件，不能在 M4 修复中悄悄扩大范围。本次已通过异步问题请求仅同步 #653 测试修复（不提交、不合并），截至报告完成尚未收到确认，因此没有修改这些文件。

实际命令均在本 worktree 的 backend 目录执行，解释器来自指定主目录 venv；应用代码来自当前 worktree。临时目录和缓存全部在本 worktree `.codex-out/`。`ALLOW_UNSAFE_REPO_STORAGE=true` 只为允许隔离测试 bootstrap 在指定临时目录生成虚构 fixture，不改变生产配置：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/backend
ALLOW_UNSAFE_REPO_STORAGE=true \
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4r3_resume_test \
TMPDIR=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/.codex-out/tmp \
TEST_ISOLATION_REPORT_DIR=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/.codex-out/test-isolation \
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/.codex-out/pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

| 检查 | 实际结果 | 证明边界 |
|---|---|---|
| M4 round1/round2/round3/fix3 集中测试 | 56 tests，0 failures / 0 errors，OK | 新增规则及相关已存在的安全回归 |
| 当前分支全量 | **11974 tests，92 failures / 307 errors / 66 skips，383.785s** | 不满足用户要求的全量零失败，不能宣布工程 READY |
| main/#653 | 用户提供“全部通过”，本次未运行 | 不能替代本分支测试结果 |
| strict 基线 + 当前六组重放 | 12 组实际运行，全部严格匹配 | 离线后处理和请求稳定性，不证明新真实运行或临床验收 |
| 非金标确定性检查 | 1 份独立病例，新增 11 条全部检查，旧事实丢失 0 | 结构检查，不证明异院泛化或临床正确 |

全量错误中出现 176 个 AttributeError、58 个 FileNotFoundError、17 个 ModuleNotFoundError 等；这些是最终异常类别的计数，不能简单等同于根因数。例：本分支仍缺 #653 的 fixture/包导入隔离和私有录制缺失处理。没有把它们批量 skip，也没有声称全部失败均与 M4 无关。本次开始的两次 discover 包导入尝试分别被“测试库不存在”和“临时 storage 位于 worktree 的保护”阻断；创建专用库并显式允许一次性虚构测试存储后重新跑完，全量数字仅指最终这一次完整运行。

日志和无患者内容的失败 test id/异常类别摘要：`.codex-out/full-tests-resume.log`、`.codex-out/full-tests-summary.json`；集中测试：`.codex-out/focused-tests.log`。无前端改动，不需要 tsc。任务结束清理记录见第 10 节。

## 8. 只对这三份有效的风险

| 风险 | 本轮约束 | 仍缺什么证据 |
|---|---|---|
| 三份金标同时调试与验收，结果偏乐观 | 分母不变；逐字段回退检查；同院非金标独立 PDF 检查 | 未参与调试的异院盲测 |
| 机构导出方式影响物理 block 与 bbox | 沿用可逆连续链，不写坐标/列号/栏目顺序例外 | 不同导出工具的分列、行距、跨页报告数据 |
| 报告标题、定性括号与共享谓词可能有其他写法 | 没有同义替换、没把院内缩写写进代码；无明确锚点就不规则恢复 | 异院报告的 S2 术语绑定和多版式覆盖 |
| 有证据的片段并不自动等于诊断粒度正确 | 撤下拉低字段准确率的自动编号诊断生成 | 名称/限定/列表边界的真实模型答复与原页复核 |
| 旧 source_items 的表示可能与完整括号结果不同 | 保留原提示/请求，所有新事实仍待核对，不宣称 item 账本代表召回完整 | 后续同步清单显示/模型请求须另做严格录制及真实双轮 |
| 非金标只有一个同院病例，新增事实数不证明临床正确 | 旧事实只增不减、全部 11 条新增事实结构检查与出处复验 | 全量临床判定，尤其否定/例外跨句作用域 |
| 仅离线后处理验证 | 旧真实双轮逐请求严格匹配；没有模拟新的模型答案 | Claude 对最终规则进行真实双轮和协议复核 |

## 9. Now / Later / Not needed

**Now（已实施）**：规则27字面检验/明确测量/连续报告恢复，原值和出处复验，严格六组重放，逐维度前后计数，同院非金标确定性守恒与结构抽样，任务隔离全量测试（已运行但未通过，未重跑 main），详细交付，不提交。

**Later（本轮未闭合）**：经确认后同步 #653 测试修复并在本分支重跑零失败全量；s4 大量病理/检验单项、检查报告全文与标题关系；s1/s5 表格/体温单的字面字段恢复；诊断名称粒度、医嘱实例与已实施操作的语义漏项。跨工作单元、无明确轴、断续报告或范围不清时继续失败/待核对，不能借邻行值。真正增加模型可见来源视图或提示后，s1/s4/s5 都应由 Claude 真实双轮重跑并录制，再用相同协议对较差轮验收。当前提示未改，不存在指定某样例必须因 prompt hash 失效重跑的情况。

**Not needed（撤下/未加入）**：医院/科室白名单、模板固定坐标/列号、逐样本关键词补丁、未知缩写的代码映射、放宽来源门、修改 gold/分母、全局模型或部署策略、基础设施、前端/数据库 schema 改动。测量表自动补项曾造成已正确时间字段被一对一配对置换，撤下；编号诊断自动生成曾带来名称字段错误，撤下；新增“已施手术”标签规则无验证收益，未保留。没有留默认开启的已知退步候选。

## 10. 复现与交付边界

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evaluation/m4_round3_counts.py --output-counts tasks/patient-record-platform/evaluation/m4-round3.after.counts.json
PYTHONPYCACHEPREFIX=/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r3/.codex-out/pycache /Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python tasks/patient-record-platform/evaluation/m4_round3_nongold_counts.py --output-counts tasks/patient-record-platform/evaluation/m4-round3.nongold.counts.json
```

规则26基线命令在第一条基础上加 `--baseline` 并把输出指定为 before.counts.json。第二条命令只读数据库后即关闭数据库/网络。数据读入 RAM 后不落盘；报告只有计数与代码事实。原始仓库外录制、gold、attribution 和原患者结果均未写入/覆盖。未读取 .env 或密钥，未调用真实模型，未修改 MiniMax 配置，未提交、推送、合并或发布。

交付文件摘要（生产冻结；测试执行中未再改生产文件）：

| 文件 | SHA256 |
|---|---|
| backend/app/services/patient_record_facts.py | `843bfad077fbe580c6a9bad72b67f2c19105596f5e667f82b09d34bd40c96912` |
| backend/app/services/patient_record_fact_literal_recovery.py | `b2ea0e11c6ff6b55830c1b0f37963c8b4e02b627ad0796434ac1d4e03fad1e9a` |
| backend/tests/unit/test_patient_record_facts_fix3.py | `bd5c735e425bc952d08247e3f1b11072da71b2c66fed1a115c9db3994b30fff0` |
| backend/tests/unit/test_patient_record_facts_round1.py | `3cde394490ea577a2ac23b0b93cf78e294b462fb41b7cea3ae561bd20662f87d` |
| backend/tests/unit/test_patient_record_facts_round3.py | `312ed802d16b1748eb598090e1b512a42f2cbd20d234fee26ea57ab250d6a1cf` |
| tasks/patient-record-platform/evaluation/m4_round3_counts.py | `cf888bc42eb8a191331ae472113345aa66450047eae00d6bcd8ca412f502f96b` |
| tasks/patient-record-platform/evaluation/m4_round3_nongold_counts.py | `c147bab4417a7762721f38ea9f9466b3dc8631108981c2bcabdb86ca558860ae` |

清理已完成：只读核对无活动连接后，删除本任务的 `pharmacy_review_m4r3_test`、`pharmacy_review_m4r3_main_test`（崩溃前遗留）、`pharmacy_review_m4r3_resume_test`、`pharmacy_review_m4r3_focus_test` 四个测试库；删除本 worktree `.codex-out/pycache` 及本次创建的 `.codex-out/tmp`。保留日志、无患者内容的计数与报告，未触碰其他任务库或仓库外目录。

**BLOCKED 所缺资源/决策**：①当前分支全量未通过，缺少确认仅同步 #653 测试修复的范围决定，以及同步后的零失败结果；②当前严格重放的召回和 s4/s5 字段准确率仍不达线。剩余语义/无明确版式遗漏不能安全地靠确定性规则关闭；需要 Claude 执行后续真实抽取验证与原页复核，必要时验证新的通用来源组合/语义抽取方案。该工作不能由本轮被禁止的真实模型调用或降低来源门代替。现有安全增量可审查，但不是内容验收通过。

BLOCKED
