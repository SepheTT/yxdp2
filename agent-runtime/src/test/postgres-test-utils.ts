import { randomUUID } from "node:crypto";

import { Pool } from "pg";

import { PostgresSessionRepository } from "../postgres/index.js";
import type { PostgresSessionRepositoryOptions } from "../postgres/types.js";

const TEST_DSN_HINT = "Set AGENT_RUNTIME_TEST_PG_DSN=postgresql://<user>:<password>@127.0.0.1:5432/agent_runtime_test (a dedicated *_test database); PG_DSN is never used.";

export function getPostgresTestDsn(environment: NodeJS.ProcessEnv = process.env): string {
  const dsn = environment.AGENT_RUNTIME_TEST_PG_DSN;
  if (dsn === undefined || dsn.trim() === "") {
    throw new Error(`agent_runtime_test_pg_dsn_required: ${TEST_DSN_HINT}`);
  }
  try {
    const parsed = new URL(dsn);
    const database = decodeURIComponent(parsed.pathname.slice(1));
    if (
      !["postgresql:", "postgres:"].includes(parsed.protocol) ||
      parsed.hostname === "" || parsed.hash !== "" ||
      !/^[^/]+_test$/.test(database) || /[\u0000-\u001f\u007f]/.test(database) ||
      // pg/libpq query parameters must not override the validated path.
      parsed.searchParams.has("database") || parsed.searchParams.has("dbname")
    ) throw new Error("invalid");
  } catch {
    // Never echo a DSN containing credentials.
    throw new Error(`agent_runtime_test_pg_dsn_invalid: ${TEST_DSN_HINT}`);
  }
  return dsn;
}

export async function cleanupTestResources(...steps: Array<() => unknown | Promise<unknown>>): Promise<void> {
  const errors: unknown[] = [];
  for (const step of steps) {
    try { await step(); } catch (error) { errors.push(error); }
  }
  if (errors.length > 0) throw new AggregateError(errors, "agent_runtime_test_cleanup_failed");
}

export interface PostgresTestDatabase {
  pool: Pool;
  repository: PostgresSessionRepository;
  schema: string;
  cleanup(): Promise<void>;
}

export async function createPostgresTestDatabase(
  options: Omit<PostgresSessionRepositoryOptions, "pool" | "schema"> & {
    poolMax?: number;
    schema?: string;
  } = {},
): Promise<PostgresTestDatabase> {
  const schema = options.schema ?? `agent_runtime_test_${process.pid}_${randomUUID().replaceAll("-", "")}`;
  if (!/^[a-z][a-z0-9_]{0,62}$/.test(schema)) {
    throw new Error("agent_runtime_test_schema_invalid");
  }
  const pool = new Pool({
    connectionString: getPostgresTestDsn(),
    max: options.poolMax ?? 4,
    application_name: "yxdp2-agent-runtime-phase1-test",
  });
  const repository = new PostgresSessionRepository({
    pool,
    schema,
    ...(options.writerLease === undefined ? {} : { writerLease: options.writerLease }),
    ...(options.projections === undefined ? {} : { projections: options.projections }),
    ...(options.now === undefined ? {} : { now: options.now }),
    ...(options.beforeLeaseHeartbeat === undefined
      ? {}
      : { beforeLeaseHeartbeat: options.beforeLeaseHeartbeat }),
  });
  let schemaCreated = false;
  let cleanupPromise: Promise<void> | undefined;
  const database: PostgresTestDatabase = {
    pool,
    repository,
    schema,
    async cleanup() {
      cleanupPromise ??= cleanupTestResources(
        () => repository.close(),
        () => schemaCreated ? pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`) : undefined,
        () => pool.end(),
      );
      await cleanupPromise;
    },
  };
  try {
    // Never reuse or drop somebody else's schema, including an explicit option.
    await pool.query(`CREATE SCHEMA "${schema}"`);
    schemaCreated = true;
    await repository.migrate();
    return database;
  } catch (error) {
    try { await database.cleanup(); } catch (cleanupError) {
      throw new AggregateError([error, cleanupError], "agent_runtime_test_setup_and_cleanup_failed");
    }
    throw error;
  }
}
