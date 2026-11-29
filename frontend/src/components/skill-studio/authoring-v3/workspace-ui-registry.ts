import { checkingWorkspaceUi } from "./checking-workspace-ui";
import { WRITING_WORKSPACE_KEY, writingWorkspaceUi } from "./writing-workspace-ui";
import { tableWorkspaceUi } from "./table-workspace-ui";
import { documentWorkspaceUi } from "./document-workspace-ui";
import { workflowWorkspaceUi } from "./workflow-workspace-ui";
import type { WorkspaceUi } from "./workspace-ui";

const adapters: Record<string, WorkspaceUi> = {
  [WRITING_WORKSPACE_KEY]: writingWorkspaceUi,
  "record-checking": checkingWorkspaceUi,
  "table-checking": tableWorkspaceUi,
  "document-file": documentWorkspaceUi,
  "fixed-workflow": workflowWorkspaceUi,
};

export function workspaceUiKeys() {
  return Object.keys(adapters);
}

export function workspaceUi(key?: string | null) {
  return key ? adapters[key] : undefined;
}

export function needsInputSampleConfirmation(name: string) {
  return Object.values(adapters).some(adapter => adapter.isInputSample?.(name));
}
