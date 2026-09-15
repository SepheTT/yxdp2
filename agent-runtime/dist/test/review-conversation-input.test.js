import assert from "node:assert/strict";
import test from "node:test";
import { execFileSync } from "node:child_process";
import { canonicalSha256 } from "../contracts.js";
import { isolateControlledReviewRequest } from "../runtime/isolated-review-context.js";
const fixture = JSON.parse(execFileSync("../backend/.venv/bin/python", ["-c", `
import json, hashlib
from app.services.document_source_limited_explanation_service import (
    conversation_record_from_snapshot, with_conversation_record, project_isolated_review_agent_context)
with open('src/test/fixtures/host-review-v23.json') as f:
    old = json.load(f)['reviewer_context']
text = '上一答只写了“检查甲”。\\n保留引号、空格及符号 😀。'
record = conversation_record_from_snapshot({'message_id': 'previous-message', 'source_text': text,
    'source_text_sha256': hashlib.sha256(text.encode()).hexdigest(), 'reasoning_content': 'excluded', 'source_citations': []})
review = with_conversation_record(old, record)
print(json.dumps({'reviewer_context': review, 'agent_context': project_isolated_review_agent_context(review)}))
`], { encoding: "utf8", env: { ...process.env, PYTHONPATH: "../backend", PYTHONPYCACHEPREFIX: "/tmp/pycache" } }));
function project(review = fixture.reviewer_context) {
    return isolateControlledReviewRequest({ options: {}, context: { systemPrompt: "parent", tools: [], messages: [
                { role: "assistant", content: [{ type: "thinking", thinking: "must not be carried" }] },
                { role: "toolResult", toolName: "document_source_quote", content: [{ type: "text", text: JSON.stringify({
                                status: "candidate_frozen_for_review", reviewer_context: review
                            }) }] }
            ] } });
}
test("both projections preserve the exact prior final answer, independently from document evidence", () => {
    const actual = project();
    assert.deepEqual(actual.context, fixture.agent_context);
    const source = JSON.parse(actual.context.messages[0].content);
    assert.equal(source.conversation_record.text, fixture.reviewer_context.conversation_record.text);
    assert.deepEqual(source.evidence, fixture.reviewer_context.evidence_model_view);
    assert.equal(source.conversation_record.document_evidence, false);
    assert.equal(actual.context.messages.length, 1);
    assert.equal(JSON.stringify(actual).includes("must not be carried"), false);
    assert.equal(actual.context.tools[0].parameters.properties.conversation_verdicts, undefined);
});
test("record identity/authority cannot be smuggled with a recomputed outer context hash", () => {
    for (const change of [{ text: "tampered" }, { document_evidence: true }, { authority: "document_evidence" },
        { message_id: " " }, { reasoning_content: "smuggled" }]) {
        const bad = structuredClone(fixture.reviewer_context);
        Object.assign(bad.conversation_record, change);
        bad.review_context_hash = `sha256:${canonicalSha256(Object.fromEntries(Object.entries(bad).filter(([key]) => key !== "review_context_hash")))}`;
        assert.throws(() => project(bad), /conversation_record_invalid/);
    }
});
//# sourceMappingURL=review-conversation-input.test.js.map