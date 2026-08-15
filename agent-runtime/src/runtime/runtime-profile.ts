export type RuntimeProfile = "effect_probe_v1" | "authoring_revision_v1";
export type CompletionKind = RuntimeProfile;

export interface RuntimeProfilePolicy {
  runtimeProfile: RuntimeProfile;
  toolNames: readonly string[];
  terminalToolName: string;
  completionKind: CompletionKind;
  systemPrompt: string;
}

const POLICIES: Record<RuntimeProfile, RuntimeProfilePolicy> = {
  effect_probe_v1: {
    runtimeProfile: "effect_probe_v1",
    toolNames: ["effect_probe.increment"],
    terminalToolName: "effect_probe.increment",
    completionKind: "effect_probe_v1",
    systemPrompt: "Use effect_probe.increment only for the exact pre-authorized probe. Host receipts alone determine completion.",
  },
  authoring_revision_v1: {
    runtimeProfile: "authoring_revision_v1",
    toolNames: ["authoring.draft.get", "authoring.draft.revise"],
    terminalToolName: "authoring.draft.revise",
    completionKind: "authoring_revision_v1",
    systemPrompt: "Read only the bound draft, then revise it only with the authorized identity command. Never Apply, publish, enumerate drafts, or invoke an external business operation. Host receipts alone determine completion.",
  },
};

export function runtimeProfilePolicy(profile: RuntimeProfile): RuntimeProfilePolicy {
  const policy = POLICIES[profile];
  if (policy === undefined) throw new Error("agent_runtime_profile_invalid");
  return policy;
}

export function parseRuntimeProfile(value: unknown): RuntimeProfile {
  if (value !== "effect_probe_v1" && value !== "authoring_revision_v1") {
    throw new Error("agent_runtime_profile_invalid");
  }
  return value;
}
