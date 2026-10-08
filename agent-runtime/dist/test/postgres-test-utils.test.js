import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import test from "node:test";
import { Pool } from "pg";
import { PostgresSessionRepository } from "../postgres/index.js";
import { cleanupTestResources, createPostgresTestDatabase, getPostgresTestDsn } from "./postgres-test-utils.js";
test("test DSN requires its dedicated environment variable and rejects business/override URLs", () => {
    for (const environment of [{}, { PG_DSN: "postgresql://localhost/business_test" },
        { AGENT_RUNTIME_TEST_PG_DSN: "" }, { AGENT_RUNTIME_TEST_PG_DSN: " " }]) {
        assert.throws(() => getPostgresTestDsn(environment), /test_pg_dsn_required.*Set AGENT_RUNTIME_TEST_PG_DSN/);
    }
    for (const dsn of ["postgresql://localhost/pharmacy_review", "postgresql://localhost/test",
        "postgresql://localhost/", "https://localhost/runtime_test", "secret-invalid-dsn",
        "postgresql://localhost/runtime_test?database=pharmacy_review",
        "postgresql://localhost/runtime_test?dbname=pharmacy_review",
        "postgresql://localhost/runtime_test%2fpharmacy_review", "postgresql://localhost/runtime_test#fragment",
        "postgresql://localhost/pharmacy_review%00_test"]) {
        assert.throws(() => getPostgresTestDsn({ AGENT_RUNTIME_TEST_PG_DSN: dsn }), (error) => {
            assert.ok(error instanceof Error);
            assert.match(error.message, /test_pg_dsn_invalid.*Set AGENT_RUNTIME_TEST_PG_DSN/);
            assert.ok(!error.message.includes(dsn));
            return true;
        });
    }
    for (const dsn of ["postgresql://localhost/runtime_test", "postgres://localhost/runtime%5Ftest?sslmode=disable"]) {
        assert.equal(getPostgresTestDsn({ AGENT_RUNTIME_TEST_PG_DSN: dsn, PG_DSN: "ignored" }), dsn);
    }
});
test("teardown attempts schema drop and pool shutdown after an earlier cleanup failure", async () => {
    const steps = [];
    await assert.rejects(cleanupTestResources(() => { steps.push("close"); throw new Error("injected close failure"); }, () => { steps.push("drop"); throw new Error("injected drop failure"); }, () => { steps.push("end"); }), AggregateError);
    assert.deepEqual(steps, ["close", "drop", "end"]);
});
test("partial migration failure drops its schema before setup rejects", async (context) => {
    const schema = `agent_setup_failure_${randomUUID().replaceAll("-", "")}`;
    const admin = new Pool({ connectionString: getPostgresTestDsn(), max: 1 });
    context.after(() => cleanupTestResources(() => admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => admin.end()));
    context.mock.method(PostgresSessionRepository.prototype, "migrate", async () => {
        await admin.query(`CREATE TABLE "${schema}".partial_migration (id int)`);
        throw new Error("injected migration failure");
    });
    await assert.rejects(createPostgresTestDatabase({ schema }), /injected migration failure/);
    assert.equal((await admin.query("SELECT count(*) FROM pg_namespace WHERE nspname=$1", [schema])).rows[0].count, "0");
});
test("repository close failure still drops the owned schema and ends its pool", async (context) => {
    const database = await createPostgresTestDatabase();
    const admin = new Pool({ connectionString: getPostgresTestDsn(), max: 1 });
    context.after(() => cleanupTestResources(() => admin.query(`DROP SCHEMA IF EXISTS "${database.schema}" CASCADE`), () => admin.end()));
    const close = database.repository.close.bind(database.repository);
    context.mock.method(database.repository, "close", async () => {
        await close();
        throw new Error("injected repository close failure");
    });
    await assert.rejects(database.cleanup(), AggregateError);
    assert.equal((await admin.query("SELECT count(*) FROM pg_namespace WHERE nspname=$1", [database.schema])).rows[0].count, "0");
    assert.equal(database.pool.totalCount, 0);
});
test("setup refuses an existing schema without dropping another owner's tables", async (context) => {
    const schema = `agent_schema_collision_${randomUUID().replaceAll("-", "")}`;
    const admin = new Pool({ connectionString: getPostgresTestDsn(), max: 1 });
    context.after(() => cleanupTestResources(() => admin.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`), () => admin.end()));
    await admin.query(`CREATE SCHEMA "${schema}"`);
    await admin.query(`CREATE TABLE "${schema}".owner_sentinel (id int)`);
    await assert.rejects(createPostgresTestDatabase({ schema }), /already exists/);
    assert.equal((await admin.query("SELECT count(*) FROM information_schema.tables WHERE table_schema=$1", [schema])).rows[0].count, "1");
});
//# sourceMappingURL=postgres-test-utils.test.js.map