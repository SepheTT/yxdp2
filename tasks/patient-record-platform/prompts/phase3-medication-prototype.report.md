2026-10-01 option A 已实现。离线数值门槛 **READY**；整体验收 **NOT READY**，待本轮新增旧版语法药品/共享用法原页复核及用户抽查。Claude已确认样例4金标分类正确；冻结金标和review_status未修改。

样例4 p59–61，仅医嘱来源：

| 指标 | 修改前 | 修改后 |
|---|---:|---:|
| 药品召回 | 7/9，77.78% | 9/9，100% |
| 分类精确率 | 7/7，100% | 9/9，100% |
| 字段准确率 | 69/69，100% | 69/69，100% |
| 应有字段覆盖 | 69/69，100% | 69/69，100% |
| 字段出处可定位 | 69/69，100% | 69/69，100% |
| 三分类正确行数 | 56/59，94.92% | 59/59，100% |
| 非空行有决定 | 59/59 | 59/59 |

串组、静默丢行、关键字段错误无提示前后均 **0**。新增误判药品 **0**。p59/60/61药品数分别2/0/7，非药共50条。字段值无变化，清单整体仍partial。

新增有限剂型表及本行“剂量＋单位＋途径”三条件规则：目录未匹配药品保留完整name，依据order_grammar，canonical_name/drug_code=null，issues保留catalog_unmatched。手术安排整行匹配拟定于…下行…术/拟行…术；与药品信号冲突则undetermined。未修改药名/别名词表和计分器，规则已在重评分前冻结，未针对金标调表。

样例4分类变化共3行：p61物理行12待判定→非药（surgery_arrangement），物理行22、23待判定→药品（order_grammar）。其他56行不变。

旧版p62–67回归：药品/非药/待判定由44/52/35变为52/52/27；131/131行有决定，42/42粗线行保留，粗线药品39→42。8条新增语法药品全部是待判定→药品：p64物理行15/23/25，p65物理行10/12/20/22，p66物理行27；逐条名称、剂量、途径及原因见仓库外分类变化报告，供Claude复核。

原括号规则未改；p64物理行24、p65物理行11/21的途径由null变为iv drip（explicit_inheritance，双行出处保留），分类不变。21个组合候选不变；粗线组范围歧义12→6，缺途径9→6；缺频次36、未解析尾缀3和唯一术前30min解析结果不变。**旧版无金标，不作准确率或通过声明。**

本轮修改5个文件（均为上一轮未提交输出）：

- backend/app/services/patient_record_medication_projection.py
- backend/tests/unit/test_patient_record_medication_projection.py
- tasks/patient-record-platform/evaluation/medication/PROTOCOL.md
- tasks/patient-record-platform/evaluation/medication/RESULTS.md
- tasks/patient-record-platform/prompts/phase3-medication-prototype.report.md（本报告）

仓库外交付：~/.yxdp2/prp-phase3-gold/r2-order-grammar/ 内的 before-score.json、after-score.json、before/after投影、before-old/与after-old/全量回归、classification-changes.json/md、rule.freeze.json、tests-real.log及tests-no-fixtures.log。详细医嘱文本只放仓库外。原图位于s4/pages/，输入继续使用snapshots/v4/；金标及快照hash前后一致。

基线36项通过；新增边界测试先复现旧实现失败。最终 **49项全部通过**（新增13项，含两份仓库外真实快照）；另执行缺夹具分支，47项通过、2项跳过。本轮未连接数据库、调用模型、重启服务、提交或推送，未触碰其他worktree。

尚未完成：新增旧版语法药品及组合共享用法的原图解释复核、用户抽查。API/runtime/skill接线与整份病历金标留待后续授权。
