import assert from "node:assert/strict";
import { test } from "node:test";

import type { Pool } from "pg";

import { applyPostgresSessionMigrations } from "../postgres/index.js";


function databaseWithSchema(exists: boolean): { database: Pool; statements: string[] } {
  const statements: string[] = [];
  const database = {
    query: async (statement: string): Promise<{ rows: Array<{ exists: boolean }> }> => {
      statements.push(statement);
      if (statement.startsWith("SELECT EXISTS")) return { rows: [{ exists }] };
      return { rows: [] };
    },
  } as unknown as Pool;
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
