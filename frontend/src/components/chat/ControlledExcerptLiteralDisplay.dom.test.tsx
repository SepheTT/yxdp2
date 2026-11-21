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
  const { cleanup, render, waitFor, fireEvent } = await import("@testing-library/react");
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

  const {publicationNoticeText} = await import('@/lib/publication-notice');
  const {isControlledExcerptPublication} = await import('@/lib/document-grounded-chat');
  const {reviewedComposableAnswerBody} = await import('./DocumentGroundedAnswer');
  const issues=[{segment_id:null,verdict:'partial',reason:'部分支持',missing_evidence:'缺少完整依据'},
    {segment_id:'segment-2',verdict:'unsupported',reason:'该段未获支持',missing_evidence:'缺少原始记录'}];
  const marked=JSON.parse(JSON.stringify({...worksetExplanation,publication_outcome:'published_with_notice',publication_issues:issues,
    segments:[...worksetExplanation.segments,{segment_id:'segment-2',text:'保留第二段',evidence_source_refs:[]}],
    review:{...worksetExplanation.review,support_assessment:'partial',segment_reviews:[...worksetExplanation.review.segment_reviews,
      {segment_id:'segment-2',verdict:'unsupported',evidence_unit_refs:[]}]}}));
  marked.body_markdown='资料解释'+publicationNoticeText(issues)+'\n\n'+marked.segments.map((s:{text:string;segment_id:string})=>s.text+publicationNoticeText(issues,s.segment_id)).join('\n\n')+'\n\n固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。';
  assert.ok(isControlledExcerptPublication(marked),'persisted partial passes history hydration');
  assert.ok(!isControlledExcerptPublication({...marked,publication_issues:[]}));
  const markedAnswer={contract_version:'document-source-excerpt-answer/v1' as const,answer_status:'answered' as const,answerability:'not_evaluated' as const,answer_text:'',answer_markdown:marked.body_markdown,knowledge_citations:[],raw_block_matches:[],publication:marked};
  const markedCard=render(<DocumentGroundedAnswerCard sessionId="s" feedbackEnabled={false} envelope={{messageId:'marked',answer:markedAnswer}}/>);
  const verification=markedCard.getByTestId('verification-details') as HTMLDetailsElement;
  assert.equal(verification.open,false);
  assert.ok(verification.textContent?.includes('部分内容未经核实'));
  const paragraphs=markedCard.getAllByTestId('controlled-source-explanation-segment');
  assert.equal(paragraphs[0].querySelector('[data-segment-notice]'),null);
  assert.ok(paragraphs[0].compareDocumentPosition(verification)&Node.DOCUMENT_POSITION_FOLLOWING);
  fireEvent.click(verification.querySelector('summary')!);assert.equal(verification.open,true);
  assert.ok(paragraphs[1].textContent?.includes('保留第二段'));
  assert.ok(paragraphs[1].querySelector('[data-segment-notice="segment-2"]')?.textContent?.includes('该段未获支持'));
  cleanup();
  const composed=reviewedComposableAnswerBody({messageId:'composed',publications:[marked],answer:{...markedAnswer,answer_text:'## 资料结果\n\n'+marked.body_markdown}});
  assert.ok(composed);
  const composedCard=render(<>{composed}</>);
  assert.equal((composedCard.getByTestId('verification-details') as HTMLDetailsElement).open,false);
  assert.ok(composedCard.getByTestId('verification-details').textContent?.includes('部分内容未经核实'));
  assert.ok(composedCard.container.querySelector('[data-segment-notice="segment-2"]'));
  cleanup();

  const legacyScope = "本次查证已读取 2 份资料中的 5 个完整资料单元。尚未回答的部分仍未核实，不能据此断言全文没有相关内容。";
  const withScope = structuredClone(marked);
  assert.ok("segments" in withScope);
  withScope.segments[1].text = legacyScope;
  withScope.body_markdown = withScope.body_markdown.replace("保留第二段", legacyScope);
  assert.ok(isControlledExcerptPublication(withScope));
  const scopeCard = render(<>{reviewedComposableAnswerBody({messageId:'scope',publications:[withScope],
    answer:{...markedAnswer,answer_text:'## 资料结果\n\n'+withScope.body_markdown}})}</>);
  assert.equal(scopeCard.getAllByTestId("reviewed-answer-text").length, 1);
  assert.match(scopeCard.getByTestId("verification-details").textContent ?? "", /本次查阅了 2 份资料中的 5 处原文/);
  assert.doesNotMatch(scopeCard.container.textContent ?? "", /完整资料单元/);
  cleanup();

  const conflictIssues=[{segment_id:'segment-2',verdict:'conflict',reason:'与原文相反',missing_evidence:'原始记录'}];
  const conflictBase=JSON.parse(JSON.stringify(marked));
  const withoutConflict={...conflictBase,publication_issues:conflictIssues,
    segments:[conflictBase.segments[0]],review:{...conflictBase.review,segment_reviews:[conflictBase.review.segment_reviews[0],
      {...conflictBase.review.segment_reviews[1],verdict:'conflict'}]}};
  withoutConflict.body_markdown='资料解释'+publicationNoticeText(conflictIssues)+'\n\n'+withoutConflict.segments[0].text
    +'\n\n固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。';
  assert.ok(isControlledExcerptPublication(withoutConflict),'history accepts omitted conflict segment');
  const conflictAnswer={...markedAnswer,answer_markdown:withoutConflict.body_markdown,publication:withoutConflict};
  const conflictCard=render(<DocumentGroundedAnswerCard sessionId="s" feedbackEnabled={false} envelope={{messageId:'conflict',answer:conflictAnswer}}/>);
  assert.equal(conflictCard.getAllByTestId('controlled-source-explanation-segment').length,1);
  assert.ok(conflictCard.getByTestId('verification-details').textContent?.includes('与原文矛盾，未显示：与原文相反'));
  assert.ok(!conflictCard.container.textContent?.includes('保留第二段'));
  cleanup();

  console.log("  ✓ controlled excerpt and limited explanation are literal in committed views");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
