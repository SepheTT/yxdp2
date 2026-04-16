# Observation Layer + Skill Hardening 实施计划 v2（2026-04-13）

## 0. 一句话目标

把 clinical skill 的运行结果从"只看到 findings"升级为"每个 checkpoint 的判断都可见、可追溯、可回归"，同时让 skill 内容从"散落在 DB 列里"变成"每次发布都有完整快照、可 diff、可回滚"。

不推翻 LangGraph 流水线，不换模型，不重构前端。在现有 DB + 本地 storage 的基础上增量改造。

---

## 1. 当前代码现实（改造的起点）

### 1.1 run_reasoning_units 的数据流

```
_execute_one_unit(unit)
  → _assemble_prompt(...)       # 组装 prompt
  → _call_llm(prompt, unit)     # httpx.post 直调 LLM gateway
  → _parse_review_response(...) # 返回 { parsed_ok, results, findings }
  → _validate_completion(...)   # 检查 completion_policy
  → return (unit_findings, doc_output)
```

关键问题：
- `_parse_review_response` 返回的 `results` 列表包含**每个 checkpoint 的完整判断**（含 pass/na/fail/needs_plan + reasoning + recommendation）
- 但 `results` 在 `_execute_one_unit` 返回后**就被丢弃**了
- 只有 `unit_findings`（非 pass/na）进入 `state["findings"]`
- pass 和 na 的 checkpoint 结果**完全消失**，不存入 state、不存入 DB、不进入 trace

### 1.2 trace_json 的当前结构

```json
{
  "trace_version": "phase1_v1",
  "run_type": "review",
  "retrieval_trace": [...],
  "llm_events": [
    {"task": "extract_segment_facts", "model_name": "MiniMax-M2.5"},
    {"task": "generate_report", "model_name": "MiniMax-M2.5"}
  ],
  "warnings": [...],
  "flags": {"insufficient_info": false, "blocked": false},
  "skill_versions_used": ["v1.3.0"]
}
```

问题：
- `llm_events` 里没有 reasoning_units 的 LLM 调用（_call_llm 用裸 httpx，没接入 trace）
- 没有 per-unit outcome 信息
- 没有 prompt hash、token 用量、延迟分布

### 1.3 产出 outcome 的 5 条路径（不只是 LLM 返回）

| 路径 | 当前代码位置 | 产出什么 | 是否被持久化 |
| --- | --- | --- | --- |
| LLM 正常返回 | `_parse_review_response` 的 `results` 列表 | 每个 checkpoint 的 result/reasoning/recommendation | ❌ pass/na 丢弃 |
| completion_policy 补缺失 | `_validate_completion` | insufficient finding for missing checkpoints | ✅ 进 findings（但没有 outcome 记录） |
| response parse 失败 | `_parse_review_response` 返回 `parsed_ok=False` | error finding | ✅ 进 findings |
| LLM 调用异常/超时 | `_call_llm` 返回 `{"_error": ...}` | error finding | ✅ 进 findings |
| precondition 不满足 | 当前不存在 | — | — |

核心缺陷：只有"进 findings"的路径被持久化，"正常 pass/na"和"产出 outcome 的过程信息"全部丢失。

### 1.4 Skill 版本内容的存储现状

skill_versions 表有 28 个 JSON/TEXT 内容列。这些列是 mutable 的——Chart Studio 的 update_authoring 会创建新 version，但没有"某次发布的完整 artifact 快照"。publish 只是把 `is_published` 改成 1。

### 1.5 本地存储路径

```
storage_root: /Users/ryan/Documents/dev/vscodeprjs/yxdp2/storage
├── uploads/          # 用户上传的文件
├── parsed/           # PDF 解析结果
├── reports/          # 生成的报告
└── skill-packages/   # Phase 2 本地导入的 bundle 文件
```

---

## 2. 改造总方案

### 架构核心变化：Observation-first, Finding-second

```
改造前：
  unit → LLM → parse → [pass/na 丢弃] → [非pass → finding] → aggregate → report

改造后：
  unit → LLM → parse → checkpoint_outcome（全部保留，统一 schema）
                           ├─ pass/na/skipped → 只存 observation，不进 finding
                           └─ issue/needs_plan/insufficient → 投影为 finding → aggregate → report
```

所有产出 outcome 的路径（LLM 返回 / completion_policy 补缺 / parse 失败 / 超时异常 / precondition 短路）都走统一的 `emit_outcome()` builder，保证字段一致。

### 存储策略

| 数据类型 | 存储位置 | 说明 |
| --- | --- | --- |
| Per-checkpoint outcome | `review_runs.trace_json` 内新增 `unit_outcomes` key | 最小改动，不加新表 |
| Reasoning LLM 调用记录 | `review_runs.trace_json` 内 `llm_events` 扩展 | 已有 key，只需补数据 |
| Skill 发布快照 | `storage/skill-snapshots/{skill_id}/{version_id}/` + DB 新列引用 | 本地文件 + DB 指针 |
| Regression test pack | `storage/regression-packs/{skill_id}/` | 本地 JSON 文件 |

---

## 3. Phase A0：统一 Outcome Schema + Builder（第零步）

### 3.1 目标

在写任何持久化代码之前，先定死 checkpoint outcome 的数据 schema 和统一 builder，避免后续各路径字段不一致导致返工。

### 3.2 Outcome Schema（双层字段）

每个 checkpoint outcome 必须包含以下字段：

```json
{
  "unit_id": "stroke0413_v13_rebalance_closure",
  "unit_name": "出血后恢复与二级预防闭环",
  "checkpoint_id": "RC-01",
  "checkpoint_text": "若已发生实质性出血，是否形成了可执行的停药-保护-评估-恢复抗栓闭环...",
  "raw_result": "needs_plan",
  "status": "needs_plan",
  "source": "llm",
  "checkpoint_severity": "medium",
  "confidence": 0.76,
  "clinician_visible": true,
  "rationale": "出院计划已包含消化内科就诊...",
  "recommendation": "建议在出院小结中明确...",
  "kb_query_hints": ["卒中出血后抗栓恢复时间窗"],
  "selected_section_ids": ["daily_progress_note#3", "discharge_summary#1"],
  "selected_fact_paths": ["adverse_events", "medication_timeline", "followup_plan"],
  "missing_required_inputs": [],
  "batch_id": "1/1",
  "llm_event_id": null
}
```

#### 字段语义说明

**判断结果（双层）**：

| 字段 | 语义 | 值域 | 谁写 |
| --- | --- | --- | --- |
| `raw_result` | 忠实保留原始判定来源的原话 | LLM 返回的 `pass\|na\|fail\|needs_plan\|insufficient_info`；或 precondition/completion_policy 产生的原始判定 | 各产出路径 |
| `status` | 平台内部统一归一化后的枚举 | `pass\|na\|issue\|needs_plan\|insufficient\|skipped\|error` | `emit_outcome` builder |
| `source` | 这个结果是谁产出的 | `llm\|precondition\|completion_policy\|parser\|timeout\|exception` | `emit_outcome` builder |

**raw_result → status 映射规则**：

| raw_result | status | 说明 |
| --- | --- | --- |
| `pass` | `pass` | LLM 认为合理 |
| `na` | `na` | LLM 认为不适用 |
| `fail` | `issue` | LLM 认为不合理 |
| `needs_plan` | `needs_plan` | LLM 认为需要完善 |
| `insufficient_info` | `insufficient` | LLM 认为信息不足 |
| — | `skipped` | precondition 或 completion_policy 产出（非 LLM） |
| — | `error` | parse 失败、超时、异常 |

**Clinician 可见性（error/timeout 隔离）**：

| 字段 | 语义 | 默认值 |
| --- | --- | --- |
| `clinician_visible` | 这个 outcome 是否可以投影为 clinician-facing finding | `true` |

规则：
- `source=llm` 且 `status` 不是 `error` → `clinician_visible=true`
- `source=parser / timeout / exception` → `clinician_visible=false`
- `source=precondition / completion_policy` → `clinician_visible=true`（skipped/insufficient 仍然对临床有信息量）

投影到 finding 时：`clinician_visible=false` 的 outcome **不进入** clinician-facing finding 列表，只留在 observation 层供调试。这防止了"两个 unit 解析失败，把结果拖成低质量占位 insufficient"的问题——parse failure 只记录不投影。

**输入溯源**：

| 字段 | 语义 |
| --- | --- |
| `selected_section_ids` | 这个 unit 实际选中了哪些 section（如 `["orders#1", "daily_progress_note#3"]`） |
| `selected_fact_paths` | 哪些 required facts 命中了（如 `["medications", "medication_timeline"]`） |
| `missing_required_inputs` | 哪些 required section/fact 没命中（如 `["nursing_note"]`） |
| `batch_id` | 这个 checkpoint 属于哪个 batch LLM 调用（如 `"1/2"` 表示第 1 批共 2 批） |

**LLM 关联**：

| 字段 | 语义 |
| --- | --- |
| `llm_event_id` | 对应 `llm_events` 数组中的事件索引或 ID，便于关联 prompt hash 和延迟 |

### 3.3 统一 Builder

```python
def emit_outcome(
    *,
    unit: dict,
    checkpoint: dict,
    raw_result: str,
    status: str,
    source: str,
    confidence: float | None = None,
    rationale: str = "",
    recommendation: str = "",
    kb_query_hints: list[str] | None = None,
    selected_section_ids: list[str] | None = None,
    selected_fact_paths: list[str] | None = None,
    missing_required_inputs: list[str] | None = None,
    batch_id: str | None = None,
    llm_event_id: str | None = None,
) -> dict:
    # clinician_visible: error/timeout/exception 类 outcome 不投影为 finding
    clinician_visible = source not in ("parser", "timeout", "exception") and status != "error"
    
    return {
        "unit_id": unit.get("unit_id", ""),
        "unit_name": unit.get("unit_name", ""),
        "checkpoint_id": str(checkpoint.get("id", checkpoint.get("checkpoint_id", ""))),
        "checkpoint_text": str(checkpoint.get("check", ""))[:200],
        "raw_result": raw_result,
        "status": status,
        "source": source,
        "checkpoint_severity": str(checkpoint.get("severity", "")),
        "confidence": confidence,
        "clinician_visible": clinician_visible,
        "rationale": str(rationale)[:500],
        "recommendation": str(recommendation)[:300],
        "kb_query_hints": kb_query_hints or [],
        "selected_section_ids": selected_section_ids or [],
        "selected_fact_paths": selected_fact_paths or [],
        "missing_required_inputs": missing_required_inputs or [],
        "batch_id": batch_id,
        "llm_event_id": llm_event_id,
    }
```

所有路径都调这个函数：

| 路径 | 调用示例 |
| --- | --- |
| LLM 正常返回 pass | `emit_outcome(source="llm", raw_result="pass", status="pass", ...)` |
| LLM 正常返回 fail | `emit_outcome(source="llm", raw_result="fail", status="issue", ...)` |
| completion_policy 补缺失 | `emit_outcome(source="completion_policy", raw_result="missing", status="insufficient", ...)` |
| precondition 不满足（高置信） | `emit_outcome(source="precondition", raw_result="not_applicable", status="na", ...)` |
| precondition 不满足（低置信） | `emit_outcome(source="precondition", raw_result="signal_absent", status="skipped", ...)` |
| parse 失败 | `emit_outcome(source="parser", raw_result="parse_error", status="error", ...)` |
| LLM 超时 | `emit_outcome(source="timeout", raw_result="timeout", status="error", ...)` |

### 3.4 Outcome Summary（后端生成，不留给前端）

在 `run_reasoning_units` 主函数末尾，汇总 `all_checkpoint_outcomes` 后生成：

```python
def build_outcome_summary(outcomes: list[dict]) -> dict:
    counter = {}
    for o in outcomes:
        s = o.get("status", "unknown")
        counter[s] = counter.get(s, 0) + 1
    return {
        "total_units": len(set(o.get("unit_id") for o in outcomes)),
        "total_checkpoints": len(outcomes),
        **{k: counter.get(k, 0) for k in
           ["pass", "na", "issue", "needs_plan", "insufficient", "skipped", "error"]},
    }
```

写入 `state["outcome_summary"]`，最终进 `trace_json.outcome_summary`。

### 3.5 改动清单

| 文件 | 改动 | 行数 |
| --- | --- | --- |
| `run_reasoning_units.py` | 新增 `emit_outcome` + `build_outcome_summary` | ~60 行 |
| **总计** | | **~60 行** |

---

## 4. Phase A：Checkpoint Observation 层 + Instrumented LLM Events

### 4.1 目标

让每个 reasoning unit 的每个 checkpoint 的完整判断结果（含 pass/na）以及它"看到了什么输入"都被持久化，可查、可展示、可统计。同时把 reasoning_units 的 LLM 调用接入 trace。

### 4.2 后端改动

#### 4.2.1 修改 run_reasoning_units.py 的 _execute_one_unit

**改动 1：收集 section_ids 和 fact_paths**

在 `_select_sections` 返回时同时产出 section IDs：

```python
def _select_sections(unit, section_files, role_map):
    # 现有选择逻辑
    selected = [...]
    # 新增：返回 (texts, ids)
    section_ids = [f"{sf.get('section_type','?')}#{i}" for i, sf in enumerate(selected)]
    return selected_texts, section_ids
```

在 `_select_facts` 返回时同时产出 fact_paths 和 missing_paths：

```python
def _select_facts(unit, patient_facts, clinical_facts):
    # 现有选择逻辑
    matched_paths = []
    missing_paths = []
    for selector in unit.get("fact_selectors", []):
        path = selector.get("path", "")
        value = _resolve_fact_path(path, patient_facts, clinical_facts)
        if value is not None:
            matched_paths.append(path)
        elif selector.get("required"):
            missing_paths.append(path)
    return fact_data, matched_paths, missing_paths
```

**改动 2：用 emit_outcome 替代现有的 finding 生成**

在 `_parse_review_response` 之后，遍历所有 checkpoint 结果时：

```python
# 对每个 checkpoint result
checkpoint_outcomes = []
for r in merged_results:
    raw_result = r.get("result", "unknown")
    status = _map_raw_to_status(raw_result)
    
    outcome = emit_outcome(
        unit=unit,
        checkpoint=_find_checkpoint(r.get("checkpoint_id"), checkpoints),
        raw_result=raw_result,
        status=status,
        source="llm",
        confidence=_default_platform_confidence(raw_result, cp_severity),
        rationale=r.get("reasoning", ""),
        recommendation=r.get("recommendation", ""),
        kb_query_hints=r.get("kb_query_hints", []),
        selected_section_ids=section_ids,
        selected_fact_paths=matched_paths,
        missing_required_inputs=missing_paths,
        batch_id=f"{batch_idx+1}/{len(batch_list)}",
        llm_event_id=current_llm_event_id,
    )
    checkpoint_outcomes.append(outcome)
```

对 `_validate_completion` 补缺失的 checkpoint 也走 `emit_outcome(source="completion_policy")`。

**改动 3：修改返回签名**

```python
def _execute_one_unit(unit_idx, unit) -> tuple[list[dict], list[dict] | None, list[dict], list[dict]]:
    """Returns (findings, doc_output_or_None, checkpoint_outcomes, unit_llm_events)."""
```

每个 unit 返回自己的 `unit_llm_events`（不共享并发 list）。

#### 4.2.2 LLM Instrumentation

在 `_call_llm` 内部包一层，返回 event dict 和 response：

```python
def _call_llm(prompt, unit, settings):
    task_model = resolve_task_model("run_reasoning_units", settings=settings)
    checkpoint_ids = [cp.get("id", "") for cp in (unit.get("checkpoints") or [])]
    batch_id = unit.get("_batch_id", "")
    
    t0 = time.monotonic()
    # ... 现有 httpx.post 调用 ...
    latency_ms = int((time.monotonic() - t0) * 1000)
    
    llm_event = {
        "task": "run_reasoning_units",
        "unit_id": unit.get("unit_id", ""),
        "checkpoint_ids": checkpoint_ids,
        "batch_id": batch_id,
        "model_name": task_model,
        "latency_ms": latency_ms,
        "prompt_chars": len(prompt),
        "response_chars": len(content) if content else 0,
        "template_hash": hashlib.sha256(
            json.dumps({"task_template": unit.get("task_template",""),
                        "policy_notes": unit.get("policy_notes",""),
                        "checkpoints": unit.get("checkpoints",[])},
                       sort_keys=True).encode()
        ).hexdigest()[:16],
        "rendered_prompt_hash": hashlib.sha256(prompt.encode()).hexdigest()[:16],
        "parse_ok": True,  # 后续可能更新
        "validation_error": None,
    }
    
    return content, llm_event
```

#### 4.2.3 主函数汇总

```python
all_findings = []
all_checkpoint_outcomes = []
all_llm_events = []

# ... 执行 units ...
# 并行模式：
unit_findings, doc_output, outcomes, unit_events = future.result()
all_findings.extend(unit_findings)
all_checkpoint_outcomes.extend(outcomes)
all_llm_events.extend(unit_events)

# 写入 state
state["unit_outcomes"] = all_checkpoint_outcomes
state["outcome_summary"] = build_outcome_summary(all_checkpoint_outcomes)
# 合并 llm_events
existing_events = state.get("llm_events") or []
state["llm_events"] = existing_events + all_llm_events
```

#### 4.2.4 修改 trace_view_service.py

```python
def build_review_run_trace_payload(
    *, retrieval_trace=None, llm_events=None, warnings=None,
    errors=None, flags=None, skill_versions_used=None,
    error_stage=None,
    unit_outcomes=None,
    outcome_summary=None,
) -> dict | None:
    payload = {"trace_version": "phase1_v2", "run_type": "review"}
    # ... 现有字段 ...
    if unit_outcomes:
        payload["unit_outcomes"] = unit_outcomes
    if outcome_summary:
        payload["outcome_summary"] = outcome_summary
    return payload if len(payload) > 2 else None
```

#### 4.2.5 修改 audit_persist.py

```python
review_trace = build_review_run_trace_payload(
    retrieval_trace=...,
    llm_events=state.get("llm_events"),
    warnings=..., flags=..., skill_versions_used=...,
    unit_outcomes=state.get("unit_outcomes"),
    outcome_summary=state.get("outcome_summary"),
)
```

### 4.3 trace_json 改造后的完整结构

```json
{
  "trace_version": "phase1_v2",
  "run_type": "review",
  "retrieval_trace": [...],
  "llm_events": [
    {"task": "extract_segment_facts", "model_name": "MiniMax-M2.5"},
    {
      "task": "run_reasoning_units",
      "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
      "checkpoint_ids": ["AT-01"],
      "batch_id": "1/1",
      "model_name": "MiniMax-M2.5",
      "latency_ms": 8200,
      "prompt_chars": 12400,
      "response_chars": 1800,
      "template_hash": "a3f2c1d4e5678901",
      "rendered_prompt_hash": "b7d4e2f3a1234567",
      "parse_ok": true,
      "validation_error": null
    },
    {
      "task": "run_reasoning_units",
      "unit_id": "stroke0413_v13_bleed_rebalance_action",
      "checkpoint_ids": ["BL-01"],
      "batch_id": "1/1",
      "model_name": "MiniMax-M2.5",
      "latency_ms": 9100,
      "prompt_chars": 15600,
      "response_chars": 2400,
      "template_hash": "c8e9f0a1b2345678",
      "rendered_prompt_hash": "d1a2b3c4d5678901",
      "parse_ok": true,
      "validation_error": null
    },
    {"task": "generate_report", "model_name": "MiniMax-M2.5"}
  ],
  "unit_outcomes": [
    {
      "unit_id": "stroke0413_v13_antithrombotic_mainline_action",
      "unit_name": "住院期抗栓主线与关键转折节点",
      "checkpoint_id": "AT-01",
      "checkpoint_text": "住院期抗栓主线与主要转折节点是否与卒中类型...",
      "raw_result": "pass",
      "status": "pass",
      "source": "llm",
      "checkpoint_severity": "不合理",
      "confidence": 0.82,
      "rationale": "该病例为缺血性卒中合并颈内动脉闭塞，住院期间先替罗非班强化后转双抗...",
      "recommendation": "",
      "kb_query_hints": [],
      "selected_section_ids": ["orders#1", "daily_progress_note#3", "medication_adjustment#2"],
      "selected_fact_paths": ["medications", "medication_timeline", "medication_changes", "stroke_type"],
      "missing_required_inputs": [],
      "batch_id": "1/1",
      "llm_event_id": 1
    },
    {
      "unit_id": "stroke0413_v13_bleed_rebalance_action",
      "unit_name": "出血后停-治-评估-再启动闭环",
      "checkpoint_id": "BL-01",
      "checkpoint_text": "若已发生实质性出血，是否形成了可执行的停药-保护-评估-恢复抗栓闭环...",
      "raw_result": "needs_plan",
      "status": "needs_plan",
      "source": "llm",
      "checkpoint_severity": "不合理",
      "confidence": 0.76,
      "rationale": "出院计划已包含消化内科就诊、择期加用抗血小板药物...",
      "recommendation": "建议在出院小结中明确：1) 消化道出血恢复时间窗...",
      "kb_query_hints": ["卒中出血后抗栓恢复时间窗"],
      "selected_section_ids": ["daily_progress_note#5", "discharge_summary#1", "orders#3"],
      "selected_fact_paths": ["adverse_events", "medication_timeline", "followup_plan", "discharge_medications"],
      "missing_required_inputs": ["nursing_note"],
      "batch_id": "1/1",
      "llm_event_id": 2
    }
  ],
  "outcome_summary": {
    "total_units": 2,
    "total_checkpoints": 2,
    "pass": 1,
    "na": 0,
    "issue": 0,
    "needs_plan": 1,
    "insufficient": 0,
    "skipped": 0,
    "error": 0
  },
  "warnings": [...],
  "flags": {...},
  "skill_versions_used": ["v1.3.1"]
}
```

### 4.4 前端改动

#### 4.4.1 主战场：reviewer 详情页（`/reviews/[runId]`）

**这是日常最常看的页面。** observation panel 必须优先接到这里。

在 `frontend/src/app/(reviewer)/reviews/[runId]/page.tsx` 的 run detail 区域新增 "执行明细" 折叠面板。数据来源：`review_service.get_review_detail()` 返回的 `trace_json.unit_outcomes` + `trace_json.outcome_summary`。

```
📋 执行明细（2 action units / 2 checkpoints）
  ✅ pass: 1  |  ⚠️ needs_plan: 1  |  ❌ issue: 0  |  ⏭️ na: 0

  ▸ [住院期抗栓主线] AT-01: pass (0.82) via llm [8.2s]
    sections: orders#1, daily_progress_note#3
    facts: medications ✓, medication_timeline ✓, stroke_type ✓
    "该病例为缺血性卒中合并颈内动脉闭塞..."

  ▾ [出血后再平衡闭环] BL-01: needs_plan (0.76) via llm [9.1s]
    sections: daily_progress_note#5, discharge_summary#1
    facts: adverse_events ✓, followup_plan ✓ | ⚠️ missing: nursing_note
    "出院计划已包含消化内科就诊..."
    → 建议：建议在出院小结中明确...
```

`clinician_visible=false` 的 outcome（parser/timeout/exception）在面板里用灰色 `⚙️ error` 标签展示，但不出现在 findings 列表里。

#### 4.4.2 同步接入 skill run 页面

在 `UnifiedSkillRunPage.tsx`（`/skills/[id]/run`）的 run detail 区域也接同一个 `CheckpointOutcomesPanel` 组件。两个页面复用同一个组件，只是数据来源不同。

### 4.5 改动清单

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `run_reasoning_units.py` | 修改 _execute_one_unit（收集 outcomes + section_ids + fact_paths）、_call_llm 加 instrumentation、主函数汇总 | ~100 行 |
| `trace_view_service.py` | build_review_run_trace_payload 加 unit_outcomes + outcome_summary | ~8 行 |
| `audit_persist.py` | 传入 unit_outcomes + outcome_summary | ~5 行 |
| `CheckpointOutcomesPanel.tsx` | 新建共享组件 | ~100 行 |
| `reviews/[runId]/page.tsx` | 接入 CheckpointOutcomesPanel（**主战场**） | ~15 行 |
| `UnifiedSkillRunPage.tsx` | 接入 CheckpointOutcomesPanel | ~10 行 |
| **总计** | | **~240 行** |

### 4.6 验证标准

- [ ] 重跑一条 v1.3.1 run，trace_json 里能看到所有 checkpoint 的 status + raw_result + source + rationale
- [ ] pass 的 checkpoint（如 AT-01）在 trace 里有完整 rationale，能看到 LLM 为什么判 pass
- [ ] llm_events 里能看到 run_reasoning_units 的每次 LLM 调用（unit_id / latency / template_hash / rendered_prompt_hash）
- [ ] outcome_summary 数字与 unit_outcomes 列表一致
- [ ] selected_section_ids 和 selected_fact_paths 能看到这个 unit 实际选到了什么
- [ ] missing_required_inputs 能看到哪些 required 资源没命中
- [ ] 前端 run detail 页能展示 per-unit outcome 摘要（含 pass/na）
- [ ] pass/na 的 checkpoint 在前端可查但不出现在 findings 列表里

---

## 5. Phase A.5：Unit Dry-Run（API + Web）

### 5.1 目标

提供一个"单独跑某个 unit"的能力，不需要整条 pipeline 全跑。同时提供 Web 入口，让 skill 作者在 Chart Studio 里直接试跑。

### 5.2 后端 API 端点

```
POST /api/v1/chart-studio/{skill_id}/dry-run-unit
```

Request body:

```json
{
  "version_id": "74027443-...",
  "unit_id": "stroke0413_v13_bleed_rebalance_action",
  "case_id": "db7a9621-..."
}
```

Response:

```json
{
  "unit_id": "stroke0413_v13_bleed_rebalance_action",
  "unit_name": "出血后停-治-评估-再启动闭环",
  "checkpoint_outcomes": [
    {
      "checkpoint_id": "BL-01",
      "raw_result": "needs_plan",
      "status": "needs_plan",
      "source": "llm",
      "clinician_visible": true,
      "confidence": 0.76,
      "rationale": "...",
      "recommendation": "...",
      "selected_section_ids": ["daily_progress_note#5", "discharge_summary#1"],
      "selected_fact_paths": ["adverse_events", "followup_plan"],
      "missing_required_inputs": ["nursing_note"]
    }
  ],
  "llm_events": [
    {
      "task": "run_reasoning_units",
      "unit_id": "stroke0413_v13_bleed_rebalance_action",
      "model_name": "MiniMax-M2.5",
      "latency_ms": 9100,
      "prompt_chars": 15600,
      "response_chars": 2400
    }
  ],
  "duration_ms": 9500
}
```

后端实现：复用 `_execute_one_unit` 的核心逻辑，但不写入 state / DB / trace。纯计算，返回结果。

### 5.3 Web 交互设计

#### 入口位置

Chart Studio workbench（`ChartSkillWorkbenchV2.tsx`）的每个 action unit 卡片旁加一个"试跑"按钮。

#### 病例选择的数据来源

试跑需要一个 case_id。前端通过以下**已有 API** 获取可选病例列表，不需要新建接口：

```
GET /api/v1/reviews?skill_ids={skill_id}&page_size=10&sort=created_at:desc
```

这个接口已经存在（`review_service.list_reviews`），返回该 skill 最近的 review cases 列表。前端拿到后展示为下拉选择器：

```
最近病例：
  ▸ 脑卒中0447210_韩吉华 (2026-04-13 15:30)
  ▸ 脑卒中0488476_何金泉 (2026-04-12 22:00)
  ────────────────────────
  手动输入 case_id: [____________]
```

**权限**：只显示当前用户有权限的 cases（`list_reviews` 已有 RBAC 过滤）。

**前端实现**：在 Sheet 打开时调用一次 `listReviews({ skill_ids: [skillId], page_size: 10 })`，缓存结果。取最近 review rows 后，**按 `case_id` 去重**生成"最近病例"下拉项（显示 case_name + 时间，值为 case_id）。用户可以从列表选，也可以手动输入 case_id。

#### 交互流程

```
1. 作者在 Chart Studio 看到 skill 的 reasoning units 列表
2. 每个 action unit 旁有 [▶ 试跑] 按钮
3. 点击后弹出 Sheet：
   - 病例选择器（下拉：最近 10 条 review cases + 手动输入 case_id）
   - 当前 skill version 自动填入
   - 当前 unit 自动填入
4. 点击"执行"
5. 加载态（spinner + "正在执行..."）
6. 返回后展示：
   - CheckpointOutcomesPanel（复用 Phase A 的组件）
   - 额外显示 selected_section_ids / missing_required_inputs
   - LLM 调用延迟和 prompt 大小
7. 作者可以关闭面板，修改 unit 的 task_template / policy_notes，再次试跑
```

#### UI 位置

不开独立页面。在 workbench 现有的 unit 展示区域内，每个 unit 卡片右上角加按钮。试跑结果以 Sheet（侧边抽屉）展示，不离开 workbench 页面。

### 5.4 前后端契约

| 层 | 文件 | 改动 |
| --- | --- | --- |
| 后端 API | `chart_studio.py` | 新增 `POST /{skill_id}/dry-run-unit` 端点 |
| 后端 service | `run_reasoning_units.py` | 抽出 `execute_single_unit_standalone(...)` 公共函数 |
| 前端 API | `api.ts` | 新增 `chartStudioDryRunUnit(skillId, body)` 函数 |
| 前端类型 | `api.ts` | 新增 `DryRunUnitResult` 类型 |
| 前端组件 | `ChartSkillWorkbenchV2.tsx` | 每个 unit 卡片加 [▶ 试跑] 按钮 + Sheet |
| 前端组件 | `CheckpointOutcomesPanel.tsx`（Phase A 已建） | 复用 |

### 5.5 权限

- 只有 skill 的 owner 或 admin 能调用 dry-run
- 只能对自己有权限的 case 执行
- 不写入任何持久化数据

### 5.6 改动清单

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `chart_studio.py` | 新增 dry-run-unit 端点 | ~60 行 |
| `run_reasoning_units.py` | 抽出 `execute_single_unit_standalone` | ~40 行 |
| `api.ts` | 新增函数 + 类型 | ~25 行 |
| `ChartSkillWorkbenchV2.tsx` | 试跑按钮 + Sheet + 病例选择器 | ~120 行 |
| `scripts/dry_run_unit.py` | CLI 版本（保留，工程调试用） | ~80 行 |
| **总计** | | **~325 行** |

---

## 6. Phase B：Skill 版本快照与发布 Artifact

### 6.1 目标

每次 skill 发布时，把完整的 skill 版本内容生成一份 immutable 快照文件存到本地 storage，并在 DB 中记录 digest。后续 run 绑定到具体 digest，实现版本追溯、diff、回滚。

### 6.2 快照存储结构（source / compiled 分层）

```
storage/
└── skill-snapshots/
    └── {skill_id}/
        └── {version_id}/
            ├── manifest.json
            ├── source/
            │   ├── reasoning_schema.json
            │   ├── section_schema.json
            │   ├── facts_contract.json
            │   ├── report_template.json
            │   ├── authoring_meta.json
            │   ├── input_schema.json
            │   ├── output_schema.json
            │   ├── skill_config.json
            │   ├── clinical_intent.txt
            │   └── logic_notes.txt
            └── compiled/
                ├── runtime_bundle.json
                ├── compiled_dsl.json
                ├── authoring_bundle.json
                └── launch_contract.json
```

`source/` = authoring 源内容（医生/工程师编辑的）
`compiled/` = runtime 真正消费的编译产物（由 compiler 生成的）

### 6.3 manifest.json 结构

```json
{
  "snapshot_version": "1.0",
  "skill_id": "d84fdbc3-...",
  "skill_name": "卒中用药点评0413",
  "version_id": "90b263fc-...",
  "version_label": "v1.3.1",
  "published_at": "2026-04-13T16:52:09+08:00",
  "content_digest": "sha256:a3f2c1d4e5...",
  "runtime_adapter": "clinical_case",
  "domain_engine": "clinical",
  "pack_format": "native_json",
  "source_files": [
    {"name": "reasoning_schema.json", "size": 4200, "sha256": "..."},
    {"name": "section_schema.json", "size": 1800, "sha256": "..."},
    {"name": "clinical_intent.txt", "size": 180, "sha256": "..."}
  ],
  "compiled_files": [
    {"name": "runtime_bundle.json", "size": 6800, "sha256": "..."},
    {"name": "compiled_dsl.json", "size": 0, "sha256": "..."}
  ]
}
```

### 6.4 后端改动

#### 6.4.1 新增 skill_snapshot_service.py

```python
def create_version_snapshot(conn, skill_id: str, version_id: str) -> dict:
    """从 DB 导出 skill 版本完整内容，存为本地快照文件，返回 manifest。"""
    # 1. 读取 skill + skill_versions 行
    # 2. 把 JSON 列导出为 source/ 下的独立文件
    # 3. 把 compiled 产物导出为 compiled/ 下的独立文件
    # 4. 把 clinical_intent / logic_notes 导出为 .txt
    # 5. 计算 content_digest（所有文件内容的 sha256 联合 hash）
    # 6. 生成 manifest.json
    # 7. 写入 storage/skill-snapshots/{skill_id}/{version_id}/
    # 8. 更新 skill_versions.snapshot_digest 和 snapshot_path
    # 9. 返回 manifest

def get_version_snapshot(skill_id: str, version_id: str) -> dict | None:
    """读取已存在的快照 manifest。"""

def diff_version_snapshots(skill_id: str, version_a: str, version_b: str) -> dict:
    """对比两个版本快照的差异——包含结构级 diff。"""
    # 逐文件 diff
    # 对 reasoning_schema.json 做专门的结构 diff：
    #   - unit added / removed / changed
    #   - checkpoint added / changed
    #   - selector changed
    #   - policy_notes changed
    # 返回 { added_files, removed_files, changed_files, reasoning_schema_diff }

def export_version_snapshot_as_zip(skill_id: str, version_id: str) -> Path:
    """把快照目录打包为 .zip。"""
```

#### 6.4.2 reasoning_schema 结构级 diff

```python
def diff_reasoning_schemas(schema_a: dict, schema_b: dict) -> dict:
    """对比两个 reasoning_schema 的结构差异。"""
    units_a = {u["unit_id"]: u for u in (schema_a.get("reasoning_units") or [])}
    units_b = {u["unit_id"]: u for u in (schema_b.get("reasoning_units") or [])}
    
    added = [uid for uid in units_b if uid not in units_a]
    removed = [uid for uid in units_a if uid not in units_b]
    changed = []
    for uid in units_a:
        if uid in units_b:
            diffs = _diff_unit(units_a[uid], units_b[uid])
            if diffs:
                changed.append({"unit_id": uid, "changes": diffs})
    
    return {"units_added": added, "units_removed": removed, "units_changed": changed}

def _diff_unit(unit_a: dict, unit_b: dict) -> list[str]:
    """对比两个 unit 的具体变化。"""
    changes = []
    for key in ["task_template", "policy_notes", "unit_name", "unit_type"]:
        if unit_a.get(key) != unit_b.get(key):
            changes.append(f"{key} changed")
    
    cps_a = {cp.get("id"): cp for cp in (unit_a.get("checkpoints") or [])}
    cps_b = {cp.get("id"): cp for cp in (unit_b.get("checkpoints") or [])}
    for cpid in cps_b:
        if cpid not in cps_a:
            changes.append(f"checkpoint {cpid} added")
    for cpid in cps_a:
        if cpid not in cps_b:
            changes.append(f"checkpoint {cpid} removed")
        elif cps_a[cpid] != cps_b[cpid]:
            changes.append(f"checkpoint {cpid} changed")
    
    # selectors
    if unit_a.get("section_selectors") != unit_b.get("section_selectors"):
        changes.append("section_selectors changed")
    if unit_a.get("fact_selectors") != unit_b.get("fact_selectors"):
        changes.append("fact_selectors changed")
    
    return changes
```

#### 6.4.3 skill_versions 表新增列

```sql
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS snapshot_digest VARCHAR;
ALTER TABLE skill_versions ADD COLUMN IF NOT EXISTS snapshot_path TEXT;
```

不复用 `bundle_status`。

#### 6.4.4 修改 publish_version 流程

发布成功后自动调 `create_version_snapshot`：

```python
def publish_version(conn, skill_id, version_id, release_note):
    # ... 现有发布逻辑 ...
    
    # 发布成功后创建快照
    from app.services.skill_snapshot_service import create_version_snapshot
    try:
        manifest = create_version_snapshot(conn, skill_id, version_id)
    except Exception as exc:
        logger.warning("Snapshot creation failed for %s: %s", version_id, exc)
        # 第一周：warn 不阻塞
        # 链路稳定后改为：raise
```

#### 6.4.5 run 绑定 snapshot digest

在 `load_skill_version` 或 `finalize` 节点中，把 `snapshot_digest` 写入 `skill_snapshot_json`：

```python
state["skill_snapshot_json"] = json.dumps({
    "skill_id": skill_id,
    "version_id": version_id,
    "version_label": version_label,
    "snapshot_digest": version_row.get("snapshot_digest"),
})
```

#### 6.4.6 一次性 backfill 脚本

```python
# scripts/backfill_skill_snapshots.py
# 对所有已发布版本执行 create_version_snapshot
```

#### 6.4.7 API 端点

```
GET /api/v1/chart-studio/{skill_id}/snapshots              # 列出所有快照
GET /api/v1/chart-studio/{skill_id}/snapshots/{version_id}  # 查看快照详情
GET /api/v1/chart-studio/{skill_id}/snapshots/diff?a={v1}&b={v2}  # 结构级 diff
```

### 6.5 前端设计与契约

#### 6.5.1 页面归属

快照和 diff 功能挂在 **Chart Studio workbench** 现有的版本选择器区域，不开独立页面。

具体位置：`ChartSkillWorkbenchV2.tsx` 的版本选择器下方，展开为一个 "版本历史" 面板。

#### 6.5.2 交互流程

```
1. 作者在 Chart Studio workbench 点击 "版本历史" 展开面板
2. 面板显示该 skill 的所有已发布版本 + 快照摘要：

   v1.3.1 (当前发布) — sha256:a3f2c1... — 2026-04-13 16:52
   v1.3.0 — sha256:b7d4e2... — 2026-04-13 08:32
   v1.1.0 — sha256:c9d5f3... — 2026-04-12 22:00

3. 选择两个版本，点击 [对比]
4. diff 结果以 Sheet（侧边抽屉）展示：

   reasoning_schema:
     units_removed: stroke0413_v13_intensive_bridge_action
     units_changed: (none)
     units_added: (none)
   其他文件: 无变化

5. 对 reasoning_schema 的变化，展示结构级 diff（unit/checkpoint/selector 级别）
6. 对其他文件（section_schema / facts_contract 等），展示 "changed / unchanged" 摘要
```

#### 6.5.3 前后端契约

**后端 API 响应类型**：

```typescript
// GET /chart-studio/{skill_id}/snapshots
type SnapshotListItem = {
  version_id: string;
  version_label: string;
  published_at: string;
  content_digest: string;
  runtime_adapter: string;
  source_file_count: number;
  compiled_file_count: number;
};

// GET /chart-studio/{skill_id}/snapshots/{version_id}
// 后端根据角色裁剪响应：owner/admin 返回 full，其他角色返回 summary_only
type SnapshotDetail = {
  access_level: "full" | "summary_only";
  manifest: {
    snapshot_version: string;
    content_digest: string;
    source_files: Array<{ name: string; size: number; sha256: string }>;
    compiled_files: Array<{ name: string; size: number; sha256: string }>;
  };
  source: Record<string, unknown> | null;   // owner/admin: 各 source/ 文件内容; 其他: null
  compiled: Record<string, unknown> | null; // owner/admin: 各 compiled/ 文件内容; 其他: null
};

// GET /chart-studio/{skill_id}/snapshots/diff?a={v1}&b={v2}
type SnapshotDiff = {
  added_files: string[];
  removed_files: string[];
  changed_files: Array<{ name: string; diff_summary: string }>;
  reasoning_schema_diff: {
    units_added: string[];
    units_removed: string[];
    units_changed: Array<{
      unit_id: string;
      changes: string[];  // e.g. "task_template changed", "checkpoint AT-02 added"
    }>;
  } | null;
};
```

**前端 api.ts 新增**：

```typescript
function chartStudioListSnapshots(skillId: string): Promise<SnapshotListItem[]>
function chartStudioGetSnapshot(skillId: string, versionId: string): Promise<SnapshotDetail>
function chartStudioDiffSnapshots(skillId: string, versionA: string, versionB: string): Promise<SnapshotDiff>
```

**前端组件**：

| 组件 | 位置 | 说明 |
| --- | --- | --- |
| `VersionHistoryPanel` | `ChartSkillWorkbenchV2.tsx` 内（版本选择器下方） | 列出快照 + 选择对比 |
| `SnapshotDiffSheet` | Sheet 侧边抽屉 | 展示结构级 diff |

#### 6.5.4 权限（后端裁剪，不靠前端隐藏）

- **owner / admin**：`GET /snapshots/{version_id}` 返回 `access_level=full`，含 source + compiled 全量内容
- **其他角色（member / reviewer）**：返回 `access_level=summary_only`，`source=null`，`compiled=null`，只有 manifest 摘要
- **裁剪在后端做**，不是"API 吐全量、前端不展示"。后端在序列化响应时根据角色决定是否填充 source/compiled
- diff 端点对非 owner 只返回 `reasoning_schema_diff`（结构变化），不返回文件内容级 diff
- **前端 `access_level=summary_only` 时的展示规则**：SnapshotDiffSheet 只展示 digest / file list / reasoning_schema_diff，不渲染"查看内容"入口。VersionHistoryPanel 中 detail 按钮对 summary_only 项显示为灰色 disabled

### 6.6 改动清单

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `skill_snapshot_service.py` | 新建：create / get / diff（含 reasoning_schema 结构 diff） / export | ~280 行 |
| `skill_service.py` | publish 后调 create_snapshot | ~15 行 |
| `database_pg.py` | 加 2 列 migration | ~5 行 |
| `chart_studio.py` | 3 个新端点 | ~80 行 |
| `backfill_skill_snapshots.py` | 一次性脚本 | ~50 行 |
| `api.ts` | 3 个新函数 + 3 个类型 | ~60 行 |
| `VersionHistoryPanel.tsx` | 新建：快照列表 + 对比选择 | ~120 行 |
| `SnapshotDiffSheet.tsx` | 新建：结构级 diff 展示 | ~100 行 |
| `ChartSkillWorkbenchV2.tsx` | 接入 VersionHistoryPanel | ~15 行 |
| **总计** | | **~725 行** |

### 6.7 验证标准

- [ ] v1.3.1 发布后，`storage/skill-snapshots/{skill_id}/{version_id}/` 目录存在且 source/ 和 compiled/ 分层正确
- [ ] manifest.json 的 content_digest 与文件内容一致
- [ ] diff v1.3.0 → v1.3.1 能看到"units_removed: stroke0413_v13_intensive_bridge_action"
- [ ] review_run 的 skill_snapshot_json 能追溯到具体 digest
- [ ] 快照创建失败不阻塞 publish（第一周）
- [ ] backfill 脚本能对所有已发布版本生成快照

---

## 7. Phase D：Perturbation Regression Pack（双层）

### 7.1 目标

形成最小回归网，每次改 skill 后 replay 所有变体，确保没有回归。分两层：D1 测推理层，D2 测抽取层。

### 7.2 存储结构

```
storage/
└── regression-packs/
    └── {skill_id}/
        ├── pack.json
        ├── reasoning/                    # D1: 推理层回归
        │   ├── base/
        │   │   ├── patient_facts.json
        │   │   ├── clinical_facts.json
        │   │   ├── document_sections.json
        │   │   └── expected.json
        │   ├── variant_01_no_bleed/
        │   │   ├── patient_facts.json
        │   │   ├── clinical_facts.json
        │   │   └── expected.json
        │   ├── variant_02_complete_plan/
        │   │   └── ...
        │   ├── variant_03_active_bleed_continued/
        │   │   └── ...
        │   └── variant_04_no_discharge_summary/
        │       └── ...
        └── extraction/                   # D2: 抽取层回归
            ├── variant_01_exclude_hemorrhage/
            │   ├── input_text.txt
            │   └── expected.json
            ├── variant_02_positive_hemorrhage/
            │   └── ...
            ├── variant_03_ambiguous_tia/
            │   └── ...
            └── variant_04_exclude_variant_wording/
                └── ...
```

### 7.3 D1 Reasoning Regression

基于韩吉华病例的 patient_facts + clinical_facts 做变体。直接喂给 `load_skill_version → run_reasoning_units`，跳过 parse_pdf 和 extract。

#### 变体设计

| 变体 | 改了什么 | 期望 AT-01 | 期望 BL-01 | 期望 LP-01 |
| --- | --- | --- | --- | --- |
| base | 原始 | pass/needs_plan | needs_plan | needs_plan |
| no_bleed | 删除 GI bleed 相关 facts + adverse_events | pass/needs_plan | **na** | needs_plan |
| complete_plan | 加上明确恢复时间窗、稳定标准、责任门诊 | pass | **pass** | pass |
| active_bleed_continued | 出血后仍持续高危叠加抗栓 | pass/needs_plan | **issue** | needs_plan |
| no_discharge_summary | 删掉 discharge_plan_summary + followup_plan | pass | **skipped/insufficient** | insufficient |

#### expected.json 结构

```json
{
  "expectations": [
    {
      "unit_id": "stroke0413_v13_bleed_rebalance_action",
      "checkpoint_id": "BL-01",
      "expected_status": "na",
      "tolerance": ["na", "skipped"],
      "must_not_be": ["issue", "needs_plan", "pass"]
    }
  ],
  "fact_level_checks": []
}
```

`tolerance`：允许的结果范围（LLM 有波动）。`must_not_be`：硬约束，出现就算回归失败。

### 7.4 D2 Extraction Micro-Pack

基于诊断文本片段测 `extract_clinical_facts_v1` 的关键分类逻辑。

#### 变体设计

| 变体 | 输入文本 | 期望 stroke_type |
| --- | --- | --- |
| exclude_hemorrhage | "初步诊断：1.颈内动脉狭窄脑梗死。鉴别诊断中可排除脑出血" | ischemic |
| positive_hemorrhage | "诊断：1.脑出血（基底节区）" | hemorrhagic |
| ambiguous_tia | "诊断：短暂性脑缺血发作待排" | tia |
| exclude_variant_wording | "入院诊断：脑梗死。已除外出血性脑卒中" | ischemic |

#### expected.json 结构

```json
{
  "fact_level_checks": [
    {
      "path": "clinical_typing.stroke_type",
      "expected": "ischemic",
      "must_not_be": ["hemorrhagic"]
    }
  ]
}
```

### 7.5 Replay 脚本

```python
# scripts/replay_regression_pack.py

def replay_reasoning_variant(conn, skill_id, version_id, variant_dir):
    """
    1. 加载 variant 的 patient_facts + clinical_facts + document_sections
    2. 调 load_skill_version 解析 skill 元数据
    3. 调 run_reasoning_units（只执行 action units）
    4. 收集 checkpoint_outcomes（用 Phase A 的 emit_outcome）
    5. 和 expected.json 对比
    6. 返回 { variant, match, expected, actual, diff }
    """

def replay_extraction_variant(variant_dir):
    """
    1. 加载 input_text.txt
    2. 构造最小 patient_facts（只含 diagnoses）
    3. 调 extract_clinical_facts_v1 的分类函数
    4. 和 expected.json 对比
    5. 返回 { variant, match, expected, actual }
    """

def replay_full_pack(conn, skill_id, version_id, pack_dir):
    """对所有 variants 执行 replay，生成 scorecard。"""
    # D1: reasoning
    reasoning_results = [replay_reasoning_variant(conn, ..., v) for v in reasoning_variants]
    # D2: extraction
    extraction_results = [replay_extraction_variant(v) for v in extraction_variants]
    
    # 输出 scorecard
    total = len(reasoning_results) + len(extraction_results)
    passed = sum(1 for r in reasoning_results + extraction_results if r["match"])
    print(f"Regression: {passed}/{total} passed")
    for r in reasoning_results + extraction_results:
        status = "✅" if r["match"] else "❌"
        print(f"  {status} {r['variant']}: expected={r['expected']} actual={r['actual']}")
```

### 7.5b D3：review_service 端到端 Smoke

#### 目标

抓住 node-level dry-run 和 facts-level replay 都测不到的问题——例如 review_service 的用户上下文传播、KB 可见域、trace 持久化。我们刚修掉的"KB 绑定存在但命中为 0"就是这类 bug。

#### 设计

不是测 reasoning 逻辑，而是测"从 `create_review_async` 到 `finalize` 整条链路跑通"：

```python
# scripts/review_service_smoke.py 或 tests/unit/test_review_e2e_smoke.py

def test_review_e2e_smoke():
    """
    1. 用韩吉华病例创建一条 review（通过 create_review_async 或等价接口）
    2. 等待 run 完成（poll status 或同步等待）
    3. 验证：
       - run.status == "success"
       - run.trace_json 非空且包含 unit_outcomes
       - run.trace_json.llm_events 包含 run_reasoning_units 事件
       - run.aggregated_findings_json 非空
       - findings 表有对应记录
       - audit_runs 表有对应记录且 retrieval_trace_json 或 trace_json 非空
       - KB 检索有命中（evidence_links 表有记录，或 warning 不含 "skill_kb_hits=0"）
    4. 不验证 finding 的具体内容（那是 D1 的事）
    """
```

关键：这条 smoke **穿过 review_service.py**，不绕过它。它测的是管道集成，不是推理逻辑。

#### 改动清单

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `scripts/review_service_smoke.py` 或 `tests/unit/test_review_e2e_smoke.py` | 新建 | ~120 行 |

### 7.6 改动清单（D 总计）

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `scripts/replay_regression_pack.py` | 新建脚本（D1 + D2） | ~250 行 |
| D1 reasoning variants（4-5 个 facts JSON + expected） | 手工构造 | ~300 行 JSON |
| D2 extraction variants（3-4 个 text + expected） | 手工构造 | ~100 行 |
| D3 review_service e2e smoke | 新建 | ~120 行 |
| **总计** | | **~770 行** |

### 7.7 验证标准

- [ ] base variant 在当前 v1.3.1 上 replay 结果与 154b20a5 run 一致
- [ ] variant_01 (no bleed) 的 BL-01 返回 na
- [ ] variant_03 (active bleed + continued) 的 BL-01 返回 issue
- [ ] D2 variant_01 (exclude hemorrhage) 的 stroke_type = ischemic
- [ ] D2 variant_02 (positive hemorrhage) 的 stroke_type = hemorrhagic
- [ ] D3 review_service smoke：run.status=success + trace_json 有 unit_outcomes + KB 有命中
- [ ] 全量 replay 耗时 < 5 分钟（不含 D3，D3 单独跑约 3 分钟）

### 7.8 D 的验收条件（示范 skill hardened 门槛）

**D1 reasoning pack 不能只有韩吉华一份病例的变体。** 验收条件：

1. D1 reasoning pack 至少覆盖 **2 份不同卒中病例**（韩吉华 + 第 2 份）
2. D2 extraction micro-pack 至少覆盖 4 种诊断措辞变体
3. D3 review_service smoke 全通过
4. 全量 scorecard pass rate ≥ 90%（允许 LLM 波动导致的 tolerance 内偏差）

如果第 2 份病例到位晚于 D1 开发完成：D1 先用韩吉华变体交付，但**不标记为"示范 skill hardened"**。示范 skill hardened 标记要等第 2 份病例的 D1 回归也通过后才能打。

**获取第 2 份病例应和 Phase D 并行启动，不能等 A-D 全做完。**

---

## 8. Phase C：Conservative Precondition

### 8.1 目标

对明显不适用的 unit，在 LLM 调用前判 na/skipped，节省 token 和时间。采用**保守短路**策略。

### 8.2 设计

在 reasoning_schema 的 unit 定义中新增可选 `preconditions` 字段：

```json
{
  "unit_id": "stroke0413_v13_bleed_rebalance_action",
  "preconditions": [
    {
      "type": "fact_flag",
      "path": "clinical_facts.clinical_typing.acute_flags",
      "contains": "possible_gi_bleeding",
      "confidence": "high",
      "on_high_confidence_fail": "na",
      "on_low_confidence_fail": "skipped",
      "reason_code": "no_material_bleeding_signal"
    }
  ]
}
```

### 8.3 保守短路规则

| 情况 | 动作 | 说明 |
| --- | --- | --- |
| precondition 高置信不满足（fact flag 明确不存在 + extraction 无 warning） | `status=na, source=precondition` | 确定不适用 |
| precondition 低置信不满足（flag 缺失但 extraction 有 coverage warning 或 missing_facts） | `status=skipped, source=precondition, reason_code=precondition_not_confident` | 可能是 extractor 漏了，不能直接 na |
| precondition 满足 | 继续正常 LLM 调用 | — |

保守原则：**宁可多跑一次 LLM，也不要把 extractor 的漏检静默吞掉**。

### 8.4 执行逻辑

在 `_execute_one_unit` 最开头：

```python
preconditions = unit.get("preconditions") or []
for pc in preconditions:
    met, confidence_level = _check_precondition(pc, patient_facts, clinical_facts, state)
    if not met:
        skip_status = pc.get(f"on_{confidence_level}_confidence_fail", "skipped")
        reason_code = pc.get("reason_code", "precondition_not_met")
        outcomes = [emit_outcome(
            unit=unit, checkpoint=cp,
            raw_result="not_applicable" if skip_status == "na" else "signal_absent",
            status=skip_status,
            source="precondition",
            rationale=f"Precondition '{pc.get('path')}' not met ({confidence_level} confidence)",
        ) for cp in (unit.get("checkpoints") or [])]
        return [], None, outcomes, []
```

### 8.5 改动清单

| 文件 | 改动类型 | 预计行数 |
| --- | --- | --- |
| `run_reasoning_units.py` | `_check_precondition` + 前置检查 + 置信度判定 | ~50 行 |
| reasoning_schema JSON | 给需要的 unit 加 preconditions | ~15 行 |
| **总计** | | **~65 行** |

---

## 9. 实施顺序与时间估算

```
A0: 定义 outcome schema + emit_outcome builder          → 0.5 天
     含 clinician_visible 隔离规则
 ↓
A:  接 observation layer + instrumented LLM events       → 2 天
     含 section_ids / fact_paths / missing_inputs / outcome_summary
     前端同时接 reviewer 详情页 + skill run 页
 ↓
A.5: unit dry-run CLI endpoint                           → 0.5 天
 ↓
B:  skill snapshot + digest + semantic diff              → 3.5-4 天
     含 source/compiled 分层、reasoning_schema 结构 diff
     第一周 warn-only，后续阻塞 publish
 ↓
D:  regression pack 三层                                   → 3-3.5 天
     D1: reasoning regression (facts-level 变体, ≥2 份不同病例)
     D2: extraction micro-pack (text-level 变体)
     D3: review_service 端到端 smoke
     并行：获取第 2 份卒中病例
 ↓
C:  conservative precondition                            → 0.5 天
     高置信 → na，低置信 → skipped
```

### 依赖关系

- A0 → A → A.5（严格串行）
- B 不依赖 A，但最好 A 做完后再做 B（有 outcome 数据后 snapshot 验证更有意义）
- D 依赖 A（需要 outcome 做对比）+ 依赖 B（需要 snapshot 绑定版本）
- C 依赖 A（需要 outcome 验证 skip 行为）

### 时间估算

| Phase | 后端 | 前端 | 数据 | 总计 |
| --- | --- | --- | --- | --- |
| A0 | 0.5 天 | — | — | 0.5 天 |
| A | 1 天 | 1 天（reviewer页 + run页） | — | 2 天 |
| A.5 | 0.5 天 | 1 天（试跑按钮 + Sheet + 病例选择） | — | 1.5 天 |
| B | 2 天 | 1.5 天（VersionHistoryPanel + DiffSheet + api.ts） | 0.5 天（backfill） | 4 天 |
| D | 1.5 天（含 D3 smoke） | — | 1.5 天（构造 variants） | 3 天 |
| C | 0.5 天 | — | — | 0.5 天 |
| **总计** | | | | **11.5 天** |

---

## 9.5 前后端契约总览

为避免"后端做完再回头对前端字段"的返工，以下列出 A-D 涉及的所有前后端契约变更。

### 9.5.1 需要扩展的 api.ts 类型

| 类型 | 新增字段 / 新类型 | 来源 Phase |
| --- | --- | --- |
| `ReviewDetail` | `trace?.unit_outcomes: CheckpointOutcome[]` | A |
| `ReviewDetail` | `trace?.outcome_summary: OutcomeSummary` | A |
| `ReviewDetail` | `trace?.llm_events[].unit_id / template_hash / ...` | A |

> **后端响应落点**：以上 `ReviewDetail` 字段由 `review_service.get_review_detail()` 返回，经 `reviews API` 的 `/api/v1/reviews/{run_id}` 端点暴露。trace_json 的解析由 `parse_review_run_trace_view()` 处理。前端 `api.ts` 的 `getReviewDetail()` 消费此响应。
| 新类型 `CheckpointOutcome` | 见 § 3.2 的完整 schema | A0 |
| 新类型 `OutcomeSummary` | `{ total_units, total_checkpoints, pass, na, ... }` | A0 |
| 新类型 `DryRunUnitResult` | 见 § 5.2 response 结构 | A.5 |
| 新函数 `chartStudioDryRunUnit` | `POST /{skill_id}/dry-run-unit` | A.5 |
| 新类型 `SnapshotListItem` / `SnapshotDetail` / `SnapshotDiff` | 见 § 6.5.3 | B |
| 新函数 `chartStudioListSnapshots` / `GetSnapshot` / `DiffSnapshots` | 见 § 6.5.3 | B |

### 9.5.2 需要修改的前端页面

| 页面 | 改动 | 来源 Phase |
| --- | --- | --- |
| `reviews/[runId]/page.tsx`（**主战场**） | 接入 `CheckpointOutcomesPanel` | A |
| `UnifiedSkillRunPage.tsx` | 接入 `CheckpointOutcomesPanel` | A |
| `ChartSkillWorkbenchV2.tsx` | 每个 unit 加 [▶ 试跑] + Sheet | A.5 |
| `ChartSkillWorkbenchV2.tsx` | 版本选择器下方接入 `VersionHistoryPanel` | B |

### 9.5.3 新建的前端组件

| 组件 | 用途 | 来源 Phase |
| --- | --- | --- |
| `CheckpointOutcomesPanel.tsx` | 展示 per-unit/checkpoint outcome（含 pass/na） | A |
| `VersionHistoryPanel.tsx` | 快照列表 + 对比选择 | B |
| `SnapshotDiffSheet.tsx` | 结构级 diff 侧边抽屉 | B |

---

## 9.6 trace_json 体积控制策略

### 问题

unit_outcomes + llm_events + rationale + selected inputs 全塞进 `review_runs.trace_json` 后，单行 JSON 可能膨胀。当前 2 个 action unit 约 3-5KB，但如果 skill 有 6+ units 且每个有 3 个 checkpoint，trace 可能超过 30KB。

### 控制规则

| 字段 | 截断规则 |
| --- | --- |
| `rationale` | 最多 500 字符（emit_outcome 里已限制） |
| `recommendation` | 最多 300 字符（emit_outcome 里已限制） |
| `checkpoint_text` | 最多 200 字符（emit_outcome 里已限制） |
| `selected_section_ids` | 最多 20 条（超过截断 + 加 `_truncated: true`） |
| `selected_fact_paths` | 最多 30 条 |
| `kb_query_hints` | 最多 5 条 |
| `llm_events` | 每个 event 不存 prompt/response 原文（只存 hash + chars） |

### 前端懒加载

- `outcome_summary` 直接展示（体积固定，~200 bytes）
- `unit_outcomes` 列表默认折叠，点击 unit 才展开 rationale / selected_inputs
### 大 trace 的处理策略

**A-D 本轮做法**：整包返回 trace_json，前端 outcome_summary 直接展示、unit_outcomes 默认折叠。以当前 skill 规模（6 units / 3 action checkpoints），trace 预计 5-15KB，不需要拆接口。

**后续优化（不在本轮）**：如果未来 skill 扩展到 10+ units 导致 trace > 50KB，再考虑拆 review detail 子接口（如 `GET /reviews/{runId}/trace/unit-outcomes`）。**本轮不设计这个接口，避免过度工程化。**

---

## 10. Phase E：Clinical Blueprint Compiler（A-D 之后的下一阶段）

> **Phase E 不在 A-D 这一轮执行。** 它依赖 A-D 的全部产出（observation layer / skill snapshot / regression pack / precondition），是 A-D 做完后的自然延伸。写在这里是为了让整体路线图完整，以及确保 A-D 的设计不会意外阻塞 E。

### 10.1 目标

让医生能用结构化的"临床蓝图"描述评审逻辑，系统自动编译成当前平台可消费的 `reasoning_schema.reasoning_units` 格式。

**产品形态**：医生写临床蓝图 → 系统自动生成 skill 草案 → 预览/试跑/回归 → 医生确认发布。

**不追求**：医生写自由文本 → LLM 一步生成最终 JSON → 不经 review 直接发布。

### 10.2 为什么 A-D 是 Phase E 的前提

| A-D 产出 | Phase E 怎么用 |
| --- | --- |
| A: checkpoint outcome 可见 | 自动生成的检查项"判了什么"能被医生直接 review |
| A.5: unit dry-run | 编译出来的 unit 可以单独试跑，不用整条 pipeline |
| B: skill snapshot + diff | 自动生成的 skill 有版本快照，可以和手写版本 diff 对比 |
| D: regression pack | 自动生成的 skill 能放进 regression pack 回放验证 |
| C: precondition | Blueprint 的 `applies_when` 能直接编译成 precondition |

### 10.3 Blueprint Schema 设计

医生不写 JSON，写结构化的临床蓝图（YAML 或表单）：

```yaml
# 卒中住院药学点评 — 临床蓝图
blueprint_version: "1.0"
review_goal: 卒中住院药学点评
applies_to:
  病种: 缺血性卒中住院病例
  排除: 出血性卒中、TIA 门诊

clinical_lines:
  - name: 住院期抗栓主线与过渡
    judge: 抗栓主线是否与病因和病程阶段匹配，并完成合理过渡
    pass_when:
      - 无明确心源性证据，以抗血小板为主通常合理
      - 大血管闭塞/症状波动时，短期强化后过渡到口服可接受
    needs_plan_when:
      - 方向基本对，但转折节点写得过于模糊
    issue_when:
      - 主线明显与病因不匹配
      - 强化抗栓长期叠加且无理由
    ignore:
      - 不因未写 CHA2DS2-VASc 直接判错
      - 不因房颤筛查资料未写清就给 insufficient
    需要看的病历部分:
      必看: [医嘱单, 病程记录, 用药调整记录]
      参考: [卒中评估, 影像报告, 会诊记录]
    需要看的结构化事实:
      必看: [用药清单, 用药时间线, 用药变更记录, 卒中分型]
      参考: [房颤状态, 诊断列表, 手术/操作记录]

  - name: 出血后恢复与二级预防闭环
    applies_when:
      - 出现真实消化道出血或其他实质性出血
    judge: 是否形成停药-保护-恢复抗栓闭环，并明确责任门诊、监测和时间窗
    pass_when:
      - 及时停高风险抗栓 + PPI保护 + 明确了恢复时间窗/门槛/责任门诊
    needs_plan_when:
      - 恢复方向已写，但时间窗或稳定门槛不具体
    issue_when:
      - 真实出血后仍持续高危叠加抗栓
      - 完全没有保护与恢复思路
    ignore:
      - 活动性出血阶段暂未带抗栓出院不等于 issue
    需要看的病历部分:
      必看: [病程记录, 用药调整记录, 医嘱单, 出院小结, 护理记录]
      参考: [不良事件记录, 会诊记录, 检验报告]
    需要看的结构化事实:
      必看: [不良事件, 用药时间线, 随访计划, 出院计划, 出院带药, 用药清单]
      参考: [消化道出血事件, 卒中分型]

  - name: 调脂与出院二级预防闭环
    judge: 调脂主线及出院后二级预防闭环是否已建立
    pass_when:
      - 调脂主线站住 + 出院后用药/监测/门诊安排基本完整
    needs_plan_when:
      - 方向对，但复查时间/强化条件/门诊责任不够具体
    issue_when:
      - 缺血性卒中二级预防明显不足，无合理解释
    ignore:
      - 活动性出血阶段暂时不完整的出院带药不机械判 issue
    需要看的病历部分:
      必看: [医嘱单, 出院小结, 病程记录]
      参考: [检验报告]
    需要看的结构化事实:
      必看: [用药清单, 出院带药, 随访计划]
      参考: [检验结果, 卒中分型]
```

#### Blueprint 与 JSON 的关键区别

| 维度 | Blueprint（医生写） | reasoning_schema JSON（系统消费） |
| --- | --- | --- |
| 语言 | 中文临床术语 | 系统内部 semantic_role / fact_path |
| section 引用 | "医嘱单""病程记录" | `orders`, `daily_progress_note` |
| fact 引用 | "用药清单""用药时间线" | `medications`, `medication_timeline` |
| 判断规则 | pass_when / needs_plan_when / issue_when | policy_notes 自然语言段落 |
| 适用条件 | applies_when 中文描述 | preconditions JSON |
| checkpoint | 隐含在 judge 里 | 显式 checkpoint array |

### 10.4 编译三步骤

#### Step 1：Blueprint → IR（中间表示）

把医生的中文描述解析成标准槽位：

```python
@dataclass
class BlueprintIR:
    review_goal: str
    applies_to: AppliesTo         # 病种 + 排除条件
    clinical_lines: list[ClinicalLineIR]

@dataclass
class ClinicalLineIR:
    name: str                     # 主线名称
    judge: str                    # 评审目标
    applies_when: list[str]       # unit 级适用条件（仅部分 line 有）
    pass_when: list[str]
    needs_plan_when: list[str]
    issue_when: list[str]
    ignore: list[str]
    sections_required: list[str]  # 中文 section 名
    sections_optional: list[str]
    facts_required: list[str]     # 中文 fact 名
    facts_optional: list[str]
```

这一步是纯解析，不涉及映射。

#### Step 2：IR → reasoning_schema（确定性编译）

映射关系固定为代码层规则，不走 LLM：

**中文 → semantic_role 映射表**（可扩展）：

```python
SECTION_NAME_MAP = {
    "医嘱单": "orders",
    "病程记录": "daily_progress_note",
    "用药调整记录": "medication_adjustment",
    "出院小结": "discharge_summary",
    "护理记录": "nursing_note",
    "卒中评估": "stroke_assessment",
    "影像报告": "imaging_report",
    "会诊记录": "consultation_note",
    "不良事件记录": "adverse_event_summary",
    "检验报告": "lab_report",
}

FACT_NAME_MAP = {
    "用药清单": "patient_facts.medications",
    "用药时间线": "patient_facts.medication_timeline",
    "用药变更记录": "patient_facts.medication_changes",
    "卒中分型": "clinical_facts.clinical_typing.stroke_type",
    "房颤状态": "clinical_facts.clinical_typing.af_present",
    "诊断列表": "patient_facts.diagnoses",
    "手术/操作记录": "patient_facts.procedures",
    "不良事件": "patient_facts.adverse_events",
    "检验结果": "patient_facts.lab_results",
    "随访计划": "patient_facts.followup_plan",
    "出院计划": "patient_facts.discharge_plan_summary",
    "出院带药": "patient_facts.discharge_medications",
    "消化道出血事件": "clinical_facts.clinical_typing.acute_flags",
}
```

**编译规则**：

| Blueprint 槽位 | 编译为 reasoning_schema 的 |
| --- | --- |
| `clinical_line` | 1 个 `reasoning_unit`（unit_type=review） |
| `clinical_line.name` | `unit_name` |
| `clinical_line.judge` | 生成 1 个 checkpoint，`check` = judge 文本 |
| `clinical_line.pass_when` + `needs_plan_when` + `issue_when` + `ignore` | 合并成 `policy_notes` |
| `clinical_line.judge` + policy_notes | 合并成 `task_template` |
| `clinical_line.applies_when` | 编译成 `preconditions`（Phase C 格式） |
| `clinical_line.需要看的病历部分.必看` | `section_selectors` (required=true) |
| `clinical_line.需要看的病历部分.参考` | `section_selectors` (required=false) |
| `clinical_line.需要看的结构化事实.必看` | `fact_selectors` (required=true) |
| `clinical_line.需要看的结构化事实.参考` | `fact_selectors` (required=false) |
| 每条 clinical_line 默认 1 个 checkpoint | 只有明确存在两个独立判点时才拆 2 个 |

**task_template 生成模板**：

```python
def compile_task_template(line: ClinicalLineIR) -> str:
    return (
        f"请只判断一个问题：{line.judge}\n"
        f"若整体{_join_pass_conditions(line.pass_when)}，判 [pass]；"
        f"若{_join_needs_plan_conditions(line.needs_plan_when)}，判 [needs_plan]；"
        f"若{_join_issue_conditions(line.issue_when)}，判 [issue]；"
        f"只有在连方向都无法判断时才判 [insufficient]。"
    )
```

**policy_notes 生成模板**：

```python
def compile_policy_notes(line: ClinicalLineIR) -> str:
    parts = []
    if line.ignore:
        for item in line.ignore:
            parts.append(item)
    if line.pass_when:
        parts.append(f"临床优先规则：{'; '.join(line.pass_when)}")
    return "\n".join(parts)
```

#### Step 3：Preview / Dry-Run / Regression Gate

编译结果不直接发布，而是进入验证流程：

1. **Preview**：展示编译出来的 reasoning_units，医生能看到每个 unit 的 checkpoints / selectors / preconditions
2. **Dry-Run**：用 Phase A.5 的 unit dry-run，对已有病例单独跑每个 unit，看 checkpoint outcome
3. **Regression**：用 Phase D 的 regression pack，验证编译出来的 skill 在所有变体上的表现
4. **医生确认**：三步都通过后，医生点击发布

### 10.5 applies_to 的两层编译

| Blueprint 层级 | 编译目标 | 说明 |
| --- | --- | --- |
| skill 级 `applies_to.病种` | `facts_contract.required_fields` | 如 `clinical_typing.stroke_type == ischemic` |
| unit 级 `applies_when` | `reasoning_unit.preconditions` | 如 `acute_flags contains possible_gi_bleeding` |

skill 级条件决定"这个 skill 能不能跑"，unit 级条件决定"这个 unit 需不需要跑"。

### 10.6 改动清单（预估）

| 组件 | 工作量 |
| --- | --- |
| Blueprint Schema 定义（YAML spec + 中文→semantic_role 映射表） | 1 天 |
| Blueprint → IR parser | 1 天 |
| IR → reasoning_schema compiler（含 task_template / policy_notes 模板） | 1.5 天 |
| Preview UI（显示编译出来的 units / checkpoints / selectors） | 1.5 天 |
| 接入 unit dry-run（Phase A.5 已有） | 0.5 天 |
| 接入 regression pack（Phase D 已有） | 0.5 天 |
| **总计** | **6 天** |

### 10.7 Phase E 的前置条件

| 条件 | 来源 | 状态 |
| --- | --- | --- |
| checkpoint outcome 可见 | Phase A | A-D 中完成 |
| unit dry-run endpoint | Phase A.5 | A-D 中完成 |
| skill snapshot + diff | Phase B | A-D 中完成 |
| regression pack 可 replay | Phase D | A-D 中完成 |
| precondition 机制可用 | Phase C | A-D 中完成 |
| 至少 2-3 个不同病例的实践反馈 | 真实 skill 调优 | **A-D 做完后需补** |

最后一条是最关键的：在 A-D 做完后，应该先用 A-D 的成果跑几轮真实 skill 调优（不同病例），积累"什么样的 blueprint 编译出来的 unit 是好用的"这个经验，再开始做 E。否则 E 的映射表和模板会缺少实践校准。

### 10.8 Phase E 的边界

**能实现的版本**：
- 医生写结构化"临床蓝图"（YAML 或表单）
- 系统用确定性规则编译成 reasoning_units 草案
- 系统展示编译结果（checkpoints / selectors / preconditions）
- 用 unit dry-run + regression pack 验证
- 医生确认后发布

**不追求的版本**：
- 医生写自由文本，LLM 一步生成
- 不经 review 直接发布
- 全自动 selector 推荐

**不追求的原因**：当前最容易被自动生成搞坏的不是 checkpoint 文字，而是 selector 和判定边界——哪些 sections 是 required、哪些 facts 必须命中、哪些情况该 na 而不是 skipped。这些恰好是当前手写 unit 里最有价值的部分，需要确定性规则而非 LLM 自由发挥。

---

## 11. 明确不在 A-D 这轮做的事

| 不做 | 原因 |
| --- | --- |
| 换模型 | 当前 MiniMax-M2.5 在 v1.3.1 上产出了 2 条合理 finding，模型不是瓶颈 |
| 推翻 LangGraph | 底座能跑通，per-unit 可观测性是数据问题不是框架问题 |
| 新建独立表 review_observation | 先用 trace_json 内嵌验证数据模型，后续再考虑拆表 |
| Phase E Blueprint Compiler | 依赖 A-D 全部完成 + 多病例实践反馈后才开始 |
| 做 evidence-native 收回平台特权 | 中期目标，不在本轮 |
| 重构前端 | 只加一个折叠面板和一个版本 diff viewer |
| 多 agent | 当前 6 个 unit（3 summary + 3 action）不需要 agent 编排 |
| 调 confidence 分数 | 先把 observation 补上，才能有数据基础去调 |

---

## 12. 全路线图总览

```
Phase A0 (0.5天)  → Phase A (2天) → Phase A.5 (1.5天, 含 Web)
                                          ↓
Phase B (4天, 含 Web)  ←──────────────────┘
     ↓                                         ┌── 并行：获取第 2 份卒中病例
Phase D (3天)  ←───────────────────────────────┘
     D1: reasoning regression (≥2 病例)
     D2: extraction micro-pack
     D3: review_service e2e smoke
     ↓
Phase C (0.5天)
     ↓
[Gap: 用 A-D 成果 + 第 2 份病例做真实 skill 调优]
     ↓
Phase E (6天)    ← 依赖 A-D 全部产出 + 多病例实践反馈
```

| Phase | 内容 | 时间 | 累计 |
| --- | --- | --- | --- |
| A0 | outcome schema + emit_outcome builder + clinician_visible 隔离 | 0.5 天 | 0.5 天 |
| A | observation layer + instrumented LLM events + **reviewer 详情页 + run 页** | 2 天 | 2.5 天 |
| A.5 | unit dry-run **API + Web**（试跑按钮 + Sheet + 病例选择） | 1.5 天 | 4 天 |
| B | skill snapshot + digest + semantic diff + **VersionHistoryPanel + DiffSheet** | 4 天 | 8 天 |
| D | regression pack 三层（D1 + D2 + **D3 review_service smoke**） | 3 天 | 11 天 |
| C | conservative precondition | 0.5 天 | 11.5 天 |
| — | **Gap: 多病例实践调优** | **1-2 周** | — |
| E | Clinical Blueprint Compiler | 6 天 | 17.5 天 |

---

## 13. 成功标准

### A-D 完成后（11.5 天）：

1. **调试（reviewer 主战场）**：打开 `/reviews/[runId]`，立刻看到"AT-01 判了 pass，理由是 XXX；选中了 orders#1 和 daily_progress_note#3；LLM 用了 8.2s"。同时 `/skills/[id]/run` 也有相同面板。
2. **回归**：改了 skill 的 reasoning_schema 后，跑一遍 regression pack（D1 + D2 + D3），5 分钟出 scorecard
3. **版本追溯**：查看 v1.3.0 → v1.3.1 的 diff——"删除了 stroke0413_v13_intensive_bridge_action unit"
4. **结果可信度**：每条 finding 旁边能看到 raw_result / status / source / confidence / selected_sections / missing_inputs
5. **非回归确认**：新加一个 unit 后，已有 unit 的 pass/na 判断没有意外翻转
6. **抽取层回归**：修改了 extract_clinical_facts_v1 后，排除语义过滤仍然正确
7. **快速诊断**：unit 判了 pass 是因为"真的合理"还是"没选到关键 section"——看 selected_section_ids 和 missing_required_inputs 就知道
8. **error 隔离**：parser/timeout/exception 类 outcome 在 observation 面板可见（灰色标签），但不投影为 clinician-facing finding，不会产生低质量占位 insufficient
9. **管道集成验证**：review_service 端到端 smoke 通过——create_review → finalize 全链路、KB 命中、trace_json 写入
10. **示范 skill hardened 门槛**：D1 reasoning pack 至少覆盖 2 份不同病例 + D2 + D3 全通过 + scorecard pass rate ≥ 90%

### Phase E 完成后（累计 17.5 天 + 实践 gap）：

11. **医生可写**：临床药师写一份卒中用药点评的蓝图 YAML，系统自动编译成 3 个 reasoning_units
12. **可预览**：编译结果展示每个 unit 的 checkpoints / selectors / preconditions，医生确认后才发布
13. **可验证**：编译出来的 skill 能 dry-run 单个 unit、能跑 regression pack、能和手写版本 diff 对比
14. **可迭代**：医生改一行蓝图 → 重新编译 → 跑 regression → 看 diff → 确认发布，整个循环 < 10 分钟
