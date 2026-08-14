import type {
  CommittedWrite,
  Entry,
  JsonValue,
  Register,
  SessionMetadata,
  SessionStats,
  UsageRow,
} from "@earendil-works/pi-agent-core";
import type { Pool } from "pg";

export const POSTGRES_STORAGE_VERSION = 1;

export interface PostgresSessionMetadata extends SessionMetadata {
  storageVersion: typeof POSTGRES_STORAGE_VERSION;
}

export interface PostgresWriterLeaseOptions {
  ttlMs?: number;
  heartbeatIntervalMs?: number;
}

export interface ResolvedPostgresWriterLeaseOptions {
  ttlMs: number;
  heartbeatIntervalMs: number;
}

export interface ProjectionSnapshot {
  sessionId: string;
  cursorEpoch: number;
  entries: Entry[];
  registers: Register[];
  usage: UsageRow[];
  stats: SessionStats;
}

export interface ProjectionCommitContext {
  sessionId: string;
  writes: readonly CommittedWrite[];
  firstSeq: number;
  lastSeq: number;
  timestamp: number;
}

export type ProjectionMutation =
  | {
      kind: "operation.upsert";
      operationId: string;
      updatedSeq: number;
      snapshot: JsonValue;
      runId?: string;
      lane?: string;
      attemptId?: string;
      prepareRequestId?: string;
      prepareRequestHash?: string;
      initialGrantId?: string;
      engineState?: string;
      terminalOutcome?: string;
    }
  | {
      kind: "operation.delete";
      operationId: string;
    }
  | {
      kind: "event.append";
      eventId: string;
      eventType: string;
      sourceSeq: number;
      payload: JsonValue;
    };

export interface PostgresProjection {
  readonly name: string;
  projectCommit(context: ProjectionCommitContext): readonly ProjectionMutation[] | Promise<readonly ProjectionMutation[]>;
  rebuild?(snapshot: ProjectionSnapshot): readonly ProjectionMutation[] | Promise<readonly ProjectionMutation[]>;
}

export interface PostgresSessionRepositoryOptions {
  pool: Pool;
  schema?: string;
  writerLease?: PostgresWriterLeaseOptions;
  projections?: readonly PostgresProjection[];
  now?: () => number;
  beforeLeaseHeartbeat?: () => void | Promise<void>;
}

export interface PostgresStorageHandle {
  metadata: PostgresSessionMetadata;
  storage: import("./storage.js").PostgresStorage;
}

export class PostgresStorageError extends Error {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "PostgresStorageError";
  }
}

export class PostgresDataCorruptionError extends PostgresStorageError {
  constructor(message: string, options?: ErrorOptions) {
    super(message, options);
    this.name = "PostgresDataCorruptionError";
  }
}

export class PostgresStorageVersionError extends PostgresStorageError {
  constructor(message: string) {
    super(message);
    this.name = "PostgresStorageVersionError";
  }
}

export class PostgresWriterLeaseActiveError extends PostgresStorageError {
  constructor(sessionId: string) {
    super(`PostgreSQL session ${sessionId} already has an active writer`);
    this.name = "PostgresWriterLeaseActiveError";
  }
}

export class PostgresWriterLeaseLostError extends PostgresStorageError {
  constructor(sessionId: string) {
    super(`PostgreSQL session ${sessionId} writer lease was lost`);
    this.name = "PostgresWriterLeaseLostError";
  }
}

export function resolveWriterLeaseOptions(
  options: PostgresWriterLeaseOptions | undefined,
): ResolvedPostgresWriterLeaseOptions {
  const ttlMs = options?.ttlMs ?? 30_000;
  const heartbeatIntervalMs = options?.heartbeatIntervalMs ?? 10_000;
  if (!Number.isSafeInteger(ttlMs) || ttlMs < 100) {
    throw new RangeError("writerLease.ttlMs must be an integer of at least 100ms");
  }
  if (
    !Number.isSafeInteger(heartbeatIntervalMs) ||
    heartbeatIntervalMs <= 0 ||
    heartbeatIntervalMs >= ttlMs / 2
  ) {
    throw new RangeError("writerLease.heartbeatIntervalMs must be positive and less than ttlMs/2");
  }
  return { ttlMs, heartbeatIntervalMs };
}
