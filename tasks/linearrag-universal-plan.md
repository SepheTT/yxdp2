# LinearRAG 全场景泛化方案

> 状态：待评审
> 日期：2026-04-01
> 目标：让 LinearRAG 服务于所有 KB，不限领域，不需要为每个领域手动配词典

---

## 1. 现状与目标

### 现状

LinearRAG 当前只在医药领域生效：
- 实体识别依赖硬编码的药品词典（369 药品 + 302 别名）和疾病词典（264 条）
- 查询路由依赖 47 个医药关系关键词（"禁忌"、"剂量调整"等）
- 三元图全局共享，只包含医药实体
- 非医药 KB 的查询全部降级为混合检索（BM25 + 向量）

### 目标

- 任何 KB（药学指南、法律法规、技术标准、企业制度、临床路径……）入库后自动拥有实体图谱
- 查询时自动判断是否走 LinearRAG，不需要人工标注领域
- 医药领域的现有精度不下降（保留药品/疾病词典作为增强层）
- 对入库速度的影响可控（每个 KB 多花几分钟，不是几小时）

---

## 2. 核心设计

### 2.1 每个 KB 自建实体图谱

不再依赖全局领域词典。每个 KB 在入库时自动从文档中提取实体，构建该 KB 专属的三元图。

```
入库流程（现有）：
  文档上传 → 分块 → 向量化 → BM25 索引

入库流程（新增）：
  文档上传 → 分块 → 向量化 → BM25 索引
                   → 实体抽取（LLM）→ 写入 kb_entities
                   → 构建 KB 级三元图 → 写入 kb_trigraph_*
```

### 2.2 实体抽取方式：复用现有 LLM 通道

不引入额外模型。入库时每个 chunk 调一次现有 LLM（kimi-k2.5 或院内部署的模型），提取关键实体。

Prompt：
```
从以下文本中提取所有关键实体（专有名词、术语、人名、机构名、法规名、药品名、疾病名、技术概念、标准编号等），只返回 JSON 数组，不要解释。

文本：
{chunk_text}
```

成本估算：
- 每个 chunk ~600 input tokens + ~100 output tokens
- 一个 50 篇文档的 KB ≈ 1500 次调用 ≈ 105 万 tokens
- 按 kimi 价格约 ¥2/KB

### 2.3 查询路由：实体覆盖率替代关键词

去掉硬编码的 47 个关系关键词。改为：

1. 用户查询到达时，对该 KB 的 `kb_entities` 词表做快速匹配
2. 命中 ≥1 个实体 → 走 LinearRAG
3. 命中 0 个 → 降级为混合检索

匹配方式：
- 精确匹配（query 包含 entity_text）
- 子串匹配（entity_text 是 query 的子串）
- 可选：向量相似度匹配（entity embedding vs query embedding，top-k 阈值过滤）

### 2.4 三元图从全局改为 KB 级别

| 维度 | 现在 | 改后 |
|------|------|------|
| 粒度 | 全局一张图（所有 KB 共享） | 每个 KB 一张图 |
| 节点 | 医药实体（固定词典） | 该 KB 文档中抽取的实体 |
| 边 | 医药共现关系 | 该 KB 文档中的共现关系 |
| 构建时机 | 部署时预构建 | 入库时自动构建 |

### 2.5 医药增强层保留

医药领域 KB 入库时，除了 LLM 抽取的通用实体，还叠加现有词典匹配的药品/疾病实体。两个来源去重合并后一起进三元图。

```
医药 KB：LLM 抽取实体 ∪ 药品词典匹配 ∪ 疾病词典匹配 → 三元图
其他 KB：LLM 抽取实体 → 三元图
```

这样医药场景精度不下降，其他场景也有实体图谱。

---

## 3. 数据模型

### 3.1 新增表：kb_entities

```sql
CREATE TABLE kb_entities (
    entity_id       UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    kb_id           UUID NOT NULL REFERENCES knowledge_bases(kb_id),
    doc_id          UUID REFERENCES kb_documents(doc_id),
    chunk_id        UUID REFERENCES retrieval_chunks(chunk_id),
    entity_text     VARCHAR(500) NOT NULL,
    entity_type     VARCHAR(50),         -- 'drug', 'disease', 'law', 'standard', 'concept', 'person', 'org', ...
    source          VARCHAR(20) NOT NULL, -- 'llm', 'dictionary', 'statistical'
    frequency       INT DEFAULT 1,
    created_at      TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX idx_kb_entities_kb ON kb_entities(kb_id);
CREATE INDEX idx_kb_entities_text ON kb_entities(kb_id, entity_text);
CREATE INDEX idx_kb_entities_chunk ON kb_entities(chunk_id);
```

### 3.2 新增表：kb_entity_cooccurrence

实体共现关系（同一 chunk 或同一句中出现的实体对）：

```sql
CREATE TABLE kb_entity_cooccurrence (
    kb_id           UUID NOT NULL,
    entity_a        VARCHAR(500) NOT NULL,
    entity_b        VARCHAR(500) NOT NULL,
    cooccur_count   INT DEFAULT 1,        -- 共现次数
    cooccur_type    VARCHAR(20) DEFAULT 'chunk', -- 'chunk' | 'sentence'
    PRIMARY KEY (kb_id, entity_a, entity_b)
);

CREATE INDEX idx_kb_cooccur_a ON kb_entity_cooccurrence(kb_id, entity_a);
```

### 3.3 新增表：kb_entity_contain

chunk 包含哪些实体（三元图的"包含边"）：

```sql
CREATE TABLE kb_entity_contain (
    kb_id           UUID NOT NULL,
    chunk_id        UUID NOT NULL,
    entity_text     VARCHAR(500) NOT NULL,
    weight          FLOAT DEFAULT 1.0,
    PRIMARY KEY (kb_id, chunk_id, entity_text)
);

CREATE INDEX idx_kb_contain_entity ON kb_entity_contain(kb_id, entity_text);
```

### 3.4 KB 元数据扩展

在现有 `knowledge_bases` 表加字段（或新表）：

```sql
ALTER TABLE knowledge_bases ADD COLUMN trigraph_status VARCHAR(20) DEFAULT 'none';
-- 'none' | 'building' | 'ready' | 'failed'
ALTER TABLE knowledge_bases ADD COLUMN trigraph_entity_count INT DEFAULT 0;
ALTER TABLE knowledge_bases ADD COLUMN trigraph_built_at TIMESTAMPTZ;
```

---

## 4. 实现

### 4.1 新建文件

#### `backend/app/retrieval/kb_entity_extractor.py`

实体抽取器：

```python
async def extract_entities_from_chunk(chunk_text: str, llm_client) -> list[dict]:
    """调用 LLM 从 chunk 中提取实体，返回 [{text, type}]"""

async def extract_entities_for_document(doc_id: str, chunks: list, llm_client, conn) -> int:
    """对一个文档的所有 chunk 做实体抽取，写入 kb_entities + kb_entity_contain"""

def merge_medical_dictionary_entities(kb_id: str, chunks: list, conn) -> int:
    """对医药 KB 叠加药品/疾病词典匹配结果"""
```

#### `backend/app/retrieval/kb_trigraph_builder.py`

KB 级别三元图构建：

```python
async def build_kb_trigraph(kb_id: str, conn) -> dict:
    """从 kb_entities 构建共现图，写入 kb_entity_cooccurrence"""

async def rebuild_kb_trigraph(kb_id: str, conn) -> dict:
    """清除旧图，重新构建"""
```

#### `backend/app/retrieval/kb_entity_activation.py`

通用实体激活（泛化现有 `entity_activation.py`）：

```python
def match_query_entities(query: str, kb_id: str, conn) -> list[dict]:
    """从 kb_entities 词表匹配查询中的实体"""

def activate_entities(matched: list, kb_id: str, conn, rounds=4, decay=0.6) -> dict:
    """共现传播激活，返回 {entity_text: activation_score}"""
```

#### `backend/app/retrieval/kb_linearrag.py`

KB 级别 LinearRAG 检索入口：

```python
def search_kb_linearrag(query: str, kb_id: str, doc_ids: list, conn, limit=40) -> tuple[list, dict]:
    """
    1. match_query_entities
    2. 如果命中 ≥1 → activate_entities → passage_retrieval
    3. 如果命中 0 → 返回 ([], {"fallback_reason": "no_entities"})
    """
```

### 4.2 修改文件

#### `backend/app/kb_worker.py`

KB 入库 worker 流程加实体抽取步骤：

```python
# 现有流程：
#   parse_document → chunk → embed → index_to_qdrant → index_to_pg_fts
#
# 新增：
#   → extract_entities（LLM 调用）
#   → build_kb_trigraph（构建共现图）
#   → update trigraph_status = 'ready'
```

实体抽取和三元图构建放在向量化之后，作为可选步骤（如果失败不影响基础检索）。

#### `backend/app/retrieval/pg_qdrant_stack.py`

检索入口集成 KB 级 LinearRAG：

```python
def search_kb_hybrid(query, doc_ids, ...):
    # 现有混合检索逻辑不变

def search_kb_with_linearrag(query, kb_id, doc_ids, conn, ...):
    # 新增：先尝试 KB 级 LinearRAG
    linearrag_hits, meta = search_kb_linearrag(query, kb_id, doc_ids, conn)
    if linearrag_hits:
        return linearrag_hits, meta
    # 降级
    return search_kb_hybrid(query, doc_ids, ...), {"fallback_reason": meta.get("fallback_reason")}
```

#### `backend/app/retrieval/query_router.py`

路由逻辑泛化：

```python
# 现在：
def should_use_linearrag(query, domain="medical"):
    # 检查 47 个关键词 + 医药 NER

# 改为：
def should_use_linearrag(query, kb_id, conn):
    # 检查 query 是否命中该 KB 的 entity 词表
    matched = match_query_entities(query, kb_id, conn)
    return len(matched) >= 1
```

#### `backend/app/graph/nodes/retrieve_evidence.py`

workflow 的检索节点调用新接口：

```python
# 如果 KB 有三元图（trigraph_status == 'ready'）→ 调 search_kb_with_linearrag
# 否则 → 调 search_kb_hybrid（现有逻辑）
```

### 4.3 不改的文件

| 文件 | 原因 |
|------|------|
| `medical_ner.py` | 保留，作为医药 KB 的增强层 |
| `drug_normalizer.py` | 保留，药品别名归一化继续有效 |
| `entity_activation.py` | 保留作为参考，新实现在 `kb_entity_activation.py` |
| `passage_retrieval.py` | 保留作为参考 |
| 前端 | 无需改动，检索改进对前端透明 |
| MCP 工具 | 无需改动 |
| Skill 执行 runtime | 无需改动 |

---

## 5. 入库流程时序

```
用户上传文档到 KB
    │
    ▼
kb_worker 拿到任务
    │
    ├─ 1. 解析文档（PDF/Word/...）          ← 已有
    ├─ 2. 分块                               ← 已有
    ├─ 3. 向量化 + 写入 Qdrant               ← 已有
    ├─ 4. BM25 索引 + 写入 pg FTS            ← 已有
    │
    ├─ 5. 实体抽取（新增）
    │      ├─ 遍历所有 chunk
    │      ├─ 每个 chunk 调 LLM 提取实体
    │      ├─ 如果是医药 KB → 叠加词典匹配
    │      ├─ 去重 → 写入 kb_entities + kb_entity_contain
    │      └─ 如果 LLM 调用失败 → 跳过该 chunk，不阻塞入库
    │
    ├─ 6. 构建三元图（新增）
    │      ├─ 从 kb_entities 统计共现关系
    │      ├─ 写入 kb_entity_cooccurrence
    │      └─ 更新 trigraph_status = 'ready'
    │
    └─ 7. 标记文档入库完成                    ← 已有
```

### 失败处理

- 步骤 5 失败（LLM 不可用）→ trigraph_status = 'failed'，基础检索正常工作
- 步骤 6 失败 → 同上
- 失败后可以手动触发重建（`trigraph_status = 'none'` → 重新入库触发）
- 不影响已有的向量检索和 BM25 检索

---

## 6. 查询流程时序

```
Skill 调用 search_skill_kb(query)
    │
    ▼
检索层：确定查询哪些 KB
    │
    ├─ 该 KB trigraph_status == 'ready'?
    │   ├─ 是 → match_query_entities(query, kb_id)
    │   │       ├─ 命中 ≥1 实体 → LinearRAG 激活传播 → 返回结果
    │   │       └─ 命中 0 实体 → 降级到混合检索
    │   └─ 否 → 直接走混合检索
    │
    └─ 返回检索结果给 Skill
```

---

## 7. 判断是否是医药 KB

需要知道一个 KB 是否应该叠加医药词典。两种方式：

**方式 A：KB 标签**（简单）
- `knowledge_bases` 表加 `domain` 字段（'medical', 'general', ...）
- 创建 KB 时用户选择或系统根据首批文档自动判断

**方式 B：自动检测**（免配置）
- 入库时统计 chunk 命中药品/疾病词典的比例
- 超过阈值（如 >10% 的 chunk 含药品/疾病）→ 自动标记为医药 KB → 叠加词典

**建议用方式 B**，不需要用户手动标注。

---

## 8. 性能考量

### 入库性能

| 步骤 | 耗时（50 篇文档 KB） |
|------|---------------------|
| 已有流程（解析+分块+向量化+FTS） | ~3-5 分钟 |
| 实体抽取（1500 chunks × 1s/chunk） | ~25 分钟（串行）/ ~5 分钟（并发 5） |
| 三元图构建 | ~10 秒（纯 DB 操作） |

实体抽取是主要开销。通过并发调用 LLM（5-10 并发）可以控制在 5-10 分钟内。

### 查询性能

| 步骤 | 耗时 |
|------|------|
| 实体匹配（查 kb_entities 表） | ~5ms（有索引） |
| 激活传播（4 轮，查 cooccurrence 表） | ~20ms |
| 段落检索（查 kb_entity_contain 表） | ~10ms |
| 总计 | ~35ms |

比混合检索（BM25 ~50ms + 向量 ~100ms）更快。

### 存储

| 数据 | 估算（50 篇文档 KB） |
|------|---------------------|
| kb_entities | ~5000 行 × 100 bytes ≈ 500KB |
| kb_entity_cooccurrence | ~20000 行 × 80 bytes ≈ 1.6MB |
| kb_entity_contain | ~15000 行 × 80 bytes ≈ 1.2MB |
| 总计 | ~3.3MB/KB |

可忽略。

---

## 9. 实施顺序

### PR 1：数据模型 + 实体抽取

- 新建 3 张表（kb_entities, kb_entity_cooccurrence, kb_entity_contain）
- knowledge_bases 加 trigraph 相关字段
- 新建 `kb_entity_extractor.py`（LLM 抽取 + 医药词典叠加）
- 单元测试：LLM 抽取 mock、词典匹配、去重逻辑

### PR 2：三元图构建 + KB Worker 集成

- 新建 `kb_trigraph_builder.py`
- kb_worker 入库流程加步骤 5、6
- 失败处理和 trigraph_status 管理
- 集成测试：入库一个测试 KB → 验证三元图已构建

### PR 3：查询侧集成

- 新建 `kb_entity_activation.py`、`kb_linearrag.py`
- 改造 `query_router.py`（实体覆盖率路由）
- 改造 `pg_qdrant_stack.py`（集成 KB 级 LinearRAG）
- `retrieve_evidence.py` 调用新接口
- 集成测试：查询命中实体时走 LinearRAG，不命中时降级

### PR 4：Backfill + 验证

- backfill 脚本：对已有 KB 补做实体抽取和三元图构建
- shadow 模式对比：LinearRAG vs 混合检索的检索结果
- 自动检测医药 KB 逻辑

### PR 依赖

```
PR1 数据模型 + 实体抽取 ──┐
                          ├── PR2 三元图 + Worker 集成
                          └── PR3 查询侧集成（依赖 PR1 的表）
                                    │
                               PR4 Backfill + 验证
```

PR1 完成后 PR2 和 PR3 可并行。

---

## 10. 验证方案

### 精度验证

准备 3 个测试 KB：
1. 药学指南 KB（验证医药精度不下降）
2. 法规文件 KB（验证通用场景有效）
3. 技术标准 KB（验证另一个通用领域）

每个 KB 准备 10 个测试查询，对比：
- LinearRAG 检索结果 vs 混合检索结果
- 人工判断哪个更准

### 回归验证

- 现有医药 LinearRAG 的单元测试全部通过
- 现有混合检索逻辑不变
- KB 入库流程：实体抽取失败时不阻塞基础入库

---

## 11. 不做的事

| 内容 | 原因 |
|------|------|
| 自定义实体类型体系 | 通用场景不需要预定义类型，LLM 自行判断 |
| 实体关系分类（如"禁忌"、"适应症"） | 共现关系已足够，关系分类在通用场景无法穷举 |
| 前端实体图谱可视化 | 后续可做，本轮不需要 |
| 跨 KB 的实体关联 | 每个 KB 独立，不做跨库关联 |
| 实时增量更新三元图 | 文档追加入库时触发该文档的实体抽取 + 增量更新共现图即可，不做实时流 |
| 额外部署 NER 模型 | 复用现有 LLM 通道 |
