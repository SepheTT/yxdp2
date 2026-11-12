import assert from "node:assert/strict";
import test from "node:test";
import { readFileSync } from "node:fs";
import { canonicalSha256 } from "../contracts.js";
import { measureControlledNextInput } from "../runtime/controlled-input-measurement.js";
import { compactActiveControlledToolHistory, projectControlledGeneratorRequest, projectControlledContinuation } from "../runtime/isolated-review-context.js";
import { AgentRuntimeService } from "../runtime/agent-runtime.js";
import { limitModelToolResults } from "../runtime/tool-result-limit.js";
import { cleanupTestResources, createPostgresTestDatabase, getPostgresTestDsn } from "./postgres-test-utils.js";
const bytes = (value) => Buffer.byteLength(JSON.stringify(value), "utf8");
function fixture() {
    const old = { contract_version: "default-agent-controlled-excerpt-tool/v22", phase: "find", terminal: false,
        allowed_actions: ["find", "read", "explain", "stop"], units: [{ unit_ref: "old", text: "旧资料".repeat(15_000) }] };
    const raw = { run_id: "run", attempt_id: "attempt", session_id: "session", logical_call_id: "call",
        context: { systemPrompt: "规则".repeat(5000), messages: [
                { role: "user", content: "原始问题", timestamp: 1 },
                { role: "toolResult", toolName: "document_source_quote", toolCallId: "old-call",
                    content: [{ type: "text", text: JSON.stringify(old) }], timestamp: 2 },
            ], tools: [{ name: "document_source_quote", parameters: { type: "object", properties: {
                            action: { type: "string", enum: ["query", "find", "read", "explain", "review", "stop"] },
                            read_ref: { type: "string" }, evidence_gap: { type: "string" }, literal_keyword: { type: "string" },
                            explanation_segments: { type: "array", items: { type: "object", properties: {
                                        text: { type: "string" }, evidence_refs: { type: "array", items: { type: "string" } },
                                    } } },
                        } } }] }, options: { maxTokens: 16384 } };
    const payload = projectControlledGeneratorRequest(compactActiveControlledToolHistory(raw));
    const basis = { payload: raw, generatorContractVersion: null };
    const assistant = { message: { role: "assistant", timestamp: 3,
            content: [{ type: "toolCall", id: "read-call", name: "document_source_quote", arguments: { action: "read" } }] } };
    const snapshot = { run_id: "run", attempt_id: "attempt", session_id: "session",
        terminal_outcome: null, result_committed: false, assistant_id: "assistant", assistant,
        state: { phase: { kind: "tools", batch: { assistantEntryId: "assistant",
                    calls: [{ resultEntryId: "invocation", sourceIndex: 0, status: "executing" }] } } },
        fact: { schema_version: "agent-terminal-model-payload/v3", run_id: "run", attempt_id: "attempt",
            payload, payload_hash: canonicalSha256(payload), input_bytes: bytes(payload),
            measurement_basis: basis, measurement_basis_hash: canonicalSha256(basis) } };
    const result = { ...old, phase: "read", units: Array.from({ length: 10 }, (_, i) => ({ unit_ref: `new-${i}`, text: "完整条件".repeat(700) })),
        read_refs: [{ read_ref: "new-cursor", read_kind: "next_window", read_required: true }] };
    const input = { schema_version: "agent-next-input-measurement/v1", attempt_id: "attempt", invocation_id: "invocation",
        current_model_payload_hash: canonicalSha256(payload), public_result: result, public_result_hash: canonicalSha256(result) };
    return { raw, snapshot, input, result, assistant };
}
test("input measurement uses the same final cap as a resumed model request", () => {
    const f = fixture();
    f.raw.context.messages.unshift({ role: "toolResult", toolName: "other_tool", toolCallId: "other",
        content: [{ type: "text", text: "中".repeat(300000) }], timestamp: 1 });
    const payload = limitModelToolResults(f.raw);
    const basis = { payload: structuredClone(f.raw), generatorContractVersion: null };
    Object.assign(f.snapshot.fact, { payload, payload_hash: canonicalSha256(payload), input_bytes: bytes(payload),
        measurement_basis: basis, measurement_basis_hash: canonicalSha256(basis) });
    f.input.current_model_payload_hash = canonicalSha256(payload);
    const measured = measureControlledNextInput("run", f.input, f.snapshot);
    const next = structuredClone(f.raw);
    next.context.messages.push(f.assistant.message, { role: "toolResult", toolCallId: "read-call",
        toolName: "document_source_quote", content: [{ type: "text", text: JSON.stringify(f.result) }],
        isError: false, timestamp: 9_999_999_999_999 });
    const final = limitModelToolResults(projectControlledContinuation(next));
    assert.equal(measured.input_bytes, bytes(final));
    assert.equal(measured.measured_template_hash, canonicalSha256(final));
});
test("new full result uses shared compaction and dynamic schema for every action candidate", () => {
    for (const actions of [["find", "read", "explain", "stop"], ["explain", "stop"], ["stop"]]) {
        const f = fixture();
        f.result.allowed_actions = actions;
        f.input.public_result_hash = canonicalSha256(f.result);
        const before = structuredClone(f.snapshot);
        const measured = measureControlledNextInput("run", f.input, f.snapshot);
        const next = structuredClone(f.raw);
        next.context.messages.push(f.assistant.message, { role: "toolResult", toolName: "document_source_quote", toolCallId: "read-call",
            content: [{ type: "text", text: JSON.stringify(f.result) }], isError: false, timestamp: 9_999_999_999_999 });
        const projected = projectControlledGeneratorRequest(compactActiveControlledToolHistory(next));
        assert.equal(measured.input_bytes, bytes(projected));
        assert.equal(measured.measured_template_hash, canonicalSha256(projected));
        assert.ok(bytes(next) > 192_000);
        assert.ok(Number(measured.input_bytes) < 192_000);
        assert.deepEqual(JSON.parse(projected.context.messages.at(-1).content[0].text), f.result);
        assert.deepEqual(projected.context.tools[0].parameters.properties.action.enum, actions);
        if (actions.includes("explain"))
            assert.deepEqual(projected.context.tools[0].parameters.properties.explanation_segments.items.properties.evidence_refs.items.enum, f.result.units.map(u => u.unit_ref));
        if (actions.includes("read"))
            assert.deepEqual(projected.context.tools[0].parameters.properties.read_ref.enum, ["new-cursor"]);
        assert.deepEqual(f.snapshot, before);
    }
});
test("large latest evidence remains over the existing limit even when old evidence compacts", () => {
    const f = fixture();
    f.result.units[0].text = "完整证据".repeat(30_000);
    f.input.public_result_hash = canonicalSha256(f.result);
    assert.ok(Number(measureControlledNextInput("run", f.input, f.snapshot).input_bytes) > 192_000);
});
test("wrong identity, stale model, result tampering, completed call and corrupt basis fail closed", () => {
    const cases = [
        (f) => { f.input.attempt_id = "other"; },
        (f) => { f.input.invocation_id = "other"; },
        (f) => { f.input.current_model_payload_hash = "a".repeat(64); },
        (f) => { f.input.public_result_hash = "a".repeat(64); },
        (f) => { f.snapshot.run_id = "other"; },
        (f) => { f.snapshot.terminal_outcome = "succeeded"; },
        (f) => { f.snapshot.result_committed = true; },
        (f) => { f.snapshot.fact.measurement_basis.payload.context.tools = []; },
        (f) => { f.snapshot.state.phase.batch.calls[0].status = "completed"; },
        (f) => { f.snapshot.state.phase.batch.calls.push({}); },
        (f) => { f.snapshot.assistant_id = "other"; },
    ];
    for (const mutate of cases) {
        const f = fixture();
        mutate(f);
        assert.throws(() => measureControlledNextInput("run", f.input, f.snapshot), /agent_runtime_input_measurement_/);
    }
    assert.throws(() => measureControlledNextInput("run", fixture().input, undefined), /identity_mismatch/);
});
test("Postgres measurement reads a pending call without leases, writes or model dispatch", async () => {
    const db = await createPostgresTestDatabase();
    const service = new AgentRuntimeService({
        enabled: true, host: "127.0.0.1", port: 8091, serviceToken: undefined,
        pythonGatewayUrl: undefined, pythonServiceToken: undefined,
        pgDsn: getPostgresTestDsn(), pgDsnSource: "environment",
        pgSchema: db.schema, pgPoolMax: 1, leaseTtlMs: 30_000, leaseHeartbeatMs: 10_000,
        testOnlyEffectProbeEnabled: false,
    });
    try {
        const f = fixture();
        const schema = `"${db.schema}"`;
        await db.pool.query(`INSERT INTO ${schema}.agent_sessions
      (session_id,created_at_ms,storage_version,next_seq) VALUES ('session',1,1,5)`);
        await db.pool.query(`INSERT INTO ${schema}.agent_operation_index
      (session_id,operation_id,run_id,attempt_id,engine_state,snapshot,updated_seq)
      VALUES ('session','operation','run','attempt','running','{}',1)`);
        await db.pool.query(`INSERT INTO ${schema}.agent_entries
      (session_id,id,seq,timestamp_ms,entry_type,payload) VALUES ('session','assistant',2,3,'message',$1)`, [JSON.stringify(f.assistant)]);
        // Postgres stores entry identity in its own column, not inside payload.
        assert.equal((await db.pool.query(`SELECT payload->>'id' AS embedded_id FROM ${schema}.agent_entries`)).rows[0].embedded_id, null);
        await db.pool.query(`INSERT INTO ${schema}.agent_registers
      (session_id,namespace,register_key,value,seq) VALUES
      ('session','fact.custom','yxdp.model-input-budget/run',$1,3),
      ('session','op.state','operation',$2,4)`, [JSON.stringify(f.snapshot.fact), JSON.stringify(f.snapshot.state)]);
        const before = await db.pool.query(`SELECT * FROM ${schema}.agent_sessions`);
        assert.deepEqual(await service.measureNextInput("run", f.input), measureControlledNextInput("run", f.input, f.snapshot));
        assert.deepEqual((await db.pool.query(`SELECT * FROM ${schema}.agent_sessions`)).rows, before.rows);
        await assert.rejects(service.measureNextInput("run", { ...f.input, invocation_id: "stale" }), /invocation_mismatch/);
        await db.pool.query(`UPDATE ${schema}.agent_operation_index SET terminal_outcome='succeeded'`);
        await assert.rejects(service.measureNextInput("run", f.input), /identity_mismatch/);
    }
    finally {
        await cleanupTestResources(() => service.close(), () => db.cleanup());
    }
});
test("v3 captures measure exact serialized dispatch and retain raw Host hashes", () => {
    const captures = JSON.parse(readFileSync("src/test/fixtures/generator-projection-capture.json", "utf8"));
    for (const capture of captures) {
        const f = fixture(), raw = f.raw;
        const authorizedQuote = structuredClone(raw.context.tools[0]);
        raw.context = structuredClone(capture.request.context);
        raw.context.tools = raw.context.tools.map((t) => t.name === "document_source_quote" ? authorizedQuote : t);
        const result = JSON.parse(raw.context.messages.findLast((m) => m.role === "toolResult").content[0].text);
        result.evidence_presentation_version = "document-evidence-presentation/v3";
        const current = projectControlledContinuation(raw), basis = { payload: raw, generatorContractVersion: null };
        Object.assign(f.snapshot.fact, { payload: current, payload_hash: canonicalSha256(current), input_bytes: bytes(current),
            measurement_basis: basis, measurement_basis_hash: canonicalSha256(basis) });
        Object.assign(f.input, { public_result: result, public_result_hash: canonicalSha256(result), current_model_payload_hash: canonicalSha256(current) });
        const before = structuredClone(f.snapshot), measured = measureControlledNextInput("run", f.input, f.snapshot);
        const next = structuredClone(raw);
        next.context.messages.push(f.assistant.message, { role: "toolResult", toolName: "document_source_quote", toolCallId: "read-call",
            content: [{ type: "text", text: JSON.stringify(result) }], isError: false, timestamp: 9_999_999_999_999 });
        const dispatch = projectControlledContinuation(next);
        assert.equal(measured.input_bytes, bytes(dispatch));
        assert.equal(measured.measured_template_hash, canonicalSha256(dispatch));
        assert.deepEqual(f.snapshot, before);
        assert.equal(f.input.public_result_hash, canonicalSha256(result));
    }
});
//# sourceMappingURL=controlled-input-measurement.test.js.map