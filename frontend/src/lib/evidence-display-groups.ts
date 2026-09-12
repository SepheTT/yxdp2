import type { ControlledExcerptPublication } from "./document-grounded-chat";
import type { EvidenceRecognition } from "./evidence-recognition";

type Excerpt = ControlledExcerptPublication["excerpts"][number];
export type EvidenceDisplayGroup = {
  key: string;
  document: ControlledExcerptPublication["document"];
  table: boolean;
  rows: Array<{ excerpt: Excerpt; sourceRefs: string[]; recognition?: EvidenceRecognition }>;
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
export function groupEvidenceForDisplay(publication: ControlledExcerptPublication): EvidenceDisplayGroup[] {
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
      excerpt.page_no, table ? null : excerpt.locator, excerpt.content_hash, excerpt.text, structure, recognition]);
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
