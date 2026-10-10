import assert from "node:assert/strict";
import test from "node:test";
import { MemorySessionRepo } from "@earendil-works/pi-agent-core";
import { createModels, fauxAssistantMessage, fauxProvider, fauxToolCall } from "@earendil-works/pi-ai";
import { Type } from "typebox";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
const source = { oneOf: ["request", "previous_answer"].map(kind => ({ type: "object", properties: { kind: { const: kind } }, required: ["kind"], additionalProperties: false })) };
const selectionSchema = { type: "object", properties: { reason: { enum: ["ambiguous"] }, skill_ids: { type: "array", items: { type: "string" }, minItems: 2 }, content_source: source }, required: ["reason", "skill_ids", "content_source"], additionalProperties: false };
async function exercise(name, parameters, args) {
    const repo = new MemorySessionRepo();
    const session = await repo.create({ id: `argument-${name}` });
    const faux = fauxProvider();
    const models = createModels();
    models.setProvider(faux.provider);
    faux.setResponses([fauxAssistantMessage([fauxToolCall(name, args)], { stopReason: "toolUse" }), fauxAssistantMessage("done")]);
    const executed = [];
    const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel(), tools: [{ name, label: name, description: name, parameters: Type.Unsafe(parameters), execute: async (_id, input) => { executed.push(input); return { content: [{ type: "text", text: "ok" }], details: {} }; } }] });
    try {
        const prepared = await adapter.prepare({ body: { run_id: `run-${name}`, session_id: session.metadata.id, initial_messages: [{ role: "user", content: "synthetic request", timestamp: 1 }], initial_grant_id: "grant", prepare_request_id: `prepare-${name}` }, grantExpiresAt: "2099-01-01T00:00:00.000000Z" });
        await adapter.drivePrepared(prepared.operation_id);
        const entries = await session.findEntries({ type: "message", order: "asc" });
        const result = entries.find(e => e.type === "message" && e.message.role === "toolResult");
        assert.ok(result?.type === "message" && result.message.role === "toolResult");
        return { executed, result: result.message };
    }
    finally {
        await adapter.close();
        await repo.close();
    }
}
test("original skill-selection arguments reach the executor as objects", async () => {
    const args = { reason: "ambiguous", skill_ids: ["skill-a", "skill-b"], content_source: '{"kind": "request"}' };
    const result = await exercise("request_skill_selection", selectionSchema, args);
    assert.deepEqual(result.executed, [{ ...args, content_source: { kind: "request" } }]);
    assert.equal(result.result.isError, false);
    assert.equal(typeof args.content_source, "string");
});
test("all tools restore nested JSON objects and arrays", async () => {
    const parameters = { type: "object", properties: { payload: { type: "object", properties: { rows: { type: "array", items: { type: "object", properties: { tags: { type: "array", items: { type: "string" } } }, required: ["tags"] } } }, required: ["rows"] } }, required: ["payload"] };
    const result = await exercise("generic_nested", parameters, { payload: JSON.stringify({ rows: JSON.stringify([{ tags: '["x","y"]' }]) }) });
    assert.deepEqual(result.executed, [{ payload: { rows: [{ tags: ["x", "y"] }] } }]);
});
for (const [label, value] of Object.entries({ invalid_json: '{kind: request}', wrong_type: '[1,2]', invalid_schema: '{"kind":"other"}', double_encoded: JSON.stringify('{"kind":"request"}') })) {
    test(`invalid container stays rejected: ${label}`, async () => {
        const result = await exercise(`reject_${label}`, selectionSchema, { reason: "ambiguous", skill_ids: ["a", "b"], content_source: value });
        assert.deepEqual(result.executed, []);
        assert.equal(result.result.isError, true);
        if (label !== "invalid_schema")
            assert.match(JSON.stringify(result.result.content), /content_source.*(object.*string|对象.*字符串)/);
    });
}
test("restoration cannot coerce a nested primitive or remove an extra property", async () => {
    const schema = { type: "object", properties: { payload: { type: "object", properties: { count: { type: "integer" } }, required: ["count"], additionalProperties: false } }, required: ["payload"] };
    for (const payload of ['{"count":"1"}', '{"count":1,"extra":true}']) {
        const result = await exercise("strict_container", schema, { payload });
        assert.deepEqual(result.executed, []);
        assert.equal(result.result.isError, true);
    }
});
test("a schema that permits strings preserves the original string", async () => {
    const schema = { type: "object", properties: { value: { anyOf: [{ type: "string" }, { type: "object" }] } }, required: ["value"] };
    const result = await exercise("string_union", schema, { value: '{"kind":"request"}' });
    assert.deepEqual(result.executed, [{ value: '{"kind":"request"}' }]);
});
for (const [label, payload] of Object.entries({ duplicate: '{"count":1,"count":2}', rounded: '{"count":9007199254740993}', rounded_decimal: '{"count":0.1234567890123456789}' })) {
    test(`lossy JSON container is rejected: ${label}`, async () => {
        const schema = { type: "object", properties: { payload: { type: "object", properties: { count: { type: "number" } }, required: ["count"] } }, required: ["payload"] };
        const result = await exercise(`lossy_${label}`, schema, { payload });
        assert.deepEqual(result.executed, []);
        assert.equal(result.result.isError, true);
    });
}
test("schema references and array-item strings use the same restoration", async () => {
    const schema = { type: "object", $defs: { entry: { type: "object", properties: { kind: { const: "request" } }, required: ["kind"], additionalProperties: false } }, properties: { rows: { type: "array", items: { oneOf: [{ $ref: "#/$defs/entry" }] } } }, required: ["rows"] };
    const result = await exercise("referenced_rows", schema, { rows: ['{"kind":"request"}'] });
    assert.deepEqual(result.executed, [{ rows: [{ kind: "request" }] }]);
});
//# sourceMappingURL=tool-argument-recovery.test.js.map