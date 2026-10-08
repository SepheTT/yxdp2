import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { createServer } from "node:http";
import { dirname, resolve } from "node:path";
import { performance } from "node:perf_hooks";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { Pool } from "pg";
import { PostgresSessionRepository } from "../postgres/session-repo.js";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
import { YxdpRunProjection } from "../runtime/event-projector.js";
import { cleanupTestResources, createPostgresTestDatabase, getPostgresTestDsn } from "./postgres-test-utils.js";
const PG_DSN = getPostgresTestDsn();
const SERVICE_TOKEN = "python-service-token-at-least-32-characters";
const GRANT_TOKEN = "G".repeat(43);
let hostFinalizedReadTurns = 0;
let safeReadToolCalls = 0;
let lifecycleOperations = { cancelled: 0, rebuilt: 0, deleted: 0 };
const repositoryRoot = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const pythonFixture = resolve(repositoryRoot, "src/test/fixtures/phase6-capacity-python-gateway.py");
function capacitySchema(environmentName, fallbackPrefix) {
    const schema = process.env[environmentName] ?? `${fallbackPrefix}_${randomUUID().replaceAll("-", "")}`;
    if (!/^[a-z][a-z0-9_]{0,62}$/.test(schema)) {
        throw new Error(`agent_runtime_capacity_schema_invalid:${environmentName}`);
    }
    return schema;
}
function pythonCandidates() {
    const explicit = process.env.PHASE6_CAPACITY_PYTHON_EXECUTABLE;
    const candidates = [
        explicit,
        resolve(repositoryRoot, "../backend/.venv/bin/python"),
    ].filter((item) => typeof item === "string" && item.length > 0);
    const gitMarker = resolve(repositoryRoot, "../.git");
    if (existsSync(gitMarker)) {
        const marker = readFileSync(gitMarker, "utf8").trim();
        const match = /^gitdir:\s*(.+)\/\.git\/worktrees\//.exec(marker);
        if (match?.[1] !== undefined)
            candidates.push(resolve(match[1], "backend/.venv/bin/python"));
    }
    candidates.push("python3");
    return [...new Set(candidates)];
}
async function capacityPythonGateway() {
    const configured = process.env.PHASE6_CAPACITY_PYTHON_GATEWAY_URL;
    if (configured !== undefined && configured.length > 0) {
        return { url: configured, close: async () => undefined };
    }
    let lastError = "agent_runtime_capacity_python_unavailable";
    for (const executable of pythonCandidates()) {
        if (executable.includes("/") && !existsSync(executable))
            continue;
        const pythonSchema = capacitySchema("PHASE6_CAPACITY_PYTHON_SCHEMA", "agent_phase6_capacity_py");
        const admin = new Pool({ connectionString: PG_DSN, max: 1 });
        const existing = await admin.query("SELECT 1 FROM pg_namespace WHERE nspname=$1", [pythonSchema]);
        if (existing.rowCount !== 0) {
            await admin.end();
            throw new Error("agent_runtime_capacity_python_schema_already_exists");
        }
        const child = spawn(executable, [pythonFixture], {
            cwd: resolve(repositoryRoot, ".."),
            env: {
                ...process.env,
                PYTHONPATH: resolve(repositoryRoot, "../backend"),
                AGENT_RUNTIME_TEST_PG_DSN: PG_DSN,
                PHASE6_CAPACITY_PYTHON_SCHEMA: pythonSchema,
            },
            stdio: ["ignore", "pipe", "pipe"],
        });
        let stderr = "";
        child.stderr?.setEncoding("utf8");
        child.stderr?.on("data", (chunk) => { stderr += chunk; });
        const exited = new Promise((resolveExit) => {
            child.once("exit", (code, signal) => resolveExit({ code, signal }));
        });
        // The parent owns this exact name so startup timeout/SIGKILL can still be cleaned.
        const close = (signal, requireSuccess) => cleanupTestResources(async () => {
            if (child.exitCode === null && child.signalCode === null)
                child.kill(signal);
            const result = await exited;
            if (requireSuccess)
                assert.equal(result.code, 0, JSON.stringify({ ...result, stderr }));
        }, () => admin.query(`DROP SCHEMA IF EXISTS "${pythonSchema}" CASCADE`), () => admin.end());
        const startup = await new Promise((resolveStartup) => {
            let buffer = "";
            const timer = setTimeout(() => resolveStartup(""), 30_000);
            child.stdout?.setEncoding("utf8");
            child.stdout?.on("data", (chunk) => {
                buffer += chunk;
                const boundary = buffer.indexOf("\n");
                if (boundary >= 0) {
                    clearTimeout(timer);
                    resolveStartup(buffer.slice(0, boundary).trim());
                }
            });
            child.once("exit", () => {
                clearTimeout(timer);
                resolveStartup("");
            });
        });
        const match = /^PHASE6_CAPACITY_GATEWAY=(http:\/\/127\.0\.0\.1:\d+) SCHEMA=/.exec(startup);
        if (match?.[1] !== undefined) {
            return {
                url: match[1],
                ownedProcess: child,
                close: () => close("SIGTERM", true),
            };
        }
        lastError = stderr.trim() || `${executable}:capacity_gateway_start_failed`;
        await close("SIGKILL", false);
    }
    throw new Error(lastError);
}
async function responseJson(response) {
    const value = await response.json();
    if (!response.ok)
        throw new Error(JSON.stringify(value));
    return value;
}
async function jsonBody(request) {
    const chunks = [];
    for await (const chunk of request)
        chunks.push(Buffer.from(chunk));
    return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}
function json(response, value, status = 200) {
    response.writeHead(status, { "content-type": "application/json" });
    response.end(JSON.stringify(value));
}
test("twenty concurrent default-agent turns commit only host-finalized text", async () => {
    const schema = capacitySchema("PHASE6_CAPACITY_RUNS_SCHEMA", "agent_phase6_capacity_runs");
    const admin = new Pool({ connectionString: PG_DSN, max: 2 });
    const attempts = new Map();
    const rounds = new Map();
    const modelCalls = new Map();
    const modelRefs = new Map();
    const finalizations = new Map();
    const completionCounts = new Map();
    const finalizationCounts = new Map();
    let activeModelStarted = false;
    const gateway = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${SERVICE_TOKEN}`);
            const path = request.url ?? "";
            if (request.method === "GET" &&
                (path === "/internal/agent-runtime/v1/recovery-ready" ||
                    path.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=default_agent_v1"))) {
                json(response, { ready: true });
                return;
            }
            const profile = path.match(/^\/internal\/agent-runtime\/v1\/sessions\/([^/]+)\/execution-profile$/);
            if (request.method === "GET" && profile !== null) {
                json(response, {
                    session_id: decodeURIComponent(profile[1]),
                    runtime_profile: "default_agent_v1",
                    binding_state: "active",
                    tool_specs: [{
                            name: "task_list", label: "List tasks", description: "List local tasks.",
                            parameters: { type: "object", properties: {}, additionalProperties: false },
                            owner: "node", execution_mode: "immediate", timeout_ms: 1_000,
                            replay_policy: "safe", max_effect: "read",
                        }],
                });
                return;
            }
            const hostStart = path.match(/^\/internal\/agent-runtime\/v1\/runs\/([^/]+)\/host\/start$/);
            if (request.method === "POST" && hostStart !== null) {
                const runId = decodeURIComponent(hostStart[1]);
                const body = await jsonBody(request);
                const attemptId = String(body.attempt_id);
                attempts.set(runId, attemptId);
                json(response, {
                    schema_version: "agent-runtime.v1", run_id: runId, attempt_id: attemptId,
                    state: "active", state_version: rounds.get(runId) ?? 0,
                    current_round: rounds.get(runId) ?? 0,
                });
                return;
            }
            const context = path.match(/^\/internal\/agent-runtime\/v1\/runs\/([^/]+)\/finalization-context\?/);
            if (request.method === "GET" && context !== null) {
                const runId = decodeURIComponent(context[1]);
                json(response, {
                    schema_version: "agent-runtime.v1", run_id: runId,
                    attempt_id: attempts.get(runId),
                    host_state: finalizations.has(runId) ? "finalizing" : "active",
                    current_round: rounds.get(runId) ?? 0, tool_receipt_refs: [], tools_terminal: true,
                    model_receipt_refs: modelRefs.has(runId) ? [modelRefs.get(runId)] : [],
                    models_healthy: modelRefs.has(runId),
                    finalization_receipt: finalizations.get(runId) ?? null,
                });
                return;
            }
            const roundStart = path.match(/^\/internal\/agent-runtime\/v1\/runs\/([^/]+)\/host\/rounds\/(\d+)\/start$/);
            if (request.method === "POST" && roundStart !== null) {
                const runId = decodeURIComponent(roundStart[1]);
                const round = Number(roundStart[2]);
                const body = await jsonBody(request);
                rounds.set(runId, round);
                json(response, {
                    schema_version: "agent-runtime.v1", run_id: runId,
                    attempt_id: attempts.get(runId), round, state_version: round, authorized: true,
                    request_hash: body.request_hash,
                });
                return;
            }
            if (request.method === "POST" && path === "/internal/agent-runtime/v1/model/stream") {
                const body = await jsonBody(request);
                const runId = String(body.run_id);
                const logicalCallId = String(body.logical_call_id);
                if (runId === "capacity-active-run") {
                    activeModelStarted = true;
                    return;
                }
                const call = (modelCalls.get(runId) ?? 0) + 1;
                modelCalls.set(runId, call);
                const modelRef = `audit-${runId}-${call}`;
                modelRefs.set(runId, modelRef);
                const events = call === 1 ? [
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_start",
                        logical_call_id: logicalCallId, id: `task-list-${runId}`, name: "task_list",
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_done",
                        logical_call_id: logicalCallId, id: `task-list-${runId}`, name: "task_list", args: {},
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.terminal",
                        logical_call_id: logicalCallId, stop_reason: "toolUse", error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                            audit_call_id: modelRef, request_hash: "a".repeat(64),
                            provider_id: "provider-qualified", model_id: "model-qualified",
                            model_name: "qualified-model", config_version: 9,
                            task_name: "default_agent_turn_v1", route_binding_id: "route-capacity",
                            route_binding_epoch: 1, retry_index: 0, status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4, created_at: "2026-08-16T01:02:03.004000Z",
                        },
                    },
                ] : [
                    {
                        schema_version: "agent-runtime.v1", event: "model.delta",
                        logical_call_id: logicalCallId, text: `unsafe-${runId}`,
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.terminal",
                        logical_call_id: logicalCallId, stop_reason: "stop", error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                            audit_call_id: modelRef, request_hash: "a".repeat(64),
                            provider_id: "provider-qualified", model_id: "model-qualified",
                            model_name: "qualified-model", config_version: 9,
                            task_name: "default_agent_turn_v1", route_binding_id: "route-capacity",
                            route_binding_epoch: 1, retry_index: 0, status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4, created_at: "2026-08-16T01:02:03.004000Z",
                        },
                    },
                ];
                response.writeHead(200, { "content-type": "text/event-stream" });
                response.end(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
                return;
            }
            const finalize = path.match(/^\/internal\/agent-runtime\/v1\/runs\/([^/]+)\/finalize-assistant$/);
            if (request.method === "POST" && finalize !== null) {
                const runId = decodeURIComponent(finalize[1]);
                const body = await jsonBody(request);
                finalizationCounts.set(runId, (finalizationCounts.get(runId) ?? 0) + 1);
                const receipt = {
                    schema_version: "agent-runtime.v1", receipt_id: `finalization-${runId}`,
                    request_id: body.request_id, request_hash: body.request_hash, run_id: runId,
                    attempt_id: attempts.get(runId), finalization_kind: "generic_citation_audit",
                    final_text: `HOST FINAL ${runId}`, final_text_hash: "b".repeat(64),
                    artifact_projection_json: {}, evidence_refs: [], tool_receipt_refs: [],
                    model_receipt_refs: [modelRefs.get(runId)], created_at: "2026-08-16T01:02:04.004000Z",
                };
                finalizations.set(runId, receipt);
                json(response, receipt);
                return;
            }
            if (request.method === "POST" && path === "/internal/agent-runtime/v1/completions/verify") {
                const body = await jsonBody(request);
                const runId = String(body.run_id);
                completionCounts.set(runId, (completionCounts.get(runId) ?? 0) + 1);
                json(response, {
                    schema_version: "agent-runtime.v1", completion_receipt_id: `completion-${runId}`,
                    verification_id: body.verification_id, request_hash: body.request_hash, run_id: runId,
                    completion_kind: "default_agent_turn_v1", qualified: true,
                    tool_receipt_refs: [], model_receipt_refs: [modelRefs.get(runId)],
                    business_refs: body.business_refs, validation_refs: body.business_refs,
                    failure_codes: [], created_at: "2026-08-16T01:02:05.004000Z",
                });
                return;
            }
            json(response, { detail: { code: "not_found" } }, 404);
        })().catch((error) => {
            json(response, { detail: { code: error instanceof Error ? error.message : String(error) } }, 500);
        });
    });
    await new Promise((resolve) => gateway.listen(0, "127.0.0.1", resolve));
    const address = gateway.address();
    if (address === null || typeof address === "string")
        throw new Error("capacity_gateway_unavailable");
    const config = {
        enabled: true, host: "127.0.0.1", port: 8091,
        serviceToken: "node-service-token-at-least-32-characters",
        pythonGatewayUrl: `http://127.0.0.1:${address.port}`, pythonServiceToken: SERVICE_TOKEN,
        pgDsn: PG_DSN, pgDsnSource: "environment", pgSchema: schema, pgPoolMax: 10,
        leaseTtlMs: 30_000, leaseHeartbeatMs: 10_000, testOnlyEffectProbeEnabled: false,
    };
    const service = new AgentRuntimeService(config);
    const sessionIds = Array.from({ length: 20 }, (_, index) => `capacity-agent-session-${index}`);
    const runIds = Array.from({ length: 20 }, (_, index) => `capacity-agent-run-${index}`);
    try {
        await service.initialize();
        await Promise.all(sessionIds.map((sessionId) => service.createSession(sessionId)));
        const prepared = await Promise.all(runIds.map((runId, index) => service.prepare({
            run_id: runId,
            session_id: sessionIds[index],
            initial_messages: [{ role: "user", content: `capacity read ${index}`, timestamp: 1_723_597_444_123 + index }],
            initial_grant_id: `capacity-grant-${index}`,
            prepare_request_id: `capacity-prepare-${index}`,
        }, "2099-08-16T02:02:03.004000Z")));
        await Promise.all(prepared.map((item) => service.start(item.run_id, item.attempt_id, item.initial_grant_id, GRANT_TOKEN, "2099-08-16T02:02:03.004000Z")));
        let terminal = false;
        for (let poll = 0; poll < 400 && !terminal; poll += 1) {
            const lookups = await Promise.all(runIds.map((runId) => service.lookupRun(runId)));
            terminal = lookups.every((lookup) => lookup.engine_state === "terminal" && lookup.terminal_outcome === "succeeded");
            if (!terminal)
                await new Promise((resolve) => setTimeout(resolve, 5));
        }
        assert.equal(terminal, true);
        const projections = await Promise.all(sessionIds.map((sessionId) => service.committedMessages(sessionId, 0, 100)));
        projections.forEach((projection, index) => {
            const encoded = JSON.stringify(projection);
            assert.match(encoded, new RegExp(`HOST FINAL ${runIds[index]}`));
            assert.equal(encoded.includes(`unsafe-${runIds[index]}`), false);
        });
        assert.equal([...finalizationCounts.values()].reduce((sum, count) => sum + count, 0), 20);
        assert.equal([...completionCounts.values()].reduce((sum, count) => sum + count, 0), 20);
        assert.equal([...modelCalls.values()].filter((count) => count === 2).length, 20);
        const localReads = await admin.query(`
      SELECT count(*) AS count FROM "${schema}".agent_registers
      WHERE namespace='fact.custom' AND register_key LIKE 'yxdp.node-tool/%'
        AND value->>'tool_name'='task_list'
    `);
        assert.equal(localReads.rows[0]?.count, "20");
        safeReadToolCalls = Number(localReads.rows[0]?.count ?? 0);
        assert.match(service.metrics(), /yxdp_agent_runtime_pg_pool_total 10/);
        assert.match(service.metrics(), /yxdp_agent_runtime_pg_pool_waiting 0/);
        const activeSessionId = "capacity-active-session";
        await service.createSession(activeSessionId);
        const activePrepared = await service.prepare({
            run_id: "capacity-active-run",
            session_id: activeSessionId,
            initial_messages: [{ role: "user", content: "hold active owner", timestamp: 1_723_597_444_999 }],
            initial_grant_id: "capacity-active-grant",
            prepare_request_id: "capacity-active-prepare",
        }, "2099-08-16T02:02:03.004000Z");
        await service.start(activePrepared.run_id, activePrepared.attempt_id, activePrepared.initial_grant_id, GRANT_TOKEN, "2099-08-16T02:02:03.004000Z");
        for (let poll = 0; poll < 400 && !activeModelStarted; poll += 1) {
            await new Promise((resolve) => setTimeout(resolve, 5));
        }
        assert.equal(activeModelStarted, true);
        assert.match(service.metrics(), /yxdp_agent_runtime_runs_active 1/);
        await assert.rejects(service.deleteSession(activeSessionId, "capacity-active-delete-busy", 1), /agent_runtime_session_delete_busy/);
        const cancelledActive = await service.cancel(activePrepared.run_id);
        assert.equal(cancelledActive.cancel_requested, true);
        let activeLookup = await service.lookupRun(activePrepared.run_id);
        for (let poll = 0; poll < 400 && activeLookup.engine_state !== "terminal"; poll += 1) {
            await new Promise((resolve) => setTimeout(resolve, 5));
            activeLookup = await service.lookupRun(activePrepared.run_id);
        }
        assert.equal(activeLookup.engine_state, "terminal", JSON.stringify(activeLookup));
        const activeProjection = await service.committedMessages(activeSessionId, 0, 1);
        await service.deleteSession(activeSessionId, "capacity-active-delete-after-cancel", Number(activeProjection.cursor_epoch));
        const lifecycleResults = await Promise.all([
            ...runIds.slice(0, 7).map((runId) => service.cancel(runId)),
            ...sessionIds.slice(7, 14).map((sessionId) => service.rebuildSessionProjections(sessionId)),
            ...sessionIds.slice(14).map((sessionId, offset) => service.deleteSession(sessionId, `capacity-delete-initial-${offset}`, Number(projections[offset + 14]?.cursor_epoch ?? 1))),
        ]);
        assert.equal(lifecycleResults.length, 20);
        lifecycleResults.slice(0, 7).forEach((result) => {
            assert.equal(result.cancel_requested, true);
        });
        lifecycleResults.slice(7, 14).forEach((result) => assert.equal(typeof result, "number"));
        lifecycleResults.slice(14).forEach((result) => {
            assert.equal(result.deleted, true);
        });
        const lifecycleTerminal = await admin.query(`
      SELECT
        (SELECT count(*) FROM "${schema}".agent_sessions) AS sessions,
        (SELECT count(*) FROM "${schema}".agent_operation_index
          WHERE COALESCE(engine_state,'') NOT IN
            ('terminal','completed','cancelled','failed','suspended','suspended_manual')) AS active
    `);
        assert.deepEqual(lifecycleTerminal.rows[0], { sessions: "14", active: "0" });
        assert.match(service.metrics(), /yxdp_agent_runtime_runs_active 0/);
        assert.match(service.metrics(), /yxdp_agent_runtime_pg_pool_waiting 0/);
        const cleanupProjections = await Promise.all(sessionIds.slice(0, 14).map((sessionId) => service.committedMessages(sessionId, 0, 1)));
        await Promise.all(sessionIds.slice(0, 14).map((sessionId, index) => service.deleteSession(sessionId, `capacity-delete-cleanup-${index}`, Number(cleanupProjections[index]?.cursor_epoch ?? 1))));
        const cleanup = await admin.query(`
      SELECT count(*) AS sessions FROM "${schema}".agent_sessions
    `);
        assert.deepEqual(cleanup.rows[0], { sessions: "0" });
        hostFinalizedReadTurns = 20;
        lifecycleOperations = { cancelled: 8, rebuilt: 7, deleted: 7 };
    }
    finally {
        await cleanupTestResources(() => service.close(), () => admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => admin.end(), () => new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error))));
    }
});
function percentile(values, ratio) {
    if (values.length === 0)
        return 0;
    const ordered = [...values].sort((left, right) => left - right);
    return ordered[Math.max(0, Math.ceil(ordered.length * ratio) - 1)] ?? 0;
}
function hashRows(rows) {
    return createHash("sha256").update(JSON.stringify(rows)).digest("hex");
}
async function productionWritesAndEvents(gateway) {
    const setup = await responseJson(await fetch(`${gateway.url}/fixture/setup`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ count: 5 }),
    }));
    const schema = String(setup.schema);
    const items = setup.items;
    assert.equal(items.length, 5);
    const config = {
        enabled: true,
        host: "127.0.0.1",
        port: 8091,
        serviceToken: "node-service-token-at-least-32-characters",
        pythonGatewayUrl: gateway.url,
        pythonServiceToken: SERVICE_TOKEN,
        pgDsn: PG_DSN,
        pgDsnSource: "environment",
        pgSchema: schema,
        pgPoolMax: 10,
        leaseTtlMs: 30_000,
        leaseHeartbeatMs: 10_000,
        testOnlyEffectProbeEnabled: false,
    };
    const service = new AgentRuntimeService(config);
    const evidencePool = new Pool({ connectionString: PG_DSN, max: 10 });
    let serviceClosed = false;
    try {
        await service.initialize();
        await Promise.all(items.map((item) => service.createSession(item.runtime_session_id)));
        const prepared = await Promise.all(items.map(async (item) => {
            const body = {
                run_id: item.runtime_run_id,
                session_id: item.runtime_session_id,
                initial_messages: [{
                        role: "user",
                        content: `capacity governed write ${item.index}`,
                        timestamp: 1_723_597_445_000 + item.index,
                    }],
                initial_grant_id: item.grant_id,
                prepare_request_id: `capacity-write-prepare-${item.index}`,
            };
            const value = await service.prepare(body, item.grant_expires_at);
            await responseJson(await fetch(`${gateway.url}/fixture/activate-run`, {
                method: "POST",
                headers: { "content-type": "application/json" },
                body: JSON.stringify({
                    run_id: item.runtime_run_id,
                    initial_messages: body.initial_messages,
                    prepare_request_id: body.prepare_request_id,
                    prepare_request_hash: value.prepare_request_hash,
                    operation_id: value.operation_id,
                    attempt_id: value.attempt_id,
                }),
            }));
            return { item, value };
        }));
        await Promise.all(prepared.map(({ item, value }) => service.start(value.run_id, value.attempt_id, item.grant_id, item.grant_token, item.grant_expires_at)));
        let terminal = false;
        let lookups = [];
        for (let poll = 0; poll < 800 && !terminal; poll += 1) {
            lookups = await Promise.all(items.map((item) => service.lookupRun(item.runtime_run_id)));
            terminal = lookups.every((lookup) => (lookup.engine_state === "terminal" && lookup.terminal_outcome === "succeeded"));
            if (!terminal)
                await new Promise((resolve) => setTimeout(resolve, 10));
        }
        if (!terminal) {
            const registers = await evidencePool.query(`
        SELECT session_id,namespace,register_key,value
        FROM "${schema}".agent_registers
        WHERE namespace IN ('op.state','lane.lastResult','fact.custom')
        ORDER BY session_id,namespace,register_key
      `);
            const python = await responseJson(await fetch(`${gateway.url}/fixture/evidence`));
            assert.fail(JSON.stringify({ python, lookups, register_count: registers.rowCount }));
        }
        const messages = await Promise.all(items.map((item) => service.committedMessages(item.runtime_session_id, 0, 100)));
        messages.forEach((projection, index) => {
            assert.match(JSON.stringify(projection), new RegExp(`Capacity governed write ${index} completed`));
        });
        for (let poll = 0; poll < 200 && !/yxdp_agent_runtime_runs_active 0/.test(service.metrics()); poll += 1) {
            await new Promise((resolve) => setTimeout(resolve, 10));
        }
        assert.match(service.metrics(), /yxdp_agent_runtime_runs_active 0/);
        assert.match(service.metrics(), /yxdp_agent_runtime_pg_pool_waiting 0/);
        await service.close();
        serviceClosed = true;
        const productionEvidence = await responseJson(await fetch(`${gateway.url}/fixture/evidence`));
        assert.deepEqual(Object.fromEntries([
            "invocations", "jobs", "receipts", "effects", "completions", "finalizations",
        ].map((key) => [key, Number(productionEvidence[key])])), { invocations: 5, jobs: 5, receipts: 5, effects: 5, completions: 5, finalizations: 5 }, JSON.stringify(productionEvidence));
        assert.equal(Number(productionEvidence.pending_jobs), 0);
        assert.equal(Number(productionEvidence.active_hosts), 0);
        assert.equal(productionEvidence.crash_response_dropped, true);
        assert.equal(Number(productionEvidence.crash_effect_after_commit), 1);
        assert.equal(Number(productionEvidence.crash_effect_at_reconcile), 1);
        assert.equal(Number(productionEvidence.crash_reconcile_effect_delta), 0);
        assert.equal(Number(productionEvidence.crash_probe_effect), 1);
        const perEffect = productionEvidence.per_effect;
        assert.equal(perEffect.length, 5);
        assert.equal(perEffect.every((item) => Number(item.effect_count) === 1), true);
        const projectionRepository = new PostgresSessionRepository({
            pool: evidencePool,
            schema,
            projections: [new YxdpRunProjection()],
        });
        await projectionRepository.migrate();
        const metadata = (await projectionRepository.list()).find((item) => item.id === items[0]?.runtime_session_id);
        assert.ok(metadata);
        const projectionSession = await projectionRepository.open(metadata);
        const eventSessionId = items[0].runtime_session_id;
        const createdAt = "2026-08-16T06:00:00.000000Z";
        const eventWrites = [];
        for (let index = 0; index < 5_000; index += 1) {
            const runId = `capacity-event-run-${index}`;
            const operationId = `capacity-event-operation-${index}`;
            const attemptId = `capacity-event-attempt-${index}`;
            eventWrites.push({
                kind: "entry",
                entry: {
                    id: `capacity-event-binding-${index}`,
                    parentId: null,
                    type: "custom",
                    customType: "yxdp.run-binding.v1",
                    data: {
                        schema_version: "agent-runtime.v1",
                        custom_type: "yxdp.run-binding.v1",
                        run_id: runId,
                        session_id: eventSessionId,
                        operation_id: operationId,
                        attempt_id: attemptId,
                        prepare_request_id: `capacity-event-prepare-${index}`,
                        prepare_request_hash: createHash("sha256").update(`capacity-event-${index}`).digest("hex"),
                        initial_grant_id: `capacity-event-grant-${index}`,
                        created_at: createdAt,
                    },
                },
            });
            eventWrites.push({
                kind: "entry",
                entry: {
                    id: `capacity-event-terminal-${index}`,
                    parentId: null,
                    type: "custom",
                    customType: "yxdp.run-terminal.v1",
                    data: {
                        schema_version: "agent-runtime.v1",
                        custom_type: "yxdp.run-terminal.v1",
                        run_id: runId,
                        operation_id: operationId,
                        attempt_id: attemptId,
                        terminal_outcome: "succeeded",
                        lane_last_result: {
                            operationId,
                            kind: "run",
                            leafId: null,
                            outcome: "completed",
                            runCompletion: "terminated_tools",
                        },
                        qualifying_completion_receipt_ref: `capacity-event-completion-${index}`,
                        cancelled_with_committed_effect: false,
                        committed_tool_receipt_refs: [],
                        business_refs: [],
                        terminal_at: createdAt,
                    },
                },
            });
        }
        await projectionSession.mutate("main", (mutator) => mutator.commit({ writes: eventWrites }));
        await projectionSession.close();
        await projectionRepository.close();
        const incrementalProjections = await evidencePool.query(`
      SELECT operation_id,run_id,lane,attempt_id,prepare_request_id,
             prepare_request_hash,initial_grant_id,engine_state,terminal_outcome,
             snapshot,updated_seq
      FROM "${schema}".agent_operation_index
      WHERE session_id=$1 AND run_id LIKE 'capacity-event-run-%'
      ORDER BY operation_id
    `, [eventSessionId]);
        assert.equal(incrementalProjections.rowCount, 5_000);
        const incrementalProjectionHash = hashRows(incrementalProjections.rows);
        const rebuildService = new AgentRuntimeService(config);
        await rebuildService.initialize();
        const pageDurations = [];
        const incrementalEvents = [];
        const syntheticRunIds = Array.from({ length: 5_000 }, (_, index) => `capacity-event-run-${index}`);
        for (let offset = 0; offset < syntheticRunIds.length; offset += 50) {
            const pages = await Promise.all(syntheticRunIds.slice(offset, offset + 50).map(async (runId) => {
                const pageStarted = performance.now();
                const page = await rebuildService.events(runId, 0);
                pageDurations.push(performance.now() - pageStarted);
                return page.events;
            }));
            incrementalEvents.push(...pages.flat());
        }
        assert.equal(incrementalEvents.length, 10_000);
        assert.equal(incrementalEvents.every((event) => (event.event_type === "run.accepted" || event.event_type === "run.completed")), true);
        assert.ok(percentile(pageDurations, 0.95) <= 1_000);
        const rebuildStarted = performance.now();
        const rebuiltEpoch = await rebuildService.rebuildSessionProjections(eventSessionId);
        const rebuildMs = performance.now() - rebuildStarted;
        assert.equal(rebuiltEpoch, 2);
        assert.ok(rebuildMs <= 30_000);
        const rebuiltRows = await evidencePool.query(`
      SELECT seq,event_id,event_type,payload
      FROM "${schema}".agent_events
      WHERE session_id=$1 AND payload->>'run_id' LIKE 'capacity-event-run-%'
      ORDER BY seq
    `, [eventSessionId]);
        assert.equal(rebuiltRows.rowCount, 10_000);
        const rebuiltProjections = await evidencePool.query(`
      SELECT operation_id,run_id,lane,attempt_id,prepare_request_id,
             prepare_request_hash,initial_grant_id,engine_state,terminal_outcome,
             snapshot,updated_seq
      FROM "${schema}".agent_operation_index
      WHERE session_id=$1 AND run_id LIKE 'capacity-event-run-%'
      ORDER BY operation_id
    `, [eventSessionId]);
        assert.equal(rebuiltProjections.rowCount, 5_000);
        const projectionHashEqual = hashRows(rebuiltProjections.rows) === incrementalProjectionHash;
        assert.equal(projectionHashEqual, true);
        for (const item of items) {
            const cursor = await evidencePool.query(`SELECT cursor_epoch FROM "${schema}".agent_sessions WHERE session_id=$1`, [item.runtime_session_id]);
            await rebuildService.deleteSession(item.runtime_session_id, `capacity-production-delete-${item.index}`, Number(cursor.rows[0]?.cursor_epoch ?? 1));
        }
        assert.match(rebuildService.metrics(), /yxdp_agent_runtime_runs_active 0/);
        assert.match(rebuildService.metrics(), /yxdp_agent_runtime_pg_pool_waiting 0/);
        await rebuildService.close();
        const cleanupState = await evidencePool.query(`
      SELECT
        (SELECT count(*) FROM "${schema}".agent_sessions) AS sessions,
        (SELECT count(*) FROM "${schema}".agent_operation_index
          WHERE COALESCE(engine_state,'') NOT IN
            ('terminal','completed','cancelled','failed','suspended','suspended_manual')) AS nonterminal_operations,
        (SELECT count(*) FROM "${schema}".agent_registers
          WHERE namespace='pending.entry') AS pending_registers,
        (SELECT count(*) FROM "${schema}".agent_writer_leases) AS writer_leases
    `);
        assert.deepEqual(cleanupState.rows[0], {
            sessions: "0",
            nonterminal_operations: "0",
            pending_registers: "0",
            writer_leases: "0",
        });
        return {
            governedWrites: 5,
            governedWriteReceipts: Number(productionEvidence.receipts),
            durableEvents: incrementalEvents.length,
            projectionHashEqual,
            pageDurations,
            rebuildMs,
            poolTotal: evidencePool.totalCount,
            poolWaiting: evidencePool.waitingCount,
            crashEffectAfterCommit: Number(productionEvidence.crash_effect_after_commit),
            crashEffectAtReconcile: Number(productionEvidence.crash_effect_at_reconcile),
            crashReconcileEffectDelta: Number(productionEvidence.crash_reconcile_effect_delta),
            pythonPendingJobs: Number(productionEvidence.pending_jobs),
            pythonActiveHosts: Number(productionEvidence.active_hosts),
            cleanup: {
                sessions: Number(cleanupState.rows[0]?.sessions),
                nonterminalOperations: Number(cleanupState.rows[0]?.nonterminal_operations),
                pendingRegisters: Number(cleanupState.rows[0]?.pending_registers),
                writerLeases: Number(cleanupState.rows[0]?.writer_leases),
            },
        };
    }
    finally {
        if (!serviceClosed)
            await service.close().catch(() => undefined);
        await evidencePool.end();
    }
}
test("Phase 6 isolated capacity gate stays bounded and leaves no durable owner active", async (context) => {
    const started = performance.now();
    const loadSchema = capacitySchema("PHASE6_CAPACITY_LOAD_SCHEMA", "agent_phase6_capacity_load");
    const database = await createPostgresTestDatabase({ poolMax: 10, schema: loadSchema });
    context.after(() => database.cleanup());
    const timeoutFixtureHoldMs = Number(process.env.PHASE6_CAPACITY_TIMEOUT_FIXTURE_HOLD_MS ?? "0");
    if (timeoutFixtureHoldMs > 0) {
        process.stdout.write(`PHASE6_CAPACITY_LOAD_SCHEMA_READY=${loadSchema}\n`);
        await new Promise((resolveHold) => setTimeout(resolveHold, timeoutFixtureHoldMs));
    }
    const pythonGateway = await capacityPythonGateway();
    context.after(() => pythonGateway.close());
    const sessionIds = Array.from({ length: 20 }, (_, index) => `capacity-read-${index}`);
    const waitingSamples = [];
    const loopLagSamples = [];
    const rssByWave = [];
    let expectedTick = performance.now() + 10;
    let waitingStartedAt;
    const sampler = setInterval(() => {
        const now = performance.now();
        loopLagSamples.push(Math.max(0, now - expectedTick));
        expectedTick = now + 10;
        if (database.pool.waitingCount > 0 && waitingStartedAt === undefined) {
            waitingStartedAt = now;
        }
        else if (database.pool.waitingCount === 0 && waitingStartedAt !== undefined) {
            waitingSamples.push(now - waitingStartedAt);
            waitingStartedAt = undefined;
        }
    }, 10);
    sampler.unref();
    try {
        assert.equal(hostFinalizedReadTurns, 20);
        assert.equal(safeReadToolCalls, 20);
        const sessions = await Promise.all(sessionIds.map((id) => database.repository.create({ id })));
        for (let wave = 1; wave <= 3; wave += 1) {
            await Promise.all(sessions.map(async (session, index) => {
                await session.setCustomFact("capacity.read", { index, wave });
                assert.deepEqual(await session.getCustomFact("capacity.read"), { index, wave });
            }));
            rssByWave.push(process.memoryUsage().rss);
        }
        assert.equal(sessions.length, 20);
        assert.ok(database.pool.totalCount <= 10);
        const production = await productionWritesAndEvents(pythonGateway);
        assert.equal(production.governedWrites, 5);
        assert.equal(production.durableEvents, 10_000);
        assert.equal(production.crashReconcileEffectDelta, 0);
        assert.ok(production.poolTotal <= 10);
        assert.equal(production.poolWaiting, 0);
        await Promise.all(sessions.map((session) => session.close()));
        const metadata = await database.repository.list();
        await Promise.all(metadata.map((item) => database.repository.deleteIdempotent(item.id, `capacity-delete-${randomUUID()}`, 1)));
        const terminal = await database.pool.query(`
      SELECT
        (SELECT count(*) FROM "${database.schema}".agent_sessions) AS sessions,
        (SELECT count(*) FROM "${database.schema}".agent_operation_index
          WHERE COALESCE(engine_state,'') NOT IN
            ('terminal','completed','cancelled','failed','suspended','suspended_manual')) AS nonterminal_operations,
        (SELECT count(*) FROM "${database.schema}".agent_registers
          WHERE namespace='pending.entry') AS pending_registers,
        (SELECT count(*) FROM "${database.schema}".agent_writer_leases) AS writer_leases
    `);
        assert.deepEqual(terminal.rows[0], {
            sessions: "0",
            nonterminal_operations: "0",
            pending_registers: "0",
            writer_leases: "0",
        });
        assert.equal(database.pool.waitingCount, 0);
        if (waitingStartedAt !== undefined) {
            waitingSamples.push(performance.now() - waitingStartedAt);
            waitingStartedAt = undefined;
        }
        if (waitingSamples.length === 0)
            waitingSamples.push(0);
        assert.ok(percentile(loopLagSamples, 0.95) <= 200);
        const rssGrowth = (rssByWave.at(-1) ?? 0) - (rssByWave[0] ?? 0);
        assert.ok(rssGrowth <= Math.max(64 * 1024 * 1024, (rssByWave[0] ?? 0) * 0.10));
        assert.ok(performance.now() - started <= 120_000);
        const result = {
            read_turns: 20,
            safe_read_tool_calls: safeReadToolCalls,
            lifecycle_operations: lifecycleOperations,
            governed_writes: 5,
            governed_write_receipts: production.governedWriteReceipts,
            governed_write_crash_effect_after_commit: production.crashEffectAfterCommit,
            governed_write_crash_effect_at_reconcile: production.crashEffectAtReconcile,
            governed_write_crash_reconcile_effect_delta: production.crashReconcileEffectDelta,
            python_pending_jobs: production.pythonPendingJobs,
            python_active_hosts: production.pythonActiveHosts,
            node_cleanup: {
                sessions: Number(terminal.rows[0]?.sessions),
                nonterminal_operations: Number(terminal.rows[0]?.nonterminal_operations),
                pending_registers: Number(terminal.rows[0]?.pending_registers),
                writer_leases: Number(terminal.rows[0]?.writer_leases),
            },
            production_node_cleanup: {
                sessions: production.cleanup.sessions,
                nonterminal_operations: production.cleanup.nonterminalOperations,
                pending_registers: production.cleanup.pendingRegisters,
                writer_leases: production.cleanup.writerLeases,
            },
            durable_events: production.durableEvents,
            incremental_rebuild_projection_hash_equal: production.projectionHashEqual,
            pool_total_max: Math.max(database.pool.totalCount, production.poolTotal),
            pool_waiting_p95_ms: percentile(waitingSamples, 0.95),
            pool_waiting_end: database.pool.waitingCount,
            cursor_page_p95_ms: percentile(production.pageDurations, 0.95),
            rebuild_ms: production.rebuildMs,
            event_loop_lag_p95_ms: percentile(loopLagSamples, 0.95),
            rss_wave_growth_bytes: rssGrowth,
            elapsed_ms: performance.now() - started,
            cleanup_verified: true,
        };
        process.stdout.write(`PHASE6_CAPACITY_RESULT=${JSON.stringify(result)}\n`);
    }
    finally {
        clearInterval(sampler);
    }
});
//# sourceMappingURL=agent-runtime-phase6-capacity.test.js.map