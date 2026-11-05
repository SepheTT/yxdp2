/**
 * The run page's view of a published `general_workflow_v2` version.
 *
 * Everything here reads the host's run-config projection — which itself comes
 * from the stored compiled definition — so the browser never decides what kind
 * of capability it is looking at or which inputs a flow takes. A run-config
 * without the host's format is treated as "not a flow", never guessed at from
 * the URL or the skill name.
 */

import type { SkillRunConfigV2 } from "@/lib/api";
import type { MaterialFile } from './skill-run-launch';
import type { BatchResource } from './batch-check-types';
export type WorkflowV2Resources = Record<string, BatchResource | BatchResource[] | null>;

export const WORKFLOW_V2_FORMAT = "general_workflow_v2";

/** The field types a flow's start step may declare. */
export type WorkflowV2FieldType = "text" | "number" | "boolean" | "enum" | "file" | "list<file>" | "encounter" | "list<encounter>";

export type WorkflowV2RunField = {
  key: string;
  label: string;
  type: WorkflowV2FieldType;
  required: boolean;
  description?: string;
  options: string[];
};

const FIELD_TYPES: WorkflowV2FieldType[] = ["text", "number", "boolean", "enum", "file", "list<file>", "encounter", "list<encounter>"];

export function isWorkflowV2RunConfig(config: Pick<SkillRunConfigV2, "workflow_format"> | null | undefined): boolean {
  return String(config?.workflow_format ?? "") === WORKFLOW_V2_FORMAT;
}

/** The start step's fields, exactly as the host projected them. */
export function workflowV2RunFields(config: SkillRunConfigV2 | null | undefined): WorkflowV2RunField[] {
  if (!isWorkflowV2RunConfig(config)) return [];
  const raw = Array.isArray(config?.input_schema?.fields) ? config?.input_schema?.fields ?? [] : [];
  const fields: WorkflowV2RunField[] = [];
  for (const item of raw) {
    // Shared decision fields belong to each pinned child, not the workflow graph.
    if (item.decision_input) continue;
    const key = String((item as Record<string, unknown>).key ?? "").trim();
    const type = String((item as Record<string, unknown>).type ?? "") as WorkflowV2FieldType;
    if (!key || !FIELD_TYPES.includes(type)) continue;
    const description = String((item as Record<string, unknown>).description ?? "").trim();
    const options = (item as Record<string, unknown>).options;
    fields.push({
      key,
      label: String((item as Record<string, unknown>).label ?? key),
      type,
      required: Boolean((item as Record<string, unknown>).required),
      ...(description ? { description } : {}),
      options: Array.isArray(options) ? options.map((option) => String(option)) : [],
    });
  }
  return fields;
}

export function isWorkflowV2FileField(field: WorkflowV2RunField): boolean {
  return field.type === "file" || field.type === "list<file>";
}

/** Fields the run form renders as ordinary inputs. */
export function workflowV2ValueFields(fields: WorkflowV2RunField[]): WorkflowV2RunField[] {
  return fields.filter((field) => !isWorkflowV2FileField(field));
}

/**
 * Fields that need a file.
 *
 * Each one gets its own picker rather than a single shared 附加文件 box: a flow
 * that takes two different documents has to be able to say which is which, and
 * a flow that takes none must not show an upload control at all.
 */
export function workflowV2FileFields(fields: WorkflowV2RunField[]): WorkflowV2RunField[] {
  return fields.filter(isWorkflowV2FileField);
}

export type WorkflowV2FormValues = Record<string, string>;
export type WorkflowV2FileSelection = Record<string, Array<File | MaterialFile>>;

export function workflowV2DefaultValues(fields: WorkflowV2RunField[]): WorkflowV2FormValues {
  const values: WorkflowV2FormValues = {};
  for (const field of workflowV2ValueFields(fields)) {
    values[field.key] = field.type === "boolean" ? "false" : "";
  }
  return values;
}

/** Required fields the user has not answered yet, in form order. */
export function workflowV2MissingFields(
  fields: WorkflowV2RunField[],
  values: WorkflowV2FormValues,
  files: WorkflowV2FileSelection,
  resources: WorkflowV2Resources = {},
): WorkflowV2RunField[] {
  return fields.filter((field) => {
    if (!field.required) return false;
    if (isWorkflowV2FileField(field)) return (files[field.key] ?? []).length === 0;
    if (field.type === 'encounter') return !resources[field.key] || Array.isArray(resources[field.key]);
    if (field.type === 'list<encounter>') return !Array.isArray(resources[field.key]) || (resources[field.key] as BatchResource[]).length === 0;
    // A yes/no field always has an answer, including 否.
    if (field.type === "boolean") return false;
    return !String(values[field.key] ?? "").trim();
  });
}

/** A number field whose text is not a number, in form order. */
export function workflowV2InvalidNumberFields(
  fields: WorkflowV2RunField[],
  values: WorkflowV2FormValues,
): WorkflowV2RunField[] {
  return fields.filter((field) => {
    if (field.type !== "number") return false;
    const text = String(values[field.key] ?? "").trim();
    return Boolean(text) && !Number.isFinite(Number(text));
  });
}

/**
 * The files to upload for this run, flattened in field order.
 *
 * The uploaded ids come back in the same order, which is what lets each file
 * field be handed exactly its own ids — no ordering guess, no shared pool.
 */
export function workflowV2UploadPlan(
  fields: WorkflowV2RunField[], files: WorkflowV2FileSelection,
): { files: File[]; counts: Array<{ key: string; type: WorkflowV2FieldType; count: number }> } {
  const flat: File[] = [];
  const counts: Array<{ key: string; type: WorkflowV2FieldType; count: number }> = [];
  for (const field of workflowV2FileFields(fields)) {
    const selected = files[field.key] ?? [];
    if (field.type === 'file' && selected.length > 1) throw new Error(`${field.label}只能放一个文件`);
    for (const file of selected) {
      const local = 'status' in file ? file.fileId ? undefined : file.localFile : file;
      if (local) flat.push(local);
    }
    counts.push({ key: field.key, type: field.type, count: selected.length });
  }
  return { files: flat, counts };
}

/**
 * The structured input this run submits.
 *
 * Values stay as the user typed them; the host coerces them against the types
 * the start step declared, because that graph — not this page — is what the
 * flow actually runs against.
 */
export function workflowV2RunInput(
  fields: WorkflowV2RunField[],
  values: WorkflowV2FormValues,
  files: WorkflowV2FileSelection,
  uploadedFileIds: string[],
  resources: WorkflowV2Resources = {},
): Record<string, unknown> {
  const input: Record<string, unknown> = {};
  for (const field of workflowV2ValueFields(fields)) {
    if (field.type === 'encounter' || field.type === 'list<encounter>') {
      if (resources[field.key]) input[field.key] = resources[field.key];
      continue;
    }
    const text = String(values[field.key] ?? "").trim();
    if (field.type === "boolean") {
      input[field.key] = text === "true" ? "true" : "false";
      continue;
    }
    if (text) input[field.key] = text;
  }
  // Each file field is handed exactly the ids its own files were uploaded as.
  let cursor = 0;
  for (const entry of workflowV2UploadPlan(fields, files).counts) {
    const ids = (files[entry.key] || []).map(file => 'status' in file && file.fileId ? file.fileId : uploadedFileIds[cursor++]).filter(Boolean);
    if (ids.length === 0) continue;
    input[entry.key] = entry.type === "file" ? ids[0] : ids;
  }
  return input;
}
