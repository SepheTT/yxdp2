import type { ControlledExcerptPublication } from "./document-grounded-chat";
import type { EvidenceRecognition } from "./evidence-recognition";

type Excerpt = ControlledExcerptPublication["excerpts"][number];
export type EvidenceDisplayGroup = {
  key: string;
  document: ControlledExcerptPublication["document"];
  table: boolean;
  label?: string;
  organized?: boolean;
  unresolved?: boolean;
  rows: Array<{ excerpt: Excerpt; sourceRefs: string[]; recognition?: EvidenceRecognition; relation?: string }>;
};

// Compare structured identities, not property insertion order or normalized text.
function exactKey(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(exactKey).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.entries(value).sort(([a], [b]) => a.localeCompare(b))
      .map(([key, item]) => `${JSON.stringify(key)}:${exactKey(item)}`).join(",")}}`;
  }
  return JSON.stringify(value) ?? "undefined";
}

/** A display-only projection. Never modifies publications or discards source refs. */
function legacyGroups(publication: ControlledExcerptPublication): EvidenceDisplayGroup[] {
  const groups = new Map<string, EvidenceDisplayGroup>();
  const rowKeys = new Map<string, Map<string, EvidenceDisplayGroup["rows"][number]>>();
  publication.excerpts.forEach((excerpt, index) => {
    const recognition = publication.evidence_status_by_source_ref?.[excerpt.source_ref];
    const document = excerpt.document || publication.document;
    const identity = document && [document.document_id, document.source_file_id,
      document.source_file_sha256, document.parse_run_id, document.projection_id, document.document_ir_hash];
    const exactDocument = identity?.every((value) => typeof value === "string" && value.length > 0);
    const structure = excerpt.structural_ref;
    const table = excerpt.source_type === "table_row" && structure?.unit_kind === "table_row"
      && structure.structure_hydration_status === "exact" && !!structure.table_id
      && !!structure.row_id && !!structure.paired_structure_hash;
    const unit = table ? structure!.table_id
      : excerpt.source_type === "paragraph" ? excerpt.source_unit_id : null;
    const key = exactDocument && unit
      ? exactKey([identity, table ? "table" : "paragraph", unit, table ? structure!.paired_structure_hash : null])
      : `unmerged:${index}`;
    if (!groups.has(key)) {
      groups.set(key, { key, document, table: !!table, rows: [] });
      rowKeys.set(key, new Map());
    }
    const group = groups.get(key)!;
    const rowKey = exactKey([table ? structure!.row_id : excerpt.source_unit_id,
      excerpt.page_no, table ? null : excerpt.locator, excerpt.content_hash, excerpt.text,
      excerpt.context_completeness, structure, recognition]);
    const previous = rowKeys.get(key)!.get(rowKey);
    if (previous) {
      if (!previous.sourceRefs.includes(excerpt.source_ref)) previous.sourceRefs.push(excerpt.source_ref);
    } else {
      const row = { excerpt, sourceRefs: [excerpt.source_ref], recognition };
      group.rows.push(row);
      rowKeys.get(key)!.set(rowKey, row);
    }
  });
  return [...groups.values()];
}

type DisplayItem = { source_ref: string; content_hash: string; relation: string; position: number[] | null;
  range?: number[] | null; fragment?: Record<string, unknown> | null };
type DisplayGroup = { key: string; label: string; document: unknown; kind: string; items: DisplayItem[] };
const relations = new Set(["first", "paragraph", "continuous", "continuation", "gap", "duplicate"]);
function record(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}
function identity(document: unknown): string {
  if (!record(document)) return "";
  const values = [document.document_id, document.source_file_id, document.source_file_sha256,
    document.parse_run_id, document.projection_id, document.document_ir_hash];
  return values.every((x) => typeof x === "string" && x.length > 0) ? exactKey(values) : "";
}

/** Reject malformed sidecars wholesale, then reuse the existing safe evidence view.
 * The sidecar contains no text and is usable only with its owning persisted message.
 */
export function groupEvidenceForDisplay(
  publication: ControlledExcerptPublication, sidecars?: unknown, messageId?: string,
): EvidenceDisplayGroup[] {
  const fallback = () => legacyGroups(publication);
  if (!Array.isArray(sidecars) || !messageId) return fallback();
  const matches = sidecars.filter((x) => record(x) && x.publication_hash === publication.publication_hash);
  if (matches.length !== 1) return fallback();
  const display = matches[0];
  if (display.schema_version !== "chat-evidence-display/v1" || display.message_id !== messageId
    || !Array.isArray(display.groups) || !display.groups.length) return fallback();
  const excerpts = new Map(publication.excerpts.map((x) => [x.source_ref, x]));
  if (excerpts.size !== publication.excerpts.length) return fallback();
  const seen = new Set<string>();
  const groupKeys = new Set<string>();
  for (const group of display.groups) {
    if (!record(group) || typeof group.key !== "string" || groupKeys.has(group.key)
      || typeof group.label !== "string" || !/^(小节 \d+(?:\.\d+)*|相关原文(?:（组织关系未确认）)?)$/.test(group.label)
      || !["section", "table", "unit", "fallback"].includes(String(group.kind))
      || !Array.isArray(group.items) || !group.items.length || !identity(group.document)) return fallback();
    groupKeys.add(group.key);
    let previous: DisplayItem | null = null;
    let tableIdentity = "";
    for (const raw of group.items) {
      if (!record(raw) || typeof raw.source_ref !== "string" || seen.has(raw.source_ref)
        || !relations.has(String(raw.relation))) return fallback();
      const item = raw as DisplayItem;
      const excerpt = excerpts.get(item.source_ref);
      if (!excerpt || item.content_hash !== excerpt.content_hash
        || identity(excerpt.document || publication.document) !== identity(group.document)
        || (!previous && item.relation !== "first") || (previous && item.relation === "first")) return fallback();
      if (group.kind !== "fallback" && (!Array.isArray(item.position) || item.position.length !== 4
        || item.position.some((x) => !Number.isInteger(x) || x < 0) || item.position[0] !== excerpt.page_no)) return fallback();
      if (previous?.position && item.position) {
        const firstDifference = item.position.findIndex((x, i) => x !== previous!.position![i]);
        if (firstDifference >= 0 && item.position[firstDifference] < previous.position[firstDifference]) return fallback();
      }
      if (group.kind === "table") {
        const structure = excerpt.structural_ref;
        if (excerpt.source_type !== "table_row" || structure?.structure_hydration_status !== "exact"
          || !structure.table_id || !structure.paired_structure_hash) return fallback();
        const key = exactKey([structure.table_id, structure.paired_structure_hash]);
        if (tableIdentity && tableIdentity !== key) return fallback();
        tableIdentity = key;
      } else if (group.kind !== "fallback" && ![undefined, "paragraph", "heading"].includes(excerpt.source_type)
        && !(group.kind === "unit" && excerpt.source_type === "figure_text")) return fallback();
      if (previous && item.relation === "continuous"
        && (excerpts.get(previous.source_ref)!.source_unit_id !== excerpt.source_unit_id
          || !previous.range || !item.range || previous.range[1] !== item.range[0]
          || item.range[1] <= item.range[0])) return fallback();
      if (previous && item.relation === "continuation"
        && (!record(previous.fragment) || !record(item.fragment) || !item.fragment.source_item_id
          || item.fragment.source_item_id !== previous.fragment.source_item_id
          || item.fragment.source_item_parser_text_hash !== previous.fragment.source_item_parser_text_hash
          || !item.fragment.source_item_parser_text_hash
          || item.fragment.fragment_count !== previous.fragment.fragment_count
          || !Number.isInteger(item.fragment.fragment_index)
          || item.fragment.fragment_index !== Number(previous.fragment.fragment_index) + 1)) return fallback();
      seen.add(item.source_ref);
      previous = item;
    }
  }
  if (seen.size !== excerpts.size) return fallback();
  const output: EvidenceDisplayGroup[] = [];
  const fallbackRefs = new Set<string>();
  // Unresolvable pieces retain the previous exact table/window grouping rules.
  for (const group of display.groups as DisplayGroup[]) {
    if (group.kind === "fallback") group.items.forEach((item) => fallbackRefs.add(item.source_ref));
  }
  const oldFallback = legacyGroups({ ...publication, excerpts: publication.excerpts.filter((x) => fallbackRefs.has(x.source_ref)) });
  const emittedFallback = new Set<string>();
  for (const group of display.groups as DisplayGroup[]) {
    if (group.kind === "fallback") {
      for (const old of oldFallback) {
        if (!emittedFallback.has(old.key) && old.rows.some((row) => row.sourceRefs.includes(group.items[0].source_ref))) {
          emittedFallback.add(old.key);
          output.push({ ...old, key: `fallback:${old.key}`, unresolved: true });
        }
      }
      continue;
    }
    const rows: EvidenceDisplayGroup["rows"] = [];
    for (const item of group.items) {
      const excerpt = excerpts.get(item.source_ref)!;
      const recognition = publication.evidence_status_by_source_ref?.[excerpt.source_ref];
      const prior = rows[rows.length - 1];
      const equivalent = (x: Excerpt) => exactKey([x.source_unit_id, x.page_no, group.kind === "table" ? null : x.locator, x.text,
        x.content_hash, x.context_completeness, x.structural_ref]);
      if (prior && (item.relation === "duplicate" || group.kind === "table") && equivalent(prior.excerpt) === equivalent(excerpt)
        && exactKey(prior.recognition) === exactKey(recognition)) prior.sourceRefs.push(item.source_ref);
      else rows.push({ excerpt, recognition, sourceRefs: [item.source_ref], relation: item.relation });
    }
    output.push({ key: group.key, document: rows[0].excerpt.document || publication.document,
      table: group.kind === "table", label: group.label, organized: true, rows });
  }
  return output;
}
