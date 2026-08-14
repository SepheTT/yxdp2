import type { Pool, PoolClient } from "pg";

const SCHEMA_NAME = /^[a-z_][a-z0-9_]*$/;

export function validateSchemaName(schema: string): string {
  if (!SCHEMA_NAME.test(schema)) {
    throw new Error(`Invalid PostgreSQL schema name: ${JSON.stringify(schema)}`);
  }
  return schema;
}

export function quoteIdentifier(identifier: string): string {
  return `"${validateSchemaName(identifier)}"`;
}

export interface PostgresMigrationOptions {
  schema?: string;
}

export async function applyPostgresSessionMigrations(
  database: Pool | PoolClient,
  options: PostgresMigrationOptions = {},
): Promise<void> {
  const schema = quoteIdentifier(options.schema ?? "public");
  await database.query(`CREATE SCHEMA IF NOT EXISTS ${schema}`);
  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_sessions (
      session_id TEXT PRIMARY KEY,
      created_at_ms BIGINT NOT NULL,
      storage_version INTEGER NOT NULL CHECK (storage_version > 0),
      parent_session_id TEXT NULL,
      next_seq BIGINT NOT NULL CHECK (next_seq > 0),
      cursor_epoch BIGINT NOT NULL DEFAULT 1 CHECK (cursor_epoch > 0),
      next_event_seq BIGINT NOT NULL DEFAULT 1 CHECK (next_event_seq > 0),
      updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_sessions_created_idx
    ON ${schema}.agent_sessions (created_at_ms, session_id)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_entries (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      id TEXT NOT NULL,
      seq BIGINT NOT NULL CHECK (seq > 0),
      parent_id TEXT NULL,
      timestamp_ms BIGINT NOT NULL CHECK (timestamp_ms >= 0),
      entry_type TEXT NOT NULL CHECK (entry_type IN ('message', 'compaction', 'branch_summary', 'custom')),
      custom_type TEXT NULL,
      payload JSONB NOT NULL,
      PRIMARY KEY (session_id, id),
      UNIQUE (session_id, seq),
      FOREIGN KEY (session_id, parent_id)
        REFERENCES ${schema}.agent_entries(session_id, id)
        DEFERRABLE INITIALLY IMMEDIATE
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_entries_scan_idx
    ON ${schema}.agent_entries (session_id, seq)
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_entries_type_idx
    ON ${schema}.agent_entries (session_id, entry_type, custom_type, seq)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_registers (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      namespace TEXT NOT NULL CHECK (namespace IN (
        'lane.leaf', 'lane.config', 'lane.state', 'lane.lastResult',
        'op.meta', 'op.state', 'op.tool_args', 'op.preparation',
        'pending.entry', 'fact.name', 'fact.label', 'fact.custom'
      )),
      register_key TEXT NOT NULL,
      value JSONB NOT NULL,
      seq BIGINT NOT NULL CHECK (seq > 0),
      PRIMARY KEY (session_id, namespace, register_key)
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_registers_namespace_idx
    ON ${schema}.agent_registers (session_id, namespace, register_key)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_usage_ledger (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      id TEXT NOT NULL,
      seq BIGINT NOT NULL CHECK (seq > 0),
      usage JSONB NOT NULL,
      entry_id TEXT NULL,
      adjustment BOOLEAN NOT NULL,
      has_details BOOLEAN NOT NULL,
      details JSONB NULL,
      PRIMARY KEY (session_id, id),
      UNIQUE (session_id, seq),
      FOREIGN KEY (session_id, entry_id)
        REFERENCES ${schema}.agent_entries(session_id, id)
        DEFERRABLE INITIALLY IMMEDIATE
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_usage_scan_idx
    ON ${schema}.agent_usage_ledger (session_id, seq)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_branch_entries (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      branch_id TEXT NOT NULL,
      entry_id TEXT NOT NULL,
      position INTEGER NOT NULL CHECK (position >= 0),
      entry_seq BIGINT NOT NULL CHECK (entry_seq > 0),
      entry_type TEXT NOT NULL,
      custom_type TEXT NULL,
      PRIMARY KEY (session_id, branch_id, entry_id),
      UNIQUE (session_id, branch_id, position),
      FOREIGN KEY (session_id, entry_id)
        REFERENCES ${schema}.agent_entries(session_id, id) ON DELETE CASCADE
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_branch_entries_order_idx
    ON ${schema}.agent_branch_entries (session_id, branch_id, position)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_branch_meta (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      branch_id TEXT NOT NULL,
      root_id TEXT NOT NULL,
      leaf_id TEXT NOT NULL,
      depth INTEGER NOT NULL CHECK (depth > 0),
      updated_seq BIGINT NOT NULL CHECK (updated_seq > 0),
      PRIMARY KEY (session_id, branch_id),
      FOREIGN KEY (session_id, leaf_id)
        REFERENCES ${schema}.agent_entries(session_id, id) ON DELETE CASCADE
    )
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_session_stats (
      session_id TEXT PRIMARY KEY REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      message_count BIGINT NOT NULL CHECK (message_count >= 0),
      usage JSONB NOT NULL,
      updated_seq BIGINT NOT NULL CHECK (updated_seq >= 0)
    )
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_writer_leases (
      session_id TEXT PRIMARY KEY REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      owner_id TEXT NOT NULL,
      fence BIGINT NOT NULL CHECK (fence > 0),
      expires_at TIMESTAMPTZ NOT NULL,
      updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
    )
  `);
  await database.query(`
    CREATE INDEX IF NOT EXISTS agent_writer_leases_expiry_idx
    ON ${schema}.agent_writer_leases (expires_at)
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_operation_index (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      operation_id TEXT NOT NULL,
      run_id TEXT NULL,
      lane TEXT NULL,
      attempt_id TEXT NULL,
      prepare_request_id TEXT NULL,
      prepare_request_hash TEXT NULL,
      initial_grant_id TEXT NULL,
      engine_state TEXT NULL,
      terminal_outcome TEXT NULL,
      snapshot JSONB NOT NULL,
      updated_seq BIGINT NOT NULL CHECK (updated_seq > 0),
      PRIMARY KEY (session_id, operation_id)
    )
  `);
  await database.query(`
    CREATE UNIQUE INDEX IF NOT EXISTS agent_operation_index_run_idx
    ON ${schema}.agent_operation_index (run_id)
    WHERE run_id IS NOT NULL
  `);

  await database.query(`
    CREATE TABLE IF NOT EXISTS ${schema}.agent_events (
      session_id TEXT NOT NULL REFERENCES ${schema}.agent_sessions(session_id) ON DELETE CASCADE,
      cursor_epoch BIGINT NOT NULL CHECK (cursor_epoch > 0),
      seq BIGINT NOT NULL CHECK (seq > 0),
      event_id TEXT NOT NULL,
      event_type TEXT NOT NULL,
      source_seq BIGINT NOT NULL CHECK (source_seq >= 0),
      payload JSONB NOT NULL,
      created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
      PRIMARY KEY (session_id, cursor_epoch, seq),
      UNIQUE (session_id, event_id)
    )
  `);
}
