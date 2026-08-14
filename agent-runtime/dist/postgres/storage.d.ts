import { type CommitResult, type Entry, type EntryScan, type EntryStructure, type Register, type RegisterNamespace, type SessionStats, type Storage, type StorageBranchScan, type Transaction, type UsageRow, type UsageScan } from "@earendil-works/pi-agent-core";
import type { Pool, PoolClient } from "pg";
import { type PostgresProjection, type ProjectionMutation, type ProjectionSnapshot, type ResolvedPostgresWriterLeaseOptions } from "./types.js";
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
export declare function postgresTableNames(schemaName: string): PostgresTableNames;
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
export declare function acquireWriterLease(client: PoolClient, tables: PostgresTableNames, sessionId: string, ownerId: string, ttlMs: number): Promise<WriterLeaseClaim | undefined>;
export declare function applyProjectionMutations(client: PoolClient, tables: PostgresTableNames, sessionId: string, mutations: readonly ProjectionMutation[]): Promise<void>;
export declare function loadProjectionSnapshot(client: PoolClient, tables: PostgresTableNames, sessionId: string): Promise<ProjectionSnapshot>;
export declare function rebuildCanonicalProjections(client: PoolClient, tables: PostgresTableNames, sessionId: string): Promise<void>;
export declare class PostgresStorage implements Storage {
    readonly sessionId: string;
    readonly ownerId: string;
    readonly fence: number;
    private readonly pool;
    private readonly tables;
    private readonly lease;
    private readonly leaseOptions;
    private readonly projections;
    private readonly beforeLeaseHeartbeat;
    private readonly onClose;
    private tail;
    private state;
    private leaseError;
    private heartbeatTimer;
    private closePromise;
    constructor(options: PostgresStorageOptions);
    commit(transaction: Transaction): Promise<CommitResult>;
    runAfterAdmitted<T>(operation: () => Promise<T>): Promise<T>;
    private commitSerialized;
    getEntries(ids: string[]): Promise<Map<string, Entry>>;
    getRegister<TNamespace extends RegisterNamespace>(namespace: TNamespace, key: string): Promise<Register<TNamespace> | undefined>;
    listRegisters<TNamespace extends RegisterNamespace>(namespace: TNamespace, keyPrefix?: string): Promise<Register<TNamespace>[]>;
    scanBranch(query: StorageBranchScan): Promise<Entry[]>;
    scanBranchStructure(query: StorageBranchScan): Promise<EntryStructure[]>;
    scanEntries(query: EntryScan): Promise<Entry[]>;
    scanUsage(query: UsageScan): Promise<UsageRow[]>;
    getStats(): Promise<SessionStats>;
    heartbeat(): Promise<"renewed" | "lost" | "transient_failure">;
    close(): Promise<void>;
    private assertReadable;
    private markLeaseLost;
    private scheduleHeartbeat;
}
export {};
