import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { canonicalSha256, validateContract } from "../contracts.js";
import { isolateControlledReviewRequest } from "../runtime/isolated-review-context.js";
import { buildTerminalInputBudgetContext } from "../providers/yxdp-python-tool-gateway.js";
function inputs(version = "v22") {
    const fixture = JSON.parse(readFileSync(`src/test/fixtures/host-review-${version}.json`, "utf8"));
    const continuation = { options: { maxTokens: 5000, temperature: 0.8 }, context: {
            systemPrompt: "parent", tools: [], messages: [{ role: "toolResult", toolName: "document_source_quote",
                    content: [{ type: "text", text: JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: fixture.reviewer_context }) }], timestamp: 1 }],
        } };
    const dispatched = isolateControlledReviewRequest(continuation);
    const assistant = { role: "assistant", content: [{ type: "toolCall", id: "review", name: "document_source_quote",
                arguments: { action: "review", review_context_hash: "model-forgery" } }], timestamp: 2 };
    const project = (payload = dispatched) => buildTerminalInputBudgetContext({ modelPayload: payload,
        continuationPayload: continuation, assistantMessage: assistant, invocationId: "binding-test",
        toolCallId: "review", toolName: "document_source_quote" });
    return { fixture, continuation, dispatched, project };
}
test("v22 native request equals Python including complete reading and source contract", () => {
    const { fixture, dispatched } = inputs();
    assert.deepEqual(dispatched.context, fixture.agent_context);
    assert.equal(dispatched.options.maxTokens, 16384);
    const input = JSON.parse(dispatched.context.messages[0].content);
    assert.deepEqual(input.evidence, fixture.reviewer_context.evidence_model_view);
    assert.equal(input.candidate.candidate_hash, undefined);
    for (const name of ["candidate_hash", "evidence_hash", "task_completeness"]) {
        assert.equal(dispatched.context.tools[0].parameters.properties[name], undefined);
    }
});
test("v23 native projection matches Python and binds feedback to the dispatched workset", () => {
    const { fixture, dispatched, project } = inputs("v23");
    assert.deepEqual(dispatched.context, fixture.agent_context);
    assert.equal(dispatched.options.maxTokens, 16384);
    const source = JSON.parse(dispatched.context.messages[0].content);
    assert.equal(source.schema_version, "host-bound-review-decisions/v3");
    assert.deepEqual(source.evidence, fixture.reviewer_context.evidence_model_view);
    assert.equal(project().dispatched_review_context_hash, fixture.reviewer_context.review_context_hash);
    assert.ok(dispatched.context.tools[0].parameters.properties.diagnostics);
    assert.equal(fixture.reviewer_context.review_execution.max_attempts, 1);
});
test("dispatch binding comes only from the exact request, not model arguments or parent", () => {
    const { fixture, continuation, dispatched, project } = inputs();
    const bound = project();
    assert.equal(bound.schema_version, "agent-terminal-input-budget/v2");
    assert.equal(bound.dispatched_review_context_hash, fixture.reviewer_context.review_context_hash);
    assert.equal(bound.current_model_payload_hash, canonicalSha256(dispatched));
    assert.equal(bound.context_hash, canonicalSha256(Object.fromEntries(Object.entries(bound).filter(([k]) => k !== "context_hash"))));
    assert.equal(project(continuation).dispatched_review_context_hash, undefined);
    const forged = structuredClone(dispatched);
    const source = JSON.parse(forged.context.messages[0].content);
    source.review_context_hash = "not-a-hash";
    forged.context.messages[0].content = JSON.stringify(source);
    assert.throws(() => project(forged), /dispatch_binding_invalid/);
});
test("both runtimes' shared invocation schema requires v2 dispatch and rejects v1 smuggling", () => {
    const { project } = inputs();
    const body = { schema_version: "agent-runtime.v1", invocation_id: "018f7d1a-3b4c-7def-8abc-1234567890ab",
        run_id: "run", attempt_id: "attempt", tool_batch_id: "batch", tool_batch_size: 1, tool_batch_index: 0,
        tool_name: "document_source_quote", args: { action: "review" }, args_hash: "a".repeat(64),
        grant_id: "grant", grant_token: "B".repeat(43), deadline_at: "2026-09-13T01:02:03.004000Z",
        cancellation_id: "cancel", replay_policy: "safe", host_context: project() };
    assert.equal(validateContract("tool-invocation.schema.json", body).valid, true);
    body.host_context.schema_version = "agent-terminal-input-budget/v1";
    assert.equal(validateContract("tool-invocation.schema.json", body).valid, false);
    body.host_context.schema_version = "agent-terminal-input-budget/v2";
    delete body.host_context.dispatched_review_context_hash;
    assert.equal(validateContract("tool-invocation.schema.json", body).valid, false);
});
//# sourceMappingURL=host-bound-review-decisions.test.js.map