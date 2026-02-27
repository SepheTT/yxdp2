# LLM 调用优化：Rerank 切专用模型 + 超时降级

## Context

Codex 调研发现单次点评有 **44 次 LLM 调用**（rerank=18, assess=18, reasoning=6, extract=1, report=1）。当前 rerank 使用主 LLM（MiniMax-M2.5，平均 11.6s/次），而仓库已有专用 BGE cross-encoder reranker（`BAAI/bge-reranker-v2-m3`）但未接入主链路。这是延迟失控的直接根因。

详见 `tasks/llm-thinking-rerank-summary-2026-02-26.md`。

## 改动清单

### Step 1: retrieve_evidence 的 rerank 切到专用 reranker

**文件**: `backend/app/graph/nodes/retrieve_evidence.py`

当前 L559-576 硬编码调用 `llm_rerank_evidence(rerank_input)`。改为：

1. 当 `RERANKER_ENABLED=true` 时，调用 `reranker.rerank(query, candidates, top_k=8)` 替代 LLM rerank
2. 当 `RERANKER_ENABLED=false` 时，保留 LLM rerank 作为兜底
3. 这不影响 `_ensure_source_coverage()` 等后续逻辑，因为 rerank 只负责排序+选择 top-K

**关键接口适配**：
- BGE reranker 输入：`(query: str, documents: list[dict], top_k=8, text_key="text")`
- BGE reranker 输出：排序后的 `list[dict]`，含 `_rerank_score`
- 当前 LLM rerank 输入：dict with `candidates[].text` + `query`
- 当前 LLM rerank 输出：`EvidenceRerankResult` with `selected_chunk_ids[]`

适配方式：将 BGE 返回的 top-K documents 转为与 LLM rerank 相同的后续处理格式（按 chunk_id 筛选）。

**已有实现可复用**：
- `backend/app/retrieval/reranker.py` — `rerank()` 函数，完整实现
- `backend/app/graph/nodes/pre_retrieve_kb.py` L122-125 — 参考调用方式

### Step 2: assess_findings 节点级超时 + 安全降级

**文件**: `backend/app/graph/nodes/assess_findings.py`（或相关文件）

Codex §32 发现 `assess_findings_with_llm` 在 timeout=25s 时长阻塞。需要：

1. 单 finding 超时降级：`llm_assess_medication_finding` 加 per-call 超时（默认 20s），超时时使用 rule_engine 本地评估结果
2. 批次总预算：`assess_timeout_budget = min(90, N_findings * 15)` 秒，超预算后剩余 findings 直接使用本地结果
3. 记录 `timeout_count` / `timeout_findings` 到 warning

### Step 3: 按 task 拆分超时配置

**文件**: `backend/app/core/config.py`

新增分 task 超时配置（环境变量，有默认值）：
- `LLM_SKILL_REASONING_TIMEOUT` (默认 30s)
- `LLM_ASSESS_TIMEOUT` (默认 20s)
- `LLM_RERANK_TIMEOUT` (默认 15s)
- `LLM_EXTRACT_TIMEOUT` (默认 30s)

当前 `LLM_TIMEOUT_SECONDS` 保留作为全局 fallback。

### Step 4: LLM_REASONING_SPLIT 默认改为 false

**文件**: `backend/app/core/config.py`

将 `LLM_REASONING_SPLIT` 默认值从 `true` 改为 `false`，减少 thinking 相关不确定性。

### Step 5: 可观测性埋点

**文件**: `backend/app/graph/nodes/retrieve_evidence.py`

在 `retrieval_trace` 中增加：
- `rerank_method`: "bge_reranker" | "llm_rerank" | "none"
- `rerank_latency_ms`: 单次 rerank 耗时
- `rerank_total_ms`: 所有 finding 的 rerank 总耗时

## 关键文件

| 文件 | 操作 |
|------|------|
| `backend/app/graph/nodes/retrieve_evidence.py` | 核心改动：rerank 切换 |
| `backend/app/retrieval/reranker.py` | 已有，复用 |
| `backend/app/core/config.py` | 新增分 task 超时 + reasoning_split 默认值 |
| `backend/app/graph/nodes/assess_findings.py` | 超时降级（需确认实际文件名） |
| `backend/app/llm/client.py` | 可能需适配 per-task timeout |

## 验证

```bash
# 1. 全量单测
PYTHONPYCACHEPREFIX=/tmp/pycache backend/.venv/bin/python -m pytest backend/tests/unit/ -v

# 2. 确认 rerank 切换生效（mock 模式）
RERANKER_ENABLED=true LLM_MOCK_MODE=true python -m pytest backend/tests/unit/test_phase_d_evidence_consistency.py -v

# 3. 真实病历复跑对比（需 DB + LLM）
# 对比 rerank_method 字段确认走 bge_reranker
```

测试覆盖：
1. `RERANKER_ENABLED=true` 时 retrieve_evidence 使用 BGE reranker
2. `RERANKER_ENABLED=false` 时 fallback 到 LLM rerank
3. assess_findings 单 finding 超时时降级到本地结果
4. assess_findings 批次预算耗尽时剩余 findings 降级
5. 分 task 超时配置正确加载
6. 全量 109+ 现有单测无回归
