import assert from "node:assert/strict";
import test from "node:test";
import { execFileSync } from "node:child_process";
import { Ajv } from "ajv";
import { dispatchedRevisionCandidateHash, projectControlledContinuation } from "../runtime/isolated-review-context.js";
import { buildTerminalInputBudgetContext } from "../providers/yxdp-python-tool-gateway.js";
import { canonicalSha256, validateContract } from "../contracts.js";
// Use Python's actual installed executor schema and Host feedback, not a copy.
const fixture = JSON.parse(execFileSync(process.env.PYTHON_BIN ?? "../backend/.venv/bin/python", ["-c", `
import json
from app.services.agent_default_tool_spec_service import COMPOSABLE_QFO_EXECUTOR_SCHEMA
from app.services.agent_controlled_excerpt_tool_service import candidate_revision_guidance
from app.services.agent_controlled_excerpt_contract_service import controlled_contract_policy
state = {"rejected_explanation": {"candidate_hash": "sha256:" + "a" * 64,
    "segments": [{"segment_id": "segment-1"}, {"segment_id": "segment-2"}]}}
print(json.dumps({"tool": COMPOSABLE_QFO_EXECUTOR_SCHEMA["function"], "guidance": candidate_revision_guidance(
    state, controlled_contract_policy("default-agent-composable-review-recovery/v23"), evidence_lookup=None)}))
`], { encoding: "utf8", env: { ...process.env, PYTHONPATH: "../backend", PYTHONPYCACHEPREFIX: "/tmp/pycache" } }));
function request(version = "v23", allowed = ["revise", "stop"]) {
    return { context: { tools: [fixture.tool], messages: [{ role: "toolResult", toolName: "document_source_quote",
                    content: [{ type: "text", text: JSON.stringify({ contract_version: `default-agent-controlled-excerpt-tool/${version}`,
                                allowed_actions: allowed, units: [{ unit_ref: "unit:first" }, { unit_ref: "unit:second" }],
                                revision_guidance: fixture.guidance }) }] }] } };
}
function projected(version = "v23", allowed = ["revise", "stop"]) {
    return projectControlledContinuation(request(version, allowed)).context.tools[0].parameters;
}
test("delta projection binds current segments, base and delivered refs and excludes reviewer fields", () => {
    const schema = projected();
    assert.deepEqual(Object.keys(schema.properties).sort(), ["action", "explanation_segments", "segment_updates"]);
    assert.deepEqual(schema.properties.segment_updates.items.properties.segment_id.enum, ["segment-1", "segment-2"]);
    assert.deepEqual(schema.properties.segment_updates.items.properties.evidence_refs.items.enum, ["unit:first", "unit:second"]);
    assert.equal(schema.properties.base_candidate_hash, undefined);
    const check = new Ajv({ strict: false }).compile(schema);
    const action = { action: "revise",
        segment_updates: [{ segment_id: "segment-2", evidence_refs: ["unit:second"] }] };
    assert.equal(check(action), true, JSON.stringify(check.errors));
    assert.equal(new Ajv({ strict: false }).compile(fixture.tool.parameters)(action), true);
    for (const invalid of [
        { ...action, base_candidate_hash: "sha256:" + "b".repeat(64) },
        { ...action, explanation_segments: [{ text: "full", evidence_refs: ["unit:first"] }] },
        { ...action, segment_updates: [{ segment_id: "segment-2" }] },
        { ...action, segment_updates: [{ segment_id: "segment-2", text: "" }] },
        { ...action, segment_updates: [{ segment_id: "segment-3", text: "new" }] },
        { ...action, segment_updates: [{ segment_id: "segment-2", evidence_refs: ["unit:forged"] }] },
        { ...action, segment_updates: [{ segment_id: "segment-2", operation: "delete" }] },
    ])
        assert.equal(check(invalid), false, JSON.stringify(invalid));
    assert.equal(check({ action: "revise",
        explanation_segments: [{ text: "complete replacement", evidence_refs: ["unit:first"] }] }), true);
});
test("delta fields are absent in old contracts and non-revision requests", () => {
    for (const version of ["v7", "v14", "v15", "v22"]) {
        assert.equal(projected(version).properties.segment_updates, undefined);
    }
    assert.equal(projected("v23", ["explain", "stop"]).properties.segment_updates, undefined);
});
test("revision dispatch identity belongs to exact model input, not model echo or parent continuation", () => {
    const raw = request();
    const dispatched = projectControlledContinuation(raw);
    const parent = request();
    const result = JSON.parse(parent.context.messages[0].content[0].text);
    result.revision_guidance.base_candidate_hash = "sha256:" + "b".repeat(64);
    parent.context.messages[0].content[0].text = JSON.stringify(result);
    const bound = buildTerminalInputBudgetContext({ modelPayload: dispatched, continuationPayload: parent,
        assistantMessage: { role: "assistant", content: [{ type: "toolCall", id: "revise", name: "document_source_quote",
                    arguments: { action: "revise", base_candidate_hash: "model-forged" } }], timestamp: 2 },
        invocationId: "revision-binding", toolCallId: "revise", toolName: "document_source_quote" });
    assert.equal(bound.schema_version, "agent-terminal-input-budget/v3");
    assert.equal(bound.dispatched_revision_candidate_hash, fixture.guidance.base_candidate_hash);
    assert.equal(bound.dispatched_review_context_hash, undefined);
    assert.equal(bound.current_model_payload_hash, canonicalSha256(dispatched));
    assert.equal(bound.context_hash, canonicalSha256(Object.fromEntries(Object.entries(bound).filter(([key]) => key !== "context_hash"))));
    const body = { schema_version: "agent-runtime.v1", invocation_id: "018f7d1a-3b4c-7def-8abc-1234567890ab",
        run_id: "run", attempt_id: "attempt", tool_batch_id: "batch", tool_batch_size: 1, tool_batch_index: 0,
        tool_name: "document_source_quote", args: { action: "revise" }, args_hash: "a".repeat(64),
        grant_id: "grant", grant_token: "B".repeat(43), deadline_at: "2026-09-15T01:02:03.004000Z",
        cancellation_id: "cancel", replay_policy: "safe", host_context: bound };
    assert.equal(validateContract("tool-invocation.schema.json", body).valid, true);
    for (const damaged of [
        { ...bound, schema_version: "agent-terminal-input-budget/v1" },
        { ...bound, dispatched_revision_candidate_hash: "invalid" },
        { ...bound, dispatched_review_context_hash: fixture.guidance.base_candidate_hash },
        Object.fromEntries(Object.entries(bound).filter(([key]) => key !== "dispatched_revision_candidate_hash")),
    ])
        assert.equal(validateContract("tool-invocation.schema.json", { ...body, host_context: damaged }).valid, false);
});
test("revision binding is v23-only and cannot use an older active workset or malformed identity", () => {
    for (const version of ["v7", "v14", "v15", "v22"])
        assert.equal(dispatchedRevisionCandidateHash(request(version)), undefined);
    assert.equal(dispatchedRevisionCandidateHash(request("v23", ["explain", "stop"])), undefined);
    const raw = request();
    raw.context.messages.push(...request("v23", ["query"]).context.messages);
    assert.equal(dispatchedRevisionCandidateHash(raw), undefined);
    const broken = request();
    const result = JSON.parse(broken.context.messages[0].content[0].text);
    result.revision_guidance.base_candidate_hash = "invalid";
    broken.context.messages[0].content[0].text = JSON.stringify(result);
    assert.throws(() => dispatchedRevisionCandidateHash(broken), /revision_dispatch_binding_invalid/);
});
//# sourceMappingURL=review-delta-projection.test.js.map