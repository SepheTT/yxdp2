# Chart QC V2 P1-A2 工程任务单

生成日期：2026-04-24  
三次返修日期：2026-04-24  
目标分支：`refactor/chart-qc-v2-p1-a2`  
范围：只生成 P1-A2 任务单；本任务单生成过程中不开发生产代码。

## 0. P1-A2 最终收敛范围

采用砍小范围路径 B。

P1-A2 只交付契约级底座：

- rule identity 纯函数：识别 active platform finding 里的 ER-34。
- subtype context resolver 纯函数：只消费显式 subtype，不做文本推断。
- `evaluate_chart_qc_rule_gate_v2` 纯函数：`CHART_QC_RULE_GATE_V2` 的新行为 contract。
- `SUPPRESS` primitive：让 `_apply_rule_gate_verdict` 能表达 suppressed，并保留原始审计文本。
- `AggregatedFindingItem` 字段扩展：只做 schema 准备，不声明 canonical source。
- `scripts/run_micro_regression.sh --mode=ab` 增补 ER-34 synthetic evaluator probe，同时保留 P1-A1 utility independence probe。

P1-A2 **不接 runtime**：

- 不新增 `load_qc_verifier_context` node。
- 不修改 `_node_postprocess_findings` 签名。
- 不修改 `postprocess_findings` 主循环。
- 不改 `aggregate_findings` 分桶。
- 不改 `_persist_findings`。
- 不写 `state["suppressed_findings"]`。
- 不写 sidecar / JSONL / `missing_facts_raw_json`。
- 不新增 chart asset populator。
- 不解决 finding → document subtype join key。

因此，P1-A2 完成后不能宣称生产 case 已启用 ER-34 suppress。生产启用必须放到 P1-A3：先落 chart asset/subtype populator、finding join key、canonical `qc_finding` 或 `findings.jsonl` 持久化，再接 runtime。

## 1. 架构约束

遵守 `tasks/formal-vs-content-qc-execution-2026-04-22.md` 的 canonical 方向：

- suppressed 候选未来必须进入 canonical `qc_finding`（DB）或 `findings.jsonl`（JSON 过渡）。
- P1-A2 不新增 `qc_suppressed_log`、不新增旁路 JSONL、也不把 `state["suppressed_findings"]` 作为 audit source。
- `AggregatedFindingItem` 扩展只用于 schema 兼容和后续测试准备；`aggregated_findings_json` 是 durable 但非 canonical 的 schema 准备层，不定义为 suppressed 的 canonical source。

## 2. 已读取资料

- `tasks/chart-qc-v2-p1-a1-engineering-tasklist-2026-04-23.md`
- `tasks/chart-qc-v2-legacy-code-migration-2026-04-22.md`
- `tasks/formal-vs-content-qc-execution-2026-04-22.md`
- `tasks/chart-assets-db-model-2026-04-22.md`
- `tasks/finding-source-review-ui-2026-04-22.md`

## 3. 当前真实代码锚点

- `backend/app/core/config.py:143` 已有 `chart_qc_rule_gate_v2: bool`；`backend/app/core/config.py:459` 从 `CHART_QC_RULE_GATE_V2` 读取，默认 false。
- `backend/tests/unit/test_chart_qc_flag_defaults.py:41` 断言 `settings.chart_qc_rule_gate_v2` 默认 false。
- `backend/app/qc_verifier/_actions.py` 已定义 `SUPPRESS`。
- `backend/app/qc_verifier/rule_gate.py` 提供 P1-A1 utilities：`check_evidence_integrity`、`check_label_rewrite_policy`、`check_rule_applicability`、`check_info_check_policy`、`clamp_severity_confidence`、`is_finding_skippable_for_llm_assess`、`merge_risk`。这些 utilities 当前不读取 flag，P1-A2 也不得让它们读取 flag。
- `backend/tests/unit/test_chart_qc_rule_gate_ab_parity.py:39` 当前只测试 P1-A1 utilities false/true 输出一致。该测试必须保留，最多改名为 P1-A1 utility flag-independence regression。
- `backend/app/qc_verifier/er34_gate.py` 已有 `check_er34_hard_gate(finding, document_subtype)`。
- `backend/tests/unit/test_qc_verifier_er34.py:24` 当前断言 `check_er34_hard_gate({"rule_code": "ER-34"}, None)` 返回 `SUPPRESS`。这是 P1-A1.g 低层函数契约，P1-A2 不修改。
- `backend/app/graph/nodes/finding_postprocess.py:127` 的 `sync_finding_surface_with_type` 会按 `finding_type` 重写 conclusion/reasoning。
- `backend/app/graph/nodes/finding_postprocess.py:212` 的 `_apply_rule_gate_verdict` 当前不支持 `SUPPRESS`。
- `backend/app/schemas/reviews.py:156` 的 `AggregatedFindingItem` 当前不含 `status`、`verifier_status`、`suppressed_reason`、`pre_suppress_finding_type`、`suppressed_original_reasoning_path` 等字段。
- `backend/app/graph/nodes/run_reasoning_units.py:371` 的 `_build_platform_finding` 会写 `_checkpoint_id` 和 `trigger_conditions[].checkpoint_id`，但不写 `rule_code`、`chart_document_id`、`source_file_id`。
- `backend/app/chart_platform/presets/facts_contracts/chart_qc_inpatient_v1/检查检验报告.json:187` 当前 ER-34 checkpoint id 是 `ER-34`。
- 对 `backend/app` grep：`INSERT INTO chart_document` / `INSERT INTO document_subtype_audit` / `INSERT INTO source_file` 当前零命中。P1-A2 不补这个生产数据源。
- `scripts/run_micro_regression.sh:41` 的 `--mode=ab` 当前是 P1-A1 parity harness：硬编码调用 `check_label_rewrite_policy` / `check_rule_applicability`，对 false/true 输出做 `diff -r`。fixture 只提供 `fixture_id` / `expected_verdicts` 到输出，当前 probe 没使用 subtype。
- `backend/tests/unit/test_chart_qc_micro_regression.py` 当前存在，但只测 fixture set、JSON、`--list`、replay traces 缺失；不测 P1-A2 expected delta。
- `.github/workflows/case-platform-v15-regression.yml` 的 chart-qc rule gate job 调 `scripts/run_micro_regression.sh --mode=ab` 且 `continue-on-error: true`。P1-A2 仍处 shadow/contract 阶段，CI 可保持 `continue-on-error: true`，P1-B/P1-A3 production 接线后再收紧。

## 4. 已决策事项

1. 保留 `check_er34_hard_gate(..., None) -> SUPPRESS`。
2. 新增 evaluator 作为 safe wrapper：只有 subtype 已解析为非空、非 `unknown_report` 时才调用 `check_er34_hard_gate`；因此 runtime contract 不会触发 hard gate 的 `None` 分支。
3. P1-A1 utility parity test 保留；P1-A2 evaluator tests 新增，不替换。
4. P1-A2 不定义 canonical suppressed audit source；`aggregated_findings_json` 可出现新增 verifier 字段，但 canonical 持久化留给 P1-A3/P1-B，并必须遵守 `qc_finding` 或 `findings.jsonl`。
5. `SUPPRESS` primitive 必须备份原始审计文本，避免未来 runtime 接入时被 `sync_finding_surface_with_type` 覆盖。
6. `suppressed_original_finding_type` 命名改为 `pre_suppress_finding_type`，避免误导为 LLM 原始类型；该值语义是“label correction/postprocess 后、SUPPRESS 前的类型”。

## 5. 可顺序独立 commit 任务拆分

以下任务不是并行无依赖：Task P1-A2-02 依赖 P1-A2-01，Task P1-A2-03 可独立于 evaluator 先做但通常排在其后，Task P1-A2-04 依赖 P1-A2-01/02/03，Task P1-A2-05 是 handoff 文档。这里的“独立 commit”指每个任务都应有清晰边界、可单独 review 和回滚。

### Task P1-A2-01：新增 rule identity 与 subtype context 纯函数

**背景**

active platform finding 以 `_checkpoint_id` / `trigger_conditions[].checkpoint_id` 表示 ER-34，不是 `rule_code`。同时 P1-A2 不解决 production subtype 来源，只能消费显式 subtype context。

**涉及文件**

- 新增：`backend/app/qc_verifier/rule_identity.py`
- 新增：`backend/app/qc_verifier/subtype_context.py`
- `backend/app/qc_verifier/er34_gate.py`
- `backend/tests/unit/test_qc_verifier_er34.py`
- 新增：`backend/tests/unit/test_qc_verifier_rule_identity.py`
- 新增：`backend/tests/unit/test_qc_verifier_subtype_context.py`

**具体改动**

- `rule_identity.py`：
  - 新增 `get_rule_code_candidates(finding)`。
  - 当前 active 字段：`_checkpoint_id`、`trigger_conditions[].checkpoint_id`。
  - 前向兼容字段：`rule_code`、`rule_id`、`checkpoint_id`、`trigger_conditions.rule_code`、`trigger_conditions.rule_id`。
  - 新增 `is_er34_finding(finding)`。
- `er34_gate.py`：
  - 必须用 `is_er34_finding` 替换当前 `rule_code in ER_34_RULE_CODES` 判断。
  - 不修改 `document_subtype=None` 的返回语义。
- `subtype_context.py`：
  - 新增 `resolve_document_subtype_for_finding(finding, qc_verifier_context=None)`。
  - context 参数是完整 `qc_verifier_context` dict，shape 约定：

```python
{
    "schema_version": "p1_a2_v1",
    "document_subtype_by_finding_id": {},
    "document_subtype_by_section_id": {},
    "document_subtype_by_chart_document_id": {},
    "document_subtype_by_source_file_id": {},
}
```

  - 优先级固定：`document_subtype` / `_document_subtype` > `trigger_conditions[].document_subtype` / `trigger_conditions[].subtype_hint` > `document_subtype_by_finding_id` > 其他 context maps。
  - 如果多个 source 冲突，按上述优先级取第一个，并在纯函数结果中保持 deterministic；不写 warning、不改 state。
  - 找不到时返回 `None`；空字符串或只含空白的 subtype 也归一为 `None`。`unknown_report` 原样返回，不等同 pathology。

**不允许范围**

- 不读取 `get_settings()`。
- 不接 runtime。
- 不修改 P1-A1 utilities。
- 不从标题、文件名、正文推断 subtype。
- 不修改 `test_qc_verifier_er34.py` 既有 `None -> SUPPRESS` 断言；可以新增 test case，验证 `er34_gate.py` 改用 `is_er34_finding` 后旧断言仍通过。

**验收标准**

- `_checkpoint_id="ER-34"` 与 `trigger_conditions[].checkpoint_id="ER-34"` 都能识别为 ER-34。
- `check_er34_hard_gate({"rule_code": "ER-34"}, None)` 仍返回 `SUPPRESS`。
- resolver 优先级有单测覆盖。
- resolver 缺 context 返回 `None`。
- resolver 对 `unknown_report` 原样返回。

**测试方式**

```bash
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_er34 -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_rule_identity -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_subtype_context -v
```

**回滚方式**

回滚本 commit。无 runtime hook、无 DDL、无数据修复。

### Task P1-A2-02：新增 `evaluate_chart_qc_rule_gate_v2` 纯函数

**背景**

低层 `check_er34_hard_gate` 的 `None -> SUPPRESS` 是 P1-A1.g 契约；P1-A2 runtime policy 需要更安全：上下文缺失时不能 suppress。用新 evaluator 包一层，避免修改低层函数和既有测试。

**涉及文件**

- 新增：`backend/app/qc_verifier/er34_evaluator.py`
- `backend/app/qc_verifier/rule_identity.py`
- `backend/app/qc_verifier/subtype_context.py`
- `backend/app/qc_verifier/er34_gate.py`
- 新增：`backend/tests/unit/test_chart_qc_er34_evaluator.py`

**具体改动**

- 新增 `evaluate_chart_qc_rule_gate_v2(finding, *, enabled, qc_verifier_context=None) -> RuleGateVerdict`。
- 内部流程必须固定为：

```python
if not enabled:
    return PASS_THROUGH
if not is_er34_finding(finding):
    return PASS_THROUGH
subtype = resolve_document_subtype_for_finding(finding, qc_verifier_context)
if not subtype:
    return RuleGateVerdict(
        action=actions.PASS_THROUGH,
        cause="er34_subtype_context_missing",
        warning={
            "node": "er34_evaluator",
            "type": "er34_subtype_context_missing",
            "finding_id": finding.get("finding_id"),
        },
    )
if subtype == "unknown_report":
    return RuleGateVerdict(
        action=actions.PASS_THROUGH,
        cause="er34_subtype_unknown_report",
        warning={
            "node": "er34_evaluator",
            "type": "er34_subtype_unknown_report",
            "finding_id": finding.get("finding_id"),
        },
    )
return check_er34_hard_gate(finding, subtype)
```

- 也就是说 evaluator 只在 subtype 非 `None` 且非 `unknown_report` 时调用 `check_er34_hard_gate`。
- evaluator 是纯函数，不写 `state["warnings"]`；调用方未来负责把 `verdict.warning` 转成 state warning。
- `RuleGateVerdict.warning` 必须是 `dict[str, Any] | None`，不能写字符串；字段结构对齐既有 `bind_evidence.py` 消费方式，即调用方会把 warning dict append 到 `state["warnings"]`。

**不允许范围**

- 不读取 `get_settings()`；`enabled` 由调用方传入。
- 不改 `check_er34_hard_gate` 的 `None` 语义。
- 不接 workflow。
- 不写 warning 到 state。

**验收标准**

- `enabled=False`：所有输入 pass-through。
- 非 ER-34：pass-through。
- ER-34 + subtype 缺失、空字符串或仅空白：pass-through + warning dict `type="er34_subtype_context_missing"`。
- ER-34 + `unknown_report`：pass-through + warning dict `type="er34_subtype_unknown_report"`。
- ER-34 + `pathology_report`：pass-through + `er34_applicable`。
- ER-34 + `lab_report` / `imaging_report` / `ecg_report`：`SUPPRESS + er34_subtype_not_applicable`。

**测试方式**

```bash
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_er34_evaluator -v
```

**回滚方式**

回滚本 commit。无 runtime hook、无持久化变化。

### Task P1-A2-03：实现 SUPPRESS primitive 与 schema 字段扩展

**背景**

`SUPPRESS` action 已定义但 `_apply_rule_gate_verdict` 不支持。未来 runtime 接入前，primitive 必须能保留审计文本，并且 schema 能显式承载 verifier fields。P1-A2 只做 primitive 和 schema，不接 runtime，不声明 canonical persistence。

**涉及文件**

- `backend/app/graph/nodes/finding_postprocess.py`
- `backend/app/schemas/reviews.py`
- `backend/tests/unit/test_apply_rule_gate_verdict.py`
- 新增：`backend/tests/unit/test_sync_surface_suppressed.py`
- 新增：`backend/tests/unit/test_aggregated_finding_item_verifier_fields.py`

**具体改动**

- `_apply_rule_gate_verdict` 支持 `SUPPRESS`：
  - 在 `finding_postprocess.py` 的 `_apply_rule_gate_verdict` 中，必须把 `SUPPRESS` 分支加在最终 `raise ValueError(...)` 之前。
  - `verifier_status="suppressed"`
  - `status="na"`
  - `suppressed_reason`
  - `_suppressed_by_rule_gate=True`
  - `suppressed_by_rule_gate=True`
  - `pre_suppress_finding_type = finding.get("finding_type")`
  - `suppressed_original_reasoning_path = finding.get("reasoning_path")`
  - `suppressed_original_conclusion = finding.get("conclusion")`
  - `suppressed_original_recommendation = finding.get("recommendation")`
  - `blocked=False`
  - `blocked=False` 只表达“被 suppress 的非 blocked finding 不应被标成 blocked”；P1-A3 runtime 接入时必须先决定 blocked 优先级，默认倾向是 `blocked=True` finding 不进入 evaluator。
- `sync_finding_surface_with_type` 加 defensive guard：
  - 如果 `_suppressed_by_rule_gate` 为 true，直接 return 或只做不会覆盖审计字段的最小同步。
  - 不把 suppressed reasoning 改成“缺失关键信息”。
- `AggregatedFindingItem` 显式新增字段：
  - `status: Optional[str] = None`
  - `verifier_status: Optional[str] = None`
  - `suppressed_reason: Optional[str] = None`
  - `pre_suppress_finding_type: Optional[str] = None`
  - `suppressed_original_reasoning_path: Optional[str] = None`
  - `suppressed_original_conclusion: Optional[str] = None`
  - `suppressed_original_recommendation: Optional[str] = None`
  - `suppressed_by_rule_gate: Optional[bool] = None`
- `reviews.py` 需要同步补充 `from pydantic import ConfigDict` import；当前文件只有 `BaseModel, Field` 时不能只写 `model_config`。
- 显式加 `model_config = ConfigDict(extra="ignore")`，说明未知字段仍忽略；上面列出的 verifier fields 不能靠 extra 保留，必须声明。
- 不依赖 Pydantic 保留下划线字段：`_suppressed_by_rule_gate` 只作为 runtime dict sentinel；`AggregatedFindingItem.model_dump()` 要保留的是公开字段 `suppressed_by_rule_gate`。
- `_suppressed_by_rule_gate` 在 P1-A2 内仅用于 primitive/sync guard 单测和 Pydantic 丢弃下划线字段的反例测试；真正 runtime consumer 由 Task P1-A2-05 handoff 里的 P1-A3 aggregate bucket filter 实现。

**不允许范围**

- 不接 runtime。
- 不改 `_persist_findings`。
- 不新增 DB 列。
- 不写 sidecar。
- 不把 suppressed 伪装成普通 insufficient。
- 不用 `blocked=True` 表示 suppress。

**验收标准**

- `_apply_rule_gate_verdict(...SUPPRESS...)` 不抛错。
- suppressed 原始 reasoning/conclusion/recommendation 被保留。
- 对 suppressed finding 调 `sync_finding_surface_with_type` 不清空原始审计文本。
- `AggregatedFindingItem.model_validate(...).model_dump()` 后保留声明的 verifier fields，尤其是公开字段 `suppressed_by_rule_gate`。
- `AggregatedFindingItem.model_validate({"_suppressed_by_rule_gate": True})` 不被视为保留 sentinel 的充分测试；必须用 `suppressed_by_rule_gate=True` 验证 `model_dump()` 输出。
- 非 suppressed finding 行为不变。

**测试方式**

```bash
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_apply_rule_gate_verdict -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_sync_surface_suppressed -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_aggregated_finding_item_verifier_fields -v
```

**回滚方式**

回滚本 commit。无 runtime hook、无数据迁移。

### Task P1-A2-04：保留 P1-A1 utility parity，新增 evaluator A/B micro probe

**背景**

当前 `scripts/run_micro_regression.sh --mode=ab` 的 probe 是硬编码 P1-A1 utility probe，fixture subtype 没参与逻辑。P1-A2 需要新增 ER-34 synthetic evaluator probe，但不能删除 P1-A1 utility flag-independence probe。

**涉及文件**

- `scripts/run_micro_regression.sh`
- `backend/tests/unit/test_chart_qc_micro_regression.py`
- `.github/workflows/case-platform-v15-regression.yml`
- `backend/tests/fixtures/chart_qc/urinalysis.json`
- `backend/tests/fixtures/chart_qc/ct_chest.json`
- `backend/tests/fixtures/chart_qc/ecg.json`
- `backend/tests/fixtures/chart_qc/cbc.json`
- `backend/tests/fixtures/chart_qc/true_pathology.json`

**具体改动**

- `--mode=ab` 改为输出两组并列 probe：
  - `p1a1_utility_probe`：保留现有 `check_label_rewrite_policy` / `check_rule_applicability` 等硬编码 utility probe，继续断言 false/true 一致。
  - `p1a2_er34_evaluator_probe`：新增 synthetic ER-34 evaluator probe。
- 输出目录结构固定为：
  - `$OUT_DIR/{false,true}/p1a1_utility_probe/{fixture_id}.json`
  - `$OUT_DIR/{false,true}/p1a2_er34_evaluator_probe/{fixture_id}.json`
  - 两个 probe 子目录必须独立，不能把两个 probe 写入同一个 fixture JSON 的 top-level keys。
- ER-34 evaluator probe：
  - synthetic finding 使用 `_checkpoint_id="ER-34"` 和 `trigger_conditions[].checkpoint_id="ER-34"`。
  - subtype source-of-truth 使用 fixture 层的 `expected_verdicts.document_subtype`。
  - fixture 层 `expected_verdicts.document_subtype` 的语义必须与未来 runtime 的 `document_subtype_audit.final_subtype` 对齐；这是测试约定，不是生产数据源。
  - 固定通过 synthetic finding 的 `_document_subtype` 注入 subtype；输出必须标明 `synthetic_context=true`。`qc_verifier_context.document_subtype_by_finding_id` 分支只由 Task P1-A2-01 resolver 单测覆盖，不在 shell probe 中混用。
  - 增加 no-context probe，断言 true path pass-through + `er34_subtype_context_missing`。
- fixture 校验：
  - `documents[].subtype_hint` 必须与 `expected_verdicts.document_subtype` 一致；不一致时脚本失败。
- A/B 校验：
  - P1-A1 utility probe：false/true 必须一致。
  - P1-A2 evaluator probe false：全部 pass-through。
  - P1-A2 evaluator probe true：`true_pathology` pass-through；`urinalysis`、`ct_chest`、`ecg`、`cbc` suppress。
- 校验实现策略固定：
  - P1-A1 utility probe 保留局部 `diff -r $OUT_DIR/false/p1a1_utility_probe $OUT_DIR/true/p1a1_utility_probe`，该 diff 必须无差异。
  - P1-A2 evaluator probe 使用 Python expected map 校验 expected delta。
  - 不再对整个输出目录做盲目 `diff -r`，避免把 intentional evaluator delta 当回归。
- CI：`.github/workflows/case-platform-v15-regression.yml` 的 chart-qc job 仍保持 `continue-on-error: true`，并在任务说明/注释中标明这是 shadow/contract 阶段；P1-A3/P1-B production 接线后再改为 hard gate。

**不允许范围**

- 不跑 full workflow。
- 不把 fixture subtype 当生产 source。
- 不删除 P1-A1 utility probe。
- 不修改 P1-A1 utility parity unit test。

**验收标准**

- `scripts/run_micro_regression.sh --mode=ab` 在 expected map 下退出 0。
- 人为让 P1-A1 utility probe false/true 不一致时脚本失败。
- 人为让 `true_pathology` true path suppress 时脚本失败。
- 人为让 non-pathology fixture true path pass-through 时脚本失败。
- no-context true path 不 suppress。
- `tests.unit.test_chart_qc_micro_regression` 覆盖 fixture subtype 双写一致性和 `--mode=ab` expected map。

**测试方式**

```bash
scripts/run_micro_regression.sh --mode=ab
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_micro_regression -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_rule_gate_ab_parity -v
```

**回滚方式**

回滚本 commit 可恢复 P1-A1 shell parity harness。无 runtime 影响。

### Task P1-A2-05：P1-A3 handoff 文档

**背景**

P1-A2 刻意不接 runtime。必须把生产启用所需事项明确交给 P1-A3，避免后续把 `CHART_QC_RULE_GATE_V2=true` 误解为 ER-34 已在真实 case 生效。

**涉及文件**

- 新增：`tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md`

**具体改动**

- 明确 P1-A3 必做：
  - chart asset/subtype production populator。
  - active finding → document subtype join key。
  - canonical persistence：`qc_finding` 或 `findings.jsonl`，不得新建 `qc_suppressed_log` 或旁路 sidecar。
  - runtime hook：调用 `evaluate_chart_qc_rule_gate_v2`，把 warning 写入 `state["warnings"]`。
  - aggregate bucket filter：在 `aggregate_findings.py` 的分桶循环进入 `issue` / `needs_plan` / `ok` / `insufficient` bucket 之前，必须先判断 `finding.get("_suppressed_by_rule_gate") is True` 或 `finding.get("suppressed_by_rule_gate") is True`，命中后跳过所有 report bucket 并 `continue`。因为 P1-A2 的 SUPPRESS primitive 保留原 `finding_type`，缺少该过滤会让 suppressed ER-34 以 `issue` / `needs_plan` 进入 doctor report。
  - suppressed runtime audit：P1-A3 可以把 filtered suppressed findings 暂存到 in-memory runtime state 用于调试或指标，但不得把该暂存结构定义为 canonical source；持久化仍必须走 `qc_finding` 或 `findings.jsonl`。
  - blocked/suppressed precedence：P1-A3 接 runtime 前必须决定 `blocked=True` finding 是否进入 evaluator；默认建议是 blocked 优先，`blocked=True` finding 跳过 evaluator，避免 `SUPPRESS` handler 把 prior blocked 状态清成 `blocked=False`。
  - observability：suppressed count 进入日志/metrics。
  - E2E test：真实 chart QC run 中 explicit non-pathology ER-34 被 suppress，pathology pass-through。
  - 下游 schema 沟通：`AggregatedFindingItem` 会新增 nullable verifier 字段，`aggregated_findings_json` 读取方应能容忍 `status`、`verifier_status`、`suppressed_reason`、`pre_suppress_finding_type`、`suppressed_original_*`、`suppressed_by_rule_gate` 等额外 key；P1-A2 不把该 JSON 定义为 suppressed canonical source。
- 明确 `get_settings.cache_clear()` 测试套路，用于 P1-A3 runtime tests。
- 记录 P1-A2 已提供的可复用件：`rule_identity.py`、`subtype_context.py`、`er34_evaluator.py`、`SUPPRESS` primitive、micro evaluator probe。

**不允许范围**

- 不开发 P1-A3 代码。
- 不修改 runtime。
- 不声明 P1-A2 已完成 production suppress。

**验收标准**

- handoff 文档显式包含：数据源空、finding 缺 join key、canonical persistence 规则、aggregate bucket filter、blocked/suppressed precedence、P1-A1.g low-level contract 保留。
- handoff 文档明确 P1-A3 才能把 CI `continue-on-error` 改为 false。

**测试方式**

```bash
grep -En "P1-A3|subtype populator|join key|qc_finding|findings.jsonl|aggregate bucket|blocked/suppressed|continue-on-error|cache_clear" tasks/chart-qc-v2-p1-a3-subtype-runtime-handoff-2026-04-24.md
```

**回滚方式**

回滚文档 commit。

## 6. 全量验收建议

P1-A2 全部任务完成后至少执行：

```bash
scripts/run_micro_regression.sh --mode=ab
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_er34 -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_rule_identity -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_subtype_context -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_er34_evaluator -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_apply_rule_gate_verdict -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_sync_surface_suppressed -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_aggregated_finding_item_verifier_fields -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_micro_regression -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_rule_gate_ab_parity -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_flag_defaults -v
```

如果 `scripts/run_micro_regression.sh` replay 模式需要本地 traces，但 `storage/llm_traces/` 不存在，应记录为“未运行 replay，缺少 traces”，不能把 evaluator A/B 通过误写成 full workflow replay 通过。

## 7. P1-A2 不做项

- 不接 runtime。
- 不新增 `load_qc_verifier_context` node。
- 不新增 chart asset/subtype production populator。
- 不解决 production finding → document subtype join key。
- 不定义 canonical suppressed audit source。
- 不新增 `qc_finding` / `qc_evidence` / `qc_finding_targets` 表。
- 不写 `findings.jsonl`。
- 不改 `_persist_findings`。
- 不改 front-end review UI。
- 不改 Chart Studio authoring。
- 不实现 ER-34 跨医嘱/手术记录数量一致性算法。
- 不把 `CHART_QC_RULE_GATE_V2=true` 设为默认。
