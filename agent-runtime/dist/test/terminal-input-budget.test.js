import assert from "node:assert/strict";
import test from "node:test";
import { validateContract } from "../contracts.js";
import { buildTerminalInputBudgetContext } from "../providers/yxdp-python-tool-gateway.js";
test("terminal input projection equals the next serialized model request with unicode history", () => {
    const invocationId = "018f7d1a-3b4c-7def-8abc-1234567890ab";
    const assistant = {
        role: "assistant",
        content: [{
                type: "toolCall",
                id: "call-open-7",
                name: "document_source_quote",
                arguments: { action: "open", cursor_ref: "cursor-next" },
            }],
        api: "yxdp-python-gateway-v1",
        provider: "yxdp-python-gateway",
        model: "default_agent_turn_v1",
        usage: {},
        stopReason: "toolUse",
        timestamp: 1_725_000_000_007,
    };
    const modelPayload = {
        schema_version: "agent-runtime.v1",
        logical_call_id: "018f7d1a-3b4c-7def-8abc-1234567890aa",
        run_id: "run-budget",
        session_id: "session-budget",
        attempt_id: "attempt-budget",
        task_name: "default_agent_turn_v1",
        model: {
            provider: "yxdp-python-gateway",
            id: "default_agent_turn_v1",
            api: "yxdp-python-gateway-v1",
        },
        context: {
            systemPrompt: "仅选择已读完整原文。",
            messages: [{ role: "user", content: "较长问题：请定位完整限定条件。".repeat(300), timestamp: 1_725_000_000_001 }],
            tools: [],
        },
        options: { maxTokens: 16_384 },
        grant_id: "grant-budget",
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload,
        assistantMessage: assistant,
        invocationId,
        toolCallId: "call-open-7",
        toolName: "document_source_quote",
    });
    assert.equal(validateContract("tool-invocation.schema.json", {
        schema_version: "agent-runtime.v1",
        invocation_id: invocationId,
        run_id: "run-budget",
        attempt_id: "attempt-budget",
        tool_batch_id: "batch-budget",
        tool_batch_size: 1,
        tool_batch_index: 0,
        tool_name: "document_source_quote",
        args: { action: "open", cursor_ref: "cursor-next" },
        args_hash: "a".repeat(64),
        grant_id: "grant-budget",
        grant_token: "B".repeat(43),
        deadline_at: "2026-09-06T01:02:03.004000Z",
        cancellation_id: "cancel-budget",
        replay_policy: "safe",
        host_context: projection,
    }).valid, true);
    const publicationResult = {
        contract_version: "default-agent-controlled-excerpt-tool/v4",
        phase: "open",
        terminal: false,
        control: "continue",
        allowed_actions: ["select", "stop"],
        units: [
            { unit_ref: "unit-1", text: "窗口一：“原文”含反斜杠 \\ 与换行\n不得删除否定和前提。" },
            { unit_ref: "unit-2", text: "窗口二：较早已读单元仍须保留。" },
        ],
    };
    const exactNext = structuredClone(modelPayload);
    exactNext.context.messages.push({
        role: "assistant",
        content: assistant.content,
        timestamp: assistant.timestamp,
    }, {
        role: "toolResult",
        toolCallId: "call-open-7",
        toolName: "document_source_quote",
        content: [{ type: "text", text: JSON.stringify(publicationResult) }],
        isError: false,
        timestamp: 9_999_999_999_999,
    });
    const projectedBytes = Number(projection.terminal_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify(JSON.stringify(publicationResult)), "utf8")
        + Number(projection.terminal_request_suffix_bytes);
    assert.equal(projectedBytes, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
test("isolated reviewer projection includes the signed execution option override", () => {
    const continuationPayload = {
        schema_version: "agent-runtime.v1",
        context: { systemPrompt: "generator", messages: [], tools: [] },
        options: { maxTokens: 8192, temperature: 0.1, parallelToolCalls: false },
    };
    const isolatedContext = {
        systemPrompt: "reviewer",
        messages: [{ role: "user", content: "{\"candidate\":true}", timestamp: 0 }],
        tools: [{ name: "document_source_quote", parameters: { type: "object" } }],
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload: continuationPayload,
        continuationPayload,
        assistantMessage: {
            role: "assistant",
            content: [{
                    type: "toolCall",
                    id: "call-explain",
                    name: "document_source_quote",
                    arguments: { action: "explain" },
                }],
            timestamp: 1,
        },
        invocationId: "018f7d1a-3b4c-7def-8abc-1234567890ac",
        toolCallId: "call-explain",
        toolName: "document_source_quote",
        isolatedReviewExecution: {
            maxTokens: 16_384,
            temperature: 0,
            parallelToolCalls: false,
        },
    });
    const exactNext = structuredClone(continuationPayload);
    exactNext.context = isolatedContext;
    exactNext.options = {
        ...exactNext.options,
        maxTokens: 16_384,
        temperature: 0,
        parallelToolCalls: false,
    };
    const projectedBytes = Number(projection.isolated_context_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify(isolatedContext), "utf8")
        + Number(projection.isolated_context_request_suffix_bytes);
    assert.equal(projectedBytes, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
test("completion preflight budgets its actual isolated payload instead of the parent continuation", () => {
    const modelPayload = {
        schema_version: "agent-runtime.v1",
        context: {
            systemPrompt: "You are the completion preflight for one ordinary Chat turn. Judge once.",
            messages: [{ role: "user", content: "frozen candidate", timestamp: 1 }],
            tools: [{ name: "document_source_quote" }],
        },
        options: { maxTokens: 16_384 },
    };
    const continuationPayload = structuredClone(modelPayload);
    continuationPayload.context.systemPrompt = "ordinary parent";
    continuationPayload.context.messages = [{
            role: "user", content: "父级历史".repeat(100_000), timestamp: 1,
        }];
    const assistant = {
        role: "assistant",
        content: [{
                type: "toolCall", id: "completion-call", name: "document_source_quote",
                arguments: { action: "completion_review" },
            }],
        timestamp: 2,
    };
    const projection = buildTerminalInputBudgetContext({
        modelPayload,
        continuationPayload,
        assistantMessage: assistant,
        invocationId: "018f7d1a-3b4c-7def-8abc-1234567890ad",
        toolCallId: "completion-call",
        toolName: "document_source_quote",
    });
    assert.ok(Number(projection.terminal_request_prefix_bytes) < 262_144);
    const exactNext = structuredClone(modelPayload);
    exactNext.context.messages.push({ role: "assistant", content: assistant.content, timestamp: 2 }, {
        role: "toolResult", toolCallId: "completion-call", toolName: "document_source_quote",
        content: [{ type: "text", text: "RESULT" }], isError: false,
        timestamp: 9_999_999_999_999,
    });
    const measured = Number(projection.terminal_request_prefix_bytes)
        + Buffer.byteLength(JSON.stringify("RESULT"), "utf8")
        + Number(projection.terminal_request_suffix_bytes);
    assert.equal(measured, Buffer.byteLength(JSON.stringify(exactNext), "utf8"));
});
//# sourceMappingURL=terminal-input-budget.test.js.map