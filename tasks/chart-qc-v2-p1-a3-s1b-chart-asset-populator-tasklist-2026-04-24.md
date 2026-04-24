# Chart QC V2 P1-A3 S1b Chart Asset Populator 派工任务单

Version: v1  
Date: 2026-04-24  
Branch: `refactor/chart-qc-v2-p1-a3`

## §0 范围声明

本文件是 S1b 的派工级任务单。S1b 是 P1-A3 关键路径上 S1a 之后的第二步，目标是把真实 chart asset 与 subtype 上下文接入 runtime state。

S1b 负责：
- 使用 S1a 的 `classify_chart_document_subtype(document: dict[str, Any]) -> dict[str, Any]` 输出写入 `document_subtype_audit`。
- DB-only 写入 `source_file` / `chart_document` / `document_subtype_audit`。
- 在 `GraphState` 中新增并 populate `qc_verifier_context`。
- 让 `_build_platform_finding` 输出 `_chart_document_id` / `_source_file_id`，供后续 S3 runtime hook resolver 消费。

S1b 不负责：
- 新建 subtype classifier 或修改 S1a 规则。
- 接线 `ChartAssetsJsonStore`，§4.8 已按 DB-only 处理。
- `qc_finding` / `findings.jsonl` canonical suppressed persistence。
- ER-34 evaluator runtime hook、blocked precedence、SUPPRESS handler 调用。
- `aggregate_findings` bucket filter。
- DDL migration；S1b 只能使用当前已存在的 chart asset tables。
- E2E 非病理 suppress / 病理 pass-through；该验收归 S6。

## §1 上游约束

- master todolist §2 S1b：S1b owns `state["qc_verifier_context"]` writer；S3 只读取。
- master todolist §4.8 gate-level decision：chart asset canonical source 采用 DB-only；`ChartAssetsJsonStore` 保持未接线。
- master todolist §4.1 gate-level decision：已选择 DB path；S1b 不实现 suppressed finding persistence，后续 S2 依赖 S2a DDL。
- handoff M1：真实 production chain 必须写入 `source_file` / `chart_document` / `document_subtype_audit`。
- handoff M2：runtime finding 必须有 join key，不能依赖从 finding title/body 反推 subtype。
- P1-A2 契约保留：`CHART_QC_RULE_GATE_V2` 默认 false 不翻，flag=false regression 必须保持绿。
- 硬规则：5 份架构文档不动、`_call_llm_raw_messages` 签名零 diff、bypass 四条件 AND 不动、legacy ID 规则不动、`qc_verifier/` 不 import `app.graph.nodes.*`。

## §2 已验证代码锚点

- `GraphState` 当前有 `files`、`parsed_pages`、`document_sections_bundle`、`platform_document_outputs`、`findings`、`warnings`，尚无 `qc_verifier_context`。
- `parse_pdf` 产出的 `parsed_pages` 包含 `file_id`、`file_order`、`page_no`、`global_page_no`、`text`、`source`、`file_name`。
- `build_document_sections` 调用 `build_document_scan_bundle(...)`，写入 `state["document_sections_bundle"]`。
- `build_document_scan_bundle` 产出 `scan_summary.sections` 与 `section_files`；`section_files` 当前含 `index`、`section_type`、`instance_name`、`pages`、`char_count`、`text`、`checklist`、`field_hints`。
- `source_file` 列：`source_file_id`、`storage_file_id`、`display_name`、`mime_type`、`page_count`；`storage_file_id` 对 `files.file_id` 有唯一约束。
- `chart_document` 列：`chart_document_id`、`source_file_id`、`normalized_title`、`document_type`、`start_page`、`end_page`、`issued_at`、`page_spans`、`text_hash`；唯一约束为 `source_file_id` + `start_page` + `end_page` + `normalized_title`。
- `document_subtype_audit` 列：`subtype_audit_id`、`chart_document_id`、`rule_based_subtype`、`llm_subtype`、`final_subtype`、`decision_source`、`audit_payload`；`chart_document_id` 唯一。
- `resolve_document_subtype_for_finding` 当前读取 `document_subtype_by_finding_id`、`document_subtype_by_section_id`、`document_subtype_by_chart_document_id`、`document_subtype_by_source_file_id`，并支持 public / underscore join key。
- `_build_platform_finding(...)` 当前签名只接收 checkpoint/unit 信息，返回 `_checkpoint_id`，尚无 `_chart_document_id` / `_source_file_id`。

## §3 S1b 内部决策

1. Chart asset canonical：DB-only。不得在 S1b 接线 `ChartAssetsJsonStore`，避免 DB/JSON 双真相源。
2. Idempotency：S1b 必须具备幂等性。同一 case / same storage file / same detected document 重跑不得让 `source_file`、`chart_document`、`document_subtype_audit` 行数翻倍。
3. 判等依据：
   - `source_file` 以 `storage_file_id` 判等。
   - `chart_document` 以现有唯一约束 `source_file_id` + `start_page` + `end_page` + `normalized_title` 判等。
   - `document_subtype_audit` 以 `chart_document_id` 判等。
4. `qc_verifier_context` writer 可拆两段：
   - chart asset populator 完成后填 document 维度 maps。
   - findings 构建后补 `document_subtype_by_finding_id`，如果当时已有 stable finding id。
5. 若 S1b 无法在 finding id 分配前补齐 `document_subtype_by_finding_id`，merge-gate 可接受该 map 为空；但 `_chart_document_id` / `_source_file_id` 必须可让 resolver 走 document/source-file fallback。
6. S1b 不读取 `subtype_hint`。该字段只允许作为 fixture ground truth，不得作为 populator 或 classifier 输入。

## §4 具体任务

### Task S1b-01：新增 chart asset DB populator

涉及文件：
- `backend/app/graph/nodes/` 下新增或扩展 chart asset populator 节点。
- `backend/app/graph/workflow.py`
- 必要时新增 `backend/app/services/` helper，但不得重复实现 S1a classifier。
- 对应 unit tests。

要求：
- 从 `state["files"]` / `state["parsed_pages"]` / `state["document_sections_bundle"]` 归一化出 source file 与 chart document payload。
- 写入或复用 `source_file` rows，`storage_file_id` 必须来自已存在的 `files.file_id` 语义，不得编造脱离 `files` 表的 storage id。
- 写入或复用 `chart_document` rows，字段必须落在现有 `chart_document` schema 上。
- 对每个 `chart_document` 调用 S1a classifier，并写入或更新 `document_subtype_audit`。
- `audit_payload` 必须保持 JSON-serializable dict。
- 同一输入重复执行时，三表 row count 不得翻倍。
- 不写 `chart_section`，除非派工 review 明确追加；P1-A3 M1 的必需全集是三表。

验收：
- 单测断言 populator 对同一 fixture 运行两次后，`source_file` / `chart_document` / `document_subtype_audit` insert 路径不会产生重复 rows。
- 单测断言 `document_subtype_audit` 三个 subtype 字段与 S1a classifier output 对齐。
- 单测断言传入 populator 的 fixture 即使存在 `subtype_hint`，该字段也不会进入 classifier input。
- 手工验收命令：真实 fixture run 后执行 SQL，确认 `SELECT count(*) FROM source_file`、`chart_document`、`document_subtype_audit` 均非零，并且重复 run 后 row count 稳定。

### Task S1b-02：新增 `GraphState.qc_verifier_context` writer

涉及文件：
- `backend/app/graph/state.py`
- S1b populator 节点或同 scope 内的 context writer。
- 对应 unit tests。

要求：
- 在 `GraphState` TypedDict 中新增 `qc_verifier_context: dict[str, Any]`。
- Populate 结构必须兼容 `resolve_document_subtype_for_finding` 当前 consumer：
  - `document_subtype_by_finding_id`
  - `document_subtype_by_section_id`
  - `document_subtype_by_chart_document_id`
  - `document_subtype_by_source_file_id`
- S1b 负责完整 writer 路径；populator 与 context writer 可同节点或拆两节点，但都在 S1b scope 内，非 S3 承担。
- document/source-file 维度 map 必须在 `_node_postprocess_findings` 之前可用。
- `document_subtype_by_finding_id` 若需要 findings 构建后补充，派工实现必须显式说明调用点。

验收：
- 单测断言 `state["qc_verifier_context"]["document_subtype_by_chart_document_id"]` 可由 `chart_document_id` 查到 `final_subtype`。
- 单测断言 `state["qc_verifier_context"]["document_subtype_by_source_file_id"]` 可由 `source_file_id` 查到 fallback subtype。
- 单测断言空文档或 unknown subtype 不会让 writer 抛异常；缺失 subtype 应保持 resolver 可 pass-through。

### Task S1b-03：让 `_build_platform_finding` 输出 join keys

涉及文件：
- `backend/app/graph/nodes/run_reasoning_units.py`
- 对应 unit tests。

要求：
- `_build_platform_finding` 只能做 additive field 扩展，不得删除或重命名现有字段。
- 输出 `_chart_document_id` / `_source_file_id`。
- 如能定位 section identity，也可输出 `_section_id`，但不得作为 S1b merge 必需项。
- `trigger_conditions` 内可同步携带可验证 join key，但不得改变 `checkpoint_id` 语义。
- 保持现有 `finding_type`、`risk_level`、`dedupe_key`、`_checkpoint_id`、legacy evidence/finding ID 规则不变。
- 如果 deterministic hint path 与 LLM parsed path 的 finding 来源不同，必须保证二者不会产生 flag-dependent 差异。

验收：
- 单测断言 `_build_platform_finding` 在传入 document/source identity 时输出 `_chart_document_id` / `_source_file_id`。
- 单测断言未传 document/source identity 的 legacy 调用仍返回原有 finding 字段，不抛异常。
- `test_chart_qc_rule_gate_ab_parity.py` 必须保持绿。
- `scripts/run_micro_regression.sh --mode=ab` 必须保持绿。

### Task S1b-04：接入 workflow 执行顺序

涉及文件：
- `backend/app/graph/workflow.py`
- 必要的 node import / wiring。

要求：
- populator/context writer 必须在后续 S3 的 `_node_postprocess_findings` 之前执行。
- 推荐位置：`build_document_sections` 之后、reasoning units 之前；若实现选择拆两段，第二段必须明确在 findings 构建后、postprocess 前执行。
- 不改变 existing blocked/error routing。
- 不改变 `CHART_QC_RULE_GATE_V2` 默认值或读取语义。

验收：
- 单测或 graph wiring test 断言 S1b node 在 `build_document_sections` 后执行。
- 单测或 graph wiring test 断言 S1b node 不绕过既有 blocked/error conditional edges。
- 手工 smoke：mock mode 下跑一次 chart QC fixture，state 内存在 `qc_verifier_context` 且 warnings 无 S1b exception。

## §5 不允许范围

- 不修改 `_call_llm_raw_messages` 签名。
- 不改 bypass 四条件 AND。
- 不改 legacy `finding_id` / `evidence_id` 生成规则。
- 不在 `qc_verifier/` import `app.graph.nodes.*`。
- 不翻 `CHART_QC_RULE_GATE_V2` 默认值。
- 不改五份架构文档。
- 不新增 `qc_finding` / `qc_evidence` / `qc_finding_targets` / `qc_suppressed_log` DDL。
- 不接线 `ChartAssetsJsonStore`。
- 不把 `state["suppressed_findings"]` 定义为 canonical；当前该 key 零出现，此条为未来防御。
- 不读取 fixture `subtype_hint` 作为 classifier/populator 输入。
- 不把 ER-34 runtime hook 或 aggregate bucket filter 塞进 S1b。

## §6 验收线

Merge-gate 必须满足：
- S1a classifier 单测保持绿。
- S1b 新增 populator/context/join-key 单测保持绿。
- `CHART_QC_RULE_GATE_V2=false` 下 legacy findings / evidence_links / aggregated_findings_json 写入零 diff。
- `_build_platform_finding` additive fields 不破坏 P1-A1 utility flag-independence。
- `test_chart_qc_rule_gate_ab_parity.py` 保持绿。
- `scripts/run_micro_regression.sh --mode=ab` 保持绿。

建议命令：

```bash
cd backend
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_document_subtype_classifier -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_qc_verifier_subtype_context -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_er34_evaluator -v
PYTHONPYCACHEPREFIX=/tmp/pycache PYTHONPATH=. python3 -m unittest tests.unit.test_chart_qc_micro_regression -v
bash scripts/run_micro_regression.sh --mode=ab
```

Manual DB acceptance：
- 跑真实 chart QC fixture 后，`source_file` / `chart_document` / `document_subtype_audit` 均有非零 rows。
- 同一 fixture 重跑后，三表 rows 不翻倍。
- 查到的 `document_subtype_audit.final_subtype` 至少覆盖一个 `pathology_report` 与一个非病理 subtype，供 S6 使用。

## §7 风险与前置预防

| 风险 | 影响 | 前置预防 |
| --- | --- | --- |
| populator 缺 idempotency | 同 case 重跑导致 chart asset rows 翻倍，context map 歧义 | S1b 先写重复 run 单测，使用现有唯一约束判等 |
| join key 只写 DB、不进 finding | S3 resolver 拿不到 subtype，ER-34 全 pass-through | S1b merge-gate 要求 `_build_platform_finding` additive join key 单测 |
| DB-only 决策被 JsonStore 双写绕开 | chart asset 出现两条真相源 | §5 明确禁止接线 `ChartAssetsJsonStore` |
| `subtype_hint` 被重新作为输入 | classifier 验收循环论证在 S1b 复发 | populator 单测 strip/poison `subtype_hint`，断言 classifier input 不含该字段 |
| S1b node 顺序晚于 postprocess | S3 runtime hook 读到空 `qc_verifier_context` | workflow wiring test 锁定 S1b 在 postprocess 前 |

## §8 回滚

回滚 S1b commit 即可。S1b 不含 DDL migration；若已在本地测试 DB 写入 chart asset rows，可用 fixture case 的 storage_file_id 精确删除 `document_subtype_audit` → `chart_document` → `source_file` 测试数据。不得用全表 truncate 作为回滚手段。

## §9 Review 重点

- 是否真的只使用当前 schema 已存在列，没有偷加 DDL。
- `qc_verifier_context` writer 是否完整归属 S1b，没有把 producer 责任漏给 S3。
- `_build_platform_finding` 改动是否 additive，且 flag=false / A/B regression 仍绿。
- DB-only canonical 是否执行到底，没有接线 JsonStore。
- idempotency 单测是否覆盖 source/document/audit 三层。
- populator 是否完全绕开 `subtype_hint`。
