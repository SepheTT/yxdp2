import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import test from "node:test";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { Pool } from "pg";
import { Type } from "typebox";
import { PostgresSessionRepository } from "../postgres/session-repo.js";
import { YxdpPythonToolGateway, } from "../providers/yxdp-python-tool-gateway.js";
import { Phase2ManualDriveAdapter, resolveTerminalToolInvocationIdentity, validateHostTerminalToolReceipt, validateReconciledTerminalToolReceiptIdentity, } from "../runtime/manual-drive-adapter.js";
import { runtimeProfilePolicy } from "../runtime/runtime-profile.js";
const PG_DSN = process.env.AGENT_RUNTIME_TEST_PG_DSN ?? process.env.PG_DSN ??
    "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review";
const SERVICE_TOKEN = "python-service-token-at-least-32-characters";
const GRANT_TOKEN = "G".repeat(43);
const CREATED_AT = "2026-08-29T01:02:03.004000Z";
const GRANT_EXPIRES_AT = "2099-08-29T02:02:03.004000Z";
const TOOL_NAME = "default_agent_kb_v2_finalize";
const INVOCATION_ID = "018f3d2e-8f00-7abc-8def-0123456789ab";
const OTHER_INVOCATION_ID = "018f3d2e-8f00-7abc-8def-0123456789ac";
const ARGS_HASH = "d".repeat(64);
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
function finalizationReceipt(runId, attemptId, toolReceipt) {
    return {
        schema_version: "agent-runtime.v1",
        receipt_id: `assistant-finalization-${runId}`,
        request_id: `request-${runId}`,
        request_hash: "a".repeat(64),
        run_id: runId,
        attempt_id: attemptId,
        finalization_kind: "default_agent_kb_v2",
        final_text: "HOST V2 FINAL",
        final_text_hash: "b".repeat(64),
        artifact_projection_json: {},
        evidence_refs: ["evidence:test"],
        tool_receipt_refs: [toolReceipt.receipt_id],
        model_receipt_refs: ["model-receipt-test"],
        created_at: CREATED_AT,
    };
}
function completionReceipt(runId, finalization, finalAssistantEntryId) {
    return {
        schema_version: "agent-runtime.v1",
        completion_receipt_id: `completion-${runId}`,
        verification_id: `verification-${runId}`,
        request_hash: "c".repeat(64),
        run_id: runId,
        completion_kind: "default_agent_turn_v1",
        qualified: true,
        tool_receipt_refs: [...finalization.tool_receipt_refs],
        model_receipt_refs: [...finalization.model_receipt_refs],
        business_refs: [`assistant_finalization:${finalization.receipt_id}`, `entry:${finalAssistantEntryId}`],
        validation_refs: ["validation:test"],
        failure_codes: [],
        created_at: CREATED_AT,
    };
}
function preparedFixture(sessionId) {
    return {
        run_id: "run-terminal-resolver",
        session_id: sessionId,
        operation_id: "operation-terminal-resolver",
        attempt_id: "attempt-terminal-resolver",
        prepare_request_id: "prepare-terminal-resolver",
        prepare_request_hash: "e".repeat(64),
        initial_grant_id: "grant-terminal-resolver",
        engine_state: "prepared",
        pi_entry_ids: {
            initial_message_entry_ids: ["message-terminal-resolver"],
            run_binding_entry_id: "binding-terminal-resolver",
        },
    };
}
function acceptanceData(prepared) {
    return {
        schema_version: "agent-runtime.v1",
        custom_type: "yxdp.tool-accepted.v1",
        run_id: prepared.run_id,
        attempt_id: prepared.attempt_id,
        invocation_id: INVOCATION_ID,
        tool_name: TOOL_NAME,
        args_hash: ARGS_HASH,
        status_url: `/internal/agent-runtime/v1/tool-invocations/${INVOCATION_ID}`,
        poll_after_ms: 500,
        deadline_at: "2026-08-29T01:32:03.123456Z",
    };
}
function receiptFixture(overrides = {}) {
    return {
        schema_version: "agent-runtime.v1",
        receipt_id: "tool-receipt-terminal-resolver",
        invocation_id: INVOCATION_ID,
        tool_name: TOOL_NAME,
        args_hash: ARGS_HASH,
        status: "succeeded",
        replay_policy: "safe",
        effect_committed: true,
        termination_eligible: true,
        result: { control: "terminate", terminal_reason: "default_agent_kb_v2" },
        error_code: null,
        error_message_safe: null,
        business_refs: ["default_agent_kb_v2:test"],
        evidence_refs: ["evidence:test"],
        artifact_refs: [],
        created_at: CREATED_AT,
        ...overrides,
    };
}
test("async 202 terminal acceptance leaf resolves invocation identity and finalizes durably", async () => {
    const schema = `agent_phase6_terminal_identity_${randomUUID().replaceAll("-", "")}`;
    const sessionId = `session-terminal-identity-${randomUUID()}`;
    const runId = `run-terminal-identity-${randomUUID()}`;
    const pool = new Pool({ connectionString: PG_DSN, max: 2 });
    const repository = new PostgresSessionRepository({ pool, schema });
    await repository.migrate();
    const session = await repository.create({ id: sessionId });
    let invocation;
    let toolReceipt;
    const gatewayCalls = [];
    const server = createServer((request, response) => {
        void (async () => {
            assert.equal(request.headers.authorization, `Bearer ${SERVICE_TOKEN}`);
            if (request.method === "POST" && request.url === "/internal/agent-runtime/v1/tools/invoke") {
                invocation = await jsonBody(request);
                gatewayCalls.push("invoke:202");
                const invocationId = String(invocation.invocation_id);
                toolReceipt = {
                    schema_version: "agent-runtime.v1",
                    receipt_id: `tool-receipt-${invocationId}`,
                    invocation_id: invocationId,
                    tool_name: TOOL_NAME,
                    args_hash: String(invocation.args_hash),
                    status: "succeeded",
                    replay_policy: "safe",
                    effect_committed: true,
                    termination_eligible: true,
                    result: {
                        control: "terminate",
                        terminal_reason: "default_agent_kb_v2",
                        output: "",
                    },
                    error_code: null,
                    error_message_safe: null,
                    business_refs: ["default_agent_kb_v2:test"],
                    evidence_refs: ["evidence:test"],
                    artifact_refs: [],
                    created_at: CREATED_AT,
                };
                json(response, {
                    schema_version: "agent-runtime.v1",
                    invocation_id: invocationId,
                    status: "accepted",
                    status_url: `/internal/agent-runtime/v1/tool-invocations/${invocationId}`,
                    poll_after_ms: 100,
                    deadline_at: GRANT_EXPIRES_AT,
                }, 202);
                return;
            }
            if (request.method === "GET" && request.url?.match(/^\/internal\/agent-runtime\/v1\/tool-invocations\/[0-9a-f-]+$/)) {
                gatewayCalls.push("poll:receipt");
                assert.ok(toolReceipt);
                json(response, toolReceipt);
                return;
            }
            if (request.method === "GET" && request.url?.includes("/receipt?")) {
                gatewayCalls.push("reconcile:receipt");
                assert.ok(toolReceipt);
                json(response, toolReceipt);
                return;
            }
            json(response, { detail: { code: "not_found" } }, 404);
        })().catch((error) => {
            json(response, { detail: { code: error instanceof Error ? error.message : String(error) } }, 500);
        });
    });
    await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
    const address = server.address();
    if (address === null || typeof address === "string")
        throw new Error("gateway address unavailable");
    const policy = runtimeProfilePolicy("default_agent_v1");
    const toolSpec = {
        name: TOOL_NAME,
        label: "Finalize claim-bound KB answer",
        description: "Finalize a validated claim-bound KB answer.",
        parameters: { type: "object", properties: {}, additionalProperties: false },
        owner: "python",
        execution_mode: "async_job",
        timeout_ms: 5_000,
        replay_policy: "safe",
        max_effect: "artifact_write",
    };
    const authorization = {
        current: {
            runId,
            sessionId,
            attemptId: "0198b0e4-1b40-7000-8000-000000000099",
            grantId: "grant-terminal-identity",
            grantToken: GRANT_TOKEN,
            grantExpiresAt: GRANT_EXPIRES_AT,
        },
    };
    const toolGateway = new YxdpPythonToolGateway({
        baseUrl: `http://127.0.0.1:${address.port}`,
        serviceToken: SERVICE_TOKEN,
        authorization: () => authorization.current,
        session,
        policy,
        toolSpecs: [toolSpec],
    });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage(fauxToolCall(TOOL_NAME, {}), { stopReason: "toolUse" }),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    const calls = { reconciler: 0, finalize: 0, completion: 0 };
    const reconciledInvocationIds = [];
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        tools: toolGateway.tools,
        receiptReconciler: async (invocationId, identity) => {
            calls.reconciler += 1;
            reconciledInvocationIds.push(invocationId);
            return toolGateway.reconcileInvocation(invocationId, identity);
        },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            persistedFinalization: async () => undefined,
            finalizeAssistant: async (identity) => {
                calls.finalize += 1;
                assert.ok(toolReceipt);
                return finalizationReceipt(identity.run_id, identity.attempt_id, toolReceipt);
            },
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => {
                calls.completion += 1;
                return completionReceipt(identity.run_id, finalization, finalAssistantEntryId);
            },
            terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, { responseId: finalization.receipt_id, timestamp: 1 }),
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: runId,
                session_id: sessionId,
                initial_messages: [{ role: "user", content: "Q4 fixture", timestamp: 1 }],
                initial_grant_id: authorization.current.grantId,
                prepare_request_id: "prepare-terminal-identity",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
            attemptId: authorization.current.attemptId,
            createdAt: CREATED_AT,
        });
        await adapter.activateGrant(prepared.operation_id, authorization.current.grantId, GRANT_EXPIRES_AT);
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        const acceptances = await session.findEntries({
            type: "custom",
            customType: "yxdp.tool-accepted.v1",
            order: "asc",
        });
        assert.equal(acceptances.length, 1);
        const acceptance = acceptances[0];
        assert.equal(acceptance?.type, "custom");
        if (acceptance?.type !== "custom")
            throw new Error("acceptance entry missing");
        assert.ok(invocation);
        assert.ok(toolReceipt);
        const lastResult = (await session.getRegister("lane.lastResult", "main"))?.value;
        const terminals = await session.findEntries({
            type: "custom",
            customType: "yxdp.run-terminal.v1",
            order: "asc",
        });
        assert.equal(terminals.length, 1);
        const terminal = terminals[0];
        assert.equal(terminal?.type, "custom");
        if (terminal?.type !== "custom")
            throw new Error("terminal entry missing");
        const terminalData = terminal.data;
        const assistants = (await session.findEntries({ type: "message", order: "asc" }))
            .filter((entry) => entry.type === "message" && entry.message.role === "assistant");
        const finalAssistant = assistants.find((entry) => (entry.type === "message" && entry.message.role === "assistant" &&
            entry.message.responseId === `assistant-finalization-${runId}`));
        assert.ok(finalAssistant);
        assert.equal(lastResult?.leafId, acceptance.id);
        assert.equal(lastResult?.outcome, "completed");
        assert.equal(lastResult?.runCompletion, "terminated_tools");
        assert.equal(acceptance.data.invocation_id, toolReceipt.invocation_id);
        assert.notEqual(acceptance.id, toolReceipt.invocation_id);
        assert.deepEqual(reconciledInvocationIds, [toolReceipt.invocation_id]);
        assert.equal(calls.reconciler, 1);
        assert.equal(calls.finalize, 1);
        assert.equal(calls.completion, 1);
        assert.equal(terminalData.terminal_outcome, "succeeded");
        assert.equal(terminalData.lane_last_result.leafId, acceptance.id);
        assert.equal(terminalData.lane_last_result.finalAssistantEntryId, finalAssistant.id);
        assert.equal(terminal.parentId, finalAssistant.id);
        assert.equal(terminalData.qualifying_completion_receipt_ref, `completion-${runId}`);
        assert.deepEqual(terminalData.committed_tool_receipt_refs, [toolReceipt.receipt_id]);
        assert.deepEqual(gatewayCalls, ["invoke:202", "poll:receipt", "reconcile:receipt"]);
        await adapter
            .finalizeRun(prepared.operation_id);
        assert.equal((await session.findEntries({
            type: "custom", customType: "yxdp.run-terminal.v1", order: "asc",
        })).length, 1);
        assert.equal(calls.reconciler, 1);
        assert.equal(calls.finalize, 1);
        assert.equal(calls.completion, 1);
        assert.equal((await session.findEntries({ type: "message", order: "asc" }))
            .filter((entry) => entry.type === "message" && entry.message.role === "assistant" &&
            entry.message.responseId === `assistant-finalization-${runId}`).length, 1);
    }
    finally {
        await adapter.close();
        await repository.close();
        await pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await pool.end();
        await new Promise((resolve, reject) => server.close((error) => error === undefined ? resolve() : reject(error)));
    }
});
test("terminal identity resolver accepts only canonical toolResult or exact host acceptance entries", async () => {
    const repository = new MemorySessionRepo();
    try {
        const session = await repository.create({ id: "session-terminal-resolver" });
        const prepared = preparedFixture(session.metadata.id);
        const validAcceptance = acceptanceData(prepared);
        const acceptanceId = await session.appendCustomEntry("yxdp.tool-accepted.v1", validAcceptance);
        const acceptanceLastResult = {
            kind: "run",
            operationId: prepared.operation_id,
            leafId: acceptanceId,
            outcome: "completed",
            runCompletion: "terminated_tools",
        };
        assert.deepEqual(await resolveTerminalToolInvocationIdentity(session, {
            leafId: acceptanceId,
            prepared,
            lastResult: acceptanceLastResult,
        }), {
            invocationId: INVOCATION_ID,
            source: "tool_acceptance",
            toolName: TOOL_NAME,
            argsHash: ARGS_HASH,
        });
        const invalidAcceptanceCases = [
            { name: "run_id mismatch", mutate: (value) => { value.run_id = "other-run"; } },
            { name: "attempt_id mismatch", mutate: (value) => { value.attempt_id = "other-attempt"; } },
            { name: "invocation_id missing", mutate: (value) => { delete value.invocation_id; } },
            { name: "invocation_id empty", mutate: (value) => { value.invocation_id = ""; } },
            { name: "invocation_id wrong type", mutate: (value) => { value.invocation_id = 7; } },
            { name: "tool_name missing", mutate: (value) => { delete value.tool_name; } },
            { name: "args_hash invalid", mutate: (value) => { value.args_hash = "abc"; } },
            { name: "status_url outside internal path", mutate: (value) => { value.status_url = "https://example.invalid/status"; } },
            { name: "status_url invocation mismatch", mutate: (value) => {
                    value.status_url = `/internal/agent-runtime/v1/tool-invocations/${OTHER_INVOCATION_ID}`;
                } },
            { name: "poll_after_ms too small", mutate: (value) => { value.poll_after_ms = 99; } },
            { name: "poll_after_ms not integer", mutate: (value) => { value.poll_after_ms = 500.5; } },
            { name: "deadline_at invalid calendar time", mutate: (value) => {
                    value.deadline_at = "2026-02-30T25:61:61.123456Z";
                } },
            { name: "unknown custom type", customType: "yxdp.unknown.v1", mutate: () => undefined },
            { name: "unknown extra field", mutate: (value) => { value.metadata = { source: "model" }; } },
        ];
        for (const fixture of invalidAcceptanceCases) {
            const value = acceptanceData(prepared);
            fixture.mutate(value);
            const leafId = await session.appendCustomEntry(fixture.customType ?? "yxdp.tool-accepted.v1", value);
            await assert.rejects(resolveTerminalToolInvocationIdentity(session, {
                leafId,
                prepared,
                lastResult: { ...acceptanceLastResult, leafId },
            }), /agent_terminal_tool_invocation_identity_invalid/, fixture.name);
        }
        async function appendToolResult(details) {
            const id = session.idGenerator.next();
            await session.mutate("main", (mutator) => mutator.commit({
                writes: [{
                        kind: "entry",
                        entry: {
                            id,
                            parentId: null,
                            type: "message",
                            message: {
                                role: "toolResult",
                                toolCallId: "call-terminal-resolver",
                                toolName: TOOL_NAME,
                                content: [{ type: "text", text: "safe result" }],
                                ...(details === undefined ? {} : { details }),
                                isError: false,
                                timestamp: 1,
                            },
                        },
                    }],
            }));
            return id;
        }
        const toolResultWithoutDetails = await appendToolResult();
        assert.deepEqual(await resolveTerminalToolInvocationIdentity(session, {
            leafId: toolResultWithoutDetails,
            prepared,
            lastResult: { ...acceptanceLastResult, leafId: toolResultWithoutDetails },
        }), { invocationId: toolResultWithoutDetails, source: "tool_result" });
        const canonicalToolResultId = session.idGenerator.next();
        await session.mutate("main", (mutator) => mutator.commit({
            writes: [{
                    kind: "entry",
                    entry: {
                        id: canonicalToolResultId,
                        parentId: null,
                        type: "message",
                        message: {
                            role: "toolResult",
                            toolCallId: "call-terminal-resolver-canonical",
                            toolName: TOOL_NAME,
                            content: [{ type: "text", text: "safe result" }],
                            details: { invocation_id: canonicalToolResultId },
                            isError: false,
                            timestamp: 1,
                        },
                    },
                }],
        }));
        assert.deepEqual(await resolveTerminalToolInvocationIdentity(session, {
            leafId: canonicalToolResultId,
            prepared,
            lastResult: { ...acceptanceLastResult, leafId: canonicalToolResultId },
        }), { invocationId: canonicalToolResultId, source: "tool_result" });
        for (const details of [
            { invocation_id: OTHER_INVOCATION_ID },
            { invocation_id: "" },
            { invocation_id: 7 },
            ["not", "an", "object"],
            null,
        ]) {
            const leafId = await appendToolResult(details);
            await assert.rejects(resolveTerminalToolInvocationIdentity(session, {
                leafId,
                prepared,
                lastResult: { ...acceptanceLastResult, leafId },
            }), /agent_terminal_tool_invocation_identity_invalid/);
        }
    }
    finally {
        await repository.close();
    }
});
test("reconciled receipt must match run attempt invocation tool and args identities", async () => {
    const repository = new MemorySessionRepo();
    try {
        const session = await repository.create({ id: "session-terminal-receipt-identity" });
        const prepared = preparedFixture(session.metadata.id);
        const identity = {
            invocationId: INVOCATION_ID,
            source: "tool_acceptance",
            toolName: TOOL_NAME,
            argsHash: ARGS_HASH,
        };
        const receipt = receiptFixture();
        const fact = {
            run_id: prepared.run_id,
            attempt_id: prepared.attempt_id,
            invocation_id: receipt.invocation_id,
            tool_receipt_ref: receipt.receipt_id,
            tool_name: receipt.tool_name,
            args_hash: receipt.args_hash,
            status: receipt.status,
            effect_committed: receipt.effect_committed,
            termination_eligible: receipt.termination_eligible,
            business_refs: receipt.business_refs,
        };
        await session.setCustomFact(`yxdp.tool-receipt/${INVOCATION_ID}`, fact);
        await validateReconciledTerminalToolReceiptIdentity(session, prepared, identity, receipt);
        const receiptCases = [
            { name: "receipt invocation mismatch", receipt: receiptFixture({ invocation_id: OTHER_INVOCATION_ID }) },
            { name: "receipt tool mismatch", receipt: receiptFixture({ tool_name: "other_tool" }) },
            { name: "receipt args mismatch", receipt: receiptFixture({ args_hash: "f".repeat(64) }) },
        ];
        for (const fixture of receiptCases) {
            await assert.rejects(validateReconciledTerminalToolReceiptIdentity(session, prepared, identity, fixture.receipt), /agent_terminal_tool_receipt_identity_invalid/, fixture.name);
        }
        for (const [name, factPatch] of [
            ["fact run mismatch", { run_id: "other-run" }],
            ["fact attempt mismatch", { attempt_id: "other-attempt" }],
            ["fact receipt mismatch", { tool_receipt_ref: "other-receipt" }],
        ]) {
            await session.setCustomFact(`yxdp.tool-receipt/${INVOCATION_ID}`, { ...fact, ...factPatch });
            await assert.rejects(validateReconciledTerminalToolReceiptIdentity(session, prepared, identity, receipt), /agent_terminal_tool_receipt_identity_invalid/, name);
        }
    }
    finally {
        await repository.close();
    }
});
test("host terminal receipt accepts only committed eligible supported terminal controls", () => {
    assert.doesNotThrow(() => validateHostTerminalToolReceipt(receiptFixture()));
    assert.doesNotThrow(() => validateHostTerminalToolReceipt(receiptFixture({
        result: { control: "request_user_selection" },
    })));
    for (const receipt of [
        receiptFixture({ status: "failed" }),
        receiptFixture({ status: "rejected" }),
        receiptFixture({ status: "cancelled" }),
        receiptFixture({ effect_committed: false }),
        receiptFixture({ termination_eligible: false }),
        receiptFixture({ result: { control: "continue" } }),
    ]) {
        assert.throws(() => validateHostTerminalToolReceipt(receipt), /agent_finalizer_terminal_tool_receipt_invalid/);
    }
});
test("malformed terminal acceptance fails before reconciliation or persistent finalization", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-terminal-invalid-run" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage(fauxToolCall(TOOL_NAME, {}), { stopReason: "toolUse" }),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    const calls = { reconciler: 0, finalizer: 0, completion: 0 };
    const tool = {
        name: TOOL_NAME,
        label: "Async terminal fixture",
        description: "Persist a corrupted acceptance leaf before returning a terminal result.",
        parameters: Type.Object({}, { additionalProperties: false }),
        replay: "safe",
        execute: async (_toolCallId, _args, _signal, _onUpdate, _context, invocation) => {
            await session.appendCustomEntry("yxdp.tool-accepted.v1", {
                ...acceptanceData({
                    ...preparedFixture(session.metadata.id),
                    run_id: "wrong-run",
                    attempt_id: "0198b0e4-1b40-7000-8000-000000000077",
                }),
                invocation_id: invocation.invocationId,
                status_url: `/internal/agent-runtime/v1/tool-invocations/${invocation.invocationId}`,
            });
            return {
                content: [{ type: "text", text: "host terminal" }],
                details: { invocation_id: invocation.invocationId },
                terminate: true,
            };
        },
    };
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        tools: [tool],
        receiptReconciler: async () => {
            calls.reconciler += 1;
            throw new Error("reconciler must not run");
        },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            persistedFinalization: async () => {
                calls.finalizer += 1;
                return undefined;
            },
            finalizeAssistant: async () => {
                calls.finalizer += 1;
                throw new Error("persistent finalizer must not run");
            },
            verifyCompletion: async () => {
                calls.completion += 1;
                throw new Error("completion must not run");
            },
            terminalMessage: () => {
                throw new Error("terminal message must not run");
            },
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-terminal-invalid-run",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "invalid run fixture", timestamp: 1 }],
                initial_grant_id: "grant-terminal-invalid-run",
                prepare_request_id: "prepare-terminal-invalid-run",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
            attemptId: "0198b0e4-1b40-7000-8000-000000000077",
            createdAt: CREATED_AT,
        });
        await adapter.activateGrant(prepared.operation_id, prepared.initial_grant_id, GRANT_EXPIRES_AT);
        await assert.rejects(adapter.drivePrepared(prepared.operation_id), /agent_terminal_tool_invocation_identity_invalid/);
        assert.deepEqual(calls, { reconciler: 0, finalizer: 0, completion: 0 });
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("persisted acceptance resolves after PostgreSQL session recovery without history scanning", async () => {
    const schema = `agent_phase6_terminal_recovery_${randomUUID().replaceAll("-", "")}`;
    const pool = new Pool({ connectionString: PG_DSN, max: 2 });
    const firstRepository = new PostgresSessionRepository({ pool, schema });
    await firstRepository.migrate();
    const firstSession = await firstRepository.create({ id: `session-terminal-recovery-${randomUUID()}` });
    const metadata = firstSession.metadata;
    const prepared = preparedFixture(metadata.id);
    const acceptanceId = await firstSession.appendCustomEntry("yxdp.tool-accepted.v1", acceptanceData(prepared));
    await firstRepository.close();
    const recoveredRepository = new PostgresSessionRepository({ pool, schema });
    const recoveredSession = await recoveredRepository.open(metadata);
    try {
        const identity = await resolveTerminalToolInvocationIdentity(recoveredSession, {
            leafId: acceptanceId,
            prepared,
            lastResult: {
                kind: "run",
                operationId: prepared.operation_id,
                leafId: acceptanceId,
                outcome: "completed",
                runCompletion: "terminated_tools",
            },
        });
        assert.deepEqual(identity, {
            invocationId: INVOCATION_ID,
            source: "tool_acceptance",
            toolName: TOOL_NAME,
            argsHash: ARGS_HASH,
        });
        const receipt = receiptFixture();
        await recoveredSession.setCustomFact(`yxdp.tool-receipt/${INVOCATION_ID}`, {
            run_id: prepared.run_id,
            attempt_id: prepared.attempt_id,
            invocation_id: receipt.invocation_id,
            tool_receipt_ref: receipt.receipt_id,
            tool_name: receipt.tool_name,
            args_hash: receipt.args_hash,
            status: receipt.status,
            effect_committed: receipt.effect_committed,
            termination_eligible: receipt.termination_eligible,
            business_refs: receipt.business_refs,
        });
        await validateReconciledTerminalToolReceiptIdentity(recoveredSession, prepared, identity, receipt);
        assert.equal((await recoveredSession.findEntries({
            type: "custom", customType: "yxdp.tool-accepted.v1", order: "asc",
        })).length, 1);
    }
    finally {
        await recoveredRepository.close();
        await pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
        await pool.end();
    }
});
test("async nonterminal acceptance continues to the final assistant path", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-async-nonterminal" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage(fauxToolCall("async.read", {}), { stopReason: "toolUse" }),
        fauxAssistantMessage("model candidate after async read"),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    const calls = { finalize: 0, persisted: 0, completion: 0, reconciler: 0 };
    let persisted;
    const tool = {
        name: "async.read",
        label: "Async read",
        description: "Persist an acceptance audit and continue the model round.",
        parameters: Type.Object({}, { additionalProperties: false }),
        replay: "safe",
        execute: async (_toolCallId, _args, _signal, _onUpdate, _context, invocation) => {
            const prepared = preparedFixture(session.metadata.id);
            await session.appendCustomEntry("yxdp.tool-accepted.v1", {
                ...acceptanceData(prepared),
                run_id: "run-async-nonterminal",
                attempt_id: "0198b0e4-1b40-7000-8000-000000000088",
                invocation_id: invocation.invocationId,
                tool_name: "async.read",
                status_url: `/internal/agent-runtime/v1/tool-invocations/${invocation.invocationId}`,
            });
            return {
                content: [{ type: "text", text: "read completed" }],
                details: { invocation_id: invocation.invocationId, host_control: "continue" },
                terminate: false,
            };
        },
    };
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        tools: [tool],
        receiptReconciler: async () => {
            calls.reconciler += 1;
            throw new Error("assistant completion must not reconcile terminal receipt");
        },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async (identity) => {
                calls.finalize += 1;
                persisted = {
                    ...finalizationReceipt(identity.run_id, identity.attempt_id, receiptFixture()),
                    finalization_kind: "generic_citation_audit",
                    final_text: "HOST GENERIC FINAL",
                    tool_receipt_refs: [],
                };
                return persisted;
            },
            persistedFinalization: async () => {
                calls.persisted += 1;
                return persisted;
            },
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => {
                calls.completion += 1;
                return completionReceipt(identity.run_id, finalization, finalAssistantEntryId);
            },
            terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, { responseId: finalization.receipt_id, timestamp: 1 }),
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-async-nonterminal",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "continue after read", timestamp: 1 }],
                initial_grant_id: "grant-async-nonterminal",
                prepare_request_id: "prepare-async-nonterminal",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
            attemptId: "0198b0e4-1b40-7000-8000-000000000088",
            createdAt: CREATED_AT,
        });
        await adapter.activateGrant(prepared.operation_id, prepared.initial_grant_id, GRANT_EXPIRES_AT);
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        const lastResult = (await session.getRegister("lane.lastResult", "main"))?.value;
        assert.equal(lastResult?.outcome, "completed");
        assert.equal(lastResult?.runCompletion, "assistant");
        assert.equal(faux.state.callCount, 2);
        assert.deepEqual(calls, { finalize: 1, persisted: 1, completion: 1, reconciler: 0 });
        const terminals = await session.findEntries({
            type: "custom", customType: "yxdp.run-terminal.v1", order: "asc",
        });
        assert.equal(terminals.length, 1);
        assert.equal(terminals[0]?.type, "custom");
        if (terminals[0]?.type !== "custom")
            throw new Error("terminal entry missing");
        assert.equal(terminals[0].data.terminal_outcome, "succeeded");
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
//# sourceMappingURL=agent-runtime-terminal-identity.test.js.map