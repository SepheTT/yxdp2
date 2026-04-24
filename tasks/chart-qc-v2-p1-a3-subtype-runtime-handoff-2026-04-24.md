# Chart QC V2 P1-A3 Subtype Runtime Handoff

生成日期：2026-04-24

## 0. Handoff Summary

P1-A2 只交付 ER-34 rule gate 的契约级底座：`rule_identity.py`、`subtype_context.py`、`er34_evaluator.py`、`SUPPRESS` primitive、micro evaluator probe。P1-A2 不接 runtime，因此不能把 `CHART_QC_RULE_GATE_V2=true` 理解为真实 case 已启用 ER-34 suppress。

P1-A3 必须先解决 subtype production source、finding join key、canonical persistence、aggregate bucket filter，再把 evaluator 接进 workflow。

## 1. Required P1-A3 Work

- subtype populator：真实生产链路必须写入 chart asset/subtype 数据。当前代码中 `INSERT INTO chart_document`、`INSERT INTO document_subtype_audit`、`INSERT INTO source_file` 在 `backend/app` 内无生产写入方，P1-A3 需要补齐。
- active finding → document subtype join key：当前 `_build_platform_finding` 只写 `_checkpoint_id` 和 `trigger_conditions[].checkpoint_id`，不写 `chart_document_id` 或 `source_file_id`。P1-A3 必须给 runtime finding 提供可审计 join key，不能靠标题、文件名、正文推断 subtype。
- canonical persistence：suppressed finding 的 canonical source 必须是 `qc_finding` 或过渡期 `findings.jsonl`。不得新建 `qc_suppressed_log`，不得把旁路 sidecar 定义为 canonical source。
- runtime hook：调用 `evaluate_chart_qc_rule_gate_v2(finding, enabled=..., qc_verifier_context=...)`，并把 `RuleGateVerdict.warning` dict append 到 `state["warnings"]`。
- aggregate bucket filter：`aggregate_findings.py` 分桶进入 `issue` / `needs_plan` / `ok` / `insufficient` bucket 前，必须先过滤 `finding.get("_suppressed_by_rule_gate") is True` 或 `finding.get("suppressed_by_rule_gate") is True` 的 finding，并跳过所有 doctor report bucket。P1-A2 的 SUPPRESS primitive 保留原 `finding_type`；如果缺少该 filter，suppressed ER-34 会以 `issue` 或 `needs_plan` 进入医生报告。
- blocked/suppressed precedence：P1-A3 接 runtime 前必须决定 `blocked=True` finding 是否进入 evaluator。默认建议是 blocked 优先，`blocked=True` finding 跳过 evaluator，避免 SUPPRESS handler 把 prior blocked 状态改成 `blocked=False`。
- observability：记录 `rule_gate_v2_suppressed_count`，至少进入日志；如已有 metrics state 约定，再写入对应 metrics。
- E2E：真实 chart QC run 中 explicit non-pathology ER-34 应被 suppress；pathology report 的 ER-34 应 pass-through。

## 2. Contracts Preserved From P1-A2

- P1-A1.g low-level contract 保留：`check_er34_hard_gate({"rule_code": "ER-34"}, None)` 仍返回 `SUPPRESS`。
- Runtime 应使用 `evaluate_chart_qc_rule_gate_v2`，它在 subtype 缺失或 `unknown_report` 时只 pass-through 并返回 warning dict。
- `aggregated_findings_json` 可能出现 nullable verifier fields：`status`、`verifier_status`、`suppressed_reason`、`pre_suppress_finding_type`、`suppressed_original_*`、`suppressed_by_rule_gate`。这些字段是 durable 但非 canonical 的 schema 准备层。
- `scripts/run_micro_regression.sh --mode=ab` 的 P1-A2 evaluator probe 是 synthetic contract probe，不代表 production runtime 已接线。

## 3. Runtime Test Notes

涉及 `get_settings()` 的 runtime tests 需要清理 LRU cache：

```python
from unittest.mock import patch
from app.core.config import get_settings

with patch.dict(os.environ, {"CHART_QC_RULE_GATE_V2": "true"}):
    get_settings.cache_clear()
    # run node / workflow assertion
    get_settings.cache_clear()
```

## 4. CI Handoff

`.github/workflows/case-platform-v15-regression.yml` 中 `chart-qc-rule-gate-v2` 仍保持 `continue-on-error: true`。P1-A3 完成 production hook、aggregate bucket filter、canonical persistence 和 E2E 后，才可以把该 job 改为 blocking。
