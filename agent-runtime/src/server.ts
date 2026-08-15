import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { timingSafeEqual } from "node:crypto";

import { loadRuntimeConfig } from "./config.js";
import { AgentRuntimeService } from "./runtime/agent-runtime.js";
import type { Phase2RunPrepareBody } from "./runtime/manual-drive-adapter.js";

const config = loadRuntimeConfig();
let runtime: AgentRuntimeService | undefined;
let startupError: string | undefined;

function json(response: ServerResponse, status: number, body: unknown): void {
  response.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" });
  response.end(JSON.stringify(body));
}

function serviceAuthorized(request: IncomingMessage): boolean {
  const expected = config.serviceToken ?? "";
  const supplied = request.headers.authorization?.startsWith("Bearer ")
    ? request.headers.authorization.slice(7)
    : "";
  const expectedBytes = Buffer.from(expected);
  const suppliedBytes = Buffer.from(supplied);
  return expectedBytes.length >= 32 && expectedBytes.length === suppliedBytes.length && timingSafeEqual(expectedBytes, suppliedBytes);
}

async function body(request: IncomingMessage): Promise<Record<string, unknown>> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    size += bytes.length;
    if (size > 2 * 1024 * 1024) throw new Error("agent_runtime_request_too_large");
    chunks.push(bytes);
  }
  const parsed: unknown = JSON.parse(Buffer.concat(chunks).toString("utf8"));
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
    throw new Error("agent_runtime_request_body_invalid");
  }
  return parsed as Record<string, unknown>;
}

function header(request: IncomingMessage, name: string): string {
  const value = request.headers[name];
  if (typeof value !== "string" || value.length === 0) throw new Error(`agent_runtime_${name.replaceAll("-", "_")}_required`);
  return value;
}

function optionalHeader(request: IncomingMessage, name: string): string | undefined {
  const value = request.headers[name];
  if (value === undefined) return undefined;
  if (typeof value !== "string" || value.length === 0) throw new Error(`agent_runtime_${name.replaceAll("-", "_")}_invalid`);
  return value;
}

function requireExactKeys(value: Record<string, unknown>, expected: readonly string[], code: string): void {
  const actual = Object.keys(value).sort();
  const sorted = [...expected].sort();
  if (actual.length !== sorted.length || actual.some((key, index) => key !== sorted[index])) {
    throw new Error(code);
  }
}

function errorStatus(error: unknown): number {
  const code = error instanceof Error ? error.message : String(error);
  if (code.includes("not_found")) return 404;
  if (code.includes("auth") || code.includes("grant") || code.includes("attempt_mismatch")) return 403;
  if (code.includes("conflict") || code.includes("mismatch") || code.includes("busy")) return 409;
  if (code.includes("invalid") || code.includes("required") || code.includes("too_large")) return 422;
  return 503;
}

async function handle(request: IncomingMessage, response: ServerResponse): Promise<void> {
  const url = new URL(request.url ?? "/", `http://${config.host}:${config.port}`);
  if (request.method === "GET" && url.pathname === "/healthz") {
    json(response, 200, { status: "ok", phase: "phase4-tool-receipt" });
    return;
  }
  if (request.method === "GET" && url.pathname === "/readyz") {
    const ready = config.enabled && runtime !== undefined && startupError === undefined;
    json(response, ready ? 200 : 503, { ready, phase: "phase4-tool-receipt", error: startupError });
    return;
  }
  if (!serviceAuthorized(request)) {
    json(response, 401, { error: "agent_runtime_service_auth_required" });
    return;
  }
  if (runtime === undefined) {
    json(response, 503, { error: startupError ?? "agent_runtime_disabled" });
    return;
  }
  try {
    if (request.method === "POST" && url.pathname === "/internal/v1/sessions") {
      const input = await body(request);
      requireExactKeys(input, ["session_id"], "agent_runtime_session_schema_invalid");
      json(response, 200, await runtime.createSession(String(input.session_id ?? "")));
      return;
    }
    const sessionMatch = /^\/internal\/v1\/sessions\/([^/]+)$/.exec(url.pathname);
    if (request.method === "GET" && sessionMatch?.[1] !== undefined) {
      json(response, 200, await runtime.lookupSession(decodeURIComponent(sessionMatch[1])));
      return;
    }
    const prepareMatch = /^\/internal\/v1\/sessions\/([^/]+)\/runs\/prepare$/.exec(url.pathname);
    if (request.method === "POST" && prepareMatch?.[1] !== undefined) {
      const input = await body(request) as unknown as Phase2RunPrepareBody;
      if (input.session_id !== decodeURIComponent(prepareMatch[1])) throw new Error("agent_runtime_prepare_session_mismatch");
      json(response, 200, await runtime.prepare(input, header(request, "x-agent-grant-expires-at")));
      return;
    }
    const runMatch = /^\/internal\/v1\/runs\/([^/]+)$/.exec(url.pathname);
    if (request.method === "GET" && runMatch?.[1] !== undefined) {
      json(response, 200, await runtime.lookupRun(decodeURIComponent(runMatch[1])));
      return;
    }
    const startMatch = /^\/internal\/v1\/runs\/([^/]+)\/(start|resume)$/.exec(url.pathname);
    if (request.method === "POST" && startMatch?.[1] !== undefined && startMatch[2] !== undefined) {
      const input = await body(request);
      requireExactKeys(input, ["attempt_id", "grant_id", "grant_token"], "agent_runtime_start_schema_invalid");
      const requestedMode = optionalHeader(request, "x-agent-reconciliation-mode") ?? "authorized";
      if (!["authorized", "receipt_only", "authorization_denied"].includes(requestedMode)) {
        throw new Error("agent_runtime_reconciliation_mode_invalid");
      }
      json(response, 200, await runtime.start(
        decodeURIComponent(startMatch[1]),
        String(input.attempt_id ?? ""),
        String(input.grant_id ?? ""),
        String(input.grant_token ?? ""),
        header(request, "x-agent-grant-expires-at"),
        startMatch[2] === "resume",
        requestedMode as "authorized" | "receipt_only" | "authorization_denied",
      ));
      return;
    }
    const cancelMatch = /^\/internal\/v1\/runs\/([^/]+)\/cancel$/.exec(url.pathname);
    if (request.method === "POST" && cancelMatch?.[1] !== undefined) {
      json(response, 200, await runtime.cancel(decodeURIComponent(cancelMatch[1])));
      return;
    }
    const eventsMatch = /^\/internal\/v1\/runs\/([^/]+)\/events$/.exec(url.pathname);
    if (request.method === "GET" && eventsMatch?.[1] !== undefined) {
      const after = Number(url.searchParams.get("after_seq") ?? "0");
      if (!Number.isSafeInteger(after) || after < 0) throw new Error("agent_runtime_after_seq_invalid");
      json(response, 200, await runtime.events(decodeURIComponent(eventsMatch[1]), after));
      return;
    }
    const rebuildMatch = /^\/internal\/v1\/sessions\/([^/]+)\/projections\/rebuild$/.exec(url.pathname);
    if (request.method === "POST" && rebuildMatch?.[1] !== undefined) {
      const epoch = await runtime.rebuildSessionProjections(decodeURIComponent(rebuildMatch[1]));
      json(response, 200, { cursor_epoch: epoch, rebuilt: true });
      return;
    }
    json(response, 404, { error: "not_found" });
  } catch (error) {
    const code = error instanceof Error ? error.message : "agent_runtime_internal_error";
    json(response, errorStatus(error), { error: code.slice(0, 240) });
  }
}

async function bootstrap(): Promise<void> {
  if (config.enabled) {
    try {
      runtime = new AgentRuntimeService(config);
      await runtime.initialize();
    } catch (error) {
      startupError = error instanceof Error ? error.message : String(error);
      runtime = undefined;
    }
  }
  const server = createServer((request, response) => {
    void handle(request, response);
  });
  const shutdown = (): void => {
    server.close(() => {
      void runtime?.close().finally(() => process.exit(0));
    });
  };
  process.once("SIGTERM", shutdown);
  process.once("SIGINT", shutdown);
  server.listen(config.port, config.host, () => {
    process.stdout.write(`agent-runtime phase4 listening on ${config.host}:${config.port}\n`);
  });
}

await bootstrap();
