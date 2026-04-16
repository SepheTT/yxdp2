# LinearRAG 通用化改造计划 v3（第二次修订）

> 状态：**待确认**
> 创建时间：2026-03-21
> 基于：v2 方案 + Codex 第二轮评审全量修订

---

## Context

v2 修复了 v1 的 5P0+5P1，但评审发现新的核心设计缺陷：`graph_domain` 依附于可变绑定状态却无失效/重建机制；灰度控制面停留在概念层；`graph_status='success'` 不能代表"有可用图"；启用前置条件太弱。

本 v3 按评审建议的修订顺序重写，先闭环数据模型，再冻结控制面和接口契约。

---

## 修订顺序（严格按评审建议）

1. graph_domain 来源定义 + 绑定变化后的失效/重建 + 多 profile 同 doc 规则
2. 发布控制面冻结：enabled / mode / skill allowlist
3. "graph_ready" 状态定义：空图、sentinel、旧图的分桶规则
4. 可观测面：graph_domain、shadow 对比数据、覆盖率
5. 函数签名统一、测试矩阵、部署说明

---

## 一、graph_domain 来源定义（P0 闭环）

### 1.1 核心决策：graph_domain 是文档固有属性，不随绑定实时推导

v2 的 `_resolve_document_domain()` 在构图时从当前绑定推导域——但绑定是可变的（`bind_existing_doc` / `update_binding` / `delete_binding` 都可随时改），图谱一旦构建就是静态的。这导致 graph_domain 与图谱实际内容不一致。

**v3 策略：graph_domain 只在构图时确定并持久化，之后就是文档的固有属性。绑定变化不自动触发重建。**

理由：
- 图谱内容由 NER 策略决定，NER 策略由 domain 决定，domain 在构图时锁定
- 如果绑定变了导致"应该用的 domain"变了，正确做法是显式重建图谱，而不是悄悄改 graph_domain
- 自动重建风险太高（构图耗时、可能失败），需要人工决策

### 1.2 绑定变化后的失效与重建机制

**绑定变化时的处理规则：**

```python
# kb_service.py 中 bind_existing_doc / update_binding / delete_binding 之后：
def _check_graph_domain_drift(conn, doc_id: str) -> None:
    """检查绑定变化是否导致 graph_domain 与预期不一致。"""
    if not get_settings().feature_linearrag_general_enabled:
        return

    current = fetch_one(conn,
        "SELECT graph_domain, graph_status FROM kb_documents WHERE doc_id = %s",
        (doc_id,))
    if not current or current["graph_status"] not in ("success", "failed"):
        return

    expected = _infer_domain_from_bindings(conn, doc_id)
    actual = current["graph_domain"] or "medical"  # NULL = legacy medical

    if expected != actual:
        # 标记为 stale，不自动重建
        execute(conn,
            "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
            (doc_id,))
        logger.info(
            "graph_domain drift detected for doc %s: actual=%s expected=%s, marked stale",
            doc_id, actual, expected)
```

**stale 标记的语义：**
- `graph_domain_stale = TRUE`：图谱仍可用于检索（不阻塞），但管理面会提示"图谱域与当前绑定不一致，建议重建"
- 运维可通过 backfill CLI 或管理面手动触发重建
- 不自动重建的理由：构图是重操作，且域变化可能是临时绑定调整

**数据模型变更：**

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL,
  ADD COLUMN graph_domain_stale BOOLEAN DEFAULT FALSE;
```

对应 `database_pg.py`：
```python
Column("graph_domain", String, nullable=True),       # 构图时锁定的域
Column("graph_domain_stale", Boolean, default=False), # 绑定变化导致域不一致
```

### 1.3 多 profile 同 doc 的正式规则

**场景：** 同一文档 `doc_id=D1` 同时被 `skill_A`（execution_profile=medical_strict）和 `skill_B`（execution_profile=general_flexible）绑定。

**规则：单文档单图谱，domain 由首次构图时的绑定决定。**

推导函数 `_infer_domain_from_bindings()`：

```python
def _infer_domain_from_bindings(conn, doc_id: str) -> str:
    """从文档的所有活跃绑定推断目标域。medical_strict 优先。"""
    rows = fetch_all(conn,
        "SELECT DISTINCT s.execution_profile "
        "FROM skill_kb_bindings skb "
        "JOIN skills s ON s.skill_id = skb.skill_id "
        "WHERE skb.doc_id = %s AND skb.enabled IS TRUE",
        (doc_id,))
    profiles = {r["execution_profile"] for r in rows}

    # medical_strict 优先：只要有一个 medical binding，就走 medical
    if "medical_strict" in profiles:
        return "medical"
    return "general"
```

**设计理由：**
- medical_strict 优先是因为医学域 NER 有字典加持，质量更高
- 如果文档同时服务两类 skill，用 medical NER 构的图在 general 查询中也能用（实体是超集）
- 反过来 general NER 可能漏掉药物/疾病实体，对 medical skill 是质量损失
- 这个规则很少命中（实际上同一文档极少跨域绑定），但必须有明确定义

### 1.4 旧图兼容策略（不变，补充 stale 语义）

| 状态 | `graph_domain` | `graph_domain_stale` | `graph_status` | 行为 |
|------|---|---|---|---|
| 旧医学图（已构建） | NULL | FALSE | success | 视为 medical 域 |
| 旧未构建 | NULL | FALSE | pending/skipped | 不变 |
| 新医学图 | medical | FALSE | success | 正常 medical 查询 |
| 新通用图 | general | FALSE | success | 正常 general 查询 |
| 绑定变化后 | medical | TRUE | success | 可用但提示 stale |

**规则：`graph_domain IS NULL` 一律按 medical 处理，`graph_domain_stale` 不影响检索路由。**

---

## 二、发布控制面冻结（P1 闭环）

### 2.1 问题

v2 说 `FEATURE_LINEARRAG_GENERAL` 是布尔值，但又要求 `shadow` 模式和"仅指定 skill"灰度。当前 `config.py` 所有 feature flag 都是 `bool`（`feature_linearrag`、`feature_general_engine` 等），布尔值无法承载三态。

### 2.2 配置合同

新增 3 个配置项，不修改现有 `feature_linearrag` 的类型：

```python
# config.py 新增字段
feature_linearrag_general_enabled: bool = False     # 总开关
linearrag_general_mode: str = "off"                  # off | shadow | live
linearrag_general_skill_allowlist: str = ""          # 逗号分隔 skill_id，空=全量
```

**三者关系：**

```
feature_linearrag_general_enabled = false → 一切不生效（构图仍用 medical）
feature_linearrag_general_enabled = true:
  mode = "off"    → 等效 enabled=false（安全阀）
  mode = "shadow" → 构图执行，检索时 graph 路径运行但不影响返回，对比数据写 retrieval_trace
  mode = "live"   → 正式生效
  skill_allowlist = "" → 全量
  skill_allowlist = "skill_xxx,skill_yyy" → 只对这些 skill 生效
```

**环境变量映射：**

```bash
FEATURE_LINEARRAG_GENERAL=true          # enabled
LINEARRAG_GENERAL_MODE=shadow           # mode
LINEARRAG_GENERAL_SKILL_ALLOWLIST=      # 空=全量
```

**config.py 加载逻辑：**

```python
feature_linearrag_general_enabled=os.getenv(
    "FEATURE_LINEARRAG_GENERAL", "false"
).lower() in {"1", "true", "yes", "on"},
linearrag_general_mode=os.getenv("LINEARRAG_GENERAL_MODE", "off"),
linearrag_general_skill_allowlist=os.getenv("LINEARRAG_GENERAL_SKILL_ALLOWLIST", ""),
```

**启动校验（`_validate_feature_flags` 中追加）：**

```python
if self.feature_linearrag_general_enabled:
    if self.linearrag_general_mode not in ("off", "shadow", "live"):
        raise ValueError(
            f"LINEARRAG_GENERAL_MODE must be off|shadow|live, got {self.linearrag_general_mode}")
    if not self.feature_linearrag:
        raise ValueError(
            "FEATURE_LINEARRAG_GENERAL requires FEATURE_LINEARRAG=true")
```

### 2.3 检索路径的模式判定

```python
def _get_linearrag_general_mode(skill_id: str | None) -> str:
    """返回当前请求应使用的 general 模式：off / shadow / live。"""
    s = get_settings()
    if not s.feature_linearrag_general_enabled:
        return "off"
    if s.linearrag_general_mode == "off":
        return "off"
    # skill allowlist 过滤
    if s.linearrag_general_skill_allowlist:
        allowed = {x.strip() for x in s.linearrag_general_skill_allowlist.split(",")}
        if skill_id and skill_id not in allowed:
            return "off"
    return s.linearrag_general_mode  # "shadow" or "live"
```

---

## 三、"graph_ready" 状态定义（P1 闭环）

### 3.1 问题

`graph_status='success'` 包含两类无用图：
- 0 实体图：`build_trigraph_for_document()` 在 `entity_map` 为空时返回 `{"entities": 0, ...}`（`trigraph_builder.py:60`），但仍可能被标记为 success
- sentinel 图：`BACKFILL_EMPTY_SENTINEL = "__backfill_empty__"`（`linearrag/__init__.py:3`）存在于 `trigraph_entities` 表中

### 3.2 graph_ready 定义

**不新增列——用查询条件组合表达：**

```python
def _is_graph_ready(conn, doc_id: str) -> bool:
    """判断文档是否有可用的非空图谱。"""
    row = fetch_one(conn,
        "SELECT graph_status FROM kb_documents WHERE doc_id = %s",
        (doc_id,))
    if not row or row["graph_status"] != "success":
        return False

    # 排除空图和 sentinel
    entity_count = fetch_one(conn,
        "SELECT COUNT(*) as cnt FROM trigraph_entities "
        "WHERE doc_id = %s AND entity_text != %s",
        (doc_id, BACKFILL_EMPTY_SENTINEL))
    return entity_count and entity_count["cnt"] > 0
```

**替代方案（轻量优化）：在构图完成时写入 `graph_entity_count`**

为避免分桶时逐 doc 查询 `trigraph_entities`，在 `kb_documents` 增加一个冗余列：

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_entity_count INTEGER DEFAULT 0;
```

构图完成时写入实际实体数。分桶查询改为：

```python
# _resolve_retrieval_domains 的 graph_ready 条件
"SELECT doc_id, COALESCE(graph_domain, 'medical') as domain "
"FROM kb_documents "
"WHERE doc_id = ANY(%s) "
"  AND graph_status = 'success' "
"  AND graph_entity_count > 0",
```

**选择轻量方案**——增加 `graph_entity_count` 列，在构图和分桶时都用它，避免 JOIN trigraph_entities。

### 3.3 has_trigraph_data 复用

Router 的 `has_trigraph_data` 参数也用 `graph_entity_count > 0` 判定，不再仅看 `graph_status`：

```python
has_trigraph = any(
    d["graph_status"] == "success" and d["graph_entity_count"] > 0
    for d in domain_bucket_docs
)
```

### 3.4 完整数据模型（冻结）

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL,
  ADD COLUMN graph_domain_stale BOOLEAN DEFAULT FALSE,
  ADD COLUMN graph_entity_count INTEGER DEFAULT 0;
```

对应 `database_pg.py`：

```python
Column("graph_domain", String, nullable=True),
Column("graph_domain_stale", Boolean, default=False),
Column("graph_entity_count", Integer, default=0),
```

**总共 3 列新增，不新建表。**

### 3.5 旧数据兼容

已有的 `graph_status='success'` 文档，`graph_entity_count` 默认为 0。需要一次性回填：

```python
# backfill 脚本中增加 --fix-entity-count 选项
def backfill_entity_counts(conn):
    """回填现有成功图谱的实体数。"""
    rows = fetch_all(conn,
        "SELECT doc_id, COUNT(*) as cnt FROM trigraph_entities "
        "WHERE entity_text != %s GROUP BY doc_id",
        (BACKFILL_EMPTY_SENTINEL,))
    for r in rows:
        execute(conn,
            "UPDATE kb_documents SET graph_entity_count = %s WHERE doc_id = %s",
            (r["cnt"], r["doc_id"]))
```

---

## 四、启用前置条件加强（P1 闭环）

### 4.1 问题

v2 只要求"至少 1 个 general 文档构图成功"，太弱。

### 4.2 面向目标范围的覆盖率

**启用前 readiness 检查（CLI / 管理面使用，不阻塞运行时）：**

```python
def check_general_readiness(conn, *, skill_ids: list[str] | None = None) -> dict:
    """检查 general 域的就绪状态。"""
    if skill_ids:
        # 灰度模式：检查指定 skill 绑定文档的覆盖率
        query = """
            SELECT
                COUNT(DISTINCT skb.doc_id) as total_bound,
                COUNT(DISTINCT CASE
                    WHEN kb.graph_domain = 'general'
                     AND kb.graph_status = 'success'
                     AND kb.graph_entity_count > 0
                    THEN skb.doc_id END) as general_ready,
                COUNT(DISTINCT CASE
                    WHEN kb.graph_domain_stale = TRUE
                    THEN skb.doc_id END) as stale
            FROM skill_kb_bindings skb
            JOIN kb_documents kb ON kb.doc_id = skb.doc_id
            WHERE skb.skill_id = ANY(%s) AND skb.enabled = TRUE
        """
        row = fetch_one(conn, query, (skill_ids,))
    else:
        # 全量模式
        query = """
            SELECT
                COUNT(*) as total,
                COUNT(CASE WHEN graph_domain = 'general'
                       AND graph_status = 'success'
                       AND graph_entity_count > 0 THEN 1 END) as general_ready,
                COUNT(CASE WHEN graph_domain_stale = TRUE THEN 1 END) as stale
            FROM kb_documents
            WHERE graph_status IN ('success', 'failed', 'pending')
        """
        row = fetch_one(conn, query, ())

    total = row["total_bound"] if skill_ids else row["total"]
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

**使用方式：**
- backfill 完成后自动打印
- 管理面提供查询入口
- 不阻塞运行时——运行时只看 mode 和 allowlist

---

## 五、可观测面（P1 闭环）

### 5.1 library_file_service.py 输出扩展

当前 `library_file_service.py:113` 的返回字段中只有 `graph_status`，需追加：

```python
# library_file_service.py 的 list 返回中增加
"graph_domain": r.get("graph_domain"),
"graph_domain_stale": bool(r.get("graph_domain_stale", False)),
"graph_entity_count": r.get("graph_entity_count", 0),
```

### 5.2 shadow 模式的 retrieval_trace 结构

`LINEARRAG_GENERAL_MODE=shadow` 时，检索路径同时执行 graph 和 hybrid，但只返回 hybrid 结果。对比数据写入 `retrieval_trace`：

```python
shadow_trace = {
    "linearrag_general_shadow": {
        "mode": "shadow",
        "domain": domain,
        "router_decision": {
            "use_linearrag": router_decision.use_linearrag,
            "reason": router_decision.reason,
        },
        "graph_hits_count": len(graph_hits) if router_decision.use_linearrag else 0,
        "hybrid_hits_count": len(hybrid_hits),
        "overlap_count": overlap_count,  # graph ∩ hybrid 的 chunk_id 交集大小
        "graph_unique_in_top10": graph_unique_top10,  # graph 独有且在 top-10 的数量
        "latency_graph_ms": graph_latency_ms,
        "latency_hybrid_ms": hybrid_latency_ms,
    }
}
```

**采样策略：**
- shadow 模式下每次检索都写 trace（不采样），因为 shadow 本身就是受控的灰度阶段
- trace 数据在 `retrieval_trace` JSON 字段中追加，不新增表
- 体积控制：只存计数和延迟，不存完整 hit 列表（避免 JSON 膨胀）

### 5.3 回填覆盖率查询 API

新增管理面端点（与 readiness 检查共用逻辑）：

```
GET /admin/linearrag/general/readiness?skill_ids=xxx,yyy
```

返回 `check_general_readiness()` 的结果。

### 5.4 灰度 rollout 必看指标

| 指标 | 来源 | 用途 |
|------|------|------|
| general_ready 文档数 | `check_general_readiness()` | 回填完成度 |
| stale 文档数 | 同上 | 绑定漂移监控 |
| shadow graph_hits_count 分布 | `retrieval_trace` | graph 路径质量 |
| shadow overlap_count 分布 | `retrieval_trace` | graph 与 hybrid 重合度 |
| shadow graph_unique_in_top10 | `retrieval_trace` | graph 独有增益 |
| shadow latency_graph_ms P95 | `retrieval_trace` | 延迟 overhead |

---

## 六、函数签名冻结（P2 闭环）

### 6.1 RouterDecision（兼容现有结构）

现有 `query_router.py:50`：

```python
@dataclass(frozen=True)
class RouterDecision:
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
```

**v3 扩展（新增字段，保持向后兼容）：**

```python
@dataclass(frozen=True)
class RouterDecision:
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
    domain: str = "medical"  # 新增：路由时使用的域
```

General 域路由返回时：
```python
RouterDecision(
    use_linearrag=True,
    reason="general_qualified",
    matched_keywords=[],
    has_drug=False,
    has_disease=False,
    domain="general",
)
```

### 6.2 search_kb_linearrag_with_meta（扩展签名）

现有 `pg_qdrant_stack.py:152`：

```python
def search_kb_linearrag_with_meta(
    *, query: str, doc_ids: list[str], top_k: int = 40
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
```

**v3 扩展：**

```python
def search_kb_linearrag_with_meta(
    *,
    query: str,
    doc_ids: list[str],
    top_k: int = 40,
    domain: str = "medical",             # 新增
    mode: str = "live",                   # 新增：off/shadow/live
    conn: Any = None,                     # 新增：分桶需要 DB 连接
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
```

- `domain="medical"` 时行为与现有完全一致
- `domain="general"` + `mode="live"` 时执行 graph+hybrid 融合
- `domain="general"` + `mode="shadow"` 时只返回 hybrid 结果，但将 graph 对比数据写入 meta

### 6.3 _merge_hybrid_hits（不改签名）

现有 `pg_qdrant_stack.py:27`：

```python
def _merge_hybrid_hits(
    lexical_hits: list[dict],
    semantic_hits: list[dict],
    *,
    top_k: int
) -> list[dict]:
```

这是 lexical+semantic 的 RRF 融合，**不是** general 域 graph+hybrid 的融合。

**v3 新增 general 融合函数（不改现有函数）：**

```python
def _dedupe_merge_graph_hybrid(
    graph_hits: list[dict],
    hybrid_hits: list[dict],
    *,
    max_total: int,
) -> list[dict]:
    """去重合并 graph 和 hybrid 结果。

    去重规则：按 chunk_id 去重，保留 score 更高的。
    排序规则：graph hits 在前（boost=1.1），hybrid hits 在后，各自按原 score 排序。
    """
```

### 6.4 NerStrategy Protocol

```python
from typing import Protocol, runtime_checkable

@runtime_checkable
class NerStrategy(Protocol):
    """NER 策略协议。"""
    def extract_entities(self, text: str) -> list[NerEntity]:
        """从文本中提取实体。"""
        ...

@dataclass
class NerEntity:
    """统一实体表示。"""
    text: str
    entity_type: str        # DRUG, DISEASE, PERSON, LOCATION, ORGANIZATION, CONCEPT, KEYWORD
    source: str             # "medical_dict", "jieba", "spacy", "ngram"
    span_start: int = -1    # 可选：字符偏移
    span_end: int = -1

def get_ner_strategy(domain: str) -> NerStrategy:
    if domain == "medical":
        return MedicalNerStrategy()
    elif domain == "general":
        return GeneralNerStrategy()
    raise ValueError(f"Unknown domain: {domain}")
```

### 6.5 MedicalNerStrategy（纯委托）

```python
class MedicalNerStrategy:
    """医学域 NER——委托给现有 extract_entities()。"""

    def extract_entities(self, text: str) -> list[NerEntity]:
        from .medical_ner import extract_entities as _medical_extract
        raw = _medical_extract(text)
        return [
            NerEntity(
                text=e["entity"],
                entity_type=e["type"],
                source="medical_dict",
            )
            for e in raw
        ]
```

### 6.6 trigraph_orchestrator 完整签名

```python
def maybe_build_trigraph(
    conn,
    *,
    doc_id: str,
    doc_type: str,
    chunk_count: int,
    is_skill_bound: bool,
) -> dict | None:
    """统一三图构建编排入口。

    Returns:
        构建结果 dict（如 {"entities": 12, "contain_edges": 45, ...}）
        或 None（跳过/禁用/失败）。

    Side effects:
        - 更新 kb_documents.graph_status
        - 更新 kb_documents.graph_domain（成功时）
        - 更新 kb_documents.graph_entity_count（成功时）
        - 更新 kb_documents.graph_domain_stale = FALSE（成功时重置）
    """
```

---

## 七、范围收敛（不变）

| 入口 | v3 是否纳入 | 理由 |
|------|------------|------|
| `retrieve_evidence.py` | **是** | 主检索路径 |
| `pre_retrieve_kb.py` | **否（Phase 2）** | 独立预取入口 |
| `general_task_service.py` | **否（Phase 2）** | Deep Agent 工具 |

---

## 八、路由门控（在 v2 基础上适配签名）

### 8.1 should_use_linearrag 扩展

```python
def should_use_linearrag(
    query: str,
    query_entities: list,           # 现有参数
    *,
    domain: str = "medical",        # 新增
    has_trigraph_data: bool = False, # 新增（仅 general 用）
) -> RouterDecision:
    if domain == "medical":
        # 完全不变：47 关键词 + DRUG/DISEASE 门控
        return _medical_route(query, query_entities)

    # general 域：多层门控
    if not has_trigraph_data:
        return RouterDecision(
            use_linearrag=False, reason="no_trigraph_data",
            matched_keywords=[], has_drug=False, has_disease=False,
            domain="general")

    # 门控 1：实体数量
    meaningful = [e for e in query_entities if _is_meaningful(e)]
    if len(meaningful) < 2:
        return RouterDecision(
            use_linearrag=False, reason="insufficient_entities",
            matched_keywords=[], has_drug=False, has_disease=False,
            domain="general")

    # 门控 2：查询长度
    if len(query.strip()) < 6:
        return RouterDecision(
            use_linearrag=False, reason="query_too_short",
            matched_keywords=[], has_drug=False, has_disease=False,
            domain="general")

    return RouterDecision(
        use_linearrag=True, reason="general_qualified",
        matched_keywords=[], has_drug=False, has_disease=False,
        domain="general")
```

### 8.2 实体质量过滤（冻结）

```python
_GENERAL_STOPWORDS = frozenset({
    "的", "了", "在", "是", "和", "与", "或", "为", "中", "有",
    "对", "及", "等", "到", "由", "从", "被", "把", "让", "向",
})

def _is_meaningful(entity) -> bool:
    """判断实体是否有意义（用于 general 域门控）。"""
    text = entity.text if hasattr(entity, "text") else entity.get("entity", "")
    if len(text) < 2:
        return False
    if text.isdigit():
        return False
    if all(c in string.punctuation for c in text):
        return False
    if text in _GENERAL_STOPWORDS:
        return False
    return True
```

---

## 九、混合绑定分桶（适配 graph_ready）

```python
def _resolve_retrieval_domains(conn, doc_ids: list[str]) -> dict[str, list[str]]:
    """按 graph_domain 分桶文档（仅含 graph_ready 的文档）。"""
    rows = fetch_all(conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain "
        "FROM kb_documents "
        "WHERE doc_id = ANY(%s) "
        "  AND graph_status = 'success' "
        "  AND graph_entity_count > 0",   # graph_ready 条件
        (doc_ids,))
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["domain"]].append(r["doc_id"])
    return dict(buckets)
```

没有 graph_ready 的文档自动走 hybrid 兜底——它们不出现在任何 bucket 中。

---

## 十、GeneralNerStrategy 规格（不变，从 v2 带入）

### 10.1 实体保留规则

```python
class GeneralNerStrategy:
    KEEP_POS = {"n", "nr", "ns", "nt", "nz", "vn", "an"}
    MIN_TOKEN_LEN = 2
    MAX_TOKEN_LEN = 12
    SPACY_TYPES = {"PERSON", "ORG", "GPE", "LOC", "EVENT", "PRODUCT", "WORK_OF_ART"}
    NGRAM_MIN = 2
    NGRAM_MAX = 4
    NGRAM_MIN_FREQ = 2
    STOPWORDS = _GENERAL_STOPWORDS  # 复用全局定义

    def extract_entities(self, text: str) -> list[NerEntity]:
        entities = []
        # Layer 1: jieba 分词 + POS 过滤
        entities.extend(self._jieba_extract(text))
        # Layer 2: spaCy NER（可选）
        entities.extend(self._spacy_extract(text))
        # Layer 3: n-gram 兜底（仅当 Layer 1+2 < 3 个实体）
        if len(entities) < 3:
            entities.extend(self._ngram_extract(text))
        # 去重 + 重叠裁决
        return self._resolve_overlaps(entities)
```

### 10.2 实体类型映射（不变）

| 来源 | entity_type |
|------|-------------|
| jieba POS nr | PERSON |
| jieba POS ns | LOCATION |
| jieba POS nt | ORGANIZATION |
| jieba POS n/nz/vn/an | CONCEPT |
| spaCy 各类型 | 对应标准类型 |
| n-gram | KEYWORD |

---

## 十一、graph_version 轻量预留（P2 修复）

v2 判定 graph_version 为过度设计——但 v3 已引入 shadow/live 两阶段和 NER 规格冻结，未来 NER 规则变动时需要区分"哪一代图"。

**最小预留：在 `graph_domain` 中编码策略版本。**

```
graph_domain 值空间：
  NULL          → legacy medical（v0）
  "medical"     → medical NER v1
  "general"     → general NER v1
  "general_v2"  → future: general NER v2（如果规则变更）
```

**不新增列，不引入 graph_version 表。** 只在文档中约定：如果未来 NER 策略变更需要重建图谱，通过新的 `graph_domain` 值区分。backfill 脚本可按旧域值筛选需要重建的文档。

---

## 十二、依赖交付（更新部署细节）

### 12.1 pyproject.toml

```toml
[project]
dependencies = [
    # ... 现有依赖 ...
    "jieba>=0.42",
]

[project.optional-dependencies]
nlp = [
    "spacy>=3.7",
]
```

### 12.2 Docker 镜像

现有 Dockerfile 位于 `backend/Dockerfile`。变更：

```dockerfile
# 在现有 pip install . 之后追加
# jieba 已在 dependencies 中，pip install . 会自动安装

# spaCy 可选安装（nlp extras）
RUN pip install ".[nlp]" && python -m spacy download zh_core_web_sm || true
```

**影响的镜像：** backend app 镜像 + arq worker 镜像（共用同一 Dockerfile）。

### 12.3 降级语义

| 组件 | 缺失时行为 |
|------|------------|
| jieba | `FEATURE_LINEARRAG_GENERAL=true` 时启动校验报错 |
| spacy | GeneralNerStrategy Layer 2 跳过，只用 jieba + n-gram |
| zh_core_web_sm | 同上 |

### 12.4 启动校验

```python
# config.py _validate_feature_flags 中
if self.feature_linearrag_general_enabled:
    try:
        import jieba  # noqa: F401
    except ImportError:
        raise ImportError(
            "FEATURE_LINEARRAG_GENERAL requires jieba. "
            "Install with: pip install jieba>=0.42")
```

---

## 十三、实施阶段划分

### Stage 0：数据模型 + 基建（~2 天）

| 步骤 | 内容 |
|------|------|
| 0.1 | DB migration：`kb_documents` 加 `graph_domain`、`graph_domain_stale`、`graph_entity_count` 三列 |
| 0.2 | `config.py` 加 `feature_linearrag_general_enabled`、`linearrag_general_mode`、`linearrag_general_skill_allowlist` + 启动校验 |
| 0.3 | `trigraph_orchestrator.py` 新建：`maybe_build_trigraph()` + `_infer_domain_from_bindings()` + `_update_graph_status()` |
| 0.4 | `kb_worker.py` 改为调用 `maybe_build_trigraph()`，删除内联逻辑 |
| 0.5 | `kb_service.py` 改为调用 `maybe_build_trigraph()`，删除内联逻辑 |
| 0.6 | `kb_service.py` 的 `bind_existing_doc` / `update_binding` / `delete_binding` 后追加 `_check_graph_domain_drift()` |
| 0.7 | `pyproject.toml` 加 jieba 依赖 |
| 0.8 | 回归：现有 `test_linearrag` 全通过 |

### Stage 1：NER 抽象 + General 策略（~2 天）

| 步骤 | 内容 |
|------|------|
| 1.1 | `ner_strategy.py` 新建：`NerStrategy` Protocol + `NerEntity` dataclass + `get_ner_strategy()` 工厂 |
| 1.2 | `MedicalNerStrategy` 实现（纯委托现有 `extract_entities`） |
| 1.3 | `GeneralNerStrategy` 实现（jieba + spaCy + n-gram，按规格冻结） |
| 1.4 | 单元测试 T-G1 ~ T-G3 |

### Stage 2：Builder + Router + Activation 领域化（~2 天）

| 步骤 | 内容 |
|------|------|
| 2.1 | `trigraph_builder.py` 加 `domain` 参数，调 `get_ner_strategy(domain)` |
| 2.2 | `query_router.py`：`RouterDecision` 加 `domain` 字段 + `should_use_linearrag` 加 `domain`/`has_trigraph_data` 参数 + general 多层门控 |
| 2.3 | `entity_activation.py` 加 `domain` 参数，general 域跳过药物规范化 |
| 2.4 | `should_build_trigraph` 在 `feature_linearrag_general_enabled=true` 时放开 doc_type 限制 |
| 2.5 | 单元测试 T-G4 ~ T-G11 |

### Stage 3：检索集成 + 融合 + 可观测（~3 天）

| 步骤 | 内容 |
|------|------|
| 3.1 | `pg_qdrant_stack.py`：`search_kb_linearrag_with_meta` 扩展签名 + `_dedupe_merge_graph_hybrid` + shadow trace 写入 |
| 3.2 | `_resolve_retrieval_domains()` 分桶函数（含 graph_ready 条件） |
| 3.3 | `retrieve_evidence.py`：`_get_linearrag_general_mode()` + 按桶调用 |
| 3.4 | `library_file_service.py` 输出扩展（graph_domain / stale / entity_count） |
| 3.5 | `backfill.py` 加 `--domain` 参数 + `--fix-entity-count` 选项 |
| 3.6 | 管理面 readiness 端点 `/admin/linearrag/general/readiness` |
| 3.7 | 集成/E2E 测试 T-G12 ~ T-G22 |

### Stage 4：评测 + 灰度（~2 天）

| 步骤 | 内容 |
|------|------|
| 4.1 | General gold set（≥30 query-doc 对） |
| 4.2 | 评测脚本 + gate |
| 4.3 | 灰度文档（rollout 顺序、回滚条件、必看指标） |

**总预估：~9-11 天**

---

## 十四、测试矩阵

### 回归测试（不变）
- `test_linearrag.py` T-L1 ~ T-L12, T-R5 全通过
- `test_linearrag_eval.py` NER 评测 + router 准确度全通过

### 新增测试

| 编号 | 场景 | 类型 |
|------|------|------|
| T-G1 | GeneralNerStrategy 从非医学中文提取实体，结果含正确 entity_type | 单元 |
| T-G2 | MedicalNerStrategy 输出与原 extract_entities 完全一致（逐条对比） | 回归 |
| T-G3 | spaCy 不可用时 GeneralNerStrategy graceful degrade（只用 jieba+ngram） | 单元 |
| T-G4 | Router general + has_trigraph + ≥2 meaningful entities → True | 单元 |
| T-G5 | Router general + has_trigraph + <2 meaningful entities → False | 单元 |
| T-G6 | Router general + 短查询（<6 字符）→ False | 单元 |
| T-G7 | Router medical 行为不变（回归） | 回归 |
| T-G8 | Builder domain=general 构建实体 + 写入 graph_entity_count | 单元 |
| T-G9 | Builder domain=medical 行为不变 | 回归 |
| T-G10 | should_build_trigraph + GENERAL=true 接受任何 doc_type | 单元 |
| T-G11 | should_build_trigraph + GENERAL=false 保持旧门控 | 回归 |
| T-G12 | maybe_build_trigraph 写入 graph_domain + graph_entity_count | 集成 |
| T-G13 | kb_worker.py 调用 maybe_build_trigraph（不再内联） | 集成 |
| T-G14 | _resolve_retrieval_domains 分桶正确 + 排除 entity_count=0 | 单元 |
| T-G15 | 混合绑定（medical + general 文档）→ 分桶检索 → 合并 | 集成 |
| T-G16 | graph_domain=NULL 旧图视为 medical | 兼容 |
| T-G17 | E2E general 域：构图 → 查询 → 激活 → 融合返回 | E2E |
| T-G18 | mode=off → 通用域查询走纯 hybrid | 行为 |
| T-G19 | noisy query（大量停用词）不误触发 graph | 负例 |
| T-G20 | jieba 缺失 + GENERAL=true → 启动报错 | 异常 |
| T-G21 | 旧图未回填 + GENERAL=true → 旧文档仍走 medical 路径 | 兼容 |
| T-G22 | backfill --domain=general 构建通用图 + 写入 graph_domain | CLI |
| T-G23 | 绑定变化后 _check_graph_domain_drift 标记 stale | 单元 |
| T-G24 | graph_entity_count=0 的文档不进入分桶 | 单元 |
| T-G25 | mode=shadow 时返回纯 hybrid 结果 + retrieval_trace 含 shadow 数据 | 行为 |
| T-G26 | skill_allowlist 过滤生效（allowlist 外的 skill 不走 general） | 单元 |
| T-G27 | _infer_domain_from_bindings：medical_strict 优先于 general | 单元 |
| T-G28 | backfill --fix-entity-count 正确回填旧文档 | CLI |
| T-G29 | check_general_readiness 返回正确覆盖率 | 单元 |
| T-G30 | config 启动校验：mode 非法值报错 | 异常 |

### 评测 Gate（不变）

| 指标 | 阈值 | 数据集 |
|------|------|--------|
| general route false-positive rate | ≤ 15% | general negative set（≥20 query） |
| general activation empty rate | ≤ 20% | general positive set（≥20 query） |
| general top-5 hit rate | ≥ 60% | general gold set（≥30 query-doc 对）|
| medical NER recall (DRUG) | ≥ 80% | 现有 gold set |
| medical NER recall (DISEASE) | ≥ 70% | 现有 gold set |
| medical router accuracy | ≥ 90% | 现有 gold set |

---

## 十五、灰度与回滚

### 发布顺序

```
Stage 0-3 合并 → LINEARRAG_GENERAL_MODE=shadow（打点不生效）
  ↓ 收集 ≥1 周 shadow 数据，验证 rollout 指标
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=目标skill（小流量）
  ↓ 验证无退化
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=空（全量）
```

### 回滚条件

任一条件触发即 `LINEARRAG_GENERAL_MODE=off`：
- general route false-positive rate > 25%
- retrieve_evidence P95 latency 增加 > 500ms
- 任何 medical 域指标退化

### 回滚后数据语义

- `graph_domain='general'` 的图谱数据保留，不删除
- 回滚只是 mode=off，检索不走 general graph 路径
- `graph_domain_stale` 标记保留，可用于下次启用前排查

---

## 十六、关键文件清单

| 文件 | 操作 | Stage |
|------|------|-------|
| `backend/app/core/database_pg.py` | 加 `graph_domain` / `graph_domain_stale` / `graph_entity_count` 列 | 0 |
| `backend/app/core/config.py` | 加 3 个配置项 + 启动校验 | 0 |
| `backend/app/services/trigraph_orchestrator.py` | **新建** | 0 |
| `backend/app/kb_worker.py` | 改为调用 `maybe_build_trigraph` | 0 |
| `backend/app/services/kb_service.py` | 改为调用 `maybe_build_trigraph` + 绑定变化后 `_check_graph_domain_drift` | 0 |
| `backend/app/services/ingest_service.py` | `should_build_trigraph` 加 general 分支 | 0 |
| `backend/pyproject.toml` | 加 jieba 依赖 + nlp extras | 0 |
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建**：Protocol + 工厂 + NerEntity | 1 |
| `backend/app/retrieval/linearrag/medical_ner.py` | 无变更（MedicalNerStrategy 通过委托引用） | 1 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain 参数 | 2 |
| `backend/app/retrieval/linearrag/query_router.py` | RouterDecision 加 domain + should_use_linearrag 扩展 | 2 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain 参数 | 2 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 签名扩展 + 融合 + shadow trace | 3 |
| `backend/app/graph/nodes/retrieve_evidence.py` | mode 判定 + domain 传递 | 3 |
| `backend/app/services/library_file_service.py` | 输出扩展 3 个字段 | 3 |
| `backend/app/retrieval/linearrag/backfill.py` | 加 --domain + --fix-entity-count | 3 |
| `backend/tests/unit/test_linearrag_general.py` | **新建**：T-G1 ~ T-G30 | 1-3 |
| `backend/tests/eval/eval_linearrag_general.py` | **新建**：general 评测 | 4 |

### Phase 2（不做）

| 文件 | 说明 |
|------|------|
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 接入 general |
| `backend/app/services/general_task_service.py` | Deep Agent 工具接入 |

---

## 十七、风险分析（v3 修订）

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托；T-G2 逐条对比验证 |
| 通用 NER 质量 | Graph+Hybrid 融合兜底；评测 gate 卡质量 |
| 性能 | shadow 阶段量化延迟；P95 gate ≤ 200ms |
| 混合绑定 | 按 graph_domain 分桶 + graph_ready 排除空图 |
| 旧数据 | NULL→medical + backfill --fix-entity-count 回填 |
| 绑定漂移 | graph_domain_stale 标记 + 管理面提示 + 不自动重建 |
| 依赖缺失 | jieba 必须（启动校验）；spaCy 可选降级 |
| 域版本区分 | graph_domain 值编码策略版本（如 general_v2） |
| 部署遗漏 | Dockerfile 明确 jieba + nlp extras 安装 |

---

## 十八、v2→v3 变更追溯

| v2 问题 | v3 修正 |
|---------|---------|
| graph_domain 从可变绑定推导 | 构图时锁定 + graph_domain_stale 标记 + _check_graph_domain_drift |
| 无多 profile 同 doc 规则 | medical_strict 优先策略 + _infer_domain_from_bindings |
| FEATURE 是布尔值但要 shadow | 3 配置项：enabled + mode + allowlist |
| graph_status='success' 含空图 | graph_entity_count 列 + 分桶排除 entity_count=0 |
| 启用前置条件太弱 | check_general_readiness 覆盖率检查 |
| graph_domain 不可见 | library_file_service 输出扩展 + readiness API |
| RouterDecision 伪代码 | 基于现有 dataclass 扩展 domain 字段 |
| _merge_hybrid_hits 签名不对 | 新增 _dedupe_merge_graph_hybrid，不改现有函数 |
| shadow trace 无结构 | 冻结 shadow_trace 字段定义 + 体积控制 |
| graph_version 被完全拒绝 | graph_domain 值编码策略版本（轻量预留） |
| Docker 片段悬空 | 绑定到现有 Dockerfile + 明确影响面 |
| 测试偏代理指标 | 保留但降级为辅助，gate 放在 route/hit/latency 结果指标 |
