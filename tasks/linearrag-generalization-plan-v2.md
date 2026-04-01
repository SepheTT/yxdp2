# LinearRAG 通用化改造计划 v2（修订版）

> 状态：**待确认**
> 创建时间：2026-03-21
> 基于：v1 方案 + Codex 评审意见全量修订

---

## Context

LinearRAG 三图检索当前硬锁在药学场景。平台已演进为通用 AI Skill 执行平台，需要让更多 KB 检索受益于实体图谱精准检索能力。

v1 方案方向正确（NER 策略模式 + Router/Builder/Activation 领域化），但评审发现 **5 个 P0 + 5 个 P1** 问题，核心缺陷是：主入口漏改、图谱域无持久化、路由门控过宽、混合绑定未处理、范围/依赖/评测/灰度全缺失。

本 v2 方案按评审建议的修订顺序重写，先冻结数据模型和范围，再设计门控和实现。

---

## 修订结构（按评审建议顺序）

1. 图谱域持久化 + 旧图兼容
2. 范围收敛
3. 路由门控重设计
4. 依赖交付 + 主入口统一 + 混合绑定
5. 文件级改动 + 测试矩阵 + 灰度 + 估时

---

## 一、图谱域持久化（P0 修复）

### 1.1 新增 `graph_domain` 列

在 `kb_documents` 表增加列：

```sql
ALTER TABLE kb_documents
  ADD COLUMN graph_domain VARCHAR(32) DEFAULT NULL;
-- NULL = 旧图（未标注域）
-- 'medical' = 医学域 NER 构建
-- 'general' = 通用域 NER 构建
```

**不新建表**——图谱域是文档级属性，直接挂在 `kb_documents` 上。不引入 graph_version，因为当前只有一种构建策略版本，版本化是过度设计。

对应代码：`database_pg.py` 的 `kb_documents` Table 定义增加 `Column("graph_domain", String, nullable=True)`。

### 1.2 旧图兼容策略

| 状态 | `graph_domain` | `graph_status` | 行为 |
|------|---|---|---|
| 旧医学图（已构建） | NULL | success | 视为 medical 域，查询时等效 `domain='medical'` |
| 旧未构建 | NULL | pending/skipped | 不变 |
| 新医学图 | medical | success | 正常医学域查询 |
| 新通用图 | general | success | 通用域查询 |

**规则：`graph_domain IS NULL` 一律按 medical 处理。** 不做全量回填标记旧数据——回填只在用户显式执行 `backfill --domain=general` 时对新文档生效。

### 1.3 启用前置条件

`FEATURE_LINEARRAG_GENERAL=true` 的前置条件：
- 至少有 1 个文档的 `graph_domain='general'` 且 `graph_status='success'`
- 运行时不校验此条件（由运维保证），但 backfill CLI 完成后打印统计

---

## 二、范围收敛（P1 修复）

### 2.1 v2 范围定义

| 入口 | 当前调用 | v2 是否纳入 | 理由 |
|------|---------|------------|------|
| `retrieve_evidence.py` | `search_kb_linearrag_with_meta()` | **是** | 主检索路径，核心目标 |
| `pre_retrieve_kb.py` | `search_kb_hybrid()` | **否（Phase 2）** | 独立入口，pre-retrieve 是预取，LinearRAG 在 retrieve_evidence 阶段覆盖 |
| `general_task_service.py` `_exec_search_kb` | `search_kb_hybrid()` | **否（Phase 2）** | Deep Agent 工具，需单独设计 domain 推断逻辑 |

**v2 目标收敛为：让 review 流水线的 `retrieve_evidence` 支持通用域 LinearRAG。** 其他入口标记为 Phase 2，在 v2 验证通过后再扩展。

### 2.2 方案文案修正

将「所有 KB 检索」改为「review 流水线的 retrieve_evidence 检索路径」。Phase 2 扩展作为后续计划单独排期。

---

## 三、路由门控重设计（P0 修复）

### 3.1 问题

v1 方案：general 域「只要有三图就触发」→ 几乎所有查询都会走图检索 → 低质量 graph hits 拉低相关性。

### 3.2 新设计：Graph+Hybrid 融合 + 质量门控

**核心变化：general 域不做硬切换，而是 graph 和 hybrid 结果融合。**

```python
def should_use_linearrag(
    query: str,
    query_entities: list,
    *,
    domain: str = "medical",
    has_trigraph_data: bool = False,
) -> RouterDecision:
    if domain == "medical":
        # 不变：47 关键词 + DRUG/DISEASE 门控
        return _medical_route(query, query_entities)

    # general 域：多层门控
    if not has_trigraph_data:
        return RouterDecision(False, "no_trigraph_data")

    # 门控 1：实体数量阈值——至少提取到 2 个非停用实体
    meaningful_entities = [e for e in query_entities if _is_meaningful(e)]
    if len(meaningful_entities) < 2:
        return RouterDecision(False, "insufficient_entities")

    # 门控 2：查询长度——过短查询（<6 字符）直接走 hybrid
    if len(query.strip()) < 6:
        return RouterDecision(False, "query_too_short")

    return RouterDecision(True, "general_qualified")
```

### 3.3 融合策略（general 域专用）

General 域即使路由成功，也不完全替代 hybrid，而是**双路并行 + 去重合并**：

```python
# 在 search_kb_linearrag_with_meta 中：
if domain == "general" and router_decision.use_linearrag:
    graph_hits = retrieve_passages(activated_entities, doc_ids, top_k=20)
    hybrid_hits = _merge_hybrid_hits(query, doc_ids, top_k=20)
    merged = _dedupe_merge(graph_hits, hybrid_hits, max_total=top_k)
    return merged, meta
```

**理由：** 通用域 NER 质量不如医学域字典匹配，graph hits 可能有噪声。融合保证即使 graph 路径质量低，也不丢失 hybrid 的兜底能力。

### 3.4 实体质量过滤

`_is_meaningful()` 过滤规则：
- 单字实体排除（信息量不足）
- 纯数字/标点排除
- 停用词列表过滤（的、了、在、是、和、与、或 等高频虚词）
- 实体文本长度 < 2 排除

### 3.5 验收指标（作为评测 gate）

| 指标 | 定义 | 阈值 |
|------|------|------|
| route_false_positive_rate | general 查询被错误路由到 graph 的比率 | ≤ 15% |
| activation_empty_rate | 路由到 graph 但激活实体为空的比率 | ≤ 20% |
| empty_passages_rate | 有激活实体但检索段落为空的比率 | ≤ 10% |
| top5_hit_rate | general gold set 的 top-5 命中率 | ≥ 60% |
| p95_latency_overhead | graph+hybrid 融合比纯 hybrid 的 P95 延迟增量 | ≤ 200ms |

---

## 四、混合绑定处理（P0 修复）

### 4.1 问题

当前绑定解析可能返回来自不同 skill（不同 execution_profile）的 doc_ids。单个 domain 参数无法覆盖。

### 4.2 设计：按 graph_domain 分桶

```python
def _resolve_retrieval_domains(conn, doc_ids: list[str]) -> dict[str, list[str]]:
    """按 graph_domain 分桶文档。"""
    rows = fetch_all(conn,
        "SELECT doc_id, COALESCE(graph_domain, 'medical') as domain "
        "FROM kb_documents WHERE doc_id = ANY(%s) AND graph_status = 'success'",
        (doc_ids,))
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["domain"]].append(r["doc_id"])
    return dict(buckets)
```

**检索时：** 每个 domain 桶独立跑 LinearRAG（各自的 NER + activation），结果合并去重。没有 graph 的文档（graph_status != success）走 hybrid 兜底。

**简化场景：** 如果所有文档都在同一个 domain 桶（绝大多数情况），退化为单次调用，无额外开销。

---

## 五、主入口统一（P0 修复）

### 5.1 问题

`kb_worker.py` 和 `kb_service.py` 各有一套 `should_build_trigraph + build_trigraph_for_document` 调用代码。

### 5.2 设计：抽取共享函数

新增 `backend/app/services/trigraph_orchestrator.py`：

```python
def maybe_build_trigraph(
    conn,
    *,
    doc_id: str,
    doc_type: str,
    chunk_count: int,
    is_skill_bound: bool,
) -> dict | None:
    """
    统一的三图构建编排入口。
    返回构建结果 dict 或 None（跳过/失败）。
    """
    if not get_settings().feature_linearrag:
        return None

    if not should_build_trigraph(
        doc_type=doc_type,
        chunk_count=chunk_count,
        is_skill_bound=is_skill_bound,
    ):
        _update_graph_status(conn, doc_id, "skipped")
        return None

    domain = _resolve_document_domain(conn, doc_id)

    try:
        execute(conn, "SAVEPOINT trigraph_build", ())
        result = build_trigraph_for_document(conn, doc_id=doc_id, domain=domain)
        execute(conn, "RELEASE SAVEPOINT trigraph_build", ())
        _update_graph_status(conn, doc_id, "success", domain=domain)
        return result
    except Exception as exc:
        execute(conn, "ROLLBACK TO SAVEPOINT trigraph_build", ())
        logger.warning("trigraph build failed for %s: %s", doc_id, exc)
        _update_graph_status(conn, doc_id, "failed")
        return None


def _resolve_document_domain(conn, doc_id: str) -> str:
    """从文档绑定的 Skill 推断图谱域。"""
    if not get_settings().feature_linearrag_general:
        return "medical"
    row = fetch_one(conn,
        "SELECT s.execution_profile FROM skill_kb_bindings skb "
        "JOIN skills s ON s.skill_id = skb.skill_id "
        "WHERE skb.doc_id = %s AND skb.enabled IS TRUE "
        "ORDER BY skb.priority DESC LIMIT 1",
        (doc_id,))
    if row and row.get("execution_profile") == "medical_strict":
        return "medical"
    return "general"


def _update_graph_status(conn, doc_id, status, *, domain=None):
    if domain:
        execute(conn,
            "UPDATE kb_documents SET graph_status=%s, graph_domain=%s, graph_built_at=NOW() WHERE doc_id=%s",
            (status, domain, doc_id))
    else:
        execute(conn,
            "UPDATE kb_documents SET graph_status=%s WHERE doc_id=%s",
            (status, doc_id))
```

`kb_worker.py` 和 `kb_service.py` 都改为调用 `maybe_build_trigraph()`，删除各自的内联逻辑。

---

## 六、依赖交付（P1 修复）

### 6.1 pyproject.toml 变更

```toml
[project]
dependencies = [
    # ... 现有依赖 ...
    "jieba>=0.42",  # 新增：通用中文分词
]

[project.optional-dependencies]
nlp = [
    "spacy>=3.7",
    # zh_core_web_sm 通过 spacy download 安装，不在 pip 依赖中
]
```

### 6.2 降级语义

| 组件 | 可用 | 不可用时行为 |
|------|------|-------------|
| jieba | 必须 | 启动时 ImportError，阻止 general 模式 |
| spacy + zh_core_web_sm | 可选 | GeneralNerStrategy Layer 1（spaCy NER）跳过，只用 jieba + n-gram |

### 6.3 Docker 镜像更新

```dockerfile
# 在 backend Dockerfile 中
RUN pip install jieba>=0.42
# spaCy 可选，仅在需要时安装
RUN pip install spacy>=3.7 && python -m spacy download zh_core_web_sm || true
```

### 6.4 CI 验证

测试矩阵包含 `spacy=available` 和 `spacy=unavailable` 两种场景。

---

## 七、GeneralNerStrategy 规格冻结（P2 修复）

### 7.1 实体保留规则（确定契约）

```python
class GeneralNerStrategy:
    """通用域 NER 策略。"""

    # ---- Layer 1: jieba 分词 + POS 过滤 ----
    KEEP_POS = {"n", "nr", "ns", "nt", "nz", "vn", "an"}  # 名词/人名/地名/机构/专名/动名/形名
    MIN_TOKEN_LEN = 2        # 最短 2 字符
    MAX_TOKEN_LEN = 12       # 最长 12 字符

    # ---- Layer 2: spaCy NER（可选） ----
    SPACY_TYPES = {"PERSON", "ORG", "GPE", "LOC", "EVENT", "PRODUCT", "WORK_OF_ART"}

    # ---- Layer 3: n-gram 兜底（仅当 Layer 1+2 实体数 < 3 时触发） ----
    NGRAM_MIN = 2
    NGRAM_MAX = 4
    NGRAM_MIN_FREQ = 2       # 文本内至少出现 2 次

    # ---- 全局过滤 ----
    STOPWORDS = {"的", "了", "在", "是", "和", "与", "或", "为", "中", "有",
                 "对", "及", "等", "到", "由", "从", "被", "把", "让", "向"}

    # ---- 重叠裁决 ----
    # 当两个实体 span 有交叉时，保留 longer span
    # 同长度时，保留 POS 优先级更高的（nr > ns > nt > n > vn > an > KEYWORD）
```

### 7.2 实体类型映射

| 来源 | 赋予的 entity_type |
|------|-------------------|
| jieba POS nr | PERSON |
| jieba POS ns | LOCATION |
| jieba POS nt | ORGANIZATION |
| jieba POS n/nz/vn/an | CONCEPT |
| spaCy PERSON/ORG/GPE/LOC/EVENT | 对应标准类型 |
| n-gram | KEYWORD |

---

## 八、实施阶段划分

### Stage 0：前置（~2 天）

| 步骤 | 内容 |
|------|------|
| 0.1 | DB migration：`kb_documents` 加 `graph_domain` 列 |
| 0.2 | `trigraph_orchestrator.py` 抽取，统一 kb_worker + kb_service 的构建入口 |
| 0.3 | pyproject.toml 加 jieba 依赖 |
| 0.4 | Feature flag `FEATURE_LINEARRAG_GENERAL` 加入 config.py |
| 0.5 | 回归：现有 test_linearrag 全通过 |

### Stage 1：NER 抽象 + General 策略（~2 天）

| 步骤 | 内容 |
|------|------|
| 1.1 | `ner_strategy.py` 新建：Protocol + 工厂 + MedicalNerStrategy（纯委托）|
| 1.2 | `GeneralNerStrategy` 实现（jieba + spaCy + n-gram，按规格冻结）|
| 1.3 | 单元测试：medical 策略与原 extract_entities 输出一致 |
| 1.4 | 单元测试：general 策略对非医学文本提取实体数 ≥ 3 |
| 1.5 | 单元测试：spaCy 不可用时 graceful degrade |

### Stage 2：Builder + Router + Activation 领域化（~2 天）

| 步骤 | 内容 |
|------|------|
| 2.1 | `trigraph_builder.py` 加 `domain` 参数，调 `get_ner_strategy(domain)` |
| 2.2 | `query_router.py` 加 `domain + has_trigraph_data` 参数 + general 多层门控 |
| 2.3 | `entity_activation.py` 加 `domain` 参数，general 域跳过药物规范化 |
| 2.4 | `should_build_trigraph` 在 `FEATURE_LINEARRAG_GENERAL=true` 时放开 doc_type 限制 |
| 2.5 | 单元测试：router/activation/builder 的 domain 分支 |

### Stage 3：检索集成 + 融合（~2 天）

| 步骤 | 内容 |
|------|------|
| 3.1 | `pg_qdrant_stack.py`：`search_kb_linearrag_with_meta` 加 domain + 融合逻辑 |
| 3.2 | `_resolve_retrieval_domains()` 分桶函数 |
| 3.3 | `retrieve_evidence.py`：从 execution_profile 推导 domain，按桶调用 |
| 3.4 | `backfill.py` 加 `--domain` 参数 |
| 3.5 | E2E 测试：general 域构图 → 查询 → 激活 → 段落检索 → 融合返回 |

### Stage 4：评测 + 灰度（~2 天）

| 步骤 | 内容 |
|------|------|
| 4.1 | 新建 general gold set（≥30 query-doc 对，覆盖正例/负例/边界）|
| 4.2 | 评测脚本：route_false_positive_rate, activation_empty_rate, top5_hit_rate 等 |
| 4.3 | 评测 gate：阈值不过则阻止合并 |
| 4.4 | Shadow 模式：GENERAL=shadow 时只打点不影响结果，对比 graph vs hybrid |
| 4.5 | 灰度文档：打开顺序、回滚条件、监控指标 |

**总预估：~8-10 天（含评测和灰度准备）**

---

## 九、测试矩阵

### 回归测试（不变）
- `test_linearrag.py` T-L1 ~ T-L12, T-R5 全通过
- `test_linearrag_eval.py` NER 评测 + router 准确度全通过

### 新增测试

| 编号 | 场景 | 类型 |
|------|------|------|
| T-G1 | GeneralNerStrategy 从非医学中文提取实体 | 单元 |
| T-G2 | MedicalNerStrategy 输出与原 extract_entities 完全一致 | 回归 |
| T-G3 | spaCy 不可用时 GeneralNerStrategy graceful degrade | 单元 |
| T-G4 | Router general + has_trigraph + 足够实体 → True | 单元 |
| T-G5 | Router general + has_trigraph + 不足实体 → False | 单元 |
| T-G6 | Router general + 短查询 → False | 单元 |
| T-G7 | Router medical 行为不变 | 回归 |
| T-G8 | Builder domain=general 构建实体 | 单元 |
| T-G9 | Builder domain=medical 行为不变 | 回归 |
| T-G10 | should_build_trigraph + GENERAL=true 接受任何 doc_type | 单元 |
| T-G11 | should_build_trigraph + GENERAL=false 保持旧门控 | 回归 |
| T-G12 | maybe_build_trigraph 写入 graph_domain 列 | 集成 |
| T-G13 | kb_worker.py 调用 maybe_build_trigraph（不再内联） | 集成 |
| T-G14 | _resolve_retrieval_domains 分桶正确 | 单元 |
| T-G15 | 混合绑定（medical + general 文档）→ 分桶检索 → 合并 | 集成 |
| T-G16 | graph_domain=NULL 旧图视为 medical | 兼容 |
| T-G17 | E2E general 域：构图 → 查询 → 激活 → 融合返回 | E2E |
| T-G18 | GENERAL=false → 通用域查询走纯 hybrid | 行为 |
| T-G19 | noisy query（大量停用词）不误触发 graph | 负例 |
| T-G20 | 依赖缺失（jieba 不在但 GENERAL=true）→ 明确报错 | 异常 |
| T-G21 | 旧图未回填 + GENERAL=true → 旧文档仍走 medical 路径 | 兼容 |
| T-G22 | Backfill --domain=general 构建通用图 + 写入 graph_domain | CLI |

### 评测 Gate（新增）

| 指标 | 阈值 | 数据集 |
|------|------|--------|
| general route false-positive rate | ≤ 15% | general negative set（≥20 query） |
| general activation empty rate | ≤ 20% | general positive set（≥20 query） |
| general top-5 hit rate | ≥ 60% | general gold set（≥30 query-doc 对）|
| medical NER recall (DRUG) | ≥ 80% | 现有 gold set |
| medical NER recall (DISEASE) | ≥ 70% | 现有 gold set |
| medical router accuracy | ≥ 90% | 现有 gold set |

---

## 十、灰度与回滚

### 发布顺序

```
Stage 0-3 合并 → FEATURE_LINEARRAG_GENERAL=shadow（打点不生效）
  ↓ 收集 1 周数据，验证指标
FEATURE_LINEARRAG_GENERAL=true（小流量：仅指定 skill）
  ↓ 验证无退化
FEATURE_LINEARRAG_GENERAL=true（全量）
```

### Shadow 模式

`FEATURE_LINEARRAG_GENERAL=shadow` 时：
- 构图正常执行（写入 graph_domain）
- 检索时 general 域 graph 路径**运行但不影响返回结果**
- 将 graph hits vs hybrid hits 的对比写入 `retrieval_trace`
- 用于离线分析 graph 路径的增益

### 回滚条件

任一条件触发即回滚到 `FEATURE_LINEARRAG_GENERAL=false`：
- general route false-positive rate > 25%
- retrieve_evidence P95 latency 增加 > 500ms
- 任何 medical 域指标退化

### 回滚后数据语义

- `graph_domain='general'` 的图谱数据保留，不删除
- 回滚只是检索时不走 general graph 路径
- 可随时重新开启，无需重建

---

## 十一、关键文件清单

| 文件 | 操作 | Stage |
|------|------|-------|
| `backend/app/core/database_pg.py` | 加 `graph_domain` 列 | 0 |
| `backend/app/core/config.py` | 加 `FEATURE_LINEARRAG_GENERAL` | 0 |
| `backend/app/services/trigraph_orchestrator.py` | **新建**：统一构建入口 | 0 |
| `backend/app/kb_worker.py` | 改为调用 `maybe_build_trigraph` | 0 |
| `backend/app/services/kb_service.py` | 改为调用 `maybe_build_trigraph` | 0 |
| `backend/app/services/ingest_service.py` | `should_build_trigraph` 加 general 分支 | 0 |
| `backend/pyproject.toml` | 加 jieba 依赖 | 0 |
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建**：Protocol + 工厂 | 1 |
| `backend/app/retrieval/linearrag/medical_ner.py` | 加 NerEntity 别名 | 1 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain 参数 | 2 |
| `backend/app/retrieval/linearrag/query_router.py` | 加 domain + 多层门控 | 2 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain 参数 | 2 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 加 domain + 分桶 + 融合 | 3 |
| `backend/app/graph/nodes/retrieve_evidence.py` | 传 domain 到检索链路 | 3 |
| `backend/app/retrieval/linearrag/backfill.py` | 加 --domain 参数 | 3 |
| `backend/tests/unit/test_linearrag_general.py` | **新建**：T-G1 ~ T-G22 | 1-3 |
| `backend/tests/eval/eval_linearrag_general.py` | **新建**：general 评测 | 4 |

### Phase 2 范围（v2 不做，后续扩展）

| 文件 | 说明 |
|------|------|
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 接入 LinearRAG general |
| `backend/app/services/general_task_service.py` | Deep Agent 工具接入 |

---

## 十二、风险分析（修订版）

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托；目标是零行为变更，但调用链有改动，需回归验证 |
| 通用 NER 质量 | Graph+Hybrid 融合兜底；评测 gate 卡质量 |
| 性能 | 融合增加一次 hybrid 调用；P95 latency gate ≤ 200ms overhead |
| 混合绑定 | 按 graph_domain 分桶，不假设单域 |
| 旧数据 | NULL graph_domain 按 medical 处理，不破坏现有行为 |
| 依赖缺失 | jieba 必须；spaCy 可选降级；CI 双场景验证 |
| 容量 | 通用域全库构图后需监控 trigraph_entities 行数和构图耗时 |

---

## 十三、表述修正

| v1 表述 | v2 修正 |
|---------|---------|
| 「医学 NER 零回归风险」 | 「目标是零行为变更，需回归验证」 |
| 「所有 KB 检索」 | 「review 流水线的 retrieve_evidence 路径（Phase 2 扩展其他入口）」|
| 「只要有三图就触发」 | 「多层门控 + Graph/Hybrid 融合」 |
| 「4-5 天」 | 「8-10 天（含评测和灰度准备）」 |
