import assert from "node:assert/strict";
import { test } from "node:test";
import { PostgresDataCorruptionError, PostgresSessionRepository, PostgresWriterLeaseLostError, } from "../postgres/index.js";
import { createPostgresTestDatabase } from "./postgres-test-utils.js";
function operationMutation(value, updatedSeq) {
    if (typeof value !== "object" || value === null || Array.isArray(value) || typeof value.operationId !== "string") {
        throw new Error("synthetic operation fixture is invalid");
    }
    return {
        kind: "operation.upsert",
        operationId: value.operationId,
        updatedSeq,
        snapshot: value,
        engineState: typeof value.state === "string" ? value.state : "synthetic",
    };
}
function eventMutation(value, sourceSeq) {
    if (typeof value !== "object" ||
        value === null ||
        Array.isArray(value) ||
        typeof value.eventId !== "string" ||
        typeof value.eventType !== "string" ||
        !("payload" in value)) {
        throw new Error("synthetic event fixture is invalid");
    }
    return {
        kind: "event.append",
        eventId: value.eventId,
        eventType: value.eventType,
        sourceSeq,
        payload: value.payload,
    };
}
function mutationsFromWrites(writes) {
    const mutations = [];
    for (const write of writes) {
        if (write.kind !== "register" || write.op !== "set" || write.namespace !== "fact.custom")
            continue;
        if (write.key === "projection.fail")
            throw new Error("synthetic projector failure");
        if (write.key === "projection.operation")
            mutations.push(operationMutation(write.value, write.seq));
        if (write.key === "projection.event")
            mutations.push(eventMutation(write.value, write.seq));
    }
    return mutations;
}
function mutationsFromSnapshot(snapshot) {
    const mutations = [];
    for (const register of snapshot.registers) {
        if (register.namespace !== "fact.custom")
            continue;
        if (register.key === "projection.operation")
            mutations.push(operationMutation(register.value, register.seq));
        if (register.key === "projection.event")
            mutations.push(eventMutation(register.value, register.seq));
    }
    return mutations;
}
const syntheticProjection = {
    name: "phase1-synthetic-projection",
    projectCommit: ({ writes }) => mutationsFromWrites(writes),
    rebuild: mutationsFromSnapshot,
};
function usage(input, output) {
    return {
        input,
        output,
        cacheRead: 0,
        cacheWrite: 0,
        totalTokens: input + output,
        cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
    };
}
test("migrations are idempotent and create exactly the frozen Node-owned tables", async () => {
    const database = await createPostgresTestDatabase();
    try {
        await database.repository.migrate();
        const result = await database.pool.query(`
      SELECT table_name
      FROM information_schema.tables
      WHERE table_schema = $1
      ORDER BY table_name
    `, [database.schema]);
        assert.deepEqual(result.rows.map((row) => row.table_name), [
            "agent_entries",
            "agent_events",
            "agent_operation_index",
            "agent_registers",
            "agent_session_stats",
            "agent_sessions",
            "agent_usage_ledger",
            "agent_writer_leases",
            "session_deletion_requests",
        ]);
        const indexes = await database.pool.query(`
      SELECT indexname
      FROM pg_indexes
      WHERE schemaname = $1 AND tablename = 'agent_entries'
      ORDER BY indexname
    `, [database.schema]);
        assert.ok(indexes.rows.some((row) => row.indexname === "agent_entries_parent_idx"));
    }
    finally {
        await database.cleanup();
    }
});
test("session deletion is cursor-fenced, idempotent, and survives session cascade", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const session = await database.repository.create({ id: "delete-idempotent" });
        await session.close();
        const first = await database.repository.deleteIdempotent("delete-idempotent", "delete-request-1", 1);
        assert.deepEqual(first, {
            session_id: "delete-idempotent",
            deleted: true,
            already_absent: false,
            request_id: "delete-request-1",
        });
        assert.deepEqual(await database.repository.deleteIdempotent("delete-idempotent", "delete-request-1", 1), first);
        await assert.rejects(database.repository.deleteIdempotent("different-session", "delete-request-1", 1), /deletion request conflict/);
        const tombstone = await database.pool.query(`
      SELECT session_id, result_json FROM "${database.schema}".session_deletion_requests
      WHERE request_id = 'delete-request-1'
    `);
        assert.equal(tombstone.rows[0]?.session_id, "delete-idempotent");
        assert.equal(tombstone.rows[0]?.result_json.request_id, "delete-request-1");
    }
    finally {
        await database.cleanup();
    }
});
test("canonical stores and extension projections commit all-or-none", async () => {
    const database = await createPostgresTestDatabase({ projections: [syntheticProjection] });
    try {
        const { storage } = await database.repository.createStorage({ id: "atomic" });
        const committed = await storage.commit({
            writes: [
                { kind: "entry", entry: { id: "root", parentId: null, type: "custom", customType: "root" } },
                { kind: "register", op: "set", namespace: "lane.leaf", key: "main", value: "root" },
                { kind: "usage", row: { id: "usage-1", usage: usage(2, 3), adjustment: false, entryId: "root" } },
                {
                    kind: "register",
                    op: "set",
                    namespace: "fact.custom",
                    key: "projection.operation",
                    value: { operationId: "op-1", state: "running" },
                },
                {
                    kind: "register",
                    op: "set",
                    namespace: "fact.custom",
                    key: "projection.event",
                    value: { eventId: "event-1", eventType: "synthetic.updated", payload: { state: "running" } },
                },
            ],
        });
        assert.equal(committed.seqs.length, 5);
        const before = await database.pool.query(`SELECT next_seq FROM "${database.schema}".agent_sessions WHERE session_id = 'atomic'`);
        const countsBefore = await database.pool.query(`
      SELECT
        (SELECT count(*) FROM "${database.schema}".agent_entries WHERE session_id = 'atomic') AS entries,
        (SELECT count(*) FROM "${database.schema}".agent_usage_ledger WHERE session_id = 'atomic') AS usage,
        (SELECT count(*) FROM "${database.schema}".agent_operation_index WHERE session_id = 'atomic') AS operations,
        (SELECT count(*) FROM "${database.schema}".agent_events WHERE session_id = 'atomic') AS events
    `);
        assert.deepEqual(countsBefore.rows[0], { entries: "1", usage: "1", operations: "1", events: "1" });
        await assert.rejects(storage.commit({
            writes: [
                { kind: "entry", entry: { id: "rolled-back", parentId: "root", type: "custom", customType: "child" } },
                { kind: "usage", row: { id: "rolled-back-usage", usage: usage(9, 9), adjustment: true } },
                { kind: "register", op: "set", namespace: "fact.custom", key: "projection.fail", value: true },
            ],
        }), /synthetic projector failure/);
        assert.equal((await storage.getEntries(["rolled-back"])).size, 0);
        assert.equal((await storage.scanUsage({ order: "asc" })).length, 1);
        assert.equal(await storage.getRegister("fact.custom", "projection.fail"), undefined);
        const after = await database.pool.query(`SELECT next_seq FROM "${database.schema}".agent_sessions WHERE session_id = 'atomic'`);
        assert.equal(after.rows[0]?.next_seq, before.rows[0]?.next_seq);
    }
    finally {
        await database.cleanup();
    }
});
test("concurrent writers are exclusive and every stale-fence write kind is rejected after takeover", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const session = await database.repository.create({ id: "exclusive" });
        const metadata = session.metadata;
        await session.close();
        const peer = new PostgresSessionRepository({ pool: database.pool, schema: database.schema });
        const contenders = await Promise.allSettled([
            database.repository.open(metadata),
            peer.open(metadata),
        ]);
        assert.equal(contenders.filter((result) => result.status === "fulfilled").length, 1);
        assert.equal(contenders.filter((result) => result.status === "rejected").length, 1);
        for (const contender of contenders) {
            if (contender.status === "fulfilled")
                await contender.value.close();
        }
        await peer.close();
        const stale = await database.repository.createStorage({ id: "takeover" });
        await database.pool.query(`UPDATE "${database.schema}".agent_writer_leases SET expires_at = clock_timestamp() - interval '1 second' WHERE session_id = 'takeover'`);
        const takeoverRepo = new PostgresSessionRepository({ pool: database.pool, schema: database.schema });
        const current = await takeoverRepo.open(stale.metadata);
        const staleWrites = [
            { writes: [{ kind: "entry", entry: { id: "stale-entry", parentId: null, type: "custom", customType: "stale" } }] },
            { writes: [{ kind: "register", op: "set", namespace: "fact.custom", key: "stale", value: true }] },
            { writes: [{ kind: "usage", row: { id: "stale-usage", usage: usage(1, 1), adjustment: false } }] },
        ];
        for (const transaction of staleWrites) {
            await assert.rejects(stale.storage.commit(transaction), PostgresWriterLeaseLostError);
        }
        await current.close();
        await takeoverRepo.close();
    }
    finally {
        await database.cleanup();
    }
});
test("heartbeat retries transient failure while persistent failure still yields expiry takeover", async () => {
    let failuresRemaining = 1;
    const database = await createPostgresTestDatabase({
        beforeLeaseHeartbeat: () => {
            if (failuresRemaining > 0) {
                failuresRemaining -= 1;
                throw new Error("injected heartbeat transport failure");
            }
        },
    });
    try {
        const handle = await database.repository.createStorage({ id: "heartbeat" });
        assert.equal(await handle.storage.heartbeat(), "transient_failure");
        await handle.storage.commit({
            writes: [{ kind: "register", op: "set", namespace: "fact.custom", key: "after-transient", value: true }],
        });
        assert.equal(await handle.storage.heartbeat(), "renewed");
        failuresRemaining = Number.POSITIVE_INFINITY;
        assert.equal(await handle.storage.heartbeat(), "transient_failure");
        await database.pool.query(`UPDATE "${database.schema}".agent_writer_leases SET expires_at = clock_timestamp() - interval '1 second' WHERE session_id = 'heartbeat'`);
        const takeoverRepo = new PostgresSessionRepository({ pool: database.pool, schema: database.schema });
        const current = await takeoverRepo.open(handle.metadata);
        await assert.rejects(handle.storage.commit({
            writes: [{ kind: "register", op: "set", namespace: "fact.custom", key: "stale", value: true }],
        }), PostgresWriterLeaseLostError);
        await current.close();
        await takeoverRepo.close();
    }
    finally {
        await database.cleanup();
    }
});
test("unknown namespaces, dangling references, and malformed stored JSON fail closed", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const { storage } = await database.repository.createStorage({ id: "corruption" });
        await assert.rejects(storage.commit({
            writes: [
                {
                    kind: "register",
                    op: "set",
                    namespace: "unknown.namespace",
                    key: "bad",
                    value: true,
                },
            ],
        }), /Unknown register namespace/);
        await assert.rejects(storage.commit({
            writes: [{ kind: "entry", entry: { id: "orphan", parentId: "missing", type: "custom", customType: "bad" } }],
        }), /Missing parent entry/);
        await assert.rejects(storage.commit({
            writes: [{ kind: "register", op: "set", namespace: "lane.leaf", key: "main", value: "missing" }],
        }), /unknown entry/);
        await storage.commit({
            writes: [{ kind: "entry", entry: { id: "valid", parentId: null, type: "custom", customType: "valid" } }],
        });
        await database.pool.query(`UPDATE "${database.schema}".agent_entries SET payload = '"corrupt"'::jsonb WHERE session_id = 'corruption' AND id = 'valid'`);
        await assert.rejects(storage.getEntries(["valid"]), /Invalid entry row/);
        await storage.commit({
            writes: [
                {
                    kind: "register",
                    op: "set",
                    namespace: "op.meta",
                    key: "op-valid",
                    value: {
                        operationId: "op-valid",
                        lane: "main",
                        sourceLeafId: null,
                        startedAt: 1,
                        intent: { kind: "run", promptEntryIds: [] },
                    },
                },
            ],
        });
        await database.pool.query(`UPDATE "${database.schema}".agent_registers
       SET value = jsonb_set(value, '{operationId}', '"op-corrupt"'::jsonb)
       WHERE session_id = 'corruption' AND namespace = 'op.meta' AND register_key = 'op-valid'`);
        await assert.rejects(storage.commit({ writes: [] }), /op.meta key must equal operationId/);
    }
    finally {
        await database.cleanup();
    }
});
test("projection rebuild restores stats and extension snapshots while branch reads stay canonical", async () => {
    const database = await createPostgresTestDatabase({ projections: [syntheticProjection] });
    try {
        const session = await database.repository.create({ id: "rebuild" });
        await session.mutate("main", (mutator) => mutator.commit({
            writes: [
                {
                    kind: "entry",
                    entry: {
                        id: "root",
                        parentId: null,
                        type: "message",
                        message: { role: "user", content: "fixture", timestamp: 1 },
                    },
                },
                { kind: "register", op: "set", namespace: "lane.leaf", key: "main", value: "root" },
                { kind: "usage", row: { id: "usage", usage: usage(4, 5), adjustment: false, entryId: "root" } },
                {
                    kind: "register",
                    op: "set",
                    namespace: "fact.custom",
                    key: "projection.operation",
                    value: { operationId: "op-rebuild", state: "running" },
                },
                {
                    kind: "register",
                    op: "set",
                    namespace: "fact.custom",
                    key: "projection.event",
                    value: { eventId: "event-rebuild", eventType: "synthetic.snapshot", payload: { state: "running" } },
                },
            ],
        }));
        const entriesBefore = await session.findEntries({ order: "asc" });
        const statsBefore = await session.getStats();
        const metadata = session.metadata;
        await session.close();
        const epochBefore = await database.pool.query(`SELECT cursor_epoch FROM "${database.schema}".agent_sessions WHERE session_id = 'rebuild'`);
        await database.pool.query(`
      DELETE FROM "${database.schema}".agent_session_stats WHERE session_id = 'rebuild';
      DELETE FROM "${database.schema}".agent_operation_index WHERE session_id = 'rebuild';
      DELETE FROM "${database.schema}".agent_events WHERE session_id = 'rebuild';
    `);
        const epochAfter = await database.repository.rebuildProjections(metadata);
        assert.equal(epochAfter, Number(epochBefore.rows[0]?.cursor_epoch) + 1);
        const reopened = await database.repository.open(metadata);
        assert.deepEqual(await reopened.findEntries({ order: "asc" }), entriesBefore);
        assert.deepEqual(await reopened.findEntriesOnBranch(), entriesBefore);
        assert.deepEqual(await reopened.getStats(), statsBefore);
        const projections = await database.pool.query(`
      SELECT
        (SELECT count(*) FROM "${database.schema}".agent_operation_index WHERE session_id = 'rebuild') AS operations,
        (SELECT count(*) FROM "${database.schema}".agent_events WHERE session_id = 'rebuild' AND cursor_epoch = $1) AS events
    `, [epochAfter]);
        assert.deepEqual(projections.rows[0], { operations: "1", events: "1" });
        await reopened.close();
    }
    finally {
        await database.cleanup();
    }
});
test("ten-thousand-entry branches stay linear and scan from canonical parents", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const { storage } = await database.repository.createStorage({ id: "long-branch" });
        await database.pool.query(`
      INSERT INTO "${database.schema}".agent_entries
        (session_id, id, seq, parent_id, timestamp_ms, entry_type, custom_type, payload)
      SELECT
        'long-branch',
        'entry-' || index,
        index + 2,
        CASE WHEN index = 1 THEN NULL ELSE 'entry-' || (index - 1) END,
        index,
        'custom',
        'long-branch',
        '{}'::jsonb
      FROM generate_series(1, 10000) AS generated(index)
    `);
        await database.pool.query(`UPDATE "${database.schema}".agent_sessions SET next_seq = 10003 WHERE session_id = 'long-branch'`);
        const before = await database.pool.query(`
      SELECT count(*) AS entries
      FROM "${database.schema}".agent_entries
      WHERE session_id = 'long-branch'
    `);
        assert.equal(before.rows[0]?.entries, "10000");
        assert.deepEqual((await storage.scanBranch({ start: "entry-10000", order: "newestFirst", limit: 3 })).map((entry) => entry.id), ["entry-10000", "entry-9999", "entry-9998"]);
        assert.deepEqual((await storage.scanBranch({ start: "entry-10000", order: "oldestFirst", limit: 3 })).map((entry) => entry.id), ["entry-1", "entry-2", "entry-3"]);
        await storage.commit({
            writes: [
                {
                    kind: "entry",
                    entry: { id: "entry-10001", parentId: "entry-10000", type: "custom", customType: "long-branch" },
                },
            ],
        });
        const after = await database.pool.query(`
      SELECT count(*) AS entries
      FROM "${database.schema}".agent_entries
      WHERE session_id = 'long-branch'
    `);
        assert.equal(after.rows[0]?.entries, "10001");
        assert.deepEqual((await storage.scanBranch({ start: "entry-10001", order: "newestFirst", limit: 2 })).map((entry) => entry.id), ["entry-10001", "entry-10000"]);
    }
    finally {
        await database.cleanup();
    }
});
test("recursive branch scans fail closed on cyclic or non-monotonic parent chains", async () => {
    const database = await createPostgresTestDatabase();
    try {
        const { storage } = await database.repository.createStorage({ id: "branch-corruption" });
        await storage.commit({
            writes: [
                { kind: "entry", entry: { id: "root", parentId: null, type: "custom", customType: "node" } },
                { kind: "entry", entry: { id: "child", parentId: "root", type: "custom", customType: "node" } },
            ],
        });
        await database.pool.query(`UPDATE "${database.schema}".agent_entries SET parent_id = 'child' WHERE session_id = 'branch-corruption' AND id = 'root'`);
        await assert.rejects(storage.scanBranch({ start: "child", order: "newestFirst" }), PostgresDataCorruptionError);
    }
    finally {
        await database.cleanup();
    }
});
test("twenty open sessions share a bounded pool instead of pinning one connection each", async () => {
    const database = await createPostgresTestDatabase({ poolMax: 4 });
    try {
        const sessions = await Promise.all(Array.from({ length: 20 }, (_, index) => database.repository.create({ id: `pool-${index}` })));
        await Promise.all(sessions.map((session, index) => session.setCustomFact("pool", { index })));
        assert.ok(database.pool.totalCount <= 4);
        await Promise.all(sessions.map((session) => session.close()));
        assert.equal(database.pool.idleCount, database.pool.totalCount);
    }
    finally {
        await database.cleanup();
    }
});
//# sourceMappingURL=postgres-storage.test.js.map