import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import test from "node:test";
import { Pool } from "pg";
import { runtimeHttpErrorStatus } from "../http-error.js";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
const PG_DSN = process.env.AGENT_RUNTIME_TEST_PG_DSN ?? process.env.PG_DSN ??
    "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review";
test("Phase 6 delete cursor fence maps to the frozen HTTP 412 contract", () => {
    assert.equal(runtimeHttpErrorStatus(new Error("agent_runtime_session_delete_precondition_failed")), 412);
    assert.equal(runtimeHttpErrorStatus(new Error("agent_runtime_session_delete_busy")), 409);
});
test("Phase 6 foundation projects committed messages and deletes a session idempotently", async () => {
    const sessionId = `phase6-session-${randomUUID()}`;
    const gateway = createServer((request, response) => {
        if (request.url === "/internal/agent-runtime/v1/recovery-ready") {
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify({ ready: true }));
            return;
        }
        if (request.url?.includes("/execution-profile")) {
            response.writeHead(200, { "content-type": "application/json" });
            response.end(JSON.stringify({
                session_id: sessionId,
                runtime_profile: "default_agent_v1",
                binding_state: "active",
                tool_specs: [{
                        name: "task_list",
                        label: "List tasks",
                        description: "List the current run's local task state.",
                        parameters: { type: "object", properties: {}, additionalProperties: false },
                        owner: "node",
                        execution_mode: "immediate",
                        timeout_ms: 1_000,
                        replay_policy: "safe",
                        max_effect: "read",
                    }],
            }));
            return;
        }
        response.writeHead(404).end();
    });
    await new Promise((resolve) => gateway.listen(0, "127.0.0.1", resolve));
    const address = gateway.address();
    if (address === null || typeof address === "string")
        throw new Error("gateway address unavailable");
    const schema = `agent_phase6_foundation_${randomUUID().replaceAll("-", "")}`;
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
        await service.createSession(sessionId);
        await admin.query(`
      INSERT INTO "${schema}".agent_entries
        (session_id,id,seq,parent_id,timestamp_ms,entry_type,custom_type,payload)
      VALUES ($1,'user-entry',1,NULL,1723597444123,'message',NULL,$2::jsonb)
    `, [sessionId, JSON.stringify({ message: { role: "user", content: "safe fixture", timestamp: 1_723_597_444_123 } })]);
        await admin.query(`
      INSERT INTO "${schema}".agent_entries
        (session_id,id,seq,parent_id,timestamp_ms,entry_type,custom_type,payload)
      VALUES
        ($1,'assistant-entry',2,'user-entry',1723597444124,'message',NULL,$2::jsonb),
        ($1,'tool-call-entry',3,'assistant-entry',1723597444125,'message',NULL,$3::jsonb),
        ($1,'tool-result-entry',4,'tool-call-entry',1723597444126,'message',NULL,$4::jsonb)
    `, [
            sessionId,
            JSON.stringify({ message: { role: "assistant", content: [{ type: "text", text: "safe response" }], timestamp: 1_723_597_444_124 } }),
            JSON.stringify({ message: { role: "assistant", content: [{ type: "toolCall", id: "call-1", name: "search_skill_kb", arguments: {} }], timestamp: 1_723_597_444_125 } }),
            JSON.stringify({ message: { role: "toolResult", toolCallId: "call-1", toolName: "search_skill_kb", content: [{ type: "text", text: "safe result" }], timestamp: 1_723_597_444_126 } }),
        ]);
        const projection = await service.committedMessages(sessionId, 0, 100);
        assert.equal(projection.session_id, sessionId);
        assert.equal(projection.cursor_epoch, 1);
        assert.equal(projection.has_more, false);
        assert.deepEqual(projection.items.map((item) => ({
            entry_id: item.entry_id,
            kind: item.kind,
            ref_id: item.ref_id,
        })), [
            { entry_id: "user-entry", kind: "user", ref_id: "entry:user-entry" },
            { entry_id: "assistant-entry", kind: "assistant", ref_id: "entry:assistant-entry" },
            { entry_id: "tool-call-entry", kind: "tool_call", ref_id: "entry:tool-call-entry" },
            { entry_id: "tool-result-entry", kind: "tool_result", ref_id: "entry:tool-result-entry" },
        ]);
        await assert.rejects(service.deleteSession(sessionId, "phase6-stale-cursor-request", 2), /agent_runtime_session_delete_precondition_failed/);
        const first = await service.deleteSession(sessionId, "phase6-delete-request", 1);
        assert.equal(first.already_absent, false);
        assert.deepEqual(await service.deleteSession(sessionId, "phase6-delete-request", 1), first);
        await assert.rejects(service.deleteSession(sessionId, "different-delete-request", 1), /agent_runtime_session_not_found/);
        assert.match(service.metrics(), /yxdp_agent_runtime_pg_pool_waiting/);
    }
    finally {
        await service.close();
        await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await admin.end();
        await new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error)));
    }
});
//# sourceMappingURL=agent-runtime-phase6-foundation.test.js.map