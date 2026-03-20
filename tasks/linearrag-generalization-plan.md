# LinearRAG 通用化改造计划

> 状态：**待 Codex 评审**
> 创建时间：2026-03-20

---

## Context

LinearRAG 三图检索系统当前被硬锁在药学场景（47 个药学关键词 + DRUG/DISEASE 实体门控 + 医学文档类型限制）。平台已演进为通用 AI Skill 执行平台，需要让所有 KB 检索都能受益于 LinearRAG 的实体图谱精准检索能力。

用户决策：
- **泛化方式**：多领域扩展（可插拔领域词典，医学域保持不变）
- **构建范围**：所有 KB 文档都构建三图

---

## 当前三个锁

### Lock 1: Query Router（`backend/app/retrieval/linearrag/query_router.py`）
- 47 个硬编码药学关键词（"禁忌"、"相互作用"、"剂量调整"等）
- 必须包含 DRUG 或 DISEASE 实体才触发 LinearRAG
- 非药学查询一律走混合检索

### Lock 2: NER 系统（`backend/app/retrieval/linearrag/medical_ner.py`）
- 5 个硬编码实体类型：DRUG, DISEASE, SYMPTOM, LAB, PROCEDURE
- 字典文件：drug_names.txt（369 条）、disease_names.txt（264 条）
- 7 个正则全是药学后缀（药品后缀、疾病后缀、检验项代码）
- spaCy 模型：zh_core_web_sm（通用中文，不是医学专用）

### Lock 3: 三图构建资格（`backend/app/services/ingest_service.py`）
- `TRIGRAPH_ELIGIBLE_DOC_TYPES = {"guideline", "paper", "consensus"}`——只有医学文档类型
- `TRIGRAPH_MIN_CHUNKS = 3`——最低分块数

### 已经领域无关的部分（不需要改）
- 数据库 schema：`trigraph_entities.entity_type` 是自由字符串，无类型约束
- 实体激活算法：对任何实体类型通用，传播逻辑不依赖类型
- 段落检索：纯基于激活分数 + contain 边，无类型假设
- RRF 融合和混合检索集成
- 回退级联（5 级优雅降级）

---

## 改造思路

引入 `NerStrategy` 策略模式，按领域分发 NER 实现。医学域完全委托现有代码（零回归风险），通用域用 spaCy + jieba 名词短语提取。域信号从 Skill 的 `execution_profile` 推导（`medical_strict` → medical，其余 → general）。

新增 `FEATURE_LINEARRAG_GENERAL` 开关，独立于现有 `FEATURE_LINEARRAG`。

---

## Phase 1: NER 抽象层（核心解锁）

**新建** `backend/app/retrieval/linearrag/ner_strategy.py`

```python
class NerEntity(NamedTuple):
    text: str
    type: str     # 自由类型：DRUG, DISEASE, PERSON, ORG, CONCEPT, KEYWORD 等
    start: int
    end: int

class NerStrategy(Protocol):
    def extract_entities(self, text: str) -> list[NerEntity]: ...
    def get_canonical(self, entity_text: str, entity_type: str) -> str | None: ...
    @property
    def domain(self) -> str: ...

def get_ner_strategy(domain: str = "medical") -> NerStrategy:
    """工厂：返回对应领域的 NER 策略。"""
    if domain == "medical":
        return MedicalNerStrategy()
    return GeneralNerStrategy()
```

### MedicalNerStrategy
纯委托，调用现有 `medical_ner.extract_entities()` + `drug_normalizer.get_canonical_for_entity()`。对 `medical_ner.py` 内部零修改。

### GeneralNerStrategy
- Layer 1: spaCy `zh_core_web_sm` NER → PERSON, ORG, GPE, LOC, EVENT 等标准类型
- Layer 2: jieba 分词 + POS 过滤（n/nr/ns/nt/nz）→ CONCEPT 类型
- Layer 3: 高频 2-4 字 CJK n-gram 兜底 → KEYWORD 类型
- `get_canonical()` 返回 None（通用域不做别名规范化）

### 兼容处理
`medical_ner.py` 加别名 `NerEntity = MedicalEntity`，现有代码继续工作。

---

## Phase 2: Query Router 领域化

**修改** `backend/app/retrieval/linearrag/query_router.py`

```python
def should_use_linearrag(
    query: str,
    query_entities: list,
    *,
    domain: str = "medical",          # 新参数
    has_trigraph_data: bool = False,   # 新参数
) -> RouterDecision:
```

| 领域 | 路由逻辑 |
|------|---------|
| medical | 不变：47 关键词 + DRUG/DISEASE 门控 |
| general | 只要文档有三图数据就触发（跳过关键词门控），由激活阶段自然过滤 |

理由：通用域无法预知什么关键词"有关系"，不如让实体激活和段落检索自己判断。没有三图数据时走混合检索。

---

## Phase 3: Trigraph Builder 领域化

**修改** `backend/app/retrieval/linearrag/trigraph_builder.py`

```python
def build_trigraph_for_document(
    conn,
    *,
    doc_id: str,
    domain: str = "medical",  # 新参数
) -> dict[str, int]:
```

内部调 `get_ner_strategy(domain)` 提取实体。医学域走现有 NER，通用域走 GeneralNerStrategy。

canonicalization 委托给 strategy 的 `get_canonical()` 方法，`drug_normalizer.py` 本身不改。

---

## Phase 4: 去掉构建限制

### 4.1 修改 `should_build_trigraph`（`ingest_service.py`）

```python
def should_build_trigraph(*, doc_type, chunk_count, is_skill_bound=False):
    if get_settings().feature_linearrag_general:
        return chunk_count >= TRIGRAPH_MIN_CHUNKS  # 所有文档，只要分块够
    # 旧逻辑不变
    ...
```

### 4.2 修改 `_index_document_chunks`（`kb_service.py`）

新增辅助函数 `_resolve_document_domain(conn, doc_id)`：
- 查文档绑定的 Skill，有 `medical_strict` → "medical"，否则 → "general"
- domain 传给 `build_trigraph_for_document()`

### 4.3 修改 backfill CLI（`backfill.py`）

支持 `--domain` 参数（默认按文档绑定自动推断）。

---

## Phase 5: Entity Activation 领域化

**修改** `backend/app/retrieval/linearrag/entity_activation.py`

```python
def activate_entities(
    conn,
    *,
    query: str,
    doc_ids: list[str],
    domain: str = "medical",  # 新参数
    ...
) -> tuple[dict[str, float], str | None]:
```

- 查询侧 NER：改为 `get_ner_strategy(domain).extract_entities(query)`
- 医学域：保留药物别名规范化路径
- 通用域：跳过药物规范化，用实体 text 直接匹配
- 精确匹配 / substring / 语义 / 共现传播逻辑不变

---

## Phase 6: 检索链路集成

### 6.1 修改 `pg_qdrant_stack.py`

`search_kb_linearrag_with_meta()` 新增 `domain` 参数，透传到 router + activation。

新增轻量检查：
```python
def _has_trigraph_data(conn, doc_ids: list[str]) -> bool:
    """检查文档是否有三图数据。"""
    row = fetch_one(conn,
        "SELECT 1 FROM trigraph_entities WHERE doc_id IN (...) AND entity_type != %s LIMIT 1",
        (*doc_ids, BACKFILL_EMPTY_SENTINEL))
    return row is not None
```

### 6.2 修改 `retrieve_evidence.py`

从 `state["execution_profile"]` 推导 `linearrag_domain`，传入检索函数。

---

## Phase 7: Feature Flag

**修改** `backend/app/core/config.py`

```python
feature_linearrag_general: bool  # 新增
# env: FEATURE_LINEARRAG_GENERAL=false（默认关闭）
```

行为矩阵：

| FEATURE_LINEARRAG | FEATURE_LINEARRAG_GENERAL | 行为 |
|---|---|---|
| false | * | 无 LinearRAG |
| true | false | 仅医学域 LinearRAG（当前行为） |
| true | true | 全域 LinearRAG |

---

## 实施顺序

```
Phase 7 (flag)  →  Phase 1 (NER 抽象)  →  Phase 3 (builder)  →  Phase 4 (去限制)
                                        →  Phase 2 (router)   →  Phase 5 (activation)  →  Phase 6 (集成)
```

Phase 1 完成后 Phase 2/3 可并行。

---

## 关键文件

| 文件 | 操作 |
|------|------|
| `backend/app/retrieval/linearrag/ner_strategy.py` | **新建** |
| `backend/app/retrieval/linearrag/medical_ner.py` | 加 NerEntity 别名 |
| `backend/app/retrieval/linearrag/query_router.py` | 加 domain + has_trigraph_data 参数 |
| `backend/app/retrieval/linearrag/trigraph_builder.py` | 加 domain 参数 |
| `backend/app/retrieval/linearrag/entity_activation.py` | 加 domain 参数 |
| `backend/app/retrieval/pg_qdrant_stack.py` | 加 domain 参数 + _has_trigraph_data |
| `backend/app/graph/nodes/retrieve_evidence.py` | 传 domain 到检索链路 |
| `backend/app/services/ingest_service.py` | should_build_trigraph 去限制 |
| `backend/app/services/kb_service.py` | _resolve_document_domain + 传 domain |
| `backend/app/retrieval/linearrag/backfill.py` | 加 --domain 参数 |
| `backend/app/core/config.py` | 新增 FEATURE_LINEARRAG_GENERAL |

---

## 验证

### 回归测试
- 现有 `test_linearrag.py`（T-L1 到 T-L12, T-R5）全部通过
- 现有 `test_linearrag_eval.py`（NER 评测 + router 准确度）全部通过

### 新增测试（`test_linearrag_general.py`）
| 编号 | 测试点 |
|------|--------|
| T-G1 | GeneralNerStrategy 从非医学中文提取 PERSON/ORG/CONCEPT 实体 |
| T-G2 | GeneralNerStrategy 对医学文本也能提取到实体（不为空） |
| T-G3 | MedicalNerStrategy 输出与现有 extract_entities() 完全一致 |
| T-G4 | Router domain=general + has_trigraph=True → use_linearrag=True |
| T-G5 | Router domain=general + has_trigraph=False → use_linearrag=False |
| T-G6 | Router domain=medical 行为不变（回归守卫） |
| T-G7 | build_trigraph(domain=general) 对通用文本创建实体 |
| T-G8 | should_build_trigraph + GENERAL=true 接受任何 doc_type |
| T-G9 | should_build_trigraph + GENERAL=false 保持旧门控 |
| T-G10 | E2E：通用域查询 → 三图激活 → 段落检索 → 命中 |
| T-G11 | GENERAL=false → 通用域查询走混合检索 |
| T-G12 | Backfill --domain=general 对非医学文档构建三图 |

---

## 风险分析

| 风险 | 缓解措施 |
|------|---------|
| 医学 NER 回归 | MedicalNerStrategy 纯委托，medical_ner.py 内部零修改 |
| 通用 NER 质量 | spaCy zh_core_web_sm 中文 NER 一般，但激活回退级联兜底 |
| 性能（jieba 分词） | 三图构建是异步任务，+50ms/chunk 可接受 |
| 数据库 | 零 schema 变更，entity_type 本来就是自由字符串 |
| 历史数据 | 现有三图数据不动，新通用域三图是增量的，backfill --force 可重建 |

---

## 预估工作量：4-5 天
