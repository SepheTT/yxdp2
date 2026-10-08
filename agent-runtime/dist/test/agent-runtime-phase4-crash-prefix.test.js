import { cleanupTestResources, getPostgresTestDsn } from "./postgres-test-utils.js";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { Pool } from "pg";
const PG_DSN = getPostgresTestDsn();
const serviceToken = "python-service-token-at-least-32-characters";
const grantToken = "B".repeat(43);
const workerPath = fileURLToPath(new URL("./fixtures/phase4-crash-worker.js", import.meta.url));
function isoWithMicroseconds(value) {
    return new Date(value).toISOString().replace(/(\.\d{3})Z$/, "$1000Z");
}
class Signal {
    promise;
    resolveValue;
    constructor() {
        this.promise = new Promise((resolve) => {
            this.resolveValue = resolve;
        });
    }
    resolve(value) {
        this.resolveValue?.(value);
        this.resolveValue = undefined;
    }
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
function timeout(promise, label, ms = 8_000) {
    return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error(`phase4_timeout:${label}`)), ms);
        void promise.then((value) => {
            clearTimeout(timer);
            resolve(value);
        }, (error) => {
            clearTimeout(timer);
            reject(error);
        });
    });
}
const schemaWorkers = new Map();
async function stopSchemaWorkers(schema) {
    const workers = schemaWorkers.get(schema) ?? [];
    await cleanupTestResources(...workers.map((worker) => async () => {
        if (worker.child.exitCode === null && worker.child.signalCode === null)
            worker.child.kill("SIGKILL");
        await worker.exit;
    }));
    schemaWorkers.delete(schema);
}
function launch(mode, environment) {
    const child = spawn(process.execPath, [workerPath], {
        env: { ...process.env, ...environment, PHASE4_WORKER_MODE: mode, NODE_ENV: "test" },
        stdio: ["ignore", "pipe", "pipe", "ipc"],
    });
    const values = [];
    const waiters = [];
    let buffer = "";
    let stderr = "";
    child.stdout?.setEncoding("utf8");
    child.stdout?.on("data", (chunk) => {
        buffer += chunk;
        while (buffer.includes("\n")) {
            const boundary = buffer.indexOf("\n");
            const line = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 1);
            if (line.length === 0)
                continue;
            const value = JSON.parse(line);
            const index = waiters.findIndex((waiter) => waiter.predicate(value));
            if (index < 0)
                values.push(value);
            else
                waiters.splice(index, 1)[0]?.resolve(value);
        }
    });
    child.stderr?.setEncoding("utf8");
    child.stderr?.on("data", (chunk) => {
        stderr += chunk;
    });
    const exit = new Promise((resolve) => {
        child.once("exit", (code, signal) => resolve({ code, signal, stderr }));
    });
    const handle = {
        child,
        next(predicate, label) {
            const found = values.findIndex(predicate);
            if (found >= 0)
                return Promise.resolve(values.splice(found, 1)[0]);
            return timeout(new Promise((resolve) => waiters.push({ predicate, resolve })), label);
        },
        exit,
    };
    const schema = environment.PHASE4_PG_SCHEMA;
    const workers = schemaWorkers.get(schema) ?? [];
    workers.push(handle);
    schemaWorkers.set(schema, workers);
    return handle;
}
async function gatewayFixture(scenario, probeId) {
    let recovery = false;
    let effectCount = 0;
    let modelRequests = 0;
    let invocationRequests = 0;
    const invocations = new Map();
    const completions = new Map();
    const readinessPaths = [];
    const modelReceived = new Signal();
    const invocationReceived = new Signal();
    const businessCommitted = new Signal();
    const toolResponseSent = new Signal();
    const completionRequested = new Signal();
    const completionGenerated = new Signal();
    const finalizerLookup = new Signal();
    const toolReceipt = (invocation) => ({
        schema_version: "agent-runtime.v1",
        receipt_id: `tool_receipt_${String(invocation.invocation_id).replaceAll("-", "")}`,
        invocation_id: invocation.invocation_id,
        tool_name: invocation.tool_name,
        args_hash: invocation.args_hash,
        status: "succeeded",
        replay_policy: "safe",
        effect_committed: true,
        termination_eligible: true,
        result: { probe_id: probeId, effect_count: 1 },
        error_code: null,
        error_message_safe: null,
        business_refs: [`effect_probe:${probeId}`],
        evidence_refs: [],
        artifact_refs: [],
        created_at: "2026-08-15T03:02:04.004000Z",
    });
    const commit = (invocation) => {
        const id = String(invocation.invocation_id);
        if (!invocations.has(id))
            effectCount += 1;
        invocations.set(id, invocation);
    };
    const completionReceipt = (request) => {
        const verificationId = String(request.verification_id);
        const existing = completions.get(verificationId);
        if (existing !== undefined)
            return existing;
        const value = {
            schema_version: "agent-runtime.v1",
            completion_receipt_id: `completion_receipt_${verificationId.replaceAll(/[^a-zA-Z0-9]/g, "")}`,
            verification_id: verificationId,
            request_hash: request.request_hash,
            run_id: request.run_id,
            completion_kind: "effect_probe_v1",
            qualified: true,
            tool_receipt_refs: request.tool_receipt_refs,
            model_receipt_refs: [],
            business_refs: [`effect_probe:${probeId}`],
            validation_refs: [`effect_probe:${probeId}`],
            failure_codes: [],
            created_at: "2026-08-15T03:02:05.004000Z",
        };
        completions.set(verificationId, value);
        return value;
    };
    const server = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${serviceToken}`);
            if (request.method === "GET" &&
                (request.url === "/internal/agent-runtime/v1/recovery-ready" ||
                    request.url?.startsWith("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=effect_probe_v1") ||
                    request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=effect_probe_v1"))) {
                readinessPaths.push(request.url ?? "");
                if (recovery && scenario === "12" && request.url?.startsWith("/internal/agent-runtime/v1/ready?")) {
                    json(response, { ready: false, blockers: ["agent_runtime_exact_route_not_ready"] }, 503);
                    return;
                }
                json(response, { ready: true });
                return;
            }
            if (request.method === "GET" && request.url?.includes("/execution-profile")) {
                const sessionId = decodeURIComponent(request.url.split("/").at(-2) ?? "");
                json(response, {
                    session_id: sessionId,
                    runtime_profile: "effect_probe_v1",
                    binding_state: "active",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
                const body = await jsonBody(request);
                modelRequests += 1;
                modelReceived.resolve();
                if (!recovery && (scenario === "3" || scenario === "10A"))
                    return;
                const logicalCallId = String(body.logical_call_id);
                const events = [
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_start",
                        logical_call_id: logicalCallId, id: "effect-probe-call", name: "effect_probe.increment",
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_done",
                        logical_call_id: logicalCallId, id: "effect-probe-call", name: "effect_probe.increment",
                        args: { probe_id: probeId },
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.terminal", logical_call_id: logicalCallId,
                        stop_reason: "toolUse", error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                            audit_call_id: `audit-${logicalCallId}`, request_hash: "a".repeat(64),
                            provider_id: "provider-qualified", model_id: "model-qualified", model_name: "qualified-model",
                            config_version: 8, task_name: "general_capability_authoring_v1",
                            route_binding_id: "route-phase4", route_binding_epoch: 1, retry_index: 0, status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4, created_at: "2026-08-15T03:02:03.004000Z",
                        },
                    },
                ];
                response.writeHead(200, { "content-type": "text/event-stream" });
                response.end(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/tools/invoke") {
                const invocation = await jsonBody(request);
                invocationRequests += 1;
                invocationReceived.resolve();
                if (!recovery && scenario === "5")
                    return;
                commit(invocation);
                businessCommitted.resolve();
                if (!recovery && ["6", "10B", "12"].includes(scenario))
                    return;
                json(response, toolReceipt(invocation));
                toolResponseSent.resolve();
                return;
            }
            if (request.method === "GET" && request.url?.startsWith("/internal/agent-runtime/v1/tool-invocations/")) {
                const id = decodeURIComponent(request.url.split("/").at(-2) ?? "");
                const invocation = invocations.get(id);
                if (invocation === undefined)
                    return json(response, { detail: { code: "not_found" } }, 404);
                if (!recovery && scenario === "9B") {
                    finalizerLookup.resolve();
                    return;
                }
                json(response, toolReceipt(invocation));
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/completions/verify") {
                const body = await jsonBody(request);
                completionRequested.resolve();
                if (!recovery && scenario === "8")
                    return;
                const receipt = completionReceipt(body);
                completionGenerated.resolve();
                if (!recovery && scenario === "9A")
                    return;
                json(response, receipt);
                return;
            }
            json(response, { error: "not_found" }, 404);
        })().catch((error) => json(response, { error: error instanceof Error ? error.message : String(error) }, 500));
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const address = server.address();
    if (address === null || typeof address === "string")
        throw new Error("phase4_gateway_address_unavailable");
    return {
        url: `http://127.0.0.1:${address.port}`,
        setRecovery() { recovery = true; },
        close: () => new Promise((resolve, reject) => server.close((error) => error === undefined ? resolve() : reject(error))),
        modelReceived,
        invocationReceived,
        businessCommitted,
        toolResponseSent,
        completionRequested,
        completionGenerated,
        finalizerLookup,
        evidence: () => ({
            effectCount,
            modelRequests,
            invocationRequests,
            invocationIds: [...invocations.keys()],
            completionIds: [...completions.keys()],
            readinessPaths: [...readinessPaths],
        }),
    };
}
async function killAndExpire(child, pool, schema) {
    assert.equal(child.child.kill("SIGKILL"), true);
    const exited = await timeout(child.exit, "sigkill");
    assert.equal(exited.signal, "SIGKILL", exited.stderr);
    await pool.query(`UPDATE "${schema}".agent_writer_leases SET expires_at = clock_timestamp() - interval '1 second'`);
}
async function cancellationSnapshot(pool, schema, lookup, evidence) {
    const database = await pool.query(`
    SELECT
      (SELECT payload->'data' FROM "${schema}".agent_entries
        WHERE custom_type = 'yxdp.run-terminal.v1' ORDER BY seq DESC LIMIT 1) AS terminal
  `);
    const terminal = database.rows[0]?.terminal;
    return {
        terminalOutcome: String(lookup.terminal_outcome),
        cancelledWithCommittedEffect: terminal.cancelled_with_committed_effect === true,
        committedReceiptCount: Array.isArray(terminal.committed_tool_receipt_refs)
            ? terminal.committed_tool_receipt_refs.length
            : -1,
        businessRefCount: Array.isArray(terminal.business_refs) ? terminal.business_refs.length : -1,
        effectCount: evidence.effectCount,
        invocationRequests: evidence.invocationRequests,
    };
}
async function uninterruptedCancellationOracle(pool, scenario) {
    const probeId = randomUUID();
    const suffix = randomUUID().replaceAll("-", "");
    const schema = `agent_phase4_cancel_oracle_${suffix}`;
    const sessionId = `session-oracle-${suffix}`;
    const runId = `run-oracle-${suffix}`;
    const grantId = `grant-oracle-${suffix}`;
    const gateway = await gatewayFixture(scenario, probeId);
    const environment = {
        PHASE4_SESSION_ID: sessionId,
        PHASE4_RUN_ID: runId,
        PHASE4_GRANT_ID: grantId,
        PHASE4_GRANT_TOKEN: grantToken,
        PHASE4_GRANT_EXPIRES_AT: isoWithMicroseconds(Date.now() + 24 * 60 * 60 * 1_000),
        PHASE4_GATEWAY_URL: gateway.url,
        PHASE4_PYTHON_SERVICE_TOKEN: serviceToken,
        AGENT_RUNTIME_TEST_PG_DSN: PG_DSN,
        PHASE4_PG_SCHEMA: schema,
        PHASE4_PROBE_ID: probeId,
        PHASE4_SCENARIO: scenario,
    };
    let child;
    try {
        const seed = launch("seed", environment);
        const preparedLine = await seed.next((value) => value.event === "prepared", `oracle-seed-${scenario}`);
        const seeded = await timeout(seed.exit, `oracle-seed-exit-${scenario}`);
        assert.equal(seeded.code, 0, seeded.stderr);
        child = launch("cancel", {
            ...environment,
            PHASE4_PREPARED: JSON.stringify(preparedLine.prepared),
        });
        await child.next((value) => value.event === "cancel_started", `oracle-start-${scenario}`);
        if (scenario === "10A")
            await timeout(gateway.modelReceived.promise, "oracle-model-10A");
        else
            await timeout(gateway.businessCommitted.promise, "oracle-business-10B");
        child.child.send?.("abort");
        await child.next((value) => value.event === "cancel_committed_before_signal", `oracle-cancel-boundary-${scenario}`);
        child.child.send?.("release_abort_boundary");
        const result = await child.next((value) => value.event === "cancel_result", `oracle-result-${scenario}`);
        const exited = await timeout(child.exit, `oracle-exit-${scenario}`);
        assert.equal(exited.code, 0, exited.stderr);
        const lookup = result.lookup;
        assert.equal(lookup.engine_state, "terminal", JSON.stringify(lookup));
        return cancellationSnapshot(pool, schema, lookup, gateway.evidence());
    }
    finally {
        if (child?.child.exitCode === null && child.child.signalCode === null)
            child.child.kill("SIGKILL");
        await cleanupTestResources(() => stopSchemaWorkers(schema), () => pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => gateway.close());
    }
}
test("Phase 4 hard-crash prefixes preserve one effect and receipt-qualified terminal semantics", async (context) => {
    const selected = process.env.PHASE4_CRASH_SCENARIO;
    const scenarios = selected === undefined
        ? ["2", "3", "4", "5", "6", "7", "8", "9A", "9B", "10A", "10B", "11", "12"]
        : [selected];
    const pool = new Pool({ connectionString: PG_DSN, max: 2 });
    try {
        for (const scenario of scenarios) {
            await context.test(`position ${scenario}`, async () => {
                const probeId = randomUUID();
                const suffix = randomUUID().replaceAll("-", "");
                const schema = `agent_phase4_crash_${suffix}`;
                const sessionId = `session-${suffix}`;
                const runId = `run-${suffix}`;
                const grantId = `grant-${suffix}`;
                const cancelOracle = scenario === "10A" || scenario === "10B"
                    ? await uninterruptedCancellationOracle(pool, scenario)
                    : undefined;
                const gateway = await gatewayFixture(scenario, probeId);
                const grantExpiresAt = isoWithMicroseconds(Date.now() + (scenario === "12" ? -60_000 : 24 * 60 * 60 * 1_000));
                if (scenario === "12")
                    assert.ok(Date.parse(grantExpiresAt) < Date.now());
                const baseEnvironment = {
                    PHASE4_SESSION_ID: sessionId,
                    PHASE4_RUN_ID: runId,
                    PHASE4_GRANT_ID: grantId,
                    PHASE4_GRANT_TOKEN: grantToken,
                    PHASE4_GRANT_EXPIRES_AT: grantExpiresAt,
                    PHASE4_GATEWAY_URL: gateway.url,
                    PHASE4_PYTHON_SERVICE_TOKEN: serviceToken,
                    AGENT_RUNTIME_TEST_PG_DSN: PG_DSN,
                    PHASE4_PG_SCHEMA: schema,
                    PHASE4_PROBE_ID: probeId,
                    PHASE4_SCENARIO: scenario,
                };
                try {
                    const seed = launch("seed", baseEnvironment);
                    const preparedLine = await seed.next((value) => value.event === "prepared", `seed-${scenario}`);
                    const prepared = preparedLine.prepared;
                    const seeded = await timeout(seed.exit, `seed-exit-${scenario}`);
                    assert.equal(seeded.code, 0, seeded.stderr);
                    const environment = { ...baseEnvironment, PHASE4_PREPARED: JSON.stringify(prepared) };
                    const mode = scenario === "2" || scenario === "11"
                        ? "activate"
                        : scenario === "4"
                            ? "position4"
                            : scenario === "9B"
                                ? "service"
                                : scenario === "10A" || scenario === "10B"
                                    ? "cancel"
                                    : "step";
                    const crashing = launch(mode, environment);
                    if (scenario === "2" || scenario === "11") {
                        await crashing.next((value) => value.event === "activated", "position2");
                    }
                    else if (scenario === "3" || scenario === "10A") {
                        await timeout(gateway.modelReceived.promise, `model-${scenario}`);
                    }
                    else if (scenario === "4") {
                        await crashing.next((value) => value.event === "position4", "position4");
                    }
                    else if (scenario === "5") {
                        await timeout(gateway.invocationReceived.promise, "position5");
                    }
                    else if (["6", "10B", "12"].includes(scenario)) {
                        await timeout(gateway.businessCommitted.promise, `business-${scenario}`);
                    }
                    else if (scenario === "7") {
                        await crashing.next((value) => value.event === "receipt_parsed_before_persist", "position7-receipt-parsed");
                    }
                    else if (scenario === "8") {
                        await timeout(gateway.completionRequested.promise, "position8");
                        const facts = await pool.query(`
              SELECT
                (SELECT count(*) FROM "${schema}".agent_registers
                  WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.tool-receipt/%') AS tool_receipt_facts,
                (SELECT count(*) FROM "${schema}".agent_registers
                  WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.completion/%') AS completion_facts
            `);
                        assert.deepEqual(facts.rows[0], { tool_receipt_facts: "1", completion_facts: "0" });
                    }
                    else if (scenario === "9A") {
                        await timeout(gateway.completionGenerated.promise, "position9A");
                        const facts = await pool.query(`
              SELECT
                (SELECT count(*) FROM "${schema}".agent_registers
                  WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.tool-receipt/%') AS tool_receipt_facts,
                (SELECT count(*) FROM "${schema}".agent_registers
                  WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.completion/%') AS completion_facts,
                (SELECT count(*) FROM "${schema}".agent_registers
                  WHERE namespace = 'op.state' AND value::text LIKE '%effect_pending%') AS tool_pending
            `);
                        assert.deepEqual(facts.rows[0], { tool_receipt_facts: "1", completion_facts: "0", tool_pending: "1" });
                    }
                    else if (scenario === "9B") {
                        await timeout(gateway.finalizerLookup.promise, "position9B");
                        const gap = await pool.query(`
              SELECT
                (SELECT count(*) FROM "${schema}".agent_registers WHERE namespace = 'lane.lastResult') AS last_result,
                (SELECT count(*) FROM "${schema}".agent_registers WHERE namespace = 'op.state') AS op_state,
                (SELECT count(*) FROM "${schema}".agent_entries WHERE custom_type = 'yxdp.run-terminal.v1') AS terminal_entries,
                (SELECT count(*) FROM "${schema}".agent_operation_index
                  WHERE run_id = $1 AND engine_state = 'terminal') AS public_terminal
            `, [runId]);
                        assert.deepEqual(gap.rows[0], {
                            last_result: "1",
                            op_state: "0",
                            terminal_entries: "0",
                            public_terminal: "0",
                        });
                    }
                    if (scenario === "10A" || scenario === "10B") {
                        crashing.child.send?.("abort");
                        await crashing.next((value) => value.event === "cancel_committed_before_signal", `cancel-boundary-${scenario}`);
                    }
                    if (scenario === "11") {
                        assert.equal(crashing.child.kill("SIGSTOP"), true);
                        await pool.query(`UPDATE "${schema}".agent_writer_leases SET expires_at = clock_timestamp() - interval '1 second'`);
                    }
                    else {
                        await killAndExpire(crashing, pool, schema);
                    }
                    gateway.setRecovery();
                    const recovering = launch("resume", {
                        ...environment,
                        PHASE4_GRANT_TOKEN: scenario === "12" ? "" : grantToken,
                    });
                    const resultLine = await recovering.next((value) => value.event === "resume_result", `resume-${scenario}`);
                    const recovered = await timeout(recovering.exit, `resume-exit-${scenario}`);
                    assert.equal(recovered.code, 0, recovered.stderr);
                    const lookup = resultLine.lookup;
                    const expectedOutcome = scenario === "3"
                        ? "failed"
                        : scenario === "10A" || scenario === "10B"
                            ? "cancelled"
                            : "succeeded";
                    assert.equal(lookup.engine_state, "terminal", JSON.stringify(lookup));
                    assert.equal(lookup.terminal_outcome, expectedOutcome, JSON.stringify(lookup));
                    if (scenario === "11") {
                        assert.equal(crashing.child.kill("SIGCONT"), true);
                        crashing.child.send?.("drive");
                        const rejected = await crashing.next((value) => value.event === "old_owner_rejected", "position11-stale-owner");
                        assert.match(String(rejected.error), /lease|fence|closed|fault/i);
                        assert.equal(crashing.child.kill("SIGKILL"), true);
                        const oldExit = await timeout(crashing.exit, "position11-old-exit");
                        assert.equal(oldExit.signal, "SIGKILL", oldExit.stderr);
                    }
                    const evidence = gateway.evidence();
                    assert.equal(evidence.effectCount, scenario === "3" || scenario === "10A" ? 0 : 1, JSON.stringify(evidence));
                    assert.ok(evidence.invocationIds.length <= 1, JSON.stringify(evidence));
                    if (scenario === "3")
                        assert.equal(evidence.modelRequests, 1, JSON.stringify(evidence));
                    if (scenario === "10B" || scenario === "12") {
                        assert.equal(evidence.invocationRequests, 1, JSON.stringify(evidence));
                    }
                    if (scenario === "12") {
                        assert.ok(evidence.readinessPaths.includes("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=effect_probe_v1"), JSON.stringify(evidence));
                    }
                    const database = await pool.query(`
            SELECT
              (SELECT count(*) FROM "${schema}".agent_entries WHERE custom_type = 'yxdp.run-terminal.v1') AS terminal_entries,
              ((SELECT count(*) FROM "${schema}".agent_entries WHERE payload::text LIKE '%${grantToken}%')
                + (SELECT count(*) FROM "${schema}".agent_registers WHERE value::text LIKE '%${grantToken}%')) AS leaked_tokens,
              (SELECT count(*) FROM "${schema}".agent_entries
                WHERE payload::text LIKE '%Tool call was cancelled before a durable result was available%') AS synthetic_cancel_results,
              (SELECT payload->'data' FROM "${schema}".agent_entries
                WHERE custom_type = 'yxdp.run-terminal.v1' ORDER BY seq DESC LIMIT 1) AS terminal
          `);
                    assert.equal(database.rows[0]?.terminal_entries, "1");
                    assert.equal(database.rows[0]?.leaked_tokens, "0");
                    const terminal = database.rows[0]?.terminal;
                    if (scenario === "10B") {
                        assert.equal(database.rows[0]?.synthetic_cancel_results, "1");
                        assert.equal(terminal.cancelled_with_committed_effect, true);
                        assert.deepEqual(terminal.committed_tool_receipt_refs, [
                            `tool_receipt_${evidence.invocationIds[0]?.replaceAll("-", "")}`,
                        ]);
                        assert.deepEqual(terminal.business_refs, [`effect_probe:${probeId}`]);
                    }
                    if (scenario === "10A") {
                        assert.equal(terminal.cancelled_with_committed_effect, false);
                        assert.deepEqual(terminal.committed_tool_receipt_refs, []);
                    }
                    if (cancelOracle !== undefined) {
                        const recoveredSnapshot = await cancellationSnapshot(pool, schema, lookup, evidence);
                        assert.deepEqual(recoveredSnapshot, cancelOracle);
                    }
                }
                finally {
                    await cleanupTestResources(() => stopSchemaWorkers(schema), () => pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => gateway.close());
                }
            });
        }
    }
    finally {
        await pool.end();
    }
});
//# sourceMappingURL=agent-runtime-phase4-crash-prefix.test.js.map