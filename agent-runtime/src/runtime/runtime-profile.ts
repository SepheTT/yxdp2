import { readRuntimeConstants } from "../contracts.js";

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

export type RuntimeProfilePolicy = RuntimeProfilePolicyBase & (
  | { completionMode: "single_terminal_tool"; terminalToolName: string }
  | { completionMode: "host_finalizer" }
);

function syntheticModelIds(): Record<RuntimeProfile, SyntheticModelId> {
  const constants = readRuntimeConstants();
  const raw = constants.AGENT_RUNTIME_SYNTHETIC_MODEL_IDS_BY_RUNTIME_PROFILE;
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    throw new Error("agent_runtime_synthetic_model_map_invalid");
  }
  const values = raw as Record<string, unknown>;
  const keys = Object.keys(values).sort();
  if (keys.join(",") !== "authoring_revision_v1,default_agent_v1,effect_probe_v1") {
    throw new Error("agent_runtime_synthetic_model_map_keys_invalid");
  }
  if (
    values.effect_probe_v1 !== "general_capability_authoring_v1" ||
    values.authoring_revision_v1 !== "general_capability_authoring_v1" ||
    values.default_agent_v1 !== "default_agent_turn_v1"
  ) {
    throw new Error("agent_runtime_synthetic_model_map_values_invalid");
  }
  return values as Record<RuntimeProfile, SyntheticModelId>;
}

const MODELS = syntheticModelIds();

const POLICIES: Record<RuntimeProfile, RuntimeProfilePolicy> = {
  effect_probe_v1: {
    runtimeProfile: "effect_probe_v1",
    toolNames: ["effect_probe.increment"],
    completionMode: "single_terminal_tool",
    terminalToolName: "effect_probe.increment",
    completionKind: "effect_probe_v1",
    syntheticModelId: MODELS.effect_probe_v1,
    systemPrompt: "Use effect_probe.increment only for the exact pre-authorized probe. Host receipts alone determine completion.",
  },
  authoring_revision_v1: {
    runtimeProfile: "authoring_revision_v1",
    toolNames: ["authoring.draft.get", "authoring.draft.revise"],
    completionMode: "single_terminal_tool",
    terminalToolName: "authoring.draft.revise",
    completionKind: "authoring_revision_v1",
    syntheticModelId: MODELS.authoring_revision_v1,
    systemPrompt: "Read only the bound draft, then revise it only with the authorized identity command. Never Apply, publish, enumerate drafts, or invoke an external business operation. Host receipts alone determine completion.",
  },
  default_agent_v1: {
    runtimeProfile: "default_agent_v1",
    toolNames: [],
    completionMode: "host_finalizer",
    completionKind: "default_agent_turn_v1",
    syntheticModelId: MODELS.default_agent_v1,
    systemPrompt: "Use only Python-host-authorized tools and treat durable host receipts as the source of business, evidence, and completion truth.",
  },
};

export function runtimeProfilePolicy(profile: RuntimeProfile): RuntimeProfilePolicy {
  const policy = POLICIES[profile];
  if (policy === undefined) throw new Error("agent_runtime_profile_invalid");
  return policy;
}

export function parseRuntimeProfile(value: unknown): RuntimeProfile {
  if (value !== "effect_probe_v1" && value !== "authoring_revision_v1" && value !== "default_agent_v1") {
    throw new Error("agent_runtime_profile_invalid");
  }
  return value;
}
