# Claude Phase 6 Plan Closure Review — Round 4

**Reviewer:** Claude Code, Opus 5, xhigh, fresh read-only context

**Session:** `0a8630ef-6d8e-4aa6-a730-ab20682ad7a1`

**Reviewed base:** `a964c182a050c0dff80db67c32f6789db01f5597`

**Target:** `tasks/pi-agent-runtime-v1-phase6-wiring-plan-2026-08-15.md`

**Reviewer result:** `VERDICT: CHANGES_REQUIRED`

## 1. 总体判断

P1-A wire identity 已完全闭环。P1-B 的三成员 projection shape 与合成父行决策已闭，但 `document_grounded_answer` 的持久恢复源选错：child run `general_runs` 并没有 durable `grounded_fact_sets`。

## 2. P1-A

**CLOSED**

§6.4.1 已覆盖：

- model request matched task/id pair；
- runtime constants profile map；
- Node per-profile gateway；
- Python expected-task route binding/qualification；
- Chat CapabilityGrant scope 与 DB binding 交叉校验；
- runtime/completion 类型、schema、DB CHECK、binding/tool/readiness/internal API 硬编码；
- host-finalizer completion mode 与 Default Agent verifier；
- 旧 authoring/effect payload 兼容及 golden/hash/双端负向。

现有所有非测试 profile identity hardcode 均已被计划点名，没有任意 task 注入路径。

## 3. P1-B

**PARTIAL**

已闭：

- Artifact metadata / `knowledge_grounding` / `document_grounded_answer` 三成员 shape；
- 不覆盖无关 key；
- 一个合成父 tool-call + 一个合成 tool-result；
- Pi 内部逐条 tool row 不进 `chat_messages`；
- Node event 与前端 progress 词表映射。

未闭：

- `grounded_fact_sets` 没有被 child `general_runs` 的 output/trace 持久；现有 `build_general_run_trace_payload` 不保留该 key。
- 因此 finalizer 无法按当前计划从 child run DB row 恢复，crash 后会静默丢失 `document_grounded_answer`。

正确真相源是 `run_skill` async terminal ToolReceipt：`tool-receipt.schema.json.result` 允许扩展，`domain_tool_receipts.result_json` 是 immutable JSONB，而成功 child-skill terminal payload 已可携 `grounded_fact_sets`。

## 4. 精确修订

1. §5.4：把 durable source 改为当前 Run 的 terminal `run_skill` ToolReceipt `result.grounded_fact_sets`。
2. §6.3：finalizer 从 immutable Receipt 解包该字段，再调 Python 现有 projector。
3. §6.5 `run_skill` parity 行：冻结 success Receipt 必须携该数据及 hash/ref。
4. §7 6B fixture：从 terminal Receipt 重建 `document-grounded-answer`，覆盖 restart/reconnect。

## 5. 就绪度

- Phase 6A: READY。
- Phase 6B: NOT READY，仅阻断于上述 Receipt 恢复源。
- Phase 6C: NOT READY，依赖 6B。

VERDICT: CHANGES_REQUIRED
