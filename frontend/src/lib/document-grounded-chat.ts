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
  unit_kind?: "table_slot" | "table_row" | "figure_node" | "figure_edge" | "visual_page" | "projection_chunk";
  table_id?: string;
  slot_id?: string;
  origin_cell_id?: string;
  /** Exact owning pinned document of this source. */
  document_id?: string;
  document_title?: string;
  structural_ref?: {
    unit_kind?: "table_slot" | "table_row" | "figure_node" | "figure_edge" | "visual_page" | "projection_chunk";
    table_id?: string;
    slot_id?: string;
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

export type DocumentGroundedAnswer = {
  answer_status:
    | "answered"
    | "partial"
    | "needs_clarification"
    | "evidence_conflict"
    | "covered_by_approved_knowledge"
    | "covered_by_approved_multi_document_knowledge"
    | "possible_distillation_gap"
    | "evidence_validation_failed"
    | "model_general_answer"
    | "not_found_in_document"
    | "not_found_in_selected_documents";
  answer_markdown?: string;
  answer_text?: string;
  answer_origin?: "document_evidence" | "model_general_knowledge";
  answerability?: "direct" | "partial" | "none" | "needs_clarification" | "conflict";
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
  related_evidence?: {
    status: "available" | "none";
    message: string;
    items: Array<{
      candidate_id: string;
      exact_excerpt: string;
      doc_id: string;
      doc_title: string;
      page_no: number | string | null;
      source_type: "prose";
      source_identity: Record<string, unknown>;
      evidence_text_hash: string | null;
    }>;
  };
  multi_source_notice?: string | null;
  absence_proven?: boolean;
  answer_interpretation?: string;
  limitations?: string[];
  safe_actions?: string[];
  review_context?: {
    file_id: string;
    mode: "review";
    target_kind: "table" | "flow";
  };
  structural_execution?: {
    complete: boolean;
    operation: string;
    traversed_unit_count: number;
    returned_unit_count: number;
    gap_reason?: string;
  };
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
};

export type DocumentSourceDetail = {
  source_key: string;
  source_kind: "approved_evidence" | "raw_locator" | "runtime_source";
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
};

export const DOCUMENT_FEEDBACK_ISSUES = [
  { value: "knowledge_claim_incorrect", label: "结论有误" },
  { value: "citation_mismatch", label: "引用与结论不符" },
  { value: "missing_knowledge", label: "内容有遗漏" },
  { value: "answer_synthesis_error", label: "回答组织有误" },
  { value: "outside_document", label: "回答超出文档" },
] as const;

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

export function isDocumentGroundedAnswer(value: unknown): value is DocumentGroundedAnswer {
  if (!isRecord(value)) return false;
  const status = value.answer_status;
  if (
    status !== "covered_by_approved_knowledge"
    && status !== "answered"
    && status !== "partial"
    && status !== "needs_clarification"
    && status !== "evidence_conflict"
    && status !== "covered_by_approved_multi_document_knowledge"
    && status !== "possible_distillation_gap"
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

export function documentAnswerEnvelopeFromMessage(message: unknown): DocumentAnswerEnvelope | null {
  if (!isRecord(message) || typeof message.id !== "string") return null;
  const answer = message.documentGroundedAnswer;
  if (!isDocumentGroundedAnswer(answer)) return null;
  const feedback = isRecord(message.documentFeedback)
    ? message.documentFeedback as DocumentFeedbackState
    : null;
  return { messageId: message.id, answer: withDocumentAnswerOrigin(answer), feedback };
}

export function documentAnswerCopyText(answer: DocumentGroundedAnswer): string {
  const failureText = documentAnswerFailureText(answer);
  if (failureText) return failureText;
  if (answer.answer_text) return answer.answer_text;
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
