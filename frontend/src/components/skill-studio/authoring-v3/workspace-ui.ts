import type { ComponentType, ReactElement } from "react";
import type {
  AbilityAuthoringFormInput, AuthoringFormDraft, AuthoringWorkspace, SavedVersionPreviewDetail,
  WorkspaceMaterial, WorkspaceResultUnit, WorkspaceTarget, WorkspaceUpdate,
} from "@/lib/api";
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
  markable?: (unit: WorkspaceResultUnit) => boolean;
  requireResultUnits?: boolean;
  revisionAction?: string;
  cancelRevisionAction?: string;
  configOwnsMaterial?: boolean;
  configOwnsSwap?: boolean;
  legacyTransfer?: {
    hint: string;
    button: string;
    form: (draft: AuthoringFormDraft, material?: WorkspaceMaterial | null) => Promise<{
      form: AbilityAuthoringFormInput; notice?: string;
    }>;
  };
  Picker: ComponentType<MaterialPickerProps>;
  Configuration: ComponentType<WorkspaceConfigurationProps>;
  renderResult: (preview: SavedVersionPreviewDetail, options?: { onReviseCurrent?: () => void }) => ReactElement | null;
  Comparison: ComponentType<WorkspaceComparisonProps>;
};
