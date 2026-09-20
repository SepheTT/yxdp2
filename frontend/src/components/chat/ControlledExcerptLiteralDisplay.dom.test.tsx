import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/chat/session-1",
});
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
for (const name of ["HTMLElement", "Element", "Node", "Event", "MutationObserver"]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

async function main() {
  const { cleanup, render, waitFor } = await import("@testing-library/react");
  const { DocumentGroundedAnswerCard } = await import("./DocumentGroundedAnswer");
  const { MarkdownRenderer } = await import("./MarkdownRenderer");

  const raw = "<!--不-->建议停药。\n<tag>文本</tag>\n[链接](https://example.test)\n![图](x)\n```\n# 标题\n> 引用\n- 列表";
  const publication = {
    schema_version: "document-source-excerpt-publication/v2" as const,
    template_version: "document-source-excerpt-literal-markdown/v2" as const,
    mode: "controlled_full_unit_excerpt" as const,
    status: "published",
    body_markdown: `已取得以下原文展示单元。\n\n\`\`\`\`\n${raw}\n\`\`\`\``,
    rendered_body_hash: `sha256:${"c".repeat(64)}`,
    document: {
      document_id: "doc-1",
      document_title: "测试资料.pdf",
      parse_run_id: "parse-1",
      projection_id: "projection-1",
      source_file_id: "file-1",
      source_file_sha256: `sha256:${"a".repeat(64)}`,
      document_ir_hash: `sha256:${"b".repeat(64)}`,
    },
    excerpts: [{
      unit_ref: "unit-1",
      source_ref: `sha256:${"d".repeat(64)}`,
      chunk_id: "chunk-1",
      source_unit_id: "source-1",
      page_no: 16,
      locator: "block:block-1:window:1",
      text: raw,
      content_hash: `sha256:${"e".repeat(64)}`,
      context_completeness: "not_evaluated" as const,
    }],
    sources: [{
      source_ref: `sha256:${"d".repeat(64)}`,
      document_id: "doc-1",
      document_title: "测试资料.pdf",
      parse_run_id: "parse-1",
      projection_id: "projection-1",
      page_no: 16,
      locator: "block:block-1:window:1",
      content_hash: `sha256:${"e".repeat(64)}`,
    }],
    medical_support: "not_evaluated" as const,
    answer_completeness: "not_evaluated" as const,
    patient_applicability: "not_evaluated" as const,
    publication_hash: `sha256:${"f".repeat(64)}`,
  };

  const structured = render(
    <DocumentGroundedAnswerCard
      sessionId="session-1"
      feedbackEnabled={false}
      envelope={{
        messageId: "message-1",
        answer: {
          contract_version: "document-source-excerpt-answer/v1",
          answer_status: "answered",
          answerability: "not_evaluated",
          answer_text: "",
          answer_markdown: publication.body_markdown,
          knowledge_citations: [],
          raw_block_matches: [],
          publication,
        },
      }}
    />,
  );
  const literal = structured.getByTestId("controlled-source-excerpt-text");
  const publicationNode = structured.getByTestId("controlled-source-excerpt-publication");
  const sourceUnit = structured.getByTestId("controlled-source-excerpt-unit");
  assert.equal(publicationNode.getAttribute("data-controlled-message-id"), "message-1");
  assert.equal(publicationNode.getAttribute("data-publication-hash"), publication.publication_hash);
  assert.equal(publicationNode.getAttribute("data-template-version"), publication.template_version);
  assert.equal(sourceUnit.getAttribute("data-source-ref"), publication.sources[0].source_ref);
  assert.equal(sourceUnit.getAttribute("data-document-id"), publication.document.document_id);
  assert.equal(sourceUnit.getAttribute("data-parse-run-id"), publication.document.parse_run_id);
  assert.equal(sourceUnit.getAttribute("data-projection-id"), publication.document.projection_id);
  assert.equal(sourceUnit.getAttribute("data-source-locator"), publication.sources[0].locator);
  assert.equal(literal.textContent, raw, "history/artifact view preserves every source character");
  assert.equal(literal.querySelector("tag"), null, "source tags are text, not DOM");
  assert.equal(literal.querySelector("a"), null, "source links are text, not links");
  assert.equal(literal.querySelector("img"), null, "source images are text, not images");
  assert.equal(literal.querySelector("blockquote"), null, "line markers remain literal");
  assert.equal(
    structured.getByText("返回资料").getAttribute("href"),
    "/library?category=my_files&file_id=file-1",
  );
  cleanup();

  const streamed = render(<MarkdownRenderer content={publication.body_markdown} />);
  await waitFor(() => {
    const pre = streamed.container.querySelector("pre");
    assert.ok(pre, "SSE markdown uses the actual code-block renderer");
    const visualLines = Array.from(pre.querySelectorAll("code > span.block"))
      .map((line) => line.textContent || "");
    assert.equal(visualLines.join("\n"), raw);
  });
  assert.equal(streamed.container.querySelector("tag"), null);
  assert.equal(streamed.container.querySelector("a"), null);
  assert.equal(streamed.container.querySelector("img"), null);
  assert.equal(streamed.container.querySelector("blockquote"), null);
  cleanup();

  const explanationText = "结论保持为纯文本：<tag>不是标签</tag>，[链接](https://example.test) 不会执行。";
  const explanationPublication = {
    ...publication,
    schema_version: "document-source-limited-explanation-publication/v1" as const,
    template_version: "document-source-limited-explanation-plain/v1" as const,
    mode: "controlled_limited_source_explanation" as const,
    status: "published" as const,
    body_markdown: `资料解释\n\n${explanationText}`,
    segments: [{
      segment_id: "segment-1",
      text: explanationText,
      evidence_source_refs: [publication.sources[0].source_ref],
    }],
    review: {
      reviewer_kind: "same_route_structured_support_review" as const,
      candidate_hash: `sha256:${"1".repeat(64)}`,
      coverage: "complete" as const,
      segment_reviews: [{
        segment_id: "segment-1", verdict: "supported" as const,
        evidence_unit_refs: [publication.excerpts[0].unit_ref],
      }],
      medical_applicability_checked: false as const,
    },
    answer_completeness: "limited_source_scope_reviewed" as const,
  };
  const explanation = render(
    <DocumentGroundedAnswerCard
      sessionId="session-1"
      feedbackEnabled={false}
      envelope={{
        messageId: "message-explanation",
        answer: {
          contract_version: "document-source-excerpt-answer/v1",
          answer_status: "answered",
          answerability: "not_evaluated",
          answer_text: "",
          answer_markdown: explanationPublication.body_markdown,
          knowledge_citations: [], raw_block_matches: [],
          publication: explanationPublication,
        },
      }}
    />,
  );
  const explanationNode = explanation.getByTestId("controlled-source-explanation-segment");
  assert.equal(explanationNode.textContent, explanationText);
  assert.equal(explanationNode.querySelector("tag"), null);
  assert.equal(explanationNode.querySelector("a"), null);
  assert.ok(explanation.getByText("资料解释"));
  assert.ok(explanation.getByText("查看核验原文"));
  assert.equal(
    explanation.getByText("返回资料").getAttribute("href"),
    "/library?category=my_files&file_id=file-1",
  );
  cleanup();

  const worksetExplanation = {
    ...explanationPublication,
    schema_version: "document-source-limited-explanation-publication/v4" as const,
    template_version: "document-source-limited-explanation-plain/v2" as const,
    review: {
      schema_version: "document-source-limited-explanation-review/v3" as const,
      reviewer_kind: "isolated_same_route_semantic_review" as const,
      candidate_hash: `sha256:${"1".repeat(64)}`,
      evidence_hash: `sha256:${"2".repeat(64)}`,
      source_integrity: "host_revalidated" as const,
      support_assessment: "complete" as const,
      task_completeness: "complete" as const,
      applicability_boundary: "within_source_scope" as const,
      segment_reviews: [{
        segment_id: "segment-1", verdict: "supported" as const,
        evidence_unit_refs: [publication.excerpts[0].unit_ref],
      }],
      medical_applicability_checked: false as const,
      review_context_hash: `sha256:${"3".repeat(64)}`,
      review_hash: `sha256:${"4".repeat(64)}`,
    },
  };
  const current = render(
    <DocumentGroundedAnswerCard
      sessionId="session-1"
      feedbackEnabled={false}
      envelope={{
        messageId: "message-workset-explanation",
        answer: {
          contract_version: "document-source-excerpt-answer/v1",
          answer_status: "answered",
          answerability: "not_evaluated",
          answer_text: "",
          answer_markdown: worksetExplanation.body_markdown,
          knowledge_citations: [], raw_block_matches: [],
          publication: worksetExplanation,
        },
      }}
    />,
  );
  assert.equal(current.getByTestId("controlled-source-explanation-publication").getAttribute("data-template-version"), worksetExplanation.template_version);
  assert.equal(current.getByTestId("controlled-source-explanation-segment").textContent, explanationText);
  assert.ok(current.getByText("完整原文与逐条出处 · 技术详情"));
  cleanup();

  const hostNotice = {schema_version: "host-owned-notice/v2" as const, text: "本次范围未核实部分不能断言不存在。", coverage_hash: `sha256:${"5".repeat(64)}`, coverage: {bounded_status_policy:"host-owned-notice/v2"}};
  const noticeBody = "本次仅确认上述有来源支持的部分；原问题尚未全部得到确认。\n\n" + hostNotice.text;
  const partial = {...worksetExplanation, host_notice:hostNotice, review:{...worksetExplanation.review, answer_support:"partial" as const, task_completeness:"partial" as const, host_notice:hostNotice}, body_markdown: `资料解释\n\n${explanationText}\n\n${noticeBody}\n\n固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。`};
  const noticed = render(<DocumentGroundedAnswerCard sessionId="session-1" feedbackEnabled={false} envelope={{messageId:"notice-message",answer:{contract_version:"document-source-excerpt-answer/v1",answer_status:"partial",answerability:"not_evaluated",answer_text:"",answer_markdown:partial.body_markdown,knowledge_citations:[],raw_block_matches:[],publication:partial}}} />);
  assert.equal(noticed.getByTestId("host-owned-notice").textContent,noticeBody);
  assert.equal(noticed.getByTestId("controlled-source-explanation-segment").textContent,explanationText);
  cleanup();

  console.log("  ✓ controlled excerpt and limited explanation are literal in committed views");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
