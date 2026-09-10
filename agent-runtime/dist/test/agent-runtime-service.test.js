import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import test from "node:test";
import { Pool } from "pg";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
const PG_DSN = process.env.AGENT_RUNTIME_TEST_PG_DSN ?? process.env.PG_DSN ??
    "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review";
test("service drives prepare/start through the Python gateway and finalizes without false success", async () => {
    let modelCalls = 0;
    let recoveryReadinessCalls = 0;
    let effectReadinessCalls = 0;
    const gateway = createServer((request, response) => {
        if (request.method === "GET" &&
            (request.url === "/internal/agent-runtime/v1/recovery-ready" || request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=authoring_revision_v1"))) {
            assert.equal(request.headers.authorization, "Bearer python-service-token-at-least-32-characters");
            if (request.url?.endsWith("/recovery-ready"))
                recoveryReadinessCalls += 1;
            else
                effectReadinessCalls += 1;
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify({ ready: true }));
            return;
        }
        if (request.method === "GET" && request.url?.includes("/execution-profile")) {
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify({
                session_id: "session-service-e2e",
                runtime_profile: "authoring_revision_v1",
                binding_state: "active",
            }));
            return;
        }
        if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
            modelCalls += 1;
            const chunks = [];
            request.on("data", (chunk) => chunks.push(chunk));
            request.on("end", () => {
                const modelRequest = JSON.parse(Buffer.concat(chunks).toString("utf8"));
                const logicalCallId = String(modelRequest.logical_call_id);
                const event = {
                    schema_version: "agent-runtime.v1",
                    event: "model.terminal",
                    logical_call_id: logicalCallId,
                    stop_reason: "stop",
                    error_code: null,
                    receipt: {
                        schema_version: "agent-runtime.v1",
                        logical_call_id: logicalCallId,
                        audit_call_id: "audit-service-e2e",
                        request_hash: "a".repeat(64),
                        provider_id: "provider-qualified",
                        model_id: "model-qualified",
                        model_name: "qualified-model",
                        config_version: 7,
                        task_name: "general_capability_authoring_v1",
                        route_binding_id: "route-service-e2e",
                        route_binding_epoch: 1,
                        retry_index: 0,
                        status: "succeeded",
                        usage: { input_tokens: 3, output_tokens: 1, total_tokens: 4, usage_unavailable: false },
                        elapsed_ms: 5,
                        created_at: "2026-08-15T01:02:03.004000Z",
                    },
                };
                response.writeHead(200, { "content-type": "text/event-stream" });
                response.end(`data: ${JSON.stringify(event)}\n\n`);
            });
            return;
        }
        response.writeHead(404).end();
    });
    await new Promise((resolve) => gateway.listen(0, "127.0.0.1", resolve));
    const address = gateway.address();
    if (address === null || typeof address === "string")
        throw new Error("gateway address unavailable");
    const schema = `agent_runtime_service_${process.pid}_${randomUUID().replaceAll("-", "")}`;
    const config = {
        enabled: true,
        host: "127.0.0.1",
        port: 8091,
        serviceToken: "node-service-token-at-least-32-characters",
        pythonGatewayUrl: `http://127.0.0.1:${address.port}`,
        pythonServiceToken: "python-service-token-at-least-32-characters",
        pgDsn: PG_DSN,
        pgDsnSource: "environment",
        pgSchema: schema,
        pgPoolMax: 4,
        leaseTtlMs: 30_000,
        leaseHeartbeatMs: 10_000,
        testOnlyEffectProbeEnabled: false,
    };
    const service = new AgentRuntimeService(config);
    const admin = new Pool({ connectionString: PG_DSN, max: 1 });
    try {
        await service.initialize();
        const sessions = await Promise.all([
            service.createSession("session-service-e2e"),
            service.createSession("session-service-e2e"),
        ]);
        assert.deepEqual(sessions[0], sessions[1]);
        const sessionEvidence = await admin.query(`
      SELECT count(*) AS sessions
      FROM "${schema}".agent_sessions
      WHERE session_id = 'session-service-e2e'
    `);
        assert.equal(Number(sessionEvidence.rows[0]?.sessions ?? "0"), 1);
        const prepareBody = {
            run_id: "run-service-e2e",
            session_id: "session-service-e2e",
            initial_messages: [{ role: "user", content: "safe fixture", timestamp: 1_723_597_444_123 }],
            initial_grant_id: "grant-service-e2e",
            prepare_request_id: "prepare-service-e2e",
        };
        const [prepared, concurrentReplay] = await Promise.all([
            service.prepare(prepareBody, "2026-08-15T02:02:03.004000Z"),
            service.prepare(prepareBody, "2026-08-15T02:02:03.004000Z"),
        ]);
        assert.equal(prepared.engine_state, "prepared");
        assert.deepEqual({
            operation_id: concurrentReplay.operation_id,
            attempt_id: concurrentReplay.attempt_id,
            prepare_request_hash: concurrentReplay.prepare_request_hash,
        }, {
            operation_id: prepared.operation_id,
            attempt_id: prepared.attempt_id,
            prepare_request_hash: prepared.prepare_request_hash,
        });
        const prepareEvidence = await admin.query(`
      SELECT count(*) AS operations, count(DISTINCT attempt_id) AS attempts
      FROM "${schema}".agent_operation_index
      WHERE run_id = 'run-service-e2e'
    `);
        assert.equal(Number(prepareEvidence.rows[0]?.operations ?? "0"), 1);
        assert.equal(Number(prepareEvidence.rows[0]?.attempts ?? "0"), 1);
        assert.equal(modelCalls, 0);
        await service.start(prepared.run_id, prepared.attempt_id, prepared.initial_grant_id, "grant-token-transport-only", "2026-08-15T02:02:03.004000Z");
        let lookup = await service.lookupRun(prepared.run_id);
        for (let attempt = 0; attempt < 200 && lookup.engine_state !== "terminal"; attempt++) {
            await new Promise((resolve) => setTimeout(resolve, 5));
            lookup = await service.lookupRun(prepared.run_id);
        }
        assert.equal(modelCalls, 1);
        assert.equal(recoveryReadinessCalls, 1);
        assert.equal(effectReadinessCalls, 2);
        assert.equal(lookup.engine_state, "terminal");
        assert.equal(lookup.terminal_outcome, "failed");
        assert.equal(lookup.terminal_error_code, "agent_runtime_unqualified_completion");
        const evidence = await admin.query(`
      SELECT
        (SELECT count(*) FROM "${schema}".agent_entries
          WHERE payload::text LIKE '%audit-service-e2e%') AS audit_entries,
        ((SELECT count(*) FROM "${schema}".agent_entries
            WHERE payload::text LIKE '%grant-token-transport-only%')
         + (SELECT count(*) FROM "${schema}".agent_registers
            WHERE value::text LIKE '%grant-token-transport-only%')
         + (SELECT count(*) FROM "${schema}".agent_usage_ledger
            WHERE usage::text LIKE '%grant-token-transport-only%'
               OR COALESCE(details::text, '') LIKE '%grant-token-transport-only%')) AS leaked_secrets,
        (SELECT count(*) FROM "${schema}".agent_usage_ledger
          WHERE COALESCE(details::text, '') LIKE '%audit-service-e2e%') AS injected_usage_details
    `);
        assert.ok(Number(evidence.rows[0]?.audit_entries ?? "0") >= 1);
        assert.equal(Number(evidence.rows[0]?.leaked_secrets ?? "-1"), 0);
        assert.equal(Number(evidence.rows[0]?.injected_usage_details ?? "-1"), 0);
    }
    finally {
        await service.close();
        await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await admin.end();
        await new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error)));
    }
});
//# sourceMappingURL=agent-runtime-service.test.js.map