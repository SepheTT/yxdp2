import type {
  CreateSkillPayload,
  CreateSkillVersionPayload,
} from "@/lib/api";
import type { EditorDraft } from "./types";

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

  if (runtimeMode === "workflow") {
    return {
      runtime_adapter: "workflow",
      launch_contract: {
        mode: "job",
        entry_label: "开始分析",
        result_surface: "artifact_preview",
        supports_inline_edit: false,
        export_formats: [],
        history_mode: "runs",
      },
      output_object_types: ["artifact"],
    };
  }

  if (runtimeMode === "deep_agent") {
    return {
      runtime_adapter: "deep_agent",
      launch_contract: {
        mode: "workspace",
        entry_label: "打开工作台",
        result_surface: "workspace_editor",
        supports_inline_edit: true,
        export_formats: [],
        history_mode: "session",
      },
      output_object_types: ["artifact"],
    };
  }

  if (options.executionProfile === "medical_strict") {
    return {
      runtime_adapter: "clinical_case",
      output_object_types: ["finding"],
    };
  }

  if (options.runContract?.needs_case) {
    return {
      runtime_adapter: "prompt",
      launch_contract: {
        mode: "job",
        entry_label: "开始分析",
        result_surface: "review_detail",
        supports_inline_edit: false,
        export_formats: [],
        history_mode: "runs",
      },
    };
  }

  return {
    runtime_adapter: "prompt",
    launch_contract: {
      mode: "chat",
      entry_label: "开始对话",
      result_surface: "chat_session",
      supports_inline_edit: false,
      export_formats: [],
      history_mode: "session",
    },
    output_object_types: ["consult_answer"],
  };
}
