import { randomUUID } from "node:crypto";

import { Pool } from "pg";

import { PostgresSessionRepository } from "../postgres/index.js";
import type { PostgresSessionRepositoryOptions } from "../postgres/types.js";

const DEFAULT_TEST_DSN = "postgresql://postgres:postgres@127.0.0.1:5432/pharmacy_review";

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
    connectionString: process.env.AGENT_RUNTIME_TEST_PG_DSN ?? process.env.PG_DSN ?? DEFAULT_TEST_DSN,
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
  await repository.migrate();
  let cleaned = false;
  return {
    pool,
    repository,
    schema,
    async cleanup() {
      if (cleaned) return;
      cleaned = true;
      await repository.close();
      await pool.query(`DROP SCHEMA IF EXISTS "${schema}" CASCADE`);
      await pool.end();
    },
  };
}
