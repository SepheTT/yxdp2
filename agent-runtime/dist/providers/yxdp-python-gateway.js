import { randomUUID } from "node:crypto";
import { createAssistantMessageEventStream, createModels, createProvider, } from "@earendil-works/pi-ai";
import { validateContract } from "../contracts.js";
import { projectDefaultAgentModelContext, } from "./default-agent-context-projection.js";
export const YXDP_GATEWAY_API = "yxdp-python-gateway-v1";
export const YXDP_GATEWAY_PROVIDER = "yxdp-python-gateway";
function emptyUsage() {
    return {
        input: 0,
        output: 0,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: 0,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    };
}
function initialMessage(model) {
    return {
        role: "assistant",
        content: [],
        api: model.api,
        provider: model.provider,
        model: model.id,
        usage: emptyUsage(),
        stopReason: "pending",
        timestamp: Date.now(),
    };
}
function cloneJson(value) {
    const encoded = JSON.stringify(value);
    if (encoded === undefined)
        throw new Error("agent_runtime_gateway_context_not_json");
    return JSON.parse(encoded);
}
function gatewayContext(context) {
    const messages = context.messages.map((message) => {
        if (message.role === "user") {
            const content = typeof message.content === "string"
                ? message.content
                : message.content.map((item) => {
                    if (item.type !== "text")
                        throw new Error("agent_runtime_gateway_image_input_forbidden");
                    return { type: "text", text: item.text };
                });
            return { role: "user", content, timestamp: message.timestamp };
        }
        if (message.role === "toolResult") {
            const content = message.content.map((item) => {
                if (item.type !== "text")
                    throw new Error("agent_runtime_gateway_image_result_forbidden");
                return { type: "text", text: item.text };
            });
            return {
                role: "toolResult",
                toolCallId: message.toolCallId,
                toolName: message.toolName,
                content,
                isError: message.isError,
                timestamp: message.timestamp,
            };
        }
        const content = message.content.map((item) => {
            if (item.type === "text")
                return { type: "text", text: item.text };
            if (item.type === "thinking")
                return { type: "thinking", thinking: item.thinking };
            return { type: "toolCall", id: item.id, name: item.name, arguments: item.arguments };
        });
        return { role: "assistant", content, timestamp: message.timestamp };
    });
    return cloneJson({
        ...(context.systemPrompt === undefined ? {} : { systemPrompt: context.systemPrompt }),
        messages,
        ...(context.tools === undefined
            ? {}
            : {
                tools: context.tools.map((tool) => ({
                    name: tool.name,
                    description: tool.description,
                    parameters: tool.parameters,
                })),
            }),
    });
}
function gatewayOptions(options, defaultMaxTokens) {
    const maxTokens = options?.maxTokens ?? defaultMaxTokens;
    return cloneJson({
        ...(options?.temperature === undefined ? {} : { temperature: options.temperature }),
        ...(maxTokens === undefined ? {} : { maxTokens }),
        ...(options?.cacheRetention === undefined ? {} : { cacheRetention: options.cacheRetention }),
        ...(options !== undefined && "reasoning" in options && options.reasoning !== undefined
            ? { reasoning: options.reasoning }
            : {}),
    });
}
function buildRequest(model, context, options, authorization, expectedModelId, contextBudget, logicalCallId = randomUUID()) {
    if (model.provider !== YXDP_GATEWAY_PROVIDER ||
        model.id !== expectedModelId ||
        model.api !== YXDP_GATEWAY_API) {
        throw new Error("agent_runtime_synthetic_model_identity_mismatch");
    }
    const projection = expectedModelId === "default_agent_turn_v1"
        ? projectDefaultAgentModelContext(context, contextBudget ?? {
            mode: "off",
            historyTurns: 4,
            historyChars: 12_000,
        })
        : undefined;
    const request = {
        schema_version: "agent-runtime.v1",
        logical_call_id: logicalCallId,
        run_id: authorization.runId,
        session_id: authorization.sessionId,
        attempt_id: authorization.attemptId,
        task_name: expectedModelId,
        model: {
            provider: YXDP_GATEWAY_PROVIDER,
            id: expectedModelId,
            api: YXDP_GATEWAY_API,
        },
        context: gatewayContext(projection?.context ?? context),
        options: gatewayOptions(options, expectedModelId === "default_agent_turn_v1" ? model.maxTokens : undefined),
        grant_id: authorization.grantId,
    };
    const validation = validateContract("model-gateway-request.schema.json", request);
    if (!validation.valid)
        throw new Error(`agent_runtime_model_request_invalid:${validation.errors.join("|")}`);
    return {
        request,
        ...(projection === undefined ? {} : { contextBudgetTelemetry: projection.telemetry }),
    };
}
function parseDeferredData(handle) {
    const data = handle.data;
    if (typeof data !== "object" || data === null || Array.isArray(data)) {
        throw new Error("agent_runtime_deferred_data_invalid");
    }
    const request = data.request;
    if (typeof request !== "object" || request === null || Array.isArray(request)) {
        throw new Error("agent_runtime_deferred_request_invalid");
    }
    return {
        request: request,
        routeChangeDescriptor: data.routeChangeDescriptor ?? null,
        ...(typeof data.contextBudgetTelemetry === "object" && data.contextBudgetTelemetry !== null &&
            !Array.isArray(data.contextBudgetTelemetry)
            ? { contextBudgetTelemetry: data.contextBudgetTelemetry }
            : {}),
    };
}
function emitContextBudgetTelemetry(options, request, telemetry, usage) {
    if (telemetry === undefined)
        return;
    const event = {
        event: "deep_agent_context_budget",
        ...telemetry,
        run_id: request.run_id,
        attempt_id: request.attempt_id,
        logical_call_id: request.logical_call_id,
        provider_input_tokens: usage?.input ?? null,
        provider_output_tokens: usage?.output ?? null,
    };
    if (options.contextBudgetTelemetry !== undefined) {
        try {
            options.contextBudgetTelemetry(event);
        }
        catch {
            // Telemetry must never alter the model protocol or completion outcome.
        }
    }
    else {
        try {
            console.info(JSON.stringify(event));
        }
        catch {
            // Structured logging is best-effort and content-free.
        }
    }
}
function usageFromReceipt(receipt) {
    const raw = receipt.usage;
    if (typeof raw !== "object" || raw === null || Array.isArray(raw))
        return emptyUsage();
    const usage = raw;
    const input = typeof usage.input_tokens === "number" ? usage.input_tokens : 0;
    const output = typeof usage.output_tokens === "number" ? usage.output_tokens : 0;
    const totalTokens = typeof usage.total_tokens === "number" ? usage.total_tokens : input + output;
    return {
        input,
        output,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    };
}
function responseError(message, reason, errorMessage) {
    return { ...message, stopReason: reason, errorMessage, timestamp: Date.now() };
}
function consumeGatewayStream(model, response, request, signal, options, contextBudgetTelemetry) {
    const stream = createAssistantMessageEventStream();
    const partial = initialMessage(model);
    stream.push({ type: "start", partial: { ...partial } });
    void (async () => {
        let textIndex;
        const toolIndices = new Map();
        const toolNames = new Map();
        const toolArgs = new Map();
        try {
            if (!response.ok || response.body === null) {
                throw new Error(`agent_runtime_gateway_http_${response.status}`);
            }
            const reader = response.body.getReader();
            const decoder = new TextDecoder();
            let buffer = "";
            while (true) {
                if (signal?.aborted === true) {
                    await reader.cancel();
                    throw new DOMException("Agent model request aborted", "AbortError");
                }
                const chunk = await reader.read();
                if (chunk.done)
                    break;
                buffer += decoder.decode(chunk.value, { stream: true });
                while (buffer.includes("\n\n")) {
                    const boundary = buffer.indexOf("\n\n");
                    const frame = buffer.slice(0, boundary);
                    buffer = buffer.slice(boundary + 2);
                    const lines = frame.split("\n").filter((line) => line.length > 0);
                    if (lines.length !== 1 || !lines[0]?.startsWith("data: ")) {
                        throw new Error("agent_runtime_gateway_sse_frame_invalid");
                    }
                    const parsed = JSON.parse(lines[0].slice(6));
                    const validation = validateContract("model-stream.schema.json", parsed);
                    if (!validation.valid)
                        throw new Error(`agent_runtime_gateway_event_invalid:${validation.errors.join("|")}`);
                    const event = parsed;
                    if (event.logical_call_id !== request.logical_call_id) {
                        throw new Error("agent_runtime_gateway_logical_call_mismatch");
                    }
                    if (event.event === "model.delta") {
                        if (typeof event.text !== "string")
                            throw new Error("agent_runtime_gateway_text_invalid");
                        if (textIndex === undefined) {
                            textIndex = partial.content.length;
                            partial.content.push({ type: "text", text: "" });
                            stream.push({ type: "text_start", contentIndex: textIndex, partial: { ...partial } });
                        }
                        const content = partial.content[textIndex];
                        if (content?.type !== "text")
                            throw new Error("agent_runtime_gateway_text_state_invalid");
                        content.text += event.text;
                        stream.push({ type: "text_delta", contentIndex: textIndex, delta: event.text, partial: { ...partial } });
                    }
                    else if (event.event === "model.tool_call_start") {
                        if (typeof event.id !== "string" || typeof event.name !== "string") {
                            throw new Error("agent_runtime_gateway_tool_start_invalid");
                        }
                        const index = partial.content.length;
                        toolIndices.set(event.id, index);
                        toolNames.set(event.id, event.name);
                        toolArgs.set(event.id, "");
                        partial.content.push({ type: "toolCall", id: event.id, name: event.name, arguments: {} });
                        stream.push({ type: "toolcall_start", contentIndex: index, partial: { ...partial } });
                    }
                    else if (event.event === "model.tool_call_delta") {
                        if (typeof event.id !== "string" || typeof event.delta !== "string") {
                            throw new Error("agent_runtime_gateway_tool_delta_invalid");
                        }
                        const index = toolIndices.get(event.id);
                        if (index === undefined)
                            throw new Error("agent_runtime_gateway_tool_delta_without_start");
                        toolArgs.set(event.id, (toolArgs.get(event.id) ?? "") + event.delta);
                        stream.push({ type: "toolcall_delta", contentIndex: index, delta: event.delta, partial: { ...partial } });
                    }
                    else if (event.event === "model.tool_call_done") {
                        if (typeof event.id !== "string" || typeof event.name !== "string") {
                            throw new Error("agent_runtime_gateway_tool_done_invalid");
                        }
                        const index = toolIndices.get(event.id);
                        if (index === undefined || toolNames.get(event.id) !== event.name) {
                            throw new Error("agent_runtime_gateway_tool_done_mismatch");
                        }
                        const toolCall = {
                            type: "toolCall",
                            id: event.id,
                            name: event.name,
                            arguments: event.args,
                        };
                        partial.content[index] = toolCall;
                        stream.push({ type: "toolcall_end", contentIndex: index, toolCall, partial: { ...partial } });
                    }
                    else if (event.event === "model.deferred") {
                        const handle = event.handle;
                        if (typeof handle !== "object" || handle === null || Array.isArray(handle)) {
                            throw new Error("agent_runtime_gateway_deferred_invalid");
                        }
                        const source = handle;
                        if (typeof source.handle_id !== "string")
                            throw new Error("agent_runtime_gateway_handle_id_invalid");
                        const deferred = {
                            provider: YXDP_GATEWAY_PROVIDER,
                            modelId: request.task_name,
                            api: YXDP_GATEWAY_API,
                            id: source.handle_id,
                            data: cloneJson({
                                request,
                                routeChangeDescriptor: source.route_change_descriptor,
                                ...(contextBudgetTelemetry === undefined ? {} : { contextBudgetTelemetry }),
                            }),
                        };
                        const message = { ...partial, stopReason: "deferred", deferred, timestamp: Date.now() };
                        stream.push({ type: "done", reason: "deferred", message });
                        return;
                    }
                    else if (event.event === "model.terminal") {
                        const receipt = event.receipt;
                        if (typeof receipt !== "object" || receipt === null || Array.isArray(receipt)) {
                            throw new Error("agent_runtime_gateway_receipt_invalid");
                        }
                        const record = receipt;
                        if (typeof record.audit_call_id !== "string")
                            throw new Error("agent_runtime_gateway_audit_id_invalid");
                        if (textIndex !== undefined) {
                            const text = partial.content[textIndex];
                            if (text?.type === "text") {
                                stream.push({ type: "text_end", contentIndex: textIndex, content: text.text, partial: { ...partial } });
                            }
                        }
                        const rawStopReason = String(event.stop_reason);
                        if (!["stop", "toolUse", "length", "error", "aborted"].includes(rawStopReason)) {
                            throw new Error("agent_runtime_gateway_stop_reason_invalid");
                        }
                        const stopReason = rawStopReason;
                        const message = {
                            ...partial,
                            responseId: record.audit_call_id,
                            usage: usageFromReceipt(record),
                            stopReason: stopReason,
                            ...(typeof event.error_code === "string" ? { errorMessage: event.error_code } : {}),
                            timestamp: Date.now(),
                        };
                        emitContextBudgetTelemetry(options, request, contextBudgetTelemetry, message.usage);
                        if (stopReason === "error" || stopReason === "aborted") {
                            stream.push({ type: "error", reason: stopReason, error: message });
                        }
                        else {
                            stream.push({ type: "done", reason: stopReason, message });
                        }
                        return;
                    }
                    else {
                        throw new Error("agent_runtime_gateway_event_unknown");
                    }
                }
            }
            throw new Error("agent_runtime_gateway_terminal_missing");
        }
        catch (error) {
            emitContextBudgetTelemetry(options, request, contextBudgetTelemetry);
            const aborted = signal?.aborted === true || (error instanceof DOMException && error.name === "AbortError");
            const message = responseError(partial, aborted ? "aborted" : "error", error instanceof Error ? error.message : String(error));
            stream.push({ type: "error", reason: aborted ? "aborted" : "error", error: message });
        }
    })();
    return stream;
}
function requireAuthorization(options) {
    const authorization = options.authorization();
    if (authorization === undefined)
        throw new Error("agent_runtime_gateway_authorization_missing");
    return authorization;
}
async function post(options, path, request, signal) {
    const authorization = requireAuthorization(options);
    return (options.fetch ?? globalThis.fetch)(`${options.baseUrl.replace(/\/$/, "")}${path}`, {
        method: "POST",
        headers: {
            authorization: `Bearer ${options.serviceToken}`,
            "content-type": "application/json",
            "x-agent-grant-token": authorization.grantToken,
        },
        body: JSON.stringify(request),
        ...(signal === undefined ? {} : { signal }),
    });
}
export function createYxdpPythonGateway(options) {
    if (options.serviceToken.length < 32)
        throw new Error("agent_runtime_python_service_token_invalid");
    const model = {
        id: options.modelId,
        name: options.modelId === "default_agent_turn_v1" ? "YXDP Default Agent" : "YXDP General Capability Authoring",
        api: YXDP_GATEWAY_API,
        provider: YXDP_GATEWAY_PROVIDER,
        baseUrl: "internal://python-model-gateway",
        reasoning: true,
        input: ["text"],
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 },
        contextWindow: 131_072,
        maxTokens: 16_384,
    };
    const streams = {
        stream(requestModel, context, streamOptions) {
            const authorization = requireAuthorization(options);
            const built = buildRequest(requestModel, context, streamOptions, authorization, options.modelId, options.contextBudget);
            const request = built.request;
            const pending = createAssistantMessageEventStream();
            void post(options, "/internal/agent-runtime/v1/model/stream", request, streamOptions?.signal)
                .then((response) => consumeGatewayStream(requestModel, response, request, streamOptions?.signal, options, built.contextBudgetTelemetry))
                .then(async (source) => {
                for await (const event of source)
                    pending.push(event);
            })
                .catch((error) => {
                emitContextBudgetTelemetry(options, request, built.contextBudgetTelemetry);
                const message = responseError(initialMessage(requestModel), "error", error instanceof Error ? error.message : String(error));
                pending.push({ type: "error", reason: "error", error: message });
            });
            return pending;
        },
        streamSimple(requestModel, context, streamOptions) {
            return streams.stream(requestModel, context, streamOptions);
        },
        fetchDeferred(requestModel, handle, fetchOptions) {
            const authorization = requireAuthorization(options);
            const data = parseDeferredData(handle);
            if (requestModel.id !== options.modelId || handle.modelId !== options.modelId ||
                data.request.task_name !== options.modelId || data.request.model.id !== options.modelId)
                throw new Error("agent_runtime_deferred_model_identity_mismatch");
            const request = {
                ...data.request,
                attempt_id: authorization.attemptId,
                grant_id: authorization.grantId,
            };
            const validation = validateContract("model-gateway-request.schema.json", request);
            if (!validation.valid)
                throw new Error(`agent_runtime_deferred_request_invalid:${validation.errors.join("|")}`);
            const pending = createAssistantMessageEventStream();
            void post(options, `/internal/agent-runtime/v1/model/deferred/${encodeURIComponent(handle.id)}/fetch`, request, fetchOptions?.signal)
                .then((response) => consumeGatewayStream(requestModel, response, request, fetchOptions?.signal, options, data.contextBudgetTelemetry))
                .then(async (source) => {
                for await (const event of source)
                    pending.push(event);
            })
                .catch((error) => {
                emitContextBudgetTelemetry(options, request, data.contextBudgetTelemetry);
                const message = responseError(initialMessage(requestModel), "error", error instanceof Error ? error.message : String(error));
                pending.push({ type: "error", reason: "error", error: message });
            });
            return pending;
        },
        async cancelDeferred(_requestModel, handle, cancelOptions) {
            const authorization = requireAuthorization(options);
            const data = parseDeferredData(handle);
            if (handle.modelId !== options.modelId || data.request.task_name !== options.modelId ||
                data.request.model.id !== options.modelId)
                throw new Error("agent_runtime_deferred_model_identity_mismatch");
            const request = { ...data.request, attempt_id: authorization.attemptId, grant_id: authorization.grantId };
            const response = await post(options, `/internal/agent-runtime/v1/model/deferred/${encodeURIComponent(handle.id)}/cancel`, request, cancelOptions?.signal);
            if (!response.ok)
                throw new Error(`agent_runtime_gateway_cancel_http_${response.status}`);
        },
    };
    const provider = createProvider({
        id: YXDP_GATEWAY_PROVIDER,
        name: "YXDP Python Model Gateway",
        baseUrl: "internal://python-model-gateway",
        auth: { apiKey: { name: "YXDP internal gateway", resolve: async () => ({ auth: { apiKey: "internal-ready" } }) } },
        models: [model],
        api: streams,
    });
    const mutableModels = createModels();
    mutableModels.clearProviders();
    mutableModels.setProvider(provider);
    if (mutableModels.getProviders().length !== 1 ||
        mutableModels.getModels().length !== 1 ||
        mutableModels.getModels()[0]?.id !== options.modelId) {
        throw new Error("agent_runtime_synthetic_models_invariant_failed");
    }
    return { provider, models: mutableModels, model };
}
//# sourceMappingURL=yxdp-python-gateway.js.map