import { createServer } from "node:http";
import { timingSafeEqual } from "node:crypto";
import { loadRuntimeConfig } from "./config.js";
import { writeHttpRequestLog } from "./http-request-log.js";
import { runtimeHttpErrorStatus } from "./http-error.js";
import { AgentRuntimeService } from "./runtime/agent-runtime.js";
function loadConfigOrExit() {
    try {
        return loadRuntimeConfig();
    }
    catch (error) {
        const errorCode = error instanceof Error && /^agent_runtime_[a-z0-9_:]+$/.test(error.message)
            ? error.message
            : "agent_runtime_config_invalid";
        process.stderr.write(`${JSON.stringify({ event: "agent_runtime_startup_failed", error_code: errorCode })}\n`);
        process.exitCode = 78;
        throw new Error(errorCode);
    }
}
const config = loadConfigOrExit();
let runtime;
let startupError;
const requestIds = new WeakMap();
function json(response, status, body) {
    response.writeHead(status, { "content-type": "application/json", "cache-control": "no-store" });
    response.end(JSON.stringify(body));
}
function requestId(request) {
    const existing = requestIds.get(request);
    if (existing !== undefined)
        return existing;
    const supplied = request.headers["x-request-id"];
    const value = typeof supplied === "string" && supplied.length > 0 && supplied.length <= 128
        ? supplied
        : `node-${Date.now().toString(36)}`;
    requestIds.set(request, value);
    return value;
}
function errorJson(request, response, status, code) {
    json(response, status, {
        error_code: code.slice(0, 160),
        request_id: requestId(request),
        retryable: status >= 500,
    });
}
function serviceAuthorized(request) {
    const expected = config.serviceToken ?? "";
    const supplied = request.headers.authorization?.startsWith("Bearer ")
        ? request.headers.authorization.slice(7)
        : "";
    const expectedBytes = Buffer.from(expected);
    const suppliedBytes = Buffer.from(supplied);
    return expectedBytes.length >= 32 && expectedBytes.length === suppliedBytes.length && timingSafeEqual(expectedBytes, suppliedBytes);
}
async function body(request) {
    const chunks = [];
    let size = 0;
    for await (const chunk of request) {
        const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
        size += bytes.length;
        if (size > 2 * 1024 * 1024)
            throw new Error("agent_runtime_request_too_large");
        chunks.push(bytes);
    }
    const parsed = JSON.parse(Buffer.concat(chunks).toString("utf8"));
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
        throw new Error("agent_runtime_request_body_invalid");
    }
    return parsed;
}
function header(request, name) {
    const value = request.headers[name];
    if (typeof value !== "string" || value.length === 0)
        throw new Error(`agent_runtime_${name.replaceAll("-", "_")}_required`);
    return value;
}
function optionalHeader(request, name) {
    const value = request.headers[name];
    if (value === undefined)
        return undefined;
    if (typeof value !== "string" || value.length === 0)
        throw new Error(`agent_runtime_${name.replaceAll("-", "_")}_invalid`);
    return value;
}
function requireExactKeys(value, expected, code) {
    const actual = Object.keys(value).sort();
    const sorted = [...expected].sort();
    if (actual.length !== sorted.length || actual.some((key, index) => key !== sorted[index])) {
        throw new Error(code);
    }
}
async function handle(request, response) {
    const url = new URL(request.url ?? "/", `http://${config.host}:${config.port}`);
    const currentRequestId = requestId(request);
    const startedAt = performance.now();
    response.setHeader("x-request-id", currentRequestId);
    response.once("finish", () => {
        const sessionId = /^\/internal\/v1\/sessions\/([^/]+)/.exec(url.pathname)?.[1];
        const runId = /^\/internal\/v1\/runs\/([^/]+)/.exec(url.pathname)?.[1];
        writeHttpRequestLog({
            event: "agent_runtime_http",
            request_id: currentRequestId,
            session_id: sessionId === undefined ? undefined : decodeURIComponent(sessionId),
            run_id: runId === undefined ? undefined : decodeURIComponent(runId),
            method: request.method,
            route: url.pathname.replaceAll(/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, ":id"),
            status: response.statusCode,
            duration_ms: performance.now() - startedAt,
        });
    });
    if (request.method === "GET" && url.pathname === "/healthz") {
        json(response, 200, { status: "ok", phase: "phase6a-foundation" });
        return;
    }
    if (request.method === "GET" && url.pathname === "/readyz") {
        const ready = config.enabled && runtime !== undefined && startupError === undefined;
        json(response, ready ? 200 : 503, { ready, phase: "phase6a-foundation", error: startupError });
        return;
    }
    if (!serviceAuthorized(request)) {
        errorJson(request, response, 401, "agent_runtime_service_auth_required");
        return;
    }
    if (runtime === undefined) {
        errorJson(request, response, 503, startupError ?? "agent_runtime_disabled");
        return;
    }
    try {
        if (request.method === "GET" && url.pathname === "/metrics") {
            response.writeHead(200, {
                "content-type": "text/plain; version=0.0.4; charset=utf-8",
                "cache-control": "no-store",
            });
            response.end(runtime.metrics());
            return;
        }
        if (request.method === "POST" && url.pathname === "/internal/v1/sessions") {
            const input = await body(request);
            requireExactKeys(input, ["session_id"], "agent_runtime_session_schema_invalid");
            json(response, 200, await runtime.createSession(String(input.session_id ?? "")));
            return;
        }
        const sessionMatch = /^\/internal\/v1\/sessions\/([^/]+)$/.exec(url.pathname);
        if (request.method === "DELETE" && sessionMatch?.[1] !== undefined) {
            const requestId = url.searchParams.get("request_id") ?? "";
            const expectedCursorEpoch = Number(url.searchParams.get("expected_cursor_epoch") ?? "");
            if (requestId.length === 0)
                throw new Error("agent_runtime_delete_request_id_required");
            if (!Number.isSafeInteger(expectedCursorEpoch) || expectedCursorEpoch < 1) {
                throw new Error("agent_runtime_expected_cursor_epoch_invalid");
            }
            json(response, 200, await runtime.deleteSession(decodeURIComponent(sessionMatch[1]), requestId, expectedCursorEpoch));
            return;
        }
        if (request.method === "GET" && sessionMatch?.[1] !== undefined) {
            json(response, 200, await runtime.lookupSession(decodeURIComponent(sessionMatch[1])));
            return;
        }
        const messagesMatch = /^\/internal\/v1\/sessions\/([^/]+)\/messages$/.exec(url.pathname);
        if (request.method === "GET" && messagesMatch?.[1] !== undefined) {
            const after = Number(url.searchParams.get("after_seq") ?? "0");
            const limit = Number(url.searchParams.get("limit") ?? "100");
            json(response, 200, await runtime.committedMessages(decodeURIComponent(messagesMatch[1]), after, limit));
            return;
        }
        const prepareMatch = /^\/internal\/v1\/sessions\/([^/]+)\/runs\/prepare$/.exec(url.pathname);
        if (request.method === "POST" && prepareMatch?.[1] !== undefined) {
            const input = await body(request);
            if (input.session_id !== decodeURIComponent(prepareMatch[1]))
                throw new Error("agent_runtime_prepare_session_mismatch");
            json(response, 200, await runtime.prepare(input, header(request, "x-agent-grant-expires-at")));
            return;
        }
        const measurementMatch = /^\/internal\/v1\/runs\/([^/]+)\/measure-next-input$/.exec(url.pathname);
        if (request.method === "POST" && measurementMatch?.[1] !== undefined) {
            json(response, 200, await runtime.measureNextInput(decodeURIComponent(measurementMatch[1]), await body(request)));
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
            json(response, 200, await runtime.start(decodeURIComponent(startMatch[1]), String(input.attempt_id ?? ""), String(input.grant_id ?? ""), String(input.grant_token ?? ""), header(request, "x-agent-grant-expires-at"), startMatch[2] === "resume", requestedMode));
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
            if (!Number.isSafeInteger(after) || after < 0)
                throw new Error("agent_runtime_after_seq_invalid");
            json(response, 200, await runtime.events(decodeURIComponent(eventsMatch[1]), after));
            return;
        }
        const liveMatch = /^\/internal\/v1\/runs\/([^/]+)\/live$/.exec(url.pathname);
        if (request.method === "GET" && liveMatch?.[1] !== undefined) {
            const afterLiveSeq = Number(url.searchParams.get("after_live_seq") ?? "0");
            if (!Number.isSafeInteger(afterLiveSeq) || afterLiveSeq < 0) {
                throw new Error("agent_runtime_after_live_seq_invalid");
            }
            const decodedRunId = decodeURIComponent(liveMatch[1]);
            const observed = await runtime.live(decodedRunId, afterLiveSeq);
            response.writeHead(200, {
                "content-type": "text/event-stream",
                "cache-control": "no-store",
                "x-accel-buffering": "no",
            });
            if (!Array.isArray(observed)) {
                response.end(`event: live.reset\ndata: ${JSON.stringify({
                    schema_version: "agent-runtime.v1",
                    run_id: decodedRunId,
                    after_live_seq: afterLiveSeq,
                    kind: "live.reset",
                    reason: "durable_rebuild_required",
                })}\n\n`);
                return;
            }
            response.end(observed.map((event) => `event: ${event.kind}\ndata: ${JSON.stringify(event)}\n\n`).join(""));
            return;
        }
        const rebuildMatch = /^\/internal\/v1\/sessions\/([^/]+)\/projections\/rebuild$/.exec(url.pathname);
        if (request.method === "POST" && rebuildMatch?.[1] !== undefined) {
            const epoch = await runtime.rebuildSessionProjections(decodeURIComponent(rebuildMatch[1]));
            json(response, 200, { cursor_epoch: epoch, rebuilt: true });
            return;
        }
        errorJson(request, response, 404, "not_found");
    }
    catch (error) {
        const code = error instanceof Error ? error.message : "agent_runtime_internal_error";
        errorJson(request, response, runtimeHttpErrorStatus(error), code);
    }
}
let shuttingDown = false;
// Postgres or the Python gateway may be briefly unavailable when this process starts
// (e.g. right after a database restart). Keep retrying instead of staying
// not-ready forever while the process still looks alive to Docker.
async function initializeRuntimeWithRetry() {
    let delayMs = 1_000;
    while (!shuttingDown) {
        let candidate;
        try {
            candidate = new AgentRuntimeService(config);
            await candidate.initialize();
            if (shuttingDown) {
                await candidate.close();
                return;
            }
            runtime = candidate;
            startupError = undefined;
            process.stdout.write(`${JSON.stringify({ event: "agent_runtime_ready" })}\n`);
            return;
        }
        catch (error) {
            startupError = error instanceof Error ? error.message : String(error);
            process.stderr.write(`${JSON.stringify({
                event: "agent_runtime_startup_retry",
                error: startupError,
                retry_in_ms: delayMs,
            })}\n`);
            await candidate?.close().catch(() => undefined);
        }
        await new Promise((resolve) => setTimeout(resolve, delayMs));
        delayMs = Math.min(delayMs * 2, 30_000);
    }
}
async function bootstrap() {
    if (config.enabled) {
        startupError = "agent_runtime_starting";
        void initializeRuntimeWithRetry();
    }
    const server = createServer((request, response) => {
        void handle(request, response);
    });
    const shutdown = () => {
        shuttingDown = true;
        server.close(() => {
            void runtime?.close().finally(() => process.exit(0));
        });
    };
    process.once("SIGTERM", shutdown);
    process.once("SIGINT", shutdown);
    server.listen(config.port, config.host, () => {
        process.stdout.write(`agent-runtime phase6a listening on ${config.host}:${config.port}\n`);
    });
}
await bootstrap();
//# sourceMappingURL=server.js.map