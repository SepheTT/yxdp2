import assert from "node:assert/strict";
import test from "node:test";
import { createYxdpPythonGateway, YXDP_GATEWAY_API, YXDP_GATEWAY_PROVIDER, } from "../providers/yxdp-python-gateway.js";
const modelId = "general_capability_authoring_v1";
const authorization = {
    runId: "run-gateway-test",
    sessionId: "session-gateway-test",
    attemptId: "attempt-gateway-test",
    grantId: "grant-gateway-test",
    grantToken: "grant-token-transport-only",
};
const serviceToken = "python-service-token-32-characters-minimum";
function receipt(logicalCallId, taskName = modelId) {
    return {
        schema_version: "agent-runtime.v1",
        logical_call_id: logicalCallId,
        audit_call_id: "audit-gateway-test",
        request_hash: "a".repeat(64),
        provider_id: "provider-qualified",
        model_id: "model-qualified",
        model_name: "qualified-model",
        config_version: 7,
        task_name: taskName,
        route_binding_id: "route-gateway-test",
        route_binding_epoch: 1,
        retry_index: 0,
        status: "succeeded",
        usage: { input_tokens: 11, output_tokens: 4, total_tokens: 15, usage_unavailable: false },
        elapsed_ms: 12,
        created_at: "2026-08-15T01:02:03.004000Z",
    };
}
function streamResponse(events) {
    const body = events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join("");
    return new Response(body, { status: 200, headers: { "content-type": "text/event-stream" } });
}
function requestContext() {
    return {
        messages: [{ role: "user", content: "hello", timestamp: 1_723_597_444_123 }],
    };
}
test("custom provider exposes one synthetic identity and maps audit receipt to responseId", async () => {
    let capturedBody;
    let capturedHeaders;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId,
        authorization: () => authorization,
        fetch: async (_input, init) => {
            capturedBody = JSON.parse(String(init?.body));
            capturedHeaders = new Headers(init?.headers);
            const logicalCallId = String(capturedBody.logical_call_id);
            return streamResponse([
                { schema_version: "agent-runtime.v1", event: "model.delta", logical_call_id: logicalCallId, text: "done" },
                {
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(logicalCallId),
                },
            ]);
        },
    });
    assert.deepEqual(gateway.models.getProviders().map((provider) => provider.id), [YXDP_GATEWAY_PROVIDER]);
    assert.deepEqual(gateway.models.getModels().map((model) => [model.provider, model.id, model.api]), [
        [YXDP_GATEWAY_PROVIDER, modelId, YXDP_GATEWAY_API],
    ]);
    const message = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(message.responseId, "audit-gateway-test");
    assert.equal(message.stopReason, "stop");
    assert.equal(message.usage.input, 11);
    assert.equal(message.usage.output, 4);
    assert.equal(message.content[0]?.type, "text");
    assert.equal(message.content[0]?.type === "text" ? message.content[0].text : "", "done");
    assert.equal(capturedHeaders?.get("authorization"), `Bearer ${serviceToken}`);
    assert.equal(capturedHeaders?.get("x-agent-grant-token"), authorization.grantToken);
    assert.equal(JSON.stringify(capturedBody).includes(authorization.grantToken), false);
    assert.equal("provider_base" in (capturedBody ?? {}), false);
    assert.equal("api_key" in (capturedBody ?? {}), false);
});
test("default-agent requests carry the synthetic model output budget", async () => {
    const defaultAgentModelId = "default_agent_turn_v1";
    let capturedBody;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: defaultAgentModelId,
        authorization: () => authorization,
        fetch: async (_input, init) => {
            capturedBody = JSON.parse(String(init?.body));
            const logicalCallId = String(capturedBody.logical_call_id);
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(logicalCallId, defaultAgentModelId),
                }]);
        },
    });
    await gateway.models.completeSimple(gateway.model, requestContext());
    assert.deepEqual(capturedBody?.options, { maxTokens: 16_384 });
});
test("default-agent mode off preserves the legacy serialized context byte-for-byte", async () => {
    const defaultAgentModelId = "default_agent_turn_v1";
    let capturedContext;
    const telemetry = [];
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: defaultAgentModelId,
        authorization: () => authorization,
        contextBudget: { mode: "off", historyTurns: 4, historyChars: 12_000 },
        contextBudgetTelemetry: (event) => telemetry.push(event),
        fetch: async (_input, init) => {
            const request = JSON.parse(String(init?.body));
            capturedContext = request.context;
            const logicalCallId = String(request.logical_call_id);
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.deferred",
                    logical_call_id: logicalCallId,
                    handle: {
                        kind: "authoring_route_rebind",
                        handle_id: "off-mode-deferred",
                        run_id: authorization.runId,
                        route_change_descriptor: {
                            provider_id: "provider-qualified",
                            model_name: "qualified-model",
                            api_base_fingerprint: "b".repeat(64),
                            qualification_status: "qualified",
                            qualification_checked_at: "2026-08-15T01:02:03.004000Z",
                            expected_new_route_fingerprint: "c".repeat(64),
                        },
                    },
                }]);
        },
    });
    const context = {
        systemPrompt: "exact-system",
        messages: [
            { role: "user", content: "old-user", timestamp: 1 },
            {
                role: "assistant",
                content: [
                    { type: "thinking", thinking: "old-thinking" },
                    { type: "toolCall", id: "old-call", name: "search_skill_kb", arguments: { q: "exact" } },
                ],
                api: YXDP_GATEWAY_API,
                provider: YXDP_GATEWAY_PROVIDER,
                model: defaultAgentModelId,
                usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
                stopReason: "toolUse",
                timestamp: 2,
            },
            { role: "toolResult", toolCallId: "old-call", toolName: "search_skill_kb", content: [{ type: "text", text: "exact-result" }], isError: true, timestamp: 3 },
            { role: "user", content: [{ type: "text", text: "current-user" }], timestamp: 4 },
        ],
        tools: [{ name: "search_skill_kb", description: "exact-tool", parameters: { type: "object" } }],
    };
    const deferred = await gateway.models.completeSimple(gateway.model, context);
    assert.deepEqual(capturedContext, {
        systemPrompt: "exact-system",
        messages: [
            { role: "user", content: "old-user", timestamp: 1 },
            { role: "assistant", content: [
                    { type: "thinking", thinking: "old-thinking" },
                    { type: "toolCall", id: "old-call", name: "search_skill_kb", arguments: { q: "exact" } },
                ], timestamp: 2 },
            { role: "toolResult", toolCallId: "old-call", toolName: "search_skill_kb", content: [{ type: "text", text: "exact-result" }], isError: true, timestamp: 3 },
            { role: "user", content: [{ type: "text", text: "current-user" }], timestamp: 4 },
        ],
        tools: [{ name: "search_skill_kb", description: "exact-tool", parameters: { type: "object" } }],
    });
    assert.equal(deferred.stopReason, "deferred");
    assert.deepEqual(Object.keys((deferred.deferred?.data ?? {})).sort(), [
        "request",
        "routeChangeDescriptor",
    ]);
    assert.equal(telemetry.length, 0);
});
test("bounded projection is applied only to default-agent requests and emits content-free telemetry", async () => {
    const defaultAgentModelId = "default_agent_turn_v1";
    let capturedBody;
    const telemetry = [];
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: defaultAgentModelId,
        authorization: () => authorization,
        contextBudget: { mode: "bounded", historyTurns: 1, historyChars: 12_000 },
        contextBudgetTelemetry: (event) => telemetry.push(event),
        fetch: async (_input, init) => {
            capturedBody = JSON.parse(String(init?.body));
            const logicalCallId = String(capturedBody.logical_call_id);
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(logicalCallId, defaultAgentModelId),
                }]);
        },
    });
    const context = {
        messages: [
            { role: "user", content: "old-user-secret", timestamp: 1 },
            {
                role: "assistant",
                content: [
                    { type: "thinking", thinking: "old-thinking-secret" },
                    { type: "toolCall", id: "old-call", name: "search_skill_kb", arguments: { secret: "old" } },
                ],
                api: YXDP_GATEWAY_API,
                provider: YXDP_GATEWAY_PROVIDER,
                model: defaultAgentModelId,
                usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
                stopReason: "toolUse",
                timestamp: 2,
            },
            { role: "toolResult", toolCallId: "old-call", toolName: "search_skill_kb", content: [{ type: "text", text: "old-result-secret" }], isError: false, timestamp: 3 },
            {
                role: "assistant",
                content: [{ type: "text", text: "old-final" }],
                api: YXDP_GATEWAY_API,
                provider: YXDP_GATEWAY_PROVIDER,
                model: defaultAgentModelId,
                usage: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 } },
                stopReason: "stop",
                timestamp: 4,
            },
            { role: "user", content: "current-user-exact", timestamp: 5 },
        ],
    };
    await gateway.models.completeSimple(gateway.model, context);
    const serialized = JSON.stringify(capturedBody);
    assert.equal(serialized.includes("old-result-secret"), false);
    assert.equal(serialized.includes("old-thinking-secret"), false);
    assert.equal(serialized.includes("old-final"), true);
    assert.equal(serialized.includes("current-user-exact"), true);
    assert.equal(telemetry.length, 1);
    assert.equal(telemetry[0]?.run_id, authorization.runId);
    assert.equal(telemetry[0]?.attempt_id, authorization.attemptId);
    assert.equal(telemetry[0]?.provider_input_tokens, 11);
    assert.equal(telemetry[0]?.provider_output_tokens, 4);
    assert.equal(JSON.stringify(telemetry).includes("secret"), false);
});
test("bounded configuration does not project non-default synthetic tasks", async () => {
    let capturedContext;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId,
        authorization: () => authorization,
        contextBudget: { mode: "bounded", historyTurns: 1, historyChars: 2_000 },
        fetch: async (_input, init) => {
            const request = JSON.parse(String(init?.body));
            capturedContext = request.context;
            const logicalCallId = String(request.logical_call_id);
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(logicalCallId),
                }]);
        },
    });
    const context = {
        messages: [
            { role: "user", content: "historical", timestamp: 1 },
            { role: "user", content: "current", timestamp: 2 },
        ],
    };
    await gateway.models.completeSimple(gateway.model, context);
    assert.deepEqual(capturedContext, context);
});
test("bounded default-agent requests fail closed instead of clipping an oversized current turn", async () => {
    let fetchCount = 0;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: "default_agent_turn_v1",
        authorization: () => authorization,
        contextBudget: { mode: "bounded", historyTurns: 4, historyChars: 12_000 },
        fetch: async () => {
            fetchCount += 1;
            return new Response(null, { status: 500 });
        },
    });
    const result = await gateway.models.completeSimple(gateway.model, {
        messages: [{ role: "user", content: "x".repeat(262_145), timestamp: 1 }],
    });
    assert.equal(result.stopReason, "error");
    assert.match(result.errorMessage ?? "", /agent_runtime_model_request_invalid/);
    assert.equal(fetchCount, 0);
});
test("deferred handle remains stable until one fetch and cancel use the same request identity", async () => {
    const defaultAgentModelId = "default_agent_turn_v1";
    let mode = "deferred";
    let handleId = "";
    let fetchCount = 0;
    let cancelCount = 0;
    const telemetry = [];
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: defaultAgentModelId,
        authorization: () => authorization,
        contextBudget: { mode: "bounded", historyTurns: 4, historyChars: 12_000 },
        contextBudgetTelemetry: (event) => telemetry.push(event),
        fetch: async (input, init) => {
            const url = String(input);
            const request = JSON.parse(String(init?.body));
            const logicalCallId = String(request.logical_call_id);
            if (url.endsWith("/cancel")) {
                cancelCount += 1;
                return new Response(JSON.stringify({ cancelled: true }), { status: 200 });
            }
            if (url.includes("/deferred/"))
                fetchCount += 1;
            if (mode === "deferred") {
                handleId = handleId || "route-stable-handle";
                return streamResponse([{
                        schema_version: "agent-runtime.v1",
                        event: "model.deferred",
                        logical_call_id: logicalCallId,
                        handle: {
                            kind: "authoring_route_rebind",
                            handle_id: handleId,
                            run_id: authorization.runId,
                            route_change_descriptor: {
                                provider_id: "provider-qualified",
                                model_name: "qualified-model",
                                api_base_fingerprint: "b".repeat(64),
                                qualification_status: "qualified",
                                qualification_checked_at: "2026-08-15T01:02:03.004000Z",
                                expected_new_route_fingerprint: "c".repeat(64),
                            },
                        },
                    }]);
            }
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(logicalCallId, defaultAgentModelId),
                }]);
        },
    });
    const deferred = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(deferred.stopReason, "deferred");
    assert.equal(deferred.deferred?.id, handleId);
    assert.deepEqual(Object.keys((deferred.deferred?.data ?? {})).sort(), [
        "request",
        "routeChangeDescriptor",
    ]);
    assert.equal(telemetry.length, 1);
    assert.equal(telemetry[0]?.provider_input_tokens, null);
    assert.deepEqual(telemetry[0]?.retained_original_turn_ordinals, []);
    if (deferred.deferred === undefined)
        throw new Error("expected deferred handle");
    mode = "ready";
    const ready = await gateway.models.fetchDeferred(gateway.model, deferred.deferred);
    assert.equal(ready.responseId, "audit-gateway-test");
    assert.equal(fetchCount, 1);
    assert.equal(telemetry.length, 1);
    await gateway.models.cancelDeferred(gateway.model, deferred.deferred);
    assert.equal(cancelCount, 1);
});
test("malformed or unknown Python SSE fails closed without a fabricated audit receipt", async () => {
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId,
        authorization: () => authorization,
        fetch: async () => streamResponse([{
                schema_version: "agent-runtime.v1",
                event: "model.unknown",
                logical_call_id: "not-trusted",
            }]),
    });
    const message = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(message.stopReason, "error");
    assert.equal(message.responseId, undefined);
    assert.match(message.errorMessage ?? "", /gateway_event_invalid/);
});
//# sourceMappingURL=gateway-provider.test.js.map