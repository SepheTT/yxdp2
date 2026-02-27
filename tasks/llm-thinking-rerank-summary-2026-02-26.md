# LLM / Thinking / Rerank 测试总结（2026-02-26）

## 1) 今日已完成的实测与结论

### 1.1 MiniMax 官方端点模型可用性与速度
- 测试脚本：`backend/scripts/llm_latency_probe.py`
- 端点：`https://api.minimaxi.com/v1/chat/completions`
- 通用参数：`runs=10`、`warmup=1`、`max_tokens=2000`、`json_mode=true`

结果：
- `MiniMax-M2.5`：可用，`10/10` 成功。
  - 历史实测（同脚本）：平均 `11.623s`，中位 `8.629s`，P90 `21.100s`，最小 `4.476s`，最大 `22.671s`。
- `MiniMax-M2.5-highspeed`：模型名被识别，但账号套餐不支持，`10/10` 失败（HTTP 500）。
  - 错误正文：`your current code plan not support model, MiniMax-M2.5-highspeed (2061)`
- `M2.5-highspeed`：模型名不被识别，`10/10` 失败（HTTP 400）。
  - 错误正文：`invalid params, unknown model 'm2.5-highspeed' (2013)`

结论：
- 当前账号在 MiniMax 官方端点下，稳定可用的是 `MiniMax-M2.5`。
- `highspeed` 系列在当前 key/套餐下不可直接落地。

---

### 1.2 为什么单次点评会有 44 次 LLM 调用
本次统计口径是“业务层 call_structured 调用次数”，不是底层 HTTP 请求次数。

实测分解：
- `extract_segment_facts`: 1
- `skill_reasoning`: 6
- `rerank_evidence`: 18
- `assess_medication_finding`: 18
- `generate_report`: 1
- 合计：`44`

核心原因：
- `rerank_evidence` 与 `assess_medication_finding` 都是“按 finding 逐条调用”，finding 数一旦上来会线性放大。
- `skill_reasoning` 会按规则分组拆分调用（`MAX_RULES_PER_LLM_CALL = 8`），规则多时会拆成多组。

补充：
- 这 44 次每次还可能内部重试（默认最多 `LLM_RETRY_ATTEMPTS + 1`）。
- 所以底层 HTTP 请求上限可能显著高于 44。

---

## 2) 关于“关闭 thinking”的结论

### 2.1 当前代码的行为
在 `LLMClient._remote_response` 中：
- 总是走 chat completions
- 当 `LLM_REASONING_SPLIT=true` 时，会附带：
  - `extra_body: {"reasoning_split": true}`

结论：
- 现在“thinking 相关”唯一显式开关就是 `LLM_REASONING_SPLIT`。
- 设置 `LLM_REASONING_SPLIT=false` 后，会移除该字段，是当前代码层面最直接的“关闭 thinking 输出拆分”方式。

### 2.2 Anthropic 示例是否可直接套用
- 你给的示例是 `anthropic.messages.create(...)` 的 SDK 形态。
- 我们当前实现是 OpenAI 兼容的 `/v1/chat/completions` 形态（非 Anthropic SDK）。

结论：
- Anthropic 示例不能直接原样迁移到现有调用栈。
- 现阶段应先用供应商 OpenAI 兼容文档支持的参数控制 thinking（若支持），否则通过 `LLM_REASONING_SPLIT=false` 先做最小化。

---

## 3) 关于 rerank 模型的结论（关键）

### 3.1 现状
主流程 `retrieve_evidence` 里，重排调用的是：
- `llm_rerank_evidence(...)` -> `LLMClient.call_structured(task_name="rerank_evidence")`
- 也就是使用 `LLM_MODEL_NAME`（当前是 `MiniMax-M2.5`）

这意味着：
- 当前 rerank 不是专用小模型，而是占用了主 LLM 配额和时延预算。

### 3.2 为什么没有用专用 reranker
仓库里确实有专用 cross-encoder reranker：
- `app/retrieval/reranker.py`（默认模型 `BAAI/bge-reranker-v2-m3`）

但问题是：
- 该 reranker 目前只在 `pre_retrieve_kb.py` 节点中使用。
- 当前生产主 workflow 并未挂载 `pre_retrieve_kb` 节点。
- 同时 `RERANKER_ENABLED` 默认值是 `false`。

结论：
- “有模型但没接主链路 + 默认未开启”，导致现网 rerank 实际走 LLM。

---

## 4) 本轮建议（供下一轮开发执行）

1. 立即把 `retrieve_evidence` 的 rerank 改为“专用 reranker 优先，LLM rerank 兜底”。
2. 打开 `RERANKER_ENABLED=true`，并验证运行环境可加载 `BAAI/bge-reranker-v2-m3`。
3. 将 `LLM_REASONING_SPLIT=false` 作为默认生产参数先落地，先减小 thinking 相关不确定性。
4. 为 rerank 与 assess 增加 run 级预算（例如每 run 的最大远端调用数），防止 finding 爆发导致延迟失控。
5. 统一埋点输出：
   - 业务层调用数（按 task）
   - 底层 HTTP 请求数（含重试）
   - 每 task 的成功率与 P50/P90

---

## 5) 一句话总评
当前慢的根因不是单一“模型慢”，而是“调用拓扑 + rerank 走大模型 + 失败重试叠加”；先把 rerank 切到专用模型，再控调用预算，收益会最直接。
