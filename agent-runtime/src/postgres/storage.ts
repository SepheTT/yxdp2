import type { Usage } from "@earendil-works/pi-ai";
import {
  type CommitResult,
  type CommittedWrite,
  type Entry,
  type EntryScan,
  type EntryStructure,
  type JsonValue,
  prepareStorageCommit,
  type Register,
  type RegisterNamespace,
  type SessionStats,
  type Storage,
  type StorageBranchScan,
  type Transaction,
  type UsageRow,
  type UsageScan,
} from "@earendil-works/pi-agent-core";
import type { Pool, PoolClient, QueryResultRow } from "pg";

import { quoteIdentifier } from "./migrations.js";
import {
  PostgresDataCorruptionError,
  type PostgresProjection,
  type ProjectionCommitContext,
  type ProjectionMutation,
  type ProjectionSnapshot,
  type ResolvedPostgresWriterLeaseOptions,
  PostgresStorageError,
  PostgresWriterLeaseLostError,
} from "./types.js";

const REGISTER_NAMESPACES = new Set<RegisterNamespace>([
  "lane.leaf",
  "lane.config",
  "lane.state",
  "lane.lastResult",
  "op.meta",
  "op.state",
  "op.tool_args",
  "op.preparation",
  "pending.entry",
  "fact.name",
  "fact.label",
  "fact.custom",
]);

const ENTRY_TYPES = new Set(["message", "compaction", "branch_summary", "custom"]);
const THINKING_LEVELS = new Set(["off", "minimal", "low", "medium", "high", "xhigh", "max"]);

export interface PostgresTableNames {
  sessions: string;
  entries: string;
  registers: string;
  usage: string;
  branchEntries: string;
  branchMeta: string;
  stats: string;
  leases: string;
  operations: string;
  events: string;
}

export function postgresTableNames(schemaName: string): PostgresTableNames {
  const schema = quoteIdentifier(schemaName);
  return {
    sessions: `${schema}.agent_sessions`,
    entries: `${schema}.agent_entries`,
    registers: `${schema}.agent_registers`,
    usage: `${schema}.agent_usage_ledger`,
    branchEntries: `${schema}.agent_branch_entries`,
    branchMeta: `${schema}.agent_branch_meta`,
    stats: `${schema}.agent_session_stats`,
    leases: `${schema}.agent_writer_leases`,
    operations: `${schema}.agent_operation_index`,
    events: `${schema}.agent_events`,
  };
}

export interface WriterLeaseClaim {
  ownerId: string;
  fence: number;
}

interface PostgresStorageOptions {
  pool: Pool;
  tables: PostgresTableNames;
  sessionId: string;
  lease: WriterLeaseClaim;
  leaseOptions: ResolvedPostgresWriterLeaseOptions;
  projections: readonly PostgresProjection[];
  beforeLeaseHeartbeat?: () => void | Promise<void>;
  onClose?: () => void;
}

interface EntryRow extends QueryResultRow {
  id: string;
  parent_id: string | null;
  seq: string | number;
  timestamp_ms: string | number;
  entry_type: string;
  custom_type: string | null;
  payload: unknown;
}

interface RegisterRow extends QueryResultRow {
  namespace: string;
  register_key: string;
  value: unknown;
  seq: string | number;
}

interface UsageRowRecord extends QueryResultRow {
  id: string;
  seq: string | number;
  usage: unknown;
  entry_id: string | null;
  adjustment: boolean;
  has_details: boolean;
  details: unknown;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function requireString(value: unknown, label: string, allowEmpty = false): string {
  if (typeof value !== "string" || (!allowEmpty && value.length === 0)) {
    throw new PostgresDataCorruptionError(`${label} must be a ${allowEmpty ? "string" : "non-empty string"}`);
  }
  return value;
}

function safeInteger(value: unknown, label: string, minimum = 0): number {
  const number = typeof value === "string" ? Number(value) : value;
  if (!Number.isSafeInteger(number) || (number as number) < minimum) {
    throw new PostgresDataCorruptionError(`${label} is not a safe integer`);
  }
  return number as number;
}

function normalizeJson(value: unknown, label: string): JsonValue {
  let encoded: string | undefined;
  try {
    encoded = JSON.stringify(value);
  } catch (error) {
    throw new PostgresStorageError(`${label} is not JSON serializable`, { cause: error });
  }
  if (encoded === undefined) throw new PostgresStorageError(`${label} is not a JSON value`);
  const normalized = JSON.parse(encoded) as unknown;
  validateJsonValue(normalized, label);
  return normalized as JsonValue;
}

function validateJsonValue(value: unknown, label: string): void {
  if (value === null || typeof value === "boolean" || typeof value === "string") return;
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new PostgresDataCorruptionError(`${label} contains a non-finite number`);
    return;
  }
  if (Array.isArray(value)) {
    value.forEach((child, index) => validateJsonValue(child, `${label}[${index}]`));
    return;
  }
  if (!isRecord(value)) throw new PostgresDataCorruptionError(`${label} is not valid JSON`);
  for (const [key, child] of Object.entries(value)) validateJsonValue(child, `${label}.${key}`);
}

function validateUsage(value: unknown, label: string): Usage {
  if (!isRecord(value) || !isRecord(value.cost)) {
    throw new PostgresDataCorruptionError(`${label} must be an object with cost`);
  }
  for (const key of ["input", "output", "cacheRead", "cacheWrite", "totalTokens"] as const) {
    if (typeof value[key] !== "number" || !Number.isFinite(value[key]) || value[key] < 0) {
      throw new PostgresDataCorruptionError(`${label}.${key} must be a non-negative number`);
    }
  }
  for (const key of ["input", "output", "cacheRead", "cacheWrite", "total"] as const) {
    if (typeof value.cost[key] !== "number" || !Number.isFinite(value.cost[key]) || value.cost[key] < 0) {
      throw new PostgresDataCorruptionError(`${label}.cost.${key} must be a non-negative number`);
    }
  }
  for (const optional of ["cacheWrite1h", "reasoning"] as const) {
    const item = value[optional];
    if (item !== undefined && (typeof item !== "number" || !Number.isFinite(item) || item < 0)) {
      throw new PostgresDataCorruptionError(`${label}.${optional} must be a non-negative number`);
    }
  }
  return value as unknown as Usage;
}

function zeroUsage(): Usage {
  return {
    input: 0,
    output: 0,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
}

function addUsage(left: Usage, right: Usage): Usage {
  return {
    input: left.input + right.input,
    output: left.output + right.output,
    cacheRead: left.cacheRead + right.cacheRead,
    cacheWrite: left.cacheWrite + right.cacheWrite,
    ...(left.cacheWrite1h === undefined && right.cacheWrite1h === undefined
      ? {}
      : { cacheWrite1h: (left.cacheWrite1h ?? 0) + (right.cacheWrite1h ?? 0) }),
    ...(left.reasoning === undefined && right.reasoning === undefined
      ? {}
      : { reasoning: (left.reasoning ?? 0) + (right.reasoning ?? 0) }),
    totalTokens: left.totalTokens + right.totalTokens,
    cost: {
      input: left.cost.input + right.cost.input,
      output: left.cost.output + right.cost.output,
      cacheRead: left.cost.cacheRead + right.cost.cacheRead,
      cacheWrite: left.cost.cacheWrite + right.cost.cacheWrite,
      total: left.cost.total + right.cost.total,
    },
  };
}

function validateRegisterValue(namespace: RegisterNamespace, value: unknown): JsonValue {
  const normalized = normalizeJson(value, `register ${namespace}`);
  switch (namespace) {
    case "lane.leaf":
      if (normalized !== null && typeof normalized !== "string") {
        throw new PostgresStorageError("lane.leaf must be a string or null");
      }
      break;
    case "lane.config": {
      if (!isRecord(normalized) || !isRecord(normalized.model) || !Array.isArray(normalized.activeToolNames)) {
        throw new PostgresStorageError("lane.config has an invalid shape");
      }
      requireString(normalized.model.provider, "lane.config.model.provider");
      requireString(normalized.model.modelId, "lane.config.model.modelId");
      if (typeof normalized.thinkingLevel !== "string" || !THINKING_LEVELS.has(normalized.thinkingLevel)) {
        throw new PostgresStorageError("lane.config.thinkingLevel is invalid");
      }
      if (normalized.activeToolNames.some((name) => typeof name !== "string" || name.length === 0)) {
        throw new PostgresStorageError("lane.config.activeToolNames is invalid");
      }
      break;
    }
    case "lane.state":
      if (
        !isRecord(normalized) ||
        (normalized.currentOperationId !== null && typeof normalized.currentOperationId !== "string") ||
        !Array.isArray(normalized.pendingNextRun) ||
        normalized.pendingNextRun.some((id) => typeof id !== "string")
      ) {
        throw new PostgresStorageError("lane.state has an invalid shape");
      }
      break;
    case "lane.lastResult":
      if (
        !isRecord(normalized) ||
        typeof normalized.operationId !== "string" ||
        !["run", "compaction", "navigation"].includes(String(normalized.kind)) ||
        !["failed", "aborted", "declined", "completed"].includes(String(normalized.outcome))
      ) {
        throw new PostgresStorageError("lane.lastResult has an invalid shape");
      }
      break;
    case "op.meta":
      if (
        !isRecord(normalized) ||
        typeof normalized.operationId !== "string" ||
        typeof normalized.lane !== "string" ||
        (normalized.sourceLeafId !== null && typeof normalized.sourceLeafId !== "string") ||
        typeof normalized.startedAt !== "number" ||
        !isRecord(normalized.intent) ||
        !["run", "compaction", "navigation"].includes(String(normalized.intent.kind))
      ) {
        throw new PostgresStorageError("op.meta has an invalid shape");
      }
      break;
    case "op.state":
      if (
        !isRecord(normalized) ||
        !["run", "compaction", "navigation"].includes(String(normalized.kind)) ||
        !isRecord(normalized.control) ||
        !["running", "cancel_requested"].includes(String(normalized.control.status))
      ) {
        throw new PostgresStorageError("op.state has an invalid shape");
      }
      break;
    case "op.tool_args":
      if (!isRecord(normalized)) throw new PostgresStorageError("op.tool_args must be an object");
      break;
    case "op.preparation":
      if (!isRecord(normalized) || !["compaction", "branch_summary"].includes(String(normalized.kind))) {
        throw new PostgresStorageError("op.preparation has an invalid shape");
      }
      break;
    case "pending.entry":
      if (!isRecord(normalized) || !["message", "custom"].includes(String(normalized.type))) {
        throw new PostgresStorageError("pending.entry has an invalid shape");
      }
      break;
    case "fact.name":
    case "fact.label":
      if (typeof normalized !== "string") throw new PostgresStorageError(`${namespace} must be a string`);
      break;
    case "fact.custom":
      break;
  }
  return normalized;
}

function entryPayload(write: Extract<CommittedWrite, { kind: "entry" }>): JsonValue {
  const { kind: _kind, id: _id, parentId: _parentId, seq: _seq, timestamp: _timestamp, type: _type, customType, ...payload } =
    write;
  void customType;
  return normalizeJson(payload, `entry ${write.id} payload`);
}

function validateEntryWrite(write: Extract<CommittedWrite, { kind: "entry" }>): void {
  requireString(write.id, "entry.id");
  if (write.parentId !== null) requireString(write.parentId, "entry.parentId");
  if (!ENTRY_TYPES.has(write.type)) throw new PostgresStorageError(`Unknown entry type: ${String(write.type)}`);
  if (write.type === "custom") requireString(write.customType, "entry.customType");
  if (write.type === "message" && !isRecord(write.message)) {
    throw new PostgresStorageError("message entry requires a message object");
  }
  if (write.type === "compaction" && (typeof write.summary !== "string" || !Array.isArray(write.retainedTail))) {
    throw new PostgresStorageError("compaction entry has an invalid shape");
  }
  if (write.type === "branch_summary" && (typeof write.fromId !== "string" || typeof write.summary !== "string")) {
    throw new PostgresStorageError("branch_summary entry has an invalid shape");
  }
  entryPayload(write);
}

function decodeEntry(row: EntryRow): Entry {
  if (!ENTRY_TYPES.has(row.entry_type) || !isRecord(row.payload)) {
    throw new PostgresDataCorruptionError(`Invalid entry row ${row.id}`);
  }
  const base = {
    id: requireString(row.id, "entry.id"),
    parentId: row.parent_id,
    seq: safeInteger(row.seq, "entry.seq", 1),
    timestamp: safeInteger(row.timestamp_ms, "entry.timestamp"),
  };
  const payload = row.payload;
  switch (row.entry_type) {
    case "message":
      if (!isRecord(payload.message)) throw new PostgresDataCorruptionError(`Entry ${row.id} is missing message`);
      return {
        ...base,
        type: "message",
        message: payload.message as unknown as Extract<Entry, { type: "message" }>["message"],
        ...(payload.terminate === true ? { terminate: true as const } : {}),
      };
    case "compaction":
      if (typeof payload.summary !== "string" || !Array.isArray(payload.retainedTail) || typeof payload.tokensBefore !== "number") {
        throw new PostgresDataCorruptionError(`Entry ${row.id} has an invalid compaction payload`);
      }
      return {
        ...base,
        type: "compaction",
        summary: payload.summary,
        retainedTail: payload.retainedTail as Extract<Entry, { type: "compaction" }>["retainedTail"],
        tokensBefore: payload.tokensBefore,
        fromHook: payload.fromHook === true,
        ...(Object.hasOwn(payload, "details") ? { details: payload.details as JsonValue } : {}),
        ...(Object.hasOwn(payload, "usage") ? { usage: validateUsage(payload.usage, "compaction.usage") } : {}),
      };
    case "branch_summary":
      if (typeof payload.fromId !== "string" || typeof payload.summary !== "string") {
        throw new PostgresDataCorruptionError(`Entry ${row.id} has an invalid branch summary payload`);
      }
      return {
        ...base,
        type: "branch_summary",
        fromId: payload.fromId,
        summary: payload.summary,
        fromHook: payload.fromHook === true,
        ...(Object.hasOwn(payload, "details") ? { details: payload.details as JsonValue } : {}),
        ...(Object.hasOwn(payload, "usage") ? { usage: validateUsage(payload.usage, "branch_summary.usage") } : {}),
      };
    case "custom":
      if (typeof row.custom_type !== "string" || row.custom_type.length === 0) {
        throw new PostgresDataCorruptionError(`Entry ${row.id} has no custom type`);
      }
      return {
        ...base,
        type: "custom",
        customType: row.custom_type,
        ...(Object.hasOwn(payload, "data") ? { data: payload.data as JsonValue } : {}),
      };
    default:
      throw new PostgresDataCorruptionError(`Unknown entry type on ${row.id}`);
  }
}

function decodeRegister<TNamespace extends RegisterNamespace>(row: RegisterRow): Register<TNamespace> {
  if (!REGISTER_NAMESPACES.has(row.namespace as RegisterNamespace)) {
    throw new PostgresDataCorruptionError(`Unknown register namespace: ${row.namespace}`);
  }
  const namespace = row.namespace as TNamespace;
  const value = validateRegisterValue(namespace, row.value);
  return {
    namespace,
    key: row.register_key,
    value: value as Register<TNamespace>["value"],
    seq: safeInteger(row.seq, "register.seq", 1),
  };
}

function decodeUsage(row: UsageRowRecord): UsageRow {
  return {
    id: requireString(row.id, "usage.id"),
    seq: safeInteger(row.seq, "usage.seq", 1),
    usage: validateUsage(row.usage, "usage"),
    adjustment: row.adjustment,
    ...(row.entry_id === null ? {} : { entryId: row.entry_id }),
    ...(row.has_details ? { details: normalizeJson(row.details, "usage.details") } : {}),
  };
}

async function rollbackQuietly(client: PoolClient): Promise<void> {
  try {
    await client.query("ROLLBACK");
  } catch {
    // Preserve the original failure.
  }
}

export async function acquireWriterLease(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  ownerId: string,
  ttlMs: number,
): Promise<WriterLeaseClaim | undefined> {
  const result = await client.query<{ owner_id: string; fence: string | number }>(`
    INSERT INTO ${tables.leases} (session_id, owner_id, fence, expires_at, updated_at)
    VALUES ($1, $2, 1, clock_timestamp() + ($3::double precision * interval '1 millisecond'), clock_timestamp())
    ON CONFLICT (session_id) DO UPDATE
    SET owner_id = EXCLUDED.owner_id,
        fence = ${tables.leases}.fence + 1,
        expires_at = EXCLUDED.expires_at,
        updated_at = clock_timestamp()
    WHERE ${tables.leases}.expires_at <= clock_timestamp()
    RETURNING owner_id, fence
  `, [sessionId, ownerId, ttlMs]);
  const row = result.rows[0];
  if (row === undefined) return undefined;
  return { ownerId: row.owner_id, fence: safeInteger(row.fence, "lease.fence", 1) };
}

async function renewWriterLease(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  lease: WriterLeaseClaim,
  ttlMs: number,
): Promise<boolean> {
  const result = await client.query(`
    UPDATE ${tables.leases}
    SET expires_at = clock_timestamp() + ($4::double precision * interval '1 millisecond'),
        updated_at = clock_timestamp()
    WHERE session_id = $1
      AND owner_id = $2
      AND fence = $3
      AND expires_at > clock_timestamp()
  `, [sessionId, lease.ownerId, lease.fence, ttlMs]);
  return result.rowCount === 1;
}

async function assertUnusedDurableId(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  id: string,
): Promise<void> {
  // JSON array encoding is unambiguous and escapes control characters that
  // PostgreSQL text parameters (notably NUL) cannot represent directly.
  await client.query("SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", [JSON.stringify([sessionId, id])]);
  const result = await client.query(`
    SELECT 1 FROM ${tables.entries} WHERE session_id = $1 AND id = $2
    UNION ALL
    SELECT 1 FROM ${tables.usage} WHERE session_id = $1 AND id = $2
    LIMIT 1
  `, [sessionId, id]);
  if ((result.rowCount ?? 0) !== 0) throw new PostgresStorageError(`Duplicate entry or usage id: ${id}`);
}

async function entryExists(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  entryId: string,
): Promise<boolean> {
  const result = await client.query(`SELECT 1 FROM ${tables.entries} WHERE session_id = $1 AND id = $2`, [
    sessionId,
    entryId,
  ]);
  return result.rowCount === 1;
}

async function registerExists(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  namespace: RegisterNamespace,
  key: string,
): Promise<boolean> {
  const result = await client.query(
    `SELECT 1 FROM ${tables.registers} WHERE session_id = $1 AND namespace = $2 AND register_key = $3`,
    [sessionId, namespace, key],
  );
  return result.rowCount === 1;
}

async function validateRegisterReferences(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  namespace: RegisterNamespace,
  key: string,
  value: JsonValue,
): Promise<void> {
  if (namespace === "lane.leaf" && value !== null && !(await entryExists(client, tables, sessionId, value as string))) {
    throw new PostgresStorageError(`lane.leaf references unknown entry: ${value as string}`);
  }
  if (namespace === "fact.label" && !(await entryExists(client, tables, sessionId, key))) {
    throw new PostgresStorageError(`fact.label references unknown entry: ${key}`);
  }
  if ((namespace === "lane.config" || namespace === "lane.state" || namespace === "lane.lastResult") &&
      !(await registerExists(client, tables, sessionId, "lane.leaf", key))) {
    throw new PostgresStorageError(`${namespace} references unknown lane: ${key}`);
  }
  if (namespace === "op.meta") {
    const record = value as Record<string, JsonValue>;
    if (record.operationId !== key) throw new PostgresStorageError("op.meta key must equal operationId");
    if (!(await registerExists(client, tables, sessionId, "lane.leaf", record.lane as string))) {
      throw new PostgresStorageError(`op.meta references unknown lane: ${String(record.lane)}`);
    }
    if (record.sourceLeafId !== null && !(await entryExists(client, tables, sessionId, record.sourceLeafId as string))) {
      throw new PostgresStorageError(`op.meta references unknown source leaf: ${String(record.sourceLeafId)}`);
    }
  }
  // Operation state and lane state may precede op.meta within one atomic
  // transaction. validateCommittedRegisterGraph checks the final graph.
  if (namespace === "pending.entry") {
    await assertUnusedDurableId(client, tables, sessionId, key);
  }
}

async function validateCommittedRegisterGraph(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
): Promise<void> {
  const result = await client.query<RegisterRow>(
    `SELECT namespace, register_key, value, seq
     FROM ${tables.registers}
     WHERE session_id = $1
     ORDER BY seq, namespace, register_key`,
    [sessionId],
  );
  const registers = new Map<string, unknown>();
  for (const row of result.rows) {
    const register = decodeRegister(row);
    registers.set(`${register.namespace}:${register.key}`, register.value);
  }
  const hasRegister = (namespace: RegisterNamespace, key: string): boolean =>
    registers.has(`${namespace}:${key}`);

  for (const row of result.rows) {
    const register = decodeRegister(row);
    const { namespace, key, value } = register;
    if (namespace === "lane.leaf" && value !== null && !(await entryExists(client, tables, sessionId, value as string))) {
      throw new PostgresStorageError(`lane.leaf references unknown entry: ${String(value)}`);
    }
    if (namespace === "fact.label" && !(await entryExists(client, tables, sessionId, key))) {
      throw new PostgresStorageError(`fact.label references unknown entry: ${key}`);
    }
    if ((namespace === "lane.config" || namespace === "lane.state" || namespace === "lane.lastResult") &&
        !hasRegister("lane.leaf", key)) {
      throw new PostgresStorageError(`${namespace} references unknown lane: ${key}`);
    }
    if (namespace === "op.meta") {
      const record = value as Record<string, JsonValue>;
      if (record.operationId !== key) throw new PostgresStorageError("op.meta key must equal operationId");
      if (!hasRegister("lane.leaf", record.lane as string)) {
        throw new PostgresStorageError(`op.meta references unknown lane: ${String(record.lane)}`);
      }
      if (record.sourceLeafId !== null && !(await entryExists(client, tables, sessionId, record.sourceLeafId as string))) {
        throw new PostgresStorageError(`op.meta references unknown source leaf: ${String(record.sourceLeafId)}`);
      }
    }
    if (namespace === "op.state" && !hasRegister("op.meta", key)) {
      throw new PostgresStorageError(`op.state references unknown operation: ${key}`);
    }
    if (namespace === "lane.state") {
      const operationId = (value as Record<string, JsonValue>).currentOperationId;
      if (typeof operationId === "string" && !hasRegister("op.meta", operationId)) {
        throw new PostgresStorageError(`lane.state references unknown operation: ${operationId}`);
      }
    }
  }
}

async function insertBranchProjection(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  entry: Extract<CommittedWrite, { kind: "entry" }>,
): Promise<void> {
  let position = 0;
  let rootId = entry.id;
  if (entry.parentId !== null) {
    const parent = await client.query<{ root_id: string; depth: number }>(
      `SELECT root_id, depth FROM ${tables.branchMeta} WHERE session_id = $1 AND branch_id = $2`,
      [sessionId, entry.parentId],
    );
    const parentMeta = parent.rows[0];
    if (parentMeta === undefined) {
      throw new PostgresDataCorruptionError(`Branch projection missing parent ${entry.parentId}`);
    }
    position = safeInteger(parentMeta.depth, "branch.depth", 1);
    rootId = parentMeta.root_id;
    await client.query(`
      INSERT INTO ${tables.branchEntries}
        (session_id, branch_id, entry_id, position, entry_seq, entry_type, custom_type)
      SELECT session_id, $3, entry_id, position, entry_seq, entry_type, custom_type
      FROM ${tables.branchEntries}
      WHERE session_id = $1 AND branch_id = $2
      ORDER BY position
    `, [sessionId, entry.parentId, entry.id]);
  }
  await client.query(`
    INSERT INTO ${tables.branchEntries}
      (session_id, branch_id, entry_id, position, entry_seq, entry_type, custom_type)
    VALUES ($1, $2, $2, $3, $4, $5, $6)
  `, [sessionId, entry.id, position, entry.seq, entry.type, entry.customType ?? null]);
  await client.query(`
    INSERT INTO ${tables.branchMeta} (session_id, branch_id, root_id, leaf_id, depth, updated_seq)
    VALUES ($1, $2, $3, $2, $4, $5)
  `, [sessionId, entry.id, rootId, position + 1, entry.seq]);
}

export async function applyProjectionMutations(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
  mutations: readonly ProjectionMutation[],
): Promise<void> {
  for (const mutation of mutations) {
    switch (mutation.kind) {
      case "operation.upsert": {
        requireString(mutation.operationId, "projection.operationId");
        const snapshot = normalizeJson(mutation.snapshot, "projection.operation.snapshot");
        await client.query(`
          INSERT INTO ${tables.operations}
            (session_id, operation_id, run_id, lane, attempt_id, prepare_request_id,
             prepare_request_hash, initial_grant_id, engine_state, terminal_outcome, snapshot, updated_seq)
          VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb, $12)
          ON CONFLICT (session_id, operation_id) DO UPDATE SET
            run_id = EXCLUDED.run_id,
            lane = EXCLUDED.lane,
            attempt_id = EXCLUDED.attempt_id,
            prepare_request_id = EXCLUDED.prepare_request_id,
            prepare_request_hash = EXCLUDED.prepare_request_hash,
            initial_grant_id = EXCLUDED.initial_grant_id,
            engine_state = EXCLUDED.engine_state,
            terminal_outcome = EXCLUDED.terminal_outcome,
            snapshot = EXCLUDED.snapshot,
            updated_seq = EXCLUDED.updated_seq
        `, [
          sessionId,
          mutation.operationId,
          mutation.runId ?? null,
          mutation.lane ?? null,
          mutation.attemptId ?? null,
          mutation.prepareRequestId ?? null,
          mutation.prepareRequestHash ?? null,
          mutation.initialGrantId ?? null,
          mutation.engineState ?? null,
          mutation.terminalOutcome ?? null,
          JSON.stringify(snapshot),
          mutation.updatedSeq,
        ]);
        break;
      }
      case "operation.delete":
        await client.query(`DELETE FROM ${tables.operations} WHERE session_id = $1 AND operation_id = $2`, [
          sessionId,
          mutation.operationId,
        ]);
        break;
      case "event.append": {
        requireString(mutation.eventId, "projection.eventId");
        requireString(mutation.eventType, "projection.eventType");
        const payload = normalizeJson(mutation.payload, "projection.event.payload");
        const allocated = await client.query<{ cursor_epoch: string | number; seq: string | number }>(`
          UPDATE ${tables.sessions}
          SET next_event_seq = next_event_seq + 1
          WHERE session_id = $1
          RETURNING cursor_epoch, next_event_seq - 1 AS seq
        `, [sessionId]);
        const cursor = allocated.rows[0];
        if (cursor === undefined) throw new PostgresDataCorruptionError(`Missing session ${sessionId}`);
        await client.query(`
          INSERT INTO ${tables.events}
            (session_id, cursor_epoch, seq, event_id, event_type, source_seq, payload)
          VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb)
        `, [
          sessionId,
          safeInteger(cursor.cursor_epoch, "event.cursor_epoch", 1),
          safeInteger(cursor.seq, "event.seq", 1),
          mutation.eventId,
          mutation.eventType,
          mutation.sourceSeq,
          JSON.stringify(payload),
        ]);
        break;
      }
    }
  }
}

async function runProjectors(
  client: PoolClient,
  tables: PostgresTableNames,
  projectors: readonly PostgresProjection[],
  context: ProjectionCommitContext,
): Promise<void> {
  for (const projector of projectors) {
    const mutations = await projector.projectCommit(context);
    await applyProjectionMutations(client, tables, context.sessionId, mutations);
  }
}

export async function loadProjectionSnapshot(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
): Promise<ProjectionSnapshot> {
  const cursorResult = await client.query<{ cursor_epoch: string | number }>(
    `SELECT cursor_epoch FROM ${tables.sessions} WHERE session_id = $1`,
    [sessionId],
  );
  const cursor = cursorResult.rows[0];
  if (cursor === undefined) throw new PostgresStorageError(`Unknown session: ${sessionId}`);
  const entryRows = await client.query<EntryRow>(
    `SELECT * FROM ${tables.entries} WHERE session_id = $1 ORDER BY seq`,
    [sessionId],
  );
  const registerRows = await client.query<RegisterRow>(
    `SELECT namespace, register_key, value, seq FROM ${tables.registers} WHERE session_id = $1 ORDER BY namespace, register_key`,
    [sessionId],
  );
  const usageRows = await client.query<UsageRowRecord>(
    `SELECT * FROM ${tables.usage} WHERE session_id = $1 ORDER BY seq`,
    [sessionId],
  );
  const statsRows = await client.query<{ message_count: string | number; usage: unknown }>(
    `SELECT message_count, usage FROM ${tables.stats} WHERE session_id = $1`,
    [sessionId],
  );
  const stats = statsRows.rows[0];
  if (stats === undefined) throw new PostgresDataCorruptionError(`Missing stats for session ${sessionId}`);
  return {
    sessionId,
    cursorEpoch: safeInteger(cursor.cursor_epoch, "cursor_epoch", 1),
    entries: entryRows.rows.map(decodeEntry),
    registers: registerRows.rows.map((row) => decodeRegister(row)),
    usage: usageRows.rows.map(decodeUsage),
    stats: {
      messageCount: safeInteger(stats.message_count, "stats.message_count"),
      usage: validateUsage(stats.usage, "stats.usage"),
    },
  };
}

export async function rebuildCanonicalProjections(
  client: PoolClient,
  tables: PostgresTableNames,
  sessionId: string,
): Promise<void> {
  await client.query(`DELETE FROM ${tables.branchEntries} WHERE session_id = $1`, [sessionId]);
  await client.query(`DELETE FROM ${tables.branchMeta} WHERE session_id = $1`, [sessionId]);
  const entries = await client.query<EntryRow>(`SELECT * FROM ${tables.entries} WHERE session_id = $1 ORDER BY seq`, [
    sessionId,
  ]);
  let messageCount = 0;
  let lastSeq = 0;
  for (const row of entries.rows) {
    const entry = decodeEntry(row);
    const committed = { kind: "entry", ...entry } as Extract<CommittedWrite, { kind: "entry" }>;
    await insertBranchProjection(client, tables, sessionId, committed);
    if (entry.type === "message") messageCount += 1;
    lastSeq = Math.max(lastSeq, entry.seq);
  }
  const usageRows = await client.query<UsageRowRecord>(`SELECT * FROM ${tables.usage} WHERE session_id = $1 ORDER BY seq`, [
    sessionId,
  ]);
  let usage = zeroUsage();
  for (const row of usageRows.rows) {
    const decoded = decodeUsage(row);
    usage = addUsage(usage, decoded.usage);
    lastSeq = Math.max(lastSeq, decoded.seq);
  }
  await client.query(`
    INSERT INTO ${tables.stats} (session_id, message_count, usage, updated_seq)
    VALUES ($1, $2, $3::jsonb, $4)
    ON CONFLICT (session_id) DO UPDATE SET
      message_count = EXCLUDED.message_count,
      usage = EXCLUDED.usage,
      updated_seq = EXCLUDED.updated_seq
  `, [sessionId, messageCount, JSON.stringify(usage), lastSeq]);
}

export class PostgresStorage implements Storage {
  readonly sessionId: string;
  readonly ownerId: string;
  readonly fence: number;

  private readonly pool: Pool;
  private readonly tables: PostgresTableNames;
  private readonly lease: WriterLeaseClaim;
  private readonly leaseOptions: ResolvedPostgresWriterLeaseOptions;
  private readonly projections: readonly PostgresProjection[];
  private readonly beforeLeaseHeartbeat: (() => void | Promise<void>) | undefined;
  private readonly onClose: (() => void) | undefined;
  private tail: Promise<void> = Promise.resolve();
  private state: "open" | "closing" | "closed" = "open";
  private leaseError: PostgresWriterLeaseLostError | undefined;
  private heartbeatTimer: ReturnType<typeof setTimeout> | undefined;
  private closePromise: Promise<void> | undefined;

  constructor(options: PostgresStorageOptions) {
    this.pool = options.pool;
    this.tables = options.tables;
    this.sessionId = options.sessionId;
    this.lease = options.lease;
    this.ownerId = options.lease.ownerId;
    this.fence = options.lease.fence;
    this.leaseOptions = options.leaseOptions;
    this.projections = options.projections;
    this.beforeLeaseHeartbeat = options.beforeLeaseHeartbeat;
    this.onClose = options.onClose;
    this.scheduleHeartbeat();
  }

  async commit(transaction: Transaction): Promise<CommitResult> {
    if (this.state !== "open") throw new PostgresStorageError(`PostgreSQL session ${this.sessionId} is closed`);
    const result = this.tail.then(() => this.commitSerialized(transaction));
    this.tail = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }

  runAfterAdmitted<T>(operation: () => Promise<T>): Promise<T> {
    if (this.state !== "open") throw new PostgresStorageError(`PostgreSQL session ${this.sessionId} is closed`);
    const result = this.tail.then(operation);
    this.tail = result.then(
      () => undefined,
      () => undefined,
    );
    return result;
  }

  private async commitSerialized(transaction: Transaction): Promise<CommitResult> {
    if (this.leaseError) throw this.leaseError;
    if (!isRecord(transaction) || !Array.isArray(transaction.writes)) {
      throw new PostgresStorageError("Storage transaction must contain a writes array");
    }
    const client = await this.pool.connect();
    try {
      await client.query("BEGIN");
      if (!(await renewWriterLease(client, this.tables, this.sessionId, this.lease, this.leaseOptions.ttlMs))) {
        this.markLeaseLost();
        throw this.leaseError;
      }
      const sequence = await client.query<{ next_seq: string | number }>(
        `SELECT next_seq FROM ${this.tables.sessions} WHERE session_id = $1 FOR UPDATE`,
        [this.sessionId],
      );
      const sequenceRow = sequence.rows[0];
      if (sequenceRow === undefined) throw new PostgresDataCorruptionError(`Missing session ${this.sessionId}`);
      const firstSeq = safeInteger(sequenceRow.next_seq, "session.next_seq", 1);
      const timestampResult = await client.query<{ timestamp_ms: string | number }>(
        "SELECT floor(extract(epoch FROM clock_timestamp()) * 1000)::bigint AS timestamp_ms",
      );
      const timestamp = safeInteger(timestampResult.rows[0]?.timestamp_ms, "commit.timestamp");
      const prepared = prepareStorageCommit(transaction, firstSeq, timestamp);

      const statsResult = await client.query<{ message_count: string | number; usage: unknown }>(
        `SELECT message_count, usage FROM ${this.tables.stats} WHERE session_id = $1 FOR UPDATE`,
        [this.sessionId],
      );
      const statsRow = statsResult.rows[0];
      if (statsRow === undefined) throw new PostgresDataCorruptionError(`Missing stats for session ${this.sessionId}`);
      let messageCount = safeInteger(statsRow.message_count, "stats.message_count");
      let aggregateUsage = validateUsage(statsRow.usage, "stats.usage");

      for (const write of prepared.writes) {
        switch (write.kind) {
          case "entry": {
            validateEntryWrite(write);
            await assertUnusedDurableId(client, this.tables, this.sessionId, write.id);
            if (write.parentId !== null && !(await entryExists(client, this.tables, this.sessionId, write.parentId))) {
              throw new PostgresStorageError(`Missing parent entry: ${write.parentId}`);
            }
            const payload = entryPayload(write);
            await client.query(`
              INSERT INTO ${this.tables.entries}
                (session_id, id, seq, parent_id, timestamp_ms, entry_type, custom_type, payload)
              VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
            `, [
              this.sessionId,
              write.id,
              write.seq,
              write.parentId,
              write.timestamp,
              write.type,
              write.customType ?? null,
              JSON.stringify(payload),
            ]);
            await insertBranchProjection(client, this.tables, this.sessionId, write);
            if (write.type === "message") messageCount += 1;
            break;
          }
          case "usage": {
            requireString(write.id, "usage.id");
            const usage = validateUsage(normalizeJson(write.usage, "usage"), "usage");
            await assertUnusedDurableId(client, this.tables, this.sessionId, write.id);
            if (write.entryId !== undefined && !(await entryExists(client, this.tables, this.sessionId, write.entryId))) {
              throw new PostgresStorageError(`Usage references unknown entry: ${write.entryId}`);
            }
            const hasDetails = Object.hasOwn(write, "details");
            const details = hasDetails ? normalizeJson(write.details, "usage.details") : null;
            await client.query(`
              INSERT INTO ${this.tables.usage}
                (session_id, id, seq, usage, entry_id, adjustment, has_details, details)
              VALUES ($1, $2, $3, $4::jsonb, $5, $6, $7, $8::jsonb)
            `, [
              this.sessionId,
              write.id,
              write.seq,
              JSON.stringify(usage),
              write.entryId ?? null,
              write.adjustment,
              hasDetails,
              hasDetails ? JSON.stringify(details) : null,
            ]);
            aggregateUsage = addUsage(aggregateUsage, usage);
            break;
          }
          case "register": {
            if (!REGISTER_NAMESPACES.has(write.namespace)) {
              throw new PostgresStorageError(`Unknown register namespace: ${String(write.namespace)}`);
            }
            if (typeof write.key !== "string") throw new PostgresStorageError("Register key must be a string");
            if (write.op === "delete") {
              await client.query(
                `DELETE FROM ${this.tables.registers} WHERE session_id = $1 AND namespace = $2 AND register_key = $3`,
                [this.sessionId, write.namespace, write.key],
              );
            } else {
              const value = validateRegisterValue(write.namespace, write.value);
              await validateRegisterReferences(client, this.tables, this.sessionId, write.namespace, write.key, value);
              await client.query(`
                INSERT INTO ${this.tables.registers} (session_id, namespace, register_key, value, seq)
                VALUES ($1, $2, $3, $4::jsonb, $5)
                ON CONFLICT (session_id, namespace, register_key) DO UPDATE
                SET value = EXCLUDED.value, seq = EXCLUDED.seq
              `, [this.sessionId, write.namespace, write.key, JSON.stringify(value), write.seq]);
            }
            break;
          }
          default:
            throw new PostgresStorageError("Unknown storage write kind");
        }
      }

      const lastSeq = prepared.writes.at(-1)?.seq ?? firstSeq - 1;
      if (prepared.writes.length > 0) {
        await client.query(`
          UPDATE ${this.tables.sessions}
          SET next_seq = $2, updated_at = clock_timestamp()
          WHERE session_id = $1
        `, [this.sessionId, lastSeq + 1]);
        await client.query(`
          UPDATE ${this.tables.stats}
          SET message_count = $2, usage = $3::jsonb, updated_seq = $4
          WHERE session_id = $1
        `, [this.sessionId, messageCount, JSON.stringify(aggregateUsage), lastSeq]);
      }
      await validateCommittedRegisterGraph(client, this.tables, this.sessionId);
      const projectionContext: ProjectionCommitContext = {
        sessionId: this.sessionId,
        writes: prepared.writes,
        firstSeq,
        lastSeq,
        timestamp,
      };
      await runProjectors(client, this.tables, this.projections, projectionContext);
      await client.query("COMMIT");
      return prepared.result;
    } catch (error) {
      await rollbackQuietly(client);
      throw error;
    } finally {
      client.release();
    }
  }

  async getEntries(ids: string[]): Promise<Map<string, Entry>> {
    this.assertReadable();
    if (ids.length === 0) return new Map();
    const result = await this.pool.query<EntryRow>(
      `SELECT * FROM ${this.tables.entries} WHERE session_id = $1 AND id = ANY($2::text[])`,
      [this.sessionId, ids],
    );
    const indexed = new Map(result.rows.map((row) => [row.id, decodeEntry(row)]));
    const ordered = new Map<string, Entry>();
    for (const id of ids) {
      const entry = indexed.get(id);
      if (entry !== undefined) ordered.set(id, entry);
    }
    return ordered;
  }

  async getRegister<TNamespace extends RegisterNamespace>(
    namespace: TNamespace,
    key: string,
  ): Promise<Register<TNamespace> | undefined> {
    this.assertReadable();
    const result = await this.pool.query<RegisterRow>(`
      SELECT namespace, register_key, value, seq
      FROM ${this.tables.registers}
      WHERE session_id = $1 AND namespace = $2 AND register_key = $3
    `, [this.sessionId, namespace, key]);
    const row = result.rows[0];
    return row === undefined ? undefined : decodeRegister<TNamespace>(row);
  }

  async listRegisters<TNamespace extends RegisterNamespace>(
    namespace: TNamespace,
    keyPrefix = "",
  ): Promise<Register<TNamespace>[]> {
    this.assertReadable();
    const result = await this.pool.query<RegisterRow>(`
      SELECT namespace, register_key, value, seq
      FROM ${this.tables.registers}
      WHERE session_id = $1 AND namespace = $2 AND left(register_key, length($3)) = $3
      ORDER BY register_key
    `, [this.sessionId, namespace, keyPrefix]);
    return result.rows.map((row) => decodeRegister<TNamespace>(row));
  }

  async scanBranch(query: StorageBranchScan): Promise<Entry[]> {
    this.assertReadable();
    const exists = await this.pool.query(`SELECT 1 FROM ${this.tables.branchMeta} WHERE session_id = $1 AND branch_id = $2`, [
      this.sessionId,
      query.start,
    ]);
    if (exists.rowCount !== 1) throw new PostgresStorageError(`Unknown branch start: ${query.start}`);
    const result = await this.pool.query<EntryRow>(`
      SELECT e.*
      FROM ${this.tables.branchEntries} b
      JOIN ${this.tables.entries} e ON e.session_id = b.session_id AND e.id = b.entry_id
      WHERE b.session_id = $1 AND b.branch_id = $2
      ORDER BY b.position ${query.order === "oldestFirst" ? "ASC" : "DESC"}
    `, [this.sessionId, query.start]);
    const stopped: Entry[] = [];
    for (const row of result.rows) {
      const entry = decodeEntry(row);
      stopped.push(entry);
      if (entry.id === query.stopAtId || entry.type === query.stopAtType) break;
    }
    const filtered = stopped
      .filter((entry) => query.type === undefined || entry.type === query.type)
      .filter((entry) => query.customType === undefined || entry.customType === query.customType)
      .filter(
        (entry) =>
          query.cursor === undefined ||
          (query.order === "oldestFirst" ? entry.seq > query.cursor.seq : entry.seq < query.cursor.seq),
      );
    return query.limit === undefined ? filtered : filtered.slice(0, Math.max(0, Math.trunc(query.limit)));
  }

  async scanBranchStructure(query: StorageBranchScan): Promise<EntryStructure[]> {
    const entries = await this.scanBranch(query);
    return entries.map((entry) => ({
      id: entry.id,
      parentId: entry.parentId,
      seq: entry.seq,
      timestamp: entry.timestamp,
      type: entry.type,
      ...(entry.customType === undefined ? {} : { customType: entry.customType }),
    }));
  }

  async scanEntries(query: EntryScan): Promise<Entry[]> {
    this.assertReadable();
    const clauses = ["session_id = $1"];
    const values: unknown[] = [this.sessionId];
    const add = (sql: string, value: unknown): void => {
      values.push(value);
      clauses.push(sql.replace("?", `$${values.length}`));
    };
    if (query.type !== undefined) add("entry_type = ?", query.type);
    if (query.customType !== undefined) add("custom_type = ?", query.customType);
    if (query.fromSeq !== undefined) add("seq >= ?", query.fromSeq);
    if (query.toSeq !== undefined) add("seq <= ?", query.toSeq);
    let limit = "";
    if (query.limit !== undefined) {
      values.push(Math.max(0, Math.trunc(query.limit)));
      limit = ` LIMIT $${values.length}`;
    }
    const result = await this.pool.query<EntryRow>(`
      SELECT * FROM ${this.tables.entries}
      WHERE ${clauses.join(" AND ")}
      ORDER BY seq ${query.order === "desc" ? "DESC" : "ASC"}${limit}
    `, values);
    return result.rows.map(decodeEntry);
  }

  async scanUsage(query: UsageScan): Promise<UsageRow[]> {
    this.assertReadable();
    const clauses = ["session_id = $1"];
    const values: unknown[] = [this.sessionId];
    const add = (sql: string, value: unknown): void => {
      values.push(value);
      clauses.push(sql.replace("?", `$${values.length}`));
    };
    if (query.fromSeq !== undefined) add("seq >= ?", query.fromSeq);
    if (query.toSeq !== undefined) add("seq <= ?", query.toSeq);
    let limit = "";
    if (query.limit !== undefined) {
      values.push(Math.max(0, Math.trunc(query.limit)));
      limit = ` LIMIT $${values.length}`;
    }
    const result = await this.pool.query<UsageRowRecord>(`
      SELECT * FROM ${this.tables.usage}
      WHERE ${clauses.join(" AND ")}
      ORDER BY seq ${query.order === "desc" ? "DESC" : "ASC"}${limit}
    `, values);
    return result.rows.map(decodeUsage);
  }

  async getStats(): Promise<SessionStats> {
    this.assertReadable();
    const result = await this.pool.query<{ message_count: string | number; usage: unknown }>(
      `SELECT message_count, usage FROM ${this.tables.stats} WHERE session_id = $1`,
      [this.sessionId],
    );
    const row = result.rows[0];
    if (row === undefined) throw new PostgresDataCorruptionError(`Missing stats for session ${this.sessionId}`);
    return {
      messageCount: safeInteger(row.message_count, "stats.message_count"),
      usage: validateUsage(row.usage, "stats.usage"),
    };
  }

  async heartbeat(): Promise<"renewed" | "lost" | "transient_failure"> {
    if (this.state !== "open" || this.leaseError) return "lost";
    try {
      await this.beforeLeaseHeartbeat?.();
      const client = await this.pool.connect();
      try {
        const renewed = await renewWriterLease(client, this.tables, this.sessionId, this.lease, this.leaseOptions.ttlMs);
        if (!renewed) {
          this.markLeaseLost();
          return "lost";
        }
        return "renewed";
      } finally {
        client.release();
      }
    } catch {
      return "transient_failure";
    }
  }

  close(): Promise<void> {
    if (this.closePromise !== undefined) return this.closePromise;
    this.state = "closing";
    if (this.heartbeatTimer !== undefined) clearTimeout(this.heartbeatTimer);
    this.closePromise = this.tail.then(async () => {
      try {
        await this.pool.query(
          `DELETE FROM ${this.tables.leases} WHERE session_id = $1 AND owner_id = $2 AND fence = $3`,
          [this.sessionId, this.lease.ownerId, this.lease.fence],
        );
      } catch {
        // Release is best effort; correctness is provided by expiry and fencing.
      } finally {
        this.state = "closed";
        this.onClose?.();
      }
    });
    return this.closePromise;
  }

  private assertReadable(): void {
    if (this.state !== "open") throw new PostgresStorageError(`PostgreSQL session ${this.sessionId} is closed`);
    if (this.leaseError) throw this.leaseError;
  }

  private markLeaseLost(): void {
    this.leaseError ??= new PostgresWriterLeaseLostError(this.sessionId);
    if (this.heartbeatTimer !== undefined) clearTimeout(this.heartbeatTimer);
  }

  private scheduleHeartbeat(): void {
    if (this.state !== "open" || this.leaseError) return;
    this.heartbeatTimer = setTimeout(async () => {
      this.heartbeatTimer = undefined;
      await this.heartbeat();
      this.scheduleHeartbeat();
    }, this.leaseOptions.heartbeatIntervalMs);
    this.heartbeatTimer.unref();
  }
}
