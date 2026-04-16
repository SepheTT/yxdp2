# LinearRAG 通用化改造计划 v6（第五次修订）

> 状态：**待确认**
> 创建时间：2026-03-21
> 基于：v5 方案 + Codex 第五轮评审全量修订

---

## Context

v5 把 request_domain 不可达的 P0 修掉了，但评审发现 2 个 P1：
1. `_exec_search_kb` 只存在于 `_build_skill_runtime_tools()`（default runtime），deep_agent runtime 由 `general_agent_runtime_service.py` 驱动，完全没有 `search_skill_kb` 工具
2. shadow 灰度数据在 default runtime 中无稳定落点——工具返回直接进模型消息，`_execute_default()` 不返回 `trace` 字段

v6 精确修正这 4 个点（2 P1 + 2 P2），其余章节从 v5 原样带入。

---

## 修订顺序

1. 冻结 runtime 范围：general_flexible + default runtime only
2. 冻结 shadow 数据落点：trace collector + agent_trace_json
3. 补 runtime doc set 与 global 文档的关系说明
4. Phase 3 预留文案修正（trigraph_edges 单表）
5. v5 已闭环的章节带入

---

## 一、Scope 重定义（P0 闭环）

### 1.1 v5 scope

| 入口 | 当前调用 | v5 是否纳入 | 理由 |
|------|---------|------------|------|
| `retrieve_evidence.py` | `search_kb_linearrag_with_meta()` | **是（medical 域 + domain-aware 基建）** | 主检索路径，但本次只消费 medical 图 |
| `general_task_service.py` `_exec_search_kb` | `search_kb_hybrid()` | **是（general 域首要消费者）** | 唯一可达 general 请求域的入口，改动量极小 |
| `pre_retrieve_kb.py` | `search_kb_hybrid()` | **否（Phase 2）** | 独立预取入口 |

### 1.2 request_domain 的可达来源定义

| 入口 | skill profile | request_domain | 来源逻辑 |
|------|--------------|----------------|----------|
| `retrieve_evidence.py` | `medical_strict`（唯一允许） | `"medical"` | 硬编码：review pipeline = medical |
| `general_task_service.py` | `general_flexible`（唯一允许） | `"general"` | 硬编码：general task pipeline = general |

**不需要动态推导 request_domain——两个入口各自有唯一确定的 profile。**

### 1.3 retrieve_evidence.py 的改造范围

```python
# retrieve_evidence.py 中：
# request_domain 不需要推导，review pipeline 恒为 medical
request_domain = "medical"
general_mode = "off"  # review pipeline 不消费 general 图

if get_settings().feature_linearrag and f_kb_doc_ids:
    f_kb_hits, _lr_meta = search_kb_linearrag_with_meta(
        query=query,
        doc_ids=f_kb_doc_ids,
        top_k=40,
        domain=request_domain,   # 新增：传入 domain
        mode="live",             # 新增：medical 恒为 live
        conn=conn,               # 新增：分桶需要 DB
    )
    # ... 其余不变
```

**本次 retrieve_evidence.py 的改动只是传递 domain 参数——行为与现有完全一致（medical only）。**

### 1.4 general_task_service.py 的改造

```python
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

        if s.feature_linearrag and general_mode in ("live", "shadow"):
            hits, _lr_meta = search_kb_linearrag_with_meta(
                query=query,
                doc_ids=bound_doc_ids,
                top_k=top_k,
                domain="general",
                mode=general_mode,
                conn=conn,
            )
        else:
            hits = search_kb_hybrid(query=query, doc_ids=bound_doc_ids, top_k=top_k)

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
    except Exception as exc:  # noqa: BLE001
        return _json.dumps({"error": f"检索失败: {exc}"}, ensure_ascii=False)
```

**改动量：~15 行。** `conn` 和 `skill_id` 已在外层闭包中可用。

### 1.5 E2E 验证路径

```
general_flexible skill + 绑定 KB 文档
  → backfill --domain=general 构建通用图谱
  → POST /general-tasks 创建任务
  → Deep Agent 调用 search_skill_kb 工具
  → _exec_search_kb 走 LinearRAG general 路径
  → graph+hybrid 融合返回结果
```

---

## 二、graph_ready 条件统一（P1 闭环）

### 2.1 问题

v4 总汇写 `graph_status='success' AND graph_entity_count > 0`，但 `_resolve_retrieval_domains()` 示例代码只查了 `graph_entity_count > 0`，漏了 `graph_status` 条件。

### 2.2 graph_ready 正式合同

**graph_ready ≡ `graph_status = 'success' AND graph_entity_count > 0`**

在所有使用点统一：

```python
# 常量定义（放在 trigraph_orchestrator.py 或 ner_strategy.py 中）
GRAPH_READY_WHERE = "graph_status = 'success' AND graph_entity_count > 0"
```

### 2.3 _resolve_retrieval_domains（修正后）

```python
def _resolve_retrieval_domains(
    conn, doc_ids: list[str], request_domain: str,
) -> tuple[list[str], list[str]]:
    """将文档分为 graph-eligible 和 hybrid-only 两组。

    graph-eligible 条件：
    1. graph_status = 'success'（排除 failed/disabled/pending）
    2. graph_entity_count > 0（排除空图/sentinel）
    3. normalized(graph_domain) == request_domain（domain 严格匹配）
    """
    rows = fetch_all(conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain, "
        "       graph_status, graph_entity_count "
        "FROM kb_documents WHERE doc_id = ANY(%s)",
        (doc_ids,))

    graph_doc_ids = []
    hybrid_doc_ids = []
    known = set()
    for r in rows:
        known.add(r["doc_id"])
        effective_domain = _normalize_domain(r["domain"])
        if (r["graph_status"] == "success"
                and (r.get("graph_entity_count") or 0) > 0
                and effective_domain == request_domain):
            graph_doc_ids.append(r["doc_id"])
        else:
            hybrid_doc_ids.append(r["doc_id"])

    # 未在 kb_documents 中的 doc_id → hybrid
    for d in doc_ids:
        if d not in known:
            hybrid_doc_ids.append(d)

    return graph_doc_ids, hybrid_doc_ids
```

### 2.4 graph_status 与 graph_entity_count 的维护规则

| 事件 | graph_status | graph_entity_count | 说明 |
|------|---|---|---|
| 构图成功，实体 > 0 | `success` | 实际实体数 | 正常 |
| 构图成功，实体 = 0 | `success` | `0` | graph_ready = false |
| 构图失败 | `failed` | `0`（重置） | 失败时必须归零 |
| 手动禁用 | `disabled` | 保留原值 | 不归零，重新启用时不需重建 |
| 跳过（不符合资格） | `skipped` | `0` | 从未构建 |
| 重新构图 | 按结果更新 | 按结果更新 | 覆盖旧值 |

**关键规则：`graph_status` 转为 `failed` 时，`graph_entity_count` 必须归零。** 这保证即使因为竞态条件导致 status 和 count 不一致，graph_ready 双条件也能正确排除。

对应 `_update_graph_status` 实现：

```python
def _update_graph_status(conn, doc_id, status, *, domain=None, entity_count=None):
    if status == "failed":
        entity_count = 0  # 强制归零
    fields = ["graph_status = %s"]
    params = [status]
    if domain is not None:
        fields.append("graph_domain = %s")
        params.append(domain)
    if entity_count is not None:
        fields.append("graph_entity_count = %s")
        params.append(entity_count)
    if status == "success":
        fields.append("graph_built_at = NOW()")
        fields.append("graph_domain_stale = FALSE")  # 成功构图重置 stale
    params.append(doc_id)
    execute(conn,
        f"UPDATE kb_documents SET {', '.join(fields)} WHERE doc_id = %s",
        tuple(params))
```

---

## 三、no-binding 文档的 expected-domain 语义（P1 闭环）

### 3.1 问题

`_infer_domain_from_bindings()` 在无活跃 binding 时会落到 `return "general"`（默认值），导致无绑定的旧 medical 文档被误标 stale。

### 3.2 冻结规则：无绑定 → None → 跳过 stale 判定

```python
def _infer_domain_from_bindings(conn, doc_id: str) -> str | None:
    """从文档的所有活跃绑定推断目标域。

    Returns:
        "medical" — 至少一个 medical_strict 绑定
        "general" — 有绑定但无 medical_strict
        None — 无活跃绑定（无法推断）
    """
    rows = fetch_all(conn,
        "SELECT DISTINCT s.execution_profile "
        "FROM skill_kb_bindings skb "
        "JOIN skills s ON s.skill_id = skb.skill_id "
        "WHERE skb.doc_id = %s AND skb.enabled IS TRUE",
        (doc_id,))

    if not rows:
        return None  # 无活跃绑定，无法推断

    profiles = {r["execution_profile"] for r in rows}
    if "medical_strict" in profiles:
        return "medical"
    return "general"
```

### 3.3 drift checker / scan-stale / readiness 的统一处理

```python
def _check_graph_domain_drift(conn, doc_id: str) -> None:
    """绑定变化后检查 graph_domain 漂移。"""
    if not get_settings().feature_linearrag_general_enabled:
        return

    current = fetch_one(conn,
        "SELECT graph_domain, graph_status FROM kb_documents WHERE doc_id = %s",
        (doc_id,))
    if not current or current["graph_status"] not in ("success", "failed"):
        return

    expected = _infer_domain_from_bindings(conn, doc_id)
    if expected is None:
        # 无活跃绑定 → 不做 stale 判定，不改现有标记
        return

    actual = _normalize_domain(current["graph_domain"])
    if expected != actual:
        execute(conn,
            "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
            (doc_id,))
        logger.info("graph_domain drift: doc=%s actual=%s expected=%s", doc_id, actual, expected)
    elif current.get("graph_domain_stale"):
        # expected == actual 但之前标了 stale → 回正
        execute(conn,
            "UPDATE kb_documents SET graph_domain_stale = FALSE WHERE doc_id = %s",
            (doc_id,))
```

**scan-stale 同理：**

```python
def scan_stale_domains(conn) -> dict:
    rows = fetch_all(conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain "
        "FROM kb_documents "
        "WHERE graph_status = 'success' AND graph_entity_count > 0",
        ())
    marked_stale = 0
    cleared_stale = 0
    skipped_no_binding = 0
    for r in rows:
        expected = _infer_domain_from_bindings(conn, r["doc_id"])
        if expected is None:
            skipped_no_binding += 1
            continue
        actual = _normalize_domain(r["domain"])
        if expected != actual:
            execute(conn,
                "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
                (r["doc_id"],))
            marked_stale += 1
        else:
            execute(conn,
                "UPDATE kb_documents SET graph_domain_stale = FALSE WHERE doc_id = %s",
                (r["doc_id"],))
            cleared_stale += 1
    return {
        "scanned": len(rows),
        "marked_stale": marked_stale,
        "cleared_stale": cleared_stale,
        "skipped_no_binding": skipped_no_binding,
    }
```

**readiness 同理：** `check_general_readiness()` 的 stale 统计只计入有活跃绑定的文档。

---

## 四、stale 回正逻辑（P2 闭环）

### 4.1 问题

v4 的 stale 是单向置位——只有 `SET TRUE`，没有清除路径。

### 4.2 冻结规则：stale 对称更新

stale 的更新逻辑改为 `graph_domain_stale = (expected != actual)`：

**触发点 1：绑定变化后的 `_check_graph_domain_drift()`** — 见第三章，已包含回正逻辑。

**触发点 2：构图成功后** — `_update_graph_status()` 在 `status='success'` 时自动 `SET graph_domain_stale = FALSE`（见第二章 2.4）。

**触发点 3：scan-stale** — 对称更新（见第三章）。

**结果：** stale 标记不会粘住，管理面的 stale 数能真实反映当前状态。

---

## 五、Phase 3 预留文案修正（P2 闭环）

### 5.1 问题

v4 写"给 `trigraph_entities` 加 domain 列"低估了双图谱改造面。

### 5.2 修正：列出全部受影响对象

**Phase 3（双图谱构建，仅当 mixed-profile 占比 > 5% 时评估）需要改造的对象：**

| 对象 | 改造内容 |
|------|---------|
| `trigraph_entities` 表 | 加 `domain` 列，支持同一 doc_id 下多域实体 |
| `trigraph_contain_edges` 表 | 加 `domain` 列，按域隔离 chunk→entity 边 |
| `trigraph_mention_edges` 表 | 加 `domain` 列，按域隔离 entity→entity 共现边 |
| `trigraph_builder.py` | 支持对同一 doc_id 按不同域分别构建，不互相覆盖 |
| `entity_activation.py` | 激活查询加 `domain` 条件过滤 |
| `passage_retrieval` | 段落检索加 `domain` 条件过滤 |
| `backfill.py` | 支持对同一文档追加不同域的图谱 |
| `kb_documents.graph_domain` | 改为多值或拆为关联表 |

**预估工作量：比 Phase 1 更大，是一个独立项目。当前不做。**

---

## 六、以下章节从 v4 带入（无修改或仅微调）

### 6.1 graph_domain 来源定义（v3-v4，保持不变）

- graph_domain 是文档固有属性，构图时锁定
- 绑定变化后 `_check_graph_domain_drift` 标记 stale（现含回正）
- `_infer_domain_from_bindings`：medical_strict 优先，无绑定返回 None

### 6.2 发布控制面（v3-v4，保持不变）

- `feature_linearrag_general_enabled: bool`（默认 false）
- `linearrag_general_mode: str`（off / shadow / live，默认 off）
- `linearrag_general_skill_allowlist: str`（默认空=全量）

### 6.3 graph_ready 定义（v4 + 本轮统一）

- `graph_status = 'success' AND graph_entity_count > 0`
- `graph_status = 'failed'` 时 `graph_entity_count` 强制归零

### 6.4 mixed-profile 策略（v4，保持不变）

- 单文档单图谱，domain 严格匹配
- 不匹配走 hybrid 兜底
- Phase 3 预留双图谱

### 6.5 allowlist 多 skill 语义（v4，保持不变）

- 接受 `skill_ids` 列表 + `kb_scope`
- ANY match + fallback=off + 空 skill_ids=off

### 6.6 统一实体契约（v4，保持不变）

- `NerEntity(text, type, start, end)` NamedTuple，与 `MedicalEntity` 字段完全兼容
- `MedicalNerStrategy` 纯委托返回原始对象
- 下游代码零改动

### 6.7 shadow trace（v4，保持不变）

- 检索层产出 `meta["linearrag_general_shadow"]`
- `retrieve_evidence.py` / `_exec_search_kb` 各自负责把 shadow 数据写入各自的 trace/log

### 6.8 配置校验（v4，保持不变）

- `_validate_linearrag_general()` 在 `get_settings()` 末尾调用
- jieba lazy 校验在 `GeneralNerStrategy.__init__`

### 6.9 域版本归一化（v4，保持不变）

- `_normalize_domain()` 将 `general_v*` → `general`

### 6.10 延迟阈值（v4，保持不变）

- 评测 gate：P95 overhead ≤ 200ms
- 生产回滚：P95 overhead > 500ms

### 6.11 依赖交付（v4，保持不变）

- jieba 必须依赖
- spaCy 可选依赖（nlp extras）

---

## 七、数据模型冻结（总汇）

### 7.1 kb_documents 新增列

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL,
  ADD COLUMN graph_domain_stale BOOLEAN DEFAULT FALSE,
  ADD COLUMN graph_entity_count INTEGER DEFAULT 0;
```

### 7.2 config.py 新增字段

```python
feature_linearrag_general_enabled: bool    # FEATURE_LINEARRAG_GENERAL, 默认 false
linearrag_general_mode: str                # LINEARRAG_GENERAL_MODE, 默认 "off"
linearrag_general_skill_allowlist: str     # LINEARRAG_GENERAL_SKILL_ALLOWLIST, 默认 ""
```

### 7.3 新文件

| 文件 | 内容 |
|------|------|
| `backend/app/services/trigraph_orchestrator.py` | `maybe_build_trigraph` / `_infer_domain_from_bindings` / `_check_graph_domain_drift` / `_update_graph_status` / `scan_stale_domains` / `check_general_readiness` |
| `backend/app/retrieval/linearrag/ner_strategy.py` | `NerEntity` / `NerStrategy` Protocol / `get_ner_strategy()` / `MedicalNerStrategy` / `GeneralNerStrategy` / `_normalize_domain()` / `_is_meaningful()` / `_GENERAL_STOPWORDS` |

---

## 八、函数签名冻结（总汇）

### 8.1 RouterDecision

```python
@dataclass(frozen=True)
class RouterDecision:
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
    domain: str = "medical"  # 新增
```

### 8.2 should_use_linearrag

```python
def should_use_linearrag(
    query: str,
    query_entities: list[MedicalEntity],
    *,
    domain: str = "medical",
    has_trigraph_data: bool = False,
) -> RouterDecision:
```

### 8.3 search_kb_linearrag_with_meta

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

### 8.4 activate_entities

```python
def activate_entities(
    conn,
    *,
    query: str,
    doc_ids: list[str],
    max_rounds: int = 4,
    activation_threshold: float = 0.5,
    domain: str = "medical",
) -> tuple[dict[str, float], str | None]:
```

### 8.5 build_trigraph_for_document

现有签名 + `domain: str = "medical"`。

### 8.6 _get_linearrag_general_mode

```python
def _get_linearrag_general_mode(
    skill_ids: list[str],
    kb_scope: str,
) -> str:
    """off / shadow / live。ANY match + fallback=off + 空ids=off。"""
```

### 8.7 _resolve_retrieval_domains

```python
def _resolve_retrieval_domains(
    conn,
    doc_ids: list[str],
    request_domain: str,
) -> tuple[list[str], list[str]]:
    """返回 (graph_doc_ids, hybrid_doc_ids)。"""
```

### 8.8 _dedupe_merge_graph_hybrid

```python
def _dedupe_merge_graph_hybrid(
    graph_hits: list[dict],
    hybrid_hits: list[dict],
    *,
    max_total: int,
) -> list[dict]:
```

### 8.9 NerEntity / NerStrategy / get_ner_strategy / _normalize_domain

见 v4 第三章 + 第七章，不变。

---

## 九、实施阶段划分

### Stage 0：数据模型 + 基建（~2 天）

| 步骤 | 内容 |
|------|------|
| 0.1 | DB migration：`kb_documents` 加 3 列 |
| 0.2 | `config.py`：加 3 配置项 + `_validate_linearrag_general()` |
| 0.3 | `trigraph_orchestrator.py` 新建（含 stale 回正逻辑、no-binding 处理） |
| 0.4 | `kb_worker.py` 改为调用 `maybe_build_trigraph()` |
| 0.5 | `kb_service.py` 改为调用 `maybe_build_trigraph()` + 绑定变化后 `_check_graph_domain_drift()` |
| 0.6 | `pyproject.toml` 加 jieba + nlp extras |
| 0.7 | 回归：现有 `test_linearrag` 全通过 |

### Stage 1：NER 抽象 + General 策略（~2 天）

| 步骤 | 内容 |
|------|------|
| 1.1 | `ner_strategy.py` 新建：`NerEntity(NamedTuple)` + `NerStrategy(Protocol)` + `get_ner_strategy()` + `_normalize_domain()` |
| 1.2 | `MedicalNerStrategy`（纯委托返回原始 MedicalEntity） |
| 1.3 | `GeneralNerStrategy`（jieba + spaCy + n-gram） |
| 1.4 | 单元测试 T-G1 ~ T-G3 |

### Stage 2：Builder + Router + Activation 领域化（~2 天）

| 步骤 | 内容 |
|------|------|
| 2.1 | `trigraph_builder.py` 加 `domain` 参数 |
| 2.2 | `query_router.py`：RouterDecision + domain + has_trigraph_data + general 门控 |
| 2.3 | `entity_activation.py` 加 `domain`，general 跳过药物规范化 |
| 2.4 | `should_build_trigraph` 加 general 分支 |
| 2.5 | 单元测试 T-G4 ~ T-G11 |

### Stage 3：检索集成 + 两入口接入 + 可观测（~3 天）

| 步骤 | 内容 |
|------|------|
| 3.1 | `pg_qdrant_stack.py`：签名扩展 + `_resolve_retrieval_domains` + `_dedupe_merge_graph_hybrid` + shadow trace 产出 |
| 3.2 | `retrieve_evidence.py`：传入 `domain="medical"` + `mode="live"`（行为不变） |
| 3.3 | `general_task_service.py`：`_exec_search_kb` 条件调用 `search_kb_linearrag_with_meta`（general 域首要消费者） |
| 3.4 | `_get_linearrag_general_mode()` 实现（含多 skill / fallback 语义） |
| 3.5 | `library_file_service.py` 输出扩展 |
| 3.6 | `backfill.py`：`--domain` + `--fix-entity-count` + `--scan-stale` |
| 3.7 | readiness 端点 |
| 3.8 | 集成/E2E 测试 T-G12 ~ T-G38 |

### Stage 4：评测 + 灰度（~2 天）

| 步骤 | 内容 |
|------|------|
| 4.1 | General gold set |
| 4.2 | 评测脚本 + gate |
| 4.3 | 灰度文档 |

**总预估：~9-11 天**

---

## 十、测试矩阵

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
| T-G15 | _resolve_retrieval_domains：domain 匹配 + graph_ready 才进 graph | 单元 |
| T-G16 | _resolve_retrieval_domains：domain 不匹配 → hybrid | 单元 |
| T-G17 | _resolve_retrieval_domains：graph_status=failed + entity_count>0 → hybrid | 单元 |
| T-G18 | graph_domain=NULL 视为 medical | 兼容 |
| T-G19 | E2E general：general_task → _exec_search_kb → LinearRAG general → 融合 | E2E |
| T-G20 | retrieve_evidence domain=medical 行为不变 | 回归 |
| T-G21 | mode=off → 纯 hybrid | 行为 |
| T-G22 | noisy query 不误触发 graph | 负例 |
| T-G23 | jieba 缺失 + GeneralNerStrategy → ImportError | 异常 |
| T-G24 | 旧图 + GENERAL=true → 旧文档走 medical | 兼容 |
| T-G25 | backfill --domain=general 构建 + 写入 graph_domain | CLI |
| T-G26 | 绑定变化后 drift 标记 stale | 单元 |
| T-G27 | 绑定变回后 drift 回正 stale=FALSE | 单元 |
| T-G28 | 无绑定文档 drift 跳过（不标 stale） | 单元 |
| T-G29 | mode=shadow 返回 hybrid + meta 含 shadow 数据 | 行为 |
| T-G30 | allowlist ANY match 语义 | 单元 |
| T-G31 | allowlist + fallback scope → off | 单元 |
| T-G32 | allowlist + 空 skill_ids → off | 单元 |
| T-G33 | _infer_domain_from_bindings：medical_strict 优先 | 单元 |
| T-G34 | _infer_domain_from_bindings：无绑定 → None | 单元 |
| T-G35 | backfill --fix-entity-count 回填 | CLI |
| T-G36 | backfill --scan-stale 标记+回正+跳过无绑定 | CLI |
| T-G37 | check_general_readiness 覆盖率 | 单元 |
| T-G38 | config 校验：非法 mode 报错 | 异常 |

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

## 十一、灰度与回滚

### 发布顺序

```
Stage 0-3 合并 → LINEARRAG_GENERAL_MODE=shadow
  ↓ 收集 ≥1 周 shadow 数据（通过 general_task 入口）
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=目标 general skill
  ↓ 验证无退化
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=空
```

### 回滚条件

| 条件 | 阈值 | 动作 |
|------|------|------|
| general route FP rate | > 25% | mode=off |
| P95 latency overhead | > 500ms | mode=off |
| 任何 medical 指标退化 | — | mode=off |

---

## 十二、关键文件清单

| 文件 | 操作 | Stage |
|------|------|-------|
| `backend/app/core/database_pg.py` | 加 3 列 | 0 |
| `backend/app/core/config.py` | 加 3 配置 + 校验 | 0 |
| `backend/app/services/trigraph_orchestrator.py` | **新建** | 0 |
| `backend/app/kb_worker.py` | 改调 `maybe_build_trigraph` | 0 |
| `backend/app/services/kb_service.py` | 改调 + drift 检测（含回正） | 0 |
| `backend/app/services/ingest_service.py` | general 分支 | 0 |
| `backend/pyproject.toml` | jieba + nlp extras | 0 |
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建** | 1 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain | 2 |
| `backend/app/retrieval/linearrag/query_router.py` | RouterDecision + domain + general 门控 | 2 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain | 2 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 签名扩展 + 分桶 + 融合 + shadow | 3 |
| `backend/app/graph/nodes/retrieve_evidence.py` | 传 domain="medical" + mode="live" | 3 |
| `backend/app/services/general_task_service.py` | `_exec_search_kb` 条件调用 LinearRAG general | 3 |
| `backend/app/services/library_file_service.py` | 输出扩展 | 3 |
| `backend/app/retrieval/linearrag/backfill.py` | --domain + --fix-entity-count + --scan-stale | 3 |
| `backend/tests/unit/test_linearrag_general.py` | **新建** T-G1~T-G38 | 1-3 |
| `backend/tests/eval/eval_linearrag_general.py` | **新建** | 4 |

### Phase 2（后续）

| 文件 | 说明 |
|------|------|
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 接入 general LinearRAG |

### Phase 3（仅当 mixed-profile > 5%）

全链路 domain-scoped 图谱（见第五章详细清单）。

---

## 十三、风险分析（v5 修订）

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托；T-G2 identity 验证 |
| 通用 NER 质量 | Graph+Hybrid 融合；评测 gate |
| 性能 | 两级阈值：200ms gate + 500ms 回滚 |
| mixed-profile | 严格 domain 匹配；不匹配走 hybrid |
| 旧数据 | NULL→medical + backfill --fix-entity-count |
| 绑定漂移 | stale 对称更新 + no-binding 跳过 + --scan-stale |
| general 不可达 | **已修正：general_task_service 纳入 scope** |
| 依赖缺失 | jieba lazy 校验；spaCy 可选降级 |
| 域版本 | _normalize_domain 归一化 |
| 多 skill allowlist | ANY match + fallback=off |
| graph_ready 一致性 | `graph_status='success' AND entity_count>0`；failed 时归零 |

---

## 十四、v4→v5 变更追溯

| v4 问题 | v5 修正 |
|---------|---------|
| retrieve_evidence 内无 general 可达来源（P0） | 扩展 scope 纳入 `general_task_service.py._exec_search_kb` 作为 general 首要消费者 |
| _resolve_retrieval_domains 漏 graph_status 条件 | 统一为 `graph_status='success' AND graph_entity_count>0`；failed 时 entity_count 归零 |
| 无绑定文档被误标 stale | `_infer_domain_from_bindings` 无绑定返回 None，drift/scan 跳过 |
| stale 单向置位不回正 | 对称更新：expected==actual 时清 stale；构图成功时清 stale |
| Phase 3 预留低估改造面 | 列出全部受影响对象（3 表 + builder + activation + retrieval + backfill + kb_documents） |
