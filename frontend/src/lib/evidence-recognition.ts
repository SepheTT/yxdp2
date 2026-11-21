type TableRecognition = {
  schema_version: "document-evidence-recognition/v1";
  origin: "program_recognized";
  human_review: "unknown";
  scope: { document_id: string; parse_run_id: string; projection_id: string; table_id: string; row_id: string; cell_ids: string[] };
  structure_status: string;
  matrix_status: string;
  issue_codes: string[];
  empty_cell_ids: string[];
  review_receipts: never[];
};
type BlockRecognition = {
  schema_version: "document-evidence-recognition/v2";
  origin: "program_recognized"; human_review: "unknown";
  scope: { document_id: string; parse_run_id: string; projection_id: string; chunk_id: string; content_hash: string };
  issue_codes: string[]; review_receipts: never[];
};
type FigureTextRecognition = {
  schema_version: "document-figure-text-recognition/v1";
  origin: "program_recognized"; human_review: "unreviewed"; text_layer_verified: false;
  notice: string; text_only: true;
  scope: { document_id: string; parse_run_id: string; projection_id: string; chunk_id: string; content_hash: string;
    figure_id: string; node_id: string; node_text_hash: string };
  issue_codes: string[]; review_receipts: never[];
};
type DisplayRecognition = {
  human_review?: never;
  schema_version: "document-evidence-display/v1";
  kind: "body" | "table" | "figure_text";
  notice: string;
  issue_codes: string[];
  matrix_status?: string;
  structure_status?: string;
  empty_cell_ids?: string[];
};
export type EvidenceRecognition =
  TableRecognition | BlockRecognition | FigureTextRecognition | DisplayRecognition;
// Host-owned text; must equal backend document_evidence_status_service.FIGURE_TEXT_NOTICE.
export const FIGURE_TEXT_NOTICE = "图中文字：程序识别、未人工核对；不包含图中连线或路径。";

export const recognitionVersions: Record<string, [string, string, string]> = {
  "document-source-excerpt-publication/v10": ["document-source-excerpt-publication/v6", "document-source-excerpt-literal-markdown/v6", "document-source-excerpt-literal-markdown/v10"],
  "document-source-excerpt-publication/v11": ["document-source-excerpt-publication/v7", "document-source-excerpt-literal-markdown/v7", "document-source-excerpt-literal-markdown/v11"],
  "document-source-limited-explanation-publication/v12": ["document-source-limited-explanation-publication/v8", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v7"],
  "document-source-limited-explanation-publication/v13": ["document-source-limited-explanation-publication/v9", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v7"],
  "document-source-excerpt-publication/v8": ["document-source-excerpt-publication/v6", "document-source-excerpt-literal-markdown/v6", "document-source-excerpt-literal-markdown/v8"],
  "document-source-excerpt-publication/v9": ["document-source-excerpt-publication/v7", "document-source-excerpt-literal-markdown/v7", "document-source-excerpt-literal-markdown/v9"],
  "document-source-limited-explanation-publication/v10": ["document-source-limited-explanation-publication/v8", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v6"],
  "document-source-limited-explanation-publication/v11": ["document-source-limited-explanation-publication/v9", "document-source-limited-explanation-plain/v5", "document-source-limited-explanation-plain/v6"],
};
const neutralVersions: Record<string, [string, string, string]> = {
  "document-source-excerpt-publication/v12": [
    "document-source-excerpt-publication/v6",
    "document-source-excerpt-literal-markdown/v6",
    "document-source-excerpt-literal-markdown/v12",
  ],
  "document-source-excerpt-publication/v13": [
    "document-source-excerpt-publication/v7",
    "document-source-excerpt-literal-markdown/v7",
    "document-source-excerpt-literal-markdown/v13",
  ],
  "document-source-limited-explanation-publication/v14": [
    "document-source-limited-explanation-publication/v8",
    "document-source-limited-explanation-plain/v5",
    "document-source-limited-explanation-plain/v8",
  ],
  "document-source-limited-explanation-publication/v15": [
    "document-source-limited-explanation-publication/v9",
    "document-source-limited-explanation-plain/v5",
    "document-source-limited-explanation-plain/v8",
  ],
};
Object.assign(recognitionVersions, neutralVersions);
const NEUTRAL_NOTICE = "内容据原件整理，使用时请对照原文。";
const NEUTRAL_FIGURE_NOTICE = "图中文字，请对照原图；不包含图中连线或路径。";
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const strings = (v: unknown): v is string[] => Array.isArray(v) && v.every(x => typeof x === "string" && x.length > 0);

// UI shape guard, not a substitute for the Host hash and source validation.
export function recognitionCore(value: Record<string, unknown>): Record<string, unknown> | null {
  const versions = recognitionVersions[String(value.schema_version)];
  if (!versions) return "evidence_status_by_source_ref" in value ? null : value;
  const statuses = value.evidence_status_by_source_ref;
  if (value.template_version !== versions[2] || !record(statuses) || !Array.isArray(value.excerpts)) return null;
  if (String(value.schema_version) in neutralVersions) {
    const refs = value.excerpts.filter(record).map((u) => String(u.source_ref));
    if (!Object.keys(statuses).length || Object.keys(statuses).some((ref) => !refs.includes(ref)))
      return null;
    for (const unit of value.excerpts.filter(record)) {
      const status = statuses[String(unit.source_ref)];
      if (!record(status)) continue;
      const kind =
        unit.source_type === "figure_text"
          ? "figure_text"
          : unit.source_type === "table_row"
            ? "table"
            : "body";
      if (status.kind !== kind) return null;
    }
    for (const status of Object.values(statuses)) {
      if (
        !record(status) ||
        status.schema_version !== "document-evidence-display/v1" ||
        !["body", "table", "figure_text"].includes(String(status.kind)) ||
        !strings(status.issue_codes) ||
        status.notice !==
          (status.kind === "figure_text" ? NEUTRAL_FIGURE_NOTICE : NEUTRAL_NOTICE) ||
        Object.keys(status).some(
          (k) =>
            ![
              "schema_version",
              "kind",
              "notice",
              "issue_codes",
              "structure_status",
              "matrix_status",
              "empty_cell_ids",
              "empty_cell_count",
              "text_only",
            ].includes(k),
        )
      )
        return null;
    }
    if (
      typeof value.body_markdown !== "string" ||
      !value.body_markdown.endsWith(
        recognitionNote(
          statuses as Record<string, EvidenceRecognition>,
          value.excerpts as Array<{ source_ref: string }>,
        ),
      )
    )
      return null;
    return { ...value, schema_version: versions[0], template_version: versions[1] };
  }
  const bodyVersion = ["document-source-excerpt-publication/v10", "document-source-excerpt-publication/v11", "document-source-limited-explanation-publication/v12", "document-source-limited-explanation-publication/v13"].includes(String(value.schema_version));
  const tables = value.excerpts.filter(u => record(u) && (u.source_type === "table_row" || (bodyVersion && String(u.source_ref) in statuses)));
  if (!tables.length || Object.keys(statuses).length !== tables.length) return null;
  for (const unit of tables) {
    const status = statuses[String(unit.source_ref)];
    const doc = unit.document || value.document;
    const structural = unit.structural_ref;
    if (bodyVersion && record(status) && status.schema_version === "document-figure-text-recognition/v1") {
      if (unit.source_type !== "figure_text" || !record(status.scope) || !record(doc) || !record(structural)
        || status.origin !== "program_recognized" || status.human_review !== "unreviewed"
        || status.text_layer_verified !== false || status.text_only !== true || status.notice !== FIGURE_TEXT_NOTICE
        || !strings(status.issue_codes) || !Array.isArray(status.review_receipts) || status.review_receipts.length
        || ["document_id", "parse_run_id", "projection_id"].some(k => (status.scope as Record<string, unknown>)[k] !== doc[k])
        || ["figure_id", "node_id"].some(k => !structural[k] || (status.scope as Record<string, unknown>)[k] !== structural[k])
        || status.scope.chunk_id !== unit.chunk_id || status.scope.content_hash !== unit.content_hash) return null;
      continue;
    }
    if (bodyVersion && record(status) && status.schema_version === "document-evidence-recognition/v2") {
      if (unit.source_type === "table_row" || !record(status.scope) || !record(doc) || status.origin !== "program_recognized" || status.human_review !== "unknown"
        || !strings(status.issue_codes) || !Array.isArray(status.review_receipts) || status.review_receipts.length
        || ["document_id", "parse_run_id", "projection_id"].some(k => (status.scope as Record<string, unknown>)[k] !== doc[k])
        || status.scope.chunk_id !== unit.chunk_id || status.scope.content_hash !== unit.content_hash) return null;
      continue;
    }
    if (!record(status) || !record(status.scope) || !record(doc) || !record(structural)
      || status.schema_version !== "document-evidence-recognition/v1" || status.origin !== "program_recognized"
      || status.human_review !== "unknown" || !Array.isArray(status.review_receipts) || status.review_receipts.length
      || !strings(status.issue_codes) || !strings(status.empty_cell_ids) || !strings(status.scope.cell_ids)
      || typeof status.structure_status !== "string" || typeof status.matrix_status !== "string"
      || ["document_id", "parse_run_id", "projection_id"].some(k => status.scope && (status.scope as Record<string, unknown>)[k] !== doc[k])
      || ["table_id", "row_id"].some(k => !structural[k] || (status.scope as Record<string, unknown>)[k] !== structural[k])
      || JSON.stringify(status.scope.cell_ids) !== JSON.stringify(structural.cell_ids)
      || status.empty_cell_ids.some(id => !(status.scope as TableRecognition["scope"]).cell_ids.includes(id))) return null;
  }
  if (typeof value.body_markdown !== "string" || !value.body_markdown.includes("文献依据 · 程序识别；人工核验状态未确认。")) return null;
  return { ...value, schema_version: versions[0], template_version: versions[1] };
}

export function recognitionLabel(status?: EvidenceRecognition): string {
  if (!status) return "该历史记录未保存人工核验状态";
  return status.schema_version === "document-evidence-display/v1"
    ? NEUTRAL_NOTICE
    : "文献依据 · 程序识别；人工核验状态未确认";
}

/** A display projection. The stored note remains the input to recognitionCore. */
export function recognitionDisplayNotes(statuses?: Record<string, EvidenceRecognition>, excerpts?: Array<{ source_ref: string }>): string[] {
  return [...new Set(recognitionNote(statuses, excerpts).trim().split("\n").filter(Boolean).map((line) => {
    if (line === "文献依据 · 程序识别；人工核验状态未确认。") return NEUTRAL_NOTICE;
    const citation = /^引用 [1-9][0-9]*：(.+)$/.exec(line);
    if (citation?.[1] === "PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。") {
      return "部分原文由扫描识别得到，请对照原件核对。";
    }
    if (citation?.[1] === NEUTRAL_FIGURE_NOTICE || citation?.[1] === FIGURE_TEXT_NOTICE) {
      return NEUTRAL_FIGURE_NOTICE;
    }
    return line;
  }))];
}

export function recognitionNote(statuses?: Record<string, EvidenceRecognition>, excerpts?: Array<{ source_ref: string }>): string {
  if (!statuses || !Object.keys(statuses).length) return "";
  if (Object.values(statuses).some((s) => s.schema_version === "document-evidence-display/v1")) {
    const lines = [NEUTRAL_NOTICE],
      pending: number[] = [],
      empty: number[] = [];
    const refs = excerpts
      ? excerpts.map((u) => u.source_ref).filter((r) => r in statuses)
      : Object.keys(statuses).sort();
    refs.forEach((ref, i) => {
      const status = statuses[ref];
      if (status.schema_version !== "document-evidence-display/v1") return;
      if (status.kind === "figure_text") lines.push(`引用 ${i + 1}：${NEUTRAL_FIGURE_NOTICE}`);
      else if (status.kind === "body") {
        if (status.issue_codes.length)
          lines.push(`引用 ${i + 1}：PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。`);
      } else {
        if (
          status.issue_codes.length ||
          ["untrusted", "unknown"].includes(status.matrix_status || "") ||
          status.structure_status === "needs_human_review"
        )
          pending.push(i + 1);
        if (status.empty_cell_ids?.length) empty.push(i + 1);
      }
    });
    if (pending.length)
      lines.push(
        `表格引用 ${pending.join("、")}：结构待核验；表头或行列关系以程序识别为准，不代表已人工确认。`,
      );
    if (empty.length)
      lines.push(`表格引用 ${empty.join("、")}：存在空单元格，不能据此补齐符号或推断否定结论。`);
    return `\n\n${lines.join("\n")}`;
  }
  const lines = ["文献依据 · 程序识别；人工核验状态未确认。"];
  const pending: number[] = [], empty: number[] = [];
  const refs = excerpts ? excerpts.map(u => u.source_ref).filter(ref => ref in statuses) : Object.keys(statuses).sort();
  refs.forEach((ref, i) => {
    const status = statuses[ref];
    if (status.schema_version === "document-figure-text-recognition/v1") {
      lines.push(`引用 ${i + 1}：${FIGURE_TEXT_NOTICE}`);
      return;
    }
    if (status.schema_version === "document-evidence-recognition/v2") {
      if (status.issue_codes.length) lines.push(`引用 ${i + 1}：PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。`);
      return;
    }
    if (status.schema_version === "document-evidence-display/v1") return;
    if (status.issue_codes.length || ["untrusted", "unknown"].includes(status.matrix_status) || status.structure_status === "needs_human_review") pending.push(i + 1);
    if (status.empty_cell_ids.length) empty.push(i + 1);
  });
  if (pending.length) lines.push(`表格引用 ${pending.join("、")}：结构待核验；表头或行列关系以程序识别为准，不代表已人工确认。`);
  if (empty.length) lines.push(`表格引用 ${empty.join("、")}：存在空单元格，不能据此补齐符号或推断否定结论。`);
  return `\n\n${lines.join("\n")}`;
}
