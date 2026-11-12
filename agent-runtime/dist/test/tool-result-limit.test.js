import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { Type } from "typebox";
import { validateContract } from "../contracts.js";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
import { MODEL_TOOL_RESULT_MAX_CHARS, limitModelToolResults } from "../runtime/tool-result-limit.js";
import { createYxdpPythonGateway } from "../providers/yxdp-python-gateway.js";
import { isolateControlledReviewRequest } from "../runtime/isolated-review-context.js";
function request(message) {
    const { role, toolCallId, toolName, content, isError, timestamp } = message;
    return { schema_version: "agent-runtime.v1", logical_call_id: "call", run_id: "r", session_id: "s",
        attempt_id: "a", task_name: "default_agent_turn_v1", grant_id: "g",
        model: { provider: "yxdp-python-gateway", api: "yxdp-python-gateway-v1", id: "default_agent_turn_v1" },
        context: { messages: [{ role, toolCallId, toolName, content, isError, timestamp }] }, options: {} };
}
for (const [name, objectKind] of [["document_source_quote", "用药"], ["task_list", "医保收费"],
    ["arbitrary_read_tool", "检查检验"]]) {
    test(`${name}/${objectKind}: oversized output becomes a bounded error and the next model turn completes`, async () => {
        const repo = new MemorySessionRepo();
        const session = await repo.create({ id: `large-${name}` });
        let requests = 0;
        const gateway = createYxdpPythonGateway({ baseUrl: "http://fixture.invalid", serviceToken: "x".repeat(32),
            modelId: "default_agent_turn_v1", authorization: () => ({ runId: `r-${name}`, sessionId: session.metadata.id,
                attemptId: "a", grantId: "g", grantToken: "fixture" }),
            fetch: async (_url, init) => {
                requests++;
                const body = JSON.parse(String(init?.body));
                if (requests === 2) {
                    assert.match(JSON.stringify(body.context.messages), /tool_result_too_large/);
                    assert.equal(validateContract("model-gateway-request.schema.json", body).valid, true);
                }
                const id = body.logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                const events = requests === 1 ? [
                    { ...prefix, event: "model.tool_call_start", id: "tool-call", name },
                    { ...prefix, event: "model.tool_call_done", id: "tool-call", name, args: {} },
                ] : [{ ...prefix, event: "model.delta", text: "请指定更小的范围后重试。" }];
                events.push({ ...prefix, event: "model.terminal", error_code: null, stop_reason: requests === 1 ? "toolUse" : "stop",
                    receipt: { schema_version: "agent-runtime.v1", logical_call_id: id, audit_call_id: `audit-${requests}`,
                        request_hash: "a".repeat(64), provider_id: "fixture", model_id: "fixture", model_name: "fixture", config_version: 1,
                        task_name: "default_agent_turn_v1", route_binding_id: "route", route_binding_epoch: 1, retry_index: 0,
                        status: "succeeded", usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, usage_unavailable: false },
                        elapsed_ms: 1, created_at: "2026-11-12T12:00:00.000000Z" } });
                return new Response(events.map(e => `data: ${JSON.stringify(e)}\n\n`).join(""), { headers: { "content-type": "text/event-stream" } });
            } });
        const adapter = await Phase2ManualDriveAdapter.create({ session, models: gateway.models, model: gateway.model,
            tools: [{ name, label: name, description: name, parameters: Type.Object({}),
                    execute: async () => ({ content: [{ type: "text", text: objectKind + "中".repeat(456816 - objectKind.length) }], details: { receipt: "original" } }) }] });
        try {
            const prepared = await adapter.prepare({ body: { run_id: `r-${name}`, session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "synthetic request", timestamp: 1 }], initial_grant_id: "g",
                    prepare_request_id: `prepare-${name}` }, grantExpiresAt: "2099-01-01T00:00:00.000000Z" });
            await adapter.drivePrepared(prepared.operation_id);
            assert.equal(requests, 2, "the real Node gateway must dispatch the continuation request");
            const entries = await session.findEntries({ type: "message", order: "asc" });
            const result = entries.find(e => e.type === "message" && e.message.role === "toolResult");
            assert.ok(result?.type === "message" && result.message.role === "toolResult");
            assert.ok(JSON.stringify(result.message.content).length > MODEL_TOOL_RESULT_MAX_CHARS, "canonical result must stay complete before model projection");
            const validation = validateContract("model-gateway-request.schema.json", limitModelToolResults(request(result.message)));
            assert.equal(validation.valid, true, JSON.stringify(validation.errors));
            assert.ok(entries.some(e => e.type === "message" && e.message.role === "assistant"
                && e.message.stopReason === "stop"));
            const original = { ...result.message, content: [{ type: "text", text: "中".repeat(456816) }] };
            assert.equal(validateContract("model-gateway-request.schema.json", request(original)).valid, false);
        }
        finally {
            await adapter.close();
            await repo.close();
        }
    });
}
test("normal output is byte-identical including the exact boundary and terminal metadata", async () => {
    for (const text of ["normal", "中".repeat(MODEL_TOOL_RESULT_MAX_CHARS)]) {
        const result = { content: [{ type: "text", text }], details: { receipt: "original" }, terminate: true };
        const payload = { context: { messages: [{ role: "toolResult", ...result }] } };
        assert.equal(limitModelToolResults(payload), payload);
    }
});
test("valid Unicode and multiple blocks stay unchanged; one oversized block is bounded", async () => {
    const normal = { content: [{ type: "text", text: "😀".repeat(MODEL_TOOL_RESULT_MAX_CHARS) },
            { type: "text", text: "中".repeat(100000) }], details: { receipt: "original" }, terminate: true };
    const normalPayload = { context: { messages: [{ role: "toolResult", ...normal }] } };
    assert.equal(validateContract("model-gateway-request.schema.json", request({ role: "toolResult",
        toolCallId: "unicode", toolName: "read", content: normal.content, isError: false, timestamp: 1 })).valid, true);
    assert.equal(limitModelToolResults(normalPayload), normalPayload);
    const result = { ...normal, content: [...normal.content, { type: "text",
                text: "😀".repeat(MODEL_TOOL_RESULT_MAX_CHARS + 1) }] };
    const payload = { context: { messages: [{ role: "toolResult", ...result }] } };
    const actual = limitModelToolResults(payload).context.messages[0];
    assert.equal(actual.details, result.details);
    assert.equal(actual.terminate, true);
    assert.match(actual.content[0].text, /tool_result_too_large/);
    assert.ok(actual.content[0].text.length < MODEL_TOOL_RESULT_MAX_CHARS);
    assert.equal(result.content.length, 3);
});
test("large successful canonical review carrier is projected before the generic cap", () => {
    const fixture = JSON.parse(readFileSync("src/test/fixtures/host-review-v23.json", "utf8"));
    for (const count of [1400, 3000]) {
        const result = { contract_version: "default-agent-controlled-excerpt-tool/v23", phase: "explain",
            status: "candidate_frozen_for_review", allowed_actions: ["review"],
            reviewer_context: fixture.reviewer_context,
            documents: Array.from({ length: count }, (_, n) => ({ id: n, title: "资料".repeat(100) })) };
        const text = JSON.stringify(result);
        assert.ok(text.length > MODEL_TOOL_RESULT_MAX_CHARS);
        const payload = { options: {}, context: { systemPrompt: "parent", tools: [], messages: [
                    { role: "user", content: "synthetic question", timestamp: 1 },
                    { role: "toolResult", toolName: "document_source_quote", toolCallId: "explain",
                        content: [{ type: "text", text }], isError: false, timestamp: 2 }
                ] } };
        const projected = isolateControlledReviewRequest(payload);
        assert.equal(limitModelToolResults(projected), projected);
        assert.ok(!JSON.stringify(projected).includes("tool_result_too_large"));
        assert.ok(!JSON.stringify(projected).includes('"documents"'));
        assert.equal(payload.context.messages[1].content[0].text, text);
    }
});
//# sourceMappingURL=tool-result-limit.test.js.map