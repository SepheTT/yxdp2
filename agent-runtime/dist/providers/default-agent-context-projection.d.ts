import type { Context } from "@earendil-works/pi-ai";
export type DeepAgentContextBudgetMode = "off" | "bounded";
export interface DeepAgentContextBudgetOptions {
    mode: DeepAgentContextBudgetMode;
    historyTurns: number;
    historyChars: number;
}
export interface DeepAgentContextProjectionTelemetry {
    context_budget_mode: DeepAgentContextBudgetMode;
    original_message_count: number;
    projected_message_count: number;
    original_character_count: number;
    projected_character_count: number;
    retained_history_turns: number;
    dropped_history_turns: number;
    dropped_tool_call_count: number;
    dropped_tool_result_count: number;
    dropped_thinking_count: number;
    current_turn_message_count: number;
    retained_original_turn_ordinals: number[];
    projection_elapsed_ms: number;
}
export interface DeepAgentContextProjection {
    context: Context;
    telemetry: DeepAgentContextProjectionTelemetry;
}
export declare function projectDefaultAgentModelContext(context: Context, options: DeepAgentContextBudgetOptions): DeepAgentContextProjection;
