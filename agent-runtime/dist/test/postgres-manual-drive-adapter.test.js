import assert from "node:assert/strict";
import test from "node:test";
import { createModels, fauxAssistantMessage, fauxProvider } from "@earendil-works/pi-ai";
import { Phase2ManualDriveAdapter } from "../runtime/manual-drive-adapter.js";
import { createPostgresTestDatabase } from "./postgres-test-utils.js";
test("PostgreSQL-backed manual adapter keeps Pi state and yxdp carriers in the same canonical stores", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const session = await database.repository.create({ id: "session-phase2-postgres" });
        const faux = fauxProvider();
        faux.setResponses([fauxAssistantMessage("postgres synthetic completed")]);
        const models = createModels();
        models.setProvider(faux.provider);
        const adapter = await Phase2ManualDriveAdapter.create({ session, models, model: faux.getModel() });
        try {
            const prepared = await adapter.prepare({
                body: {
                    run_id: "run-phase2-postgres",
                    session_id: session.metadata.id,
                    initial_messages: [{ role: "user", content: "postgres prepare", timestamp: 1_723_597_444_123 }],
                    initial_grant_id: "grant-phase2-postgres",
                    prepare_request_id: "prepare-phase2-postgres",
                },
                grantExpiresAt: "2026-08-15T02:02:03.004000Z",
                attemptId: "0198b0e4-1b40-7000-8000-000000000002",
                createdAt: "2026-08-15T01:02:03.004000Z",
            });
            assert.equal(faux.state.callCount, 0);
            assert.ok(await session.getRegister("op.meta", prepared.operation_id));
            assert.ok(await session.getRegister("op.state", prepared.operation_id));
            assert.ok(await session.getRegister("pending.entry", prepared.pi_entry_ids.run_binding_entry_id));
            assert.ok(await session.getRegister("fact.custom", "yxdp.run/run-phase2-postgres"));
            const driven = await adapter.drivePrepared(prepared.operation_id);
            assert.equal(driven.ok, true);
            assert.equal(faux.state.callCount, 1);
            assert.equal(await session.getRegister("op.meta", prepared.operation_id), undefined);
            assert.equal(await session.getRegister("op.state", prepared.operation_id), undefined);
            assert.equal(await session.getRegister("pending.entry", prepared.pi_entry_ids.run_binding_entry_id), undefined);
            assert.equal((await session.getEntry(prepared.pi_entry_ids.run_binding_entry_id))?.type, "custom");
        }
        finally {
            await adapter.close();
        }
    }
    finally {
        await database.cleanup();
    }
});
//# sourceMappingURL=postgres-manual-drive-adapter.test.js.map