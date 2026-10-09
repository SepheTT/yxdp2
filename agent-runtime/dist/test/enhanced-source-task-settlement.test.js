import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
const fixture = JSON.parse(readFileSync(new URL("../../../backend/tests/fixtures/deep_retrieval_partial_tasks.json", import.meta.url), "utf8"));
for (const hasTasks of [true, false])
    test(`Q11 closed_goal_replay terminates and preserves partial text and tasks: ${hasTasks}`, async () => {
        const repo = new MemorySessionRepo();
        const session = await repo.create({ id: `q11-partial-${hasTasks}` });
        const faux = fauxProvider();
        const row = fixture.tools.at(-1);
        assert.equal(row.result_json.status, "parent_uncertain");
        assert.equal(row.result_json.parent_decision.reported_decision, "continue");
        assert.equal(row.result_json.parent_decision.host_limit_reason, "closed_goal_replay");
        faux.setResponses([fauxAssistantMessage([
                fauxToolCall("document_source_quote", { action: "completion_review", boundary_decision: "continue",
                    continuation: row.result_json.parent_decision.continuation }),
            ], { stopReason: "toolUse" })]);
        const models = createModels();
        models.setProvider(faux.provider);
        let final;
        let verified = false;
        const runId = `q11-run-${hasTasks}`;
        const tasksKey = `yxdp.tasks/${runId}`;
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(),
            tools: [{ name: "document_source_quote", label: "QFO", description: "Parent review",
                    parameters: Type.Object({ action: Type.String() }, { additionalProperties: true }),
                    execute: async (_id, _args, _signal, _onUpdate, _context, invocation) => ({
                        content: [{ type: "text", text: JSON.stringify(row.result_json) }],
                        details: { invocation_id: invocation.invocationId }, terminate: true,
                    }),
                }],
            receiptReconciler: async (invocationId) => ({ toolReceipt: {
                    schema_version: "agent-runtime.v1", invocation_id: invocationId, receipt_id: row.receipt_id,
                    tool_name: row.tool_name, args_hash: "a".repeat(64), status: "succeeded", replay_policy: "safe",
                    effect_committed: true, termination_eligible: true, result: row.result_json,
                    error_code: null, error_message_safe: null, business_refs: [], evidence_refs: [], artifact_refs: [],
                    created_at: "2026-10-09T20:30:13.000000Z",
                } }),
            hostFinalizer: {
                persistedFinalization: async () => final,
                finalizeAssistant: async (identity, candidate) => {
                    assert.equal(candidate, "");
                    final = { ...fixture.finalizers[0], schema_version: "agent-runtime.v1", run_id: identity.run_id,
                        attempt_id: identity.attempt_id, request_id: "q11-finalize", request_hash: "b".repeat(64),
                        evidence_refs: [], created_at: "2026-10-09T20:30:13.000000Z" };
                    return final;
                },
                verifyCompletion: async (identity, receipt, entryId) => {
                    verified = true;
                    const tasks = await session.getCustomFact(tasksKey);
                    assert.deepEqual(tasks, hasTasks ? fixture.task_state.value : undefined);
                    const entry = await session.getEntry(entryId);
                    assert.equal(entry?.type, "message");
                    if (entry?.type !== "message" || entry.message.role !== "assistant")
                        throw new Error("final message missing");
                    assert.deepEqual(entry.message.content, [{ type: "text", text: receipt.final_text }]);
                    assert.equal(entry.message.stopReason, "stop");
                    return { schema_version: "agent-runtime.v1", completion_receipt_id: "q11-completion",
                        verification_id: "q11-verification", request_hash: "c".repeat(64), run_id: identity.run_id,
                        completion_kind: "default_agent_turn_v1", qualified: true,
                        tool_receipt_refs: receipt.tool_receipt_refs, model_receipt_refs: receipt.model_receipt_refs,
                        business_refs: [`entry:${entryId}`], validation_refs: [`host_source_finalization:${receipt.receipt_id}`],
                        failure_codes: [], created_at: "2026-10-09T20:30:14.000000Z" };
                },
                terminalMessage: (receipt) => fauxAssistantMessage(receipt.final_text, { stopReason: "stop" }),
            },
        });
        try {
            const prepared = await adapter.prepare({ body: { run_id: runId, session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "Q11", timestamp: 1 }], initial_grant_id: "q11-grant",
                    prepare_request_id: "q11-prepare" }, grantExpiresAt: "2099-10-10T00:00:00.000000Z" });
            if (hasTasks)
                await session.setCustomFact(tasksKey, fixture.task_state.value);
            assert.equal((await adapter.drivePrepared(prepared.operation_id)).ok, true);
            assert.equal(verified, true);
            assert.equal(faux.state.callCount, 1); // Host stop gives the model no task_update turn.
            const terminals = await session.findEntries({ type: "custom", customType: "yxdp.run-terminal.v1" });
            assert.equal(terminals.length, 1);
            if (terminals[0]?.type !== "custom")
                throw new Error("terminal missing");
            assert.equal(terminals[0].data.terminal_outcome, "succeeded");
        }
        finally {
            await adapter.close();
            await repo.close();
        }
    });
//# sourceMappingURL=enhanced-source-task-settlement.test.js.map