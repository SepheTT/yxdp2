import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { isHostToolDeadlineCloseout, Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
import { YxdpPythonToolGateway } from "../providers/yxdp-python-tool-gateway.js";
import { runtimeProfilePolicy } from "../runtime/runtime-profile.js";
const identity = { run_id: "q07-deadline", attempt_id: "0198b0e4-1b40-7000-8000-000000000001" };
const created = "2026-10-10T00:00:00.000000Z";
function receipt() {
    return { schema_version: "agent-runtime.v1", receipt_id: "q07-expired", invocation_id: "0198b0e4-1b40-7000-8000-000000000002",
        tool_name: "document_source_quote", args_hash: "a".repeat(64), status: "failed", replay_policy: "safe",
        effect_committed: false, termination_eligible: false, error_code: "agent_tool_deadline_expired", error_message_safe: "expired",
        business_refs: [], evidence_refs: [], artifact_refs: [], created_at: created,
        result: { ok: false, error: "agent_tool_deadline_expired", discarded_after_execution: true, local_completion: true,
            qfo_closed_for_parent_turn: true, terminal: true, control: "terminate", output: "", allowed_actions: [],
            terminal_reason: "default_agent_composable_evidence_result_v1",
            execution_failure: { ...identity, invocation_id: "0198b0e4-1b40-7000-8000-000000000002", error_code: "agent_tool_deadline_expired" } } };
}
test("only identity-bound discarded deadline failure can reach Host closeout", () => {
    assert.equal(isHostToolDeadlineCloseout(receipt(), identity), true);
    for (const change of [
        { status: "cancelled" }, { effect_committed: true }, { termination_eligible: true }, { tool_name: "execute_command" },
        { error_code: "agent_host_tool_snapshot_stale" }, { evidence_refs: ["late-unit"] }, { artifact_refs: ["late-artifact"] },
        { result: { ...receipt().result, units: [{ text: "late unreviewed answer" }] } },
        { replay_policy: "never" }, { result: { ...receipt().result, discarded_after_execution: false } },
        { result: { ...receipt().result, output: "unreviewed medical answer" } },
        { result: { ...receipt().result, execution_failure: { ...identity, attempt_id: "old" } } },
    ])
        assert.equal(isHostToolDeadlineCloseout({ ...receipt(), ...change }, identity), false, JSON.stringify(change));
});
test("Q07 discarded Explain reaches final assistant and qualified completion without another model", async () => {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: "q07-closeout-session" });
    const failed = receipt();
    const gateway = new YxdpPythonToolGateway({ baseUrl: "http://fixture.invalid", serviceToken: "fixed-test-only-service-token-32chars",
        authorization: () => undefined, session, policy: runtimeProfilePolicy("default_agent_v1"), toolSpecs: [] });
    // Invoke the same projection that execute/reconcile use, with an authoritative fixture receipt.
    const projected = gateway.toolResult(failed.invocation_id, { toolReceipt: failed });
    assert.equal(projected.terminate, true);
    assert.equal(projected.details.termination_qualified, false);
    const faux = fauxProvider();
    faux.setResponses([fauxAssistantMessage([fauxToolCall("document_source_quote", { action: "explain" })], { stopReason: "toolUse" })]);
    const models = createModels();
    models.setProvider(faux.provider);
    let final;
    let verified = 0;
    const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(),
        tools: [{ name: "document_source_quote", label: "QFO", description: "fixture", parameters: Type.Object({ action: Type.String() }),
                execute: async (_call, _args, _signal, _update, _context, invocation) => {
                    failed.invocation_id = invocation.invocationId;
                    failed.result.execution_failure = { ...identity, invocation_id: invocation.invocationId, error_code: failed.error_code };
                    return { ...projected, details: { ...projected.details, invocation_id: invocation.invocationId } };
                } }], receiptReconciler: async () => ({ toolReceipt: failed }),
        hostFinalizer: {
            persistedFinalization: async () => final,
            finalizeAssistant: async (id, text) => {
                assert.equal(text, "");
                final = { schema_version: "agent-runtime.v1", receipt_id: "q07-host-final", request_id: "q07-finalize", request_hash: "b".repeat(64),
                    ...id, finalization_kind: "default_agent_composable_evidence_v2", final_text: "本次资料工具超时，查证与复核未能完成。", final_text_hash: "c".repeat(64),
                    artifact_projection_json: { composable_response_parts: { answer_outcome: "execution_failed" } }, evidence_refs: [],
                    tool_receipt_refs: [failed.receipt_id], model_receipt_refs: ["generator-1"], created_at: created };
                return final;
            },
            verifyCompletion: async (id, f, entry) => {
                verified++;
                assert.equal(f.artifact_projection_json.composable_response_parts &&
                    f.artifact_projection_json.composable_response_parts.answer_outcome, "execution_failed");
                return { schema_version: "agent-runtime.v1", completion_receipt_id: "q07-complete", verification_id: "q07-verified", request_hash: "d".repeat(64),
                    run_id: id.run_id, completion_kind: "default_agent_turn_v1", qualified: true, tool_receipt_refs: f.tool_receipt_refs,
                    model_receipt_refs: f.model_receipt_refs, business_refs: [`entry:${entry}`], validation_refs: [`entry:${entry}`], failure_codes: [], created_at: created };
            }, terminalMessage: f => ({ ...fauxAssistantMessage(f.final_text), responseId: f.receipt_id }),
        } });
    try {
        const prepared = await adapter.prepare({ body: { run_id: identity.run_id, session_id: session.metadata.id, initial_messages: [{ role: "user", content: "Q07", timestamp: 1 }],
                initial_grant_id: "q07-grant", prepare_request_id: "q07-prepare" }, attemptId: identity.attempt_id, grantExpiresAt: "2026-10-10T01:00:00.000000Z" });
        assert.equal((await adapter.drivePrepared(prepared.operation_id)).ok, true);
        assert.equal(faux.state.callCount, 1);
        assert.equal(verified, 1);
        const entries = await session.findEntries({ type: "message" });
        assert.equal(entries.filter(e => e.type === "message" && e.message.role === "assistant" && e.message.responseId === "q07-host-final").length, 1);
    }
    finally {
        await adapter.close();
        await repo.close();
    }
});
//# sourceMappingURL=deep-retrieval-deadline-closeout.test.js.map