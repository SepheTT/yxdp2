import type { RuntimeConfig } from "../config.js";
import { type Phase2PreparedRun, type Phase2RunPrepareBody } from "./manual-drive-adapter.js";
export declare class AgentRuntimeService {
    private readonly config;
    private readonly pool;
    private readonly repository;
    private readonly sessions;
    private readonly sessionInitializations;
    private readonly prepares;
    private readonly drives;
    private readonly schema;
    private closed;
    constructor(config: RuntimeConfig);
    initialize(): Promise<void>;
    createSession(sessionId: string): Promise<{
        session_id: string;
        engine_state: "ready";
    }>;
    lookupSession(sessionId: string): Promise<{
        session_id: string;
        engine_state: "ready";
    }>;
    prepare(body: Phase2RunPrepareBody, grantExpiresAt: string): Promise<Phase2PreparedRun>;
    private prepareOnce;
    lookupRun(runId: string): Promise<Record<string, unknown>>;
    start(runId: string, attemptId: string, grantId: string, grantToken: string, grantExpiresAt: string, pollDeferred?: boolean, reconciliationMode?: "authorized" | "receipt_only" | "authorization_denied"): Promise<Record<string, unknown>>;
    cancel(runId: string): Promise<Record<string, unknown>>;
    events(runId: string, afterSeq: number): Promise<Record<string, unknown>>;
    rebuildSessionProjections(sessionId: string): Promise<number>;
    close(): Promise<void>;
    private ensureSession;
    private initializeSession;
    private operationByRun;
    private requirePythonGatewayReady;
    private resolveExecutionProfile;
    private requireIdentity;
}
