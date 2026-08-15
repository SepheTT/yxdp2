import assert from "node:assert/strict";
import test from "node:test";
import { createModels, fauxAssistantMessage, fauxProvider } from "@earendil-works/pi-ai";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
import { YxdpRunProjection } from "../runtime/event-projector.js";
import { createPostgresTestDatabase } from "./postgres-test-utils.js";
test("real run carriers project open and terminal lookup and rebuild into a new cursor epoch", async () => {
    const database = await createPostgresTestDatabase({ projections: [new YxdpRunProjection()] });
    const sessionId = "session-phase3-projection";
    const runId = "run-phase3-projection";
    try {
        const session = await database.repository.create({ id: sessionId });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage("model stop is not product completion")]);
        const models = createModels();
        models.setProvider(faux.provider);
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel() });
        const prepared = await adapter.prepare({
            body: {
                run_id: runId,
                session_id: sessionId,
                initial_messages: [{ role: "user", content: "projection test", timestamp: 1_723_597_444_123 }],
                initial_grant_id: "grant-phase3-projection",
                prepare_request_id: "prepare-phase3-projection",
            },
            grantExpiresAt: "2026-08-15T02:02:03.004000Z",
            attemptId: "0198b0e4-1b40-7000-8000-000000000003",
            createdAt: "2026-08-15T01:02:03.004000Z",
        });
        const open = await database.pool.query(`
      SELECT engine_state, run_id FROM "${database.schema}".agent_operation_index WHERE run_id = $1
    `, [runId]);
        assert.deepEqual(open.rows, [{ engine_state: "prepared", run_id: runId }]);
        await adapter.activateGrant(prepared.operation_id, prepared.initial_grant_id, "2026-08-15T02:02:03.004000Z");
        const running = await database.pool.query(`
      SELECT engine_state FROM "${database.schema}".agent_operation_index WHERE run_id = $1
    `, [runId]);
        assert.deepEqual(running.rows, [{ engine_state: "running" }]);
        const driven = await adapter.drivePrepared(prepared.operation_id);
        assert.equal(driven.ok, true);
        const terminal = await database.pool.query(`
      SELECT engine_state, terminal_outcome
      FROM "${database.schema}".agent_operation_index
      WHERE run_id = $1
    `, [runId]);
        assert.deepEqual(terminal.rows, [{ engine_state: "terminal", terminal_outcome: "failed" }]);
        assert.equal(await session.getCustomFact(`yxdp.run/${runId}`), undefined);
        const terminalEntry = await session.findEntry({ type: "custom", customType: "yxdp.run-terminal.v1", order: "desc" });
        assert.equal(terminalEntry?.type, "custom");
        if (terminalEntry?.type !== "custom" || typeof terminalEntry.data !== "object" || terminalEntry.data === null || Array.isArray(terminalEntry.data)) {
            throw new Error("expected terminal entry");
        }
        assert.equal(terminalEntry.data.terminal_outcome, "failed");
        assert.equal(terminalEntry.data.qualifying_completion_receipt_ref, null);
        const before = await database.pool.query(`
      SELECT cursor_epoch, event_type
      FROM "${database.schema}".agent_events
      WHERE session_id = $1
      ORDER BY seq
    `, [sessionId]);
        assert.ok(before.rows.some((row) => row.event_type === "run.accepted"));
        assert.ok(before.rows.some((row) => row.event_type === "run.failed"));
        await adapter.close();
        const metadata = (await database.repository.list()).find((item) => item.id === sessionId);
        if (metadata === undefined)
            throw new Error("missing session metadata");
        const epoch = await database.repository.rebuildProjections(metadata);
        assert.equal(epoch, Number(before.rows[0]?.cursor_epoch ?? "1") + 1);
        const rebuilt = await database.pool.query(`
      SELECT engine_state, terminal_outcome
      FROM "${database.schema}".agent_operation_index
      WHERE run_id = $1
    `, [runId]);
        assert.deepEqual(rebuilt.rows, [{ engine_state: "terminal", terminal_outcome: "failed" }]);
        const rebuiltEvents = await database.pool.query(`
      SELECT cursor_epoch, event_type
      FROM "${database.schema}".agent_events
      WHERE session_id = $1
      ORDER BY seq
    `, [sessionId]);
        assert.ok(rebuiltEvents.rows.every((row) => Number(row.cursor_epoch) === epoch));
        assert.ok(rebuiltEvents.rows.every((row) => row.event_type === "run.snapshot"));
    }
    finally {
        await database.cleanup();
    }
});
test("active run fact rebuilds running lookup without a control journal", async () => {
    const database = await createPostgresTestDatabase({ projections: [new YxdpRunProjection()] });
    const sessionId = "session-phase3-running-rebuild";
    const runId = "run-phase3-running-rebuild";
    try {
        const session = await database.repository.create({ id: sessionId });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage("unused")]);
        const models = createModels();
        models.setProvider(faux.provider);
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel() });
        const prepared = await adapter.prepare({
            body: {
                run_id: runId,
                session_id: sessionId,
                initial_messages: [{ role: "user", content: "running rebuild", timestamp: 1_723_597_444_123 }],
                initial_grant_id: "grant-running-rebuild",
                prepare_request_id: "prepare-running-rebuild",
            },
            grantExpiresAt: "2026-08-15T02:02:03.004000Z",
            attemptId: "0198b0e4-1b40-7000-8000-000000000004",
            createdAt: "2026-08-15T01:02:03.004000Z",
        });
        await adapter.activateGrant(prepared.operation_id, prepared.initial_grant_id, "2026-08-15T02:02:03.004000Z");
        await adapter.close();
        const metadata = (await database.repository.list()).find((item) => item.id === sessionId);
        if (metadata === undefined)
            throw new Error("missing session metadata");
        await database.repository.rebuildProjections(metadata);
        const rebuilt = await database.pool.query(`
      SELECT engine_state FROM "${database.schema}".agent_operation_index WHERE run_id = $1
    `, [runId]);
        assert.deepEqual(rebuilt.rows, [{ engine_state: "running" }]);
    }
    finally {
        await database.cleanup();
    }
});
//# sourceMappingURL=run-projection.test.js.map