import { checkingWorkspaceUi } from "./checking-workspace-ui";
import { writingWorkspaceUi } from "./writing-workspace-ui";
import type { WorkspaceUi } from "./workspace-ui";

const adapters: Record<string, WorkspaceUi> = {
  "record-writing": writingWorkspaceUi,
  "record-checking": checkingWorkspaceUi,
};

export function workspaceUi(key?: string | null) {
  return key ? adapters[key] : undefined;
}
