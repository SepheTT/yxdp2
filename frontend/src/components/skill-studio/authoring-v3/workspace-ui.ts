import type { ComponentType, ReactElement, ReactNode } from "react";
import type {
  AuthoringFormDraft, AuthoringWorkspace, SavedVersionPreviewDetail,
  WorkspaceMaterial, WorkspaceResultUnit, WorkspaceTarget, WorkspaceUpdate,
} from "@/lib/api";
import type { ReportEditorOptions } from "./report-blueprint-ui";
import type { WorkspaceComparisonProps } from "./WorkspaceComparison";

export type MaterialChoice = { id: string; revision: string; label: string };
export type MaterialPickerProps = {
  open: boolean;
  onClose: () => void;
  onSelect: (choice: MaterialChoice) => void;
  draft?: AuthoringFormDraft;
  slot?: "primary" | "secondary" | null;
  action?: WorkspaceConfigurationProps["action"];
};

export type WorkspaceConfigurationProps = {
  draft: AuthoringFormDraft;
  shape: WorkspaceUpdate["shape"];
  setShape: (shape: WorkspaceUpdate["shape"]) => void;
  material: WorkspaceMaterial | null | undefined;
  onMaterial: (choice: MaterialChoice) => void;
  disabled: boolean;
  locked: boolean;
  renderReport?: (options?: ReportEditorOptions) => ReactNode;
  action: <T = unknown>(name: string, payload?: Record<string, unknown>, base?: WorkspaceTarget) => Promise<T | null>;
};

export type WorkspaceUi = {
  materialName: string;
  noResult: string;
  markPlaceholder: string;
  isInputSample?: (name: string) => boolean;
  step: (workspace: AuthoringWorkspace) => "request" | "materials" | "result";
  editableShape: (workspace?: AuthoringWorkspace) => WorkspaceUpdate["shape"];
  savedShape: (shape: WorkspaceUpdate["shape"]) => WorkspaceUpdate["shape"];
  ready: (workspace: AuthoringWorkspace, shape: WorkspaceUpdate["shape"]) => boolean;
  revision: (workspace: AuthoringWorkspace) => WorkspaceTarget | undefined;
  shouldCopyToNew?: (workspace: AuthoringWorkspace) => boolean;
  markable?: (unit: WorkspaceResultUnit) => boolean;
  requireResultUnits?: boolean;
  revisionAction?: string;
  showRevisionImpact?: boolean;
  showRevisionReferences?: boolean;
  retryMarked?: boolean;
  cancelRevisionAction?: string;
  configOwnsMaterial?: boolean;
  configOwnsSwap?: boolean;
  Picker: ComponentType<MaterialPickerProps>;
  Configuration: ComponentType<WorkspaceConfigurationProps>;
  renderResult: (preview: SavedVersionPreviewDetail, options?: { onReviseCurrent?: () => void;
    action?: WorkspaceConfigurationProps["action"]; current?: WorkspaceTarget | null;
    adapterView?: AuthoringWorkspace["adapter_view"] }) => ReactElement | null;
  Comparison: ComponentType<WorkspaceComparisonProps>;
  // Revision controls that do not depend on reading the current trial (for example replacing a step).
  RevisionExtras?: ComponentType<WorkspaceRevisionExtrasProps>;
};

export type WorkspaceRevisionExtrasProps = {
  workspace: AuthoringWorkspace;
  current: WorkspaceTarget;
  action: WorkspaceConfigurationProps["action"];
  disabled: boolean;
  impactMessage?: string;
  onRevise: () => void;
};
