# PR7: LinearRAG — KB 检索层升级（Canonical vFinal）

> 本文档为唯一执行基线。历史评审记录见末尾附录。

## Context

Wave 1（PR1-PR6 + PR-K）已全部合并。当前 KB 检索使用 BM25 (PG FTS) + Qdrant 向量 → RRF 融合 → BGE rerank，审计暴露"检索命中池过宽（40/63）、重排不稳定"。

PR7 引入 LinearRAG（ICLR'26）的 Tri-Graph 两阶段检索替换 KB 检索层：通过实体激活精准定位段落，替代全库向量搜索后 rerank。Case 检索保持不变。Feature Flag `feature_linearrag` 控制切换（默认 off）。

**红线 R8**：`retrieve_evidence` 节点输入输出接口（GraphState 契约）不变。

**权威参考**：`tasks/unified-integration-plan-2026-02-28.md` SS4 + `tasks/unified-integration-plan-claude-review-2026-02-28.md` CP-2/CP-6

---

## 锁定约束（不可变更）

1. `search_kb_linearrag(*, query, doc_ids, top_k=40) -> list[dict]` — 公开接口，不接收外部 `conn`，内部 `with get_conn()`
2. `search_kb_linearrag_with_meta(*, query, doc_ids, top_k=40) -> tuple[list[dict], dict]` — 内部函数，返回 `(hits, meta)`，meta 包含 `fallback_reason`
3. `_index_document_chunks()` 集成 Tri-Graph 时必须 `SAVEPOINT -> RELEASE / ROLLBACK TO SAVEPOINT`
4. 语义回退硬预算：每 finding 最多 1 次 embedding；候选实体上限 32；超时 2000ms
   - embedding 子步骤超时/异常：不终止主流程，跳过语义匹配，继续用精确+substring 结果
   - 主流程（NER/SQL 查询）异常：由 `_with_meta` 捕获，立即 fallback hybrid
5. 审计字段：trace_entry 新增 `linearrag_used: bool` + `linearrag_fallback_reason: str | None`
6. `linearrag_fallback_reason` 枚举值：`no_doc_ids | no_activated_entities | empty_passages | activation_timeout | activation_error`
7. `retrieve_evidence` flag on 分支调用 `search_kb_linearrag_with_meta`，从 meta 写入审计字段
8. Backfill 固定为 CLI（`if __name__ == "__main__"`），不新增 admin API 路由
9. Backfill 查询条件：`WHERE index_status = 'success'`
10. `search_kb_linearrag` 输出必需字段：`chunk_id, text, doc_id, doc_title, doc_version, page_no, paragraph_id, source_scope, retrieval_score`

---

## 影响文件清单

**新建**：
1. `backend/app/retrieval/linearrag/__init__.py`
2. `backend/app/retrieval/linearrag/medical_ner.py` — 中文医疗 NER（spaCy + 规则回退）
3. `backend/app/retrieval/linearrag/trigraph_builder.py` — Tri-Graph 离线构建
4. `backend/app/retrieval/linearrag/entity_activation.py` — Stage 1 实体激活 + 性能预算
5. `backend/app/retrieval/linearrag/passage_retrieval.py` — Stage 2 Passage 排序
6. `backend/app/retrieval/linearrag/backfill.py` — 历史文档 Tri-Graph 回填 CLI
7. `backend/tests/unit/test_linearrag.py` — T-L1~T-L12 + T-R5

**修改**：
8. `backend/app/core/database_pg.py` — 新增 trigraph 表 + 复合索引
9. `backend/app/retrieval/pg_qdrant_stack.py` — 新增 `search_kb_linearrag()` + `search_kb_linearrag_with_meta()`
10. `backend/app/graph/nodes/retrieve_evidence.py` — L638 feature flag 分支 + 审计字段
11. `backend/app/services/kb_service.py` — SAVEPOINT 隔离 Tri-Graph 构建
12. `backend/pyproject.toml` — `[project.optional-dependencies]` 加 `linearrag = ["spacy>=3.7"]`

---

## Commit A: DB Schema

`database_pg.py` 的 `init_pg_tables()` 末尾追加：

```sql
-- 新表使用 TIMESTAMPTZ（增量标准化方向），历史表仍为 TEXT
CREATE TABLE IF NOT EXISTS trigraph_entities (
    entity_id TEXT PRIMARY KEY,
    entity_text TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tg_entities_doc ON trigraph_entities(doc_id);
CREATE INDEX IF NOT EXISTS idx_tg_entities_doc_text
  ON trigraph_entities(doc_id, entity_type, lower(entity_text));

CREATE TABLE IF NOT EXISTS trigraph_edges (
    edge_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    edge_type TEXT NOT NULL,
    doc_id TEXT NOT NULL,
    weight FLOAT DEFAULT 1.0,
    created_at TIMESTAMPTZ DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_tg_edges_doc ON trigraph_edges(doc_id);
CREATE INDEX IF NOT EXISTS idx_tg_edges_doc_type_entity
  ON trigraph_edges(doc_id, edge_type, entity_id);
CREATE INDEX IF NOT EXISTS idx_tg_edges_doc_type_source
  ON trigraph_edges(doc_id, edge_type, source_id);
```

`entity_type` 取值：`DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE`。
`edge_type` 取值：`contain / mention`。
`source_id` 格式：chunk 级为 `kb_chunk_id`，句子级为 `{chunk_id}::s{idx}`。

同时在文件顶部 SQLAlchemy `metadata` 区域添加对应 `Table` 对象（与现有 `kb_chunks` 风格一致）。

---

## Commit B: NER + Tri-Graph 构建器

### `backend/app/retrieval/linearrag/medical_ner.py`

```python
class MedicalEntity(NamedTuple):
    text: str
    type: str       # DRUG / DISEASE / SYMPTOM / LAB / PROCEDURE
    start: int
    end: int

def extract_entities(text: str) -> list[MedicalEntity]:
    """统一入口。spaCy 可用时优先，否则回退规则 NER。"""
```

- spaCy 延迟加载（`zh_core_web_sm`），无 spaCy 时静默回退规则 NER，不报错
- `_rule_based_ner(text)` 正则模式：
  - 药品后缀：片/胶囊/注射液/滴丸/颗粒
  - 疾病后缀：病/症/炎/癌/瘤
  - 检验项：ALT/AST/Cr/eGFR/WBC/HbA1c 等
  - 英文药名后缀：-in/-ol/-ne/-ab/-mab

**spaCy 依赖**：`pyproject.toml` 的 `[project.optional-dependencies]` 加 `linearrag = ["spacy>=3.7"]`，不进主依赖。

### `backend/app/retrieval/linearrag/trigraph_builder.py`

```python
def build_trigraph_for_document(conn, *, doc_id: str) -> dict[str, int]:
    """为单个 KB 文档构建 Tri-Graph。幂等（先 DELETE 旧数据再 INSERT）。
    Returns: {"entities": N, "contain_edges": M, "mention_edges": K}"""
```

流程：
1. `DELETE FROM trigraph_edges WHERE doc_id = %s`
2. `DELETE FROM trigraph_entities WHERE doc_id = %s`
3. `SELECT * FROM kb_chunks WHERE doc_id = %s ORDER BY chunk_order`
4. 对每个 chunk：`extract_entities(chunk_text)` -> 去重实体（同 doc_id 内 text+type 合并）-> INSERT `trigraph_entities`
5. Contain 边：chunk_id <-> entity_id -> INSERT `trigraph_edges(edge_type='contain')`
6. 拆句（`_split_sentences`：按中文句号/叹号/问号/分号/换行切分）-> 对每句 NER -> Mention 边：`{chunk_id}::s{idx}` <-> entity_id -> INSERT `trigraph_edges(edge_type='mention')`

---

## Commit C: 两阶段检索

### Stage 1: `backend/app/retrieval/linearrag/entity_activation.py`

```python
def activate_entities(
    conn, *, query: str, doc_ids: list[str],
    max_rounds: int = 4, activation_threshold: float = 0.5
) -> tuple[dict[str, float], str | None]:
    """返回 (activated_entities, embed_status)。
    embed_status: None=正常 | "timeout"=embedding超时 | "error"=embedding异常。
    空 query 返回 ({}, None)。"""
```

1. Query NER -> 种子实体（在 `trigraph_entities` 中精确匹配 `LOWER(entity_text)`，限定 `doc_id IN doc_ids`）
2. 无精确匹配 -> substring 匹配（`LOWER(entity_text) LIKE %s`）
3. 仍无匹配 -> embedding 语义回退（复用 `app.llm.embedding.embed_texts`）
   - **硬预算**：最多 1 次 embedding 请求，候选实体上限 32，超时 2000ms
   - **超时** -> 跳过语义匹配，`embed_status = "timeout"`，继续用精确+substring 结果
   - **其他异常** -> 跳过语义匹配，`embed_status = "error"`，继续用精确+substring 结果
   - embedding 子步骤失败**不终止主流程**，不抛异常
4. 迭代传播（<=4 轮）：通过 Mention 边 co-occurrence 找邻居实体，衰减系数 0.6/轮
5. 返回 `({entity_id: activation_score}, embed_status)`，score < threshold 的过滤掉

### Stage 2: `backend/app/retrieval/linearrag/passage_retrieval.py`

```python
def retrieve_passages(
    conn, *, activated_entities: dict[str, float],
    doc_ids: list[str], top_k: int = 40
) -> list[dict]:
    """返回 hit dict 列表。空 activated_entities 返回 []。"""
```

1. 通过 Contain 边：activated_entities -> chunk_ids + 聚合分数（`sum(activation_score * edge_weight)`）
2. `SELECT` from `kb_chunks JOIN kb_documents` 补全文本和元数据
3. 按聚合分数降序，取 top_k
4. 返回 hit dict，字段严格兼容 `search_kb_hybrid()` 输出：

```python
{
    "chunk_id": str,
    "text": str,
    "doc_id": str,
    "doc_title": str,
    "doc_version": str,
    "page_no": int | None,
    "paragraph_id": str | None,
    "source_scope": "kb",
    "retrieval_score": float,
    "_lexical_score": 0.0,
    "_semantic_score": 0.0,
}
```

---

## Commit D: `search_kb_linearrag()`

`backend/app/retrieval/pg_qdrant_stack.py` 新增两个函数：

```python
def search_kb_linearrag_with_meta(
    *, query: str, doc_ids: list[str], top_k: int = 40
) -> tuple[list[dict], dict]:
    """LinearRAG KB 检索（带元数据）。自管连接，输出兼容 search_kb_hybrid()。
    Returns: (hits, meta) where meta = {"fallback_reason": str | None}"""
    from app.retrieval.linearrag.entity_activation import activate_entities
    from app.retrieval.linearrag.passage_retrieval import retrieve_passages

    # 1. doc_ids 为空：直接返回空（不调 hybrid，hybrid 同样需要 doc_ids）
    if not doc_ids:
        return [], {"fallback_reason": "no_doc_ids"}

    # 2. 主流程（激活 + 检索），任一异常 -> fallback hybrid
    with get_conn() as conn:
        try:
            activated, embed_status = activate_entities(conn, query=query, doc_ids=doc_ids)

            # 3. 无激活实体 -> fallback（区分 timeout 导致 vs 纯粹无匹配）
            if not activated:
                if embed_status == "timeout":
                    reason = "activation_timeout"
                elif embed_status == "error":
                    reason = "activation_error"
                else:
                    reason = "no_activated_entities"
                return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k), {"fallback_reason": reason}

            # 4. 段落检索
            hits = retrieve_passages(conn, activated_entities=activated, doc_ids=doc_ids, top_k=top_k)
            if not hits:
                return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k), {"fallback_reason": "empty_passages"}
            return hits, {"fallback_reason": None}

        except Exception:
            return search_kb_hybrid(query=query, doc_ids=doc_ids, top_k=top_k), {"fallback_reason": "activation_error"}


def search_kb_linearrag(*, query: str, doc_ids: list[str], top_k: int = 40) -> list[dict]:
    """LinearRAG KB 检索（简洁接口）。自管连接，输出兼容 search_kb_hybrid()。"""
    hits, _ = search_kb_linearrag_with_meta(query=query, doc_ids=doc_ids, top_k=top_k)
    return hits
```

`fallback_reason` 枚举值（5 个固定值，trace_entry 仅允许这 5 个或 `None`）：

| 值 | 触发条件 | 产出路径 |
|----|----------|----------|
| `no_doc_ids` | `doc_ids` 为空 | `_with_meta` 入口判断 |
| `no_activated_entities` | NER + 精确/substring 均无匹配，embedding 正常但无结果 | `activate_entities` 返回 `({}, None)` |
| `activation_timeout` | embedding 子步骤超时，且精确/substring 也无结果 | `activate_entities` 返回 `({}, "timeout")` |
| `activation_error` | 主流程异常 或 embedding 异常且无其他结果 | `_with_meta` 捕获异常 或 `activate_entities` 返回 `({}, "error")` |
| `empty_passages` | 有激活实体但 contain 边未命中 chunk | `retrieve_passages` 返回 `[]` |

> **边界说明**：`no_doc_ids` 为 `search_kb_linearrag_with_meta()` 的函数级回退原因。在当前 `retrieve_evidence` 调用路径中（`if feature_linearrag and f_kb_doc_ids`），`doc_ids` 已由外层条件过滤，该值通常不可达；它保留用于函数被其他调用方直接使用时的防御。

---

## Commit E: `retrieve_evidence.py` flag 分支 + 审计字段

`backend/app/graph/nodes/retrieve_evidence.py` 内 `_retrieve_for_finding()` 函数（L638 附近）：

```python
# 原代码：
f_kb_hits = search_kb_hybrid(query=query, doc_ids=f_kb_doc_ids, top_k=40) if f_kb_doc_ids else []

# 改为：
_linearrag_used = False
_linearrag_fallback_reason = None
if get_settings().feature_linearrag and f_kb_doc_ids:
    f_kb_hits, _lr_meta = search_kb_linearrag_with_meta(query=query, doc_ids=f_kb_doc_ids, top_k=40)
    _linearrag_used = True
    _linearrag_fallback_reason = _lr_meta.get("fallback_reason")
elif f_kb_doc_ids:
    f_kb_hits = search_kb_hybrid(query=query, doc_ids=f_kb_doc_ids, top_k=40)
else:
    f_kb_hits = []
```

审计字段写入 trace_entry：

```python
trace_entry["linearrag_used"] = _linearrag_used
trace_entry["linearrag_fallback_reason"] = _linearrag_fallback_reason
```

注意：`_retrieve_for_finding()` 是嵌套函数，不接收 `conn`。`search_kb_linearrag_with_meta()` 自管连接，无需传入 `conn`。

需要在文件顶部添加 import：

```python
from app.retrieval.pg_qdrant_stack import search_kb_linearrag_with_meta
```

---

## Commit F: `kb_service.py` SAVEPOINT 集成

`backend/app/services/kb_service.py` 的 `_index_document_chunks()` return 前追加：

```python
if get_settings().feature_linearrag:
    try:
        conn.execute("SAVEPOINT trigraph_build")
        from app.retrieval.linearrag.trigraph_builder import build_trigraph_for_document
        build_trigraph_for_document(conn, doc_id=doc_id)
        conn.execute("RELEASE SAVEPOINT trigraph_build")
    except Exception as exc:
        conn.execute("ROLLBACK TO SAVEPOINT trigraph_build")
        logger.warning("Trigraph build failed for %s: %s", doc_id, exc)
```

psycopg 直接执行 SQL 字符串（项目现有风格，`execute(conn, sql, params)` 或 `conn.execute(sql)`）。Tri-Graph 构建失败不阻塞主索引流程。

---

## Commit G: Backfill CLI

`backend/app/retrieval/linearrag/backfill.py`

```python
def backfill_all(batch_size: int = 50) -> dict:
    """逐 doc 独立连接构建 Tri-Graph，失败跳过不中断。
    Returns: {"total": N, "success": M, "failed": K, "errors": [...]}"""
```

- 查询：`SELECT doc_id FROM kb_documents WHERE index_status = 'success'`
- 排除已有 trigraph 数据的 doc：`LEFT JOIN trigraph_entities ... WHERE te.entity_id IS NULL`
- 每个 doc 使用独立 `with get_conn() as conn` 连接
- 失败记录到 errors 列表，跳过继续

CLI 入口：

```python
if __name__ == "__main__":
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
    from app.core.database import init_db
    init_db()
    result = backfill_all()
    print(f"Backfill done: {result}")
```

---

## Commit H: 测试

`backend/tests/unit/test_linearrag.py`

| ID | 测试 | 方式 |
|----|------|------|
| T-L1 | `_rule_based_ner` 提取药品/疾病/检验项 | 直接调用，assert 实体类型和文本 |
| T-L2 | `extract_entities` 无 spaCy 回退正常工作 | mock spaCy 加载失败，验证结果非空 |
| T-L3 | `build_trigraph_for_document` 空文档 | mock fetch_all=[]，assert entities=0 |
| T-L4 | `build_trigraph_for_document` 有 chunks | mock chunks，assert entities>0, contain_edges>0 |
| T-L5 | `activate_entities` 空 query 返回空 | assert 返回 `({}, None)`（第一项为空 dict，第二项 embed_status 为 None） |
| T-L6 | `retrieve_passages` 空激活返回空 | assert 返回 [] |
| T-L7 | flag=false 时走旧路径 | mock settings -> assert `search_kb_hybrid` 被调用 |
| T-L8 | 三种降级场景 | mock 空实体/空段落/主流程异常 -> assert fallback 到 `search_kb_hybrid` |
| T-L9 | 输出字段兼容 | 构造 mock 数据 -> assert 9 个必需字段全部存在 |
| T-L10 | 构建异常不影响主索引 | mock SQL 异常 -> assert savepoint 回滚后主索引成功 |
| T-L11 | `_with_meta` 全部 5 种 reason 路径 | mock no_doc_ids/no_activated_entities/activation_timeout/activation_error/empty_passages -> assert 每种返回正确枚举值。注：`no_doc_ids` 来自函数直调（unit level），不是 `retrieve_evidence` 节点集成路径必达值 |
| T-L12 | trace_entry 透传审计字段 | mock flag on + `_with_meta` -> assert trace_entry 含 `linearrag_used` 和 `linearrag_fallback_reason` |
| T-R5 | `feature_linearrag` 默认 False | 清 env，assert settings.feature_linearrag == False |

---

## 回退与安全

- **Flag off（默认）**：`retrieve_evidence.py` L638 走原路径，零改动
- **Flag on + trigraph 为空**：`search_kb_linearrag()` 自动回退到 `search_kb_hybrid()`
- **Flag on + NER 失败**：规则 NER 兜底
- **Flag on + spaCy 未安装**：规则 NER 兜底
- **Tri-Graph 构建失败**：SAVEPOINT 回滚 + warning log，不阻塞 KB 索引
- **embedding 超时**：跳过语义匹配，继续用精确+substring 结果；若最终无激活实体则 fallback hybrid（reason=activation_timeout）

---

## 上线 Runbook

1. 部署代码（`FEATURE_LINEARRAG=false`，零影响）
2. `init_pg_tables()` 自动建表
3. 运行 backfill CLI：`cd backend && python -m app.retrieval.linearrag.backfill`
4. 校验覆盖率：`SELECT COUNT(DISTINCT doc_id) FROM trigraph_entities` vs `SELECT COUNT(*) FROM kb_documents WHERE index_status = 'success'`
5. Staging 灰度开启 `FEATURE_LINEARRAG=true`
6. 观察指标（至少 1 小时，覆盖 ≥20 次检索）：
   - KB 检索 P95 延迟 ≤ 2s（含 embedding 回退）
   - fallback 比例 ≤ 50%（超过说明 trigraph 覆盖不足或 NER 命中率过低）
   - 异常率（`activation_error`）≤ 5%
7. 生产逐步放量；任一指标超阈值可立即关 flag 回退

---

## Go / No-Go

**No-Go**（任一命中禁止合并）：
1. Flag off 时 `retrieve_evidence` 行为有任何变化
2. NER 模块 import 失败影响系统启动
3. Tri-Graph 构建失败阻塞 KB 索引（savepoint 未生效）
4. `search_kb_linearrag` 输出格式与 `search_kb_hybrid` 不兼容
5. 全量回归测试不通过
6. T-L1~T-L12 + T-R5 任一不通过
7. `linearrag_used` 与 `linearrag_fallback_reason` 在 flag on 路径无法稳定产出
8. Staging 灰度期间 KB 检索 P95 > 2s 或 fallback 比例 > 50% 或异常率 > 5%

**Go**：以上全部满足。

---

## 验证命令

```bash
cd /Users/ryan/Documents/dev/vscodeprjs/yxdp2 && source backend/.venv/bin/activate

# PR7 单测
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest backend.tests.unit.test_linearrag -v

# 全量回归
PYTHONPYCACHEPREFIX=/tmp/pycache LLM_MOCK_MODE=true python3 -m unittest discover -s backend/tests -p 'test_*.py' -v

# 前端（无改动，确认不回归）
cd frontend && npm run build
```

---

## 附录：评审历史（仅供追溯）

> 附录仅用于追溯评审过程，不代表当前 Canonical 主体仍存在对应缺陷。执行以正文锁定约束与 commit 章节为准。

### Codex 一审（2026-03-01）
- P0：事务隔离 — try/except 不够，需 SAVEPOINT
- P1-1：缺历史 backfill
- P1-2：embedding 回退无预算
- P1-3：索引不支撑查询
- P2-1：TIMESTAMPTZ 风格注释
- P2-2：测试矩阵扩展 T-L7~T-L10

### Claude 一审补充
- P0-2：conn 作用域错误 — `_retrieve_for_finding()` 无 conn，`search_kb_linearrag()` 必须自管连接

### Codex 二审（2026-03-01）
- 锁定 7 项决策：index_status='success'、自管连接、SAVEPOINT、CLI-only、复合索引、硬预算、审计字段
- 确定 8-commit 序列（A->H）

### Codex 三审（2026-03-01）
- 要求文档收敛为单一 Canonical vFinal
- 删除互斥定义，统一 conn/status/scope/Go/No-Go

### Codex 终审（2026-03-01）
- P1：`linearrag_fallback_reason` 数据链路未闭环 -> 新增 `search_kb_linearrag_with_meta()` 内部函数
- fallback_reason 枚举固定 5 值
- 补 T-L11 + T-L12
- 影响文件清单补 `pyproject.toml`

### Codex 终审补遗（2026-03-01）
- P1：`no_doc_ids` 和 `activation_timeout` 无稳定产出路径 -> `_with_meta` 入口增 doc_ids 空判断，`activate_entities` 返回 `(dict, embed_status)` 元组
- P2：异常处理语义冲突 -> 统一为：embedding 子步骤失败不终止主流程，主流程异常才 fallback
- P3：附录加"非现态缺陷"标识
- 以上全部已写入 Canonical 主体

### Codex 再次终审（2026-03-01）
- P1：T-L5 与函数签名冲突（`{}` vs `({}, None)`）-> 测试口径统一到 tuple 语义 ✅ 已消化
- P1：`回退与安全` 对 timeout 的描述仍是无条件 fallback -> 改为条件 fallback ✅ 已消化
- P2：`no_doc_ids` 在当前节点路径通常不可达 -> Commit D fallback 表 + T-L11 均已标注函数级边界 ✅ 已消化
