import { randomUUID } from "node:crypto";

import {
  createAssistantMessageEventStream,
  createModels,
  createProvider,
  type Api,
  type AssistantMessage,
  type AssistantMessageEventStream,
  type Context,
  type DeferredCancelOptions,
  type DeferredFetchOptions,
  type DeferredHandle,
  type JsonValue,
  type Model,
  type Models,
  type Provider,
  type SimpleStreamOptions,
  type StreamOptions,
  type ToolCall,
  type Usage,
} from "@earendil-works/pi-ai";

import { validateContract } from "../contracts.js";
import type { SyntheticModelId } from "../runtime/runtime-profile.js";
import {
  projectDefaultAgentModelContext,
  type DeepAgentContextBudgetOptions,
  type DeepAgentContextProjectionTelemetry,
} from "./default-agent-context-projection.js";

export const YXDP_GATEWAY_API = "yxdp-python-gateway-v1";
export const YXDP_GATEWAY_PROVIDER = "yxdp-python-gateway";

export interface GatewayAuthorization {
  runId: string;
  sessionId: string;
  attemptId: string;
  grantId: string;
  grantToken: string;
  grantExpiresAt?: string;
}

export interface GatewayProviderOptions {
  baseUrl: string;
  serviceToken: string;
  modelId: SyntheticModelId;
  authorization: () => GatewayAuthorization | undefined;
  contextBudget?: DeepAgentContextBudgetOptions;
  contextBudgetTelemetry?: (event: DeepAgentContextBudgetEvent) => void;
  fetch?: typeof globalThis.fetch;
}

export interface DeepAgentContextBudgetEvent extends DeepAgentContextProjectionTelemetry {
  event: "deep_agent_context_budget";
  run_id: string;
  attempt_id: string;
  logical_call_id: string;
  provider_input_tokens: number | null;
  provider_output_tokens: number | null;
}

interface ModelGatewayRequest {
  schema_version: "agent-runtime.v1";
  logical_call_id: string;
  run_id: string;
  session_id: string;
  attempt_id: string;
  task_name: SyntheticModelId;
  model: {
    provider: typeof YXDP_GATEWAY_PROVIDER;
    id: SyntheticModelId;
    api: typeof YXDP_GATEWAY_API;
  };
  context: JsonValue;
  options: JsonValue;
  grant_id: string;
}

interface DeferredData {
  request: ModelGatewayRequest;
  routeChangeDescriptor: JsonValue;
  contextBudgetTelemetry?: DeepAgentContextProjectionTelemetry;
}

interface BuiltRequest {
  request: ModelGatewayRequest;
  contextBudgetTelemetry?: DeepAgentContextProjectionTelemetry;
}

interface GatewayStreamEvent {
  schema_version: "agent-runtime.v1";
  event: string;
  logical_call_id: string;
  [key: string]: unknown;
}

function emptyUsage(): Usage {
  return {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
}

function initialMessage(model: Model<Api>): AssistantMessage {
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

function cloneJson(value: unknown): JsonValue {
  const encoded = JSON.stringify(value);
  if (encoded === undefined) throw new Error("agent_runtime_gateway_context_not_json");
  return JSON.parse(encoded) as JsonValue;
}

function gatewayContext(context: Context): JsonValue {
  const messages = context.messages.map((message) => {
    if (message.role === "user") {
      const content = typeof message.content === "string"
        ? message.content
        : message.content.map((item) => {
            if (item.type !== "text") throw new Error("agent_runtime_gateway_image_input_forbidden");
            return { type: "text", text: item.text };
          });
      return { role: "user", content, timestamp: message.timestamp };
    }
    if (message.role === "toolResult") {
      const content = message.content.map((item) => {
        if (item.type !== "text") throw new Error("agent_runtime_gateway_image_result_forbidden");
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
      if (item.type === "text") return { type: "text", text: item.text };
      if (item.type === "thinking") return { type: "thinking", thinking: item.thinking };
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

function gatewayOptions(
  options: StreamOptions | SimpleStreamOptions | undefined,
  defaultMaxTokens?: number,
): JsonValue {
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

function buildRequest(
  model: Model<Api>,
  context: Context,
  options: StreamOptions | SimpleStreamOptions | undefined,
  authorization: GatewayAuthorization,
  expectedModelId: SyntheticModelId,
  contextBudget: DeepAgentContextBudgetOptions | undefined,
  logicalCallId = randomUUID(),
): BuiltRequest {
  if (
    model.provider !== YXDP_GATEWAY_PROVIDER ||
    model.id !== expectedModelId ||
    model.api !== YXDP_GATEWAY_API
  ) {
    throw new Error("agent_runtime_synthetic_model_identity_mismatch");
  }
  const projection = expectedModelId === "default_agent_turn_v1"
    ? projectDefaultAgentModelContext(context, contextBudget ?? {
        mode: "off",
        historyTurns: 4,
        historyChars: 12_000,
      })
    : undefined;
  const request: ModelGatewayRequest = {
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
    options: gatewayOptions(
      options,
      expectedModelId === "default_agent_turn_v1" ? model.maxTokens : undefined,
    ),
    grant_id: authorization.grantId,
  };
  const validation = validateContract("model-gateway-request.schema.json", request);
  if (!validation.valid) throw new Error(`agent_runtime_model_request_invalid:${validation.errors.join("|")}`);
  return {
    request,
    ...(projection === undefined ? {} : { contextBudgetTelemetry: projection.telemetry }),
  };
}

function parseDeferredData(handle: DeferredHandle): DeferredData {
  const data = handle.data;
  if (typeof data !== "object" || data === null || Array.isArray(data)) {
    throw new Error("agent_runtime_deferred_data_invalid");
  }
  const request = data.request;
  if (typeof request !== "object" || request === null || Array.isArray(request)) {
    throw new Error("agent_runtime_deferred_request_invalid");
  }
  return {
    request: request as unknown as ModelGatewayRequest,
    routeChangeDescriptor: data.routeChangeDescriptor ?? null,
    ...(typeof data.contextBudgetTelemetry === "object" && data.contextBudgetTelemetry !== null &&
      !Array.isArray(data.contextBudgetTelemetry)
      ? { contextBudgetTelemetry: data.contextBudgetTelemetry as unknown as DeepAgentContextProjectionTelemetry }
      : {}),
  };
}

function emitContextBudgetTelemetry(
  options: GatewayProviderOptions,
  request: ModelGatewayRequest,
  telemetry: DeepAgentContextProjectionTelemetry | undefined,
  usage?: Usage,
): void {
  if (telemetry === undefined) return;
  const event: DeepAgentContextBudgetEvent = {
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
    } catch {
      // Telemetry must never alter the model protocol or completion outcome.
    }
  } else {
    try {
      console.info(JSON.stringify(event));
    } catch {
      // Structured logging is best-effort and content-free.
    }
  }
}

function usageFromReceipt(receipt: Record<string, unknown>): Usage {
  const raw = receipt.usage;
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) return emptyUsage();
  const usage = raw as Record<string, unknown>;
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

function responseError(message: AssistantMessage, reason: "error" | "aborted", errorMessage: string): AssistantMessage {
  return { ...message, stopReason: reason, errorMessage, timestamp: Date.now() };
}

function consumeGatewayStream(
  model: Model<Api>,
  response: Response,
  request: ModelGatewayRequest,
  signal: AbortSignal | undefined,
  options: GatewayProviderOptions,
  contextBudgetTelemetry?: DeepAgentContextProjectionTelemetry,
): AssistantMessageEventStream {
  const stream = createAssistantMessageEventStream();
  const partial = initialMessage(model);
  stream.push({ type: "start", partial: { ...partial } });
  void (async () => {
    let textIndex: number | undefined;
    const toolIndices = new Map<string, number>();
    const toolNames = new Map<string, string>();
    const toolArgs = new Map<string, string>();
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
        if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true });
        while (buffer.includes("\n\n")) {
          const boundary = buffer.indexOf("\n\n");
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const lines = frame.split("\n").filter((line) => line.length > 0);
          if (lines.length !== 1 || !lines[0]?.startsWith("data: ")) {
            throw new Error("agent_runtime_gateway_sse_frame_invalid");
          }
          const parsed: unknown = JSON.parse(lines[0].slice(6));
          const validation = validateContract("model-stream.schema.json", parsed);
          if (!validation.valid) throw new Error(`agent_runtime_gateway_event_invalid:${validation.errors.join("|")}`);
          const event = parsed as GatewayStreamEvent;
          if (event.logical_call_id !== request.logical_call_id) {
            throw new Error("agent_runtime_gateway_logical_call_mismatch");
          }
          if (event.event === "model.delta") {
            if (typeof event.text !== "string") throw new Error("agent_runtime_gateway_text_invalid");
            if (textIndex === undefined) {
              textIndex = partial.content.length;
              partial.content.push({ type: "text", text: "" });
              stream.push({ type: "text_start", contentIndex: textIndex, partial: { ...partial } });
            }
            const content = partial.content[textIndex];
            if (content?.type !== "text") throw new Error("agent_runtime_gateway_text_state_invalid");
            content.text += event.text;
            stream.push({ type: "text_delta", contentIndex: textIndex, delta: event.text, partial: { ...partial } });
          } else if (event.event === "model.tool_call_start") {
            if (typeof event.id !== "string" || typeof event.name !== "string") {
              throw new Error("agent_runtime_gateway_tool_start_invalid");
            }
            const index = partial.content.length;
            toolIndices.set(event.id, index);
            toolNames.set(event.id, event.name);
            toolArgs.set(event.id, "");
            partial.content.push({ type: "toolCall", id: event.id, name: event.name, arguments: {} });
            stream.push({ type: "toolcall_start", contentIndex: index, partial: { ...partial } });
          } else if (event.event === "model.tool_call_delta") {
            if (typeof event.id !== "string" || typeof event.delta !== "string") {
              throw new Error("agent_runtime_gateway_tool_delta_invalid");
            }
            const index = toolIndices.get(event.id);
            if (index === undefined) throw new Error("agent_runtime_gateway_tool_delta_without_start");
            toolArgs.set(event.id, (toolArgs.get(event.id) ?? "") + event.delta);
            stream.push({ type: "toolcall_delta", contentIndex: index, delta: event.delta, partial: { ...partial } });
          } else if (event.event === "model.tool_call_done") {
            if (typeof event.id !== "string" || typeof event.name !== "string") {
              throw new Error("agent_runtime_gateway_tool_done_invalid");
            }
            const index = toolIndices.get(event.id);
            if (index === undefined || toolNames.get(event.id) !== event.name) {
              throw new Error("agent_runtime_gateway_tool_done_mismatch");
            }
            const toolCall: ToolCall = {
              type: "toolCall",
              id: event.id,
              name: event.name,
              arguments: event.args as Record<string, unknown>,
            };
            partial.content[index] = toolCall;
            stream.push({ type: "toolcall_end", contentIndex: index, toolCall, partial: { ...partial } });
          } else if (event.event === "model.deferred") {
            const handle = event.handle;
            if (typeof handle !== "object" || handle === null || Array.isArray(handle)) {
              throw new Error("agent_runtime_gateway_deferred_invalid");
            }
            const source = handle as Record<string, unknown>;
            if (typeof source.handle_id !== "string") throw new Error("agent_runtime_gateway_handle_id_invalid");
            const deferred: DeferredHandle = {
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
            const message: AssistantMessage = { ...partial, stopReason: "deferred", deferred, timestamp: Date.now() };
            stream.push({ type: "done", reason: "deferred", message });
            return;
          } else if (event.event === "model.terminal") {
            const receipt = event.receipt;
            if (typeof receipt !== "object" || receipt === null || Array.isArray(receipt)) {
              throw new Error("agent_runtime_gateway_receipt_invalid");
            }
            const record = receipt as Record<string, unknown>;
            if (typeof record.audit_call_id !== "string") throw new Error("agent_runtime_gateway_audit_id_invalid");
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
            const stopReason = rawStopReason as "stop" | "toolUse" | "length" | "error" | "aborted";
            const message: AssistantMessage = {
              ...partial,
              responseId: record.audit_call_id,
              usage: usageFromReceipt(record),
              stopReason: stopReason as AssistantMessage["stopReason"],
              ...(typeof event.error_code === "string" ? { errorMessage: event.error_code } : {}),
              timestamp: Date.now(),
            };
            emitContextBudgetTelemetry(options, request, contextBudgetTelemetry, message.usage);
            if (stopReason === "error" || stopReason === "aborted") {
              stream.push({ type: "error", reason: stopReason, error: message });
            } else {
              stream.push({ type: "done", reason: stopReason, message });
            }
            return;
          } else {
            throw new Error("agent_runtime_gateway_event_unknown");
          }
        }
      }
      throw new Error("agent_runtime_gateway_terminal_missing");
    } catch (error) {
      emitContextBudgetTelemetry(options, request, contextBudgetTelemetry);
      const aborted = signal?.aborted === true || (error instanceof DOMException && error.name === "AbortError");
      const message = responseError(partial, aborted ? "aborted" : "error", error instanceof Error ? error.message : String(error));
      stream.push({ type: "error", reason: aborted ? "aborted" : "error", error: message });
    }
  })();
  return stream;
}

function requireAuthorization(options: GatewayProviderOptions): GatewayAuthorization {
  const authorization = options.authorization();
  if (authorization === undefined) throw new Error("agent_runtime_gateway_authorization_missing");
  return authorization;
}

async function post(
  options: GatewayProviderOptions,
  path: string,
  request: ModelGatewayRequest,
  signal: AbortSignal | undefined,
): Promise<Response> {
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

export function createYxdpPythonGateway(options: GatewayProviderOptions): {
  provider: Provider<typeof YXDP_GATEWAY_API>;
  models: Models;
  model: Model<typeof YXDP_GATEWAY_API>;
} {
  if (options.serviceToken.length < 32) throw new Error("agent_runtime_python_service_token_invalid");
  const model: Model<typeof YXDP_GATEWAY_API> = {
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
    stream(requestModel: Model<Api>, context: Context, streamOptions?: StreamOptions): AssistantMessageEventStream {
      const authorization = requireAuthorization(options);
      const built = buildRequest(
        requestModel,
        context,
        streamOptions,
        authorization,
        options.modelId,
        options.contextBudget,
      );
      const request = built.request;
      const pending = createAssistantMessageEventStream();
      void post(options, "/internal/agent-runtime/v1/model/stream", request, streamOptions?.signal)
        .then((response) => consumeGatewayStream(
          requestModel,
          response,
          request,
          streamOptions?.signal,
          options,
          built.contextBudgetTelemetry,
        ))
        .then(async (source) => {
          for await (const event of source) pending.push(event);
        })
        .catch((error: unknown) => {
          emitContextBudgetTelemetry(options, request, built.contextBudgetTelemetry);
          const message = responseError(initialMessage(requestModel), "error", error instanceof Error ? error.message : String(error));
          pending.push({ type: "error", reason: "error", error: message });
        });
      return pending;
    },
    streamSimple(requestModel: Model<Api>, context: Context, streamOptions?: SimpleStreamOptions): AssistantMessageEventStream {
      return streams.stream(requestModel, context, streamOptions);
    },
    fetchDeferred(
      requestModel: Model<Api>,
      handle: DeferredHandle,
      fetchOptions?: DeferredFetchOptions,
    ): AssistantMessageEventStream {
      const authorization = requireAuthorization(options);
      const data = parseDeferredData(handle);
      if (
        requestModel.id !== options.modelId || handle.modelId !== options.modelId ||
        data.request.task_name !== options.modelId || data.request.model.id !== options.modelId
      ) throw new Error("agent_runtime_deferred_model_identity_mismatch");
      const request = {
        ...data.request,
        attempt_id: authorization.attemptId,
        grant_id: authorization.grantId,
      };
      const validation = validateContract("model-gateway-request.schema.json", request);
      if (!validation.valid) throw new Error(`agent_runtime_deferred_request_invalid:${validation.errors.join("|")}`);
      const pending = createAssistantMessageEventStream();
      void post(options, `/internal/agent-runtime/v1/model/deferred/${encodeURIComponent(handle.id)}/fetch`, request, fetchOptions?.signal)
        .then((response) => consumeGatewayStream(
          requestModel,
          response,
          request,
          fetchOptions?.signal,
          options,
          data.contextBudgetTelemetry,
        ))
        .then(async (source) => {
          for await (const event of source) pending.push(event);
        })
        .catch((error: unknown) => {
          emitContextBudgetTelemetry(options, request, data.contextBudgetTelemetry);
          const message = responseError(initialMessage(requestModel), "error", error instanceof Error ? error.message : String(error));
          pending.push({ type: "error", reason: "error", error: message });
        });
      return pending;
    },
    async cancelDeferred(
      _requestModel: Model<Api>,
      handle: DeferredHandle,
      cancelOptions?: DeferredCancelOptions,
    ): Promise<void> {
      const authorization = requireAuthorization(options);
      const data = parseDeferredData(handle);
      if (
        handle.modelId !== options.modelId || data.request.task_name !== options.modelId ||
        data.request.model.id !== options.modelId
      ) throw new Error("agent_runtime_deferred_model_identity_mismatch");
      const request = { ...data.request, attempt_id: authorization.attemptId, grant_id: authorization.grantId };
      const response = await post(
        options,
        `/internal/agent-runtime/v1/model/deferred/${encodeURIComponent(handle.id)}/cancel`,
        request,
        cancelOptions?.signal,
      );
      if (!response.ok) throw new Error(`agent_runtime_gateway_cancel_http_${response.status}`);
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
  if (
    mutableModels.getProviders().length !== 1 ||
    mutableModels.getModels().length !== 1 ||
    mutableModels.getModels()[0]?.id !== options.modelId
  ) {
    throw new Error("agent_runtime_synthetic_models_invariant_failed");
  }
  return { provider, models: mutableModels, model };
}
