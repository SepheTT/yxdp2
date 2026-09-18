import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { toInitialMessages, type ApiChatMessage } from "./api";
import {
  composableEvidenceActionsEnvelopeFromMessage,
  controlledPublicationOutcome, controlledPublicationsOutcome,
  documentAnswerCopyText,
  documentAnswerEnvelopeFromMessage,
  documentInteractionModeForContextType,
  effectiveDocumentContext,
  isDocumentAnswerDataPart,
} from "./document-grounded-chat";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed += 1;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(error);
    failed += 1;
  }
}

const answer = {
  answer_status: "covered_by_approved_knowledge" as const,
  answer_markdown: "legacy markdown",
  knowledge_citations: [{
    item_id: "item-1",
    claim_text: "苯妥英钠过量时需进行心脏监测",
    source_refs: [{ source_key: "approved_1234567890abcdef1234567890abcdef", quote_text: "完整证据原文" }],
  }],
  raw_block_matches: [],
};

console.log("Document grounded chat adapter tests:");

test("ordinary chat messages never become document answer envelopes", () => {
  assert.equal(documentAnswerEnvelopeFromMessage({ id: "m1", content: "普通回答" }), null);
});

test("persisted document answer uses the backend message id", () => {
  const envelope = documentAnswerEnvelopeFromMessage({ id: "backend-message-1", documentGroundedAnswer: answer });
  assert.equal(envelope?.messageId, "backend-message-1");
  assert.equal(envelope?.answer.knowledge_citations[0].item_id, "item-1");
});

test("persisted controlled excerpt uses its exact committed message identity", () => {
  const publication = {
    schema_version: "document-source-excerpt-publication/v2",
    template_version: "document-source-excerpt-literal-markdown/v2",
    mode: "controlled_full_unit_excerpt",
    status: "published",
    body_markdown: "literal body",
    rendered_body_hash: `sha256:${"1".repeat(64)}`,
    document: {
      document_id: "doc-1",
      document_title: "source.txt",
      parse_run_id: "parse-1",
      projection_id: "projection-1",
      source_file_id: "file-1",
      source_file_sha256: `sha256:${"2".repeat(64)}`,
      document_ir_hash: `sha256:${"3".repeat(64)}`,
    },
    excerpts: [{
      unit_ref: "unit-1",
      source_ref: `sha256:${"4".repeat(64)}`,
      chunk_id: "chunk-1",
      source_unit_id: "source-unit-1",
      page_no: 1,
      locator: "page:1;segment:1",
      text: "Do not stop treatment.",
      content_hash: `sha256:${"5".repeat(64)}`,
      context_completeness: "not_evaluated",
    }],
    sources: [{
      source_ref: `sha256:${"4".repeat(64)}`,
      document_id: "doc-1",
      document_title: "source.txt",
      parse_run_id: "parse-1",
      projection_id: "projection-1",
      page_no: 1,
      locator: "page:1;segment:1",
      content_hash: `sha256:${"5".repeat(64)}`,
    }],
    medical_support: "not_evaluated",
    answer_completeness: "not_evaluated",
    patient_applicability: "not_evaluated",
    publication_hash: `sha256:${"6".repeat(64)}`,
  };
  const envelope = documentAnswerEnvelopeFromMessage({
    id: "persisted-final-message",
    role: "assistant",
    content: publication.body_markdown,
    controlledExcerptMessageId: "persisted-final-message",
    controlledExcerptPublication: publication,
  });

  assert.equal(envelope?.messageId, "persisted-final-message");
  assert.deepEqual(envelope?.answer.publication, publication);
  assert.equal(envelope?.answer.answerability, "not_evaluated");
  const evidenceDisplay = [{ schema_version: "chat-evidence-display/v1", message_id: "persisted-final-message",
    publication_hash: publication.publication_hash, groups: [] }];
  const message = { id: "persisted-final-message", role: "assistant", content: publication.body_markdown,
    controlledExcerptMessageId: "persisted-final-message", controlledExcerptPublication: publication,
    controlledExcerptPublications: [publication], evidenceDisplay } as unknown as ApiChatMessage;
  for (const hydrated of [message, toInitialMessages([message])[0], toInitialMessages(JSON.parse(JSON.stringify([message])))[0]]) {
    assert.deepEqual(documentAnswerEnvelopeFromMessage(hydrated)?.evidenceDisplay, evidenceDisplay);
    assert.deepEqual(composableEvidenceActionsEnvelopeFromMessage(hydrated)?.evidenceDisplay, evidenceDisplay);
  }
  assert.deepEqual(envelope?.answer.knowledge_citations, []);

  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "temporary-stream-message",
    content: publication.body_markdown,
    controlledExcerptMessageId: "persisted-final-message",
    controlledExcerptPublication: publication,
  }), null, "a publication cannot bind to a temporary or different message id");
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "persisted-final-message",
    content: "late response from another turn",
    controlledExcerptMessageId: "persisted-final-message",
    controlledExcerptPublication: publication,
  }), null, "message text must be the exact committed publication body");
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "persisted-final-message",
    content: publication.body_markdown,
    controlledExcerptMessageId: "persisted-final-message",
    controlledExcerptPublication: {
      ...publication,
      sources: [{ ...publication.sources[0], source_ref: `sha256:${"9".repeat(64)}` }],
    },
  }), null, "publication sources must align with excerpts in the same order");
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "persisted-final-message",
    content: publication.body_markdown,
    controlledExcerptMessageId: "persisted-final-message",
    controlledExcerptPublication: {
      ...publication,
      template_version: "document-source-excerpt-literal-markdown/v3",
    },
  }), null, "excerpt publication and template versions cannot be crossed");
});

test("persisted limited explanation is hydrated only from the committed version", () => {
  const sourceRef = `sha256:${"7".repeat(64)}`;
  const publication = {
    schema_version: "document-source-limited-explanation-publication/v1",
    template_version: "document-source-limited-explanation-plain/v1",
    mode: "controlled_limited_source_explanation",
    status: "published",
    body_markdown: "资料解释\n\n固定解释。",
    rendered_body_hash: `sha256:${"1".repeat(64)}`,
    document: {
      document_id: "doc-1", document_title: "source.txt",
      parse_run_id: "parse-1", projection_id: "projection-1",
      source_file_id: "file-1", source_file_sha256: `sha256:${"2".repeat(64)}`,
      document_ir_hash: `sha256:${"3".repeat(64)}`,
    },
    segments: [{ segment_id: "segment-1", text: "固定解释。", evidence_source_refs: [sourceRef] }],
    excerpts: [{
      unit_ref: "unit-1", source_ref: sourceRef, chunk_id: "chunk-1",
      source_unit_id: "source-unit-1", page_no: 1, locator: "page:1;segment:1",
      text: "完整原文。", content_hash: `sha256:${"5".repeat(64)}`,
      context_completeness: "not_evaluated",
    }],
    sources: [{
      source_ref: sourceRef, document_id: "doc-1", document_title: "source.txt",
      parse_run_id: "parse-1", projection_id: "projection-1", page_no: 1,
      locator: "page:1;segment:1", content_hash: `sha256:${"5".repeat(64)}`,
    }],
    review: {
      reviewer_kind: "same_route_structured_support_review",
      candidate_hash: `sha256:${"8".repeat(64)}`,
      coverage: "complete",
      segment_reviews: [{
        segment_id: "segment-1", verdict: "supported", evidence_unit_refs: ["unit-1"],
      }],
      medical_applicability_checked: false,
    },
    medical_support: "not_evaluated",
    answer_completeness: "limited_source_scope_reviewed",
    patient_applicability: "not_evaluated",
    publication_hash: `sha256:${"6".repeat(64)}`,
  };
  const message = {
    id: "explanation-message", content: publication.body_markdown,
    controlledExcerptMessageId: "explanation-message",
    controlledExcerptPublication: publication,
  };
  const envelope = documentAnswerEnvelopeFromMessage(message);
  assert.equal(envelope?.answer.publication?.mode, "controlled_limited_source_explanation");
  assert.equal(documentAnswerEnvelopeFromMessage({ ...message, content: "late replacement" }), null);
});

test("isolated-review publication v2 is hydrated from the committed message", () => {
  const sourceRef = `sha256:${"7".repeat(64)}`;
  const publication = {
    schema_version: "document-source-limited-explanation-publication/v2",
    template_version: "document-source-limited-explanation-plain/v2",
    mode: "controlled_limited_source_explanation",
    status: "published",
    body_markdown: "资料解释\n\n固定解释。",
    rendered_body_hash: `sha256:${"1".repeat(64)}`,
    document: {
      document_id: "doc-1", document_title: "source.txt",
      parse_run_id: "parse-1", projection_id: "projection-1",
      source_file_id: "file-1", source_file_sha256: `sha256:${"2".repeat(64)}`,
      document_ir_hash: `sha256:${"3".repeat(64)}`,
    },
    segments: [{ segment_id: "segment-1", text: "固定解释。", evidence_source_refs: [sourceRef] }],
    excerpts: [{
      unit_ref: "unit-1", source_ref: sourceRef, chunk_id: "chunk-1",
      source_unit_id: "source-unit-1", page_no: 1, locator: "page:1;segment:1",
      text: "完整原文。", content_hash: `sha256:${"5".repeat(64)}`,
      context_completeness: "not_evaluated",
    }],
    sources: [{
      source_ref: sourceRef, document_id: "doc-1", document_title: "source.txt",
      parse_run_id: "parse-1", projection_id: "projection-1", page_no: 1,
      locator: "page:1;segment:1", content_hash: `sha256:${"5".repeat(64)}`,
    }],
    review: {
      schema_version: "document-source-limited-explanation-review/v2",
      reviewer_kind: "isolated_same_route_semantic_review",
      candidate_hash: `sha256:${"8".repeat(64)}`,
      evidence_hash: `sha256:${"9".repeat(64)}`,
      source_integrity: "host_revalidated",
      support_assessment: "complete",
      task_completeness: "complete",
      applicability_boundary: "within_source_scope",
      segment_reviews: [{
        segment_id: "segment-1", verdict: "supported", evidence_unit_refs: ["unit-1"],
      }],
      medical_applicability_checked: false,
      review_hash: `sha256:${"a".repeat(64)}`,
    },
    medical_support: "not_evaluated",
    answer_completeness: "limited_source_scope_reviewed",
    patient_applicability: "not_evaluated",
    publication_hash: `sha256:${"6".repeat(64)}`,
  };
  const message = {
    id: "isolated-explanation-message", content: publication.body_markdown,
    controlledExcerptMessageId: "isolated-explanation-message",
    controlledExcerptPublication: publication,
  };
  assert.equal(
    documentAnswerEnvelopeFromMessage(message)?.answer.publication?.schema_version,
    "document-source-limited-explanation-publication/v2",
  );
});

test("workset review v3 publications hydrate exact single and multi-document versions", () => {
  const document = (suffix: string) => ({
    document_id: `doc-${suffix}`, document_title: `source-${suffix}.txt`,
    parse_run_id: `parse-${suffix}`, projection_id: `projection-${suffix}`,
    source_file_id: `file-${suffix}`, source_file_sha256: `sha256:${suffix.repeat(64)}`,
    document_ir_hash: `sha256:${suffix.toUpperCase().repeat(64)}`,
  });
  const excerpt = (suffix: string, owner?: ReturnType<typeof document>) => ({
    unit_ref: `unit-${suffix}`, source_ref: `sha256:${suffix.repeat(64)}`,
    chunk_id: `chunk-${suffix}`, source_unit_id: `source-unit-${suffix}`,
    page_no: 1, locator: `page:1;segment:${suffix}`, text: `完整原文 ${suffix}`,
    content_hash: `sha256:${suffix.repeat(64)}`, context_completeness: "not_evaluated" as const,
    ...(owner ? { document: owner } : {}),
  });
  const source = (item: ReturnType<typeof excerpt>, owner: ReturnType<typeof document>) => ({
    source_ref: item.source_ref, document_id: owner.document_id,
    document_title: owner.document_title, parse_run_id: owner.parse_run_id,
    projection_id: owner.projection_id, page_no: item.page_no,
    locator: item.locator, content_hash: item.content_hash,
  });
  const docA = document("a");
  const unitA = excerpt("a");
  const review = (units: string[]) => ({
    schema_version: "document-source-limited-explanation-review/v3" as const,
    reviewer_kind: "isolated_same_route_semantic_review" as const,
    candidate_hash: "candidate", evidence_hash: "evidence",
    source_integrity: "host_revalidated" as const,
    support_assessment: "complete" as const, task_completeness: "complete" as const,
    applicability_boundary: "within_source_scope" as const,
    segment_reviews: [{ segment_id: "segment-1", verdict: "supported" as const, evidence_unit_refs: units }],
    medical_applicability_checked: false as const, review_hash: "review", review_context_hash: "context",
  });
  const base = {
    mode: "controlled_limited_source_explanation" as const, status: "published" as const,
    body_markdown: "资料解释\n\n受审解释。", rendered_body_hash: "rendered",
    segments: [{ segment_id: "segment-1", text: "受审解释。", evidence_source_refs: [unitA.source_ref] }],
    medical_support: "not_evaluated" as const,
    answer_completeness: "limited_source_scope_reviewed" as const,
    patient_applicability: "not_evaluated" as const, publication_hash: "publication",
  };
  const single = {
    ...base, schema_version: "document-source-limited-explanation-publication/v4" as const,
    template_version: "document-source-limited-explanation-plain/v2" as const,
    document: docA, excerpts: [unitA], sources: [source(unitA, docA)], review: review([unitA.unit_ref]),
  };
  const singleMessage = {
    id: "single-v4", content: single.body_markdown,
    controlledExcerptMessageId: "single-v4", controlledExcerptPublication: single,
  };
  assert.equal(documentAnswerEnvelopeFromMessage(singleMessage)?.answer.publication?.schema_version, single.schema_version);
  for (const [answer_support, task_completeness] of [["direct", "complete"], ["partial", "partial"]]) {
    const publication = { ...single, review: { ...single.review, answer_support, task_completeness } };
    assert.ok(documentAnswerEnvelopeFromMessage({ ...singleMessage, controlledExcerptPublication: publication }));
  }
  for (const [answer_support, task_completeness] of [["none", "complete"], ["unknown", "unknown"], ["partial", "complete"], ["direct", "partial"]]) {
    const publication = { ...single, review: { ...single.review, answer_support, task_completeness } };
    assert.equal(documentAnswerEnvelopeFromMessage({ ...singleMessage, controlledExcerptPublication: publication }), null);
  }

  const docB = document("b");
  const ownedA = excerpt("a", docA);
  const ownedB = excerpt("b", docB);
  const multi = {
    ...base, schema_version: "document-source-limited-explanation-publication/v5" as const,
    template_version: "document-source-limited-explanation-plain/v3" as const,
    documents: [docA, docB], excerpts: [ownedA, ownedB],
    sources: [source(ownedA, docA), source(ownedB, docB)],
    segments: [{ ...base.segments[0], evidence_source_refs: [ownedA.source_ref, ownedB.source_ref] }],
    review: review([ownedA.unit_ref, ownedB.unit_ref]),
  };
  const multiMessage = {
    id: "multi-v5", content: multi.body_markdown,
    controlledExcerptMessageId: "multi-v5", controlledExcerptPublication: multi,
  };
  assert.equal(documentAnswerEnvelopeFromMessage(multiMessage)?.answer.publication?.schema_version, multi.schema_version);
  const tableStructural = {
    unit_kind: "table_row" as const, table_id: "table-1", row_id: "row-2",
    cell_ids: ["cell-a", "cell-b"], paired_structure_kind: "html" as const,
    paired_structure_hash: `sha256:${"c".repeat(64)}`,
    structure_hydration_status: "exact" as const,
  };
  const medicalUnit = {
    ...unitA, source_type: "table_row" as const, structural_ref: tableStructural,
  };
  const medical = {
    ...base,
    schema_version: "document-source-limited-explanation-publication/v6" as const,
    template_version: "document-source-limited-explanation-plain/v4" as const,
    document: docA,
    excerpts: [medicalUnit],
    sources: [{ ...source(medicalUnit, docA), source_type: "table_row" as const, structural_ref: tableStructural }],
    review: review([medicalUnit.unit_ref]),
  };
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "medical-v6", content: medical.body_markdown,
    controlledExcerptMessageId: "medical-v6", controlledExcerptPublication: medical,
  })?.answer.publication?.schema_version, medical.schema_version);
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "medical-tampered", content: medical.body_markdown,
    controlledExcerptMessageId: "medical-tampered",
    controlledExcerptPublication: {
      ...medical, excerpts: [{ ...medicalUnit, structural_ref: { ...tableStructural, structure_hydration_status: "missing" } }],
    },
  }), null, "medical table rows require exact structural identity");
  assert.equal(documentAnswerEnvelopeFromMessage({
    ...singleMessage,
    controlledExcerptPublication: { ...single, review: { ...single.review, schema_version: "document-source-limited-explanation-review/v2" } },
  }), null, "v4 cannot silently accept the old review contract");

  const structuredTable = {
    ...tableStructural,
    table_context_binding: {
      schema_version: "document-table-row-context/v1" as const,
      rendered_text_hash: medicalUnit.content_hash,
      target_row_id: tableStructural.row_id,
      context_row_ids: ["row-group"],
      component_cell_ids: ["cell-group", ...tableStructural.cell_ids],
      linked_footnote_indices: [],
      relation_status: "position_only" as const,
    },
  };
  const structuredUnit = { ...medicalUnit, structural_ref: structuredTable };
  const structuredMedical = {
    ...medical,
    schema_version: "document-source-limited-explanation-publication/v8" as const,
    template_version: "document-source-limited-explanation-plain/v5" as const,
    excerpts: [structuredUnit],
    sources: [{ ...source(structuredUnit, docA), source_type: "table_row" as const, structural_ref: structuredTable }],
  };
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "medical-v8", content: structuredMedical.body_markdown,
    controlledExcerptMessageId: "medical-v8", controlledExcerptPublication: structuredMedical,
  })?.answer.publication?.schema_version, structuredMedical.schema_version);
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "medical-v8-tampered", content: structuredMedical.body_markdown,
    controlledExcerptMessageId: "medical-v8-tampered",
    controlledExcerptPublication: {
      ...structuredMedical,
      excerpts: [{
        ...structuredUnit,
        structural_ref: {
          ...structuredTable,
          table_context_binding: {
            ...structuredTable.table_context_binding,
            rendered_text_hash: `sha256:${"9".repeat(64)}`,
          },
        },
      }],
    },
  }), null, "v8 table context hash must bind the displayed source text");
});

test("live data part requires an explicit backend message id", () => {
  assert.equal(isDocumentAnswerDataPart({ type: "document-grounded-answer", payload: answer }), false);
  assert.equal(isDocumentAnswerDataPart({ type: "document-grounded-answer", message_id: "backend-message-2", ...answer }), true);
});

test("copy text preserves both reviewed conclusion and verified source", () => {
  const text = documentAnswerCopyText(answer);
  assert.ok(text.includes("苯妥英钠过量时需进行心脏监测"));
  assert.ok(text.includes("完整证据原文"));
});

test("contract validation failure is never copied as document not found", () => {
  const text = documentAnswerCopyText({
    answer_status: "evidence_validation_failed",
    decision_status: "contract_invalid",
    knowledge_citations: [],
    raw_block_matches: [],
  });
  assert.ok(text.includes("证据引用校验未通过"));
  assert.equal(text.includes("未检索到足够依据"), false);
});

test("evidence review copies a review instruction instead of a conclusion", () => {
  const text = documentAnswerCopyText({
    answer_status: "evidence_review_required",
    answerability: "none",
    answer_text: "",
    knowledge_citations: [],
    raw_block_matches: [],
  });
  assert.ok(text.includes("相关文献原文"));
  assert.ok(text.includes("核对相关节选"));
});

test("source-only document sessions keep the document answer rendering path", () => {
  assert.equal(documentInteractionModeForContextType("document_source_qa"), "single_document_source");
  assert.equal(documentInteractionModeForContextType("distilled_document_validation"), "single_document_validation");
  assert.equal(documentInteractionModeForContextType("distilled_document_set_qa"), "multi_document_qa");
  assert.equal(documentInteractionModeForContextType("ordinary_chat"), "none");
});

test("direct controlled sessions recover page context from the active frozen contract", () => {
  const controlled = effectiveDocumentContext(null, {
    mode: "controlled_document_evidence_delivery",
    state: "active",
    document_context: {
      context_type: "document_source_qa",
      document_title: "trial-a.txt",
      controlled_excerpt_publication: { mode: "controlled_full_unit_excerpt" },
    },
  });
  assert.equal(controlled?.context_type, "document_source_qa");
  assert.equal(controlled?.document_title, "trial-a.txt");

  const legacy = { context_type: "distilled_document_validation" };
  assert.deepEqual(
    effectiveDocumentContext(JSON.stringify(legacy), { mode: "other", state: "active" }),
    legacy,
  );
  assert.equal(
    effectiveDocumentContext(null, {
      mode: "controlled_document_evidence_delivery",
      state: "paused",
      document_context: { context_type: "document_source_qa" },
    }),
    null,
  );
});

test("multi-document answers preserve document and version grouping", () => {
  const multi = {
    answer_status: "covered_by_approved_multi_document_knowledge" as const,
    knowledge_citations: [],
    raw_block_matches: [],
    document_groups: [{
      document_title: "指南 A",
      version_number: 2,
      knowledge_citations: [{
        item_id: "item-a",
        claim_text: "结论 A",
        source_refs: [{ source_key: "approved_a", quote_text: "原文 A" }],
      }],
    }],
  };
  const envelope = documentAnswerEnvelopeFromMessage({ id: "multi-message", documentGroundedAnswer: multi });
  assert.equal(envelope?.answer.answer_status, "covered_by_approved_multi_document_knowledge");
  const text = documentAnswerCopyText(multi);
  assert.ok(text.includes("指南 A · v2"));
  assert.ok(text.includes("原文 A"));
});

test("reviewer page no longer contains the global latest-message feedback footer", () => {
  const here = fileURLToPath(new URL(".", import.meta.url));
  const page = readFileSync(`${here}/../app/(reviewer)/chat/[sessionId]/page.tsx`, "utf8");
  const api = readFileSync(`${here}/api.ts`, "utf8");
  assert.equal(page.includes('"latest"'), false);
  assert.equal(page.includes("submitDocumentChatFeedback"), false);
  assert.equal(api.includes("submitDocumentChatFeedback"), false);
  assert.equal(page.includes("谢谢，已确认当前回答"), false);
});

test("controlled evidence publications retain per-message feedback and export controls", () => {
  const here = fileURLToPath(new URL(".", import.meta.url));
  const chatView = readFileSync(`${here}/../components/chat/ChatView.tsx`, "utf8");
  assert.match(
    chatView,
    /documentFeedbackEnabled=\{\s*documentInteractionMode === "single_document_validation"\s*\|\| controlledEvidence\s*\}/,
  );
});

test("every modern V2 status survives the persisted-message type guard", () => {
  const statuses = [
    "answered",
    "partial",
    "needs_clarification",
    "evidence_conflict",
    "possible_distillation_gap",
    "evidence_review_required",
    "not_found_in_document",
    "not_found_in_selected_documents",
    "evidence_validation_failed",
  ] as const;
  for (const answer_status of statuses) {
    const envelope = documentAnswerEnvelopeFromMessage({
      id: `m-${answer_status}`,
      documentGroundedAnswer: {
        contract_version: "default_agent_kb_decision_v2",
        decision_status: "ok",
        answer_status,
        knowledge_citations: [],
        raw_block_matches: [],
      },
    });
    assert.equal(envelope?.answer.answer_status, answer_status);
  }
});

test("a V2 source ref carries its validated excerpt and owning document", () => {
  const envelope = documentAnswerEnvelopeFromMessage({
    id: "m-owner",
    documentGroundedAnswer: {
      contract_version: "default_agent_kb_decision_v2",
      decision_status: "ok",
      answerability: "direct",
      answer_status: "answered",
      answer_text: "伏立康唑是治疗 ICA 的首选药物",
      evidence_tier: "approved_knowledge",
      knowledge_citations: [{
        item_id: "item-9",
        claim_text: "伏立康唑是治疗 ICA 的首选药物",
        source_refs: [{
          source_key: "approved_abc",
          document_id: "doc_52a1fa2e",
          document_title: "颅内曲霉菌病诊治中国专家共识",
          quote_text: "整段原文：伏立康唑是治疗 ICA 的首选药物。",
          quote_hash: "sha256:test",
          matched_excerpt: "伏立康唑是治疗 ICA 的首选药物",
        }],
      }],
      raw_block_matches: [{
        source_key: "raw_abc",
        document_id: "doc_52a1fa2e",
        source_bucket: "document_source",
        quote_text: "整段原文快照。",
        matched_excerpt: "整段原文快照",
        raw_text_hash: "sha256:snapshot",
      }],
    },
  });
  const ref = envelope?.answer.knowledge_citations[0].source_refs[0];
  assert.equal(ref?.matched_excerpt, "伏立康唑是治疗 ICA 的首选药物");
  assert.equal(ref?.document_id, "doc_52a1fa2e");
  assert.equal(envelope?.answer.raw_block_matches[0].document_id, "doc_52a1fa2e");
});

test("a modern direct answer copies its answer text, not the not-found copy", () => {
  const text = documentAnswerCopyText({
    contract_version: "default_agent_kb_decision_v2",
    decision_status: "ok",
    answerability: "direct",
    answer_status: "answered",
    answer_text: "伏立康唑是治疗 ICA 的首选药物",
    knowledge_citations: [],
    raw_block_matches: [],
  });
  assert.equal(text, "伏立康唑是治疗 ICA 的首选药物");
  assert.equal(text.includes("未检索到足够依据"), false);
});

test("persisted model-general answers keep their distinct origin", () => {
  const envelope = documentAnswerEnvelopeFromMessage({
    id: "m-model-general",
    documentGroundedAnswer: {
      answer_status: "model_general_answer",
      answer_origin: "model_general_knowledge",
      answer_text: "模型通用知识回答",
      evidence_tier: "none",
      knowledge_citations: [],
      raw_block_matches: [],
      limitations: ["model_general_knowledge", "not_verified_by_document"],
    },
  });
  assert.equal(envelope?.answer.answer_origin, "model_general_knowledge");
  assert.deepEqual(envelope?.answer.knowledge_citations, []);
  assert.ok(documentAnswerCopyText(envelope!.answer).startsWith("模型参考回答（未经知识库文献验证）"));
});

test("mixed ordinary and QFO messages keep their body while exposing evidence actions", () => {
  const publication = {
    schema_version: "document-source-excerpt-publication/v2",
    template_version: "document-source-excerpt-literal-markdown/v2",
    mode: "controlled_full_unit_excerpt",
    status: "published",
    body_markdown: "原文一",
    rendered_body_hash: `sha256:${"2".repeat(64)}`,
    publication_hash: `sha256:${"1".repeat(64)}`,
    document: {
      document_id: "doc-1", document_title: "source.txt", parse_run_id: "parse-1",
      projection_id: "projection-1", source_file_id: "file-1",
      source_file_sha256: `sha256:${"3".repeat(64)}`,
      document_ir_hash: `sha256:${"4".repeat(64)}`,
    },
    medical_support: "not_evaluated",
    answer_completeness: "not_evaluated",
    patient_applicability: "not_evaluated",
    excerpts: [{
      unit_ref: "unit-1", source_ref: `sha256:${"5".repeat(64)}`,
      chunk_id: "chunk-1", source_unit_id: "source-unit-1", page_no: 1,
      locator: "page:1", text: "原文一", content_hash: `sha256:${"6".repeat(64)}`,
      context_completeness: "not_evaluated",
    }],
    sources: [{
      source_ref: `sha256:${"5".repeat(64)}`, document_id: "doc-1",
      document_title: "source.txt", parse_run_id: "parse-1", projection_id: "projection-1",
      page_no: 1, locator: "page:1", content_hash: `sha256:${"6".repeat(64)}`,
    }],
  };
  const envelope = composableEvidenceActionsEnvelopeFromMessage({
    id: "mixed-1",
    content: "## 其他任务结果\n\n会议邀请\n\n## 资料结果\n\n原文一",
    controlledExcerptMessageId: "mixed-1",
    controlledExcerptPublications: [publication],
    documentFeedback: { reaction: "up", status: "active" },
  });
  assert.equal(envelope?.answer.answer_text?.includes("会议邀请"), true);
  assert.equal(envelope?.answer.publication?.publication_hash, publication.publication_hash);
  assert.equal(envelope?.feedback?.reaction, "up");
  assert.equal(documentAnswerEnvelopeFromMessage({
    id: "mixed-1",
    content: "会议邀请和原文一",
    controlledExcerptMessageId: "mixed-1",
    controlledExcerptPublication: publication,
    controlledExcerptPublications: [publication],
  }), null);
});

test("publication and multiple-publication statuses do not assert an answer or whole-source absence", () => {
  const excerpt = { status: "published", mode: "controlled_full_unit_excerpt" } as any;
  const direct = { status: "published", review: { answer_support: "direct" } } as any;
  assert.equal(controlledPublicationOutcome(excerpt), "excerpt_only");
  assert.equal(controlledPublicationOutcome({ status: "no_qualified_excerpt" } as any), "insufficient_evidence");
  assert.equal(controlledPublicationsOutcome([excerpt, excerpt]), "excerpt_only");
  assert.equal(controlledPublicationsOutcome([direct, { status: "retrieval_failed" } as any]), "partial");
  assert.equal(controlledPublicationsOutcome([excerpt, { status: "no_qualified_excerpt" } as any]), "insufficient_evidence");
  assert.equal(controlledPublicationsOutcome([direct], "partial"), "partial");
  assert.equal(controlledPublicationsOutcome([excerpt], "answered"), "excerpt_only");
  assert.equal(controlledPublicationsOutcome([{ status: "clarification_required" } as any]), "needs_clarification");
});

if (failed > 0) process.exit(1);
console.log(`${passed} passed, ${failed} failed`);
