import type { AgentHarnessTool, Session } from "@earendil-works/pi-agent-core";
import type { RuntimeProfilePolicy } from "../runtime/runtime-profile.js";
import type { GatewayAuthorization } from "./yxdp-python-gateway.js";
export declare const TOOL_RECEIPT_FACT_PREFIX = "yxdp.tool-receipt/";
export declare const COMPLETION_RECEIPT_FACT_PREFIX = "yxdp.completion/";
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
    completion_kind: "effect_probe_v1" | "authoring_revision_v1";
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
interface ToolGatewayOptions {
    baseUrl: string;
    serviceToken: string;
    authorization: () => GatewayAuthorization | undefined;
    session: Session;
    policy: RuntimeProfilePolicy;
    now?: () => number;
}
export declare class YxdpPythonToolGateway {
    private readonly options;
    readonly tools: AgentHarnessTool<object | undefined>[];
    private readonly now;
    private testBoundaryHook;
    constructor(options: ToolGatewayOptions);
    installTestBoundaryHook(hook: ((boundary: "receipt_parsed_before_persist") => Promise<void>) | undefined): void;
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
    private lookupReceipt;
    private verifyCompletion;
    private persistToolReceiptFact;
}
export {};
