import { type AgentHarnessTool, type AgentMessage, type DriveResult, type LaneLastResult, type Session } from "@earendil-works/pi-agent-core";
import type { Api, Model, Models } from "@earendil-works/pi-ai";
import { type AssistantFinalizationReceiptV1, type CompletionReceiptV1, type ToolSettlement, type ToolReceiptV1 } from "../providers/yxdp-python-tool-gateway.js";
/** @internal */
export type TerminalToolInvocationIdentity = {
    invocationId: string;
    source: "tool_result";
} | {
    invocationId: string;
    source: "tool_acceptance";
    toolName: string;
    argsHash: string;
};
type TerminalLaneLastResult = Extract<LaneLastResult, {
    kind: "run";
}>;
/** @internal */
export declare function resolveTerminalToolInvocationIdentity(session: Session, options: {
    leafId: string;
    prepared: Phase2PreparedRun;
    lastResult: TerminalLaneLastResult;
}): Promise<TerminalToolInvocationIdentity>;
/** @internal */
export declare function validateReconciledTerminalToolReceiptIdentity(session: Session, prepared: Phase2PreparedRun, identity: TerminalToolInvocationIdentity, receipt: ToolReceiptV1): Promise<void>;
/** @internal */
export declare function validateHostTerminalToolReceipt(receipt: ToolReceiptV1): void;
export interface Phase2RunPrepareBody {
    run_id: string;
    session_id: string;
    initial_messages: AgentMessage[];
    initial_grant_id: string;
    prepare_request_id: string;
}
export interface Phase2PrepareOptions {
    body: Phase2RunPrepareBody;
    grantExpiresAt: string;
    attemptId?: string;
    createdAt?: string;
}
export interface Phase2PreparedRun {
    run_id: string;
    session_id: string;
    operation_id: string;
    attempt_id: string;
    prepare_request_id: string;
    prepare_request_hash: string;
    initial_grant_id: string;
    engine_state: "prepared";
    pi_entry_ids: {
        initial_message_entry_ids: string[];
        run_binding_entry_id: string;
    };
}
export interface Phase2ManualDriveAdapterOptions<TContext extends object | undefined> {
    session: Session;
    models: Models;
    model: Model<Api>;
    tools?: AgentHarnessTool<TContext>[];
    toolContext?: TContext | (() => TContext | Promise<TContext>);
    systemPrompt?: string | ((context: TContext) => string | Promise<string>);
    receiptReconciler?: (invocationId: string, identity: {
        run_id: string;
        attempt_id: string;
    }) => Promise<ToolSettlement | undefined>;
    hostFinalizer?: {
        beforeModelRequest: (identity: {
            run_id: string;
            attempt_id: string;
        }) => Promise<void>;
        finalizeAssistant: (identity: {
            run_id: string;
            attempt_id: string;
        }, candidateText: string) => Promise<AssistantFinalizationReceiptV1>;
        persistedFinalization: (identity: {
            run_id: string;
            attempt_id: string;
        }) => Promise<AssistantFinalizationReceiptV1 | undefined>;
        verifyCompletion: (identity: {
            run_id: string;
            attempt_id: string;
        }, finalization: AssistantFinalizationReceiptV1, finalAssistantEntryId: string) => Promise<CompletionReceiptV1>;
        terminalMessage: (finalization: AssistantFinalizationReceiptV1) => AgentMessage;
    };
    runtimeObserver?: (runId: string, event: Record<string, unknown>) => void | Promise<void>;
}
export type Phase4ReconciliationDisposition = {
    kind: "receipt_only";
    invocationId: string;
} | {
    kind: "waiting_authorization";
} | {
    kind: "suspended_manual";
};
/**
 * Phase 2's product-profile carrier adapter. It intentionally exposes only the
 * single-main-lane, manual-drive subset needed to prove that yxdp run/grant
 * references coexist with Pi's op.meta/op.state program counter.
 *
 * Service authentication, prepare idempotency, Python gateways, terminal
 * finalization, and product endpoints remain Phase 3 responsibilities.
 */
export declare class Phase2ManualDriveAdapter<TContext extends object | undefined = object | undefined> {
    private pendingPrepare;
    private readonly runPromises;
    private readonly preparedRuns;
    private readonly harness;
    private readonly session;
    private readonly receiptReconciler;
    private readonly hostFinalizer;
    private readonly runtimeObserver;
    private readonly pendingCommittedEntries;
    private constructor();
    static create<TContext extends object | undefined = object | undefined>(options: Phase2ManualDriveAdapterOptions<TContext>): Promise<Phase2ManualDriveAdapter<TContext>>;
    prepare(options: Phase2PrepareOptions): Promise<Phase2PreparedRun>;
    activateGrant(operationId: string, grantId: string, grantExpiresAt: string): Promise<void>;
    reconciliationDisposition(operationId: string): Promise<Phase4ReconciliationDisposition>;
    markControllerState(operationId: string, state: "waiting_authorization" | "suspended_manual"): Promise<void>;
    attachPrepared(prepared: Phase2PreparedRun): void;
    drivePrepared(operationId: string, pollDeferred?: boolean): Promise<DriveResult>;
    inspectExecution(): Promise<import("@earendil-works/pi-agent-core").LaneExecutionInfo>;
    steer(message: string | AgentMessage): Promise<import("@earendil-works/pi-agent-core").QueueResult>;
    followUp(message: string | AgentMessage): Promise<import("@earendil-works/pi-agent-core").QueueResult>;
    abort(): Promise<import("@earendil-works/pi-agent-core").AbortResult>;
    close(): Promise<void>;
    private settleRunPromise;
    private persistFailedLaneResult;
    private finalizeFailedRun;
    private finalizeRun;
    private appendTerminalAtomic;
    private identityForOperation;
    private ensureHostFinalAssistant;
    private waitForAction;
    private actionOperationId;
}
export {};
