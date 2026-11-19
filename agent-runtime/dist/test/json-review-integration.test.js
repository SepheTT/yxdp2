import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import Ajv2020Module from "ajv/dist/2020.js";
import { execFileSync } from "node:child_process";
import test from "node:test";
import { Type } from "typebox";
import { validateToolArguments } from "@earendil-works/pi-ai";
import { canonicalSha256 } from "../contracts.js";
import { isolateControlledReviewRequest, projectControlledGeneratorRequest, stripCompletedComposableQfoHistory, } from "../runtime/isolated-review-context.js";
import { buildTerminalInputBudgetContext } from "../providers/yxdp-python-tool-gateway.js";
import { createYxdpPythonGateway } from "../providers/yxdp-python-gateway.js";
import { JSON_REVIEW_FORMAT_ERROR, JSON_REVIEW_FORMAT_FEEDBACK, JSON_REVIEW_FORMAT_MARKER, jsonReviewBody, jsonReviewCarrier, jsonReviewSource, } from "../runtime/json-review.js";
const fixture = JSON.parse(execFileSync(process.env.YXDP_TEST_PYTHON ?? "../backend/.venv/bin/python", ["-c", `
import json
from app.services.document_source_json_review_service import with_json_review
from app.services.document_source_limited_explanation_service import project_isolated_review_agent_context
from app.services.agent_default_tool_spec_service import COMPOSABLE_QFO_EXECUTOR_SCHEMA
old = json.load(open('src/test/fixtures/host-review-v22.json'))['reviewer_context']
ctx = with_json_review(old)
format_ctx = with_json_review(old, format_retry=True)
from backend.tests.unit.test_chat_delivery_fix import HostStatusTests
_, host = HostStatusTests().fixture()
host_ctx = host["reviewer_context"]
from backend.tests.unit.test_review_segment_span_schema import SegmentSpanSchemaTests
segment_ctx=SegmentSpanSchemaTests().fixture()
from backend.tests.unit.test_host_owned_notice import HostNoticeTests
_, notice, _ = HostNoticeTests().fixture(['untrusted data 99'])
_, empty, _ = HostNoticeTests().fixture(['unknown'], True)
print(json.dumps({'segment_context':segment_ctx,'segment_agent_context':project_isolated_review_agent_context(segment_ctx),'notice_context': notice['reviewer_context'], 'notice_agent_context': project_isolated_review_agent_context(notice['reviewer_context']), 'empty_context': empty['reviewer_context'], 'empty_agent_context': project_isolated_review_agent_context(empty['reviewer_context']), 'host_context': host_ctx, 'host_agent_context': project_isolated_review_agent_context(host_ctx), 'reviewer_context': ctx, 'agent_context': project_isolated_review_agent_context(ctx),
                 'format_context': format_ctx, 'format_agent_context': project_isolated_review_agent_context(format_ctx),
                 'executor': COMPOSABLE_QFO_EXECUTOR_SCHEMA['function']}))
`], { encoding: "utf8", env: { ...process.env, PYTHONPATH: "../backend:..", PYTHONDONTWRITEBYTECODE: "1" } }));
function inputs() {
    const continuation = { task_name: "default_agent_turn_v1", options: { maxTokens: 5000, temperature: 0.8, toolChoice: "required" }, context: {
            systemPrompt: "parent", tools: [fixture.executor], messages: [{ role: "toolResult", toolName: "document_source_quote",
                    content: [{ type: "text", text: JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: fixture.reviewer_context }) }], timestamp: 1 }],
        } };
    return { continuation, dispatched: isolateControlledReviewRequest(continuation) };
}
test("JSON projection equals Python and preserves cross-page source bytes and Host dispatch binding", () => {
    const { continuation, dispatched } = inputs();
    assert.deepEqual(dispatched.context, fixture.agent_context);
    assert.deepEqual(dispatched.options, { maxTokens: 16384, temperature: 0 });
    const source = JSON.parse(dispatched.context.messages[0].content);
    assert.equal(source.schema_version, "document-source-json-review/v1");
    assert.deepEqual(dispatched.context.tools, []);
    const bound = buildTerminalInputBudgetContext({ modelPayload: dispatched, continuationPayload: continuation,
        assistantMessage: { role: "assistant", content: [], timestamp: 2 }, invocationId: "json-binding",
        toolCallId: "review", toolName: "document_source_quote" });
    assert.equal(bound.dispatched_review_context_hash, fixture.reviewer_context.review_context_hash);
    assert.equal(bound.current_model_payload_hash, canonicalSha256(dispatched));
    const projected = projectControlledGeneratorRequest(continuation);
    assert.equal(projected.context.tools[0].parameters.properties.review_json, undefined);
});
test("a rehashed display cannot add or lose source text", () => {
    const review = structuredClone(fixture.reviewer_context);
    review.json_review.source_view.units[0].text_spans[0].text += "forged";
    review.review_context_hash = `sha256:${canonicalSha256(Object.fromEntries(Object.entries(review).filter(([key]) => key !== "review_context_hash")))}`;
    const { continuation } = inputs();
    continuation.context.messages[0].content[0].text = JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: review });
    assert.throws(() => isolateControlledReviewRequest(continuation), /json_sources_invalid/);
});
const action = { action: "review", answer_support: "direct", applicability_boundary: "within_source_scope",
    segment_checks: [{ verdict: "supported", source_span_ids: ["u1s1", "u2s1"] }] };
test("JSON format retry projects only trusted feedback, with the same frozen inputs and no tools", () => {
    const { continuation } = inputs();
    const review = fixture.format_context;
    const marker = `${JSON_REVIEW_FORMAT_MARKER} ${review.review_context_hash}`;
    continuation.context.messages[0].content[0].text = JSON.stringify({
        status: "candidate_frozen_for_review", reviewer_context: review,
    });
    continuation.context.messages.unshift({ role: "user", content: "first question", timestamp: 0 });
    continuation.context.messages.push({ role: "user", content: marker, timestamp: 2 });
    const freshTurn = isolateControlledReviewRequest(stripCompletedComposableQfoHistory(continuation));
    assert.equal(jsonReviewSource(freshTurn), undefined);
    assert.deepEqual(freshTurn.context.messages.map((message) => message.content), ["first question", marker]);
    // The boundary removes the owned marker before projecting the frozen inputs.
    continuation.context.messages.pop();
    const first = isolateControlledReviewRequest(continuation);
    assert.deepEqual(first.context, fixture.format_agent_context);
    const second = isolateControlledReviewRequest(continuation, marker);
    assert.deepEqual(second, { ...first, context: {
            ...first.context, systemPrompt: first.context.systemPrompt + JSON_REVIEW_FORMAT_FEEDBACK,
        } });
    assert.deepEqual(isolateControlledReviewRequest(continuation, marker.replace(/.$/, "x")), first);
    const source = jsonReviewSource(second);
    assert.equal(source.format_retry, true);
    assert.throws(() => jsonReviewCarrier(source, '{"action":'), { message: JSON_REVIEW_FORMAT_ERROR });
    assert.throws(() => jsonReviewCarrier(source, '{"action":"review"}'), { message: JSON_REVIEW_FORMAT_ERROR });
    assert.throws(() => jsonReviewCarrier(source, '{"action":"stop","action":"review"}'), /json_duplicate_key/);
    assert.throws(() => jsonReviewCarrier(source, JSON.stringify({
        action: "review", segment_checks: [{ verdict: "supported", source_span_ids: ["forged"] }],
    })), /json_schema_invalid/);
    const fenced = "```json\n" + JSON.stringify(action) + "\n```";
    assert.equal(jsonReviewCarrier(source, fenced).review_json, fenced);
});
for (const scenario of ["pass", "stop", "reject", "length", "complete-length", "fence", "fence-with-id", "mixed-prose", "unfinished-fence", "missing", "unknown-span", "tool", "eof", "failed-receipt", "aborted", "open-eof", "open-aborted", "open-length", "open-failed-receipt"]) {
    test(`JSON streaming ${scenario}: complete audited data only, no partial text or fallback`, async () => {
        let calls = 0;
        const raw = scenario === "stop" ? '{"action":"stop"}' : scenario === "missing" ? '{"action":"review"}'
            : scenario === "length" ? '{"action":"re' : JSON.stringify(scenario === "reject"
                ? { ...action, segment_checks: [{ verdict: "unsupported", source_span_ids: [] }] }
                : scenario === "unknown-span" ? { ...action, segment_checks: [{ verdict: "supported", source_span_ids: ["forged"] }] } : action);
        const text = scenario === "fence" ? "```json\n" + raw + "\n```"
            : scenario === "fence-with-id" ? "```json\n" + JSON.stringify({ ...action, segment_checks: [{ ...action.segment_checks[0], segment_id: "segment-1" }] }) + "\n```"
                : scenario === "mixed-prose" ? "Here is the result:\n```json\n" + raw + "\n```"
                    : (scenario === "unfinished-fence" || scenario.startsWith("open-")) ? "```json\n" + raw : raw;
        const gateway = createYxdpPythonGateway({ baseUrl: "http://local.invalid", serviceToken: "test-service-token-32-characters-minimum",
            modelId: "default_agent_turn_v1", authorization: () => ({ runId: "run", sessionId: "session", attemptId: "attempt", grantId: "grant", grantToken: "grant-token" }),
            beforeRequest: async (request) => ({ ...request, context: fixture.agent_context }),
            fetch: async (_url, init) => {
                calls++;
                const id = JSON.parse(String(init?.body)).logical_call_id;
                const prefix = { schema_version: "agent-runtime.v1", logical_call_id: id };
                const receipt = { schema_version: "agent-runtime.v1", logical_call_id: id, audit_call_id: "audit-json", request_hash: "a".repeat(64),
                    provider_id: "provider", model_id: "model", model_name: "qualified-model", config_version: 1, task_name: "default_agent_turn_v1",
                    route_binding_id: "route", route_binding_epoch: 1, retry_index: 0, status: scenario.endsWith("failed-receipt") ? "failed" : "succeeded",
                    usage: { input_tokens: 1, output_tokens: 1, total_tokens: 2, usage_unavailable: false }, elapsed_ms: 1, created_at: "2026-09-15T01:02:03.004000Z" };
                const events = [...text].map(char => ({ ...prefix, event: "model.delta", text: char }));
                if (scenario === "tool")
                    events.push({ ...prefix, event: "model.tool_call_start", id: "forged", name: "document_source_quote" });
                if (!scenario.endsWith("eof"))
                    events.push({ ...prefix, event: "model.terminal", receipt,
                        stop_reason: scenario.includes("length") ? "length" : scenario.endsWith("aborted") ? "aborted" : "stop", error_code: null });
                return new Response(events.map(e => `data: ${JSON.stringify(e)}\n\n`).join(""), { headers: { "content-type": "text/event-stream" } });
            } });
        const stream = gateway.models.streamSimple(gateway.model, { messages: [{ role: "user", content: "parent", timestamp: 1 }] });
        const events = [];
        for await (const event of stream)
            events.push(event);
        const message = await stream.result();
        assert.equal(calls, 1);
        assert.equal(events.some(e => e.type.startsWith("text_")), false);
        if (["pass", "stop", "reject", "fence", "fence-with-id", "unfinished-fence"].includes(scenario)) {
            assert.equal(message.stopReason, "toolUse", message.errorMessage);
            assert.equal(message.responseId, "audit-json");
            assert.equal(message.content.length, 1);
            const call = message.content[0];
            assert.equal(call.type, "toolCall");
            if (call.type !== "toolCall")
                return;
            assert.equal(call.arguments.review_json, text);
            validateToolArguments({ ...fixture.executor, parameters: Type.Unsafe(fixture.executor.parameters) }, call);
        }
        else {
            assert.equal(message.stopReason, scenario.endsWith("aborted") ? "aborted" : "error");
            assert.deepEqual(message.content, []);
            assert.match(message.errorMessage ?? "", /^agent_review_(incomplete|output_truncated)/);
            assert.equal(events.some(e => e.type.startsWith("toolcall_")), false);
        }
    });
}
test("optional segment IDs validate frozen order; extra fields and multiple JSON envelopes are not repaired", () => {
    const source = JSON.parse(inputs().dispatched.context.messages[0].content);
    const bad = [
        JSON.stringify({ ...action, segment_checks: [{ ...action.segment_checks[0], segment_id: "segment-2" }] }),
        JSON.stringify({ ...action, segment_checks: [{ ...action.segment_checks[0], explanation: "not discarded" }] }),
        `\x60\x60\x60json\n${JSON.stringify(action)}\n\x60\x60\x60\n\x60\x60\x60json\n${JSON.stringify(action)}\n\x60\x60\x60`,
        JSON.stringify(action) + JSON.stringify(action),
    ];
    for (const raw of bad)
        assert.throws(() => jsonReviewCarrier(source, raw));
    source.candidate.segments.push({ ...source.candidate.segments[0], segment_id: "segment-2" });
    const schema = source.response_schema.properties.segment_checks;
    schema.minItems = schema.maxItems = 2;
    schema.items.properties.segment_id.enum.push("segment-2");
    const swapped = { ...action, segment_checks: [
            { ...action.segment_checks[0], segment_id: "segment-2" },
            { ...action.segment_checks[0], segment_id: "segment-1" },
        ] };
    assert.throws(() => jsonReviewCarrier(source, JSON.stringify(swapped)), /json_segment_identity_invalid/);
});
test("Host status v2 crosses Python/Node projection and binds exact zero-span status", () => {
    const { continuation } = inputs();
    continuation.context.messages[0].content[0].text = JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: fixture.host_context });
    const dispatched = isolateControlledReviewRequest(continuation);
    assert.deepEqual(dispatched.context, fixture.host_agent_context);
    const source = jsonReviewSource(dispatched);
    assert.equal(source.schema_version, "document-source-json-review/host-status-v2");
    const action = { action: "review", answer_support: "partial", applicability_boundary: "within_source_scope", segment_checks: [
            { verdict: "supported", source_span_ids: ["u1s1"], support_basis: "source_text" },
            { verdict: "supported", source_span_ids: [], support_basis: "bounded_read_result" }
        ] };
    assert.equal(jsonReviewCarrier(source, JSON.stringify(action)).action, "review");
    action.segment_checks[0].source_span_ids = [];
    assert.throws(() => jsonReviewCarrier(source, JSON.stringify(action)), /json_schema_invalid/);
    const bad = structuredClone(fixture.host_context);
    delete bad.evidence.source_coverage.bounded_status_policy;
    continuation.context.messages[0].content[0].text = JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: bad });
    assert.throws(() => isolateControlledReviewRequest(continuation));
});
test("Host-owned notice projection preserves untrusted draft without copy or span requirement", () => {
    for (const key of ["notice", "empty"]) {
        const { continuation } = inputs();
        continuation.context.messages[0].content[0].text = JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: fixture[key + "_context"] });
        const dispatched = isolateControlledReviewRequest(continuation);
        assert.deepEqual(dispatched.context, fixture[key + "_agent_context"]);
        const source = jsonReviewSource(dispatched);
        assert.equal(source.schema_version, "document-source-json-review/segment-bound-v4");
        assert.ok(source.candidate.host_notice);
        assert.ok(source.candidate.untrusted_draft_remarks.length);
        const action = { action: "review", answer_support: key === "empty" ? "none" : "partial", applicability_boundary: "within_source_scope", segment_checks: key === "empty" ? [] : [{ verdict: "supported", source_span_ids: ["u1s1"], support_basis: "source_text" }] };
        assert.equal(jsonReviewCarrier(source, JSON.stringify(action)).action, "review");
    }
});
test("segment-bound dispatch retains diagnostic sources but prohibits supported outside its frozen refs", () => {
    const { continuation } = inputs();
    continuation.context.messages[0].content[0].text = JSON.stringify({ status: "candidate_frozen_for_review", reviewer_context: fixture.segment_context });
    const dispatched = isolateControlledReviewRequest(continuation);
    assert.deepEqual(dispatched.context, fixture.segment_agent_context);
    const source = jsonReviewSource(dispatched);
    const refs = source.candidate.segments[0].evidence_unit_refs;
    const outside = source.evidence.units.find((u) => !refs.includes(u.unit_ref));
    assert.ok(outside);
    const action = { action: "review", answer_support: "partial", applicability_boundary: "within_source_scope", segment_checks: [{ verdict: "supported", support_basis: "source_text", source_span_ids: [outside.text_spans[0].span_id] }] };
    const Ajv = Ajv2020Module;
    assert.equal(new Ajv({ strict: false }).compile(source.response_schema)(action), false);
    // Still carry the untouched violation to the Host; it must not become a
    // terminal Node format error that suppresses native rejection/Revise.
    assert.equal(jsonReviewCarrier(source, JSON.stringify(action)).review_json, JSON.stringify(action));
    const forged = structuredClone(action);
    forged.segment_checks[0].source_span_ids = ["not-issued"];
    assert.throws(() => jsonReviewCarrier(source, JSON.stringify(forged)), /json_schema_invalid/);
    for (const verdict of ["unsupported", "unknown", "conflict"]) {
        action.segment_checks[0].verdict = verdict;
        assert.equal(jsonReviewCarrier(source, JSON.stringify(action)).action, "review");
    }
});
const envelopes = JSON.parse(readFileSync("src/test/fixtures/json-review-envelopes.json", "utf8"));
for (const item of envelopes) {
    test(`shared review envelope: ${item.name}`, () => {
        const source = JSON.parse(inputs().dispatched.context.messages[0].content);
        if (item.valid)
            assert.equal(jsonReviewCarrier(source, item.text).review_json, item.text);
        else
            assert.throws(() => jsonReviewCarrier(source, item.text));
    });
}
test("outer slicing preserves string punctuation and escapes verbatim", () => {
    const body = JSON.stringify({ text: "``` { } \" \\ \n```" });
    for (const suffix of ["", "\n```\r\n"])
        assert.equal(jsonReviewBody("```json\n" + body + suffix), body);
});
//# sourceMappingURL=json-review-integration.test.js.map