import assert from "node:assert/strict";
import { test } from "node:test";
import { applyPostgresSessionMigrations } from "../postgres/index.js";
function databaseWithSchema(exists) {
    const statements = [];
    const database = {
        query: async (statement) => {
            statements.push(statement);
            if (statement.startsWith("SELECT EXISTS"))
                return { rows: [{ exists }] };
            return { rows: [] };
        },
    };
    return { database, statements };
}
test("migration does not require database CREATE when the owned schema already exists", async () => {
    const { database, statements } = databaseWithSchema(true);
    await applyPostgresSessionMigrations(database, { schema: "agent_runtime" });
    assert.equal(statements.some((statement) => statement.startsWith("CREATE SCHEMA")), false);
    assert.equal(statements.some((statement) => statement.includes("CREATE TABLE IF NOT EXISTS")), true);
});
test("migration creates a missing schema for local and isolated test databases", async () => {
    const { database, statements } = databaseWithSchema(false);
    await applyPostgresSessionMigrations(database, { schema: "agent_runtime_test" });
    assert.equal(statements.some((statement) => statement === 'CREATE SCHEMA "agent_runtime_test"'), true);
});
//# sourceMappingURL=postgres-migrations-unit.test.js.map