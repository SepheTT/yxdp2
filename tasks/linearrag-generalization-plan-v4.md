# LinearRAG 通用化改造计划 v4（第三次修订）

> 状态：**待确认**
> 创建时间：2026-03-21
> 基于：v3 方案 + Codex 第三轮评审全量修订

---

## Context

v3 消除了所有 P0，但评审仍发现 4 个 P1：mixed-profile 文档策略基于未证明的前提；allowlist 灰度在多 skill 请求下不够 decision-complete；统一 NerEntity 引入了字段名冲突；MedicalNerStrategy 样例与现有 NamedTuple 返回类型矛盾。此外还有配置校验挂点、域版本归一化、延迟阈值矛盾、shadow trace 职责边界等 P2。

本 v4 按评审建议的修订顺序闭环。

---

## 修订顺序（严格按评审建议）

1. 冻结 mixed-profile 文档策略
2. 冻结 allowlist 的多 skill / fallback 语义
3. 冻结统一实体契约（兼容现有 .type 字段）
4. 补齐 shadow trace 写入边界、配置校验挂点、历史 stale 扫描
5. 统一延迟阈值、future version 归一化、测试矩阵

---

## 一、mixed-profile 文档策略（P1 闭环）

### 1.1 问题回顾

v3 假设"medical NER 构的图在 general 查询中也能用（实体是超集）"，但实际查询侧 `entity_activation.py:40` 调用 `extract_entities(query)` 做的是 medical NER，`drug_normalizer.py:70` 做的是药物规范化——这些在 general 查询中不会命中。所以 mixed-profile 文档用 medical 图服务 general 查询，实际会走到 activation 失败 → hybrid 兜底，而不是"拿更强的图做更好的检索"。

### 1.2 冻结策略：mixed-profile 文档在 general 场景只保证 hybrid 兜底

**正式规则：**

```
单文档单图谱（不变）。graph_domain 由构图时的绑定决定。
medical_strict 优先（不变，_infer_domain_from_bindings 逻辑不变）。

查询侧行为：
- 文档 graph_domain = 'medical'，请求 domain = 'medical' → 正常 graph 路径
- 文档 graph_domain = 'general'，请求 domain = 'general' → 正常 graph 路径
- 文档 graph_domain = 'medical'，请求 domain = 'general' → 跳过 graph，走 hybrid 兜底
- 文档 graph_domain = 'general'，请求 domain = 'medical' → 跳过 graph，走 hybrid 兜底
```

**实现：分桶时严格匹配 domain。**

```python
def _resolve_retrieval_domains(conn, doc_ids: list[str], request_domain: str) -> tuple[list[str], list[str]]:
    """将文档分为 graph-eligible 和 hybrid-only 两组。

    Returns:
        graph_doc_ids: domain 匹配且 graph_ready 的文档
        hybrid_doc_ids: 其余文档（domain 不匹配、无图、空图）
    """
    rows = fetch_all(conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain, "
        "       graph_entity_count "
        "FROM kb_documents WHERE doc_id = ANY(%s)",
        (doc_ids,))

    graph_doc_ids = []
    hybrid_doc_ids = []
    for r in rows:
        effective_domain = _normalize_domain(r["domain"])
        if (effective_domain == request_domain
                and r.get("graph_entity_count", 0) > 0):
            graph_doc_ids.append(r["doc_id"])
        else:
            hybrid_doc_ids.append(r["doc_id"])

    # 未在 kb_documents 中的 doc_id → hybrid
    known = {r["doc_id"] for r in rows}
    for d in doc_ids:
        if d not in known:
            hybrid_doc_ids.append(d)

    return graph_doc_ids, hybrid_doc_ids
```

**影响：**
- mixed-profile 文档（medical 图 + general 请求）100% 走 hybrid，无 graph 增益
- 这在实际场景中很少发生（同一文档极少跨域绑定）
- 如果未来需要为 mixed-profile 文档提供 graph 增益，需扩展为双图谱构建（Phase 3 范围），当前不做

### 1.3 Phase 3 预留（仅文档，不实现）

如果 mixed-profile 占比高于 5%，可评估双图谱构建：
- 每个 domain 独立构建图谱
- `trigraph_entities` 表已支持按 `doc_id` 区分，但需加 `domain` 列
- 当前方案不做，因为系统里跨域绑定是极端边界

---

## 二、allowlist 多 skill / fallback 语义（P1 闭环）

### 2.1 问题回顾

`retrieve_evidence.py:495` 用 `skill_ids = state.get("skill_ids_used", [])`（列表），然后分两层取 doc：
- `selected_bound_doc_ids`：选中 skill 绑定的文档（`f_kb_scope="selected_skills"`）
- `fallback_bound_doc_ids`：所有绑定的文档（`f_kb_scope="all_bound_fallback"`）

v3 的 `_get_linearrag_general_mode(skill_id: str | None)` 只接受单个 skill_id，无法处理以上场景。

### 2.2 冻结语义

**allowlist 检查合同：**

```python
def _get_linearrag_general_mode(
    skill_ids: list[str],
    kb_scope: str,
) -> str:
    """返回当前请求应使用的 general 模式：off / shadow / live。

    Args:
        skill_ids: 当前 review 使用的所有 skill_id 列表
        kb_scope: "selected_skills" | "all_bound_fallback" | "none"

    语义规则：
        1. 总开关 / mode 检查（与 v3 相同）
        2. allowlist 为空 → 全量放通
        3. allowlist 非空时：
           - kb_scope="selected_skills" → ANY match：skill_ids 中任一命中 allowlist 即生效
           - kb_scope="all_bound_fallback" → OFF：fallback 场景下不开 general graph
             （理由：fallback 说明 selected skills 无绑定文档，此时开 general graph 无意义）
           - kb_scope="none" → OFF
        4. skill_ids 为空 → OFF
    """
    s = get_settings()
    if not s.feature_linearrag_general_enabled:
        return "off"
    if s.linearrag_general_mode == "off":
        return "off"
    if not skill_ids:
        return "off"

    # allowlist 过滤
    if s.linearrag_general_skill_allowlist:
        allowed = frozenset(
            x.strip() for x in s.linearrag_general_skill_allowlist.split(",") if x.strip()
        )
        # fallback 场景强制 off
        if kb_scope != "selected_skills":
            return "off"
        # ANY match
        if not any(sid in allowed for sid in skill_ids):
            return "off"

    return s.linearrag_general_mode  # "shadow" or "live"
```

### 2.3 调用点改造

`retrieve_evidence.py` 中 `_retrieve_for_finding` 内部的调用改为：

```python
general_mode = _get_linearrag_general_mode(skill_ids, f_kb_scope)
```

`general_mode` 传入 `search_kb_linearrag_with_meta` 的 `mode` 参数。

---

## 三、统一实体契约（P1 闭环）

### 3.1 问题回顾

v3 引入 `NerEntity(text, entity_type, source, span_start, span_end)`，但下游广泛使用 `.type`（`query_router.py:81`、`drug_normalizer.py:81`、`trigraph_builder.py:53`）。字段名从 `.type` 改成 `.entity_type` 会引发全链路迁移。

### 3.2 冻结策略：保留 text/type/start/end，最小化迁移面

**统一实体使用与现有 `MedicalEntity` 完全相同的字段名：**

```python
class NerEntity(NamedTuple):
    """统一实体表示。与 MedicalEntity 字段名完全兼容。"""
    text: str
    type: str       # DRUG, DISEASE, SYMPTOM, LAB, PROCEDURE, PERSON, LOCATION, ORGANIZATION, CONCEPT, KEYWORD
    start: int
    end: int
```

**设计决策：**
- 使用 `NamedTuple` 而非 `dataclass`，与现有 `MedicalEntity` 保持类型一致
- 字段名完全相同：`text`, `type`, `start`, `end`
- 不引入 `entity_type`、`source`、`span_start`——这些是 v3 的过度设计
- `source` 信息如果需要，通过 NER 策略的元数据而非实体本身承载
- 下游代码（router、builder、normalizer、activation）零改动

### 3.3 NerStrategy Protocol

```python
from typing import Protocol, runtime_checkable

@runtime_checkable
class NerStrategy(Protocol):
    """NER 策略协议。"""
    def extract_entities(self, text: str) -> list[NerEntity]:
        ...

def get_ner_strategy(domain: str) -> NerStrategy:
    domain = _normalize_domain(domain)
    if domain == "medical":
        return MedicalNerStrategy()
    elif domain == "general":
        return GeneralNerStrategy()
    raise ValueError(f"Unknown NER domain: {domain}")
```

### 3.4 MedicalNerStrategy（纯包装，不改类型）

```python
class MedicalNerStrategy:
    """医学域 NER——纯委托，返回原始 MedicalEntity 对象。

    MedicalEntity 就是 NerEntity 的子类型（字段完全相同的 NamedTuple），
    所有下游代码继续正常吃 .text / .type / .start / .end。
    """

    def extract_entities(self, text: str) -> list[NerEntity]:
        from .medical_ner import extract_entities as _medical_extract
        return _medical_extract(text)  # 直接返回 list[MedicalEntity]
```

**测试 T-G2 的验收标准：**
```python
def test_medical_strategy_identity():
    """MedicalNerStrategy 返回的对象与直接调用 extract_entities 完全一致（同一对象）。"""
    from app.retrieval.linearrag.medical_ner import extract_entities
    strategy = MedicalNerStrategy()
    text = "阿司匹林用于冠心病"
    assert strategy.extract_entities(text) == extract_entities(text)
    # 不只是字段值相等，类型也相同
    for a, b in zip(strategy.extract_entities(text), extract_entities(text)):
        assert type(a) is type(b)
```

### 3.5 GeneralNerStrategy 返回类型

```python
class GeneralNerStrategy:
    """通用域 NER。"""

    def extract_entities(self, text: str) -> list[NerEntity]:
        entities: list[NerEntity] = []
        entities.extend(self._jieba_extract(text))
        entities.extend(self._spacy_extract(text))
        if len(entities) < 3:
            entities.extend(self._ngram_extract(text))
        return self._resolve_overlaps(entities)

    def _jieba_extract(self, text: str) -> list[NerEntity]:
        """jieba 分词 + POS 过滤 → NerEntity(text, type, start, end)。"""
        ...
        # 返回 NerEntity(text=token, type=_POS_TO_TYPE[pos], start=start, end=end)

    # type 映射：
    # jieba nr → PERSON, ns → LOCATION, nt → ORGANIZATION
    # jieba n/nz/vn/an → CONCEPT
    # spaCy 各类型 → 对应标准类型
    # n-gram → KEYWORD
```

### 3.6 下游兼容性分析

| 模块 | 访问方式 | 是否需要改动 |
|------|---------|------------|
| `query_router.py:81` | `e.type == "DRUG"` | **否** |
| `drug_normalizer.py:81` | `getattr(ent, "type", None) != "DRUG"` | **否** |
| `trigraph_builder.py:53` | `(ent.text.lower(), ent.type)` | **否** |
| `entity_activation.py:41` | `ent.text.lower()` | **否** |

**结论：现有下游代码零改动。**

---

## 四、shadow trace 写入边界（P2 闭环）

### 4.1 冻结职责边界

```
search_kb_linearrag_with_meta()  →  产出 shadow 对比数据，放在 meta["linearrag_general_shadow"]
retrieve_evidence.py             →  把 meta["linearrag_general_shadow"] 并入 trace_entry
```

**一句话规则：检索层只产出 shadow meta，retrieve_evidence.py 负责把它并入现有 trace_entry。**

### 4.2 search_kb_linearrag_with_meta 的 shadow 返回

```python
# mode="shadow" 时，meta 中追加：
meta["linearrag_general_shadow"] = {
    "mode": "shadow",
    "domain": domain,
    "router_decision": {
        "use_linearrag": router_decision.use_linearrag,
        "reason": router_decision.reason,
    },
    "graph_hits_count": len(graph_hits) if router_decision.use_linearrag else 0,
    "hybrid_hits_count": len(hybrid_hits),
    "overlap_count": overlap_count,
    "graph_unique_in_top10": graph_unique_top10,
    "latency_graph_ms": round(graph_latency_ms, 1),
    "latency_hybrid_ms": round(hybrid_latency_ms, 1),
}
# 返回值仍然是纯 hybrid 结果（shadow 不影响返回）
```

### 4.3 retrieve_evidence.py 的 trace 合并

```python
# 在 trace_entry 构建处（retrieve_evidence.py ~line 738）追加：
if _lr_meta and _lr_meta.get("linearrag_general_shadow"):
    trace_entry["linearrag_general_shadow"] = _lr_meta["linearrag_general_shadow"]
```

**不新增表，不改 trace_entry 结构——只是在现有 JSON dict 中追加一个 key。**

---

## 五、配置校验挂点（P2 闭环）

### 5.1 问题

v3 引用 `_validate_feature_flags`，但 `config.py` 中不存在。当前 `Settings` 是 `frozen=True` 的 dataclass，`get_settings()` 是 `@lru_cache` 工厂函数。

### 5.2 冻结方案：在 get_settings() 末尾追加校验

```python
# config.py 中 get_settings() 函数末尾，return 之前
def get_settings() -> Settings:
    # ... 现有的 Settings(...) 构造 ...
    settings = Settings(...)
    _validate_linearrag_general(settings)
    return settings

def _validate_linearrag_general(s: Settings) -> None:
    """校验 LinearRAG General 相关配置的一致性。"""
    if not s.feature_linearrag_general_enabled:
        return
    if s.linearrag_general_mode not in ("off", "shadow", "live"):
        raise ValueError(
            f"LINEARRAG_GENERAL_MODE must be off|shadow|live, "
            f"got '{s.linearrag_general_mode}'")
    if not s.feature_linearrag:
        raise ValueError(
            "FEATURE_LINEARRAG_GENERAL requires FEATURE_LINEARRAG=true")
```

**jieba 校验放在 GeneralNerStrategy 首次实例化时（lazy），不放在 get_settings() 中：**

```python
class GeneralNerStrategy:
    def __init__(self):
        try:
            import jieba  # noqa: F401
            self._jieba = jieba
        except ImportError:
            raise ImportError(
                "GeneralNerStrategy requires jieba. "
                "Install with: pip install jieba>=0.42")
```

理由：`get_settings()` 是全局的、`@lru_cache` 的，在里面做 import 校验会让所有模式都依赖 jieba。lazy 校验只在 general NER 实际被使用时触发。

---

## 六、历史 stale 扫描（补缺）

### 6.1 问题

如果绑定在 `FEATURE_LINEARRAG_GENERAL=true` 开启之前就已经变化，`_check_graph_domain_drift` 不会被触发，历史 stale 无法被标记。

### 6.2 方案：backfill CLI 增加 `--scan-stale` 选项

```python
def scan_stale_domains(conn) -> dict:
    """扫描所有已构图文档，标记 graph_domain 与当前绑定不一致的为 stale。"""
    rows = fetch_all(conn,
        "SELECT doc_id FROM kb_documents "
        "WHERE graph_status = 'success' AND graph_entity_count > 0",
        ())
    updated = 0
    for r in rows:
        expected = _infer_domain_from_bindings(conn, r["doc_id"])
        actual_row = fetch_one(conn,
            "SELECT COALESCE(graph_domain, 'medical') as domain "
            "FROM kb_documents WHERE doc_id = %s",
            (r["doc_id"],))
        actual = _normalize_domain(actual_row["domain"]) if actual_row else "medical"
        if expected != actual:
            execute(conn,
                "UPDATE kb_documents SET graph_domain_stale = TRUE WHERE doc_id = %s",
                (r["doc_id"],))
            updated += 1
    return {"scanned": len(rows), "stale_marked": updated}
```

**使用时机：** `FEATURE_LINEARRAG_GENERAL` 首次开启前，运行 `backfill --scan-stale` 做一次全量扫描。

---

## 七、域版本归一化（P2 闭环）

### 7.1 问题

v3 预留 `general_v2` 值，但 `get_ner_strategy()` 只认 `medical` / `general`。

### 7.2 冻结规则：graph_domain 值在查询侧统一归一化

```python
def _normalize_domain(raw: str | None) -> str:
    """将 graph_domain 值归一化为查询侧使用的标准域名。

    规则：
    - NULL / 'medical' / 'medical_v*' → 'medical'
    - 'general' / 'general_v*' → 'general'

    仅用于查询路由和分桶。回填筛选和审计使用原始值。
    """
    if not raw:
        return "medical"
    raw = raw.lower().strip()
    if raw.startswith("medical"):
        return "medical"
    if raw.startswith("general"):
        return "general"
    return "medical"  # 未知值 fallback
```

**使用点：**
- `_resolve_retrieval_domains()` 中对 `graph_domain` 归一化后再分桶
- `get_ner_strategy()` 接受归一化后的值
- `check_general_readiness()` 统计时按归一化值分组
- backfill `--domain=general` 写入原始值（如 `general`），不写 `general_v2`（未来升级时再定义新值）

---

## 八、延迟阈值统一（P2 闭环）

### 8.1 问题

v3 中回滚条件写 500ms，风险分析写 200ms。

### 8.2 冻结：两级阈值

| 阈值 | 值 | 用途 | 触发动作 |
|------|------|------|---------|
| **评测 gate** | P95 overhead ≤ 200ms | Stage 4 评测阶段合并门槛 | 不通过则阻止合并 |
| **生产回滚线** | P95 overhead > 500ms | 生产监控告警 | 触发 mode=off 回滚 |

**理由：** 评测环境（少量 query、冷缓存）和生产环境（大量 query、热缓存）的 P95 差异显著。评测用严格阈值保证基线，生产用宽松阈值避免误回滚。

---

## 九、以下章节从 v3 带入（无修改或仅微调）

### 9.1 graph_domain 来源定义（v3 一、保持不变）

- graph_domain 是文档固有属性，构图时锁定
- 绑定变化后 `_check_graph_domain_drift` 标记 stale
- `_infer_domain_from_bindings`：medical_strict 优先

### 9.2 发布控制面（v3 二、保持不变）

- `feature_linearrag_general_enabled: bool`
- `linearrag_general_mode: str`（off / shadow / live）
- `linearrag_general_skill_allowlist: str`

### 9.3 graph_ready 定义（v3 三、保持不变）

- `graph_entity_count` 列
- 分桶条件：`graph_status='success' AND graph_entity_count > 0`

### 9.4 启用前置条件（v3 四、保持不变）

- `check_general_readiness()` 覆盖率检查

### 9.5 可观测面（v3 五、保持不变）

- `library_file_service.py` 输出扩展
- readiness 端点

### 9.6 trigraph_orchestrator（v3 五-六、保持不变）

- `maybe_build_trigraph()` 统一入口
- `kb_worker.py` / `kb_service.py` 改为调用

### 9.7 范围收敛（不变）

| 入口 | v4 是否纳入 |
|------|------------|
| `retrieve_evidence.py` | **是** |
| `pre_retrieve_kb.py` | **否（Phase 2）** |
| `general_task_service.py` | **否（Phase 2）** |

### 9.8 路由门控（v3 八、保持不变）

- medical 域完全不变
- general 域：实体数量 ≥ 2 + 查询长度 ≥ 6 + has_trigraph_data

### 9.9 GeneralNerStrategy 规格（v3 十、保持不变，仅类型名改为 NerEntity）

- Layer 1: jieba + POS 过滤
- Layer 2: spaCy（可选）
- Layer 3: n-gram 兜底
- 停用词/重叠裁决规则不变

### 9.10 graph_domain_stale（v3 一.2、保持不变）

### 9.11 依赖交付（v3 十二、保持不变）

---

## 十、数据模型冻结（总汇）

### 10.1 kb_documents 新增列

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL,
  ADD COLUMN graph_domain_stale BOOLEAN DEFAULT FALSE,
  ADD COLUMN graph_entity_count INTEGER DEFAULT 0;
```

### 10.2 config.py 新增字段

```python
# Settings dataclass 中新增
feature_linearrag_general_enabled: bool    # 默认 False
linearrag_general_mode: str                # 默认 "off"
linearrag_general_skill_allowlist: str     # 默认 ""
```

### 10.3 新文件

| 文件 | 内容 |
|------|------|
| `backend/app/services/trigraph_orchestrator.py` | `maybe_build_trigraph` + `_infer_domain_from_bindings` + `_check_graph_domain_drift` |
| `backend/app/retrieval/linearrag/ner_strategy.py` | `NerEntity` + `NerStrategy` Protocol + `get_ner_strategy()` + `MedicalNerStrategy` + `GeneralNerStrategy` |

---

## 十一、函数签名冻结（总汇）

### 11.1 RouterDecision（现有 + domain 字段）

```python
@dataclass(frozen=True)
class RouterDecision:
    use_linearrag: bool
    reason: str
    matched_keywords: list[str]
    has_drug: bool
    has_disease: bool
    domain: str = "medical"  # 新增，默认值保证向后兼容
```

### 11.2 should_use_linearrag（扩展签名）

```python
def should_use_linearrag(
    query: str,
    query_entities: list[MedicalEntity],  # 保持原类型提示
    *,
    domain: str = "medical",
    has_trigraph_data: bool = False,
) -> RouterDecision:
```

### 11.3 search_kb_linearrag_with_meta（扩展签名）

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

### 11.4 _dedupe_merge_graph_hybrid（新增函数）

```python
def _dedupe_merge_graph_hybrid(
    graph_hits: list[dict],
    hybrid_hits: list[dict],
    *,
    max_total: int,
) -> list[dict]:
    """去重合并 graph 和 hybrid 结果。按 chunk_id 去重，保留 score 更高的。"""
```

### 11.5 activate_entities（扩展签名）

```python
def activate_entities(
    conn,
    *,
    query: str,
    doc_ids: list[str],
    max_rounds: int = 4,
    activation_threshold: float = 0.5,
    domain: str = "medical",  # 新增
) -> tuple[dict[str, float], str | None]:
```

`domain="general"` 时跳过 `normalize_query_drug_terms()` 和 `query_has_drug_alias()`。

### 11.6 build_trigraph_for_document（扩展签名）

现有签名 + `domain: str = "medical"` 参数。`domain="general"` 时调用 `get_ner_strategy("general").extract_entities()` 替代直接调用 `extract_entities()`。

### 11.7 _get_linearrag_general_mode（新增函数，见第二章）

### 11.8 _resolve_retrieval_domains（新增函数，见第一章）

### 11.9 _normalize_domain（新增函数，见第七章）

---

## 十二、实施阶段划分

### Stage 0：数据模型 + 基建（~2 天）

| 步骤 | 内容 |
|------|------|
| 0.1 | DB migration：`kb_documents` 加 3 列 |
| 0.2 | `config.py`：加 3 个配置项 + `_validate_linearrag_general()` 在 `get_settings()` 末尾调用 |
| 0.3 | `trigraph_orchestrator.py` 新建 |
| 0.4 | `kb_worker.py` 改为调用 `maybe_build_trigraph()` |
| 0.5 | `kb_service.py` 改为调用 `maybe_build_trigraph()` + 绑定变化后调用 `_check_graph_domain_drift()` |
| 0.6 | `pyproject.toml` 加 jieba + nlp extras |
| 0.7 | 回归：现有 `test_linearrag` 全通过 |

### Stage 1：NER 抽象 + General 策略（~2 天）

| 步骤 | 内容 |
|------|------|
| 1.1 | `ner_strategy.py` 新建：`NerEntity(NamedTuple)` + `NerStrategy(Protocol)` + `get_ner_strategy()` + `_normalize_domain()` |
| 1.2 | `MedicalNerStrategy`（纯委托，返回原始 MedicalEntity） |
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

### Stage 3：检索集成 + 融合 + 可观测（~3 天）

| 步骤 | 内容 |
|------|------|
| 3.1 | `pg_qdrant_stack.py`：签名扩展 + `_dedupe_merge_graph_hybrid` + shadow trace 产出 |
| 3.2 | `_resolve_retrieval_domains()` + `_get_linearrag_general_mode()` |
| 3.3 | `retrieve_evidence.py`：调用 general mode → 按桶检索 → shadow trace 并入 trace_entry |
| 3.4 | `library_file_service.py` 输出扩展 |
| 3.5 | `backfill.py` 加 `--domain` + `--fix-entity-count` + `--scan-stale` |
| 3.6 | readiness 端点 |
| 3.7 | 集成/E2E 测试 T-G12 ~ T-G30 |

### Stage 4：评测 + 灰度（~2 天）

| 步骤 | 内容 |
|------|------|
| 4.1 | General gold set |
| 4.2 | 评测脚本 + gate |
| 4.3 | 灰度文档 |

**总预估：~9-11 天**

---

## 十三、测试矩阵

### 回归测试（不变）
- `test_linearrag.py` T-L1 ~ T-L12, T-R5
- `test_linearrag_eval.py`

### 新增测试

| 编号 | 场景 | 类型 |
|------|------|------|
| T-G1 | GeneralNerStrategy 从非医学中文提取 NerEntity，type 字段正确 | 单元 |
| T-G2 | MedicalNerStrategy 返回对象与 extract_entities 完全一致（类型 + 值） | 回归 |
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
| T-G13 | kb_worker.py 调用 maybe_build_trigraph | 集成 |
| T-G14 | _resolve_retrieval_domains 分桶：domain 匹配 + entity_count>0 才进 graph | 单元 |
| T-G15 | mixed-profile 文档在 general 请求中走 hybrid（不进 graph 桶） | 单元 |
| T-G16 | graph_domain=NULL 视为 medical | 兼容 |
| T-G17 | E2E general：构图 → 查询 → 激活 → 融合 | E2E |
| T-G18 | mode=off → 纯 hybrid | 行为 |
| T-G19 | noisy query 不误触发 graph | 负例 |
| T-G20 | jieba 缺失 + GeneralNerStrategy 实例化 → ImportError | 异常 |
| T-G21 | 旧图 + GENERAL=true → 旧文档走 medical | 兼容 |
| T-G22 | backfill --domain=general 构建 + 写入 graph_domain | CLI |
| T-G23 | 绑定变化后 _check_graph_domain_drift 标记 stale | 单元 |
| T-G24 | graph_entity_count=0 不进入分桶 | 单元 |
| T-G25 | mode=shadow 返回 hybrid + trace 含 shadow 数据 | 行为 |
| T-G26 | allowlist 过滤：命中 → live/shadow，未命中 → off | 单元 |
| T-G27 | _infer_domain_from_bindings：medical_strict 优先 | 单元 |
| T-G28 | backfill --fix-entity-count 回填 | CLI |
| T-G29 | check_general_readiness 覆盖率 | 单元 |
| T-G30 | config 校验：非法 mode 报错 | 异常 |
| T-G31 | allowlist + 多 skill：ANY match 语义 | 单元 |
| T-G32 | allowlist + fallback scope → off | 单元 |
| T-G33 | allowlist + skill_ids 为空 → off | 单元 |
| T-G34 | _normalize_domain：general_v2 → general | 单元 |
| T-G35 | backfill --scan-stale 标记历史 stale | CLI |
| T-G36 | shadow trace 从 meta 并入 trace_entry | 集成 |

### 评测 Gate（不变）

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

## 十四、灰度与回滚

### 发布顺序

```
Stage 0-3 合并 → LINEARRAG_GENERAL_MODE=shadow
  ↓ 收集 ≥1 周 shadow 数据
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=目标skill
  ↓ 验证无退化
LINEARRAG_GENERAL_MODE=live + SKILL_ALLOWLIST=空
```

### 回滚条件

| 条件 | 阈值 | 动作 |
|------|------|------|
| general route FP rate | > 25% | mode=off |
| P95 latency overhead | > 500ms | mode=off |
| 任何 medical 指标退化 | — | mode=off |

### 回滚后数据

- 图谱数据保留
- mode=off 即停止 general graph 路径
- graph_domain_stale 标记保留

---

## 十五、关键文件清单

| 文件 | 操作 | Stage |
|------|------|-------|
| `backend/app/core/database_pg.py` | 加 3 列 | 0 |
| `backend/app/core/config.py` | 加 3 配置 + 校验函数 | 0 |
| `backend/app/services/trigraph_orchestrator.py` | **新建** | 0 |
| `backend/app/kb_worker.py` | 改调 `maybe_build_trigraph` | 0 |
| `backend/app/services/kb_service.py` | 改调 + drift 检测 | 0 |
| `backend/app/services/ingest_service.py` | general 分支 | 0 |
| `backend/pyproject.toml` | jieba + nlp extras | 0 |
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建** | 1 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain | 2 |
| `backend/app/retrieval/linearrag/query_router.py` | RouterDecision + domain + general 门控 | 2 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain | 2 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 签名扩展 + 融合 + shadow | 3 |
| `backend/app/graph/nodes/retrieve_evidence.py` | mode 判定 + 分桶 + trace 合并 | 3 |
| `backend/app/services/library_file_service.py` | 输出扩展 | 3 |
| `backend/app/retrieval/linearrag/backfill.py` | --domain + --fix-entity-count + --scan-stale | 3 |
| `backend/tests/unit/test_linearrag_general.py` | **新建** T-G1~T-G36 | 1-3 |
| `backend/tests/eval/eval_linearrag_general.py` | **新建** | 4 |

### Phase 2（不做）

| 文件 | 说明 |
|------|------|
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 接入 general |
| `backend/app/services/general_task_service.py` | Deep Agent 接入 |

### Phase 3（不做）

| 文件 | 说明 |
|------|------|
| `trigraph_entities` 表 | 加 domain 列支持双图谱 |

---

## 十六、风险分析（v4 修订）

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托零改动；T-G2 identity 验证 |
| 通用 NER 质量 | Graph+Hybrid 融合；评测 gate |
| 性能 | 两级阈值：200ms gate + 500ms 回滚 |
| mixed-profile | 严格 domain 匹配分桶；不匹配走 hybrid；Phase 3 预留双图谱 |
| 旧数据 | NULL→medical + backfill --fix-entity-count |
| 绑定漂移 | stale 标记 + 历史扫描 --scan-stale |
| 依赖缺失 | jieba lazy 校验；spaCy 可选降级 |
| 域版本 | _normalize_domain 归一化；原始值保留审计 |
| 多 skill allowlist | ANY match + fallback=off 明确语义 |
| 实体类型兼容 | NerEntity 与 MedicalEntity 字段名完全一致；下游零改动 |

---

## 十七、v3→v4 变更追溯

| v3 问题 | v4 修正 |
|---------|---------|
| medical 图"天然兼容"general 查询（未证明） | 明确：mixed-profile 在 general 场景只走 hybrid；严格 domain 匹配分桶 |
| allowlist 只接受单 skill_id | 接受 skill_ids 列表 + kb_scope；ANY match + fallback=off |
| NerEntity 字段名 entity_type 与现有 .type 冲突 | 改为 NerEntity(text, type, start, end) NamedTuple，字段完全兼容 |
| MedicalNerStrategy 把 NamedTuple 当 dict 读 | 纯委托直接返回原始 MedicalEntity 对象 |
| _validate_feature_flags 不存在 | 新增 `_validate_linearrag_general()` 在 `get_settings()` 末尾调用 |
| jieba 校验放 get_settings() | 改为 GeneralNerStrategy.__init__ lazy 校验 |
| general_v2 值没有查询侧归一化 | `_normalize_domain()` 统一归一化 |
| 延迟阈值矛盾（200ms vs 500ms） | 两级阈值：评测 gate 200ms + 生产回滚 500ms |
| shadow trace 职责模糊 | 检索层产出 meta["linearrag_general_shadow"]，retrieve_evidence 并入 trace_entry |
| 历史 stale 无扫描机制 | backfill --scan-stale |
