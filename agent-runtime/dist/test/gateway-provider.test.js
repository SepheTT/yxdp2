import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { isolateControlledReviewRequest } from "../runtime/isolated-review-context.js";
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
for (const modelToken of [undefined, "v2." + "x".repeat(46)]) {
    test(`completion preflight attaches the dispatched Host token instead of a model echo: ${modelToken === undefined ? "omitted" : "wrong"}`, async () => {
        const hostToken = "v2." + "a".repeat(43);
        const args = { action: "completion_review", evidence_requirement: "not_required", delivery_coverage: "complete",
            ...(modelToken === undefined ? {} : { completion_token: modelToken }) };
        const gateway = createYxdpPythonGateway({ baseUrl: "http://fixture.invalid", serviceToken,
            modelId: "default_agent_turn_v1", authorization: () => authorization,
            beforeRequest: async (payload) => ({ ...payload, context: {
                    systemPrompt: "You are the completion preflight for one ordinary Chat turn.",
                    messages: [{ role: "user", timestamp: 0, content: JSON.stringify({
                                schema_version: "default-agent-composable-completion-preflight/v4", completion_token: hostToken,
                            }) }], tools: [{ name: "document_source_quote", description: "Completion", parameters: { type: "object" } }],
                } }),
            fetch: async (_url, init) => {
                const id = JSON.parse(String(init?.body)).logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                return streamResponse([{ ...prefix, event: "model.tool_call_start", id: "review", name: "document_source_quote" },
                    { ...prefix, event: "model.tool_call_done", id: "review", name: "document_source_quote", args },
                    { ...prefix, event: "model.terminal", stop_reason: "toolUse", error_code: null, receipt: receipt(id, "default_agent_turn_v1") }]);
            } });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(message.stopReason, "toolUse");
        const call = message.content.find(part => part.type === "toolCall");
        assert.ok(call?.type === "toolCall");
        assert.deepEqual(call.arguments, { ...args, completion_token: hostToken });
        assert.equal(args.completion_token, modelToken, "raw provider verdict is not mutated");
    });
}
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
test("bounded parent request rejects ordinary tools before any executor sees a call", async () => {
    const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1", authorization: () => authorization,
        beforeRequest: async (request) => ({ ...request, context: { systemPrompt: "[HOST_PARENT_CONTINUATION_V1]", messages: [], tools: [] } }),
        fetch: async (_url, init) => {
            const id = JSON.parse(String(init?.body)).logical_call_id;
            const p = { schema_version: "agent-runtime.v1", logical_call_id: id };
            return streamResponse([{ ...p, event: "model.tool_call_start", id: "bypass", name: "web_search" },
                { ...p, event: "model.tool_call_done", id: "bypass", name: "web_search", args: { query: "closed goal" } },
                { ...p, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "toolUse", error_code: null }]);
        } });
    const message = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(message.stopReason, "error");
    assert.deepEqual(message.content, []);
    assert.equal(message.responseId, "audit-gateway-test");
});
for (const [offeredActions, returnedAction, rejected] of [
    [[], "query", true],
    [["read", "explain", "stop"], "query", false],
    [["read", "explain", "stop"], "find", false],
    [["query"], "query", false],
    [["review", "stop"], "review", false],
]) {
    test(`controlled dispatch leaves action validation to Host when tool is offered: ${returnedAction} from ${offeredActions.join("/") || "closed task"}`, async () => {
        let calls = 0;
        const gateway = createYxdpPythonGateway({
            baseUrl: "http://local.invalid", serviceToken,
            modelId: "default_agent_turn_v1", authorization: () => authorization,
            beforeRequest: async (request) => ({
                ...request,
                context: { messages: [{ role: "user", content: "Bounded evidence task", timestamp: 0 }],
                    tools: offeredActions.length === 0 ? [] : [{ name: "document_source_quote", description: "Host actions",
                            parameters: { type: "object", properties: { action: { type: "string", enum: [...offeredActions] } } } }] },
            }),
            fetch: async (_url, init) => {
                calls++;
                const id = JSON.parse(String(init?.body)).logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                return streamResponse([
                    { ...prefix, event: "model.tool_call_start", id: "stale", name: "document_source_quote" },
                    { ...prefix, event: "model.tool_call_done", id: "stale", name: "document_source_quote", args: { action: returnedAction } },
                    { ...prefix, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "toolUse", error_code: null },
                ]);
            },
        });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(calls, 1, "no extra provider recovery");
        if (rejected) {
            assert.equal(message.stopReason, "error");
            assert.equal(message.errorMessage, "agent_controlled_action_not_offered");
            assert.deepEqual(message.content, [], "unoffered tool cannot reach the executor");
            assert.equal(message.responseId, "audit-gateway-test");
        }
        else {
            assert.equal(message.stopReason, "toolUse");
            assert.equal(message.content[0]?.type, "toolCall");
            assert.equal(message.content[0]?.type === "toolCall" ? message.content[0].arguments.action : null, returnedAction);
            assert.equal(message.responseId, "audit-gateway-test", "retain the original model audit");
        }
    });
}
test("offered controlled action violation preserves the call for Host feedback and the next ordinary round", async () => {
    let calls = 0;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1", authorization: () => authorization,
        beforeRequest: async (request) => ({ ...request,
            context: { ...request.context, tools: [{ name: "document_source_quote", description: "Host actions",
                        parameters: { type: "object", properties: { action: { type: "string", enum: ["explain", "read", "stop"] } } } }] } }),
        fetch: async (_url, init) => {
            const request = JSON.parse(String(init?.body));
            calls++;
            if (calls === 2)
                assert.match(JSON.stringify(request.context.messages), /protocol_error_recoverable/);
            const prefix = { schema_version: "agent-runtime.v1", logical_call_id: request.logical_call_id };
            return streamResponse([
                { ...prefix, event: "model.tool_call_start", id: `call-${calls}`, name: "document_source_quote" },
                { ...prefix, event: "model.tool_call_done", id: `call-${calls}`, name: "document_source_quote",
                    args: calls === 1 ? { action: "query", query_text: "stale question" } : { action: "stop" } },
                { ...prefix, event: "model.terminal", receipt: receipt(request.logical_call_id, "default_agent_turn_v1"),
                    stop_reason: "toolUse", error_code: null },
            ]);
        },
    });
    const rejected = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(calls, 1, "no hidden model recovery at the transport layer");
    assert.equal(rejected.stopReason, "toolUse");
    const call = rejected.content[0];
    assert.deepEqual(call.arguments, { action: "query", query_text: "stale question" });
    // Constructed receipt; Python admission and evidence safety are tested in
    // test_enhanced_action_not_offered.py. This checks model history transport.
    const feedback = { role: "toolResult", toolCallId: call.id, toolName: call.name, isError: false,
        timestamp: Date.now(), content: [{ type: "text", text: JSON.stringify({ status: "protocol_error_recoverable",
                    allowed_actions: ["explain", "read", "stop"], protocol_error: { code: "agent_controlled_tool_transition_invalid",
                        rejected_action: "query", side_effect_committed: false } }) }] };
    const recovered = await gateway.models.completeSimple(gateway.model, { messages: [...requestContext().messages, rejected, feedback] });
    assert.equal(calls, 2);
    assert.equal(recovered.stopReason, "toolUse");
    assert.deepEqual(recovered.content[0].arguments, { action: "stop" });
});
test("parent decision still rejects an unoffered action even when the controlled tool exists", async () => {
    const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken,
        modelId: "default_agent_turn_v1", authorization: () => authorization,
        beforeRequest: async (request) => ({ ...request, context: {
                systemPrompt: "[HOST_PARENT_BOUNDARY_V2]", messages: [], tools: [{ name: "document_source_quote", description: "Parent",
                        parameters: { type: "object", properties: { action: { type: "string", enum: ["completion_review"] } } } }]
            } }),
        fetch: async (_url, init) => {
            const id = JSON.parse(String(init?.body)).logical_call_id;
            const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
            return streamResponse([
                { ...prefix, event: "model.tool_call_start", id: "stale", name: "document_source_quote" },
                { ...prefix, event: "model.tool_call_done", id: "stale", name: "document_source_quote", args: { action: "query" } },
                { ...prefix, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "toolUse", error_code: null },
            ]);
        }, });
    const result = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(result.stopReason, "error");
    assert.equal(result.errorMessage, "agent_parent_boundary_decision_invalid");
    assert.deepEqual(result.content, []);
});
for (const failure of ["reasoning-only-length", "tool-length", "drop", "error", "http", "network", "malformed-tool", "missing-verdict"]) {
    test(`v23 ${failure} is an incomplete review; no partial tools or transport retries`, async () => {
        let calls = 0;
        const fixture = JSON.parse(readFileSync("src/test/fixtures/host-review-v23.json", "utf8"));
        const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken,
            modelId: "default_agent_turn_v1", authorization: () => authorization,
            beforeRequest: async (request) => ({ ...request, context: fixture.agent_context }),
            fetch: async (_url, init) => {
                calls++;
                if (failure === "network")
                    throw new TypeError("network failure");
                if (failure === "http")
                    return new Response("", { status: 502 });
                const id = JSON.parse(String(init?.body)).logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                const events = [];
                if (failure === "tool-length" || failure === "malformed-tool" || failure === "missing-verdict") {
                    events.push({ ...prefix, event: "model.tool_call_start", id: "review", name: "document_source_quote" });
                    events.push({ ...prefix, event: "model.tool_call_delta", id: "review",
                        delta: failure === "malformed-tool" ? "{broken" : JSON.stringify({ action: "review" }) });
                    if (failure !== "malformed-tool")
                        events.push({ ...prefix, event: "model.tool_call_done", id: "review",
                            name: "document_source_quote", args: { action: "review" } });
                }
                if (failure !== "drop")
                    events.push({ ...prefix, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"),
                        stop_reason: failure.includes("length") ? "length" : failure === "missing-verdict" ? "toolUse" : "error", error_code: "provider_stream_failed" });
                return streamResponse(events);
            },
        });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(calls, 1);
        assert.equal(message.stopReason, "error");
        assert.deepEqual(message.content, []);
        assert.match(message.errorMessage ?? "", failure.includes("length")
            ? /^agent_review_output_truncated$/ : /^agent_review_(incomplete|output_truncated)/);
    });
}
for (const feedback of ["omitted", "valid", "malformed"]) {
    test(`v23 complete main decision survives ${feedback} optional feedback`, async () => {
        const fixture = JSON.parse(readFileSync("src/test/fixtures/host-review-v23.json", "utf8"));
        const args = {
            action: "review", answer_support: "direct", applicability_boundary: "within_source_scope",
            segment_verdicts: fixture.reviewer_context.candidate.segments.map(() => "unsupported"),
            ...(feedback === "omitted" ? {} : { diagnostics: feedback === "valid" ? [] : "not-an-array" }),
        };
        const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken,
            modelId: "default_agent_turn_v1", authorization: () => authorization,
            beforeRequest: async (request) => ({ ...request, context: fixture.agent_context }),
            fetch: async (_url, init) => {
                const id = JSON.parse(String(init?.body)).logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                return streamResponse([
                    { ...prefix, event: "model.tool_call_start", id: "review", name: "document_source_quote" },
                    { ...prefix, event: "model.tool_call_done", id: "review", name: "document_source_quote", args },
                    { ...prefix, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "toolUse", error_code: null },
                ]);
            }, });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(message.stopReason, "toolUse", message.errorMessage);
        assert.deepEqual(message.content[0]?.type === "toolCall" ? message.content[0].arguments : null, args);
    });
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
test("controlled default-agent request can disable parallel tool calls", async () => {
    const defaultAgentModelId = "default_agent_turn_v1";
    let capturedBody;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: defaultAgentModelId,
        authorization: () => authorization,
        parallelToolCalls: false,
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
    assert.deepEqual(capturedBody?.options, {
        maxTokens: 16_384,
        parallelToolCalls: false,
    });
});
test("isolated completion review can require a tool call", async () => {
    let capturedBody;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: "default_agent_turn_v1",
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
                    receipt: receipt(logicalCallId, "default_agent_turn_v1"),
                }]);
        },
    });
    await gateway.models.completeSimple(gateway.model, requestContext(), { toolChoice: "required" });
    assert.deepEqual(capturedBody?.options, {
        maxTokens: 16_384,
        toolChoice: "required",
    });
});
test("beforeRequest receives the exact validated payload and can stop network dispatch", async () => {
    let fetchCount = 0;
    let inspected;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: "default_agent_turn_v1",
        authorization: () => authorization,
        beforeRequest: async (request) => {
            inspected = request;
            throw new Error("host_model_round_budget_rejected");
        },
        fetch: async () => {
            fetchCount += 1;
            throw new Error("network dispatch must not occur");
        },
    });
    const message = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(fetchCount, 0);
    assert.equal(message.stopReason, "error");
    assert.equal(message.errorMessage, "host_model_round_budget_rejected");
    assert.equal(inspected?.run_id, authorization.runId);
    assert.equal(inspected?.attempt_id, authorization.attemptId);
    assert.equal(inspected?.task_name, "default_agent_turn_v1");
    assert.deepEqual(inspected?.options, { maxTokens: 16_384 });
    assert.deepEqual(inspected?.context, {
        messages: [{ role: "user", content: "hello", timestamp: 1_723_597_444_123 }],
    });
});
test("beforeRequest returned payload is the exact validated network dispatch", async () => {
    let capturedBody;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId: "default_agent_turn_v1",
        authorization: () => authorization,
        beforeRequest: async (request) => {
            const value = request;
            return {
                ...value,
                context: { messages: [{ role: "user", content: "isolated", timestamp: 0 }] },
            };
        },
        fetch: async (_input, init) => {
            capturedBody = JSON.parse(String(init?.body));
            return streamResponse([{
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: String(capturedBody.logical_call_id),
                    stop_reason: "stop",
                    error_code: null,
                    receipt: receipt(String(capturedBody.logical_call_id), "default_agent_turn_v1"),
                }]);
        },
    });
    await gateway.models.completeSimple(gateway.model, requestContext());
    assert.deepEqual(capturedBody?.context, {
        messages: [{ role: "user", content: "isolated", timestamp: 0 }],
    });
});
test("deferred handle remains stable until one fetch and cancel use the same request identity", async () => {
    let mode = "deferred";
    let handleId = "";
    let fetchCount = 0;
    let cancelCount = 0;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://127.0.0.1:8000",
        serviceToken,
        modelId,
        authorization: () => authorization,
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
                    receipt: receipt(logicalCallId),
                }]);
        },
    });
    const deferred = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(deferred.stopReason, "deferred");
    assert.equal(deferred.deferred?.id, handleId);
    if (deferred.deferred === undefined)
        throw new Error("expected deferred handle");
    mode = "ready";
    const ready = await gateway.models.fetchDeferred(gateway.model, deferred.deferred);
    assert.equal(ready.responseId, "audit-gateway-test");
    assert.equal(fetchCount, 1);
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
for (const valid of [true, false])
    test(`v2 parent decision ${valid ? "accepts native semantic choice" : "fails malformed choice without a recovery call"}`, async () => {
        let calls = 0;
        const parameters = { type: "object", additionalProperties: false, required: ["action", "boundary_decision", "continuation"], properties: { action: { type: "string", enum: ["completion_review"] }, boundary_decision: { enum: ["deliver", "continue", "uncertain"] }, continuation: { type: "object", additionalProperties: false, required: ["kind", "request_quote", "required_result_refs"], properties: { kind: { enum: ["none"] }, request_quote: { type: "string" }, required_result_refs: { type: "array" } } } } };
        const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1", authorization: () => authorization,
            beforeRequest: async (request) => ({ ...request, context: { systemPrompt: "[HOST_PARENT_BOUNDARY_V2]", messages: [], tools: [{ name: "document_source_quote", description: "Submit decision", parameters }] } }),
            fetch: async (_url, init) => {
                calls++;
                const id = JSON.parse(String(init?.body)).logical_call_id, p = { schema_version: "agent-runtime.v1", logical_call_id: id };
                return streamResponse([{ ...p, event: "model.tool_call_start", id: "choice", name: "document_source_quote" }, { ...p, event: "model.tool_call_done", id: "choice", name: "document_source_quote", args: valid ? { action: "completion_review", boundary_decision: "deliver", continuation: { kind: "none", request_quote: "", required_result_refs: [] } } : { action: "completion_review", boundary_decision: "deliver" } },
                    { ...p, event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "toolUse", error_code: null }]);
            } });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(calls, 1, message.errorMessage);
        assert.equal(message.stopReason, valid ? "toolUse" : "error");
        if (!valid) {
            assert.deepEqual(message.content, []);
            assert.match(message.errorMessage ?? "", /parent_boundary_decision_invalid/);
        }
    });
for (const terminal of ["error", "aborted"]) {
    test(`parent decision preserves upstream ${terminal} and audit identity`, async () => {
        let calls = 0;
        const code = terminal === "error" ? "agent_model_stream_error" : "request_cancelled";
        const gateway = createYxdpPythonGateway({
            baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1",
            authorization: () => authorization,
            beforeRequest: async (request) => ({
                ...request,
                context: { systemPrompt: "[HOST_PARENT_BOUNDARY_V2]", messages: [], tools: [] },
            }),
            fetch: async (_url, init) => {
                calls += 1;
                const id = JSON.parse(String(init?.body)).logical_call_id;
                return streamResponse([{
                        schema_version: "agent-runtime.v1", logical_call_id: id, event: "model.terminal",
                        receipt: { ...receipt(id, "default_agent_turn_v1"), status: "failed" },
                        stop_reason: terminal, error_code: code,
                    }]);
            },
        });
        const message = await gateway.models.completeSimple(gateway.model, requestContext());
        assert.equal(message.stopReason, terminal);
        assert.equal(message.errorMessage, code);
        assert.equal(message.responseId, "audit-gateway-test");
        assert.deepEqual(message.content, []);
        assert.equal(calls, 1);
    });
}
// A frozen tool receipt is a local carrier, not the dispatched review input.
// The Host projection must run before applying the transport text limit.
test("oversized local tool carrier reaches Host projection before transport validation", async () => {
    let prepared = 0;
    let posted = 0;
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://local.invalid", serviceToken, modelId, authorization: () => authorization,
        beforeRequest: async (request) => {
            prepared++;
            const raw = request;
            return { ...raw, context: { messages: [{ role: "user", content: "complete isolated review", timestamp: 0 }] } };
        },
        fetch: async (_url, init) => {
            posted++;
            const request = JSON.parse(String(init?.body));
            assert.equal(request.context.messages[0].content, "complete isolated review");
            return streamResponse([{ schema_version: "agent-runtime.v1", logical_call_id: request.logical_call_id,
                    event: "model.terminal", receipt: receipt(request.logical_call_id), stop_reason: "stop", error_code: null }]);
        },
    });
    const context = { messages: [{ role: "toolResult", toolCallId: "explain", toolName: "document_source_quote",
                content: [{ type: "text", text: "x".repeat(262_145) }], isError: false, timestamp: 0 }] };
    const message = await gateway.models.completeSimple(gateway.model, context);
    assert.equal(prepared, 1);
    assert.equal(posted, 1);
    assert.equal(message.stopReason, "stop");
});
for (const project of [false, true]) {
    test(`transport text limit remains enforced after Host projection=${project}`, async () => {
        let posted = 0;
        const gateway = createYxdpPythonGateway({
            baseUrl: "http://local.invalid", serviceToken, modelId, authorization: () => authorization,
            ...(project ? { beforeRequest: async (request) => request } : {}),
            fetch: async () => { posted++; throw new Error("must never dispatch"); },
        });
        const message = await gateway.models.completeSimple(gateway.model, {
            messages: [{ role: "user", content: "x".repeat(262_145), timestamp: 0 }],
        });
        assert.equal(posted, 0);
        assert.equal(message.stopReason, "error");
        assert.match(message.errorMessage ?? "", /agent_runtime_model_request_invalid/);
    });
}
test("oversized frozen carrier dispatches the unchanged isolated review and preserves rejection", async () => {
    const fixture = JSON.parse(readFileSync("src/test/fixtures/host-review-v23.json", "utf8"));
    const frozen = { status: "candidate_frozen_for_review", reviewer_context: fixture.reviewer_context,
        local_receipt_metadata: "x".repeat(262_145) };
    let posted = 0;
    const args = { action: "review", answer_support: "direct", applicability_boundary: "within_source_scope",
        segment_verdicts: fixture.reviewer_context.candidate.segments.map(() => "unsupported") };
    const gateway = createYxdpPythonGateway({
        baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1", authorization: () => authorization,
        beforeRequest: async (request) => isolateControlledReviewRequest(request),
        fetch: async (_url, init) => {
            posted++;
            const request = JSON.parse(String(init?.body));
            assert.deepEqual(request.context, fixture.agent_context, "complete existing Review projection is unchanged");
            const prefix = { schema_version: "agent-runtime.v1", logical_call_id: request.logical_call_id };
            return streamResponse([
                { ...prefix, event: "model.tool_call_start", id: "review", name: "document_source_quote" },
                { ...prefix, event: "model.tool_call_done", id: "review", name: "document_source_quote", args },
                { ...prefix, event: "model.terminal", receipt: receipt(request.logical_call_id, "default_agent_turn_v1"),
                    stop_reason: "toolUse", error_code: null },
            ]);
        },
    });
    const message = await gateway.models.completeSimple(gateway.model, {
        messages: [{ role: "toolResult", toolCallId: "explain", toolName: "document_source_quote", isError: false,
                content: [{ type: "text", text: JSON.stringify(frozen) }], timestamp: 0 }],
    });
    assert.equal(posted, 1);
    assert.equal(message.stopReason, "toolUse", message.errorMessage);
    assert.deepEqual(message.content[0]?.type === "toolCall" ? message.content[0].arguments : null, args);
});
for (const code of ["agent_chat_input_too_large", "untrusted_private_error"]) {
    test(`413 capacity refusal keeps only the allowlisted Host code: ${code}`, async () => {
        const original = requestContext();
        original.messages[0].content = "x".repeat(24001) + "TAIL";
        const before = JSON.stringify(original);
        const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken, modelId: "default_agent_turn_v1", authorization: () => authorization,
            fetch: async () => new Response(JSON.stringify({ detail: { code } }), { status: 413 }),
        });
        const message = await gateway.models.completeSimple(gateway.model, original);
        assert.equal(message.stopReason, "error");
        assert.equal(message.errorMessage, code === "agent_chat_input_too_large" ? code : "agent_runtime_gateway_http_413");
        assert.deepEqual(message.content, []);
        assert.equal(JSON.stringify(original), before, "never shorten the source input");
    });
}
test("Host-selected skill precedes inference, has no invented model receipt, and then resumes inference", async () => {
    let selected = true;
    let httpCalls = 0;
    let beforeRequests = 0;
    let dispatched;
    const call = { type: "toolCall", id: `host-selected-skill:${authorization.runId}`,
        name: "run_skill", arguments: { skill_id: "ordinary", input_text: "合成原文", content_source: { kind: "request" }, include_current_files: true } };
    const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken,
        modelId: "default_agent_turn_v1", authorization: () => authorization,
        initialToolCall: async () => selected ? call : undefined,
        beforeRequest: async () => { beforeRequests++; },
        fetch: async (_url, init) => {
            httpCalls++;
            dispatched = JSON.parse(String(init?.body));
            const id = dispatched.logical_call_id;
            return streamResponse([{ schema_version: "agent-runtime.v1", logical_call_id: id,
                    event: "model.terminal", receipt: receipt(id, "default_agent_turn_v1"), stop_reason: "stop", error_code: null }]);
        } });
    const first = await gateway.models.completeSimple(gateway.model, requestContext());
    assert.equal(httpCalls, 0);
    assert.equal(beforeRequests, 0);
    assert.equal(first.stopReason, "toolUse");
    assert.equal(first.responseId, undefined);
    assert.equal(first.usage.totalTokens, 0);
    assert.deepEqual(first.content, [call]);
    selected = false;
    await gateway.models.completeSimple(gateway.model, { messages: [requestContext().messages[0], first,
            { role: "toolResult", toolCallId: call.id, toolName: "run_skill", content: [{ type: "text", text: '{"ok":true,"child_run_id":"child"}' }], isError: false, timestamp: Date.now() }] });
    assert.equal(httpCalls, 1);
    assert.equal(beforeRequests, 1);
    const messages = dispatched.context.messages;
    assert.equal(messages.length, 2);
    assert.equal(messages[0].content, "hello");
    assert.equal(messages[1].role, "user");
    assert.match(messages[1].content, /系统观察/);
    assert.match(messages[1].content, /child_run_id/);
});
//# sourceMappingURL=gateway-provider.test.js.map