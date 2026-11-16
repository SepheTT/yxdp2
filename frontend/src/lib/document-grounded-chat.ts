import { recognitionCore } from "./evidence-recognition";

export type DocumentFeedbackReaction = "up" | "down" | null;

export type DocumentFeedbackState = {
  feedback_id?: string;
  reaction: DocumentFeedbackReaction;
  status: "active" | "cancelled";
  issue_type?: string | null;
  note?: string;
  remediation_case_id?: string | null;
  updated_at?: string;
};

export type DocumentSourceRef = {
  source_key: string;
  doc_id?: string;
  doc_title?: string;
  source_chunk_id?: string;
  page_no?: number | string | null;
  paragraph_id?: string | null;
  section?: string | null;
  quote_text?: string;
  quote_hash?: string;
  /**
   * The validated support actually used by the answer. The immutable
   * `quote_text`/`quote_hash` pair stays the source identity; this field is
   * only the compact evidence preview.
   */
  matched_excerpt?: string;
  item_id?: string;
  /** Exact owning pinned document of this source. */
  document_id?: string;
  document_title?: string;
  version_id?: string | null;
  collection_id?: string | null;
  run_id?: string;
  file_id?: string;
  file_sha256?: string;
  unit_id?: string;
  unit_hash?: string;
  parser_version?: string;
  locator_space?: string;
  page_semantics?: "physical_page" | "logical_partition" | "manual_note" | "runtime_unit";
  raw_start_offset?: number;
  raw_end_offset?: number;
};

export type DocumentKnowledgeCitation = {
  item_id?: string;
  claim_text?: string;
  review_status?: string;
  source_refs: DocumentSourceRef[];
};

export type DocumentAnswerGroup = {
  document_id?: string;
  document_title?: string;
  version_id?: string;
  version_number?: number | string | null;
  knowledge_citations: DocumentKnowledgeCitation[];
};

export type DocumentInteractionMode =
  | "none"
  | "single_document_source"
  | "single_document_validation"
  | "multi_document_qa";

export function documentInteractionModeForContextType(contextType: string): DocumentInteractionMode {
  if (contextType === "document_source_qa") return "single_document_source";
  if (contextType === "distilled_document_validation") return "single_document_validation";
  if (contextType === "distilled_document_set_qa") return "multi_document_qa";
  return "none";
}

function jsonObject(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  if (typeof value !== "string" || !value.trim()) return null;
  try {
    const parsed = JSON.parse(value) as unknown;
    return parsed && typeof parsed === "object" && !Array.isArray(parsed)
      ? parsed as Record<string, unknown>
      : null;
  } catch {
    return null;
  }
}

/**
 * Resolve the server-owned document context used by the Chat page.
 *
 * Direct controlled Agent sessions intentionally keep the legacy
 * `document_context_json` column empty. Their immutable enrollment contract is
 * therefore the authoritative page context. Other sessions retain the legacy
 * field, and malformed or inactive controlled contracts cannot activate the
 * controlled UI.
 */
export function effectiveDocumentContext(
  documentContextJson: unknown,
  controlledPublicationContractJson: unknown,
): Record<string, unknown> | null {
  const legacy = jsonObject(documentContextJson);
  const contract = jsonObject(controlledPublicationContractJson);
  if (
    contract?.mode === "controlled_document_evidence_delivery"
    && contract?.state === "active"
  ) {
    return jsonObject(contract.document_context);
  }
  return legacy;
}

export type DocumentRawMatch = {
  source_key: string;
  run_id?: string | null;
  file_id?: string | null;
  doc_id?: string | null;
  chunk_id?: string | null;
  doc_title?: string | null;
  block_id?: string;
  paragraph_id?: string | null;
  source_role?: string;
  page_no?: number | string | null;
  locator?: string | null;
  section?: string | null;
  quote_text?: string;
  matched_excerpt?: string;
  raw_text_hash?: string;
  source_bucket?: string;
  locator_quality?: string;
  /** Exact owning pinned document of this source. */
  document_id?: string;
  document_title?: string;
  structural_ref?: {
    unit_kind?: "table_row" | "figure_node" | "figure_edge";
    table_id?: string;
    row_id?: string;
    cell_ids?: string[];
    row_index?: number | null;
    figure_id?: string;
    node_id?: string;
    edge_id?: string;
    from_node_id?: string;
    to_node_id?: string;
    graph_hash?: string;
    asset_hash?: string;
    paired_structure_kind?: "html" | "mermaid";
    paired_structure_hash?: string;
    structure_raw?: string;
    structure_hydration_status?: "exact";
    page_no?: number | string | null;
  };
};

export type DocumentRelatedEvidence = {
  status: "available" | "none";
  message: string;
  items: Array<{
    candidate_id: string;
    exact_excerpt: string;
    excerpt_truncated: boolean;
    doc_id: string;
    doc_title: string;
    page_no: number | string | null;
    source_type: "prose";
    source_identity: {
      doc_id: string;
      file_id?: string | null;
      page_no?: number | string | null;
      version_id?: string | null;
      active_parse_run_id?: string | null;
      active_projection_id?: string | null;
    };
    evidence_text_hash: string | null;
  }>;
};

export type ControlledFullExcerptPublication = {
  evidence_status_by_source_ref?: Record<string, import("./evidence-recognition").EvidenceRecognition>;
  schema_version: "document-source-excerpt-publication/v2" | "document-source-excerpt-publication/v3" | "document-source-excerpt-publication/v4" | "document-source-excerpt-publication/v5" | "document-source-excerpt-publication/v6" | "document-source-excerpt-publication/v7" | "document-source-excerpt-publication/v8" | "document-source-excerpt-publication/v9" | "document-source-excerpt-publication/v10" | "document-source-excerpt-publication/v11";
  template_version: "document-source-excerpt-literal-markdown/v2" | "document-source-excerpt-literal-markdown/v3" | "document-source-excerpt-literal-markdown/v4" | "document-source-excerpt-literal-markdown/v5" | "document-source-excerpt-literal-markdown/v6" | "document-source-excerpt-literal-markdown/v7" | "document-source-excerpt-literal-markdown/v8" | "document-source-excerpt-literal-markdown/v9" | "document-source-excerpt-literal-markdown/v10" | "document-source-excerpt-literal-markdown/v11";
  mode: "controlled_full_unit_excerpt";
  status: string;
  body_markdown: string;
  rendered_body_hash: string;
  document?: {
    document_id: string;
    document_title: string;
    parse_run_id?: string;
    projection_id?: string;
    source_file_id?: string;
    source_file_sha256?: string;
    document_ir_hash?: string;
    source_type?: "label_package";
    package_version?: string;
    sqlite_sha256?: string;
    data_license?: string;
    source?: string;
  };
  documents?: Array<{
    document_id: string;
    document_title: string;
    parse_run_id?: string;
    projection_id?: string;
    source_file_id?: string;
    source_file_sha256?: string;
    document_ir_hash?: string;
    source_type?: "label_package";
    package_version?: string;
    sqlite_sha256?: string;
    data_license?: string;
    source?: string;
  }>;
  excerpts: Array<{
    unit_ref: string;
    source_ref: string;
    chunk_id: string;
    source_unit_id: string;
    page_no: number | null;
    locator: string;
    text: string;
    content_hash: string;
    context_completeness: "not_evaluated";
    source_type?: "paragraph" | "heading" | "table_row" | "figure_text" | "label_package";
    source_metadata?: {match_label: string; package_version: string; data_license: string; [key: string]: unknown};
    structural_ref?: {
      unit_kind: "table_row";
      table_id: string;
      row_id: string;
      cell_ids: string[];
      row_index?: number | null;
      paired_structure_kind: "html";
      paired_structure_hash: string;
      linearization_hash?: string | null;
      structure_hydration_status: "exact";
      table_context_binding?: {
        schema_version: "document-table-row-context/v1";
        rendered_text_hash: string;
        target_row_id: string;
        context_row_ids: string[];
        component_cell_ids: string[];
        linked_footnote_indices: number[];
        relation_status: "position_only" | "matrix_inheritance_not_semantically_validated" | "explicit_row_and_headers_only";
        display?: {
          schema_version: "document-table-row-display/v1";
          captions: string[];
          context_rows: Array<{
            row_id: string;
            cells: Array<{ label: string; value: string }>;
            relationship: "position_only";
          }>;
          target_row: {
            row_id: string;
            cells: Array<{ label: string; value: string }>;
            relationship: "matrix_inheritance_not_semantically_validated" | "explicit_row_and_headers_only";
          };
          linked_footnotes: string[];
          whole_table_footnotes: string[];
        };
      };
    };
    document?: NonNullable<ControlledFullExcerptPublication["document"]>;
  }>;
  sources: Array<{
    source_ref: string;
    document_id: string;
    document_title: string;
    parse_run_id?: string;
    projection_id?: string;
    page_no: number | null;
    locator: string;
    content_hash: string;
    source_type?: "paragraph" | "heading" | "table_row" | "figure_text" | "label_package";
    source_metadata?: {match_label: string; package_version: string; data_license: string; [key: string]: unknown};
    structural_ref?: ControlledFullExcerptPublication["excerpts"][number]["structural_ref"];
  }>;
  medical_support: "not_evaluated";
  answer_completeness: "not_evaluated";
  patient_applicability: "not_evaluated";
  publication_hash: string;
};

export type ControlledLimitedExplanationPublication = {
  publication_outcome?: import("./publication-notice").PublicationOutcome;
  publication_issues?: import("./publication-notice").PublicationIssue[];
  evidence_status_by_source_ref?: Record<string, import("./evidence-recognition").EvidenceRecognition>;
  schema_version:
    | "document-source-limited-explanation-publication/v1"
    | "document-source-limited-explanation-publication/v2"
    | "document-source-limited-explanation-publication/v3"
    | "document-source-limited-explanation-publication/v4"
    | "document-source-limited-explanation-publication/v5"
    | "document-source-limited-explanation-publication/v6"
    | "document-source-limited-explanation-publication/v7"
    | "document-source-limited-explanation-publication/v8"
    | "document-source-limited-explanation-publication/v9"
    | "document-source-limited-explanation-publication/v10"
    | "document-source-limited-explanation-publication/v11"
    | "document-source-limited-explanation-publication/v12"
    | "document-source-limited-explanation-publication/v13";
  template_version:
    | "document-source-limited-explanation-plain/v1"
    | "document-source-limited-explanation-plain/v2"
    | "document-source-limited-explanation-plain/v3"
    | "document-source-limited-explanation-plain/v4"
    | "document-source-limited-explanation-plain/v5"
    | "document-source-limited-explanation-plain/v6"
    | "document-source-limited-explanation-plain/v7";
  host_notice?: { schema_version: "host-owned-notice/v2"; text: string; coverage_hash: string; coverage: Record<string, unknown> };
  mode: "controlled_limited_source_explanation";
  status: "published";
  body_markdown: string;
  rendered_body_hash: string;
  document?: ControlledFullExcerptPublication["document"];
  documents?: ControlledFullExcerptPublication["documents"];
  segments: Array<{
    segment_id: string;
    text: string;
    evidence_source_refs: string[];
  }>;
  excerpts: ControlledFullExcerptPublication["excerpts"];
  sources: ControlledFullExcerptPublication["sources"];
  review: {
    reviewer_kind: "same_route_structured_support_review";
    candidate_hash: string;
    coverage: "complete";
    segment_reviews: Array<{
      segment_id: string;
      verdict: "supported" | "unsupported" | "conflict" | "unknown";
      evidence_unit_refs: string[];
    }>;
    medical_applicability_checked: false;
  } | {
    schema_version:
      | "document-source-limited-explanation-review/v2"
      | "document-source-limited-explanation-review/v3";
    reviewer_kind: "isolated_same_route_semantic_review";
    candidate_hash: string;
    evidence_hash: string;
    source_integrity: "host_revalidated";
    support_assessment: "complete" | "partial";
    task_completeness: "complete" | "partial";
    answer_support?: "direct" | "partial";
    applicability_boundary: "within_source_scope" | "not_applicable";
    segment_reviews: Array<{
      segment_id: string;
      verdict: "supported" | "unsupported" | "conflict" | "unknown";
      evidence_unit_refs: string[];
    }>;
    medical_applicability_checked: false;
    review_hash: string;
    review_context_hash?: string;
  };
  medical_support: "not_evaluated";
  answer_completeness: "limited_source_scope_reviewed";
  patient_applicability: "not_evaluated";
  publication_hash: string;
};

export type ControlledExcerptPublication =
  | ControlledFullExcerptPublication
  | ControlledLimitedExplanationPublication;

export type DocumentGroundedAnswer = {
  runtime_limits?: import('./runtime-limit-visibility').RuntimeLimitVisibility;
  uncertainty_note?: string;
  answer_status:
    | "answered"
    | "excerpt_only"
    | "insufficient_evidence"
    | "execution_failed"
    | "partial"
    | "needs_clarification"
    | "evidence_conflict"
    | "covered_by_approved_knowledge"
    | "covered_by_approved_multi_document_knowledge"
    | "possible_distillation_gap"
    | "evidence_review_required"
    | "evidence_validation_failed"
    | "model_general_answer"
    | "not_found_in_document"
    | "not_found_in_selected_documents"
    | "retrieval_error"
    | "generation_error"
    | "experiment_unavailable";
  answer_markdown?: string;
  answer_text?: string;
  answer_origin?: "document_evidence" | "model_general_knowledge";
  answerability?: "direct" | "partial" | "none" | "needs_clarification" | "conflict" | "not_evaluated";
  decision_status?: "ok" | "schema_invalid" | "model_error" | "contract_invalid";
  /** Present on answers projected from the V2 evidence decision. */
  contract_version?: string;
  audit?: Record<string, unknown>;
  retrieval_meta?: Record<string, unknown>;
  retrieval_path?: string;
  timings_ms?: Record<string, number>;
  evidence_tier?: "approved_knowledge" | "source_document" | "mixed" | "none";
  clarifying_question?: string;
  missing_information?: string;
  retrieval_mode?: "hybrid" | "lexical_only";
  reranker_applied?: boolean;
  knowledge_citations: DocumentKnowledgeCitation[];
  document_groups?: DocumentAnswerGroup[];
  raw_block_matches: DocumentRawMatch[];
  related_evidence?: DocumentRelatedEvidence;
  multi_source_notice?: string | null;
  absence_proven?: boolean;
  answer_interpretation?: string;
  limitations?: string[];
  safe_actions?: string[];
  publication?: ControlledExcerptPublication;
  grounded_facts?: Array<{
    fact_id: string;
    fact_type: string;
    value: Record<string, unknown>;
    status: "verified" | "review_required" | "rejected";
    alignment_status: string;
    reason_codes?: string[];
    source_count?: number;
  }>;
  coverage?: {
    eligible_units?: number;
    processed_units?: number;
    failed_units?: number;
    eligible_chars?: number;
    processed_chars?: number;
    complete?: boolean;
  };
};

export type DocumentAnswerEnvelope = {
  messageId: string;
  answer: DocumentGroundedAnswer;
  feedback?: DocumentFeedbackState | null;
  publications?: ControlledExcerptPublication[];
  evidenceDisplay?: unknown;
};

export type DocumentSourceDetail = {
  source_key: string;
  source_kind: "approved_evidence" | "raw_locator" | "runtime_source" | "document_visual_page";
  trust_label: string;
  source_text: string;
  complete_block_available: boolean;
  page_no?: number | string | null;
  paragraph_id?: string | null;
  locator?: string | null;
  source_role?: string | null;
  quote_hash?: string;
  raw_text_hash?: string;
  matched_excerpt?: string;
  document_id?: string;
  page_semantics?: "physical_page" | "logical_partition" | "manual_note" | "runtime_unit";
  source_file_id?: string;
  source_file_sha256?: string;
  source_unit_id?: string;
  asset_kind?: "figure_crop" | "full_page";
  asset_hash?: string;
};

export const DOCUMENT_FEEDBACK_ISSUES = [
  { value: "partial_answer", label: "部分正确" },
  { value: "wrong_answer", label: "回答错误" },
  { value: "no_answer", label: "没有回答问题" },
  { value: "knowledge_claim_incorrect", label: "结论有误" },
  { value: "citation_mismatch", label: "引用与结论不符" },
  { value: "missing_knowledge", label: "内容有遗漏" },
  { value: "answer_synthesis_error", label: "回答组织有误" },
  { value: "outside_document", label: "回答超出文档" },
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

export function isControlledExcerptPublication(
  value: unknown,
): value is ControlledExcerptPublication {
  if (!isRecord(value)) return false;
  value = recognitionCore(value);
  if (!isRecord(value)) return false;
  const legacyLimitedExplanation =
    value.schema_version === "document-source-limited-explanation-publication/v1"
    && value.template_version === "document-source-limited-explanation-plain/v1"
    && value.mode === "controlled_limited_source_explanation";
  const isolatedLimitedExplanation = (
    (value.schema_version === "document-source-limited-explanation-publication/v2"
      && value.template_version === "document-source-limited-explanation-plain/v2")
    || (value.schema_version === "document-source-limited-explanation-publication/v3"
      && value.template_version === "document-source-limited-explanation-plain/v3")
    || (value.schema_version === "document-source-limited-explanation-publication/v4"
      && value.template_version === "document-source-limited-explanation-plain/v2")
    || (value.schema_version === "document-source-limited-explanation-publication/v5"
      && value.template_version === "document-source-limited-explanation-plain/v3")
    || (["document-source-limited-explanation-publication/v6", "document-source-limited-explanation-publication/v7"].includes(String(value.schema_version))
      && value.template_version === "document-source-limited-explanation-plain/v4")
    || (["document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9"].includes(String(value.schema_version))
      && value.template_version === "document-source-limited-explanation-plain/v5")
  ) && value.mode === "controlled_limited_source_explanation";
  const limitedExplanation = legacyLimitedExplanation || isolatedLimitedExplanation;
  const fullExcerpt = (
    (value.schema_version === "document-source-excerpt-publication/v2"
      && value.template_version === "document-source-excerpt-literal-markdown/v2")
    || (value.schema_version === "document-source-excerpt-publication/v3"
      && value.template_version === "document-source-excerpt-literal-markdown/v3")
    || (value.schema_version === "document-source-excerpt-publication/v4"
      && value.template_version === "document-source-excerpt-literal-markdown/v4")
    || (value.schema_version === "document-source-excerpt-publication/v5"
      && value.template_version === "document-source-excerpt-literal-markdown/v5")
    || (value.schema_version === "document-source-excerpt-publication/v6"
      && value.template_version === "document-source-excerpt-literal-markdown/v6")
    || (value.schema_version === "document-source-excerpt-publication/v7"
      && value.template_version === "document-source-excerpt-literal-markdown/v7")
  ) && value.mode === "controlled_full_unit_excerpt";
  if (
    (!fullExcerpt && !limitedExplanation)
    || !isNonEmptyString(value.status)
    || !isNonEmptyString(value.body_markdown)
    || !isNonEmptyString(value.rendered_body_hash)
    || !isNonEmptyString(value.publication_hash)
    || value.medical_support !== "not_evaluated"
    || (
      fullExcerpt
        ? value.answer_completeness !== "not_evaluated"
        : value.answer_completeness !== "limited_source_scope_reviewed"
    )
    || value.patient_applicability !== "not_evaluated"
    || !Array.isArray(value.excerpts)
    || !Array.isArray(value.sources)
  ) return false;
  if (limitedExplanation) {
    const notice = isRecord(value.host_notice) && value.host_notice.schema_version === "host-owned-notice/v2"
      && isNonEmptyString(value.host_notice.text) && isNonEmptyString(value.host_notice.coverage_hash)
      && isRecord(value.host_notice.coverage) && value.host_notice.coverage.bounded_status_policy === "host-owned-notice/v2"
      && isRecord(value.review) && JSON.stringify(value.review.host_notice) === JSON.stringify(value.host_notice);
    if (value.host_notice !== undefined && !notice) return false;
    if (
      value.status !== "published"
      || !Array.isArray(value.segments)
      || (value.segments.length === 0 && !notice)
      || !isRecord(value.review)
      || value.review.medical_applicability_checked !== false
    ) return false;
    const withNotice = value.publication_outcome === "published_with_notice";
    if (value.publication_outcome !== undefined) {
      if (!["verified", "published_with_notice"].includes(String(value.publication_outcome))
          || !Array.isArray(value.publication_issues)
          || !value.publication_issues.every((issue) => isRecord(issue)
            && (issue.segment_id === null || isNonEmptyString(issue.segment_id))
            && isNonEmptyString(issue.verdict) && isNonEmptyString(issue.reason) && isNonEmptyString(issue.missing_evidence))
          || (withNotice && !value.publication_issues.length)) return false;
    }
    if (
      legacyLimitedExplanation
      && (
        value.review.reviewer_kind !== "same_route_structured_support_review"
        || value.review.coverage !== "complete"
      )
    ) return false;
    if (
      isolatedLimitedExplanation
      && (
        value.review.schema_version !== (
          ["document-source-limited-explanation-publication/v4", "document-source-limited-explanation-publication/v5", "document-source-limited-explanation-publication/v6", "document-source-limited-explanation-publication/v7", "document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9"]
            .includes(String(value.schema_version))
            ? "document-source-limited-explanation-review/v3"
            : "document-source-limited-explanation-review/v2"
        )
        || value.review.reviewer_kind !== "isolated_same_route_semantic_review"
        || value.review.source_integrity !== "host_revalidated"
        || !(withNotice ? ["complete", "partial"] : ["complete"]).includes(String(value.review.support_assessment))
        || (value.review.answer_support !== undefined && !(withNotice ? ["direct", "partial", "none", "unknown"] : notice ? ["direct", "partial", "none"] : ["direct", "partial"]).includes(String(value.review.answer_support)))
        || (withNotice ? !["complete", "partial", "not_answered", "unknown"].includes(String(value.review.task_completeness)) : value.review.task_completeness !== (notice && value.review.answer_support === "none" ? "not_answered" : value.review.answer_support === "partial" ? "partial" : "complete"))
        || !(withNotice ? ["within_source_scope", "not_applicable", "unknown"] : ["within_source_scope", "not_applicable"]).includes(String(value.review.applicability_boundary))
        || !isNonEmptyString(value.review.evidence_hash)
        || !isNonEmptyString(value.review.review_hash)
        || (
          ["document-source-limited-explanation-publication/v4", "document-source-limited-explanation-publication/v5", "document-source-limited-explanation-publication/v6", "document-source-limited-explanation-publication/v7", "document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9"]
            .includes(String(value.schema_version))
          && !isNonEmptyString(value.review.review_context_hash)
        )
      )
    ) return false;
    if (value.publication_outcome === 'verified' && (
        [value.review.support_assessment,value.review.answer_support,value.review.task_completeness].includes('partial')
        || (value.publication_issues as unknown[]).length)) return false;
    if (withNotice && (legacyLimitedExplanation
        || !Array.isArray(value.review.segment_reviews)
        || !(value.review.support_assessment==='partial' || (value.review.segment_reviews as unknown[]).some(row=>isRecord(row)&&row.verdict!=='supported'))
        || value.review.segment_reviews.filter(row=>isRecord(row)&&row.verdict!=='conflict').length !== value.segments.length
        || !value.review.segment_reviews.some(row=>isRecord(row)&&row.verdict==='supported')
        || !value.review.segment_reviews.every((row,index)=>isRecord(row)
          && row.segment_id===`segment-${index+1}`
          && ['supported','unsupported','conflict','unknown'].includes(String(row.verdict))
          && (row.verdict==='supported'||(value.publication_issues as unknown[]).some(issue=>isRecord(issue)&&issue.segment_id===row.segment_id&&issue.verdict===row.verdict)))
        || (value.review.answer_support!==undefined&&!['direct','partial','none','unknown'].includes(String(value.review.answer_support))))) return false;
    const sourceRefs = new Set(
      (value.sources as unknown[])
        .filter(isRecord)
        .map((source) => source.source_ref)
        .filter(isNonEmptyString),
    );
    const visibleIds = withNotice && Array.isArray(value.review.segment_reviews)
      ? value.review.segment_reviews.filter(row=>isRecord(row)&&row.verdict!=='conflict').map(row=>isRecord(row)?row.segment_id:undefined)
      : (value.segments as unknown[]).map((_,index)=>`segment-${index+1}`);
    if (!(value.segments as unknown[]).every((segment, index) => (
      isRecord(segment)
      && segment.segment_id === visibleIds[index]
      && isNonEmptyString(segment.text)
      && Array.isArray(segment.evidence_source_refs)
      && (segment.evidence_source_refs.length > 0 || (withNotice && (value.publication_issues as unknown[]).some(issue=>isRecord(issue)&&issue.segment_id===segment.segment_id)))
      && segment.evidence_source_refs.every((ref) => isNonEmptyString(ref) && sourceRefs.has(ref))
    ))) return false;
  }
  const multi = [
    "document-source-excerpt-publication/v3",
    "document-source-limited-explanation-publication/v3",
    "document-source-limited-explanation-publication/v5",
    "document-source-excerpt-publication/v5",
    "document-source-limited-explanation-publication/v7",
    "document-source-excerpt-publication/v7",
    "document-source-limited-explanation-publication/v9",
  ].includes(String(value.schema_version));
  const documents = multi ? value.documents : [value.document];
  if (!Array.isArray(documents) || documents.length < 1 || !documents.every(isRecord)) return false;
  const document = documents[0];
  const excerpts = value.excerpts;
  const sources = value.sources;
  const independentDocument = (doc: Record<string, unknown>) => doc.source_type === "label_package"
    && ["document_id", "document_title", "package_version", "sqlite_sha256", "data_license", "source"]
      .every(key => isNonEmptyString(doc[key]));
  if (!independentDocument(document) && !["document_id", "document_title", "parse_run_id", "projection_id", "source_file_id", "source_file_sha256", "document_ir_hash"]
    .every((key) => isNonEmptyString(document[key]))) return false;
  if (!excerpts.every((rawExcerpt) => {
    if (!isRecord(rawExcerpt)) return false;
    if (multi && !isRecord(rawExcerpt.document)) return false;
    if (rawExcerpt.source_type === "label_package") {
      const owner = rawExcerpt.document;
      return isRecord(owner) && independentDocument(owner) && rawExcerpt.page_no === null
        && isRecord(rawExcerpt.source_metadata)
        && rawExcerpt.source_metadata.package_version === owner.package_version
        && rawExcerpt.source_metadata.sqlite_sha256 === owner.sqlite_sha256
        && rawExcerpt.context_completeness === "not_evaluated"
        && documents.some(doc => JSON.stringify(doc) === JSON.stringify(owner))
        && ["unit_ref", "source_ref", "chunk_id", "source_unit_id", "locator", "text", "content_hash"]
          .every(key => isNonEmptyString(rawExcerpt[key]));
    }
    return ["unit_ref", "source_ref", "chunk_id", "source_unit_id", "locator", "text", "content_hash"]
      .every((key) => isNonEmptyString(rawExcerpt[key]))
      && Number.isInteger(rawExcerpt.page_no)
      && Number(rawExcerpt.page_no) > 0
      && rawExcerpt.context_completeness === "not_evaluated"
      && (![
        "document-source-excerpt-publication/v4", "document-source-excerpt-publication/v5",
        "document-source-excerpt-publication/v6", "document-source-excerpt-publication/v7",
        "document-source-limited-explanation-publication/v6", "document-source-limited-explanation-publication/v7",
        "document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9",
      ].includes(String(value.schema_version))
        || (["document-source-excerpt-publication/v6", "document-source-excerpt-publication/v7", "document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9"].includes(String(value.schema_version))
          ? ["paragraph", "heading", "table_row", "figure_text"].includes(String(rawExcerpt.source_type))
          : ["paragraph", "table_row"].includes(String(rawExcerpt.source_type))))
      && (rawExcerpt.source_type !== "figure_text"
        || (isRecord(rawExcerpt.structural_ref)
          && rawExcerpt.structural_ref.unit_kind === "figure_node_text"
          && rawExcerpt.structural_ref.figure_text_policy === "source-qa-figure-text/v1"
          && rawExcerpt.structural_ref.text_only === true
          && rawExcerpt.structural_ref.structure_hydration_status === "exact"))
      && (rawExcerpt.source_type !== "table_row"
        || (isRecord(rawExcerpt.structural_ref)
          && rawExcerpt.structural_ref.unit_kind === "table_row"
          && rawExcerpt.structural_ref.structure_hydration_status === "exact"
          && (!["document-source-excerpt-publication/v6", "document-source-excerpt-publication/v7", "document-source-limited-explanation-publication/v8", "document-source-limited-explanation-publication/v9"].includes(String(value.schema_version))
            || (isRecord(rawExcerpt.structural_ref.table_context_binding)
              && rawExcerpt.structural_ref.table_context_binding.schema_version === "document-table-row-context/v1"
              && rawExcerpt.structural_ref.table_context_binding.rendered_text_hash === rawExcerpt.content_hash))));
  })) return false;
  if (sources.length !== excerpts.length) return false;
  return sources.every((rawSource, index) => {
    if (!isRecord(rawSource)) return false;
    const excerpt = excerpts[index];
    if (!isRecord(excerpt)) return false;
    const owner = multi && isRecord(excerpt.document) ? excerpt.document : document;
    if (excerpt.source_type === "label_package") {
      return rawSource.source_type === excerpt.source_type && rawSource.page_no === null
        && rawSource.source_ref === excerpt.source_ref && rawSource.document_id === owner.document_id
        && rawSource.document_title === owner.document_title && rawSource.locator === excerpt.locator
        && rawSource.content_hash === excerpt.content_hash
        && JSON.stringify(rawSource.source_metadata) === JSON.stringify(excerpt.source_metadata);
    }
    return ["source_ref", "document_id", "document_title", "parse_run_id", "projection_id", "locator", "content_hash"]
      .every((key) => isNonEmptyString(rawSource[key]))
      && Number.isInteger(rawSource.page_no)
      && Number(rawSource.page_no) > 0
      && rawSource.source_ref === excerpt.source_ref
      && rawSource.document_id === owner.document_id
      && rawSource.document_title === owner.document_title
      && rawSource.parse_run_id === owner.parse_run_id
      && rawSource.projection_id === owner.projection_id
      && rawSource.page_no === excerpt.page_no
      && rawSource.locator === excerpt.locator
      && rawSource.content_hash === excerpt.content_hash;
  });
}

export function isDocumentGroundedAnswer(value: unknown): value is DocumentGroundedAnswer {
  if (!isRecord(value)) return false;
  const status = value.answer_status;
  if (
    status !== "covered_by_approved_knowledge"
    && status !== "answered"
    && status !== "excerpt_only"
    && status !== "insufficient_evidence"
    && status !== "execution_failed"
    && status !== "partial"
    && status !== "needs_clarification"
    && status !== "evidence_conflict"
    && status !== "covered_by_approved_multi_document_knowledge"
    && status !== "possible_distillation_gap"
    && status !== "evidence_review_required"
    && status !== "evidence_validation_failed"
    && status !== "model_general_answer"
    && status !== "not_found_in_document"
    && status !== "not_found_in_selected_documents"
  ) return false;
  return Array.isArray(value.knowledge_citations) && Array.isArray(value.raw_block_matches);
}

function withDocumentAnswerOrigin(answer: DocumentGroundedAnswer): DocumentGroundedAnswer {
  if (answer.answer_origin) return answer;
  return { ...answer, answer_origin: "document_evidence" };
}

export function documentAnswerEnvelopeFromDataPart(value: unknown): DocumentAnswerEnvelope | null {
  if (
    !isRecord(value)
    || value.type !== "document-grounded-answer"
    || typeof value.message_id !== "string"
    || value.message_id.length === 0
  ) return null;
  const answer = isDocumentGroundedAnswer(value.payload)
    ? value.payload
    : isDocumentGroundedAnswer(value)
      ? value
      : null;
  return answer ? { messageId: value.message_id, answer: withDocumentAnswerOrigin(answer) } : null;
}

export function isDocumentAnswerDataPart(value: unknown): boolean {
  return documentAnswerEnvelopeFromDataPart(value) !== null;
}

export function controlledPublicationOutcome(publication: ControlledExcerptPublication): DocumentGroundedAnswer["answer_status"] {
  if (publication.status === "clarification_required") return "needs_clarification";
  if (publication.status === "published") {
    const review = "review" in publication ? publication.review : undefined;
    const support = review && "answer_support" in review ? review.answer_support : undefined;
    return support === "direct" ? "answered" : support === "partial" ? "partial" : "excerpt_only";
  }
  return ["no_qualified_excerpt", "review_failed", "budget_exhausted", "completion_budget_exhausted"].includes(publication.status)
    ? "insufficient_evidence" : "execution_failed";
}

export function controlledPublicationsOutcome(publications: ControlledExcerptPublication[], hostOutcome?: unknown): DocumentGroundedAnswer["answer_status"] {
  const states = new Set(publications.map(controlledPublicationOutcome));
  // A Host result can conservatively downgrade, never upgrade the source facts.
  if (states.has("answered") || states.has("partial")) {
    return states.size === 1 && states.has("answered") && (hostOutcome === undefined || hostOutcome === "answered") ? "answered" : "partial";
  }
  for (const status of ["needs_clarification", "execution_failed", "insufficient_evidence", "excerpt_only"] as const) {
    if (states.has(status)) return status;
  }
  return "insufficient_evidence";
}

export function documentAnswerEnvelopeFromMessage(message: unknown): DocumentAnswerEnvelope | null {
  if (!isRecord(message) || typeof message.id !== "string") return null;
  const publication = message.controlledExcerptPublication;
  if (isControlledExcerptPublication(publication)) {
    const persistedMessageId = message.controlledExcerptMessageId;
    if (
      !isNonEmptyString(persistedMessageId)
      || persistedMessageId !== message.id
      || message.content !== publication.body_markdown
    ) return null;
    const answerStatus = controlledPublicationsOutcome([publication], message.evidenceAnswerOutcome);
    return {
      messageId: persistedMessageId,
      evidenceDisplay: message.evidenceDisplay,
      answer: {
        contract_version: "document-source-excerpt-answer/v1",
        answer_status: answerStatus,
        answerability: "not_evaluated",
        answer_origin: "document_evidence",
        answer_text: "",
        answer_markdown: publication.body_markdown,
        knowledge_citations: [],
        raw_block_matches: [],
        publication,
      },
    };
  }
  const answer = message.documentGroundedAnswer;
  if (!isDocumentGroundedAnswer(answer)) return null;
  const feedback = isRecord(message.documentFeedback)
    ? message.documentFeedback as DocumentFeedbackState
    : null;
  return { messageId: message.id, answer: withDocumentAnswerOrigin(answer), feedback, evidenceDisplay: message.evidenceDisplay };
}

/** Build controls for a mixed ordinary/QFO message without replacing its body. */
export function composableEvidenceActionsEnvelopeFromMessage(
  message: unknown,
): DocumentAnswerEnvelope | null {
  if (!isRecord(message) || typeof message.id !== "string" || typeof message.content !== "string") {
    return null;
  }
  const publications = message.controlledExcerptPublications;
  const persistedMessageId = message.controlledExcerptMessageId;
  if (
    !Array.isArray(publications)
    || publications.length === 0
    || publications.some((publication) => !isControlledExcerptPublication(publication))
    || !isNonEmptyString(persistedMessageId)
    || persistedMessageId !== message.id
  ) return null;
  const publication = publications[publications.length - 1] as ControlledExcerptPublication;
  const feedback = isRecord(message.documentFeedback)
    ? message.documentFeedback as DocumentFeedbackState
    : null;
  return {
    messageId: persistedMessageId,
    feedback,
    publications: publications as ControlledExcerptPublication[],
    evidenceDisplay: message.evidenceDisplay,
    answer: {
      contract_version: "document-source-excerpt-answer/v1",
      answer_status: controlledPublicationsOutcome(publications as ControlledExcerptPublication[], message.evidenceAnswerOutcome),
      answerability: "not_evaluated",
      answer_origin: "document_evidence",
      answer_text: message.content,
      answer_markdown: message.content,
      knowledge_citations: [],
      raw_block_matches: [],
      publication,
    },
  };
}

export function documentAnswerCopyText(answer: DocumentGroundedAnswer): string {
  if (answer.answer_status === "model_general_answer" || answer.answer_origin === "model_general_knowledge") {
    return `模型参考回答（未经知识库文献验证）\n\n${answer.answer_text || answer.answer_markdown || ""}${answer.uncertainty_note ? `\n\n${answer.uncertainty_note}` : ""}`;
  }
  const failureText = documentAnswerFailureText(answer);
  if (failureText) return failureText;
  if (answer.answer_text) return answer.answer_text;
  if (isControlledExcerptPublication(answer.publication)
    && answer.answer_markdown === answer.publication.body_markdown) {
    return answer.publication.body_markdown;
  }
  if (answer.answer_status === "needs_clarification" && answer.clarifying_question) {
    return answer.clarifying_question;
  }
  if (answer.answer_status === "covered_by_approved_knowledge") {
    return answer.knowledge_citations
      .map((citation, index) => {
        const quote = citation.source_refs.find((ref) => ref.quote_text)?.quote_text;
        return `${index + 1}. ${citation.claim_text || ""}${quote ? `\n原文：${quote}` : ""}`;
      })
      .join("\n\n");
  }
  if (answer.answer_status === "covered_by_approved_multi_document_knowledge") {
    return (answer.document_groups || [])
      .map((group) => {
        const heading = `${group.document_title || "未命名文档"} · v${group.version_number || "-"}`;
        const citations = group.knowledge_citations.map((citation, index) => {
          const quote = citation.source_refs.find((ref) => ref.quote_text)?.quote_text;
          return `${index + 1}. ${citation.claim_text || ""}${quote ? `\n原文：${quote}` : ""}`;
        }).join("\n\n");
        return `${heading}\n${citations}`;
      })
      .join("\n\n");
  }
  if (answer.answer_status === "possible_distillation_gap") {
    return "已审核知识未覆盖该问题，原文中存在可能相关段落，需进一步审核。";
  }
  if (answer.answer_status === "evidence_review_required") {
    return "已检索到相关文献原文，但当前模式未生成结论性回答，请核对相关节选。";
  }
  return "当前版本未检索到足够依据；这不代表文档一定没有相关内容。";
}

export function documentAnswerFailureText(answer: DocumentGroundedAnswer): string | null {
  const failed = answer.answer_status === "evidence_validation_failed"
    || Boolean(answer.decision_status && answer.decision_status !== "ok");
  if (!failed) return null;
  if (answer.decision_status === "contract_invalid") {
    return "已检索到候选内容，但证据引用校验未通过。本次未生成可引用答案，请重试。";
  }
  return "本次回答生成或证据校验未完成，暂时不能提供可靠答案，请重试。";
}

/** Display only the Host-frozen field; never interpret uncited model prose. */
export function controlledHostNoticeText(publication: ControlledExcerptPublication): string {
  if (!("segments" in publication) || !publication.host_notice || publication.host_notice.schema_version !== "host-owned-notice/v2") return "";
  const support = "answer_support" in publication.review ? publication.review.answer_support : undefined;
  if (support === "direct") return "";
  const label = support === "partial" ? "本次仅确认上述有来源支持的部分；原问题尚未全部得到确认。" : "本次没有可发布的实质答案；原问题尚不能确认。";
  return "\n\n" + label + "\n\n" + publication.host_notice.text;
}
