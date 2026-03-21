# LinearRAG 通用化改造计划 v6（第五次修订）

> 状态：**待确认**
> 创建时间：2026-03-21
> 基于：v5 方案 + Codex 第五轮评审全量修订

---

## Context

v5 把 request_domain 不可达的 P0 修掉了，但评审发现 2 个 P1 + 2 个 P2：

1. **P1**：`_exec_search_kb` 只存在于 `_build_skill_runtime_tools()`（default runtime），deep_agent runtime 由 `general_agent_runtime_service.py` 驱动且完全没有 `search_skill_kb` 工具——v5 的 E2E 示例写"Deep Agent 调用 search_skill_kb"实际不成立
2. **P1**：shadow 数据在 default runtime 中无稳定落点——工具返回直接进模型消息（`general_task_service.py:1322`），`_execute_default()` 不返回 `trace`，`agent_trace_json` 存的是 `result.get("trace")` 为 None
3. **P2**：general_task 的 `bound_doc_ids` 可能包含 `binding_scope='global'` 的文档（`kb_service.py:960`），不全是 general 域
4. **P2**：Phase 3 引用 `trigraph_contain_edges` / `trigraph_mention_edges`，但实际 schema 是单表 `trigraph_edges`（`database_pg.py:417`）

v6 精确修正这 4 个点，其余章节从 v5 原样带入。

---

## 修订顺序

1. 冻结 runtime 范围：general_flexible + default runtime only
2. 冻结 shadow 数据落点：trace collector + agent_trace_json
3. 补 runtime doc set 与 global 文档的关系
4. Phase 3 预留文案修正

---

## 一、runtime 范围冻结（P1 闭环）

### 1.1 问题

v5 写 `general_task_service.py._exec_search_kb` 为 general 首要消费者，E2E 示例写"Deep Agent 调用 search_skill_kb"。但：

- `general_task_service.py:544`：`runtime_mode == "deep_agent"` 走 `_execute_deep_agent()`，不经过 `_build_skill_runtime_tools()`
- `general_task_service.py:1477`（worker 路径）：同样 deep_agent 走独立路径
- `general_agent_runtime_service.py`：无 `search_skill_kb` 或 `search_kb` 工具（grep 确认）
- 因此 **deep_agent 技能根本不会调用 `_exec_search_kb`**

### 1.2 v6 scope 冻结

| 入口 | runtime_mode | v6 纳入 | 理由 |
|------|-------------|---------|------|
| `retrieve_evidence.py` | — | **是（medical only）** | review 流水线 |
| `general_task_service.py` `_exec_search_kb` | `default` | **是（general 首要消费者）** | default runtime 的工具调用 |
| `general_agent_runtime_service.py` | `deep_agent` | **否（Phase 2）** | 需独立设计 KB 检索工具注入 |
| `pre_retrieve_kb.py` | — | **否（Phase 2）** | 独立预取入口 |

**明确：本期 general 图的消费者仅限 `general_flexible + runtime_mode=default` 的技能。** deep_agent 技能不经过 `_exec_search_kb`，不在本期消费 general 图。

### 1.3 E2E 验证路径（修正）

```
general_flexible skill（runtime_mode=default）+ 绑定 KB 文档
  → backfill --domain=general 构建通用图谱
  → POST /general-tasks 创建任务（default runtime）
  → LLM 调用 search_skill_kb 工具
  → _exec_search_kb 走 LinearRAG general 路径
  → graph+hybrid 融合返回结果
```

### 1.4 deep_agent Phase 2 预留

deep_agent 接入 general LinearRAG 需要：
- `general_agent_runtime_service.py` 新增 `search_skill_kb` 工具注入
- 或在 deep_agent 的 ReAct 工具集中加入 KB 检索能力
- 这是独立的 scope，不影响本期 default runtime 的交付

---

## 二、shadow 数据落点冻结（P1 闭环）

### 2.1 问题

当前 `_execute_default()` 的工具循环中：
- 工具返回值（`tool_result`）直接作为 `{"role": "tool", "content": tool_result}` 进入 `messages`（`general_task_service.py:1322-1328`）
- `_execute_default()` 返回 `{"output": ..., "artifacts": [], "warnings": []}`——无 `trace` 字段
- `agent_trace_json` 存的是 `result.get("trace")`，default runtime 下为 None

如果 shadow 指标混入工具返回 JSON → 进入模型消息 → 污染模型上下文。

### 2.2 设计：隐藏 trace collector

**核心原则：shadow payload 绝不进入工具返回 JSON（不暴露给模型），通过闭包内的 side-channel 收集。**

```python
# _build_skill_runtime_tools() 中新增 trace collector
def _build_skill_runtime_tools(conn, skill_id):
    tools = []
    executors = {}
    _linearrag_trace: list[dict] = []   # ← side-channel，闭包内共享

    # ... 现有 tool 注册 ...

    bound_doc_ids = list_bound_doc_ids_for_skills(conn, [skill_id], require_searchable=True)
    if bound_doc_ids:
        # ... tool schema 注册（不变）...

        def _exec_search_kb(args: dict, *, _run_id: str | None = None) -> str:
            from app.retrieval.pg_qdrant_stack import search_kb_hybrid, search_kb_linearrag_with_meta
            from app.core.config import get_settings

            query = str(args.get("query", "")).strip()
            if not query:
                return _json.dumps({"results": [], "total": 0}, ensure_ascii=False)
            top_k = max(1, min(int(args.get("top_k", 5)), 10))

            try:
                s = get_settings()
                general_mode = _get_linearrag_general_mode([skill_id], "selected_skills")
                _lr_meta = None

                if s.feature_linearrag and general_mode in ("live", "shadow"):
                    hits, _lr_meta = search_kb_linearrag_with_meta(
                        query=query, doc_ids=bound_doc_ids, top_k=top_k,
                        domain="general", mode=general_mode, conn=conn,
                    )
                else:
                    hits = search_kb_hybrid(query=query, doc_ids=bound_doc_ids, top_k=top_k)

                # shadow 数据写入 side-channel，不进工具返回
                if _lr_meta and _lr_meta.get("linearrag_general_shadow"):
                    _linearrag_trace.append({
                        "query": query[:200],
                        **_lr_meta["linearrag_general_shadow"],
                    })

                # 工具返回只含业务数据（模型可见）
                results = [
                    {
                        "doc_title": hit.get("doc_title", ""),
                        "page_no": hit.get("page_no"),
                        "content": (hit.get("text") or hit.get("chunk_text") or "")[:500],
                        "score": round(hit.get("retrieval_score", 0), 4),
                    }
                    for hit in hits
                ]
                return _json.dumps({"results": results, "total": len(results)}, ensure_ascii=False)
            except Exception as exc:
                return _json.dumps({"error": f"检索失败: {exc}"}, ensure_ascii=False)

        executors["search_skill_kb"] = _exec_search_kb

    return tools, executors, _linearrag_trace   # ← 返回 trace collector
```

### 2.3 _execute_default 传递 trace

**问题：`_execute_default()` 有 3 个提前返回分支（无 tools 直接返回 line 1261、工具循环中无 tool_calls line 1280、max rounds 到达 line 1337），必须统一收口。**

**冻结方案：所有返回分支统一走 `_finalize_default_result()` 辅助函数。**

```python
def _finalize_default_result(
    output: str,
    *,
    artifacts: list | None = None,
    warnings: list | None = None,
    linearrag_trace: list[dict] | None = None,
) -> dict:
    """_execute_default 的统一出口。所有 return 分支必须经过此函数。"""
    result: dict[str, Any] = {
        "output": output,
        "artifacts": artifacts or [],
        "warnings": warnings or [],
    }
    if linearrag_trace:
        result["trace"] = {"linearrag_general": linearrag_trace}
    return result
```

**_execute_default 内所有返回点改为：**

```python
# 原 line 1261（无 tools 直接返回）
return _finalize_default_result(output, linearrag_trace=linearrag_trace)

# 原 line 1280（工具循环中无 tool_calls）
return _finalize_default_result(
    response.get("content", ""), linearrag_trace=linearrag_trace)

# 原 line 1337（max rounds 到达）
return _finalize_default_result(
    response.get("content", ""),
    warnings=["tool_loop_max_rounds_reached"],
    linearrag_trace=linearrag_trace,
)
```

### 2.4 调用链

```python
# general_task_service.py 中：
runtime_tools, runtime_executors, linearrag_trace = _build_skill_runtime_tools(conn, skill_id)
result = _execute_default(
    version, input_text,
    tools=runtime_tools,
    tool_executors=runtime_executors,
    linearrag_trace=linearrag_trace,   # ← 传入
    run_id=run_id,
    # ...
)
# result["trace"] 包含 shadow 数据
# → 存入 general_runs.agent_trace_json（已有的 dumps_json(result.get("trace"))）
```

### 2.5 数据流总结

```
_exec_search_kb
  → 工具返回 JSON（results/total）→ 进入模型消息 ✓ 安全
  → shadow 数据 → _linearrag_trace 列表 → result["trace"] → agent_trace_json ✓ 不暴露给模型
```

**shadow 数据字段结构（冻结）：**

```python
{
    "query": "检索查询词（截断 200 字符）",
    "mode": "shadow",
    "domain": "general",
    "router_decision": {"use_linearrag": True, "reason": "general_qualified"},
    "graph_hits_count": 5,
    "hybrid_hits_count": 12,
    "overlap_count": 2,
    "graph_unique_in_top10": 3,
    "latency_graph_ms": 45.2,
    "latency_hybrid_ms": 32.1,
}
```

### 2.6 retrieve_evidence.py 的 shadow 落点（不变）

review 流水线的 shadow 写入路径在 v5 已闭环：`meta["linearrag_general_shadow"]` → `trace_entry`。本次 retrieve_evidence 恒走 medical domain，shadow 只在 general_task 入口生效。

---

## 三、runtime doc set 与 global 文档（P2 闭环）

### 3.1 问题

v5 写"general_flexible skill 绑定的文档一律是 general 域"，但 `list_bound_doc_ids_for_skills()` 在 `include_all_bound=False` 时仍包含 `binding_scope='global'` 的文档（`kb_service.py:960`）。这些 global 文档可能是旧 medical 域。

### 3.2 明确声明

**general_task 的请求域固定为 `"general"`，但 runtime doc set 仍可能混入 `binding_scope='global'` 或 legacy medical 文档。这些文档按分桶规则（`_resolve_retrieval_domains` 中 domain 严格匹配）自动走 hybrid 兜底，不影响 general graph 路径的正确性。**

readiness / 覆盖率统计应注意：
- `check_general_readiness()` 按 skill_ids 查绑定文档时，global 文档也会纳入 total_bound
- 但只有 `graph_domain='general' AND graph_ready` 的文档才计入 `general_ready`
- 因此覆盖率可能因 global 文档稀释而偏低——这是正确的，反映了真实可用比例

**不需要额外处理——分桶机制本身就是兜底。**

### 3.3 check_general_readiness() 查询合同（冻结）

**统计口径：镜像 runtime 可见文档集。** 即使用与 `_build_binding_scope_filter(skill_ids=skill_ids, include_all_bound=False)` 相同的 scope——包含指定 skill 的 specific binding + 所有 `binding_scope='global'` 的文档。

```python
def check_general_readiness(conn, *, skill_ids: list[str] | None = None) -> dict:
    """检查 general 域就绪状态。统计口径与 runtime 可见文档集一致。"""
    if skill_ids:
        # 镜像 _build_binding_scope_filter(include_all_bound=False)
        placeholders = ",".join(["%s"] * len(skill_ids))
        query = f"""
            SELECT
                COUNT(DISTINCT skb.doc_id) as total_bound,
                COUNT(DISTINCT CASE
                    WHEN COALESCE(kb.graph_domain, 'medical') = 'general'
                     AND kb.graph_status = 'success'
                     AND kb.graph_entity_count > 0
                    THEN skb.doc_id END) as general_ready,
                COUNT(DISTINCT CASE
                    WHEN kb.graph_domain_stale = TRUE
                    THEN skb.doc_id END) as stale
            FROM skill_kb_bindings skb
            JOIN kb_documents kb ON kb.doc_id = skb.doc_id
            WHERE (skb.binding_scope = 'global'
                   OR skb.skill_id IN ({placeholders}))
              AND skb.enabled = TRUE
        """
        row = fetch_one(conn, query, tuple(skill_ids))
    else:
        # 全量模式（不按 skill 过滤）
        query = """
            SELECT
                COUNT(*) as total_bound,
                COUNT(CASE
                    WHEN COALESCE(graph_domain, 'medical') = 'general'
                     AND graph_status = 'success'
                     AND graph_entity_count > 0
                    THEN 1 END) as general_ready,
                COUNT(CASE WHEN graph_domain_stale = TRUE THEN 1 END) as stale
            FROM kb_documents
            WHERE graph_status IN ('success', 'failed', 'pending')
        """
        row = fetch_one(conn, query, ())

    total = row["total_bound"]
    ready = row["general_ready"]
    coverage = ready / total if total > 0 else 0.0

    return {
        "total_documents": total,
        "general_ready": ready,
        "stale": row["stale"],
        "coverage_pct": round(coverage * 100, 1),
        "recommendation": (
            "ready" if coverage >= 0.8
            else "partial" if coverage >= 0.3
            else "not_ready"
        ),
    }
```

---

## 四、Phase 3 预留文案修正（P2 闭环）

### 4.1 问题

v5 引用 `trigraph_contain_edges` / `trigraph_mention_edges`，但实际 schema 是单表 `trigraph_edges`（`database_pg.py:417`），通过 `edge_type` 列区分 `contain` / `mention`（见 `trigraph_builder.py:74` 和 `:92`）。

### 4.2 修正

**Phase 3（双图谱构建，仅当 mixed-profile 占比 > 5% 时评估）需要改造的对象：**

| 对象 | 改造内容 |
|------|---------|
| `trigraph_entities` 表 | 加 `domain` 列，支持同一 doc_id 下多域实体共存 |
| `trigraph_edges` 表 | 加 `domain` 列，按域隔离 contain/mention 边（当前是单表 `trigraph_edges`，通过 `edge_type` 区分 `contain` / `mention`，见 `trigraph_builder.py:74` 和 `:92`） |
| `trigraph_builder.py` | 支持对同一 doc_id 按不同域分别构建，不互相覆盖 |
| `entity_activation.py` | 激活查询加 `AND domain = %s` 条件过滤 |
| `linearrag/passage_retrieval.py` `retrieve_passages()` | 段落检索 SQL 加 domain 条件（当前函数见 `passage_retrieval.py:13`） |
| `backfill.py` | 支持对同一文档追加不同域的图谱 |
| `kb_documents.graph_domain` | 从单值改为多值或拆为关联表 |

**这是一个独立项目，工作量大于本期 Phase 1。当前不做。**

---

## 五、以下章节从 v5 原样带入

### 5.1 Scope 定义（v5 一，修正 E2E 和 scope 表后带入）

**v6 scope：**

| 入口 | runtime_mode | v6 纳入 | 理由 |
|------|-------------|---------|------|
| `retrieve_evidence.py` | — | **是（medical only）** | review 流水线 |
| `general_task_service.py` `_exec_search_kb` | `default` | **是（general 首要消费者）** | default runtime 工具调用 |
| `general_agent_runtime_service.py` | `deep_agent` | **否（Phase 2）** | 无 search_skill_kb |
| `pre_retrieve_kb.py` | — | **否（Phase 2）** | 独立预取 |

**request_domain 来源：**

| 入口 | skill profile | request_domain |
|------|--------------|----------------|
| `retrieve_evidence.py` | `medical_strict` | `"medical"`（硬编码） |
| `general_task_service.py` default | `general_flexible` | `"general"`（硬编码） |

### 5.2 graph_domain 来源定义（v3-v5，不变）

- graph_domain 是文档固有属性，构图时锁定
- 绑定变化后 `_check_graph_domain_drift` 标记 stale（含回正）
- `_infer_domain_from_bindings`：medical_strict 优先，无绑定返回 None

### 5.3 发布控制面（v3-v5，不变）

- `feature_linearrag_general_enabled: bool`（默认 false）
- `linearrag_general_mode: str`（off / shadow / live，默认 off）
- `linearrag_general_skill_allowlist: str`（默认空=全量）

### 5.4 graph_ready 定义（v5，不变）

- `graph_status = 'success' AND graph_entity_count > 0`
- `graph_status = 'failed'` 时 `graph_entity_count` 强制归零
- `_resolve_retrieval_domains()` 同时检查两个条件

### 5.5 mixed-profile 策略（v4-v5，不变）

- 单文档单图谱，domain 严格匹配
- 不匹配走 hybrid 兜底

### 5.6 allowlist 多 skill 语义（v4-v5，不变）

- 接受 `skill_ids` 列表 + `kb_scope`
- ANY match + fallback=off + 空 skill_ids=off

### 5.7 统一实体契约（v4-v5，不变）

- `NerEntity(text, type, start, end)` NamedTuple
- `MedicalNerStrategy` 纯委托返回原始 MedicalEntity 对象
- 下游零改动

### 5.8 路由门控（v3-v5，不变）

- medical 完全不变
- general：实体 ≥ 2 + 查询 ≥ 6 字符 + has_trigraph_data

### 5.9 no-binding 语义（v5，不变）

- `_infer_domain_from_bindings` 无绑定返回 None
- drift checker / scan-stale 跳过无绑定文档

### 5.10 stale 对称更新（v5，不变）

- drift checker：expected != actual → stale=TRUE；expected == actual → stale=FALSE
- 构图成功：自动 stale=FALSE
- scan-stale：对称更新 + 跳过无绑定

### 5.11 配置校验（v4-v5，不变）

- `_validate_linearrag_general()` 在 `get_settings()` 末尾调用
- jieba lazy 校验在 `GeneralNerStrategy.__init__`

### 5.12 域版本归一化（v4-v5，不变）

- `_normalize_domain()` 将 `general_v*` → `general`

### 5.13 延迟阈值（v4-v5，不变）

- 评测 gate：P95 overhead ≤ 200ms
- 生产回滚：P95 overhead > 500ms

### 5.14 依赖交付（v4-v5，不变）

- jieba 必须依赖
- spaCy 可选依赖（nlp extras）

### 5.15 retrieve_evidence.py 改造（v5，不变）

传入 `domain="medical"` + `mode="live"`，行为与现有完全一致。

---

## 六、数据模型冻结（总汇）

### 6.1 kb_documents 新增列

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL,
  ADD COLUMN graph_domain_stale BOOLEAN DEFAULT FALSE,
  ADD COLUMN graph_entity_count INTEGER DEFAULT 0;
```

### 6.2 config.py 新增字段

```python
feature_linearrag_general_enabled: bool    # FEATURE_LINEARRAG_GENERAL, 默认 false
linearrag_general_mode: str                # LINEARRAG_GENERAL_MODE, 默认 "off"
linearrag_general_skill_allowlist: str     # LINEARRAG_GENERAL_SKILL_ALLOWLIST, 默认 ""
```

### 6.3 新文件

| 文件 | 内容 |
|------|------|
| `backend/app/services/trigraph_orchestrator.py` | `maybe_build_trigraph` / `_infer_domain_from_bindings` / `_check_graph_domain_drift` / `_update_graph_status` / `scan_stale_domains` / `check_general_readiness` |
| `backend/app/retrieval/linearrag/ner_strategy.py` | `NerEntity` / `NerStrategy` Protocol / `get_ner_strategy()` / `MedicalNerStrategy` / `GeneralNerStrategy` / `_normalize_domain()` / `_is_meaningful()` / `_GENERAL_STOPWORDS` |

---

## 七、函数签名冻结（总汇）

### 7.1 RouterDecision

```python
@dataclass(frozen=True)
class RouterDecision:
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
    domain: str = "medical"
```

### 7.2 should_use_linearrag

```python
def should_use_linearrag(
    query: str,
    query_entities: list[MedicalEntity],
    *,
    domain: str = "medical",
    has_trigraph_data: bool = False,
) -> RouterDecision:
```

### 7.3 search_kb_linearrag_with_meta

```python
def search_kb_linearrag_with_meta(
    *,
    query: str,
    doc_ids: list[str],
    top_k: int = 40,
    domain: str = "medical",
    mode: str = "live",
    conn: Any = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
```

### 7.4 activate_entities

```python
def activate_entities(
    conn, *, query: str, doc_ids: list[str],
    max_rounds: int = 4, activation_threshold: float = 0.5,
    domain: str = "medical",
) -> tuple[dict[str, float], str | None]:
```

### 7.5 build_trigraph_for_document

现有签名 + `domain: str = "medical"`。

### 7.6 _get_linearrag_general_mode

```python
def _get_linearrag_general_mode(
    skill_ids: list[str], kb_scope: str,
) -> str:
```

### 7.7 _resolve_retrieval_domains

```python
def _resolve_retrieval_domains(
    conn, doc_ids: list[str], request_domain: str,
) -> tuple[list[str], list[str]]:
```

### 7.8 _dedupe_merge_graph_hybrid

```python
def _dedupe_merge_graph_hybrid(
    graph_hits: list[dict], hybrid_hits: list[dict], *, max_total: int,
) -> list[dict]:
```

### 7.9 _build_skill_runtime_tools（签名变更）

```python
def _build_skill_runtime_tools(
    conn, skill_id: str,
) -> tuple[list[dict], dict[str, Any], list[dict]]:
    """返回 (tools, executors, linearrag_trace_collector)。"""
```

### 7.10 _execute_default（签名变更）

```python
def _execute_default(
    version, input_text, *,
    tools=None, tool_executors=None,
    linearrag_trace=None,   # 新增
    run_id=None, model_override=None, temperature_override=None,
    file_role_context="", sample_data_context="",
) -> dict:
```

---

## 八、实施阶段划分

### Stage 0：数据模型 + 基建（~2 天）

| 步骤 | 内容 |
|------|------|
| 0.1 | DB migration：`kb_documents` 加 3 列 |
| 0.2 | `config.py`：加 3 配置项 + `_validate_linearrag_general()` |
| 0.3 | `trigraph_orchestrator.py` 新建 |
| 0.4 | `kb_worker.py` 改为调用 `maybe_build_trigraph()` |
| 0.5 | `kb_service.py` 改为调用 `maybe_build_trigraph()` + drift 检测（含回正） |
| 0.6 | `pyproject.toml` 加 jieba + nlp extras |
| 0.7 | 回归：现有 `test_linearrag` 全通过 |

### Stage 1：NER 抽象 + General 策略（~2 天）

| 步骤 | 内容 |
|------|------|
| 1.1 | `ner_strategy.py` 新建 |
| 1.2 | `MedicalNerStrategy`（纯委托） |
| 1.3 | `GeneralNerStrategy`（jieba + spaCy + n-gram） |
| 1.4 | 单元测试 T-G1 ~ T-G3 |

### Stage 2：Builder + Router + Activation 领域化（~2 天）

| 步骤 | 内容 |
|------|------|
| 2.1 | `trigraph_builder.py` 加 `domain` |
| 2.2 | `query_router.py`：RouterDecision + domain + general 门控 |
| 2.3 | `entity_activation.py` 加 `domain` |
| 2.4 | `should_build_trigraph` 加 general 分支 |
| 2.5 | 单元测试 T-G4 ~ T-G11 |

### Stage 3：检索集成 + 两入口接入 + 可观测（~3 天）

| 步骤 | 内容 |
|------|------|
| 3.1 | `pg_qdrant_stack.py`：签名扩展 + `_resolve_retrieval_domains` + `_dedupe_merge_graph_hybrid` + shadow trace 产出 |
| 3.2 | `retrieve_evidence.py`：传入 `domain="medical"` + `mode="live"` |
| 3.3 | `general_task_service.py`：`_build_skill_runtime_tools` 返回 trace collector + `_exec_search_kb` 条件调用 LinearRAG + shadow 写入 side-channel |
| 3.4 | `_execute_default`：接受 `linearrag_trace` 参数，返回 `result["trace"]` |
| 3.5 | `_get_linearrag_general_mode()` 实现 |
| 3.6 | `library_file_service.py` 输出扩展 |
| 3.7 | `backfill.py`：`--domain` + `--fix-entity-count` + `--scan-stale` |
| 3.8 | readiness 端点 |
| 3.9 | 集成/E2E 测试 T-G12 ~ T-G40 |

### Stage 4：评测 + 灰度（~2 天）

| 步骤 | 内容 |
|------|------|
| 4.1 | General gold set |
| 4.2 | 评测脚本 + gate |
| 4.3 | 灰度文档 |

**总预估：~9-11 天**

---

## 九、测试矩阵

### 回归测试（不变）
- `test_linearrag.py` T-L1 ~ T-L12, T-R5
- `test_linearrag_eval.py`

### 新增测试

| 编号 | 场景 | 类型 |
|------|------|------|
| T-G1 | GeneralNerStrategy 从非医学中文提取 NerEntity，type 字段正确 | 单元 |
| T-G2 | MedicalNerStrategy 返回与 extract_entities 相同对象（类型+值） | 回归 |
| T-G3 | spaCy 不可用时 GeneralNerStrategy graceful degrade | 单元 |
| T-G4 | Router general + has_trigraph + ≥2 meaningful → True | 单元 |
| T-G5 | Router general + has_trigraph + <2 meaningful → False | 单元 |
| T-G6 | Router general + 短查询 → False | 单元 |
| T-G7 | Router medical 行为不变 | 回归 |
| T-G8 | Builder domain=general 构建实体 + graph_entity_count | 单元 |
| T-G9 | Builder domain=medical 行为不变 | 回归 |
| T-G10 | should_build_trigraph + GENERAL=true 接受任何 doc_type | 单元 |
| T-G11 | should_build_trigraph + GENERAL=false 保持旧门控 | 回归 |
| T-G12 | maybe_build_trigraph 写入 graph_domain + graph_entity_count | 集成 |
| T-G13 | maybe_build_trigraph 失败时 graph_entity_count 归零 | 集成 |
| T-G14 | kb_worker.py 调用 maybe_build_trigraph | 集成 |
| T-G15 | _resolve_retrieval_domains：domain 匹配 + graph_ready → graph | 单元 |
| T-G16 | _resolve_retrieval_domains：domain 不匹配 → hybrid | 单元 |
| T-G17 | _resolve_retrieval_domains：graph_status=failed + entity_count>0 → hybrid | 单元 |
| T-G18 | graph_domain=NULL 视为 medical | 兼容 |
| T-G19 | E2E general：general_task default runtime → _exec_search_kb → LinearRAG → 融合 | E2E |
| T-G20 | retrieve_evidence domain=medical 行为不变 | 回归 |
| T-G21 | mode=off → 纯 hybrid | 行为 |
| T-G22 | noisy query 不误触发 graph | 负例 |
| T-G23 | jieba 缺失 + GeneralNerStrategy → ImportError | 异常 |
| T-G24 | 旧图 + GENERAL=true → 旧文档走 medical | 兼容 |
| T-G25 | backfill --domain=general 构建 + 写入 graph_domain | CLI |
| T-G26 | 绑定变化后 drift 标记 stale | 单元 |
| T-G27 | 绑定变回后 drift 回正 stale=FALSE | 单元 |
| T-G28 | 无绑定文档 drift 跳过 | 单元 |
| T-G29 | mode=shadow 返回 hybrid + meta 含 shadow 数据 | 行为 |
| T-G30 | allowlist ANY match 语义 | 单元 |
| T-G31 | allowlist + fallback scope → off | 单元 |
| T-G32 | allowlist + 空 skill_ids → off | 单元 |
| T-G33 | _infer_domain_from_bindings：medical_strict 优先 | 单元 |
| T-G34 | _infer_domain_from_bindings：无绑定 → None | 单元 |
| T-G35 | backfill --fix-entity-count 回填 | CLI |
| T-G36 | backfill --scan-stale 标记+回正+跳过无绑定 | CLI |
| T-G37 | check_general_readiness 覆盖率（含 global 文档稀释） | 单元 |
| T-G38 | config 校验：非法 mode 报错 | 异常 |
| T-G39 | _exec_search_kb shadow 数据不进入工具返回 JSON | 行为 |
| T-G40 | shadow 数据通过 trace collector → agent_trace_json 持久化 | 集成 |

### 评测 Gate

| 指标 | 阈值 |
|------|------|
| general route false-positive rate | ≤ 15% |
| general activation empty rate | ≤ 20% |
| general top-5 hit rate | ≥ 60% |
| medical NER recall (DRUG) | ≥ 80% |
| medical NER recall (DISEASE) | ≥ 70% |
| medical router accuracy | ≥ 90% |
| P95 latency overhead（评测 gate） | ≤ 200ms |

---

## 十、灰度与回滚

### 发布顺序

```
Stage 0-3 合并 → LINEARRAG_GENERAL_MODE=shadow
  ↓ 收集 shadow 数据（通过 general_task default runtime 入口）
  ↓ 满足最小样本量后，从 agent_trace_json 提取 linearrag_general 数据分析
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=目标 general skill（default runtime）
  ↓ 验证无退化
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=空
```

### shadow 阶段发布闸门

**shadow → live 切换前必须满足：**

| 指标 | 定义 | 阈值 |
|------|------|------|
| `runs_with_kb_search_count` | shadow 期间调用过 `search_skill_kb` 的 general_runs 数 | ≥ 50 |
| `search_skill_kb_call_count` | shadow 期间 `search_skill_kb` 总调用次数 | ≥ 100 |
| `search_skill_kb_call_rate` | 有 `search_skill_kb` 工具的 run 中实际调用过的比例 | ≥ 30%（观察指标，不硬卡） |

**理由：** 当前系统提示只是建议使用 `search_skill_kb`（`general_task_service.py:1654`），模型不一定每次都调用。如果工具调用率过低，shadow 数据量不足以验证 general graph 路径的质量。

**`search_skill_kb_call_rate` 分母定义：**

分母 = "拥有 search_skill_kb 工具的 run 数"。判定规则：`general_runs` 中 `bound_files_snapshot_json` 非空且包含至少 1 个文档的 run，即 `_build_skill_runtime_tools` 会注册 `search_skill_kb` 工具（因为 `bound_doc_ids` 非空时才注册，见 `general_task_service.py:846`）。

同时排除 `runtime_mode='deep_agent'` 的 run（deep_agent 不走 `_build_skill_runtime_tools`）。

**统计方式：**

```sql
-- 分母：拥有 search_skill_kb 工具的 run 数
-- bound_files_snapshot_json 非空 = 有绑定文档 = 注册了 search_skill_kb
SELECT COUNT(*) as runs_with_tool FROM general_runs
WHERE engine_profile = 'general_flexible'
  AND (runtime_mode IS NULL OR runtime_mode != 'deep_agent')
  AND bound_files_snapshot_json IS NOT NULL
  AND bound_files_snapshot_json != '[]'
  AND created_at > (NOW() - INTERVAL '7 days');

-- 分子：实际产生了 shadow trace 的 run 数
SELECT COUNT(*) as runs_with_kb_search FROM general_runs
WHERE agent_trace_json::jsonb ? 'linearrag_general'
  AND created_at > (NOW() - INTERVAL '7 days');

-- search_skill_kb_call_count（总调用次数）
SELECT COALESCE(SUM(jsonb_array_length(agent_trace_json->'linearrag_general')), 0)
FROM general_runs
WHERE agent_trace_json::jsonb ? 'linearrag_general'
  AND created_at > (NOW() - INTERVAL '7 days');

-- call_rate = runs_with_kb_search / runs_with_tool
```

**如果 shadow 收集 1 周后仍未满足最小样本量：**
- 检查 general_flexible + default runtime 的 skill 活跃度
- 考虑临时提高 search_skill_kb 在系统提示中的权重
- 延长 shadow 期，而非降低样本量阈值

### 回滚条件

| 条件 | 阈值 | 动作 |
|------|------|------|
| general route FP rate | > 25% | mode=off |
| P95 latency overhead | > 500ms | mode=off |
| 任何 medical 指标退化 | — | mode=off |

---

## 十一、关键文件清单

| 文件 | 操作 | Stage |
|------|------|-------|
| `backend/app/core/database_pg.py` | 加 3 列 | 0 |
| `backend/app/core/config.py` | 加 3 配置 + 校验 | 0 |
| `backend/app/services/trigraph_orchestrator.py` | **新建** | 0 |
| `backend/app/kb_worker.py` | 改调 `maybe_build_trigraph` | 0 |
| `backend/app/services/kb_service.py` | 改调 + drift 检测 | 0 |
| `backend/app/services/ingest_service.py` | general 分支 | 0 |
| `backend/pyproject.toml` | jieba + nlp extras | 0 |
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建** | 1 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain | 2 |
| `backend/app/retrieval/linearrag/query_router.py` | RouterDecision + domain + general 门控 | 2 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain | 2 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 签名扩展 + 分桶 + 融合 + shadow | 3 |
| `backend/app/graph/nodes/retrieve_evidence.py` | 传 domain="medical" | 3 |
| `backend/app/services/general_task_service.py` | `_build_skill_runtime_tools` 返回 trace collector + `_exec_search_kb` 改造 + `_execute_default` 接受 trace | 3 |
| `backend/app/services/library_file_service.py` | 输出扩展 | 3 |
| `backend/app/retrieval/linearrag/backfill.py` | --domain + --fix-entity-count + --scan-stale | 3 |
| `backend/tests/unit/test_linearrag_general.py` | **新建** T-G1~T-G40 | 1-3 |
| `backend/tests/eval/eval_linearrag_general.py` | **新建** | 4 |

### Phase 2

| 文件 | 说明 |
|------|------|
| `backend/app/services/general_agent_runtime_service.py` | deep_agent 接入 KB 检索 |
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 接入 general LinearRAG |

### Phase 3（仅当 mixed-profile > 5%）

全链路 domain-scoped 图谱——见第四章详细清单（`trigraph_entities` / `trigraph_edges` / builder / activation / passage retrieval / backfill / `kb_documents.graph_domain`）。

---

## 十二、风险分析

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托；T-G2 identity 验证 |
| 通用 NER 质量 | Graph+Hybrid 融合；评测 gate |
| 性能 | 两级阈值：200ms gate + 500ms 回滚 |
| mixed-profile | 严格 domain 匹配；不匹配走 hybrid |
| 旧数据 | NULL→medical + backfill --fix-entity-count |
| 绑定漂移 | stale 对称更新 + no-binding 跳过 + --scan-stale |
| general 不可达 | general_task default runtime 纳入 scope |
| deep_agent 不覆盖 | 明确 scope = default runtime only；Phase 2 扩展 |
| shadow 污染模型 | side-channel trace collector；shadow 数据不进工具返回 |
| global 文档稀释 | 分桶自动 hybrid 兜底；readiness 反映真实覆盖率 |
| 依赖缺失 | jieba lazy 校验；spaCy 可选降级 |

---

## 十三、v5→v6 变更追溯

| v5 问题 | v6 修正 |
|---------|---------|
| _exec_search_kb 只覆盖 default runtime，E2E 写"Deep Agent" | scope 明确为 general_flexible + default runtime；deep_agent 归 Phase 2 |
| shadow 数据无落点，工具返回会进模型消息 | trace collector side-channel → result["trace"] → agent_trace_json |
| "绑定文档一律 general 域" | 明确：runtime doc set 可含 global 文档，分桶自动 hybrid 兜底 |
| Phase 3 引用不存在的拆分表 | 修正为单表 `trigraph_edges`（contain/mention）+ `passage_retrieval.py` |

**v6 内部修正（Codex 第六轮 P2）：**

| 问题 | 修正 |
|------|------|
| `_execute_default()` 有 3 个提前返回分支，trace 可能丢失 | 统一走 `_finalize_default_result()` 辅助函数，所有出口必须经过它 |
| Phase 3 边类型写成 contain/cooccur，段落检索归属写错 | 修正为 contain/mention；段落检索指向 `linearrag/passage_retrieval.py:13` |
| shadow 阶段可能因模型不调 search_skill_kb 导致样本不足 | 新增发布闸门：runs ≥ 50、calls ≥ 100、call_rate 观察 ≥ 30% |
