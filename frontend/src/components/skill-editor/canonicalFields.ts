import type {
  CreateSkillPayload,
  CreateSkillVersionPayload,
  EntryShellPolicy,
  LaunchContract,
  PreferredEntryShell,
} from "@/lib/api";
import type { EditorDraft } from "./types";
import { createDefaultLaunchContract } from "./types";

type ExecutionProfile = "medical_strict" | "general_flexible";

type CanonicalSkillFieldOptions = {
  executionProfile: ExecutionProfile;
  skillKind: "prompt" | "package" | "workflow";
  capabilityType?: string | null;
};

type CanonicalVersionFieldOptions = {
  executionProfile: ExecutionProfile;
  runtimeMode?: string | null;
  runContract?: EditorDraft["run_contract"];
  entryShellPolicy?: EntryShellPolicy | null;
  launchContract?: LaunchContract | null;
};

function normalizeCanonicalEntryShellPolicy(
  value: EntryShellPolicy | null | undefined,
  executionProfile: ExecutionProfile,
): EntryShellPolicy {
  const normalized = String(value || "auto").trim();
  if (executionProfile === "medical_strict") {
    return normalized === "case_workspace" ? "case_workspace" : "auto";
  }
  if (normalized === "chat" || normalized === "general_run") {
    return normalized;
  }
  return "auto";
}

export function resolveCanonicalPreferredEntryShell(
  options: CanonicalVersionFieldOptions,
): PreferredEntryShell {
  const runtimeMode = String(options.runtimeMode || "default").trim();
  const fallbackLaunchContract = createDefaultLaunchContract(
    options.runContract?.needs_case ? "case" : "general",
    runtimeMode,
  );
  const explicitLaunchContract = options.launchContract ?? fallbackLaunchContract;
  const launchMode = String(explicitLaunchContract?.mode || "").trim().toLowerCase();
  const entryShellPolicy = normalizeCanonicalEntryShellPolicy(
    options.entryShellPolicy,
    options.executionProfile,
  );

  if (entryShellPolicy !== "auto") {
    return entryShellPolicy;
  }
  if (options.executionProfile === "medical_strict") {
    return "case_workspace";
  }
  if (runtimeMode === "deep_agent" || launchMode === "workspace" || launchMode === "chat") {
    return "chat";
  }
  return "general_run";
}

function deriveCapabilityFamily({
  executionProfile,
  skillKind,
  capabilityType,
}: CanonicalSkillFieldOptions): string {
  const explicit = String(capabilityType || "").trim();
  if (explicit) {
    return explicit;
  }
  if (skillKind === "workflow") {
    return "automate";
  }
  if (executionProfile === "medical_strict") {
    return "evaluate";
  }
  return "utility";
}

export function buildCanonicalSkillFields(
  options: CanonicalSkillFieldOptions,
): Pick<
  CreateSkillPayload,
  "skill_kind" | "domain_engine" | "capability_family"
> {
  return {
    skill_kind: options.skillKind,
    domain_engine:
      options.executionProfile === "medical_strict" ? "clinical" : "general",
    capability_family: deriveCapabilityFamily(options),
  };
}

export function buildCanonicalVersionFields(
  options: CanonicalVersionFieldOptions,
): Pick<
  CreateSkillVersionPayload,
  "runtime_adapter" | "entry_shell_policy" | "launch_contract" | "output_object_types"
> {
  const runtimeMode = String(options.runtimeMode || "default").trim();
  const fallbackLaunchContract = createDefaultLaunchContract(
    options.runContract?.needs_case ? "case" : "general",
    runtimeMode,
  );
  const explicitLaunchContract = options.launchContract ?? fallbackLaunchContract;
  const entryShellPolicy = normalizeCanonicalEntryShellPolicy(
    options.entryShellPolicy,
    options.executionProfile,
  );

  if (runtimeMode === "workflow") {
    return {
      runtime_adapter: "workflow",
      entry_shell_policy: entryShellPolicy,
      launch_contract: explicitLaunchContract,
      output_object_types: ["artifact"],
    };
  }

  if (runtimeMode === "deep_agent") {
    return {
      runtime_adapter: "deep_agent",
      entry_shell_policy: entryShellPolicy,
      launch_contract: explicitLaunchContract,
      output_object_types: ["artifact"],
    };
  }

  if (options.executionProfile === "medical_strict") {
    return {
      runtime_adapter: "clinical_case",
      entry_shell_policy: entryShellPolicy,
      launch_contract: explicitLaunchContract,
      output_object_types: ["finding"],
    };
  }

  if (options.runContract?.needs_case) {
    return {
      runtime_adapter: "prompt",
      entry_shell_policy: entryShellPolicy,
      launch_contract: explicitLaunchContract,
    };
  }

  return {
    runtime_adapter: "prompt",
    entry_shell_policy: entryShellPolicy,
    launch_contract: explicitLaunchContract,
    output_object_types: ["consult_answer"],
  };
}
