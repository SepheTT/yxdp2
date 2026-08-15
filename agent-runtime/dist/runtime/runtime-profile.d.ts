export type RuntimeProfile = "effect_probe_v1" | "authoring_revision_v1";
export type CompletionKind = RuntimeProfile;
export interface RuntimeProfilePolicy {
    runtimeProfile: RuntimeProfile;
    toolNames: readonly string[];
    terminalToolName: string;
    completionKind: CompletionKind;
    systemPrompt: string;
}
export declare function runtimeProfilePolicy(profile: RuntimeProfile): RuntimeProfilePolicy;
export declare function parseRuntimeProfile(value: unknown): RuntimeProfile;
