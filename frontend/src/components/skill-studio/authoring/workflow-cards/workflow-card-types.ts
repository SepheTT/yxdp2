/** Authoring DTO only. Host-generated graph/map/hash are response fields. */
export type CardValueRef =
  | { scope: 'start'; output_key: string; path: Array<string | number> }
  | { scope: 'step'; step_id: string; output_key: string; path: Array<string | number> }
  | { scope: 'iteration'; output_key: 'item' | 'index'; path: Array<string | number> }
  | { scope: 'collect'; output_key: 'values'; path: Array<string | number> };
export type WorkflowCard = {
  step_id: string;
  description: string;
  skill_ref: { skill_id: string; skill_version_id: string } | null;
  handling: 'each' | 'all' | null;
  items_source: CardValueRef | null;
  inputs: Record<string, { source: CardValueRef; encoding: 'native' | 'json_text'; transform?: 'read_file_text' | null }>;
  handoff_text: string;
  handoff: Array<{ key: string; label: string; source: CardValueRef }>;
  collect_sources: Array<{ key: string; source: CardValueRef }>;
};
export type WorkflowCards = {
  schema_version: 'workflow_cards/v1';
  form_revision: number;
  start_fields: Array<{ key: string; label: string; type: string; required: boolean; options?: string[] }>;
  steps: WorkflowCard[];
  output_fields: Array<{ key: string; label: string; source: CardValueRef; primary: boolean; nullable: boolean }>;
};
export type WorkflowCardIssue = {
  code: string; step_id?: string | null; field?: string | null;
  source: 'platform'; params: Record<string, unknown>;
};
export type WorkflowCardsPreparation = {
  revision: number | null;
  issues: WorkflowCardIssue[];
  warnings: WorkflowCardIssue[];
  step_node_map: Record<string, { container: string; skill: string; merge: string | null; extracts: string[] }>;
  projection?: import('@/components/skill-editor/workflow-mode/v2/workflow-v2-definition').WorkflowV2Definition;
  compiler_version?: 1;
  execution_definition_hash?: string;
};
