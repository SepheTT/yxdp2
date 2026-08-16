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
test("Phase 5 authoring profile reads then commits one host-qualified immutable revision", async () => {
    const draftId = randomUUID();
    let modelCalls = 0;
    const invocations = [];
    let completionCalls = 0;
    const gateway = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${serviceToken}`);
            if (request.method === "GET" &&
                (request.url === "/internal/agent-runtime/v1/recovery-ready" ||
                    request.url?.startsWith("/internal/agent-runtime/v1/ready?runtime_profile=authoring_revision_v1") ||
                    request.url?.startsWith("/internal/agent-runtime/v1/receipt-recovery-ready?runtime_profile=authoring_revision_v1"))) {
                json(response, { ready: true, runtime_profile: "authoring_revision_v1" });
                return;
            }
            if (request.method === "GET" && request.url?.includes("/execution-profile")) {
                json(response, {
                    session_id: "session-phase5-authoring",
                    runtime_profile: "authoring_revision_v1",
                    binding_state: "active",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/model/stream") {
                const body = await jsonBody(request);
                const context = body.context;
                assert.match(String(context.systemPrompt), /Never Apply, publish/);
                const logicalCallId = String(body.logical_call_id);
                const first = modelCalls++ === 0;
                const name = first ? "authoring.draft.get" : "authoring.draft.revise";
                const args = first
                    ? { draft_id: draftId }
                    : {
                        draft_id: draftId,
                        base_revision: { revision: 0, content_hash: "a".repeat(64) },
                        commands: [{
                                name: "set_skill_identity",
                                arguments: {
                                    display_name: "抗菌药物用药审核",
                                    description: "所有结论必须绑定证据",
                                },
                            }],
                    };
                const events = [
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_start",
                        logical_call_id: logicalCallId, id: first ? "get-call" : "revise-call", name,
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.tool_call_done",
                        logical_call_id: logicalCallId, id: first ? "get-call" : "revise-call", name, args,
                    },
                    {
                        schema_version: "agent-runtime.v1", event: "model.terminal", logical_call_id: logicalCallId,
                        stop_reason: "toolUse", error_code: null,
                        receipt: {
                            schema_version: "agent-runtime.v1", logical_call_id: logicalCallId,
                            audit_call_id: `audit-phase5-${modelCalls}`, request_hash: "a".repeat(64),
                            provider_id: "provider-qualified", model_id: "model-qualified", model_name: "qualified-model",
                            config_version: 9, task_name: "general_capability_authoring_v1",
                            route_binding_id: "route-phase5", route_binding_epoch: 1, retry_index: 0, status: "succeeded",
                            usage: { input_tokens: 5, output_tokens: 3, total_tokens: 8, usage_unavailable: false },
                            elapsed_ms: 4, created_at: "2026-08-15T06:02:03.004000Z",
                        },
                    },
                ];
                response.writeHead(200, { "content-type": "text/event-stream" });
                response.end(events.map((event) => `data: ${JSON.stringify(event)}\n\n`).join(""));
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/tools/invoke") {
                const invocation = await jsonBody(request);
                invocations.push(invocation);
                const revise = invocation.tool_name === "authoring.draft.revise";
                json(response, {
                    schema_version: "agent-runtime.v1",
                    receipt_id: revise ? "tool_receipt_phase5_revise" : "tool_receipt_phase5_get",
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
                    created_at: "2026-08-15T06:02:04.004000Z",
                });
                return;
            }
            if (request.method === "GET" && request.url?.includes("/receipt")) {
                const invocationId = decodeURIComponent(request.url.split("/").at(-2) ?? "");
                const invocation = invocations.find((item) => item.invocation_id === invocationId);
                if (invocation === undefined)
                    return json(response, { detail: { code: "not_found" } }, 404);
                const revise = invocation.tool_name === "authoring.draft.revise";
                json(response, {
                    schema_version: "agent-runtime.v1",
                    receipt_id: revise ? "tool_receipt_phase5_revise" : "tool_receipt_phase5_get",
                    invocation_id: invocation.invocation_id,
                    tool_name: invocation.tool_name,
                    args_hash: invocation.args_hash,
                    status: "succeeded", replay_policy: "safe",
                    effect_committed: revise, termination_eligible: revise,
                    result: revise ? { draft_id: draftId, new_revision: 1, content_hash: "b".repeat(64) } : {},
                    error_code: null, error_message_safe: null,
                    business_refs: [`authoring_draft:${draftId}:revision:${revise ? 1 : 0}`],
                    evidence_refs: ["validator:authoring:v1"], artifact_refs: [],
                    created_at: "2026-08-15T06:02:04.004000Z",
                });
                return;
            }
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/completions/verify") {
                const body = await jsonBody(request);
                completionCalls += 1;
                json(response, {
                    schema_version: "agent-runtime.v1",
                    completion_receipt_id: "completion_receipt_phase5_authoring",
                    verification_id: body.verification_id,
                    request_hash: body.request_hash,
                    run_id: body.run_id,
                    completion_kind: "authoring_revision_v1",
                    qualified: true,
                    tool_receipt_refs: ["tool_receipt_phase5_revise"],
                    model_receipt_refs: [],
                    business_refs: [`authoring_draft:${draftId}:revision:1`],
                    validation_refs: ["validator:authoring:v1"], failure_codes: [],
                    created_at: "2026-08-15T06:02:05.004000Z",
                });
                return;
            }
            json(response, { error: "not_found" }, 404);
        })().catch((error) => json(response, { error: error instanceof Error ? error.message : String(error) }, 500));
    });
    await new Promise((resolve) => gateway.listen(0, "127.0.0.1", resolve));
    const address = gateway.address();
    if (address === null || typeof address === "string")
        throw new Error("gateway address unavailable");
    const schema = `agent_runtime_phase5_${process.pid}_${randomUUID().replaceAll("-", "")}`;
    const config = {
        enabled: true, host: "127.0.0.1", port: 8091,
        serviceToken: "node-service-token-at-least-32-characters",
        pythonGatewayUrl: `http://127.0.0.1:${address.port}`,
        pythonServiceToken: serviceToken, pgDsn: PG_DSN, pgDsnSource: "environment", pgSchema: schema, pgPoolMax: 4,
        leaseTtlMs: 30_000, leaseHeartbeatMs: 10_000, testOnlyEffectProbeEnabled: false,
    };
    const service = new AgentRuntimeService(config);
    const admin = new Pool({ connectionString: PG_DSN, max: 1 });
    try {
        await service.initialize();
        await service.createSession("session-phase5-authoring");
        const prepareBody = {
            run_id: "run-phase5-authoring", session_id: "session-phase5-authoring",
            initial_messages: [{ role: "user", content: "修改名称和说明，但不要发布", timestamp: 1_723_597_444_123 }],
            initial_grant_id: "grant-phase5-authoring", prepare_request_id: "prepare-phase5-authoring",
        };
        const prepared = await service.prepare(prepareBody, "2026-08-15T07:02:03.004000Z");
        await service.start(prepared.run_id, prepared.attempt_id, prepared.initial_grant_id, grantToken, "2026-08-15T07:02:03.004000Z");
        let lookup = await service.lookupRun(prepared.run_id);
        for (let attempt = 0; attempt < 400 && lookup.engine_state !== "terminal"; attempt++) {
            await new Promise((resolve) => setTimeout(resolve, 5));
            lookup = await service.lookupRun(prepared.run_id);
        }
        assert.equal(lookup.terminal_outcome, "succeeded", JSON.stringify({ lookup, invocations, completionCalls }));
        assert.deepEqual(invocations.map((item) => item.tool_name), ["authoring.draft.get", "authoring.draft.revise"]);
        assert.equal(invocations[1]?.tool_batch_size, 1);
        assert.ok(completionCalls >= 2);
    }
    finally {
        await service.close();
        await admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await admin.end();
        await new Promise((resolve, reject) => gateway.close((error) => error === undefined ? resolve() : reject(error)));
    }
});
//# sourceMappingURL=agent-runtime-phase5-authoring-service.test.js.map