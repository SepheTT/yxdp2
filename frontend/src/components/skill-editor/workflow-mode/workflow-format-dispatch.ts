export type WorkflowEditorFormat = "loading" | "legacy" | "general" | "unsupported";

export function resolveWorkflowEditorFormat(input: {
  hasSkillId: boolean;
  requestedFormat?: string | null;
  storedFormat?: string | null;
}): WorkflowEditorFormat {
  if (!input.hasSkillId || input.requestedFormat === "general_workflow_v1") return "general";
  if (input.storedFormat === undefined || input.storedFormat === null) return "loading";
  if (input.storedFormat === "general_workflow_v1") return "general";
  if (input.storedFormat === "workflow_v1" || input.storedFormat === "") return "legacy";
  return "unsupported";
}
