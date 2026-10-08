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
const grantToken = "C".repeat(43);
const workerPath = fileURLToPath(new URL("./fixtures/phase4-crash-worker.js", import.meta.url));
class Signal {
    promise;
    resolveValue;
    constructor() {
        this.promise = new Promise((resolve) => {
            this.resolveValue = resolve;
        });
    }
    resolve() {
        this.resolveValue?.();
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
        const timer = setTimeout(() => reject(new Error(`phase5_timeout:${label}`)), ms);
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
        stdio: ["ignore", "pipe", "pipe"],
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
function isoWithMicroseconds(value) {
    return new Date(value).toISOString().replace(/(\.\d{3})Z$/, "$1000Z");
}
test("Phase 5 position 12 reconciles one committed revision after grant expiry without a new effect", async () => {
    const suffix = randomUUID().replaceAll("-", "");
    const schema = `agent_phase5_crash_${suffix}`;
    const draftId = randomUUID();
    const sessionId = `session-${suffix}`;
    const runId = `run-${suffix}`;
    const grantId = `grant-${suffix}`;
    const businessCommitted = new Signal();
    const invocations = new Map();
    const completions = new Map();
    const readinessPaths = [];
    let recovery = false;
    let modelRequests = 0;
    let invocationRequests = 0;
    let revisionCount = 0;
    const receipt = (invocation) => {
        const revise = invocation.tool_name === "authoring.draft.revise";
        return {
            schema_version: "agent-runtime.v1",
            receipt_id: `tool_receipt_${String(invocation.invocation_id).replaceAll("-", "")}`,
            invocation_id: invocation.invocation_id,
            tool_name: invocation.tool_name,
            args_hash: invocation.args_hash,
            status: "succeeded",
            replay_policy: "safe",
            effect_committed: revise,
            termination_eligible: revise,
            result: revise
                ? { draft_id: draftId, new_revision: 1, content_hash: "b".repeat(64) }
                : {
                    draft_id: draftId, revision: 0, content_hash: "a".repeat(64),
                    snapshot: { display_name: "用药审核", description: "初始说明" },
                    validation_status: "qualified", validation_refs: ["validator:authoring:v1"],
                },
            error_code: null,
            error_message_safe: null,
            business_refs: [`authoring_draft:${draftId}:revision:${revise ? 1 : 0}`],
            evidence_refs: ["validator:authoring:v1"],
            artifact_refs: [],
            created_at: "2026-08-15T08:02:04.004000Z",
        };
    };
    const gateway = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${serviceToken}`);
            if (request.method === "GET" && (request.url === "/internal/agent-runtime/v1/recovery-ready" ||
                request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=authoring_revision_v1") ||
                request.url?.startsWith("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=authoring_revision_v1"))) {
                readinessPaths.push(request.url ?? "");
                if (recovery && request.url?.startsWith("/internal/agent-runtime/v1/ready?")) {
                    json(response, { ready: false, blockers: ["agent_runtime_exact_route_not_ready"] }, 503);
                }
                else {
                    json(response, { ready: true, runtime_profile: "authoring_revision_v1" });
                }
                return;
            }
            if (request.method === "GET" && request.url?.includes("/execution-profile")) {
                json(response, {
                    session_id: sessionId,
                    runtime_profile: "authoring_revision_v1",
                    binding_state: "active",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
                const body = await jsonBody(request);
                assert.match(String(body.context.systemPrompt), /Never Apply, publish/);
                const first = modelRequests++ === 0;
                const logicalCallId = String(body.logical_call_id);
                const toolName = first ? "authoring.draft.get" : "authoring.draft.revise";
                const toolCallId = first ? "draft-get-call" : "draft-revise-call";
                const args = first
                    ? { draft_id: draftId }
                    : {
                        draft_id: draftId,
                        base_revision: { revision: 0, content_hash: "a".repeat(64) },
                        commands: [{
                                name: "set_skill_identity",
                                arguments: { display_name: "抗菌药物审核", description: "所有结论必须绑定证据" },
                            }],
                    };
                const events = [
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_start",
                        logical_call_id: logicalCallId, id: toolCallId, name: toolName,
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_done",
                        logical_call_id: logicalCallId, id: toolCallId, name: toolName, args,
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.terminal", logical_call_id: logicalCallId,
                        stop_reason: "toolUse", error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                            audit_call_id: `audit-${logicalCallId}`, request_hash: "c".repeat(64),
                            provider_id: "provider-qualified", model_id: "model-qualified", model_name: "qualified-model",
                            config_version: 10, task_name: "general_capability_authoring_v1",
                            route_binding_id: "route-phase5", route_binding_epoch: 1, retry_index: 0, status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4, created_at: "2026-08-15T08:02:03.004000Z",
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
                const invocationId = String(invocation.invocation_id);
                if (!invocations.has(invocationId)) {
                    invocations.set(invocationId, invocation);
                    if (invocation.tool_name === "authoring.draft.revise")
                        revisionCount += 1;
                }
                if (invocation.tool_name === "authoring.draft.revise" && !recovery) {
                    businessCommitted.resolve();
                    return;
                }
                json(response, receipt(invocation));
                return;
            }
            if (request.method === "GET" && request.url?.startsWith("/internal/agent-runtime/v1/tool-invocations/")) {
                const invocationId = decodeURIComponent(request.url.split("/").at(-2) ?? "");
                const invocation = invocations.get(invocationId);
                if (invocation === undefined)
                    return json(response, { detail: { code: "not_found" } }, 404);
                json(response, receipt(invocation));
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/completions/verify") {
                const body = await jsonBody(request);
                const verificationId = String(body.verification_id);
                let value = completions.get(verificationId);
                if (value === undefined) {
                    value = {
                        schema_version: "agent-runtime.v1",
                        completion_receipt_id: `completion_receipt_${verificationId.replaceAll(/[^a-zA-Z0-9]/g, "")}`,
                        verification_id: verificationId,
                        request_hash: body.request_hash,
                        run_id: body.run_id,
                        completion_kind: "authoring_revision_v1",
                        qualified: true,
                        tool_receipt_refs: body.tool_receipt_refs,
                        model_receipt_refs: [],
                        business_refs: [`authoring_draft:${draftId}:revision:1`],
                        validation_refs: ["validator:authoring:v1"],
                        failure_codes: [],
                        created_at: "2026-08-15T08:02:05.004000Z",
                    };
                    completions.set(verificationId, value);
                }
                json(response, value);
                return;
            }
            json(response, { error: "not_found" }, 404);
        })().catch((error) => {
            json(response, { error: error instanceof Error ? error.message : String(error) }, 500);
        });
    });
    await new Promise((resolve) => gateway.listen(0, "127.0.0.1", resolve));
    const address = gateway.address();
    if (address === null || typeof address === "string")
        throw new Error("phase5_gateway_address_unavailable");
    const pool = new Pool({ connectionString: PG_DSN, max: 2 });
    const activeGrantExpiry = isoWithMicroseconds(Date.now() + 60_000);
    const baseEnvironment = {
        PHASE4_SESSION_ID: sessionId,
        PHASE4_RUN_ID: runId,
        PHASE4_GRANT_ID: grantId,
        PHASE4_GRANT_TOKEN: grantToken,
        PHASE4_GRANT_EXPIRES_AT: activeGrantExpiry,
        PHASE4_GATEWAY_URL: `http://127.0.0.1:${address.port}`,
        PHASE4_PYTHON_SERVICE_TOKEN: serviceToken,
        AGENT_RUNTIME_TEST_PG_DSN: PG_DSN,
        PHASE4_PG_SCHEMA: schema,
        PHASE4_PROBE_ID: draftId,
        PHASE4_SCENARIO: "phase5-12",
        PHASE4_RUNTIME_PROFILE: "authoring_revision_v1",
    };
    let crashing;
    let recovering;
    try {
        const seed = launch("seed", baseEnvironment);
        const preparedLine = await seed.next((value) => value.event === "prepared", "seed");
        const prepared = preparedLine.prepared;
        const seeded = await timeout(seed.exit, "seed-exit");
        assert.equal(seeded.code, 0, seeded.stderr);
        crashing = launch("step", { ...baseEnvironment, PHASE4_PREPARED: JSON.stringify(prepared) });
        await timeout(businessCommitted.promise, "revision-committed");
        assert.equal(crashing.child.kill("SIGKILL"), true);
        const crashed = await timeout(crashing.exit, "crash-exit");
        assert.equal(crashed.signal, "SIGKILL", crashed.stderr);
        await pool.query(`UPDATE "${schema}".agent_writer_leases SET expires_at = clock_timestamp() - interval '1 second'`);
        recovery = true;
        const expiredAt = isoWithMicroseconds(Date.now() - 60_000);
        assert.ok(Date.parse(expiredAt) < Date.now());
        recovering = launch("resume", {
            ...baseEnvironment,
            PHASE4_PREPARED: JSON.stringify(prepared),
            PHASE4_GRANT_TOKEN: "",
            PHASE4_GRANT_EXPIRES_AT: expiredAt,
        });
        const resultLine = await recovering.next((value) => value.event === "resume_result", "resume-result");
        const recovered = await timeout(recovering.exit, "resume-exit");
        assert.equal(recovered.code, 0, recovered.stderr);
        const lookup = resultLine.lookup;
        assert.equal(lookup.engine_state, "terminal", JSON.stringify(lookup));
        assert.equal(lookup.terminal_outcome, "succeeded", JSON.stringify(lookup));
        assert.equal(modelRequests, 2);
        assert.equal(invocationRequests, 2);
        assert.equal(revisionCount, 1);
        assert.equal(invocations.size, 2);
        assert.equal(completions.size, 1);
        assert.ok(readinessPaths.includes("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=authoring_revision_v1"), JSON.stringify(readinessPaths));
        const durable = await pool.query(`
      SELECT
        (SELECT count(*) FROM "${schema}".agent_entries
          WHERE custom_type = 'yxdp.run-terminal.v1') AS terminal_entries,
        (SELECT count(*) FROM "${schema}".agent_registers
          WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.tool-receipt/%') AS tool_receipt_facts,
        (SELECT count(*) FROM "${schema}".agent_registers
          WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.completion/%') AS completion_facts,
        (SELECT min(register_key) FROM "${schema}".agent_registers
          WHERE namespace = 'fact.custom' AND register_key LIKE 'yxdp.tool-receipt/%') AS remaining_receipt_key,
        ((SELECT count(*) FROM "${schema}".agent_entries WHERE payload::text LIKE '%${grantToken}%')
          + (SELECT count(*) FROM "${schema}".agent_registers WHERE value::text LIKE '%${grantToken}%')) AS leaked_tokens
    `);
        const getInvocationId = [...invocations.values()]
            .find((item) => item.tool_name === "authoring.draft.get")?.invocation_id;
        assert.deepEqual(durable.rows[0], {
            terminal_entries: "1",
            tool_receipt_facts: "1",
            completion_facts: "0",
            remaining_receipt_key: `yxdp.tool-receipt/${String(getInvocationId)}`,
            leaked_tokens: "0",
        });
    }
    finally {
        if (crashing?.child.exitCode === null && crashing.child.signalCode === null)
            crashing.child.kill("SIGKILL");
        if (recovering?.child.exitCode === null && recovering.child.signalCode === null)
            recovering.child.kill("SIGKILL");
        await cleanupTestResources(() => stopSchemaWorkers(schema), () => pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => pool.end(), () => new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error))));
    }
});
//# sourceMappingURL=agent-runtime-phase5-crash-position12.test.js.map