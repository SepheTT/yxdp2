# 100 份 PPI 批量：“需人工”过多的根因（2026-11-02）

数据：批次 0ea6c998 补跑后（main 10a8f4c70），完成 99 份中 86 份带需人工。只读结构字段与短标题统计。

## 来源（一份可有多类）
| 类别 | 涉及份数 | 根因 | 归属 |
|---|---|---|---|
| 模型按技能规则写“判不出场景/未写用药目的/指南查不到 → 需人工” | 111 条问题 | 技能 ae9587b5 明写“判不出场景的写需人工”“指南里查不到的写需人工”；真实病历多数不写 PPI 用药目的 | 技能口径（用户/药师定） |
| 问题文字里的数字/日期/天数对不上所引原文 → 整条降需人工 | 57 份（49 条明确判断被降） | 核对过严：天数由所引两日期相减（39 处）、指南数字单位写法不同如“20 mg/d”vs“20mg 每日1次”（50）、病历数字写法不同（15）、日期格式不同（3）、“可耐受”误认成药名“可耐”（3）；真正无出处约 40 处 | 平台核对（patient_record_result_contract._check_prose） |
| “病历缺少所需记载”无内容 | 66 份 | 宿主契约 gaps 只许 code/fact_ids，模型写不了缺什么；用户只看到一句“病历缺少所需记载” | 平台契约 |
| 独立复核认为结论与规则/原文矛盾 | 32 份 | 复核模型不同意 | 合理的需人工，保留 |

## 估算
- 只做平台两项：需人工份数仍约 86（几乎每份都有技能规则产生的需人工），但每份里的误降条目大幅减少（49 条明确判断不再被误降）。
- 平台两项 + 技能口径把“病历未写用药目的”改为列成问题（书写缺陷）而非需人工：约 50 份。

## 平台修法（已批准，2026-11-02）
1. 文字核对：天数可由所引事实两日期相减得到即算有出处；“N mg/d”等复合单位，数字+基本单位在同一来源字面出现即算；日期多种写法归一；短药名嵌在常用词里（可耐受）不算药名。
2. record_evidence_missing 允许模型写一句“缺什么”（≤60 字，标注模型说明，不可引用），页面显示具体内容。

## 本分支落实的验收边界

- 目标：只消除已引用原文有出处却被判无出处的误报，并展示具体模型缺口；技能口径和独立复核不变。以上批次统计沿用诊断，本次不查询病历或运行正文。
- 日期差沿用 `days_between`：完整公历日期的自然日差，不含首日，不接受 N±1；1 周严格等于 7 天。只从本问题引用且已核实的事实原文取日期，保存事实 ID、来源回执、参与日期与计算口径。没有年份不猜年份，小时差仍需已有平台计算。
- 数字写法只作单位同义和空格归一，不换算数值或数量级；`mg/d`、`mg/日`、`mg qd`、`mg/次`按同一原文中的数字＋基本质量单位核对，浓度和每公斤剂量保持完整单位校验。
- ≤2 字的中文词典药名紧接汉字时要求右边界；本问题所引事实中明确且字面有据的药名字段可确认短药名身份。不添加某个药或某个词的特例。
- gap `detail` 只接收字符串，移除引用占位符、合并空白、截至 60 字；清理后为空则回退旧文案。宿主固定标为模型说明、不可引用，不进入事实、依据或正文出处核对，也不作为宿主覆盖说明改变完成状态。报告、页面和完成度人工原因使用同一含义，旧报告无需迁移。
- Now：两处平台修复及合成正反例验证。Later：真实批次复跑及短药名边界的更多语料观察（需另行授权）。Not needed：技能内容变更、药品专属规则、模型/部署调整。

## 验证记录

- 相关单测先跑：169 项通过；前端 `npx tsc --noEmit` 与 `PatientRecordReport.notes.dom.test.tsx` 均通过；`git diff --check` 通过。
- 指定后端全量实际执行：14,964 个测试方法，14,851 个方法通过，6 个方法失败（7 个失败记录，其中一个方法有两个失败子用例），1 个方法错误，106 个跳过；耗时 1303.642 秒。
- 用户列明的 main 已知失败保持：`integration.test_label_catalog_pg.CatalogPg.test_absence_completeness_is_request_scoped_for_record_and_tool` 两个子用例；`unit.test_chat_reference_retrieval.TestPiAndSpecializedIngress.test_pi_turn_freezes_explicit_reference_scope`。
- 其余全量失败/错误的定点闭环：
  - `unit.test_deep_retrieval_post_explain_failure.PostExplainDispatchTests.test_post_explain_transport_regressions`：缺 Node 依赖，借用主仓 agent-runtime/node_modules 后通过。
  - `unit.test_deep_retrieval_tool_deadline_closeout.DeadlineNodeAcceptanceTests.test_compiled_host_closeout_without_model_retry`：同上，通过。
  - `unit.test_middle_retest_defects.RecognitionPolicyContractTests.test_node_consumer_contract_for_table_paragraph_and_heading`：同上，通过。
  - `unit.test_record_facts_first_stage3.ComputedConsumption.test_calculation_id_is_required_and_unrelated_issue_cannot_borrow`：旧断言与本次批准的日期差口径冲突，改为 `test_calendar_dates_are_host_verified_and_unrelated_issue_cannot_borrow`，确认所引日期可算、其他问题不可借用，补跑通过。
  - `unit.test_authoring_binary_consistency_pg.OfflineImportConsistencyPGTests.test_source_file_disconnected_target_rebuilds_facts_and_replay`：全量遇到隔离测试库维护锁忙，独立补跑通过，未修改该功能或数据来绕过检查。
- 闭环补跑共 207 项全部通过，包含相关单测与上述额外 5 个失败/错误方法；未宣称原全量只有 3 处失败，也未重复整套全量。全量后仅改正上述旧测试断言，没有再改生产代码。
- 未读取密钥文件、真实病历或运行正文；没有复跑诊断中的真实批次，不能据此宣称实际“需人工”条目减少多少。
