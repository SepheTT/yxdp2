---
agent: Claude Code
timestamp: 2026-02-23T22:30:00+08:00
---

# Cowork Bridge

## Session Summary

本次会话完成了两项主要工作：

**1. 规则推理 LLM 调用并行化（已完成）：** 对 `run_skill_reasoning` 节点进行了重构，将原来的"所有规则一次性传给 LLM"改为按 `target_med_group` 分组后用 `ThreadPoolExecutor` 并行调用。新增了 `_group_rules_by_med_group()`、`_reason_one_group()`、`_postprocess_finding()` 三个辅助函数，单组时跳过线程池避免开销，多组时 `max_workers=min(4, len(groups))`。语法检查通过。

**2. KB 分块质量深度诊断（已完成分析，待实现修复）：** 用户反映 KB 知识库产生了 85,200 个 chunk，大多只有几十个字符。通过查询 PostgreSQL 数据库确认：66% 的 chunk 不到 50 字符，37% 不到 20 字符（包含单字符 `.`、`•`、数字）。追踪了完整的 KB 上传→解析→分块→索引→检索链路，对比了设计文档中规划的技术路径 vs 实际实现，给出了严格的改进意见。

## Key Changes

- `backend/app/graph/nodes/run_skill_reasoning.py` — 新增 `concurrent.futures` import、`_group_rules_by_med_group()`（按药物组分组规则）、`_reason_one_group()`（单组 LLM 调用封装）、`_postprocess_finding()`（finding 后处理提取）；重写核心循环支持单组直调/多组并行

## Decisions Made

1. **并行化分组 key = `target_med_group`**：已由 `normalize_rules()` 自动注入，语义天然适合分组
2. **单组不开线程池**：避免只有 1 组时的额外线程开销
3. **部分失败不触发 legacy fallback**：多组并行时，个别组失败仅记录 error，其他组结果保留
4. **KB 分块修复方案确定为两级策略**：(1) 先做段落合并预处理+最小长度过滤（零成本立即修复碎片）；(2) 再接入已有的 `semantic_chunker.py` 做精细化语义分块

## Pending Tasks

按优先级排序：

- [ ] **[P0] 修复 KB 分块质量** — 这是整个检索系统的地基问题
  - 在 `chunker.py` 的 `chunk_pages()` 中加入短段落合并逻辑（同页相邻短段落合并到 chunk_size）
  - 加入最小长度过滤（< 10 字符的 chunk 直接丢弃）
  - 将 `semantic_chunker.py` 接入 `kb_service.py` 的 `_build_document_chunks()` 管线
  - 修复 `semantic_chunker.py` 中的 bug：`_get_default_embed_fn()` 引用 `embed_batch` 但实际函数名是 `embed_texts`
  - `semantic_chunk()` 接收 `text: str` 但 KB 管线传的是 `pages: list[dict]`，需要适配
- [ ] **[P1] embedding batch 化** — `vector_qdrant.py` 中 `upsert_semantic_chunks()` 逐条调 `embed_single()`，85K chunk = 85K 次 HTTP roundtrip，应改用 `embed_texts()` 批量调用
- [ ] **[P2] KB 上传异步化** — 当前 `create_kb_document()` 在 HTTP 请求线程内同步执行全部解析+分块+索引，应接入 ARQ 异步队列
- [ ] **[P3] 重新索引已有 KB 文档** — 用新分块策略重新处理所有已导入的 KB 文档，可通过 `ensure_kb_chunk_index(conn, force=True)` 或新建批量重索引脚本

## Blockers & Notes

### 核心问题量化数据
- **retrieval_chunks 表**：总计 87,848 条（KB: 85,200 + Case: 2,648）
- **KB chunk 长度分布**：<20 chars: 32,240 (37.8%) | 20-49: 24,367 (28.6%) | 50-99: 10,983 | 100-199: 10,340 | 200-499: 5,295 | 500+: 1,975
- **最大文档** `prabhakaran` 有 9,130 个 chunk 全部在 page=1，说明 pypdf 把整个 PDF 提取成 1 页文本，然后 `_split_paragraphs()` 按 `\n\n` 拆出 1000+ 个碎片段落

### 根因链路
```
pypdf 提取 → 文本充满 \n\n 分隔碎片（标点/编号/表格残片/页眉页脚）
  → _split_paragraphs() 每个碎片当独立段落
  → _chunk_units() 每段 < 700 字符直接原样保留
  → 1 字符的 "." 也变成独立 chunk
  → BM25 空 tsvector + 向量检索噪音 + RRF 融合无意义
  → 整个检索管线（混合搜索/LLM再排/BGE重排）在垃圾数据上运行
```

### 已有但未启用的组件
- `backend/app/retrieval/semantic_chunker.py`：完整的语义分块器（基于 embedding 相似度切分），从未接入 KB 管线
- `backend/app/llm/embedding.py` 的 `embed_texts()`：支持批量 embedding，但 Qdrant 索引只用了逐条的 `embed_single()`

### 关键文件参考
| 文件 | 作用 |
|------|------|
| `backend/app/parsing/chunker.py` | 当前字符分块器（需要改造） |
| `backend/app/retrieval/semantic_chunker.py` | 语义分块器（需要接入） |
| `backend/app/services/kb_service.py` | KB 上传+索引服务（分块入口在 `_build_document_chunks()`） |
| `backend/app/retrieval/vector_qdrant.py` | Qdrant 向量索引（embed 逐条调用需改 batch） |
| `backend/app/retrieval/pg_qdrant_stack.py` | 混合检索栈 |
| `backend/app/graph/nodes/pre_retrieve_kb.py` | 规则级预检索 |
| `backend/app/graph/nodes/retrieve_evidence.py` | Finding 级证据检索 |

## Context

- **分支**: main
- **未提交改动**: `run_skill_reasoning.py` 的并行化重构（已完成未 commit）
- **数据库**: PostgreSQL 16 @ `postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review`
- **向量库**: Qdrant @ `http://127.0.0.1:6333`
- **设计文档**: `METHOD_DISTILLATION_AND_EVIDENCE_RUNTIME.md`（最高优先级规范）、`00_READ_FIRST_FOR_CODER_CLAUDE.md`
- **用户意图**: 已完成讨论分析阶段，下次会话直接进入 P0 分块质量修复的实现
