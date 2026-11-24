import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { setRole } from "./entry-audit-test-support";
import { isControlledExcerptPublication, type DocumentAnswerEnvelope } from "@/lib/document-grounded-chat";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/chat/s" });
for (const [key, value] of Object.entries({window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window)})) {
  Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
}
Object.defineProperty(globalThis, "localStorage", {value: {getItem: () => null}, configurable: true});
async function main() {
  const { render, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const { DocumentGroundedAnswerCard } = await import("./DocumentGroundedAnswer");
  const { ComposerVerificationControl } = await import("./ComposerVerificationControl");
  setRole("member");
  const scope = render(<ComposerVerificationControl mode="enhanced" onChange={() => {}}/>);
  assert.equal(scope.queryByRole("checkbox"), null);
  fireEvent.click(scope.getByRole("button", {name: /^回答方式/}));
  assert.equal(scope.getByRole("button", {name: /^尝试再核对/}).getAttribute("aria-pressed"), "true");
  cleanup();
  const metadata = {match_label: "通用名一致", package_version: "test-v1", data_license: "测试授权",
    label_id: "1", section: "药物相互作用", item_no: 0, sqlite_sha256: "a".repeat(64)};
  const document = {document_id: "label:test-v1:1", document_title: "甲药片（某甲公司，H00000001）",
    source_type: "label_package", package_version: "test-v1", sqlite_sha256: "a".repeat(64),
    data_license: "测试授权", source: "合成数据"};
  const excerpt = {unit_ref: "unit:1", source_ref: `sha256:${"b".repeat(64)}`, chunk_id: "item:1", source_unit_id: "item:1",
    page_no: null, locator: "【药物相互作用】 · 第 1 条", text: "合成原文", content_hash: `sha256:${"c".repeat(64)}`,
    context_completeness: "not_evaluated", source_type: "label_package", source_metadata: metadata, document};
  const source = {source_ref: excerpt.source_ref, document_id: document.document_id, document_title: document.document_title,
    page_no: null, locator: excerpt.locator, content_hash: excerpt.content_hash, source_type: "label_package", source_metadata: metadata};
  const publication = {schema_version: "document-source-excerpt-publication/v6", template_version: "document-source-excerpt-literal-markdown/v6",
    mode: "controlled_full_unit_excerpt", status: "published", body_markdown: "合成原文", rendered_body_hash: `sha256:${"d".repeat(64)}`,
    publication_hash: `sha256:${"e".repeat(64)}`, document, excerpts: [excerpt], sources: [source], medical_support: "not_evaluated",
    answer_completeness: "not_evaluated", patient_applicability: "not_evaluated"};
  assert.equal(isControlledExcerptPublication(publication), true, "accept independent source identity without PDF fields");
  assert.equal(isControlledExcerptPublication({...publication, excerpts: [{...excerpt, page_no: 1}]}), false);
  assert.equal(isControlledExcerptPublication({...publication, sources: [{...source, source_metadata: {...metadata, package_version: "forged"}}]}), false);
  const envelope = {messageId: "m", publications: [publication], answer: {contract_version: "document-source-excerpt-answer/v1",
    answer_status: "answered", answerability: "not_evaluated", answer_text: "", answer_markdown: "合成原文",
    knowledge_citations: [], raw_block_matches: [], publication}} as unknown as DocumentAnswerEnvelope;
  Object.defineProperty(globalThis, "fetch", {configurable: true, value: async () => new Response(JSON.stringify({detail: "label_source_package_changed"}), {status: 409})});
  const view = render(<DocumentGroundedAnswerCard sessionId="s" feedbackEnabled={false} envelope={envelope}/>);
  assert.match(view.container.textContent || "", /甲药片.*某甲公司.*H00000001/);
  assert.match(view.container.textContent || "", /第 1 条/);
  assert.match(view.container.textContent || "", /通用名一致.*测试授权/);
  assert.doesNotMatch(view.container.textContent || "", /test-v1/);
  assert.equal(view.queryByText("技术详情"),null);
  assert.doesNotMatch(view.container.textContent || "", /第 null 页|第  页|页码待核/);
  fireEvent.click(view.getByRole("button", {name: "核对当前来源"}));
  await waitFor(() => assert.match(view.container.textContent || "", /说明书库版本已变/));
  cleanup();
  setRole("admin");
  const admin=render(<DocumentGroundedAnswerCard sessionId="s" feedbackEnabled={false} envelope={envelope}/>);
  assert.doesNotMatch(admin.container.textContent || "", /test-v1/);
  for (const summary of admin.getAllByText("技术详情")) {
    const details=summary.closest("details")!;
    details.open=true;
    fireEvent(details,new window.Event("toggle"));
  }
  assert.ok(admin.getByText("数据包 test-v1"));
  assert.match(admin.container.textContent || "", /通用名一致.*测试授权/);
  cleanup();
  console.log("Label enhanced evidence DOM: passed");
}
main().catch(error => { console.error(error); process.exitCode = 1; });
