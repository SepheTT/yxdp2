# KB / case chunks 落盘架构优化评估 — 2026-05-18

## 背景

代码核实结论：
- **KB 文档** 进 `kb_chunks`（doc_id + chunk_order 主表），并镜像到 `retrieval_chunks`（source_scope='kb'）
- **case 病历** 只进 `retrieval_chunks`（source_scope='case'，按 case_id+case_version 或 run_id 分组），不进 kb_chunks
- 病历另外还落 `pdf_page` 表（按页 raw_text/ocr_text，由 `populate_chart_assets` 节点写入）和 `files.inline_context`（兜底文本）

关键代码位置：
- `backend/app/services/kb_service.py:236` — kb_chunks 写入
- `backend/app/retrieval/pg_qdrant_stack.py:75-139` — `index_kb_chunks` / `index_case_chunks`
- `backend/app/retrieval/pg_fts.py:158` — `upsert_retrieval_chunks`（source_scope ∈ {kb, case}）
- `backend/app/graph/nodes/retrieve_evidence.py:815` — case chunks 入 retrieval_chunks 触发点
- `backend/app/services/general_task_service.py:2892` — `read_uploaded_file` 工具只查 kb_chunks
- `backend/app/services/chart_asset_populator.py:83` — pdf_page 写入

## 现状的设计理由

### 1. 两张 chunks 表角色不同

| 表 | 角色 | 关键索引 |
|---|---|---|
| `kb_chunks` | KB 文档业务主表（doc_id + chunk_order 持久语义） | `idx_kb_chunks_doc_order` (B-tree) — 顺序分页 |
| `retrieval_chunks` | 统一检索引擎（FTS + 混合检索） | `GIN(chunk_tsv)` — 全文检索 |

`kb_chunks` 被多处业务逻辑引用：KB 详情页、`read_uploaded_file`、LinearRAG 段落图（trigraph_builder / passage_retrieval）、KB 重建索引（kb_worker）、storage_cleanup_service 等。

### 2. case 病历不适配 kb_chunks 语义

- 生命周期：ephemeral（跟 run/case 走），KB 是长期持久
- 标识符：`case_id::v{N}::xxx` 或 `run_id::xxx`，没有 doc_id
- 隔离性：严格 case 隔离，不跨 case 复用
- 不需要 KB 详情页/分段读 API

把病历塞进 kb_chunks 会让"知识库"概念失真——KB 是"被检索的依据"，病历是"被分析的对象"。

### 3. retrieval_chunks 的统一是必要妥协

case 病历也要参与混合检索（BM25 + vector + RRF），但又不能跨 case 串。`source_scope + case_id + case_version` 这套 facet 用过滤而非分表实现隔离，避免检索代码双份。

## 现状的问题

### 问题 1：双写一致性靠人工保证（高优先级）

KB 入库流程：
1. `kb_service.replace_document_chunks` 用同一 conn 写 `kb_chunks`
2. 同步调 `index_kb_chunks()` 写 `retrieval_chunks` + 推 Qdrant

两步不是原子操作。第二步内部还要触发 embedding 调用、远程写入，失败容易留孤儿。PR#25 修过的"KB 入库可靠性"是这条线，但补强空间仍在。

### 问题 2：存储冗余（中优先级）

`kb_chunks.chunk_text` 和 `retrieval_chunks.chunk_text`（带 tsvector）实际上是同一份文本存了两遍。大 KB 量下是真金白银的存储成本。

### 问题 3：访问接口不统一（高优先级）

`read_uploaded_file` 工具只查 `kb_chunks`（`general_task_service.py:2892`），case 场景下病历**完全读不进 general agent 的工具调用**——只能走 `inline_context` 兜底或不让 general skill 接触 case 病历。如果想"用通用 chat skill 解读病历"，接口断裂。

### 问题 4：case 数据增长无 GC（中优先级）

`retrieval_chunks` 按 case_version 累加，每次重跑都新增。schema 有 `case_version` 列但没看到自动 TTL / old version GC。`storage_cleanup_service.py:23` 已把 kb_chunks 纳入清理，retrieval_chunks 的 case 数据似乎只能被动跟随 case/run 删除。

## 优化方案

按 "ROI 由高到低" 排：

### A. 补强双写一致性 — 推荐立即做

**收益**：高（解决孤儿数据/可靠性问题）
**成本**：低

- `replace_document_chunks` + `upsert_retrieval_chunks` 包同事务，失败回滚 kb_chunks
- Qdrant 推送做 "先 commit DB，再异步 retry" 的 outbox 模式（写一张 `kb_index_outbox` 表，worker 消费）
- 健康检查脚本（孤儿/缺失）周期化运行

延续 PR#25 的思路。是真正能避免现场事故的改动。

### B. 统一 `read_uploaded_file` 接口 — 推荐次优先做

**收益**：高（打通 general/case 流水线，扩大可组合性）
**成本**：中

- 改 `read_uploaded_file` 按文件归属分发：
  - KB 文件 → 查 `kb_chunks`
  - case 病历 → 查 `retrieval_chunks where source_scope='case' and (case_id=? or run_id=?)`
- 严格 case 隔离：拒绝跨 case 文件 ID
- 让 general skill 也能在 case 上下文里读病历

### C. case 数据 GC — 建议提前埋点

**收益**：中（避免存储慢热失控）
**成本**：低-中

- 按 case_version 保留最近 N 版（建议 N=3），自动清理
  `DELETE FROM retrieval_chunks WHERE source_scope='case' AND case_id=? AND case_version < max-N`
- 联动审计 `pdf_page` 表是否同步清理
- 加入 storage_cleanup_service 的清理目标

### D. 砍掉 kb_chunks — 暂缓

**收益**：中（消除双写 + 存储冗余 + KB/case 完全对称）
**成本**：高 + 风险

- 理论可行：`retrieval_chunks` 加 `chunk_order` 列即可承担 kb_chunks 所有职责
- 但要触及至少 6 处查询：
  - `read_uploaded_file`
  - `kb.py` KB 详情接口
  - `kb_worker` rebuild 索引
  - LinearRAG `passage_retrieval` / `trigraph_builder`
  - `storage_cleanup_service`
  - `library_file_service`
- 索引性能要补：`retrieval_chunks` 缺 `(source_scope, doc_id, chunk_order)` 的 B-tree，顺序分页性能可能退化
- 数据迁移要小心（双写 → 切读 → 停旧表）

**判断**：典型的"做了不挣钱、不做也能跑"的重构。除非 KB 存储成本/双写故障率成为业务可见痛点，否则收益不抵风险。

## 建议执行顺序

1. **第一阶段（本季度）**
   - A：双写一致性（事务化 + outbox + 健康检查）
   - B：read_uploaded_file 接口统一（打通 general/case 工具）
2. **第二阶段（视容量增长）**
   - C：case GC 策略 + 接入 storage_cleanup_service
3. **第三阶段（暂不计划）**
   - D：合并 chunks 表，需业务侧出现明显信号

## 一句话总结

现在的设计**不是过度抽象，而是"KB 主表 + 检索镜像"自然演化的结果**。真正值得动手的是 **双写一致性**（A）和 **case/general 访问接口的对称性**（B）。结构性合并两张表的 ROI 在当前数据量下不高。

## 关联

- 历史 PR：#25（KB 入库可靠性 — 锁逻辑、孤儿修复、健康检查）
- 涉及组件：kb_service、retrieve_evidence、read_uploaded_file（general_task_service）、storage_cleanup_service
- 配套 schema：kb_chunks、retrieval_chunks、pdf_page、files.inline_context
