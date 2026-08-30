import { type Model, type Models, type Provider } from "@earendil-works/pi-ai";
import type { SyntheticModelId } from "../runtime/runtime-profile.js";
import { type DeepAgentContextBudgetOptions, type DeepAgentContextProjectionTelemetry } from "./default-agent-context-projection.js";
export declare const YXDP_GATEWAY_API = "yxdp-python-gateway-v1";
export declare const YXDP_GATEWAY_PROVIDER = "yxdp-python-gateway";
export interface GatewayAuthorization {
    runId: string;
    sessionId: string;
    attemptId: string;
    grantId: string;
    grantToken: string;
    grantExpiresAt?: string;
}
export interface GatewayProviderOptions {
    baseUrl: string;
    serviceToken: string;
    modelId: SyntheticModelId;
    authorization: () => GatewayAuthorization | undefined;
    contextBudget?: DeepAgentContextBudgetOptions;
    contextBudgetTelemetry?: (event: DeepAgentContextBudgetEvent) => void;
    fetch?: typeof globalThis.fetch;
}
export interface DeepAgentContextBudgetEvent extends DeepAgentContextProjectionTelemetry {
    event: "deep_agent_context_budget";
    run_id: string;
    attempt_id: string;
    logical_call_id: string;
    provider_input_tokens: number | null;
    provider_output_tokens: number | null;
}
export declare function createYxdpPythonGateway(options: GatewayProviderOptions): {
    provider: Provider<typeof YXDP_GATEWAY_API>;
    models: Models;
    model: Model<typeof YXDP_GATEWAY_API>;
};
