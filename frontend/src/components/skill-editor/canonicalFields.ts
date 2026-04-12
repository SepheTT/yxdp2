import type {
  CreateSkillPayload,
  CreateSkillVersionPayload,
  LaunchContract,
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
  launchContract?: LaunchContract | null;
};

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
  "runtime_adapter" | "launch_contract" | "output_object_types"
> {
  const runtimeMode = String(options.runtimeMode || "default").trim();
  const fallbackLaunchContract = createDefaultLaunchContract(
    options.runContract?.needs_case ? "case" : "general",
    runtimeMode,
  );
  const explicitLaunchContract = options.launchContract ?? fallbackLaunchContract;

  if (runtimeMode === "workflow") {
    return {
      runtime_adapter: "workflow",
      launch_contract: explicitLaunchContract,
      output_object_types: ["artifact"],
    };
  }

  if (runtimeMode === "deep_agent") {
    return {
      runtime_adapter: "deep_agent",
      launch_contract: explicitLaunchContract,
      output_object_types: ["artifact"],
    };
  }

  if (options.executionProfile === "medical_strict") {
    return {
      runtime_adapter: "clinical_case",
      launch_contract: explicitLaunchContract,
      output_object_types: ["finding"],
    };
  }

  if (options.runContract?.needs_case) {
    return {
      runtime_adapter: "prompt",
      launch_contract: explicitLaunchContract,
    };
  }

  return {
    runtime_adapter: "prompt",
    launch_contract: explicitLaunchContract,
    output_object_types: ["consult_answer"],
  };
}
