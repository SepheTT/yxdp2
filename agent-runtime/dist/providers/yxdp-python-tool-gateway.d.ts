import type { AgentHarnessTool, JsonValue, Session } from "@earendil-works/pi-agent-core";
import type { RuntimeProfilePolicy } from "../runtime/runtime-profile.js";
import type { ExecutionToolSpec } from "../runtime/agent-runtime.js";
import type { GatewayAuthorization } from "./yxdp-python-gateway.js";
export declare const TOOL_RECEIPT_FACT_PREFIX = "yxdp.tool-receipt/";
export declare const COMPLETION_RECEIPT_FACT_PREFIX = "yxdp.completion/";
export declare const TOOL_ACCEPTANCE_FACT_PREFIX = "yxdp.tool-acceptance/";
export declare const ASSISTANT_FINALIZATION_FACT_PREFIX = "yxdp.finalization/";
export declare const MODEL_INPUT_BUDGET_FACT_PREFIX = "yxdp.model-input-budget/";
type JsonRecord = Record<string, unknown>;
export interface ToolReceiptV1 extends JsonRecord {
    schema_version: "agent-runtime.v1";
    receipt_id: string;
    invocation_id: string;
    tool_name: string;
    args_hash: string;
    status: "succeeded" | "failed" | "rejected" | "cancelled";
    replay_policy: "safe" | "never";
    effect_committed: boolean;
    termination_eligible: boolean;
    result: JsonRecord;
    error_code: string | null;
    error_message_safe: string | null;
    business_refs: string[];
    evidence_refs: string[];
    artifact_refs: string[];
    created_at: string;
}
export interface CompletionReceiptV1 extends JsonRecord {
    schema_version: "agent-runtime.v1";
    completion_receipt_id: string;
    verification_id: string;
    request_hash: string;
    run_id: string;
    completion_kind: "effect_probe_v1" | "authoring_revision_v1" | "default_agent_turn_v1";
    qualified: boolean;
    tool_receipt_refs: string[];
    model_receipt_refs: string[];
    business_refs: string[];
    validation_refs: string[];
    failure_codes: string[];
    created_at: string;
}
export interface ToolSettlement {
    toolReceipt: ToolReceiptV1;
    completionReceipt?: CompletionReceiptV1;
}
export interface AssistantFinalizationReceiptV1 extends JsonRecord {
    schema_version: "agent-runtime.v1";
    receipt_id: string;
    request_id: string;
    request_hash: string;
    run_id: string;
    attempt_id: string;
    finalization_kind: "generic_citation_audit" | "default_agent_kb_v2" | "default_agent_controlled_excerpt_v1" | "default_agent_controlled_protocol_incomplete_v1" | "default_agent_composable_evidence_v1" | "default_agent_composable_evidence_unavailable_v1" | "default_agent_composable_mixed_v1" | "default_agent_composable_partial_v1" | "default_agent_composable_evidence_v2" | "default_agent_composable_evidence_unavailable_v2" | "default_agent_composable_mixed_v2" | "default_agent_composable_ordinary_v2";
    final_text: string;
    final_text_hash: string;
    artifact_projection_json: JsonRecord;
    evidence_refs: string[];
    tool_receipt_refs: string[];
    model_receipt_refs: string[];
    created_at: string;
}
interface ToolGatewayOptions {
    baseUrl: string;
    serviceToken: string;
    authorization: () => GatewayAuthorization | undefined;
    session: Session;
    policy: RuntimeProfilePolicy;
    toolSpecs?: readonly ExecutionToolSpec[];
    isolatedReviewExecution?: {
        maxTokens: number;
        temperature: number;
        parallelToolCalls: false;
    };
    now?: () => number;
}
export declare function providerAssistantMessage(value: unknown): JsonRecord;
export declare function buildTerminalInputBudgetContext(options: {
    modelPayload: JsonValue;
    continuationPayload?: JsonValue;
    assistantMessage: unknown;
    invocationId: string;
    toolCallId: string;
    toolName: string;
    isolatedReviewExecution?: {
        maxTokens: number;
        temperature: number;
        parallelToolCalls: false;
    };
}): JsonRecord;
export declare class YxdpPythonToolGateway {
    private readonly options;
    readonly tools: AgentHarnessTool<object | undefined>[];
    private readonly now;
    private testBoundaryHook;
    private readonly specs;
    constructor(options: ToolGatewayOptions);
    installTestBoundaryHook(hook: ((boundary: "receipt_parsed_before_persist") => Promise<void>) | undefined): void;
    private startedHostIdentity;
    private toolPolicyIdentity;
    private materialPrepareTools;
    private captureToolPolicy;
    isMaterialPreparation(identity: {
        run_id: string;
        attempt_id: string;
    }): boolean;
    assertDefaultAgentToolAllowed(identity: {
        run_id: string;
        attempt_id: string;
    }, name: string): Promise<void>;
    projectMaterialPreparation(identity: {
        run_id: string;
        attempt_id: string;
    }, payload: JsonValue): Promise<JsonValue>;
    initialSelectedSkillCall(identity: {
        run_id: string;
        attempt_id: string;
    }): Promise<import("@earendil-works/pi-ai").ToolCall | undefined>;
    prepareDefaultAgentModelRound(identity: {
        run_id: string;
        attempt_id: string;
    }, modelPayload?: unknown, continuationPayload?: unknown, measurementBasis?: {
        payload: JsonValue;
        generatorContractVersion: string | null;
    }): Promise<void>;
    defaultAgentNoToolRecoveryPrompt(identity: {
        run_id: string;
        attempt_id: string;
    }, candidateText?: string): Promise<string | undefined>;
    defaultAgentControlledBatchRecoveryPrompt(identity: {
        run_id: string;
        attempt_id: string;
    }): Promise<string | undefined>;
    defaultAgentReviewRecoveryPrompt(identity: {
        run_id: string;
        attempt_id: string;
    }, kind: "truncation" | "format"): Promise<string | undefined>;
    finalizeDefaultAgentAssistant(identity: {
        run_id: string;
        attempt_id: string;
    }, candidateText: string): Promise<AssistantFinalizationReceiptV1>;
    getPersistedDefaultAgentFinalization(identity: {
        run_id: string;
        attempt_id: string;
    }): Promise<AssistantFinalizationReceiptV1 | undefined>;
    verifyDefaultAgentCompletion(identity: {
        run_id: string;
        attempt_id: string;
    }, finalization: AssistantFinalizationReceiptV1, finalAssistantEntryId: string): Promise<CompletionReceiptV1>;
    private finalizationContext;
    private serviceHeaders;
    private requireDefaultAgentProfile;
    reconcileInvocation(invocationId: string, identity: {
        run_id: string;
        attempt_id: string;
    }): Promise<ToolSettlement | undefined>;
    reconcileEffectProbe(invocationId: string, identity: {
        run_id: string;
        attempt_id: string;
    }): Promise<ToolSettlement | undefined>;
    private toolResult;
    private tool;
    private batchMetadata;
    private terminalInputBudgetContext;
    private lookupReceipt;
    private invocationToolName;
    private hasPersistedAcceptance;
    private persistToolAcceptance;
    private pollAsync;
    private requestCancel;
    private verifyCompletion;
    private persistToolReceiptFact;
}
export {};
