import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { isControlledExcerptPublication, documentAnswerEnvelopeFromMessage, documentAnswerCopyText } from "./document-grounded-chat";
import { groupEvidenceForDisplay } from "./evidence-display-groups";
import { FIGURE_TEXT_NOTICE, recognitionCore, recognitionDisplayNotes, recognitionLabel, recognitionNote } from "./evidence-recognition";
import type { ControlledLimitedExplanationPublication } from "./document-grounded-chat";
import type { EvidenceRecognition } from "./evidence-recognition";

const publication: ControlledLimitedExplanationPublication & { evidence_status_by_source_ref: Record<string, EvidenceRecognition> } = JSON.parse(readFileSync("../backend/tests/fixtures/chat_program_recognition_publication.json", "utf8"));
const paragraph = JSON.parse(readFileSync("../backend/tests/fixtures/chat_program_recognition_paragraph.json", "utf8"));
assert.ok(isControlledExcerptPublication(paragraph));
const paragraphEnvelope = documentAnswerEnvelopeFromMessage({ id: "p", role: "assistant", content: paragraph.body_markdown,
  controlledExcerptMessageId: "p", controlledExcerptPublication: structuredClone(paragraph) });
assert.ok(paragraphEnvelope);
assert.equal(documentAnswerCopyText(paragraphEnvelope.answer), paragraph.body_markdown);
assert.ok(paragraph.body_markdown.endsWith(recognitionNote(paragraph.evidence_status_by_source_ref, paragraph.excerpts)));
const paragraphRef = paragraph.excerpts[0].source_ref;
const paragraphStatuses = paragraph.evidence_status_by_source_ref;
assert.ok(paragraphStatuses);
const repeatedScan = { [paragraphRef]: paragraphStatuses[paragraphRef], "second-scan": paragraphStatuses[paragraphRef] };
const repeatedExcerpts = [...paragraph.excerpts, { source_ref: "second-scan" }];
assert.equal(recognitionNote(repeatedScan, repeatedExcerpts).match(/MinerU/g)?.length, 2);
assert.deepEqual(recognitionDisplayNotes(repeatedScan, repeatedExcerpts), [
  "内容据原件整理，使用时请对照原文。",
  "部分原文由扫描识别得到，请对照原件核对。",
]);
for (const mutation of ["human", "scope", "chunk", "content", "table"]) {
  const copy: Record<string, any> = structuredClone(paragraph);
  const snap = Object.values(copy.evidence_status_by_source_ref)[0] as Record<string, any>;
  if (mutation === "human") snap.human_review = "verified";
  if (mutation === "scope") snap.scope.parse_run_id = "other";
  if (mutation === "chunk") snap.scope.chunk_id = "other";
  if (mutation === "content") snap.scope.content_hash = "other";
  if (mutation === "table") copy.excerpts[0].source_type = "table_row";
  assert.equal(isControlledExcerptPublication(copy), false);
}
assert.ok(isControlledExcerptPublication(publication));
const before = JSON.stringify(publication);
const body = `资料解释\n\n${publication.segments.map((s: { text: string }) => s.text).join("\n\n")}\n\n固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。`;
assert.equal(publication.body_markdown, body + recognitionNote(publication.evidence_status_by_source_ref));
const message = { id: "m", controlledExcerptMessageId: "m", role: "assistant", content: publication.body_markdown, controlledExcerptPublication: publication };
const replay = documentAnswerEnvelopeFromMessage(JSON.parse(JSON.stringify(message)));
assert.ok(replay);
assert.equal(documentAnswerCopyText(replay.answer), publication.body_markdown);
assert.equal(JSON.stringify(publication), before);
assert.equal(groupEvidenceForDisplay(publication)[0].rows[0].recognition?.human_review, "unknown");
const core = recognitionCore(publication)!;
delete core.evidence_status_by_source_ref;
core.body_markdown = body;
assert.ok(isControlledExcerptPublication(core));
assert.equal(recognitionLabel(), "该历史记录未保存人工核验状态");
for (const mutation of ["human", "scope", "missing", "crossRow"]) {
  const copy: Record<string, any> = structuredClone(publication);
  const snap = Object.values(copy.evidence_status_by_source_ref)[0] as Record<string, any>;
  if (mutation === "human") snap.human_review = "verified";
  if (mutation === "scope") snap.scope.parse_run_id = "newer-version";
  if (mutation === "missing") delete copy.evidence_status_by_source_ref;
  if (mutation === "crossRow") snap.scope.row_id = "different-row";
  assert.equal(isControlledExcerptPublication(copy), false);
}
const duplicate = structuredClone(publication);
const other = { ...duplicate.excerpts[0], source_ref: "another-ref" };
duplicate.excerpts.push(other);
duplicate.evidence_status_by_source_ref[other.source_ref] = structuredClone(Object.values(duplicate.evidence_status_by_source_ref)[0]);
duplicate.evidence_status_by_source_ref[other.source_ref].issue_codes = ["different-limitation"];
assert.equal(groupEvidenceForDisplay(duplicate)[0].rows.length, 2, "row-local limitations cannot be merged away");
// Exact Host output, kept current by backend test_deep_retrieval_figure_text.
const figure = JSON.parse(readFileSync("../backend/tests/fixtures/chat_figure_text_publication.json", "utf8"));
const figurePublication = figure.publication;
assert.ok(isControlledExcerptPublication(structuredClone(figurePublication)), "figure text publication is accepted");
const figureNote = recognitionNote(figurePublication.evidence_status_by_source_ref, figurePublication.excerpts);
assert.ok(figurePublication.body_markdown.endsWith(figureNote), "frontend note equals the Host-rendered note");
assert.ok(figureNote.includes("引用 1：图中文字，请对照原图；不包含图中连线或路径。"));
for (const mutation of ["human", "notice", "node", "type", "structure"]) {
  const copy: Record<string, any> = structuredClone(figurePublication);
  const snap = Object.values(copy.evidence_status_by_source_ref)[0] as Record<string, any>;
  if (mutation === "human") snap.human_review = "verified";
  if (mutation === "notice") snap.notice = "图中文字：已人工核对。";
  if (mutation === "node") {
    copy.excerpts[0].structural_ref.node_id = "other-node";
    snap.scope = { node_id: "other-node" };
  }
  if (mutation === "type") copy.excerpts[0].source_type = "paragraph";
  if (mutation === "structure") copy.excerpts[0].structural_ref.text_only = false;
  assert.equal(isControlledExcerptPublication(copy), false, mutation);
}
const figureGroups = groupEvidenceForDisplay(figurePublication, [figure.display], figure.message_id);
assert.equal(figureGroups.length, 1);
assert.equal(figureGroups[0].organized, true, "figure text keeps the organized unit view");
assert.equal(figureGroups[0].rows[0].excerpt.source_type, "figure_text");
console.log("recognition version/replay/copy/grouping guards: passed");
