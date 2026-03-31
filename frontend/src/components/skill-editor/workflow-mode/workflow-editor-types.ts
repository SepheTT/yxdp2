import type { WorkflowReferenceConsumer } from "./workflow-reference-analysis";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

export type WorkflowInsertTarget = "main" | "yes" | "no";

export type CatalogVisibilityFilter = "all" | "user" | "system";

export type CatalogUsageFilter = "all" | "used" | "unused";

export type PendingDestructiveAction =
  | {
    kind: "delete-main-step";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "delete-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "delete-condition";
    yesCount: number;
    noCount: number;
  }
  | {
    kind: "reset-main-step";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "reset-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
  }
  | {
    kind: "clear-branch";
    branch: "yes" | "no";
    stepCount: number;
  }
  | {
    kind: "move-main-step";
    stepIndex: number;
    direction: -1 | 1;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-main-step-to-branch";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step";
    branch: "yes" | "no";
    stepIndex: number;
    direction: -1 | 1;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step-to-main";
    branch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "move-branch-step-to-branch";
    fromBranch: "yes" | "no";
    stepIndex: number;
    label: string;
    impactedConsumers?: WorkflowReferenceConsumer[];
    advancedReferenceCount?: number;
  }
  | {
    kind: "revert-draft";
    versionLabel: string;
  };

export type WorkflowTemplateReferenceOption = {
  token: string;
  label: string;
  description: string;
};

export type DraggedCatalogSkill = {
  skillId: string;
  skillName: string;
};

export type WorkflowStepFeedback = {
  errors: string[];
  warnings: string[];
};

export type SelectedCanvasTarget =
  | { kind: "start" }
  | { kind: "end" }
  | { kind: "condition"; condition: WorkflowConditionDraft }
  | { kind: "main-step"; index: number; step: WorkflowStepDraft }
  | { kind: "branch-step"; branch: "yes" | "no"; index: number; step: WorkflowStepDraft };

export type InspectableCanvasNode = {
  id: string;
  label: string;
  issueCount: number;
  warningCount: number;
};

export type NodeJumpTarget = {
  id: string;
  label: string;
};

export type SelectedCanvasContext = {
  previous: NodeJumpTarget[];
  next: NodeJumpTarget[];
};
