import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import test from "node:test";
import { Pool } from "pg";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
const PG_DSN = process.env.AGENT_RUNTIME_TEST_PG_DSN ?? process.env.PG_DSN ??
    "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review";
const serviceToken = "python-service-token-at-least-32-characters";
const grantToken = "A".repeat(43);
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
test("Phase 4 service reaches product success only through tool and qualified completion receipts", async () => {
    const probeId = randomUUID();
    const businessRef = `effect_probe:${probeId}`;
    let invocation;
    let invokeCalls = 0;
    let lookupCalls = 0;
    let completionCalls = 0;
    const gateway = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${serviceToken}`);
            if (request.method === "GET" &&
                (request.url === "/internal/agent-runtime/v1/recovery-ready" ||
                    request.url?.startsWith("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=effect_probe_v1") ||
                    request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=effect_probe_v1"))) {
                json(response, { ready: true });
                return;
            }
            if (request.method === "GET" && request.url?.includes("/execution-profile")) {
                json(response, {
                    session_id: "session-phase4-service",
                    runtime_profile: "effect_probe_v1",
                    binding_state: "active",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
                const body = await jsonBody(request);
                const logicalCallId = String(body.logical_call_id);
                const events = [
                    {
                        schema_version: "agent-runtime.v1",
                        event: "model.tool_call_start",
                        logical_call_id: logicalCallId,
                        id: "effect-probe-call",
                        name: "effect_probe.increment",
                    },
                    {
                        schema_version: "agent-runtime.v1",
                        event: "model.tool_call_done",
                        logical_call_id: logicalCallId,
                        id: "effect-probe-call",
                        name: "effect_probe.increment",
                        args: { probe_id: probeId },
                    },
                    {
                        schema_version: "agent-runtime.v1",
                        event: "model.terminal",
                        logical_call_id: logicalCallId,
                        stop_reason: "toolUse",
                        error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1",
                            logical_call_id: logicalCallId,
                            audit_call_id: "audit-phase4-tool-intent",
                            request_hash: "a".repeat(64),
                            provider_id: "provider-qualified",
                            model_id: "model-qualified",
                            model_name: "qualified-model",
                            config_version: 8,
                            task_name: "general_capability_authoring_v1",
                            route_binding_id: "route-phase4",
                            route_binding_epoch: 1,
                            retry_index: 0,
                            status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4,
                            created_at: "2026-08-15T03:02:03.004000Z",
                        },
                    },
                ];
                response.writeHead(200, { "content-type": "text/event-stream" });
                response.end(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/tools/invoke") {
                assert.equal(request.headers["x-agent-grant-token"], grantToken);
                invocation = await jsonBody(request);
                invokeCalls += 1;
                assert.equal(invocation.grant_token, grantToken);
                json(response, {
                    schema_version: "agent-runtime.v1",
                    receipt_id: "tool_receipt_phase4_service",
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
                    business_refs: [businessRef],
                    evidence_refs: [],
                    artifact_refs: [],
                    created_at: "2026-08-15T03:02:04.004000Z",
                });
                return;
            }
            if (request.method === "GET" && request.url?.startsWith("/internal/agent-runtime/v1/tool-invocations/")) {
                lookupCalls += 1;
                if (invocation === undefined)
                    return json(response, { detail: { code: "not_found" } }, 404);
                json(response, {
                    schema_version: "agent-runtime.v1",
                    receipt_id: "tool_receipt_phase4_service",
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
                    business_refs: [businessRef],
                    evidence_refs: [],
                    artifact_refs: [],
                    created_at: "2026-08-15T03:02:04.004000Z",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/completions/verify") {
                const body = await jsonBody(request);
                completionCalls += 1;
                json(response, {
                    schema_version: "agent-runtime.v1",
                    completion_receipt_id: "completion_receipt_phase4_service",
                    verification_id: body.verification_id,
                    request_hash: body.request_hash,
                    run_id: body.run_id,
                    completion_kind: "effect_probe_v1",
                    qualified: true,
                    tool_receipt_refs: ["tool_receipt_phase4_service"],
                    model_receipt_refs: [],
                    business_refs: [businessRef],
                    validation_refs: [businessRef],
                    failure_codes: [],
                    created_at: "2026-08-15T03:02:05.004000Z",
                });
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
        throw new Error("gateway address unavailable");
    const schema = `agent_runtime_phase4_${process.pid}_${randomUUID().replaceAll("-", "")}`;
    const config = {
        enabled: true,
        host: "127.0.0.1",
        port: 8091,
        serviceToken: "node-service-token-at-least-32-characters",
        pythonGatewayUrl: `http://127.0.0.1:${address.port}`,
        pythonServiceToken: serviceToken,
        pgDsn: PG_DSN,
        pgDsnSource: "environment",
        pgSchema: schema,
        pgPoolMax: 4,
        leaseTtlMs: 30_000,
        leaseHeartbeatMs: 10_000,
        testOnlyEffectProbeEnabled: true,
    };
    const service = new AgentRuntimeService(config);
    const admin = new Pool({ connectionString: PG_DSN, max: 1 });
    try {
        await service.initialize();
        await service.createSession("session-phase4-service");
        const prepareBody = {
            run_id: "run-phase4-service",
            session_id: "session-phase4-service",
            initial_messages: [{ role: "user", content: `increment probe ${probeId}`, timestamp: 1_723_597_444_123 }],
            initial_grant_id: "grant-phase4-service",
            prepare_request_id: "prepare-phase4-service",
        };
        const prepared = await service.prepare(prepareBody, "2026-08-15T04:02:03.004000Z");
        await service.start(prepared.run_id, prepared.attempt_id, prepared.initial_grant_id, grantToken, "2026-08-15T04:02:03.004000Z");
        let lookup = await service.lookupRun(prepared.run_id);
        for (let attempt = 0; attempt < 300 && lookup.engine_state !== "terminal"; attempt++) {
            await new Promise((resolve) => setTimeout(resolve, 5));
            lookup = await service.lookupRun(prepared.run_id);
        }
        if (lookup.engine_state !== "terminal") {
            const diagnostic = await admin.query(`
        SELECT namespace, register_key, value
        FROM "${schema}".agent_registers
        WHERE namespace IN ('op.state', 'lane.lastResult', 'fact.custom')
        ORDER BY namespace, register_key
      `);
            assert.fail(JSON.stringify({
                lookup,
                invokeCalls,
                lookupCalls,
                completionCalls,
                registers: diagnostic.rows,
            }));
        }
        assert.equal(lookup.engine_state, "terminal");
        assert.equal(lookup.terminal_outcome, "succeeded", JSON.stringify({ lookup, invokeCalls, lookupCalls, completionCalls }));
        assert.equal(invokeCalls, 1);
        assert.ok(lookupCalls >= 1);
        assert.ok(completionCalls >= 2);
        assert.equal(Number(invocation?.tool_batch_size), 1);
        assert.equal(Number(invocation?.tool_batch_index), 0);
        const evidence = await admin.query(`
      SELECT
        (SELECT count(*) FROM "${schema}".agent_entries
          WHERE custom_type = 'yxdp.run-terminal.v1' AND payload->'data'->>'terminal_outcome' = 'succeeded') AS terminal_entries,
        (SELECT count(*) FROM "${schema}".agent_entries
          WHERE payload::text LIKE '%completion_receipt_phase4_service%') AS completion_refs,
        (SELECT count(*) FROM "${schema}".agent_entries
          WHERE payload::text LIKE '%tool_receipt_phase4_service%') AS tool_refs,
        ((SELECT count(*) FROM "${schema}".agent_entries WHERE payload::text LIKE '%${grantToken}%')
          + (SELECT count(*) FROM "${schema}".agent_registers WHERE value::text LIKE '%${grantToken}%')) AS leaked_tokens
    `);
        assert.deepEqual(evidence.rows[0], {
            terminal_entries: "1",
            completion_refs: "2",
            tool_refs: "2",
            leaked_tokens: "0",
        });
        const events = await service.events(prepared.run_id, 0);
        assert.equal(events.events.filter((event) => event.event_type === "run.completed").length, 1);
    }
    finally {
        await service.close();
        await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await admin.end();
        await new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error)));
    }
});
//# sourceMappingURL=agent-runtime-phase4-service.test.js.map