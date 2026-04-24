# Chart QC V2 P1-A3 S1a Subtype Classifier 派工任务单

生成日期：2026-04-24  
版本：v2（R1 返修）  
目标分支：`refactor/chart-qc-v2-p1-a3`  
任务定位：P1-A3 关键路径起点；只做 subtype classifier，不写 DB、不改 finding、不接 runtime。

## §0 范围声明

S1a 解决 `document_subtype_audit.rule_based_subtype` / `llm_subtype` / `final_subtype` 当前只有 DDL、没有 producer 的缺口。S1a 的产物供 S1b 写 `document_subtype_audit` 与 `qc_verifier_context` 使用。

S1a 不负责：

- `source_file` / `chart_document` / `document_subtype_audit` DB insert。
- `_build_platform_finding` join key。
- `state["qc_verifier_context"]` writer。
- runtime hook、aggregate bucket filter、canonical suppressed persistence、E2E。
- §4.1 / §4.8 gate-level 决策；这些由 reviewer 在 S2/S1b 前敲定。

## §1 上游约束

- master todolist §2 S1a：补 subtype 三字段真实 producer，classifier source 必须来自 chart document/document metadata 或显式 classifier output，不能从 finding title/body 反推。
- master todolist §4.7：classifier 策略是 dispatch-level，可在 S1a 派工单 resolve。
- handoff M1：生产链路必须能写入 chart asset/subtype 数据；S1a 只提供 subtype 值，S1b 才写入。
- P1-A2 runtime contract：`unknown_report` pass-through + warning；`pathology_report` pass-through；非病理 subtype 对 ER-34 suppress。
- `CHART_QC_RULE_GATE_V2` 默认 false 不翻；S1a 不读取该 flag。

## §2 当前代码锚点

- `backend/app/core/database_pg.py` 已定义 `document_subtype_audit` 表列：`rule_based_subtype`、`llm_subtype`、`final_subtype`、`decision_source`、`audit_payload`。
- 对 `backend/app --type py` grep：`rule_based_subtype` / `llm_subtype` / `final_subtype` 除 DDL 外无 producer。
- `backend/app/services/document_runtime_service.py` 产出 `section_files` 与 `scan_summary.sections`，可提供 `section_type`、`instance_name`、`pages`、`text` 等 document metadata。
- `backend/app/services/document_section_llm_classifier.py` 是 section title classifier，不是 document subtype classifier；S1a 不复用它做 LLM subtype（粒度不同：section 级 vs document 级）。
- `backend/tests/fixtures/chart_qc/*.json` 已有 minimal document metadata：`documents[].title`、`documents[].subtype_hint`、`expected_verdicts.document_subtype`。

## §3 已决策事项

1. S1a 选择 deterministic rule-based classifier，不引入 LLM subtype classifier。
2. `llm_subtype` 在 S1a 输出中保持 `None`；rule-based path 一律 `decision_source="rule_based"`，`"unknown"` 保留给未来混合策略。
3. ER-34 需要的闭集只到三类语义：`pathology_report`、`unknown_report`、其他非病理字符串。S1a 可输出 `lab_report`、`imaging_report`、`ecg_report` 等非病理 subtype，但不要把 subtype enum 过度扩成全院目录。
4. ambiguous generic report（例如只有“报告单”且无更多 metadata）默认 `unknown_report`，避免凭空 suppress。
5. fixture ownership：S1a 单测使用 minimal document metadata；S6 E2E 后续使用完整 chart QC case fixture，二者 subtype 期望必须对齐。

## §4 任务拆分

### Task S1a-01：新增 subtype classifier 纯函数

涉及文件：

- 新增：`backend/app/services/chart_document_subtype_classifier.py`
- 新增：`backend/tests/unit/test_chart_document_subtype_classifier.py`

建议接口：

- `classify_chart_document_subtype(document: dict[str, Any]) -> dict[str, Any]`

Input contract:

- `document` 至少需包含 `normalized_title` / `document_title` / `title` 中任一非空字符串，按此顺序作为 title fallback chain。
- 三者均空或缺失时，classifier 返回 `unknown_report`，并在 `audit_payload` 记录 `missing_title_fields`。
- 可选字段：`normalized_title`、`document_title`、`document_type`、`section_type`、`instance_name`、`checklist_category`、`text_preview`。
- S1a 不假设 document 来自 fixture / DB / `section_files`；S1b 后续负责适配层归一化。
- Classifier 不得读取 `subtype_hint`；该字段是 fixture-level ground truth hint，仅用于测试断言。

输出 dict 字段必须对齐后续 `document_subtype_audit` 写入：

- `rule_based_subtype`
- `llm_subtype`
- `final_subtype`
- `decision_source`
- `audit_payload`

规则要求：

- 输入优先读取 document metadata 字段：`normalized_title`、`document_title`、`title`、`document_type`、`section_type`、`instance_name`、`checklist_category`。可使用 `text_preview` 辅助判定并放进 audit，但不得依赖 finding title/body。
- pathology 关键字优先级最高：`病理`、`pathology` 等命中时输出 `pathology_report`。
- ECG 关键字输出 `ecg_report`；影像关键字输出 `imaging_report`；检验/化验关键字输出 `lab_report`。
- 无明确命中时输出 `unknown_report`，并在 `audit_payload` 记录 unmatched/ambiguous reason。
- 输出必须 deterministic；不得读取 `get_settings()`，不得调用 LLM，天然兼容 `LLM_MOCK_MODE=true`。
- `audit_payload` 必须是 JSON-serializable dict。

### Task S1a-02：把 micro fixtures 纳入 classifier 单测

涉及文件：

- `backend/tests/fixtures/chart_qc/true_pathology.json`
- `backend/tests/fixtures/chart_qc/urinalysis.json`
- `backend/tests/fixtures/chart_qc/ct_chest.json`
- `backend/tests/fixtures/chart_qc/ecg.json`
- `backend/tests/fixtures/chart_qc/cbc.json`
- 扩展同一测试文件：`backend/tests/unit/test_chart_document_subtype_classifier.py`

验收要求：

- `true_pathology` → `pathology_report`。
- `urinalysis` / `cbc` → `lab_report`。
- `ct_chest` → `imaging_report`。
- `ecg` → `ecg_report`。
- 每个 fixture 的 classifier `final_subtype` 必须等于 `expected_verdicts.document_subtype`；传入 classifier 前必须 strip `subtype_hint`。
- 新增 unknown/ambiguous 单测，确认无明确 metadata 时输出 `unknown_report`。

### Task S1a-03：记录 S1b 消费契约

涉及文件：

- `backend/app/services/chart_document_subtype_classifier.py`
- 本任务单或代码注释中的简短 contract docstring。

要求：

- 明确 S1b 只能消费 classifier output 写 `document_subtype_audit`，不得重新实现第二套 subtype 判定。
- `audit_payload` 至少包含 `classifier_version`、`matched_fields`、`matched_rule` 或 `unknown_reason`，便于后续 audit tab 与调试。
- 不在 S1a 中定义 chart asset canonical source；§4.8 gate-level 决策仍由 reviewer 决定。

## §5 不允许范围

- 不新增 DB 表或 DB 写入。
- 不接 `ChartAssetsJsonStore`。
- 不修改 `GraphState`。
- 不修改 `_build_platform_finding`。
- 不修改 `_node_postprocess_findings` 或 `postprocess_findings`。
- 不调用 LLM，不修改 `_call_llm_raw_messages` 签名。
- 不读取 `CHART_QC_RULE_GATE_V2`。
- 不从 finding title/body/reasoning 推断 subtype。
- 不读取 fixture/document 的 `subtype_hint` 字段，哪怕它存在。

## §6 验收线

S1a merge 前必须满足：

- classifier 单测覆盖 pathology、lab、imaging、ecg、unknown。
- micro fixtures 的 `final_subtype` 与 `expected_verdicts.document_subtype` 全一致。
- `llm_subtype` 在 rule-based path 下为 `None`。
- `unknown_report` 不被误归为非病理 subtype。
- 既有 P1-A2 evaluator tests 仍绿，证明 subtype 字符串语义未破坏。

建议命令：

```bash
cd backend && source .venv/bin/activate
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_document_subtype_classifier -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_er34_evaluator -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_micro_regression -v
```

## §7 回滚方式

回滚 S1a commit 即可。无 DB migration、无 runtime hook、无持久化变更，不需要数据修复。

## §8 Review 重点

- classifier 是否过度激进，把 ambiguous report 判成非病理。
- 是否意外引入 LLM / settings / runtime flag。
- fixture 期望是否与 P1-A2 micro evaluator probe 保持一致。
- S1b 消费契约是否足够明确，避免后续 populator 里再写一套 classifier。
