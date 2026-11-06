import type { AgentHarnessTool, Session } from "@earendil-works/pi-agent-core";
import type { GatewayAuthorization } from "../providers/yxdp-python-gateway.js";
import type { ExecutionToolSpec } from "./agent-runtime.js";
export declare class DefaultAgentLocalTools {
    private readonly session;
    private readonly authorization;
    private readonly now;
    private readonly assertToolAllowed?;
    readonly tools: AgentHarnessTool<object | undefined>[];
    constructor(session: Session, specs: readonly ExecutionToolSpec[], authorization: () => GatewayAuthorization | undefined, now?: () => number, assertToolAllowed?: ((name: string) => Promise<void>) | undefined);
    private tool;
    private executeTask;
    private result;
}
