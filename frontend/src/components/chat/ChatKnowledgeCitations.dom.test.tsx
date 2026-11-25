import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import "./entry-audit-test-support";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import type { KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";

const { render, screen, within, cleanup, fireEvent } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { MessageBubble } = require("./ChatView") as typeof import("./ChatView");

const grounding: KnowledgeGrounding = {
  status: "used",
  scope: "fixture",
  sources: [1, 2, 3].map(number => ({
    source_ref: `source-${number}`, source_kind: "kb", document_id: "same-document",
    document_name: "合成指导说明", page_no: number, locator_kind: "page",
    excerpt: `第 ${number} 条原文内容。`, usage: "citation",
  })),
};
const owner: KnowledgeSourceOwner = { runtime: "chat", sessionId: "session", messageId: "message" };

function show(content: string, options: { fast?: boolean; owner?: KnowledgeSourceOwner; sourceExcerpt?: string } = {}) {
  return render(<MessageBubble
    message={{ id: "message", role: "assistant", content }}
    artifactPanelState={{ isOpen: false }} sessionId="session"
    knowledgeGrounding={options.sourceExcerpt === undefined ? grounding : {
      ...grounding, sources: grounding.sources.map((source, index) => index === 0 ? {...source, excerpt:options.sourceExcerpt} : source),
    }} knowledgeSourceOwner={options.owner}
    kbFastAnswer={options.fast ? {
      answerMode: "fast_answer", status: "succeeded", rawStatus: "succeeded", selectedDocumentIds: [], selectedCollectionIds: [],
    } : null}
  />);
}

afterEach(cleanup);

test("ordinary KB answer renders all bound excerpts inline and omits the footer", () => {
  show("第一句 [1]，第二句 [2]，第三句 [3]。", { owner });
  const citations = screen.getAllByTestId("pi-inline-citation");
  assert.equal(citations.length, 3);
  assert.equal(screen.queryByTestId("answer-sources"), null);
  fireEvent.click(citations[1]);
  const detail = within(screen.getByTestId("inline-citation-excerpt"));
  assert.ok(detail.getByText("第 2 条原文内容。"));
  assert.ok(detail.getByText("合成指导说明 · 第 2 页"));
  assert.ok(detail.getByRole("button", { name: "查看文件" }));
  assert.equal(screen.queryByText(/application\/octet-stream/), null);
});

test("citation preview hides a list marker and keeps a signed value", () => {
  const view = show("合成说明 [1]", {owner, sourceExcerpt:"- 来自原文的说明"});
  fireEvent.click(screen.getByTestId("pi-inline-citation"));
  assert.equal(screen.getByTestId("inline-citation-excerpt").querySelector("blockquote")?.textContent, "来自原文的说明");
  view.unmount();
  show("合成说明 [1]", {owner, sourceExcerpt:"- 2 mmol/L"});
  fireEvent.click(screen.getByTestId("pi-inline-citation"));
  assert.equal(screen.getByTestId("inline-citation-excerpt").querySelector("blockquote")?.textContent, "- 2 mmol/L");
});

test("a fast answer without inline references keeps all three sources available", () => {
  show("第一句没有标号。这里的 `[1]` 是代码，[*[2]*](#fixture) 是链接。", { fast: true, owner });
  assert.equal(screen.queryByTestId("pi-inline-citation"), null);
  const footer = within(screen.getByTestId("answer-sources"));
  assert.equal(footer.getAllByTestId("answer-source-chip").length, 3);
  fireEvent.click(footer.getByRole("button", { name: /查看引用 3/ }));
  const detail = within(screen.getByTestId("answer-source-detail"));
  assert.ok(detail.getByText("第 3 条原文内容。"));
  assert.ok(detail.getByRole("button", { name: "查看文件" }));
});

test("partially cited answers keep the remaining sources and never offer file access without an owner", () => {
  show("第一句 [1]。", { fast: true });
  const footer = within(screen.getByTestId("answer-sources"));
  assert.equal(footer.getAllByTestId("answer-source-chip").length, 2);
  assert.equal(footer.queryByRole("button", { name: /查看引用 1/ }), null);
  fireEvent.click(footer.getByRole("button", { name: /查看引用 2/ }));
  const fallback = within(screen.getByTestId("answer-source-detail"));
  assert.ok(fallback.getByText("第 2 条原文内容。"));
  assert.equal(fallback.queryByRole("button", { name: "查看文件" }), null);
  fireEvent.keyDown(screen.getByTestId("answer-source-detail"), { key: "Escape" });
  fireEvent.click(screen.getByTestId("pi-inline-citation"));
  const inline = within(screen.getByTestId("inline-citation-excerpt"));
  assert.ok(inline.getByText("第 1 条原文内容。"));
  assert.equal(inline.queryByRole("button", { name: "查看文件" }), null);
});
