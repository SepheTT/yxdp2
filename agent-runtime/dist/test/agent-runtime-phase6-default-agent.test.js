import { cleanupTestResources, getPostgresTestDsn } from "./postgres-test-utils.js";
import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import test from "node:test";
import { Pool } from "pg";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
const PG_DSN = getPostgresTestDsn();
const serviceToken = "python-service-token-at-least-32-characters";
const grantToken = "G".repeat(43);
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
for (const scenario of ["qualified", "tasks_open", "assistant_error", "execution_failed", "insufficient_evidence", "partial", "partial_no_tasks"]) {
    test(`default agent finalization and terminal reason: ${scenario}`, async () => {
        const sessionId = `phase6-default-session-${randomUUID()}`;
        const runId = `phase6-default-run-${randomUUID()}`;
        const schema = `agent_phase6_default_${randomUUID().replaceAll("-", "")}`;
        const admin = new Pool({ connectionString: PG_DSN, max: 2 });
        let attemptId = "";
        let currentRound = 0;
        let modelAudited = false;
        let finalizationReceipt = null;
        const callOrder = [];
        const gateway = createServer((request, response) => {
            void (async () => {
                assert.equal(request.headers.authorization, `Bearer ${serviceToken}`);
                if (request.method === "GET" &&
                    (request.url === "/internal/agent-runtime/v1/recovery-ready" ||
                        request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=default_agent_v1"))) {
                    json(response, { ready: true });
                    return;
                }
                if (request.method === "GET" && request.url?.includes("/execution-profile")) {
                    json(response, {
                        session_id: sessionId,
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
                if (request.method === "POST" && request.url?.endsWith(`/runs/${runId}/host/start`)) {
                    const body = await jsonBody(request);
                    attemptId = String(body.attempt_id);
                    callOrder.push("host.start");
                    json(response, {
                        schema_version: "agent-runtime.v1", run_id: runId, attempt_id: attemptId,
                        state: "active", state_version: currentRound, current_round: currentRound,
                    });
                    return;
                }
                if (request.method === "GET" && request.url?.includes(`/runs/${runId}/finalization-context`)) {
                    json(response, {
                        schema_version: "agent-runtime.v1", run_id: runId, attempt_id: attemptId,
                        host_state: finalizationReceipt === null ? "active" : "finalizing",
                        current_round: currentRound, tool_receipt_refs: [], tools_terminal: true,
                        model_receipt_refs: modelAudited ? ["audit-default-agent"] : [],
                        models_healthy: modelAudited, finalization_receipt: finalizationReceipt,
                    });
                    return;
                }
                if (request.method === "POST" && request.url?.includes(`/runs/${runId}/host/rounds/1/start`)) {
                    const body = await jsonBody(request);
                    assert.equal(body.attempt_id, attemptId);
                    assert.match(String(body.request_hash), /^[0-9a-f]{64}$/);
                    currentRound = 1;
                    callOrder.push("round.start");
                    json(response, {
                        schema_version: "agent-runtime.v1", run_id: runId, attempt_id: attemptId,
                        round: 1, state_version: 1, authorized: true,
                    });
                    return;
                }
                if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
                    assert.equal(currentRound, 1);
                    const body = await jsonBody(request);
                    const logicalCallId = String(body.logical_call_id);
                    callOrder.push("model");
                    const events = [
                        {
                            schema_version: "agent-runtime.v1", event: "model.delta",
                            logical_call_id: logicalCallId, text: "unsafe model text",
                        },
                        {
                            schema_version: "agent-runtime.v1", event: "model.terminal",
                            logical_call_id: logicalCallId, stop_reason: scenario === "assistant_error" ? "error" : "stop",
                            error_code: scenario === "assistant_error" ? "agent_finalizer_host_state_invalid" : null,
                            receipt: {
                                schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                                audit_call_id: "audit-default-agent", request_hash: "a".repeat(64),
                                provider_id: "provider-qualified", model_id: "model-qualified",
                                model_name: "qualified-model", config_version: 9,
                                task_name: "default_agent_turn_v1", route_binding_id: "route-default",
                                route_binding_epoch: 1, retry_index: 0, status: scenario === "assistant_error" ? "failed" : "succeeded",
                                usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                                elapsed_ms: 4, created_at: "2026-08-16T01:02:03.004000Z",
                            },
                        },
                    ];
                    modelAudited = true;
                    response.writeHead(200, { "content-type": "text/event-stream" });
                    response.end(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
                    return;
                }
                if (request.method === "POST" && request.url?.endsWith(`/runs/${runId}/finalize-assistant`)) {
                    const body = await jsonBody(request);
                    callOrder.push("finalizer");
                    const premature = await admin.query(`
          SELECT count(*) AS count FROM "${schema}".agent_entries
          WHERE entry_type='message' AND payload::text LIKE '%unsafe model text%'
        `);
                    assert.equal(Number(premature.rows[0]?.count ?? "-1"), 0);
                    assert.deepEqual(body.tool_receipt_refs, []);
                    assert.deepEqual(body.model_receipt_refs, ["audit-default-agent"]);
                    finalizationReceipt = {
                        schema_version: "agent-runtime.v1", receipt_id: "assistant_finalization_default",
                        request_id: body.request_id, request_hash: body.request_hash, run_id: runId,
                        attempt_id: attemptId, finalization_kind: "generic_citation_audit",
                        final_text: "HOST FINAL", final_text_hash: "b".repeat(64),
                        artifact_projection_json: ["execution_failed", "insufficient_evidence", "partial", "partial_no_tasks"].includes(scenario)
                            ? { composable_response_parts: { answer_outcome: scenario === "partial_no_tasks" ? "partial" : scenario } } : {},
                        evidence_refs: [], tool_receipt_refs: [],
                        model_receipt_refs: ["audit-default-agent"], created_at: "2026-08-16T01:02:04.004000Z",
                    };
                    json(response, finalizationReceipt);
                    return;
                }
                if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/completions/verify") {
                    const body = await jsonBody(request);
                    callOrder.push("completion");
                    if (["execution_failed", "insufficient_evidence", "partial", "partial_no_tasks"].includes(scenario)) {
                        const task = await admin.query(`SELECT value FROM "${schema}".agent_registers
            WHERE session_id=$1 AND namespace='fact.custom' AND register_key=$2`, [sessionId, `yxdp.tasks/${runId}`]);
                        if (scenario === "partial_no_tasks")
                            assert.equal(task.rowCount, 0);
                        else
                            assert.deepEqual(task.rows[0].value.tasks, [{ task_id: "1", status: "in_progress", metadata: {} }]);
                    }
                    const entryRef = body.business_refs.find((ref) => ref.startsWith("entry:"));
                    assert.ok(entryRef);
                    const committed = await admin.query(`
          SELECT payload->'message'->'content'->0->>'text' AS text
          FROM "${schema}".agent_entries WHERE session_id=$1 AND id=$2
        `, [sessionId, entryRef.slice("entry:".length)]);
                    assert.equal(committed.rows[0]?.text, "HOST FINAL");
                    json(response, {
                        schema_version: "agent-runtime.v1", completion_receipt_id: "completion_default",
                        verification_id: body.verification_id, request_hash: body.request_hash, run_id: runId,
                        completion_kind: "default_agent_turn_v1", qualified: scenario !== "tasks_open",
                        tool_receipt_refs: [], model_receipt_refs: ["audit-default-agent"],
                        business_refs: body.business_refs, validation_refs: body.business_refs,
                        failure_codes: scenario === "tasks_open" ? ["completion_default_tasks_open"] : [], created_at: "2026-08-16T01:02:05.004000Z",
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
            throw new Error("gateway address unavailable");
        const config = {
            enabled: true, host: "127.0.0.1", port: 8091,
            serviceToken: "node-service-token-at-least-32-characters",
            pythonGatewayUrl: `http://127.0.0.1:${address.port}`, pythonServiceToken: serviceToken,
            pgDsn: PG_DSN, pgDsnSource: "environment", pgSchema: schema, pgPoolMax: 4,
            leaseTtlMs: 30_000, leaseHeartbeatMs: 10_000, testOnlyEffectProbeEnabled: false,
        };
        const service = new AgentRuntimeService(config);
        try {
            await service.initialize();
            await service.createSession(sessionId);
            const prepareBody = {
                run_id: runId, session_id: sessionId,
                initial_messages: [{ role: "user", content: "safe fixture", timestamp: 1_723_597_444_123 }],
                initial_grant_id: "grant-default-agent", prepare_request_id: "prepare-default-agent",
            };
            const prepared = await service.prepare(prepareBody, "2099-08-16T02:02:03.004000Z");
            if (["execution_failed", "insufficient_evidence", "partial", "tasks_open"].includes(scenario)) {
                await admin.query(`INSERT INTO "${schema}".agent_registers(session_id,namespace,register_key,value,seq)
        SELECT session_id,'fact.custom',$2,$3::jsonb,next_seq-1 FROM "${schema}".agent_sessions WHERE session_id=$1`, [sessionId, `yxdp.tasks/${runId}`, JSON.stringify({ next_id: 2, tasks: [{ task_id: "1", status: "in_progress", metadata: {} }] })]);
            }
            await service.start(runId, prepared.attempt_id, prepared.initial_grant_id, grantToken, "2099-08-16T02:02:03.004000Z");
            let lookup = await service.lookupRun(runId);
            for (let attempt = 0; attempt < 400 && lookup.engine_state !== "terminal"; attempt++) {
                await new Promise((resolve) => setTimeout(resolve, 5));
                lookup = await service.lookupRun(runId);
            }
            assert.equal(lookup.engine_state, "terminal", JSON.stringify({ lookup, callOrder }));
            assert.equal(lookup.terminal_outcome, ["tasks_open", "assistant_error"].includes(scenario) ? "failed" : "succeeded", JSON.stringify({ lookup, callOrder }));
            if (scenario === "tasks_open")
                assert.equal(lookup.terminal_error_code, "completion_default_tasks_open");
            if (scenario === "assistant_error") {
                assert.equal(lookup.terminal_error_code, "agent_finalizer_host_state_invalid");
                assert.equal(callOrder.includes("finalizer"), false);
                return;
            }
            assert.deepEqual(callOrder, ["host.start", "round.start", "model", "finalizer", "completion"]);
            const messages = await service.committedMessages(sessionId, 0, 100);
            const assistants = messages.items
                .filter((item) => item.kind === "assistant");
            assert.equal(assistants.length, 1);
            assert.equal(JSON.stringify(assistants).includes("HOST FINAL"), true);
            assert.equal(JSON.stringify(assistants).includes("unsafe model text"), false);
            const live = await service.live(runId, 0);
            assert.ok(Array.isArray(live));
            assert.equal(live.some((event) => event.kind === "model_delta" && event.payload.text === "unsafe model text"), true);
            assert.equal(live.some((event) => (event.kind === "model_delta" && event.payload.text === "HOST FINAL" && event.payload.final === true)), true);
            const durable = await service.events(runId, 0);
            assert.equal(durable.events.some((event) => event.event_type === "model.started"), true);
            assert.equal(durable.events.some((event) => event.event_type === "model.completed"), true);
            assert.equal(durable.events.some((event) => event.event_type === "message.committed"), true);
            assert.equal(JSON.stringify(durable).includes("unsafe model text"), false);
        }
        finally {
            await cleanupTestResources(() => service.close(), () => admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => admin.end(), () => new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error))));
        }
    });
}
//# sourceMappingURL=agent-runtime-phase6-default-agent.test.js.map