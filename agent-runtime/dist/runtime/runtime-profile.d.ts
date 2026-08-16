export type RuntimeProfile = "effect_probe_v1" | "authoring_revision_v1" | "default_agent_v1";
export type CompletionKind = "effect_probe_v1" | "authoring_revision_v1" | "default_agent_turn_v1";
export type SyntheticModelId = "general_capability_authoring_v1" | "default_agent_turn_v1";
interface RuntimeProfilePolicyBase {
    runtimeProfile: RuntimeProfile;
    toolNames: readonly string[];
    completionKind: CompletionKind;
    syntheticModelId: SyntheticModelId;
    systemPrompt: string;
}
export type RuntimeProfilePolicy = RuntimeProfilePolicyBase & ({
    completionMode: "single_terminal_tool";
    terminalToolName: string;
} | {
    completionMode: "host_finalizer";
});
export declare function runtimeProfilePolicy(profile: RuntimeProfile): RuntimeProfilePolicy;
export declare function parseRuntimeProfile(value: unknown): RuntimeProfile;
export {};
