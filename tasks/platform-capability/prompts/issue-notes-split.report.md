# 病历用药报告：说明与问题结构分离

状态：READY（已批准的后端范围）。实现日期：2026-10-07；授权日期：2026-10-06。

工作树 `/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-notes`，分支 `refactor/issue-notes-split`。开始时 HEAD 与本地 `origin/main` 均为 `ccd8a230595edfadb648bead54378ac31306ec57`，已包含 #703/#704；原有未跟踪 `.codex-out/` 未修改。没有 commit/push、生产数据库写入、真实生成模型调用或前端修改。

## 目标与因果链

完成条件：模型能显式输出说明；说明经宿主处理进入 `summary_notes`，可被后端文本报告与批量 XLSX 保留，不进入问题计数；遗漏治疗指控仍进入 `issues`；旧输出不报错；移除问题文字分类链；离线回放和后端测试完成。

原契约只给模型 `issues`，缺少说明容器。模型将无检查对象、体重缺失等写进问题。宿主再用 `_no_object_issue` 识别句式、用 `_issue_drug_entries` 关联药行；任一关联含糊就保留问题。1217263 的 medication facts 缺少可用于药名关联的 `raw_fields`，使说明滞留。继续增加否定词/依赖句式不能消除这种结构缺失。

## 实现

新模型输出字段为 `notes: [{text, fact_ids?}]`，提示要求无说明用空数组，schema 允许省略 notes 以兼容旧输出。提示和 JSON schema 明确：无目标药/无对象、缺材料或依据而无法检查、范围解释进 notes；具体用药/治疗问题及“有指征却漏用”的指控进 issues。台账不受 notes 影响；未查维度仍须 not_checked。

宿主把 notes 转成 `summary_notes`，不需要药行关联，也不以全药不适用作为前提。说明无事实引用可以正常保留；引用未核实事实时保留说明并标明 `unverified_fact_ids`，不提升证据、台账覆盖或临床状态。格式错误的单项说明被局部拒绝，诊断进入 audit；不抹掉独立有效的问题。L7 接受新增字段，沿用原事实校验与局部修复；精确交付事实绑定也覆盖说明引用。分批合并重映射说明的 fact_ids，兼容旧 `summary_notes[].issue` 形状。

**兼容选择：简化旧行为。** 模型输出没有 notes 时默认空说明，不再猜测/搬移 issues。因此旧输出中的说明性问题可能仍计作问题，不自动重分类历史报告。已经保存的旧 summary_notes 在文本渲染、合并、批量投影/导出中仍支持旧形状。

**不保留文字分类兜底。** 删除两辅助函数 64 行，加上 summarize 内问题搬移、重编号与说明追加 21 行，共 **85 行说明识别/搬移链**（包括函数、注释与空行）。scope.py 总删除 91 行、增加 3 行，净减 88 行；额外删除的是搬移派生的状态重算等。summarize 仅汇总冻结台账的范围结论，不读问题正文。`classify_unchecked_reason` 完全未改；#703 类别判断、M4/事实层、PPI 均未改。

## 消费路径核对

| 消费者 | 处理结果 |
| --- | --- |
| patient_record_result_contract.render_report | 显式/历史说明均输出为摘要说明，不计问题；包含未核实引用提示 |
| material_blocks.runtime.annotate_report | 持久化对象、audit.summary_notes 与 output 文本保留说明 |
| material_blocks.medication_batches.merge | 说明单独合并、事实编号重映射，不参与问题编号 |
| batch_check_service.project_item / summary | 投影新增 summary_notes 文本；issue_count、blocked_issue_count、records_with_issues 仍只从 issues 计算 |
| batch_check_export_service.workbook_bytes | 在逐份汇总末尾追加“摘要说明（不计问题）”列 X；原问题列与总体计数不变，沿用文本单元格防公式处理 |
| frontend PatientRecordReport.tsx / RunResultRenderer.tsx | **当前结构化组件未消费 summary_notes，并会优先结构化报告而不显示后端 output 文本。网页单份报告需要另行接入说明显示。按范围要求未实现。** |
| frontend BatchCheckSummary.tsx / api.ts | **批量组件当前仅渲染 issues，类型尚无 summary_notes。网页批量详情也需另行接入；XLSX 已能查看说明。** |
| scripts/dev/replay-material-scope.py | 历史冻结回放脚本按 summary_notes[].issue 和旧文案检查 #696/#700 的搬移行为；不是生产报告入口，本次未改，不能用其旧搬移验收规则判定新契约 |

单份 general 病历报告当前没有可复用的独立文件导出服务：`/skill-runs/{id}/export` 走 case/review_runs 链。此次核实并打通的是后端报告 output 文本和现有批量 XLSX；没有扩建新导出服务。

## 真实输出回放

只查询 `general_runs.output_object_json` 的两条指定 run_id。连接启动参数开启只读，再执行 `SET default_transaction_read_only=on`，并核对 `SHOW transaction_read_only=on`。未读取 .env，未查询患者表、原文回执、模型配置或其他运行；没有把未脱敏原始输出落盘。

| 来源 | 本机保存输出的现状 | 旧结构回放 | 显式 notes 变体回放 |
| --- | --- | --- | --- |
| 1217263 / 6f726af3-a593-4190-a0be-a42d2a441b28 | 21 条台账全部不适用，2 条问题，无摘要说明 | 2 条问题保留，不报错 | 0 条问题，2 条摘要说明，21 条不适用；文本与 XLSX 保留说明 |
| 1223249 / 79e41d6d-b878-4be3-bf3e-ca7461204184 | 60 条台账全部不适用，2 条问题，summary_notes 为空 | 2 条问题保留，不报错 | 0 条问题，2 条摘要说明，60 条不适用；文本与 XLSX 保留说明 |

fixture 保留原问题文案、引用关系、台账结论及范围元数据；就诊/药行/事实/来源身份映射成离线 ID，原文字段与患者值脱敏，省去词法提及扫描库存。运行 ID 用于对应用户指定来源。回放验证的是**已保存对象后的范围汇总、说明投影、文本渲染、批量计数/导出**，不验证脱敏前原文回执真实性。

新格式变体明确把两条已知说明的 problem 文案作为 notes.text、保留 fact_ids；这是人工声明新字段归属，不是新模型输出，也不是宿主自动分类。事实/问题证据门及 L7 的实际路径另由合成原文、交付与假模型的单测验证。

## 验证

定向测试：**259 项通过，14.080 秒**，包括两份真实输出回放、说明无对象/有对象/缺引用、旧格式、遗漏指控、错误说明局部处理、note-only 精确事实绑定、null notes、分批事实冲突重映射、旧说明形状、批量计数与 XLSX 单独列，以及 authoring 契约一致性、逐维度检查、schema 与输入预算回归。

测试启动遇到独立框架缺陷：不存在的新测试库在当前 psycopg/libpq 下返回 OperationalError，原代码只捕获 InvalidCatalogName。最小修正测试辅助 `_ensure_test_database`：连接维护库核实目标库不存在才创建；已存在目标库的连接失败原样抛错。新增两条离线单测；新库自动创建已实际验证。没有新增运行服务或改变生产启动逻辑。

首轮全量：12806 项，568.981 秒，4 failures / 3 errors / 114 skipped。7 处回归均已定位：旧 schema 必填新增 notes（2 处）、旧隐式搬移测试（1 处）、authoring 硬编码宿主格式（1 处）、schema Unicode 转义导致 f1 子串断言误报（1 处）、通用报告说明示例带入体重（1 处）、新增契约文本使合成输入在 16000-token 边界无余量（1 处）。已修正 schema/示例/同步文案与对应测试，定向测试通过。

最终全量后端：冻结代码后在仓库根重新执行，**12809 项，12695 通过、114 跳过、0 failures / 0 errors，559.033 秒，进程退出码 0**。跳过项遵循现有可选集成/真实沙箱/冻结样本条件，没有为本任务新增 skip。命令：

```sh
TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/issue_notes_split_final_20261007_test \
TEST_ISOLATION_REPORT_DIR=/tmp/issue-notes-full-final-isolation \
PYTHONPYCACHEPREFIX=/tmp/issue-notes-pycache \
/Users/ryan/Documents/dev/vscodeprjs/yxdp2/backend/.venv/bin/python \
-m unittest discover -s backend/tests -p 'test_*.py' -v
```

日志 `/tmp/issue-notes-targeted.log`、`/tmp/issue-notes-full-first.log`（首轮）、`/tmp/issue-notes-full.log`（最终全量）。不将 mock 单测/保存输出回放描述为真实模型效果验证。

最终测试隔离日志 `/tmp/issue-notes-full-final-isolation/database-connections.log` 中记录的连接全部是 `issue_notes_split_final_20261007_test`；`nonlocal-attempts.log` 为空。测试进程 mock=true 且忽略 .env；原始输出抽取另用明确只读连接。最终 `git diff --check` 通过，HEAD 未变。

## 改动文件

- backend/app/services/patient_record_result_contract.py
- backend/app/services/patient_record_report_presentation.py
- backend/app/services/general_authoring_session_service.py（仅同步现有宿主契约文案）
- backend/app/llm/prompts/tasks/general_capability_authoring_v1.md（仅同步相同文案）
- backend/app/services/material_blocks/scope.py
- backend/app/services/material_blocks/runtime.py
- backend/app/services/material_blocks/l7_report.py
- backend/app/services/material_blocks/medication_lookup.py
- backend/app/services/material_blocks/medication_batches.py
- backend/app/services/batch_check_service.py
- backend/app/services/batch_check_export_service.py
- backend/tests/support/test_env.py
- backend/tests/unit/test_patient_record_result_contract.py
- backend/tests/unit/test_material_host_normalize.py
- backend/tests/unit/test_l7_rule_review.py
- backend/tests/unit/test_batch_check_export.py
- backend/tests/unit/test_test_env_bootstrap.py
- backend/tests/unit/test_general_authoring_patient_record.py
- backend/tests/unit/test_material_scope_ledger.py
- backend/tests/unit/test_patient_record_json_constrained.py
- backend/tests/unit/test_patient_record_material_blocks.py
- backend/tests/unit/test_issue_notes_split_replay.py
- backend/tests/fixtures/issue_notes_split/output_1.json
- backend/tests/fixtures/issue_notes_split/output_2.json
- tasks/platform-capability/prompts/issue-notes-split.report.md

两处 authoring 文案副本由现有一致性测试直接暴露：它们仍只声明旧字段、要求业务栏目全写 issues，与新宿主契约冲突。此次只同步同一句宿主格式说明，没有修改 Skill 资产、编译/发布接线或 authoring 运行策略。

说明结构会增加提示/schema 开销。40 条合成超长药名的预算测试从 16000 调整到 17000 token，保留全行交付与两轮报告断言；生产预算与材料选择算法未调整。边界输入仍按已有预算机制停止/呈现缺口，不声称能在原容量里无成本增加契约。

## 限制与后续

Now：完成已批准的宿主结构拆分及离线验证。模型仍可能误选字段；schema 确保结构，不能证明语义分类正确，本次未调用真实生成模型。旧报告不自动修复计数。

Later：前端单份/批量详情消费 summary_notes（这是网页上可见说明的已确认缺口，需独立前端任务）；若以后需要评估模型遵守 notes/issue 分界，再单独批准真实模型验证。

Not needed：继续增加问题文字正则、改药物类别/M4/事实层/PPI、全局模型策略或新增导出基础设施。
