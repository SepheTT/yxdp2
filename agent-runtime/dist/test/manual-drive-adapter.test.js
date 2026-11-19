import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo, } from "@earendil-works/pi-agent-core";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { canonicalDomainHash, canonicalSha256, readRuntimeConstants, uuidV5 } from "../contracts.js";
import { HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, Phase2ManualDriveAdapter, } from "../runtime/manual-drive-adapter.js";
const ATTEMPT_ID = "0198b0e4-1b40-7000-8000-000000000001";
const CREATED_AT = "2026-08-15T01:02:03.004000Z";
const GRANT_EXPIRES_AT = "2026-08-15T02:02:03.004000Z";
function finalizationReceipt(runId, attemptId) {
    return {
        schema_version: "agent-runtime.v1",
        receipt_id: `assistant-finalization-${runId}`,
        request_id: `request-${runId}`,
        request_hash: "a".repeat(64),
        run_id: runId,
        attempt_id: attemptId,
        finalization_kind: "generic_citation_audit",
        final_text: "HOST FINAL",
        final_text_hash: "b".repeat(64),
        artifact_projection_json: {},
        evidence_refs: [],
        tool_receipt_refs: [],
        model_receipt_refs: ["model-receipt"],
        created_at: CREATED_AT,
    };
}
async function exerciseManualAdapter(repository, sessionId) {
    const session = await repository.create({ id: sessionId });
    const faux = fauxProvider();
    faux.setResponses([fauxAssistantMessage("synthetic completed")]);
    const models = createModels();
    models.setProvider(faux.provider);
    let receiptReconciliationCalls = 0;
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        receiptReconciler: async () => {
            receiptReconciliationCalls += 1;
            throw new Error("assistant completion must not reconcile a tool receipt");
        },
    });
    const body = {
        run_id: "run-phase2-memory",
        session_id: sessionId,
        initial_messages: [
            {
                role: "user",
                content: [{ type: "text", text: "prepare without model effect" }],
                timestamp: 1_723_597_444_123,
            },
        ],
        initial_grant_id: "grant-phase2-memory",
        prepare_request_id: "prepare-phase2-memory",
    };
    try {
        const prepared = await adapter.prepare({
            body,
            grantExpiresAt: GRANT_EXPIRES_AT,
            attemptId: ATTEMPT_ID,
            createdAt: CREATED_AT,
        });
        assert.equal(faux.state.callCount, 0);
        assert.equal(prepared.prepare_request_hash, canonicalDomainHash("prepare_request_hash", body));
        assert.equal(prepared.pi_entry_ids.initial_message_entry_ids.length, 1);
        const metadata = await session.getRegister("op.meta", prepared.operation_id);
        const state = await session.getRegister("op.state", prepared.operation_id);
        assert.ok(metadata);
        assert.ok(state);
        if (metadata.value.intent.kind !== "run")
            throw new Error("expected run operation");
        assert.deepEqual({ ...metadata.value.intent.resumeData }, {
            "yxdp.run-binding.v1": {
                run_id: body.run_id,
                attempt_id: ATTEMPT_ID,
                prepare_request_id: body.prepare_request_id,
                prepare_request_hash: prepared.prepare_request_hash,
                initial_grant_id: body.initial_grant_id,
            },
        });
        const pendingBinding = await session.getRegister("pending.entry", prepared.pi_entry_ids.run_binding_entry_id);
        assert.ok(pendingBinding);
        assert.deepEqual(pendingBinding.value, {
            type: "custom",
            customType: "yxdp.run-binding.v1",
            payload: {
                schema_version: "agent-runtime.v1",
                custom_type: "yxdp.run-binding.v1",
                run_id: body.run_id,
                session_id: body.session_id,
                operation_id: prepared.operation_id,
                attempt_id: ATTEMPT_ID,
                prepare_request_id: body.prepare_request_id,
                prepare_request_hash: prepared.prepare_request_hash,
                initial_grant_id: body.initial_grant_id,
                created_at: CREATED_AT,
            },
        });
        assert.deepEqual(await session.getCustomFact(`yxdp.run/${body.run_id}`), {
            operation_id: prepared.operation_id,
            attempt_id: ATTEMPT_ID,
            current_grant_id: body.initial_grant_id,
            grant_expires_at: GRANT_EXPIRES_AT,
            resume_request_id: uuidV5(readRuntimeConstants().AGENT_RUNTIME_RESUME_NAMESPACE, `${body.run_id}:${ATTEMPT_ID}:${body.initial_grant_id}`),
            authorization_state: "prepared",
        });
        const driven = await adapter.drivePrepared(prepared.operation_id);
        if (!driven.ok)
            throw driven.error;
        assert.equal(driven.value.kind, "settled");
        assert.equal(driven.value.operationId, prepared.operation_id);
        if (driven.value.kind !== "settled")
            throw new Error("expected settled drive");
        assert.equal(driven.value.outcome.operation, "run");
        assert.equal(driven.value.outcome.runId, prepared.operation_id);
        assert.equal(driven.value.outcome.kind, "completed");
        assert.equal(faux.state.callCount, 1);
        assert.equal(receiptReconciliationCalls, 0);
        assert.equal(await session.getRegister("pending.entry", prepared.pi_entry_ids.run_binding_entry_id), undefined);
        assert.equal((await session.getEntry(prepared.pi_entry_ids.run_binding_entry_id))?.type, "custom");
    }
    finally {
        await adapter.close();
    }
}
test("manual-drive adapter persists run/grant carriers before any synthetic model effect", async () => {
    const repository = new MemorySessionRepo();
    try {
        await exerciseManualAdapter(repository, "session-phase2-memory");
    }
    finally {
        await repository.close();
    }
});
test("unknown web_search fails explicitly without finalizing a waiting run as completed", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-unknown-tool" });
    const faux = fauxProvider();
    faux.setResponses([fauxAssistantMessage([
            fauxToolCall("web_search", { query: "source" }),
        ], { stopReason: "toolUse" })]);
    const models = createModels();
    models.setProvider(faux.provider);
    let executions = 0;
    const adapter = await Phase2ManualDriveAdapter.create({
        session, models, model: faux.getModel(),
        tools: [{
                name: "web_fetch", label: "Fetch", description: "Fetch a known URL",
                parameters: Type.Object({ url: Type.String() }),
                execute: async () => { executions++; throw new Error("must not execute"); },
            }],
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-unknown-tool", session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "find source", timestamp: 1 }],
                initial_grant_id: "grant-unknown-tool", prepare_request_id: "prepare-unknown-tool",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        await assert.rejects(adapter.drivePrepared(prepared.operation_id), /agent_runtime_tool_unavailable/);
        assert.equal(faux.state.callCount, 1);
        assert.equal(executions, 0);
        const last = (await session.getRegister("lane.lastResult", "main"))?.value;
        assert.equal(last?.outcome, "failed");
        if (last?.outcome !== "failed")
            throw new Error("expected failed result");
        assert.equal(last.error.code, "agent_runtime_tool_unavailable");
        const terminals = await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1" });
        assert.equal(terminals.length, 1);
        const terminal = terminals[0];
        if (terminal?.type !== "custom")
            throw new Error("expected terminal entry");
        assert.equal(terminal.data.terminal_outcome, "failed");
        assert.equal(terminal.data.qualifying_completion_receipt_ref, null);
        assert.equal((await session.getRegister("lane.state", "main"))?.value.currentOperationId, null);
        assert.equal(await session.getRegister("op.state", prepared.operation_id), undefined);
        assert.equal(await session.getRegister("op.meta", prepared.operation_id), undefined);
        assert.equal(await session.getCustomFact("yxdp.run/run-unknown-tool"), undefined);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("deferred drive remains resumable without a terminal entry", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-deferred-drive" });
    const faux = fauxProvider();
    faux.setResponses([fauxAssistantMessage("completed after polling")]);
    const models = createModels();
    models.setProvider({
        ...faux.provider,
        streamSimple: (model, context, options) => faux.provider.streamSimple(model, context, { ...options, deferred: true }),
    });
    const adapter = await Phase2ManualDriveAdapter.create({
        session, models, model: faux.getModel(),
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-deferred", session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "deferred request", timestamp: 1 }],
                initial_grant_id: "grant-deferred", prepare_request_id: "prepare-deferred",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        const waiting = await adapter.drivePrepared(prepared.operation_id);
        if (!waiting.ok)
            throw waiting.error;
        assert.equal(waiting.value.kind, "waiting");
        if (waiting.value.kind !== "waiting")
            throw new Error("expected waiting");
        assert.equal(waiting.value.reason, "deferred");
        assert.equal((await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1" })).length, 0);
        assert.equal((await session.getRegister("lane.state", "main"))?.value.currentOperationId, prepared.operation_id);
        assert.ok(await session.getCustomFact("yxdp.run/run-deferred"));
        const completed = await adapter.drivePrepared(prepared.operation_id, true);
        if (!completed.ok)
            throw completed.error;
        assert.equal(completed.value.kind, "settled");
        assert.equal(faux.state.callCount, 1);
        assert.equal(faux.state.deferredFetchCount, 1);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("critical finalizer failure never commits the raw assistant candidate", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-phase6-finalizer-failure" });
    const faux = fauxProvider();
    faux.setResponses([fauxAssistantMessage("raw candidate must not commit")]);
    const models = createModels();
    models.setProvider(faux.provider);
    const finalizerFailure = new Error("agent_host_round_model_receipt_drift");
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async () => {
                throw finalizerFailure;
            },
            persistedFinalization: async () => undefined,
            verifyCompletion: async () => {
                throw new Error("completion verification must not run");
            },
            terminalMessage: () => {
                throw new Error("terminal projection must not run");
            },
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-phase6-finalizer-failure",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "finalize safely", timestamp: 1 }],
                initial_grant_id: "grant-phase6-finalizer-failure",
                prepare_request_id: "prepare-phase6-finalizer-failure",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        await assert.rejects(adapter.drivePrepared(prepared.operation_id), /AgentHarness storage or invariant fault/);
        const messages = await session.findEntries({ type: "message", order: "asc" });
        const assistants = messages.filter((entry) => entry.type === "message" && entry.message.role === "assistant");
        assert.equal(assistants.length, 0);
        assert.equal(JSON.stringify(messages).includes("raw candidate must not commit"), false);
        const terminals = await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1", order: "asc" });
        assert.equal(terminals.length, 1, JSON.stringify({
            entries: await session.findEntries({ order: "asc" }),
            laneState: await session.getRegister("lane.state", "main"),
            lastResult: await session.getRegister("lane.lastResult", "main"),
            operationState: await session.getRegister("op.state", prepared.operation_id),
        }));
        assert.equal(terminals[0]?.type, "custom");
        if (terminals[0]?.type !== "custom")
            throw new Error("expected terminal entry");
        assert.equal(terminals[0].data.terminal_outcome, "failed");
        const terminalLastResult = terminals[0].data.lane_last_result;
        assert.equal(terminalLastResult.error?.code, "agent_host_round_model_receipt_drift");
        const lastResult = await session.getRegister("lane.lastResult", "main");
        assert.equal(lastResult?.value.operationId, prepared.operation_id);
        assert.equal(lastResult?.value.outcome, "failed");
        assert.equal((await session.getRegister("lane.state", "main"))?.value.currentOperationId, null);
        assert.equal(await session.getRegister("op.meta", prepared.operation_id), undefined);
        assert.equal(await session.getRegister("op.state", prepared.operation_id), undefined);
        assert.equal(await session.getCustomFact("yxdp.run/run-phase6-finalizer-failure"), undefined);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
for (const kind of ["truncation", "format"])
    for (const repeated of [false, true])
        test(`isolated review ${kind} retries once without adopting the failed response: repeated=${repeated}`, async () => {
            const repository = new MemorySessionRepo();
            const session = await repository.create({ id: `review-truncation-${repeated}` });
            const faux = fauxProvider();
            const badReview = kind === "format"
                ? fauxAssistantMessage([], { stopReason: "error", errorMessage: "agent_review_incomplete:json_format_invalid" })
                : fauxAssistantMessage([fauxToolCall("document_source_quote", { action: "review" })], { stopReason: "length" });
            faux.setResponses([badReview, ...(repeated ? [badReview] : [
                    fauxAssistantMessage([fauxToolCall("document_source_quote", { action: "review" })], { stopReason: "toolUse" }),
                    fauxAssistantMessage("reviewed terminal"),
                ])]);
            const models = createModels();
            models.setProvider(faux.provider);
            let executed = 0;
            let finalized = 0;
            let final;
            const recovery = `[HOST_REVIEW_${kind === "format" ? "FORMAT" : "TRUNCATED"}_V1] sha256:${"a".repeat(64)}`;
            const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(),
                tools: [{ name: "document_source_quote", label: "QFO", description: "review",
                        parameters: Type.Object({ action: Type.String() }), execute: async () => {
                            executed++;
                            return { content: [{ type: "text", text: "review submitted" }], details: {}, terminate: false };
                        } }],
                noToolTerminalRecovery: { resolveFollowUp: async () => undefined },
                hostFinalizer: {
                    ...(kind === "format" ? { resolveReviewFormat: async () => recovery } : { resolveReviewTruncation: async () => recovery }),
                    finalizeAssistant: async (identity, text) => {
                        finalized++;
                        final = { ...finalizationReceipt(identity.run_id, identity.attempt_id), final_text: text };
                        return final;
                    },
                    persistedFinalization: async () => final,
                    verifyCompletion: async (identity, receipt, entryId) => ({
                        schema_version: "agent-runtime.v1", completion_receipt_id: "review-complete",
                        verification_id: "review-verified", request_hash: "c".repeat(64), run_id: identity.run_id,
                        completion_kind: "default_agent_turn_v1", qualified: true, tool_receipt_refs: [],
                        model_receipt_refs: receipt.model_receipt_refs, business_refs: [`entry:${entryId}`],
                        validation_refs: [`entry:${entryId}`], failure_codes: [], created_at: CREATED_AT,
                    }),
                    terminalMessage: (receipt) => fauxAssistantMessage(receipt.final_text),
                }, });
            try {
                const prepared = await adapter.prepare({ body: { run_id: `review-run-${repeated}`, session_id: session.metadata.id,
                        initial_messages: [{ role: "user", content: "review the source", timestamp: 1 }],
                        initial_grant_id: "review-grant", prepare_request_id: `review-prepare-${repeated}` }, grantExpiresAt: GRANT_EXPIRES_AT });
                if (repeated)
                    await assert.rejects(adapter.drivePrepared(prepared.operation_id), /storage or invariant fault/);
                else
                    assert.equal((await adapter.drivePrepared(prepared.operation_id)).ok, true);
                assert.equal(executed, repeated ? 0 : 1);
                assert.equal(finalized, repeated ? 0 : 1);
                assert.equal(faux.state.callCount, repeated ? 2 : 3);
                const markers = await session.findEntries({ type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE });
                assert.equal(markers.length, 1);
                const messages = await session.findEntries({ type: "message" });
                const adoptedCalls = messages.filter(e => e.type === "message" && e.message.role === "assistant"
                    && JSON.stringify(e.message.content).includes('"action":"review"'));
                assert.equal(adoptedCalls.length, repeated ? 0 : 1);
            }
            finally {
                await adapter.close();
                await repository.close();
            }
        });
for (const code of ["agent_review_output_truncated", "agent_review_incomplete:invalid_main_response"]) {
    test(`classified review failure closes one failed turn without recovery or completion: ${code}`, async () => {
        const repository = new MemorySessionRepo();
        const session = await repository.create({ id: `classified-${code}` });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage([], { stopReason: "error", errorMessage: code })]);
        const models = createModels();
        models.setProvider(faux.provider);
        let recovered = 0;
        let finalized = 0;
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(),
            noToolTerminalRecovery: { resolveFollowUp: async () => { recovered++; return "must not retry"; } },
            hostFinalizer: {
                resolveReviewTruncation: async () => { recovered++; return "must not retry"; },
                finalizeAssistant: async () => { finalized++; throw new Error("must not finalize"); },
                persistedFinalization: async () => undefined,
                verifyCompletion: async () => { throw new Error("must not qualify"); },
                terminalMessage: () => { throw new Error("must not publish"); },
            },
        });
        try {
            const prepared = await adapter.prepare({ body: { run_id: "classified-review-run", session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "review the source", timestamp: 1 }],
                    initial_grant_id: "review-grant", prepare_request_id: "classified-review-prepare" }, grantExpiresAt: GRANT_EXPIRES_AT });
            await adapter.drivePrepared(prepared.operation_id).catch(() => undefined);
            assert.equal(faux.state.callCount, 1);
            assert.equal(recovered, 0);
            assert.equal(finalized, 0);
            const terminals = await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1" });
            assert.equal(terminals.length, 1);
            const terminal = terminals[0];
            if (terminal?.type !== "custom")
                throw new Error("expected terminal");
            const data = terminal.data;
            assert.equal(data.terminal_outcome, "failed");
            assert.equal(data.qualifying_completion_receipt_ref, null);
            assert.equal(data.lane_last_result.error.code, code);
            assert.equal((await session.findEntries({ type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE })).length, 0);
        }
        finally {
            await adapter.close();
            await repository.close();
        }
    });
}
test("length-truncated assistant output fails before host finalization or commit", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-phase6-length-truncated" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage("truncated candidate must not commit", { stopReason: "length" }),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    let finalizationCalls = 0;
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async () => {
                finalizationCalls += 1;
                throw new Error("host finalization must not run");
            },
            persistedFinalization: async () => undefined,
            verifyCompletion: async () => {
                throw new Error("completion verification must not run");
            },
            terminalMessage: () => {
                throw new Error("terminal projection must not run");
            },
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-phase6-length-truncated",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "finish completely", timestamp: 1 }],
                initial_grant_id: "grant-phase6-length-truncated",
                prepare_request_id: "prepare-phase6-length-truncated",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        await assert.rejects(adapter.drivePrepared(prepared.operation_id), /AgentHarness storage or invariant fault/);
        assert.equal(finalizationCalls, 0);
        const messages = await session.findEntries({ type: "message", order: "asc" });
        assert.equal(messages.some((entry) => entry.type === "message" && entry.message.role === "assistant"), false);
        assert.equal(JSON.stringify(messages).includes("truncated candidate must not commit"), false);
        const terminals = await session.findEntries({
            type: "custom",
            customType: "yxdp.run-terminal.v1",
            order: "asc",
        });
        assert.equal(terminals.length, 1);
        assert.equal(terminals[0]?.type, "custom");
        if (terminals[0]?.type !== "custom")
            throw new Error("expected terminal entry");
        assert.equal(terminals[0].data.terminal_outcome, "failed");
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("rehydrating a faulted harness preserves the session and admits the next turn", async () => {
    const repository = new MemorySessionRepo();
    let session = await repository.create({ id: "session-length-truncated-next-turn" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage("truncated candidate must not commit", { stopReason: "length" }),
        fauxAssistantMessage("next turn candidate"),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    let receipt;
    const createAdapter = (currentSession) => Phase2ManualDriveAdapter.create({
        session: currentSession,
        models,
        model: faux.getModel(),
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async (identity, candidate) => {
                assert.equal(candidate, "next turn candidate");
                receipt = finalizationReceipt(identity.run_id, identity.attempt_id);
                return receipt;
            },
            persistedFinalization: async () => receipt,
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => ({
                schema_version: "agent-runtime.v1",
                completion_receipt_id: `completion-${identity.run_id}`,
                verification_id: `verification-${identity.run_id}`,
                request_hash: "c".repeat(64),
                run_id: identity.run_id,
                completion_kind: "default_agent_turn_v1",
                qualified: true,
                tool_receipt_refs: [],
                model_receipt_refs: finalization.model_receipt_refs,
                business_refs: [`entry:${finalAssistantEntryId}`],
                validation_refs: [`entry:${finalAssistantEntryId}`],
                failure_codes: [],
                created_at: CREATED_AT,
            }),
            terminalMessage: (finalization) => ({
                role: "assistant",
                content: [{ type: "text", text: finalization.final_text }],
                timestamp: 2,
                responseId: finalization.receipt_id,
                provider: "host",
                model: "host-finalizer",
                api: "host-finalizer",
                usage: {
                    input: 0, output: 0, cacheRead: 0, cacheWrite: 0,
                    totalTokens: 0, cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
                },
                stopReason: "stop",
            }),
        },
    });
    let adapter = await createAdapter(session);
    try {
        const first = await adapter.prepare({
            body: {
                run_id: "run-length-truncated-first",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "first turn", timestamp: 1 }],
                initial_grant_id: "grant-length-truncated-first",
                prepare_request_id: "prepare-length-truncated-first",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        await assert.rejects(adapter.drivePrepared(first.operation_id), /AgentHarness storage or invariant fault/);
        await adapter.close();
        session = await repository.open(session.metadata);
        adapter = await createAdapter(session);
        const second = await adapter.prepare({
            body: {
                run_id: "run-after-length-truncated",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "second turn", timestamp: 3 }],
                initial_grant_id: "grant-after-length-truncated",
                prepare_request_id: "prepare-after-length-truncated",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        const completed = await adapter.drivePrepared(second.operation_id);
        if (!completed.ok)
            throw completed.error;
        assert.equal(completed.ok, true);
        assert.equal(completed.value.kind, "settled");
        if (completed.value.kind !== "settled")
            throw new Error("expected settled drive");
        assert.equal(completed.value.outcome.kind, "completed");
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("controlled no-tool terminal gets one durable recovery prompt then fails without a fabricated stop", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-controlled-no-tool-recovery" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage("unreviewed draft must not commit"),
        fauxAssistantMessage("second unreviewed draft must not commit"),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    const followUp = "[yxdp-controlled-terminal-recovery/v1] Call exactly one currently allowed terminal action.";
    let receipt;
    let finalizationCalls = 0;
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        noToolTerminalRecovery: { followUp },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async (identity, candidate) => {
                finalizationCalls += 1;
                assert.equal(candidate, "second unreviewed draft must not commit");
                const finalized = {
                    ...finalizationReceipt(identity.run_id, identity.attempt_id),
                    finalization_kind: "default_agent_controlled_protocol_incomplete_v1",
                    final_text: "受控资料任务未由模型提交合法终态动作。",
                };
                receipt = finalized;
                return finalized;
            },
            persistedFinalization: async () => receipt,
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => ({
                schema_version: "agent-runtime.v1",
                completion_receipt_id: "completion-controlled-no-tool-recovery",
                verification_id: "verification-controlled-no-tool-recovery",
                request_hash: "c".repeat(64),
                run_id: identity.run_id,
                completion_kind: "default_agent_turn_v1",
                qualified: false,
                tool_receipt_refs: [],
                model_receipt_refs: finalization.model_receipt_refs,
                business_refs: [`entry:${finalAssistantEntryId}`],
                validation_refs: [`entry:${finalAssistantEntryId}`],
                failure_codes: ["provider_stop_without_terminal_action"],
                created_at: CREATED_AT,
            }),
            terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, { responseId: finalization.receipt_id, timestamp: 1 }),
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-controlled-no-tool-recovery",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "use the controlled terminal action", timestamp: 1 }],
                initial_grant_id: "grant-controlled-no-tool-recovery",
                prepare_request_id: "prepare-controlled-no-tool-recovery",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        assert.equal(faux.state.callCount, 2);
        assert.equal(finalizationCalls, 1);
        const messages = await session.findEntries({ type: "message", order: "asc" });
        const recoveryPrompts = messages.filter((entry) => (entry.type === "message" && entry.message.role === "user" && entry.message.content === followUp));
        assert.equal(recoveryPrompts.length, 1);
        const recoveryMarkers = await session.findEntries({
            type: "custom", customType: HOST_NO_TOOL_RECOVERY_CUSTOM_TYPE, order: "asc",
        });
        assert.equal(recoveryMarkers.length, 1);
        assert.equal(recoveryMarkers[0]?.type, "custom");
        if (recoveryMarkers[0]?.type !== "custom")
            throw new Error("expected recovery marker");
        assert.equal(recoveryMarkers[0].data.run_id, prepared.run_id);
        assert.equal(recoveryMarkers[0].data.operation_id, prepared.operation_id);
        assert.equal(recoveryMarkers[0].data.content_hash, canonicalSha256(followUp));
        assert.ok(recoveryPrompts[0].seq > recoveryMarkers[0].seq);
        assert.equal(JSON.stringify(messages).includes('"action":"stop"'), false);
        assert.equal(JSON.stringify(messages).includes("unreviewed draft must not commit"), false);
        assert.equal(JSON.stringify(messages).includes("second unreviewed draft must not commit"), false);
        const terminals = await session.findEntries({
            type: "custom",
            customType: "yxdp.run-terminal.v1",
            order: "asc",
        });
        assert.equal(terminals.length, 1);
        assert.equal(terminals[0]?.type, "custom");
        if (terminals[0]?.type !== "custom")
            throw new Error("expected terminal entry");
        assert.equal(terminals[0].data.terminal_outcome, "failed");
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("stateful QFO multi-action response is rejected once before either action executes", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-qfo-batch-rejection" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage([
            fauxToolCall("document_source_quote", { action: "read", read_ref: "read:one", evidence_gap: "缺一" }),
            fauxToolCall("document_source_quote", { action: "find", literal_keyword: "另一处", evidence_gap: "缺二" }),
        ], { stopReason: "toolUse" }),
        fauxAssistantMessage("post-correction terminal"),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    let executions = 0;
    const tool = {
        name: "document_source_quote",
        label: "QFO",
        description: "stateful",
        parameters: Type.Object({ action: Type.String() }, { additionalProperties: true }),
        execute: async () => {
            executions += 1;
            return { content: [{ type: "text", text: "must not execute" }], details: {}, terminate: false };
        },
    };
    const recovery = "[HOST_QFO_ACTION_BATCH_REJECTED_V1] choose exactly one";
    let receipt;
    const adapter = await Phase2ManualDriveAdapter.create({
        session, models, model: faux.getModel(), tools: [tool],
        noToolTerminalRecovery: { followUp: "generic recovery must not replace batch recovery" },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            resolveControlledBatchRejection: async () => recovery,
            finalizeAssistant: async (identity, candidate) => {
                assert.equal(candidate, "post-correction terminal");
                receipt = { ...finalizationReceipt(identity.run_id, identity.attempt_id), final_text: candidate };
                return receipt;
            },
            persistedFinalization: async () => receipt,
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => ({
                schema_version: "agent-runtime.v1", completion_receipt_id: "completion-qfo-batch",
                verification_id: "verification-qfo-batch", request_hash: "e".repeat(64),
                run_id: identity.run_id, completion_kind: "default_agent_turn_v1", qualified: true,
                tool_receipt_refs: [], model_receipt_refs: finalization.model_receipt_refs,
                business_refs: [`entry:${finalAssistantEntryId}`], validation_refs: [`entry:${finalAssistantEntryId}`],
                failure_codes: [], created_at: CREATED_AT,
            }),
            terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, {
                responseId: finalization.receipt_id, timestamp: 1,
            }),
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-qfo-batch-rejection", session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "查资料", timestamp: 1 }],
                initial_grant_id: "grant-qfo-batch-rejection", prepare_request_id: "prepare-qfo-batch-rejection",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        assert.equal(executions, 0);
        assert.equal(faux.state.callCount, 2);
        const messages = await session.findEntries({ type: "message", order: "asc" });
        assert.equal(messages.filter((entry) => entry.type === "message" && entry.message.role === "user" && entry.message.content === recovery).length, 1);
        assert.equal(JSON.stringify(messages).includes("must not execute"), false);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("composable completion preflight can recover more than once without committing either draft", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-repeatable-completion-preflight" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage("first source-dependent draft"),
        fauxAssistantMessage("second mixed draft"),
        fauxAssistantMessage("final independently approved text"),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    let recoveryCalls = 0;
    let receipt;
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        noToolTerminalRecovery: {
            repeatable: true,
            maxRecoveries: 2,
            resolveFollowUp: async (_identity, candidate) => {
                recoveryCalls += 1;
                return `[HOST_COMPLETION_PREFLIGHT_V1]\n${JSON.stringify({ recoveryCalls, candidate })}`;
            },
        },
        hostFinalizer: {
            beforeModelRequest: async () => undefined,
            finalizeAssistant: async (identity, candidate) => {
                assert.equal(candidate, "final independently approved text");
                const finalized = {
                    ...finalizationReceipt(identity.run_id, identity.attempt_id),
                    finalization_kind: "default_agent_composable_ordinary_v2",
                    final_text: candidate,
                };
                receipt = finalized;
                return finalized;
            },
            persistedFinalization: async () => receipt,
            verifyCompletion: async (identity, finalization, finalAssistantEntryId) => ({
                schema_version: "agent-runtime.v1",
                completion_receipt_id: "completion-repeatable-preflight",
                verification_id: "verification-repeatable-preflight",
                request_hash: "d".repeat(64),
                run_id: identity.run_id,
                completion_kind: "default_agent_turn_v1",
                qualified: true,
                tool_receipt_refs: [],
                model_receipt_refs: finalization.model_receipt_refs,
                business_refs: [`entry:${finalAssistantEntryId}`],
                validation_refs: [`entry:${finalAssistantEntryId}`],
                failure_codes: [],
                created_at: CREATED_AT,
            }),
            terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, { responseId: finalization.receipt_id, timestamp: 1 }),
        },
    });
    try {
        const prepared = await adapter.prepare({
            body: {
                run_id: "run-repeatable-completion-preflight",
                session_id: session.metadata.id,
                initial_messages: [{ role: "user", content: "mixed task", timestamp: 1 }],
                initial_grant_id: "grant-repeatable-completion-preflight",
                prepare_request_id: "prepare-repeatable-completion-preflight",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        assert.equal(recoveryCalls, 2);
        const assistantEntries = (await session.findEntries({ type: "message", order: "asc" }))
            .filter((entry) => entry.type === "message" && entry.message.role === "assistant");
        const publicAssistant = JSON.stringify(assistantEntries);
        assert.equal(publicAssistant.includes("first source-dependent draft"), false);
        assert.equal(publicAssistant.includes("second mixed draft"), false);
        assert.equal(publicAssistant.includes("final independently approved text"), true);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("post-Harness finalization failures persist one failed terminal and clear durable ownership", async () => {
    for (const failurePoint of ["persistedFinalization", "verifyCompletion"]) {
        const repository = new MemorySessionRepo();
        const session = await repository.create({ id: `session-phase6-${failurePoint}` });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage(`raw candidate ${failurePoint}`)]);
        const models = createModels();
        models.setProvider(faux.provider);
        let receipt;
        const calls = { finalizeAssistant: 0, persistedFinalization: 0, verifyCompletion: 0 };
        const adapter = await Phase2ManualDriveAdapter.create({
            session,
            models,
            model: faux.getModel(),
            hostFinalizer: {
                beforeModelRequest: async () => undefined,
                finalizeAssistant: async (identity) => {
                    calls.finalizeAssistant += 1;
                    receipt = finalizationReceipt(identity.run_id, identity.attempt_id);
                    return receipt;
                },
                persistedFinalization: async () => {
                    calls.persistedFinalization += 1;
                    if (failurePoint === "persistedFinalization")
                        throw new Error("persisted finalization unavailable");
                    return receipt;
                },
                verifyCompletion: async () => {
                    calls.verifyCompletion += 1;
                    if (failurePoint === "verifyCompletion")
                        throw new Error("completion verification unavailable");
                    throw new Error("unexpected completion verification");
                },
                terminalMessage: (finalization) => fauxAssistantMessage(finalization.final_text, { responseId: finalization.receipt_id, timestamp: 1 }),
            },
        });
        const runId = `run-phase6-${failurePoint}`;
        try {
            const prepared = await adapter.prepare({
                body: {
                    run_id: runId,
                    session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "finish safely", timestamp: 1 }],
                    initial_grant_id: `grant-${failurePoint}`,
                    prepare_request_id: `prepare-${failurePoint}`,
                },
                grantExpiresAt: GRANT_EXPIRES_AT,
            });
            session.setCustomFact = async () => {
                throw new Error("non-atomic run fact cleanup must not be called");
            };
            const originalMutate = session.mutate.bind(session);
            let failTerminalCommit = failurePoint === "verifyCompletion";
            if (failTerminalCommit) {
                session.mutate = ((lane, mutation) => originalMutate(lane, (mutator) => mutation(new Proxy(mutator, {
                    get(target, property, receiver) {
                        if (property === "commit") {
                            return async (transaction) => {
                                const containsTerminal = transaction.writes.some((write) => (write.kind === "entry"
                                    && write.entry.type === "custom"
                                    && write.entry.customType === "yxdp.run-terminal.v1"));
                                if (containsTerminal && failTerminalCommit) {
                                    failTerminalCommit = false;
                                    throw new Error("injected terminal atomic commit failure");
                                }
                                return target.commit(transaction);
                            };
                        }
                        const value = Reflect.get(target, property, receiver);
                        return typeof value === "function" ? value.bind(target) : value;
                    },
                }))));
            }
            await assert.rejects(adapter.drivePrepared(prepared.operation_id), failurePoint === "verifyCompletion" ? /injected terminal atomic commit failure/ : /unavailable/);
            if (failurePoint === "verifyCompletion") {
                assert.equal((await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1" })).length, 0);
                assert.notEqual(await session.getCustomFact(`yxdp.run/${runId}`), undefined);
                session.mutate = originalMutate;
                const retried = await adapter.drivePrepared(prepared.operation_id);
                assert.equal(retried.ok, true);
            }
            const terminals = await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1", order: "asc" });
            assert.equal(terminals.length, 1, `${failurePoint}: exactly one terminal`);
            assert.equal(terminals[0]?.type, "custom");
            if (terminals[0]?.type !== "custom")
                throw new Error("expected terminal entry");
            assert.equal(terminals[0].data.terminal_outcome, "failed");
            const lastResult = await session.getRegister("lane.lastResult", "main");
            assert.equal(lastResult?.value.operationId, prepared.operation_id);
            assert.equal(lastResult?.value.outcome, "failed");
            assert.equal((await session.getRegister("lane.state", "main"))?.value.currentOperationId, null);
            assert.equal(await session.getRegister("op.meta", prepared.operation_id), undefined);
            assert.equal(await session.getRegister("op.state", prepared.operation_id), undefined);
            assert.equal(await session.getCustomFact(`yxdp.run/${runId}`), undefined);
            assert.equal(JSON.stringify(terminals).includes(`raw candidate ${failurePoint}`), false);
            assert.equal(calls.finalizeAssistant, 1);
            assert.equal(calls.persistedFinalization, 1);
            assert.equal(calls.verifyCompletion, failurePoint === "verifyCompletion" ? 1 : 0);
        }
        finally {
            await adapter.close();
            await repository.close();
        }
    }
});
test("manual-drive adapter rejects an empty prepare before parking a Harness operation", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-phase2-invalid" });
    const faux = fauxProvider();
    const models = createModels();
    models.setProvider(faux.provider);
    const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel() });
    try {
        await assert.rejects(adapter.prepare({
            body: {
                run_id: "run-phase2-invalid",
                session_id: session.metadata.id,
                initial_messages: [],
                initial_grant_id: "grant-phase2-invalid",
                prepare_request_id: "prepare-phase2-invalid",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        }), /agent_runtime_initial_messages_invalid/);
        assert.equal((await adapter.inspectExecution()).current, null);
        assert.equal(faux.state.callCount, 0);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("manual-drive adapter claims the prepare lane before its first await", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-phase2-concurrent" });
    const faux = fauxProvider();
    const models = createModels();
    models.setProvider(faux.provider);
    const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel() });
    const firstBody = {
        run_id: "run-phase2-concurrent-a",
        session_id: session.metadata.id,
        initial_messages: [{ role: "user", content: "first", timestamp: 1 }],
        initial_grant_id: "grant-phase2-concurrent-a",
        prepare_request_id: "prepare-phase2-concurrent-a",
    };
    try {
        const first = adapter.prepare({ body: firstBody, grantExpiresAt: GRANT_EXPIRES_AT });
        const second = adapter.prepare({
            body: {
                ...firstBody,
                run_id: "run-phase2-concurrent-b",
                initial_grant_id: "grant-phase2-concurrent-b",
                prepare_request_id: "prepare-phase2-concurrent-b",
            },
            grantExpiresAt: GRANT_EXPIRES_AT,
        });
        await assert.rejects(second, /agent_runtime_prepare_already_pending/);
        const prepared = await first;
        assert.equal(prepared.run_id, firstBody.run_id);
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
test("product reconciliation maps an unknown replay-never effect to suspended_manual", async () => {
    const repository = new MemorySessionRepo();
    const session = await repository.create({ id: "session-phase4-never" });
    const faux = fauxProvider();
    faux.setResponses([
        fauxAssistantMessage(fauxToolCall("unsafe.write", { value: "once" }), { stopReason: "toolUse" }),
    ]);
    const models = createModels();
    models.setProvider(faux.provider);
    const tool = {
        name: "unsafe.write",
        label: "Unsafe write",
        description: "Fixture write that must never be replayed.",
        parameters: Type.Object({ value: Type.String() }),
        replay: "never",
        execute: async () => new Promise(() => undefined),
    };
    const adapter = await Phase2ManualDriveAdapter.create({
        session,
        models,
        model: faux.getModel(),
        tools: [tool],
    });
    const prepared = await adapter.prepare({
        body: {
            run_id: "run-phase4-never",
            session_id: session.metadata.id,
            initial_messages: [{ role: "user", content: "write once", timestamp: 1 }],
            initial_grant_id: "grant-phase4-never",
            prepare_request_id: "prepare-phase4-never",
        },
        grantExpiresAt: GRANT_EXPIRES_AT,
    });
    await adapter.activateGrant(prepared.operation_id, prepared.initial_grant_id, GRANT_EXPIRES_AT);
    const harness = adapter.harness;
    const drive = harness.drive({ operationId: prepared.operation_id });
    drive.catch(() => undefined);
    try {
        for (let attempt = 0; attempt < 1_000; attempt++) {
            const action = await harness.peekAction();
            if (action?.kind === "tool.settlement")
                break;
            if (action !== undefined)
                await harness.executeAction();
            else
                await new Promise((resolve) => setImmediate(resolve));
        }
        assert.deepEqual(await adapter.reconciliationDisposition(prepared.operation_id), { kind: "suspended_manual" });
        await adapter.markControllerState(prepared.operation_id, "suspended_manual");
        assert.equal((await session.getCustomFact("yxdp.run/run-phase4-never")).authorization_state, "suspended_manual");
    }
    finally {
        await adapter.close();
        await repository.close();
    }
});
//# sourceMappingURL=manual-drive-adapter.test.js.map