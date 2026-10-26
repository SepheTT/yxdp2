import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
for (const closeout of ["evidence_unavailable", "parent_deliver", "parent_uncertain"])
    test(`sandbox file calculation survives ${closeout} empty terminal output`, async () => {
        const repo = new MemorySessionRepo();
        const session = await repo.create({ id: "file-calculation-kb-miss" });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage([
                fauxToolCall("document_source_quote", { action: "completion_review", evidence_requirement: "uncertain" }),
            ], { stopReason: "toolUse" })]);
        const models = createModels();
        models.setProvider(faux.provider);
        // Python restores the persisted candidate including its exact whitespace.
        // The terminal tool output is empty on each of these paths.
        const output = "  文件共 2 行，合计 30。 \n\nHost 固定说明"
            + (closeout === "parent_uncertain" ? "\n\n尚未完成其余请求" : "");
        const result = { phase: "completion_review", terminal: true, control: "terminate", output: "",
            terminal_reason: closeout === "evidence_unavailable"
                ? "default_agent_composable_evidence_unavailable_v1" : "default_agent_composable_evidence_result_v1",
            ...(closeout === "evidence_unavailable"
                ? { completion_preflight: { evidence_requirement: "uncertain" } }
                : { parent_decision: { decision: closeout === "parent_deliver" ? "deliver" : "uncertain",
                        continuation: { kind: "none", request_quote: "", required_result_refs: [] } } }),
            ...(closeout === "parent_uncertain" ? { parent_unfinished_status: "尚未完成其余请求" } : {}),
        };
        const projection = { delivery_basis: "sandbox_file_calculation",
            execution_receipts: [{ invocation_id: "execute", receipt_id: "execute-receipt" }], source_round: 4 };
        let final;
        let verified = false;
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(),
            tools: [{ name: "document_source_quote", label: "QFO", description: "Completion review",
                    parameters: Type.Object({ action: Type.String() }, { additionalProperties: true }),
                    execute: async (_id, _args, _signal, _onUpdate, _context, invocation) => ({
                        content: [{ type: "text", text: JSON.stringify(result) }],
                        details: { invocation_id: invocation.invocationId }, terminate: true,
                    }),
                }],
            receiptReconciler: async (invocationId) => ({ toolReceipt: {
                    schema_version: "agent-runtime.v1", invocation_id: invocationId, receipt_id: "review-receipt",
                    tool_name: "document_source_quote", args_hash: "a".repeat(64), status: "succeeded", replay_policy: "safe",
                    effect_committed: true, termination_eligible: true, result,
                    error_code: null, error_message_safe: null, business_refs: [], evidence_refs: [], artifact_refs: [],
                    created_at: "2026-10-22T00:00:00.000000Z",
                } }),
            hostFinalizer: {
                persistedFinalization: async () => final,
                finalizeAssistant: async (identity, candidate) => {
                    assert.equal(candidate, "");
                    final = { schema_version: "agent-runtime.v1", receipt_id: "finalization-receipt",
                        request_id: "finalize", request_hash: "b".repeat(64), ...identity,
                        finalization_kind: "default_agent_composable_ordinary_v2", final_text: output,
                        final_text_hash: "c".repeat(64), artifact_projection_json: {
                            sandbox_file_calculation: projection
                        }, evidence_refs: [],
                        tool_receipt_refs: ["execute-receipt", "review-receipt"], model_receipt_refs: ["model"],
                        created_at: "2026-10-22T00:00:00.000000Z" };
                    return final;
                },
                verifyCompletion: async (identity, receipt, entryId) => {
                    verified = true;
                    const entry = await session.getEntry(entryId);
                    if (entry?.type !== "message" || entry.message.role !== "assistant")
                        throw new Error("final message missing");
                    assert.deepEqual(entry.message.content, [{ type: "text", text: output }]);
                    assert.deepEqual(receipt.artifact_projection_json.sandbox_file_calculation, projection);
                    return { schema_version: "agent-runtime.v1", completion_receipt_id: "completion",
                        verification_id: "verification", request_hash: "d".repeat(64), run_id: identity.run_id,
                        completion_kind: "default_agent_turn_v1", qualified: true,
                        tool_receipt_refs: receipt.tool_receipt_refs, model_receipt_refs: receipt.model_receipt_refs,
                        business_refs: [], validation_refs: [], failure_codes: [], created_at: "2026-10-22T00:00:00.000000Z" };
                },
                terminalMessage: (receipt) => fauxAssistantMessage(receipt.final_text, { stopReason: "stop" }),
            }, });
        try {
            const prepared = await adapter.prepare({ body: { run_id: "file-calculation-run", session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "统计上传文件并给出建议", timestamp: 1 }],
                    initial_grant_id: "grant", prepare_request_id: "prepare" }, grantExpiresAt: "2099-10-22T00:00:00.000000Z" });
            assert.equal((await adapter.drivePrepared(prepared.operation_id)).ok, true);
            assert.equal(verified, true);
            assert.equal(faux.state.callCount, 1);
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
//# sourceMappingURL=file-calc-kb-miss.test.js.map