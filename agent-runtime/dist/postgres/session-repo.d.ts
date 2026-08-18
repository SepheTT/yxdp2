import { type ForkOptions, type Session, type SessionCreateOptions, type SessionRepo } from "@earendil-works/pi-agent-core";
import { type PostgresSessionMetadata, type PostgresSessionRepositoryOptions, type PostgresStorageHandle } from "./types.js";
export interface IdempotentSessionDeleteResult {
    session_id: string;
    deleted: true;
    already_absent: boolean;
    request_id: string;
}
export declare class PostgresSessionRepository implements SessionRepo<PostgresSessionMetadata> {
    private readonly options;
    private readonly tables;
    private readonly leaseOptions;
    private readonly activeStorages;
    private closed;
    private closePromise;
    constructor(options: PostgresSessionRepositoryOptions);
    migrate(): Promise<void>;
    create(options: SessionCreateOptions): Promise<Session<PostgresSessionMetadata>>;
    createStorage(options: SessionCreateOptions): Promise<PostgresStorageHandle>;
    open(metadata: PostgresSessionMetadata): Promise<Session<PostgresSessionMetadata>>;
    list(): Promise<PostgresSessionMetadata[]>;
    delete(metadata: PostgresSessionMetadata): Promise<void>;
    deleteIdempotent(sessionId: string, requestId: string, expectedCursorEpoch: number): Promise<IdempotentSessionDeleteResult>;
    purgeExpiredDeletionRequests(limit?: number): Promise<number>;
    fork(source: PostgresSessionMetadata, options: ForkOptions & SessionCreateOptions): Promise<Session<PostgresSessionMetadata>>;
    private forkAtBoundary;
    rebuildProjections(metadata: PostgresSessionMetadata): Promise<number>;
    close(): Promise<void>;
    [Symbol.asyncDispose](): Promise<void>;
    private insertInitialSession;
    private readSessionRow;
    private trackStorage;
    private assertOpen;
}
