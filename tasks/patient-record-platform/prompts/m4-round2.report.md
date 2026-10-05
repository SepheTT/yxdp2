# M4 Round 2 修复及离线验证报告

**状态：生产改动与离线验证已交付；内容验收 NOT READY。** 旧录制不能证明新模型提示或新增恢复请求的效果。完整分母保守回放 s1 新配对 1 条、s4 新配对 3 条；s5 完整页少配对 1 条，对应新增恢复请求没有录制答复。原始归因 3/4 共 88 条，本轮新增召回配对 4 条；这些条目仍有分类或附属字段差异，完整字段闭合为 0，不能宣称根因项全部关闭。

## 1. 冻结目标与范围

- 工作目录：`/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2`；分支 `fix/m4-round2`；HEAD `85b69edb8366f09d9ab5be495ee6bd3cac55864e`。开始时 HEAD 与 origin/main 相同。执行中 origin/main 先前进到 `11b296697368364fe5f63b8d009f5207eeae154f`（#634），随后前进到 `b5548bcfad422bd7dee2e80904d707fc5a523226`（#635 术语、#636 PPI 引文）。均未改动本轮事实抽取模块；未合并或修改当前分支。测试对比以最后固定的 b5548bcfa 为 origin/main 基线，从该 SHA 导出独立目录运行，避免并行开发漂移混入结论。
- 依据：`tasks/patient-record-platform/evaluation/m4-recall-attribution-2026-10-04.md` 的根因 3/4、仓库外 `~/.yxdp2/m4-closeout-20261004/attribution/per-item.json`，以及 `tasks/patient-record-platform/evaluation/M4-STATUS.md` 最后一节。原始归因与 round-1c run-1 逐条重新对齐，不继承旧报告的召回数。
- 原始问题：归因 3 的分列/跨行来源不能形成完整字段；归因 4 的引用覆盖矛盾、全表文本误绑定和无效列映射导致事实被拒绝。完成条件：实现可逆的物理重建和严格字段绑定；保留矛盾/证据拒绝；运行离线回放及指定测试；逐样本逐维度报告收益、缺口和回退，准备真实双轮命令。95%/98% 内容验收线不变。
- 只用 `real-round1c/run-1` 的 s1/s4/s5。s5 run-2 欠费作废，不纳入任何对比。gold、评分器、一对一配对规则与分母均未修改。
- 本轮没有读取或修改 `.env`，没有真实模型调用、生产事实发布或 Git 提交；患者原文、录制、gold 与逐条输出全部在仓库外。测试只使用指定隔离 PostgreSQL 测试库。用户已有 `m4-round2.prompt.md` 保留。

## 2. 修复链路与边界

**物理重建**：新增 `backend/app/services/patient_record_fact_assembly.py`。同文书、同页原生文字按 bbox 及连续基线形成有界来源视图；检验项按明确项目/结果/单位/参考范围轴恢复，一列允许多个互不重叠物理块。原始 atom/ref/块文本不替换，模型获得 `source_groups` 的完整连续文字和轴引用。每个字段回写物理片段，在发布复验时重新核对顺序、几何、完整值及所属轴。删除、倒置、跳过中间文字、借邻行相同数字或更换轴均拒绝。

**报告与叙述**：字段可跨经验证的连续物理换行；只有空白可去除，不补字、改标点或推断数值。已有明确日期及项目名的报告按原文所见/结论标签恢复完整正文，遇下一日期、项目、报告号或栏目边界停止。跨页、跨文书、不同明确报告号不拼值。连续视图供八维度模型使用；确定性补项限已证明的跨行检验、已有报告正文及有明确实施引用的操作名称，不扩展成另一轮全局语义枚举。

**引用/覆盖**：仅当所有实际字段完整、唯一地存在于已引用的另一同源单元，且旧主引用为无字段贡献的 no_fact 上下文时才重定向主引用。真正供给字段的 ref 与 no_fact/needs_review/failed 冲突继续拒绝；未知引用、多个完整候选及不同报告身份不能洗白。因矛盾丢失的候选保存实际来源集合，恢复时补齐旧 10 单元窗口以外的必要同报告来源；只接受新的一致答复，保留此前已接受事实。缺覆盖不能伪装为 no_fact。

**表格映射/绑定**：仅在检验/化验文书、唯一且明确的字面轴下使用确定性列映射；未知列仍进入语义回退，回退保留原始表头。其他文书及含重复/不明轴的映射仍走原门禁。字段优先绑定本行允许的轴、表头或明确报告元数据；其他行恰好含同值不能成为证据。无效映射及缺证据仍保留 TABLE_MAPPING_INVALID、FIELD_NOT_IN_EXCERPT 等拒绝。

**计划/否定**：跨行名称不能脱离其原文“拟行”“未行”“拒绝”等限定。限定绑定回真实物理块并在发布时复验，保持 needs_review，不能变成确定已实施。规则版号为 `patient_record_facts/26`。

生产改动：`patient_record_facts.py`、新增 assembly 服务、`patient_record_fact_table_rules.py`、四个 fact 抽取提示；回放改动：`patient_record_facts_replay.py` 的显式诊断模式允许旧答复忽略新增来源视图，严格模式仍校验请求/提示哈希；测试新增 `test_patient_record_facts_round2.py`，既有 ruleset 断言从 25 更新为 26。没有更改分类、评分、模型路由、数据库 schema 或部署策略。

## 3. 离线回放口径

先在原始 HEAD 上严格重放：s1/s4/s5 分别匹配 179/385/224 次调用，missing_request=0、unreplayed=0，规则 25；结果与 round-1c run-1 分母及字段计数相同。证据目录 `~/.yxdp2/m4-closeout-20261004/round2-baseline/`。最终冻结代码另在 `round2-final-recheck/` 重放，三份事实、完整指标及 comparison 与 `round2-delivery/` 逐项相同；对应生产文件 SHA256 见前者 `verification.json`。

最终回放为 `regress_m4.py --recorded-responses`，规则 26：仅将旧答复用于相同原始物理输入，记录 contract_drift；不声称验证新提示。新增恢复窗口请求无旧答复时保留 REPLAY_MISSING，不制造空成功。下表使用 `current/metrics.json` 和 `baseline/metrics.json` 的**完整原始分母**，未把缺录制页面从主结果剔除，因此是保守回放结果。另在 `comparison.json` 提供同页同维度排除口径，仅用于诊断；其分母更小，不代替本报告主表。

| 样例 | 已匹配旧调用 | 合同漂移 | 缺录制请求 | 未重放单元 | 排除页×维度数（仅诊断） |
|---|---:|---:|---:|---:|---:|
| s1 | 176 | 174 | 2 | 3 | 3 |
| s4 | 362 | 360 | 20 | 47 | 27 |
| s5 | 222 | 217 | 2 | 10 | 3 |

本轮 closeout 离线诊断输出在 `round2-delivery-closeout/`，其逐维度计数与主表一致。每个最终事实均经过生产 validate_fact 和 revalidate_stored_fact；所有 atom 有终态、uncovered=0 只证明处理账本闭合，不能证明内容已完整抽取。缺录制列表、恢复来源集合及终态保存在 `round2-delivery/system-facts/*.replay.json` / `*.results.json`。

## 4. 电子版完整页：逐样本、逐维度

字段准确率沿用原协议：只计双方均非空的可比较字段。新增召回条目缺报告元数据仍是字段缺口，不能因未进入字段准确率分母就视为完整。

| 样例 | 维度 | round-1c run-1 召回 | Round 2 保守召回 | Δ pp | 基线字段准确率 | Round 2 字段准确率 | Δ pp |
|---|---|---:|---:|---:|---:|---:|---:|
| s1 | 合计 | 497/529（93.95%） | 498/529（94.14%） | +0.189 | 1589/1618（98.21%） | 1595/1624（98.21%） | +0.007 |
| s1 | basic_info | 111/118（94.07%） | 111/118（94.07%） | +0.000 | 220/222（99.10%） | 220/222（99.10%） | +0.000 |
| s1 | diagnosis | 39/41（95.12%） | 39/41（95.12%） | +0.000 | 60/62（96.77%） | 60/62（96.77%） | +0.000 |
| s1 | medication_order | 60/62（96.77%） | 61/62（98.39%） | +1.613 | 232/242（95.87%） | 235/245（95.92%） | +0.051 |
| s1 | lab_result | 91/96（94.79%） | 91/96（94.79%） | +0.000 | 408/408（100.00%） | 408/408（100.00%） | +0.000 |
| s1 | exam_report | 7/9（77.78%） | 7/9（77.78%） | +0.000 | 17/19（89.47%） | 20/22（90.91%） | +1.435 |
| s1 | vital_sign | 18/26（69.23%） | 18/26（69.23%） | +0.000 | 36/41（87.80%） | 36/41（87.80%） | +0.000 |
| s1 | procedure | 11/17（64.71%） | 11/17（64.71%） | +0.000 | 15/23（65.22%） | 15/23（65.22%） | +0.000 |
| s1 | billing | 160/160（100.00%） | 160/160（100.00%） | +0.000 | 601/601（100.00%） | 601/601（100.00%） | +0.000 |
| s4 | 合计 | 924/1138（81.20%） | 927/1138（81.46%） | +0.264 | 2788/2852（97.76%） | 2800/2864（97.77%） | +0.009 |
| s4 | basic_info | 242/271（89.30%） | 242/271（89.30%） | +0.000 | 491/495（99.19%） | 491/495（99.19%） | +0.000 |
| s4 | diagnosis | 68/78（87.18%） | 68/78（87.18%） | +0.000 | 115/122（94.26%） | 115/122（94.26%） | +0.000 |
| s4 | medication_order | 73/75（97.33%） | 73/75（97.33%） | +0.000 | 223/230（96.96%） | 223/230（96.96%） | +0.000 |
| s4 | lab_result | 263/388（67.78%） | 266/388（68.56%） | +0.773 | 1048/1059（98.96%） | 1056/1068（98.88%） | -0.085 |
| s4 | exam_report | 24/48（50.00%） | 24/48（50.00%） | +0.000 | 50/59（84.75%） | 54/62（87.10%） | +2.351 |
| s4 | vital_sign | 32/52（61.54%） | 32/52（61.54%） | +0.000 | 75/80（93.75%） | 75/80（93.75%） | +0.000 |
| s4 | procedure | 15/18（83.33%） | 15/18（83.33%） | +0.000 | 22/26（84.62%） | 22/26（84.62%） | +0.000 |
| s4 | billing | 207/208（99.52%） | 207/208（99.52%） | +0.000 | 764/781（97.82%） | 764/781（97.82%） | +0.000 |
| s5 | 合计 | 369/453（81.46%） | 368/453（81.24%） | -0.221 | 831/898（92.54%） | 840/905（92.82%） | +0.279 |
| s5 | basic_info | 85/92（92.39%） | 85/92（92.39%） | +0.000 | 182/184（98.91%） | 182/184（98.91%） | +0.000 |
| s5 | diagnosis | 109/152（71.71%） | 109/152（71.71%） | +0.000 | 174/196（88.78%） | 174/196（88.78%） | +0.000 |
| s5 | medication_order | 29/35（82.86%） | 29/35（82.86%） | +0.000 | 83/92（90.22%） | 83/92（90.22%） | +0.000 |
| s5 | lab_result | 6/10（60.00%） | 6/10（60.00%） | +0.000 | 16/16（100.00%） | 16/16（100.00%） | +0.000 |
| s5 | exam_report | 27/27（100.00%） | 26/27（96.30%） | -3.704 | 61/63（96.83%） | 67/70（95.71%） | -1.111 |
| s5 | vital_sign | 35/57（61.40%） | 35/57（61.40%） | +0.000 | 78/89（87.64%） | 78/89（87.64%） | +0.000 |
| s5 | procedure | 21/22（95.45%） | 21/22（95.45%） | +0.000 | 17/25（68.00%） | 20/25（80.00%） | +12.000 |
| s5 | billing | 57/58（98.28%） | 57/58（98.28%） | +0.000 | 220/233（94.42%） | 220/233（94.42%） | +0.000 |

## 5. 其他页面组（不与完整页合并）

| 样例 | 页组 | 基线召回 | Round 2 召回 | 基线字段准确率 | Round 2 字段准确率 |
|---|---|---:|---:|---:|---:|
| s1 | 扫描页 | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s1 | 转录不全页 | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s4 | 扫描页 | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s4 | 转录不全页 | 39/67（58.21%） | 39/67（58.21%） | 93/95（97.89%） | 93/95（97.89%） |
| s5 | 扫描页 | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s5 | 转录不全页 | 63/100（63.00%） | 64/100（64.00%） | 143/156（91.67%） | 147/161（91.30%） |

转录不全页的逐维度明细如下；扫描完整页在三个样例均无 gold 项，各维度分母为 0。

| 样例 | 维度 | 基线召回 | Round 2 召回 | 基线字段准确率 | Round 2 字段准确率 |
|---|---|---:|---:|---:|---:|
| s4 | basic_info | 3/4（75.00%） | 3/4（75.00%） | 6/6（100.00%） | 6/6（100.00%） |
| s4 | diagnosis | 9/10（90.00%） | 9/10（90.00%） | 12/13（92.31%） | 12/13（92.31%） |
| s4 | medication_order | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s4 | lab_result | 24/47（51.06%） | 24/47（51.06%） | 71/72（98.61%） | 71/72（98.61%） |
| s4 | exam_report | 1/2（50.00%） | 1/2（50.00%） | 1/1（100.00%） | 1/1（100.00%） |
| s4 | vital_sign | 0/2（0.00%） | 0/2（0.00%） | 0/0（不适用） | 0/0（不适用） |
| s4 | procedure | 2/2（100.00%） | 2/2（100.00%） | 3/3（100.00%） | 3/3（100.00%） |
| s4 | billing | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |
| s5 | basic_info | 1/1（100.00%） | 1/1（100.00%） | 2/2（100.00%） | 2/2（100.00%） |
| s5 | diagnosis | 11/16（68.75%） | 11/16（68.75%） | 10/12（83.33%） | 10/12（83.33%） |
| s5 | medication_order | 29/37（78.38%） | 30/37（81.08%） | 91/98（92.86%） | 93/100（93.00%） |
| s5 | lab_result | 8/8（100.00%） | 8/8（100.00%） | 19/20（95.00%） | 19/20（95.00%） |
| s5 | exam_report | 7/9（77.78%） | 7/9（77.78%） | 15/15（100.00%） | 17/18（94.44%） |
| s5 | vital_sign | 0/3（0.00%） | 0/3（0.00%） | 0/0（不适用） | 0/0（不适用） |
| s5 | procedure | 7/26（26.92%） | 7/26（26.92%） | 6/9（66.67%） | 6/9（66.67%） |
| s5 | billing | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） | 0/0（不适用） |

## 6. 原始归因项闭合与回退

归因集合仍用原表 58 条 R3、30 条 R4。先按冻结 gold_index 对齐，再分别确认 round-1c run-1 与本轮事实的一对一配对；原来已被 round 1 或运行差异找回的条目不计本轮收益。

| 样例 | 根因 | 原始条数 | 基线已有且保留 | 本轮新配对 | 仍未配对 | 本轮新完整字段闭合 |
|---|---|---:|---:|---:|---:|---:|
| s1 | R3 | 6 | 2 | 1 | 3 | 0 |
| s1 | R4 | 1 | 0 | 0 | 1 | 0 |
| s4 | R3 | 28 | 2 | 3 | 23 | 0 |
| s4 | R4 | 12 | 8 | 0 | 4 | 0 |
| s5 | R3 | 24 | 11 | 0 | 13 | 0 |
| s5 | R4 | 17 | 5 | 0 | 12 | 0 |

本轮新配对条目（只列不含患者文本的原始归因 ID）：

| ID | 样例/页 | 维度 | 剩余字段差异 |
|---|---|---|---|
| c1cd1edda334b9e65399 | s1/p10 | medication_order | order_type |
| f2d5e72d33ce35617a95 | s4/p31 | lab_result | report_id, report_time, sampling_time |
| 14def83c8aeb5ee073a2 | s4/p37 | lab_result | report_id, report_time, sampling_time |
| e730d17f7c483adacc01 | s4/p40 | lab_result | reference_range, report_id, report_time, sampling_time, unit |

**回退审计**：s1/s4 完整页无原已配对条目丢失；s5 p12 的一个检查报告配对在保守回放中丢失，其所属 clinical 恢复窗口新增请求没有录制答复，终态为 REPLAY_MISSING。这是回放可用性造成的保守下降（完整页 −1/453，−0.221 pp），不能证明生产模型会回退，也不能把它当作已无回退。s5 p11 的一个医嘱在转录不全页新增配对，不抵消完整页下降。对仍有配对的相同 gold 项逐字段比较，三个样本均未发现“基线可比较字段正确、本轮变错”的新错误。

逐条 88 项完整结构及患者级 gold/system 差异在仓库外 `round2-delivery/attribution-closeout.private.json`；增减配对和新字段错误检查在 `changes.private.json`；计数在 `attribution-summary.json`。R4 本轮未增加原始目标的召回配对，新增完整来源恢复与新提示仍待真实答复验证，不能把单元测试通过写成真实闭合。

## 7. 测试与 origin/main 对比

**指定两组测试已实际跑完，均不是全绿。** 与原始 85b69edb8 基线逐条比较，本轮没有新增失败或错误；与冻结 origin/main b5548bcfa 比较也没有新增失败或错误 ID。原本错误未纳入本轮扩展修复。

| 代码/测试范围 | 运行数 | failures | errors | skipped |
|---|---:|---:|---:|---:|
| 原始 85b69edb8 参考：patient_record | 979 | 0 | 22 | 3 |
| 本轮最终：patient_record | 997 | 0 | 22 | 3 |
| origin/main b5548bcfa：patient_record | 979 | 0 | 22 | 3 |
| 原始 85b69edb8 参考：FULL | 11709 | 90 | 272 | 66 |
| 本轮最终：FULL | 11727 | 90 | 272 | 66 |
| origin/main b5548bcfa 导出目录：FULL 原始结果 | 11768 | 91 | 273 | 66 |

- 新增 18 项回归测试在本轮 patient_record 和 FULL 中均通过；另一个针对本轮重建/否定限定与既有断言保护的集中运行共 42 项通过。`git diff --check` 通过。
- 979 → 997 是本轮新增 18 项。origin/main 从 85 到 b554 增加其他功能测试 59 项；当前分支未合入它们，因此 11727 与 11768 的数量差不是缺跑本轮指定 discover。这里比较的是两个独立完整代码树，未验证合并后的代码树。
- 患者记录集 22 个错误的 ID 集合完全一致，涉及历史 fixture 缺失及 `backend` / `scripts.patient_record_inline_images_backfill` 导入失败；没有把患者 fixture 复制进仓库或改变测试以掩盖错误。
- 原始 85 对本轮 FULL：新增/消失 failures 均 0，新增/消失 errors 均 0。冻结 main 对本轮 FULL：新增 failures=0、新增 errors=0；main 独有 1 failure 和 1 error 均是导出目录缺 `.git`。具体为 `DocumentDistillationWorkbenchTests.test_local_only_real_run_directories_are_not_tracked_by_git` 和 `ScopeDrivenDocumentDistillationPipelineTests.test_scope_accepted_subset_import_uses_scope_artifacts_without_single_raw_receipt`。全量结束后才为临时基线建立独立 Git 元数据、固定已有 SHA 的 HEAD/index，然后仅复测这两项：**2 tests，OK**。未生成新 commit，也未修改工作分支。不能把这两项的环境差异计为本轮修复收益；其余失败/错误 ID 集合相同。
- 冻结 main 源码目录为 `/private/tmp/yxdp2-m4r2-origin-latest-61uhsvux/source`。本轮日志：`~/.yxdp2/m4-round2-final2-{patient,full}.log`；main 原始日志：`m4-round2-origin-latest-{patient,full}.log`；两项复测日志：`m4-round2-origin-latest-git-checks.log`。逐条 ID 比较：`~/.yxdp2/m4-round2-failure-comparison.json`；基线 SHA/目录/Git 元数据说明：`m4-round2-origin-latest-baseline.json`。中间 main 11b29669 的结果亦保留，最终判断使用 b5548bcfa。

两项环境复测从冻结 main 的 `backend/` 执行，使用相同 TEST_PG_DSN / PYTHONPYCACHEPREFIX：

```bash
.venv/bin/python -m unittest \
  tests.unit.test_document_distillation_workbench.DocumentDistillationWorkbenchTests.test_local_only_real_run_directories_are_not_tracked_by_git \
  tests.unit.test_document_distillation_pipeline.ScopeDrivenDocumentDistillationPipelineTests.test_scope_accepted_subset_import_uses_scope_artifacts_without_single_raw_receipt -v
```

新增 18 项均用虚构来源块，覆盖：跨行名称/字段与可逆物理 span、发布复验及来源顺序篡改、不可删除中间行、跨页/文书/报告号拒绝、真实覆盖矛盾拒绝、唯一主引用修复与未知/歧义引用拒绝、明确检验轴映射及多块单列重建、邻行数字不可借用、整份报告正文及新项目边界、恢复请求跨旧 10 单元窗口、未知表头回退保留上下文、严格/诊断回放隔离、计划/否定限定保留。最终患者记录集与全量运行均包含这 18 项。

最终交付与冻结 origin/main 基线的测试均从相应目录的 `backend/` 执行，患者记录集与 full suite 串行，避免共用测试数据库的干扰：

```bash
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test \
PYTHONPYCACHEPREFIX=/tmp/m4r2-pycache \
.venv/bin/python -m unittest discover -s tests -p 'test_patient_record*.py' -v

TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_m4close_test \
PYTHONPYCACHEPREFIX=/tmp/m4r2-pycache \
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

## 8. 复现命令与后续真实双轮

本轮离线复现（输出目录必须不存在）：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2
backend/.venv/bin/python tasks/patient-record-platform/evaluation/regress_m4.py \
  --manifest /Users/ryan/.yxdp2/m4-closeout-20261004/round2-manifest.json \
  --evaluation-dir /Users/ryan/.yxdp2/m4-closeout-20261004/evaluation \
  --baseline-dir /Users/ryan/.yxdp2/m4-closeout-20261004/real-round1c/run-1 \
  --output-dir /Users/ryan/.yxdp2/m4-closeout-20261004/round2-recheck \
  --recorded-responses

backend/.venv/bin/python tasks/patient-record-platform/evaluation/closeout_m4.py \
  --run-dir /Users/ryan/.yxdp2/m4-closeout-20261004/round2-recheck/system-facts \
  --evaluation-dir /Users/ryan/.yxdp2/m4-closeout-20261004/evaluation \
  --output-dir /Users/ryan/.yxdp2/m4-closeout-20261004/round2-recheck-closeout \
  --diagnostic-single
```

账号恢复后由 Claude 执行下列真实确认；**本轮未执行**。worktree 内没有用户指定的 `run-with-local-env.sh`，已核对主 checkout 的该脚本存在，因此使用它的绝对路径加载主 checkout 的本地环境，但明确执行当前 worktree 的代码和 frozen snapshot。不会发布生产事实。输出 `real-round2` 必须是新目录：

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/scripts/dev/run-with-local-env.sh \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2/backend/.venv/bin/python \
  /Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-m4r2/tasks/patient-record-platform/evaluation/run_m4_real.py \
  --manifest /Users/ryan/.yxdp2/m4-closeout-20261004/round2-manifest.json \
  --run-dir /Users/ryan/.yxdp2/m4-closeout-20261004/real-round2 \
  --runs 2 --execute-real

backend/.venv/bin/python tasks/patient-record-platform/evaluation/closeout_m4.py \
  --run-dir /Users/ryan/.yxdp2/m4-closeout-20261004/real-round2 \
  --evaluation-dir /Users/ryan/.yxdp2/m4-closeout-20261004/evaluation \
  --output-dir /Users/ryan/.yxdp2/m4-closeout-20261004/real-round2-score
```

## 9. Now / Later / Not needed

- Now：完成本轮代码、可逆来源和严格门禁验证；诚实交付新增配对、缺字段、缺录制及测试基线差异。
- Later：账号恢复后真实独立双轮，逐项核对 R3/R4 未关闭条目、新视图是否完整、字段缺口及 s5 p12；保留 Claude 复核、用户抽查和关键事实核验要求。新输入包含原文视图，其真实模型时延与输出稳定性尚未验证。
- Not needed：本轮不改评分器/分母、不放宽矛盾或证据门禁、不换模型、不加服务、不改数据库/全局文书分类，不启动大型基准周期。

**结论：工程改动可供审查；M4 内容与真实模型收益仍 NOT READY。**
