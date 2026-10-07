/**
 * Icon + tone per node type.
 *
 * Purely presentational, and deliberately reusing the existing lucide set and
 * the existing token palette — no bespoke SVG, no gradients, no emoji. Labels
 * and descriptions always come from the backend catalog, never from here.
 */

import {
  BookOpen,
  Boxes,
  FileOutput,
  FileText,
  ScanSearch,
  GitBranch,
  GitMerge,
  Globe,
  ListFilter,
  PlayCircle,
  Puzzle,
  Repeat,
  Sparkles,
  Type,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";

import type { WorkflowV2NodeType } from "./workflow-v2-definition";

export const NODE_VISUALS: Record<WorkflowV2NodeType, { icon: LucideIcon; tone: string }> = {
  start_input: { icon: PlayCircle, tone: "border-success-border bg-success-bg text-success-fg" },
  document_extract: { icon: FileText, tone: "border-border-faint bg-secondary text-foreground" },
  grounded_structure_extract: { icon: ScanSearch, tone: "border-primary/30 bg-primary/5 text-primary" },
  knowledge_retrieval: { icon: BookOpen, tone: "border-success-border bg-success-bg text-success-fg" },
  llm: { icon: Sparkles, tone: "border-primary/30 bg-primary/5 text-primary" },
  template_transform: { icon: Type, tone: "border-border-faint bg-secondary text-foreground" },
  list_operator: { icon: ListFilter, tone: "border-border-faint bg-secondary text-foreground" },
  skill: { icon: Puzzle, tone: "border-primary/30 bg-primary/5 text-primary" },
  condition: { icon: GitBranch, tone: "border-warning-border bg-warning-bg text-warning-fg" },
  merge: { icon: GitMerge, tone: "border-warning-border bg-warning-bg text-warning-fg" },
  iteration: { icon: Repeat, tone: "border-warning-border bg-warning-bg text-warning-fg" },
  external_action: { icon: Globe, tone: "border-primary/30 bg-primary/5 text-primary" },
  document_prepare: { icon: FileText, tone: "border-border-faint bg-secondary text-foreground" },
  document_merge: { icon: ScanSearch, tone: "border-success-border bg-success-bg text-success-fg" },
  table_prepare: { icon: FileText, tone: "border-border-faint bg-secondary text-foreground" },
  table_review_result: { icon: ScanSearch, tone: "border-success-border bg-success-bg text-success-fg" },
  output: { icon: FileOutput, tone: "border-warning-border bg-warning-bg text-warning-fg" },
};

export const FALLBACK_VISUAL = { icon: Boxes, tone: "border-border-faint bg-secondary text-foreground" };

export function nodeVisual(type: string): { icon: LucideIcon; tone: string } {
  return NODE_VISUALS[type as WorkflowV2NodeType] ?? FALLBACK_VISUAL;
}

export const RUN_STATUS_TONE: Record<string, string> = {
  waiting: "border-border-faint bg-secondary text-muted-foreground",
  running: "border-primary/40 bg-primary/5 text-primary",
  success: "border-success-border bg-success-bg text-success-fg",
  failed: "border-destructive/40 bg-destructive/5 text-destructive",
  not_executed: "border-border-faint bg-secondary text-muted-foreground",
};
