export const POSTGRES_STORAGE_VERSION = 1;
export class PostgresStorageError extends Error {
    constructor(message, options) {
        super(message, options);
        this.name = "PostgresStorageError";
    }
}
export class PostgresDataCorruptionError extends PostgresStorageError {
    constructor(message, options) {
        super(message, options);
        this.name = "PostgresDataCorruptionError";
    }
}
export class PostgresStorageVersionError extends PostgresStorageError {
    constructor(message) {
        super(message);
        this.name = "PostgresStorageVersionError";
    }
}
export class PostgresWriterLeaseActiveError extends PostgresStorageError {
    constructor(sessionId) {
        super(`PostgreSQL session ${sessionId} already has an active writer`);
        this.name = "PostgresWriterLeaseActiveError";
    }
}
export class PostgresWriterLeaseLostError extends PostgresStorageError {
    constructor(sessionId) {
        super(`PostgreSQL session ${sessionId} writer lease was lost`);
        this.name = "PostgresWriterLeaseLostError";
    }
}
export function resolveWriterLeaseOptions(options) {
    const ttlMs = options?.ttlMs ?? 30_000;
    const heartbeatIntervalMs = options?.heartbeatIntervalMs ?? 10_000;
    if (!Number.isSafeInteger(ttlMs) || ttlMs < 100) {
        throw new RangeError("writerLease.ttlMs must be an integer of at least 100ms");
    }
    if (!Number.isSafeInteger(heartbeatIntervalMs) ||
        heartbeatIntervalMs <= 0 ||
        heartbeatIntervalMs >= ttlMs / 2) {
        throw new RangeError("writerLease.heartbeatIntervalMs must be positive and less than ttlMs/2");
    }
    return { ttlMs, heartbeatIntervalMs };
}
//# sourceMappingURL=types.js.map