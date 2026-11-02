import type { RuntimeConfig } from "../config.js";
import { type Phase2PreparedRun, type Phase2RunPrepareBody } from "./manual-drive-adapter.js";
interface RuntimeLiveEvent {
    schema_version: "agent-runtime.v1";
    run_id: string;
    live_seq: number;
    kind: "model_delta" | "tool_progress" | "artifact_preview";
    payload: Record<string, unknown>;
}
export interface ExecutionToolSpec {
    name: string;
    label: string;
    description: string;
    parameters: Record<string, unknown>;
    owner: "node" | "python";
    execution_mode: "immediate" | "async_job";
    timeout_ms: number;
    replay_policy: "safe" | "never";
    max_effect: "read" | "draft_write" | "artifact_write" | "external_write";
}
export declare class AgentRuntimeService {
    private readonly config;
    private readonly pool;
    private readonly repository;
    private readonly sessions;
    private readonly sessionInitializations;
    private readonly prepares;
    private readonly drives;
    private readonly liveEvents;
    private readonly liveSeq;
    private readonly durableEventChains;
    private readonly sessionsNeedingReload;
    private readonly schema;
    private closed;
    private maintenanceTimer;
    constructor(config: RuntimeConfig);
    initialize(): Promise<void>;
    private waitForRecoveryGatewayReady;
    createSession(sessionId: string): Promise<{
        session_id: string;
        engine_state: "ready";
    }>;
    lookupSession(sessionId: string): Promise<{
        session_id: string;
        engine_state: "ready";
    }>;
    deleteSession(sessionId: string, requestId: string, expectedCursorEpoch: number): Promise<{
        session_id: string;
        deleted: true;
        already_absent: boolean;
        request_id: string;
    }>;
    prepare(body: Phase2RunPrepareBody, grantExpiresAt: string): Promise<Phase2PreparedRun>;
    private prepareOnce;
    lookupRun(runId: string): Promise<Record<string, unknown>>;
    start(runId: string, attemptId: string, grantId: string, grantToken: string, grantExpiresAt: string, pollDeferred?: boolean, reconciliationMode?: "authorized" | "receipt_only" | "authorization_denied"): Promise<Record<string, unknown>>;
    cancel(runId: string): Promise<Record<string, unknown>>;
    events(runId: string, afterSeq: number): Promise<Record<string, unknown>>;
    live(runId: string, afterLiveSeq: number): Promise<RuntimeLiveEvent[] | {
        reset: true;
    }>;
    committedMessages(sessionId: string, afterSeq: number, limit: number): Promise<Record<string, unknown>>;
    metrics(): string;
    rebuildSessionProjections(sessionId: string): Promise<number>;
    close(): Promise<void>;
    private ensureSession;
    private initializeSession;
    measureNextInput(runId: string, input: Record<string, unknown>): Promise<Record<string, unknown>>;
    private operationByRun;
    private nextLiveEvent;
    private queueDurableEvent;
    private observeRuntimeEvent;
    private requirePythonGatewayReady;
    private resolveExecutionProfile;
    private parseExecutionToolSpecs;
    private requireIdentity;
}
export {};
