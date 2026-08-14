import type { CommittedWrite, Entry, JsonValue, Register, SessionMetadata, SessionStats, UsageRow } from "@earendil-works/pi-agent-core";
import type { Pool } from "pg";
export declare const POSTGRES_STORAGE_VERSION = 1;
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
export type ProjectionMutation = {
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
} | {
    kind: "operation.delete";
    operationId: string;
} | {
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
export declare class PostgresStorageError extends Error {
    constructor(message: string, options?: ErrorOptions);
}
export declare class PostgresDataCorruptionError extends PostgresStorageError {
    constructor(message: string, options?: ErrorOptions);
}
export declare class PostgresStorageVersionError extends PostgresStorageError {
    constructor(message: string);
}
export declare class PostgresWriterLeaseActiveError extends PostgresStorageError {
    constructor(sessionId: string);
}
export declare class PostgresWriterLeaseLostError extends PostgresStorageError {
    constructor(sessionId: string);
}
export declare function resolveWriterLeaseOptions(options: PostgresWriterLeaseOptions | undefined): ResolvedPostgresWriterLeaseOptions;
