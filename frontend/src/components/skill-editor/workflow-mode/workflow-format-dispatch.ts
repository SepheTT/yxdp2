export type WorkflowEditorFormat =
  | "loading"
  | "legacy"
  | "general"
  | "general_v2"
  /** A general_workflow_v2 object while the feature flag is off. */
  | "v2_disabled"
  | "unsupported";

export const GENERAL_WORKFLOW_V1_FORMAT = "general_workflow_v1";
export const GENERAL_WORKFLOW_V2_FORMAT = "general_workflow_v2";

/**
 * Which editor opens for one Workflow object.
 *
 * The rule that matters is negative: a `general_workflow_v2` object never falls
 * back to a V1 editor, whatever the flag says. When the flag is off it opens a
 * stable "unavailable" state — the history stays readable and nothing can be
 * tested, published or run — and when the flag state is not known yet it stays
 * in `loading` rather than guessing.
 */
export function resolveWorkflowEditorFormat(input: {
  hasSkillId: boolean;
  requestedFormat?: string | null;
  storedFormat?: string | null;
  /** `undefined` means "not resolved yet"; it never means "off". */
  workflowV2Enabled?: boolean;
}): WorkflowEditorFormat {
  if (input.requestedFormat === GENERAL_WORKFLOW_V2_FORMAT || input.storedFormat === GENERAL_WORKFLOW_V2_FORMAT) {
    if (input.workflowV2Enabled === undefined) return "loading";
    return input.workflowV2Enabled ? "general_v2" : "v2_disabled";
  }
  if (!input.hasSkillId || input.requestedFormat === GENERAL_WORKFLOW_V1_FORMAT) return "general";
  if (input.storedFormat === undefined || input.storedFormat === null) return "loading";
  if (input.storedFormat === GENERAL_WORKFLOW_V1_FORMAT) return "general";
  if (input.storedFormat === "workflow_v1" || input.storedFormat === "") return "legacy";
  return "unsupported";
}

/**
 * Which stored version's format decides the editor.
 *
 * A Skill can hold both V1 and V2 versions once an explicit upgrade has been
 * made, so "the newest version's format" is the wrong answer for every older
 * version. When the caller asked for an exact `version_id` that version decides;
 * a requested version that is not in the list resolves to `"__unreadable__"`
 * rather than silently opening a different one.
 */
export function storedFormatForRequestedVersion(
  versions: Array<{ skill_version_id: string; compiled_dsl?: { format?: unknown } | null }>,
  requestedVersionId: string | null | undefined,
): string {
  const requested = requestedVersionId
    ? versions.find((item) => item.skill_version_id === requestedVersionId)
    : null;
  if (requestedVersionId && !requested) return "__unreadable__";
  return String((requested ?? versions[0])?.compiled_dsl?.format ?? "workflow_v1");
}

export const WORKFLOW_V2_DISABLED_MESSAGE =
  "新版流程当前未开放，暂时不能编辑、测试、发布或运行。历史记录仍可查看；需要开放请联系信息中心。";

export const WORKFLOW_FORMAT_UNSUPPORTED_MESSAGE =
  "这个流程使用了当前编辑器不支持的格式，已停止打开，未按旧格式降级。";
