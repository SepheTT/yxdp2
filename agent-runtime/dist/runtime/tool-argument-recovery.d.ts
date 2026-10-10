import type { AgentHarnessTool } from "@earendil-works/pi-agent-core";
/** Pi's prepareToolCall calls prepareArguments before its schema validator. */
export declare function withToolArgumentRecovery<TContext extends object | undefined>(tool: AgentHarnessTool<TContext>): AgentHarnessTool<TContext>;
