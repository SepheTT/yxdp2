import { type JsonValue, type Model, type Models, type Provider, type ToolCall } from "@earendil-works/pi-ai";
import type { SyntheticModelId } from "../runtime/runtime-profile.js";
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
    beforeRequest?: (request: JsonValue) => Promise<JsonValue | void>;
    initialToolCall?: () => Promise<ToolCall | undefined>;
    parallelToolCalls?: boolean;
    fetch?: typeof globalThis.fetch;
}
export declare function createYxdpPythonGateway(options: GatewayProviderOptions): {
    provider: Provider<typeof YXDP_GATEWAY_API>;
    models: Models;
    model: Model<typeof YXDP_GATEWAY_API>;
};
