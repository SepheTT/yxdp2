import { type Model, type Models, type Provider } from "@earendil-works/pi-ai";
export declare const YXDP_GATEWAY_API = "yxdp-python-gateway-v1";
export declare const YXDP_GATEWAY_PROVIDER = "yxdp-python-gateway";
export declare const YXDP_GATEWAY_MODEL_ID = "general_capability_authoring_v1";
export interface GatewayAuthorization {
    runId: string;
    sessionId: string;
    attemptId: string;
    grantId: string;
    grantToken: string;
}
export interface GatewayProviderOptions {
    baseUrl: string;
    serviceToken: string;
    authorization: () => GatewayAuthorization | undefined;
    fetch?: typeof globalThis.fetch;
}
export declare function createYxdpPythonGateway(options: GatewayProviderOptions): {
    provider: Provider<typeof YXDP_GATEWAY_API>;
    models: Models;
    model: Model<typeof YXDP_GATEWAY_API>;
};
