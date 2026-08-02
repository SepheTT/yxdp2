import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import {
  documentAnswerCopyText,
  documentAnswerEnvelopeFromMessage,
  documentInteractionModeForContextType,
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

test("source-only document sessions keep the document answer rendering path", () => {
  assert.equal(documentInteractionModeForContextType("document_source_qa"), "single_document_source");
  assert.equal(documentInteractionModeForContextType("distilled_document_validation"), "single_document_validation");
  assert.equal(documentInteractionModeForContextType("distilled_document_set_qa"), "multi_document_qa");
  assert.equal(documentInteractionModeForContextType("ordinary_chat"), "none");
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

if (failed > 0) process.exit(1);
console.log(`${passed} passed, ${failed} failed`);
