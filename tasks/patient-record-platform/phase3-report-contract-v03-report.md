# Step 3 report contract v0.3 交付记录

日期：2026-10-02。worktree：`yxdp2-wt-p3-rc`，分支：`feat/phase3-report-contract-v03`，基线：`561d89b7f89741014752fa7329bf0376e3144177`。仅病历绑定运行；未提交、发布或运行真实模型。

## 目标与根因

完成条件：ID-only facts 从本运行原文 receipt 补齐；以实际交付的用药清单 entry_id 验证逐药台账；模型抄写错误、台账覆盖错误与单层外壳可降级；旧报告和普通 Skill 保持兼容；结构化结果可保存、复看及渲染。

旧门禁将模型抄写准确性和病历 receipt 有效性混为一项失败条件，且没有实际交付药品集合可用来区分“已检查”与“未检查”。本次保留原 receipt 身份/权限/hash/范围规则，拆出模型文字校验，并在 deep_agent 将完整工具 envelope 加入模型 messages 后保存相同 JSON 的宿主副本用于覆盖校验。范围仅为本次成功交付的医嘱/出院带药 drug 条目，合并分页和重复调用，不重新加载全病历，也不据台账宣称整个病历已覆盖。

## 模型契约与合成例子

最外层直接是报告字段：

```json
{
  "encounter_ref": {"encounter_id": "synthetic-encounter", "version_id": "synthetic-version"},
  "facts": [{"fact_id": "F1", "dimension": "medication", "record_refs": [{"source_ref": "delivered-original-receipt"}]}],
  "issues": [{"problem": "请核对 {fact:F1}", "trigger": "{fact:F1}", "reasoning": "依据未核实，需药师审核", "fact_ids": ["F1"], "basis_refs": [], "recommendation": "请药师回读原页"}],
  "ledger": [{"entry_id": "delivered-medication-entry", "verdict": "issue:I1", "reason": "见问题 I1"}],
  "gaps": [{"code": "basis_not_found", "fact_ids": ["F1"]}]
}
```

例子只说明形状，ID 都是合成值，实际必须由宿主工具交付。`record_refs` 可用 `subrange:{start,end}` 指定回执绝对字符范围，省略时使用完整回执；旧 `excerpt` 或 `start/end` 仍接受。宿主补齐 `assertion`、`record_refs` 中的原文、页码、unit/physical_spans、质量、扫描/手写标记与原页 URL。`raw_fields/assertion` 可省略；已提供的原文字段仍按旧字面规则核验。模型原文字段保留在 `model_supplied_text`，核验状态在 `model_text_status`，公开事实文字由宿主填充；不匹配的字段不用于正文提及背书。问题编号按数组位置为 I1、I2…，允许同值 `issue_id`，防止引用编号漂移。

## 校验与降级

| 条件 | 行为 |
|---|---|
| 无 receipt、未交付、外来 run/actor、候选、hash/身份/质量/定位不合法 | 事实 blocked；沿用 S3 failed，阻断事实不进入已核实正文 |
| 模型 assertion/raw_fields 不匹配原文 | model_text_status=unverified，原文事实仍可 verified；报告 partial、运行 success、警告 patient_record_model_text_unverified |
| 正文出现原文/所引 KB 未匹配提及 | 原位标【未核实】，报告 partial、运行 success；只用宿主补齐原文扫描，未引用事实不参与 |
| 台账漏项 | ledger_missing_entries 和 gaps.entry_ids 列出缺项；ledger/report partial、运行 success、前端红色提示 |
| 未知/重复 entry_id、不存在的问题、非法 verdict、no_concern 空 reason | ledger_errors 审计；已知错误条目归为 not_checked；未知条目不展示为已检查；报告 partial、运行 success |
| not_checked | 展示原因，报告 partial、运行 success |
| 清单工具未调用 | ledger_status=not_applicable（N/A），gaps 明示“未取用药清单” |
| 清单调用失败且没有有效交付 | partial，gaps 明示“用药清单未成功交付” |
| 旧 raw_fields/assertion 格式且无 ledger | 兼容，ledger N/A，不因没有台账判覆盖失败 |
| 单层任意键外壳且内部为报告对象 | 解包一次，记录 wrapped_output_unwrapped；内部仍经过全部校验 |
| 多层外壳、损坏 JSON、重复 key、非法结构/字段/占位符 | failed；不继续修复或递归解包 |
| KB 来源无效/缺失 | 沿用 unverified/not_found 依据状态；不冒充临床已核实 |

临床状态始终 `pending_pharmacist_review`。字面命中、非空 reason 和来源有效性不证明推理正确或实际完成所有临床检查。

前端展示宿主原文和病历原页定位链接；台账按未见可疑/见问题/未检查三组表格展示，缺项置于台账顶部并标红；问题链接定位 I1 等报告条目。普通 Skill 无病历报告门禁或台账。

## 变更文件

- backend/app/services/patient_record_result_contract.py：提示词、补齐、降级、台账、文字渲染与审计。
- backend/app/services/deep_agent_tool_runtime_service.py：仅病历绑定运行收集实际交付的用药清单 envelope，并传给门禁。
- backend/tests/unit/test_patient_record_result_contract.py：契约专项，更新原文抄写错误预期。
- backend/tests/unit/test_skill_run_patient_record_result.py：实际测试 PG 保存/复看与 fake dispatch 分页交付验证；保留非病历回归。
- frontend/src/components/skill-run/PatientRecordReport.tsx：宿主原文状态、台账分组、缺项红色提示和问题锚点。
- frontend/src/components/skill-run/PatientRecordRun.dom.test.tsx：台账/缺项/问题链接/原文与普通运行 DOM 验证。
- 本交付记录。

## 离线验证

后端均从 `backend/` 运行，使用 `TEST_PG_DSN=postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review_test`、`PYTHONPATH=.:..` 与 `.venv/bin/python -m unittest`。bootstrap 禁止 .env、真实模型、主库和非本地网络，使用私有 Redis。前端从 `frontend/` 运行。

最终实际执行结果：

| 集合 | 结果 |
|---|---|
| tests.unit.test_patient_record_result_contract + tests.unit.test_skill_run_patient_record_result | 39 tests，4.845s，OK |
| discover -s tests -t . -p 'test_patient_record*.py' | 806 tests，77.473s，27 errors、2 skipped |
| discover -s tests -t . -p 'test_skill_run*.py' | 150 tests，8.821s，1 failure |
| discover -s tests -t . -p 'test_deep_agent*.py' | 256 tests，1.459s，OK |
| npx tsc --noEmit | 退出码 0 |
| npm run test:patient-records | 退出码 0，全部相关脚本通过 |
| git diff --check | 通过 |

skill_run 的唯一失败为旧 production_skill_runs_view 消费名单断言；以 `git grep HEAD` 独立核对基线仍包含 api/v1/skill_test.py，而断言期待 services/session_artifact_service.py。未修改该无关断言。病历全套错误均为本 worktree 缺少 emr-probe、m2a-real 和 p2-sourceqa-degrade 历史 replay 文件；未补造材料。

四组后端隔离记录的数据库连接仅为 pharmacy_review_test，nonlocal-attempts.log 均为 0 字节。

日志：`/tmp/yxdp2-contract-v03-{target,patient,skill,deep,tsc,frontend}.log`；隔离记录：`/tmp/yxdp2-contract-v03-{target,patient,skill,deep}-isolation/`。不将 DOM 验证称为真实浏览器验证，也不将 fake response/dispatch 称为真实模型结果。

## 边界

未读或打印 .env/密钥，未写主库，未调用真实模型，未重启服务，未触碰其他 worktree，未提交。原有未跟踪 6a 报告、提示词和包目录保留。

按本次明确的 facts 对象与 entry_id/verdict 契约实现宿主。6a 包不修改：其静态 schema 仍声明字符串 facts 和 medication_fact_id/conclusion/reason，与本次指定的字段形状不同，因此本轮不宣称该包的 6b 真实运行兼容性已验收。

**READY：本次宿主契约及离线专项交付。完整回归不是全绿；6b 真实运行、包最终接线和发布验收未完成。**
