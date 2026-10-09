import type { AgentHarnessTool, Session } from "@earendil-works/pi-agent-core";
import type { GatewayAuthorization } from "../providers/yxdp-python-gateway.js";
import type { ExecutionToolSpec } from "./agent-runtime.js";
export declare class DefaultAgentLocalTools {
    private readonly session;
    private readonly authorization;
    private readonly now;
    readonly tools: AgentHarnessTool<object | undefined>[];
    constructor(session: Session, specs: readonly ExecutionToolSpec[], authorization: () => GatewayAuthorization | undefined, now?: () => number);
    private tool;
    private executeTask;
    private result;
}
export declare function settleSourceFailureTasks(session: Session, runId: string, outcome: string, finalizationRef: string): Promise<void>;
