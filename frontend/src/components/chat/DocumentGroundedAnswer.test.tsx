import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { readFileSync } from "node:fs";
import { setRole } from "./entry-audit-test-support";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/chat/session-1" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", { value: dom.window.getComputedStyle.bind(dom.window), configurable: true });
const storage = {
  getItem: () => null,
  setItem: () => undefined,
  removeItem: () => undefined,
  clear: () => undefined,
  key: () => null,
  length: 0,
};
Object.defineProperty(globalThis, "localStorage", { value: storage, configurable: true });
Object.defineProperty(dom.window, "localStorage", { value: storage, configurable: true });
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

async function run() {
  setRole("member");
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { ComposableEvidenceActions, DocumentGroundedAnswerCard, reviewedComposableAnswerBody } = await import("./DocumentGroundedAnswer");
  const { ReviewedAnswerText } = await import("./ReviewedAnswerText");
  const { composableEvidenceActionsEnvelopeFromMessage, documentAnswerCopyText } = await import("@/lib/document-grounded-chat");
  type Envelope = React.ComponentProps<typeof DocumentGroundedAnswerCard>["envelope"];
  const requests: Array<{ url: string; method: string; body: Record<string, unknown> | null }> = [];

  Object.defineProperty(globalThis, "fetch", {
    configurable: true,
    value: async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      // Status checks must not be counted as full-source reads or feedback writes.
      if (url.split("?")[0].endsWith("/citation-location")) return Response.json({suggest_review:true,citation_location:null});
      const body = typeof init?.body === "string" ? JSON.parse(init.body) as Record<string, unknown> : null;
      requests.push({ url, method: init?.method || "GET", body });
      const data = url.includes("document-sources")
        ? {
            source_key: "approved_1234567890abcdef1234567890abcdef",
            source_kind: "approved_evidence",
            trust_label: "原文证据",
            source_text: "这是由服务端按消息和来源哈希校验后返回的完整来源段落。",
            complete_block_available: true,
            page_no: 5,
          }
        : {
            feedback_id: "feedback-1",
            reaction: body?.reaction === "none" ? null : body?.reaction,
            status: body?.reaction === "none" ? "cancelled" : "active",
            issue_type: body?.case_type || null,
            note: body?.note || "",
          };
      return new Response(JSON.stringify({ success: true, data, error: null }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    },
  });

  async function test(name: string, fn: () => void | Promise<void>) {
    cleanup();
    requests.splice(0, requests.length);
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed += 1;
    } catch (error) {
      console.error(`  ✗ ${name}`);
      console.error(error);
      failed += 1;
    }
  }

  const approvedEnvelope: Envelope = {
    messageId: "assistant-message-42",
    answer: {
      answer_status: "covered_by_approved_knowledge",
      knowledge_citations: [{
        item_id: "item-1",
        claim_text: "口服过量苯妥英钠可能出现心律失常，用药期间需进行心脏监测。",
        source_refs: [{
          source_key: "approved_1234567890abcdef1234567890abcdef",
          page_no: 5,
          quote_text: "一项系统评价表明，口服过量苯妥英钠可能出现心律失常等不良反应，用药期间需进行心脏监测。",
          quote_hash: "sha256:test",
        }],
      }],
      raw_block_matches: [],
    },
  };

  console.log("DocumentGroundedAnswer component tests:");

  await test('candidate prefix scope is visible without changing the original answer or adding a continue action', () => {
    const envelope: Envelope = {...approvedEnvelope, answer: {...approvedEnvelope.answer,
      runtime_limits: {visibility_version:1, frozen_ref:null, hits:[],
        message:'本次判断只查看了候选窗口，未核对整节原文；请核对完整原文。'}}};
    const view=render(<DocumentGroundedAnswerCard sessionId="s" envelope={envelope} feedbackEnabled={false}/>);
    assert.ok(view.getByRole('region',{name:'运行限额说明'}));
    assert.ok(view.getByText(envelope.answer.runtime_limits!.message));
    assert.equal(view.queryByRole('button',{name:'继续'}),null);
    assert.equal(documentAnswerCopyText(envelope.answer),documentAnswerCopyText(approvedEnvelope.answer));
  });

  await test("one reading projection serves composable, explanation and visible literal excerpts", () => {
    const fixture = JSON.parse(readFileSync("../backend/tests/fixtures/chat_evidence_reading_lprd.json", "utf8"));
    for (const mode of ["composable", "controlled_limited_source_explanation", "controlled_full_unit_excerpt"]) {
      cleanup();
      const publication = { ...fixture.publication, mode, status: "published", segments: [], body_markdown: "unchanged-original" };
      const envelope = { messageId: fixture.message_id, evidenceDisplay: [fixture.expected], publications: [publication],
        answer: { contract_version: "document-source-excerpt-answer/v1", answer_status: "answered", answer_text: "unchanged-original",
          publication, knowledge_citations: [], raw_block_matches: [] } } as Envelope;
      const view = render(mode === "composable" ? <ComposableEvidenceActions sessionId="s" envelope={envelope} />
        : <DocumentGroundedAnswerCard sessionId="s" envelope={envelope} feedbackEnabled={false} />);
      const groups = view.getAllByTestId("composable-evidence-group");
      assert.equal(groups.length, 4);
      assert.equal(view.container.querySelectorAll('[data-reading-relation="continuation"]').length, 1);
      assert.equal(view.container.querySelectorAll('[data-reading-relation="continuous"]').length, 1);
      assert.equal(view.queryByText(/非连续摘录/), null);
      assert.equal(view.container.querySelectorAll('[data-testid="composable-evidence-source"],[data-testid="controlled-source-excerpt-unit"],[data-testid="controlled-source-explanation-evidence"]').length, 9);
      if (mode === "controlled_full_unit_excerpt") assert.ok(groups.every((g) => g.hasAttribute("open")));
      assert.equal(documentAnswerCopyText(envelope.answer), "unchanged-original");
    }
  });

  await test("reviewed formatting renders hierarchy without inventing or reordering content", () => {
    const text = "## 口服制剂\n\n**适用范围**保留限定。\n\n- 条目乙；保留例外\n- 条目甲\n\n### 操作步骤\n\n2. 第二步\n4. 第四步\n\n原段落第一行\n第二行";
    const view = render(<ReviewedAnswerText text={text} />);
    assert.ok(view.getByRole("heading", { level: 3, name: "口服制剂" }));
    assert.ok(view.getByRole("heading", { level: 4, name: "操作步骤" }));
    assert.equal(view.container.querySelector("strong")?.textContent, "适用范围");
    assert.deepEqual([...view.container.querySelectorAll("li")].map((item) => item.textContent),
      ["条目乙；保留例外", "条目甲", "第二步", "第四步"]);
    assert.deepEqual([...view.container.querySelectorAll("ol li")].map((item) => item.getAttribute("value")), ["2", "4"]);
    assert.ok(view.container.textContent?.includes("原段落第一行\n第二行"));
  });

  await test("unsupported markup and legacy inline numbering stay visible and inert", () => {
    const text = '<script>alert(1)</script>\n![image](https://example.test/a)\n[label](javascript:bad)\n(1)甲；(2)乙\n\n```\n## 原文不是标题\n```';
    const view = render(<ReviewedAnswerText text={text} />);
    assert.equal(view.container.querySelector("script,img,a,h3,li"), null);
    assert.ok(view.container.textContent?.includes("(1)甲；(2)乙"));
    assert.ok(view.container.textContent?.includes("## 原文不是标题"));
    assert.ok(view.container.textContent?.includes("[label](javascript:bad)"));
  });

  await test("formatted evidence segments preserve binding and exact copy text in both paths", () => {
    const publication = JSON.parse(readFileSync("../backend/tests/fixtures/chat_program_recognition_publication.json", "utf8"));
    const originalText = publication.segments[0].text;
    const text = "## 资料结论\n\n- **程序识别**的资料条目。\n- 保留原文限定。";
    publication.segments[0].text = text;
    publication.body_markdown = publication.body_markdown.replace(originalText, text);
    const envelope = { messageId: "m", publications: [publication], answer: { contract_version: "document-source-excerpt-answer/v1", answer_status: "answered",
      answer_text: `## 资料结果\n\n${publication.body_markdown}`, answer_markdown: publication.body_markdown,
      publication, knowledge_citations: [], raw_block_matches: [] } } as Envelope;
    const frozen = JSON.stringify(envelope);
    let view = render(<>{reviewedComposableAnswerBody(envelope)}</>);
    assert.ok(view.getByRole("heading", { name: "资料结论" }));
    assert.equal(view.container.querySelector("[data-evidence-source-refs]"), null);
    assert.equal(documentAnswerCopyText(envelope.answer), envelope.answer.answer_text);
    cleanup();
    view = render(<DocumentGroundedAnswerCard sessionId="s" envelope={{ ...envelope, publications: undefined }} />);
    assert.ok(view.getByRole("heading", { name: "资料结论" }));
    assert.ok(view.getAllByText(/人工核验状态未确认/).length > 0);
    assert.equal(JSON.stringify(envelope), frozen);
  });

  await test("recognition snapshots survive fixed and composable rendering without hiding limitations", () => {
    const publication = JSON.parse(readFileSync("../backend/tests/fixtures/chat_program_recognition_publication.json", "utf8"));
    const envelope = { messageId: "m", publications: [publication], answer: { contract_version: "document-source-excerpt-answer/v1", answer_status: "answered",
      answer_text: `## 资料结果\n\n${publication.body_markdown}`, answer_markdown: publication.body_markdown,
      publication, knowledge_citations: [], raw_block_matches: [] } } as Envelope;
    let view = render(<>{reviewedComposableAnswerBody(envelope)}</>);
    assert.ok(view.getByTestId("reviewed-composable-answer"));
    assert.ok(view.getByText("内容据原件整理，使用时请对照原文。"));
    assert.ok(view.getByText(/结构待核验/));
    cleanup();
    view = render(<DocumentGroundedAnswerCard sessionId="s" envelope={{ ...envelope, publications: undefined }} />);
    assert.ok(view.getByTestId("evidence-recognition"));
    assert.equal(view.queryByText(/table_structure_untrusted/),null);
    assert.equal(view.queryByText("已人工核验"), null);
  });

  await test("unanswered lookup scope names only a short document set", () => {
    const doc = (i: number) => ({ document_id: `doc-${i}`, source_file_id: `file-${i}`, source_file_sha256: "fh", parse_run_id: "parse",
      projection_id: "proj", document_ir_hash: "ir", document_title: `资料${i}.pdf` });
    const publication = (count: number) => ({ documents: Array.from({ length: count }, (_, i) => doc(i)), excerpts: [], sources: [],
      publication_hash: `p-${count}`, body_markdown: "", mode: "controlled_full_unit_excerpt", status: "no_qualified_excerpt" });
    let view = render(<ComposableEvidenceActions sessionId="s" envelope={{ ...approvedEnvelope, publications: [publication(635)] } as unknown as Envelope} />);
    assert.ok(view.getByText("查阅范围"));
    assert.ok(view.getByText("全部可用资料，共 635 份"));
    assert.equal(view.queryByText(/资料0\.pdf/), null);
    cleanup();
    view = render(<ComposableEvidenceActions sessionId="s" envelope={{ ...approvedEnvelope, publications: [publication(2)] } as unknown as Envelope} />);
    assert.ok(view.getByText("资料0.pdf、资料1.pdf"));
    cleanup();
  });

  await test("same-table rows share a table and preserve every source alias", () => {
    const excerpts = [1, 2, 2, 3, 4, 5, 6].map((row, i) => ({
      source_ref: `ref-${i}`, source_unit_id: `row-${row}`, page_no: 3, locator: `locator-${i}`,
      text: `完整原文 ${row}`, content_hash: `hash-${row}`, source_type: "table_row",
      structural_ref: { unit_kind: "table_row", table_id: row > 4 ? "t7" : "t5", row_id: `row-${row}`,
        paired_structure_hash: "table-hash", structure_hydration_status: "exact",
        table_context_binding: { display: { schema_version: "document-table-row-display/v1", captions: [row > 4 ? "表7" : "表5"],
          target_row: { cells: [{ label: "指标", value: `行 ${row}` }, { label: "内容", value: "原文内容" }] },
          context_rows: [], linked_footnotes: ["保留本行注释"], whole_table_footnotes: [] } } },
    }));
    const publication = { document: { document_id: "doc", source_file_id: "file", source_file_sha256: "fh", parse_run_id: "parse", projection_id: "proj", document_ir_hash: "ir", document_title: "文件" },
      excerpts, publication_hash: "publication", body_markdown: "source", mode: "controlled_full_unit_excerpt" };
    const envelope = { ...approvedEnvelope, publications: [publication] } as unknown as Envelope;
    const view = render(<ComposableEvidenceActions sessionId="s" envelope={envelope} />);
    assert.equal(view.getAllByTestId("composable-evidence-group").length, 2);
    assert.equal(view.getAllByTestId("grouped-evidence-table").length, 2);
    assert.equal(view.getAllByTestId("composable-evidence-source").length, 6);
    assert.equal(view.container.querySelectorAll("[data-source-ref],[data-content-hash]").length, 0);
    assert.equal(view.getAllByText(/完整原文 [1-6]/).length,6);
    assert.ok(view.getAllByText(/保留本行注释/).length > 0);
  });

  await test("readable answer preserves exact segments and cannot hide mixed or altered content", () => {
    const text = "结论 <script>not executable</script>";
    const body = `资料解释\n\n${text}\n\n固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。`;
    const publication = { publication_hash: "p", segments: [{ segment_id: "s", text, evidence_source_refs: ["ref"] }], body_markdown: body };
    const envelope = { ...approvedEnvelope, publications: [publication], answer: { ...approvedEnvelope.answer, answer_text: `## 资料结果\n\n${body}` } } as unknown as Envelope;
    const view = render(<>{reviewedComposableAnswerBody(envelope)}</>);
    assert.ok(view.getByText(text));
    assert.equal(view.container.querySelector("script"), null);
    assert.ok(view.getByTestId("publication-context").textContent?.includes("安全性和个人是否适用尚未评估"));
    assert.equal(reviewedComposableAnswerBody({ ...envelope, answer: { ...envelope.answer, answer_text: `其他任务结果\n${body}` } }), null);
    const altered = structuredClone(envelope);
    altered.publications![0].body_markdown += "额外的未识别内容";
    assert.equal(reviewedComposableAnswerBody(altered), null);
  });

  await test("only complete known Host closeouts can follow the exact composable body", () => {
    const publication = JSON.parse(readFileSync("../backend/tests/fixtures/chat_program_recognition_publication.json", "utf8"));
    const text = `## 资料结果\n\n${publication.body_markdown}`;
    const envelope = { ...approvedEnvelope, publications: [publication],
      answer: { ...approvedEnvelope.answer, answer_text: text } };
    const closeouts = [
      ["已保留本次资料结果；其余请求尚未完成，请补充或确认后继续。", "已保留本次查证结果。其余问题可补充后继续询问。"],
      ["本次资料任务已结束，不能在本轮重新补证据；已保留通过复核的部分结果，未完成部分仍未核实。请在下一轮明确要查证的剩余问题。", "本轮查证已结束。如需补查，可以继续提问。"],
      ["本次资料工具超时，查证与复核未能完成；已通过复核的结果（如有）已保留，其余内容尚未核实。这不表示资料中没有相关依据。", "本次查证超时。已核对的结果会保留，其余内容尚未核实。"],
    ];
    for (const [raw, display] of closeouts) {
      const original = `${text}\n\n${raw}`;
      const input = { ...envelope, answer: { ...envelope.answer, answer_text: original } };
      const frozen = JSON.stringify(input);
      const view = render(<>{reviewedComposableAnswerBody(input)}</>);
      assert.ok(view.getByTestId("reviewed-composable-answer"));
      assert.equal(view.getByText(display).closest("details"), null);
      assert.equal(documentAnswerCopyText(input.answer), original);
      assert.equal(JSON.stringify(input), frozen);
      cleanup();
      for (const invalid of [`${original} `, `${original}\n额外文字`, `${text}\n${raw}`,
        `${text}\n\n未知文字\n\n${raw}`, `混合正文\n\n${original}`, `${original}\n\n${raw}`]) {
        assert.equal(reviewedComposableAnswerBody({ ...input, answer: { ...input.answer, answer_text: invalid } }), null);
      }
    }
  });

  await test("recorded W3 v15 through historical hydration and structured rendering", () => {
    const history = JSON.parse(readFileSync("src/components/chat/__fixtures__/copyfix-w3-v15-ui.json", "utf8"));
    const envelope = composableEvidenceActionsEnvelopeFromMessage(history);
    assert.ok(envelope);
    const original = JSON.stringify(envelope);
    const expected = `## 资料结果\n\n${envelope.publications!.map((p) => p.body_markdown).join("\n\n")}`;
    assert.notEqual(envelope.answer.answer_text, expected, "previous exact check falls back");
    const view = render(<>{reviewedComposableAnswerBody(envelope)}</>);
    const answer = view.getByTestId("reviewed-composable-answer");
    assert.match(answer.querySelector("strong")?.textContent ?? "", /用法用量/);
    assert.ok(answer.textContent?.includes("孕妇慎用"));
    const details = view.getByTestId("publication-context") as HTMLDetailsElement;
    assert.equal(details.closest("details"), null);
    assert.ok(details.textContent?.includes("本次查阅了 1 份资料中的 19 处原文"));
    assert.ok(details.textContent?.includes("原问题尚未全部得到确认"));
    const scan = view.getAllByText("部分原文由扫描识别得到，请对照原件核对。");
    assert.equal(scan.length, 1);
    assert.equal(scan[0].closest("details"), null);
    assert.ok(details.contains(scan[0]));
    assert.equal(view.getByText("本轮查证已结束。如需补查，可以继续提问。").closest("details"), null);
    for (const term of ["MinerU", "PDF 文字层", "固定状态：", "完整资料单元", "本次资料任务已结束"]) {
      assert.equal(answer.textContent?.includes(term), false, term);
    }
    assert.equal(documentAnswerCopyText(envelope.answer), history.content);
    assert.equal(JSON.stringify(envelope), original);
    const edited = structuredClone(history);
    edited.controlledExcerptPublications[0].body_markdown =
      edited.controlledExcerptPublications[0].body_markdown.replace("MinerU", "扫描识别");
    assert.equal(composableEvidenceActionsEnvelopeFromMessage(edited), null);
  });

  await test("reviewed conclusion and disclaimer share one compact header while evidence stays distinct", () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    const heading = view.getByText("基于已审核知识");
    const disclaimer = view.getByText(/不替代患者个体化临床判断/);
    assert.equal(heading.parentElement, disclaimer.parentElement);
    assert.ok(view.getByTestId("approved-source-evidence"));
    assert.ok(view.getByText(/一项系统评价表明/));
  });

  await test("full source is fetched by exact message and source key", async () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    fireEvent.click(view.getByRole("button", { name: "查看完整原文" }));
    await waitFor(() => assert.ok(view.getByText(/服务端按消息和来源哈希校验/)));
    assert.equal(requests.length, 1);
    assert.ok(requests[0].url.includes("/messages/assistant-message-42/document-sources/approved_1234567890abcdef1234567890abcdef"));
  });

  await test("doctor correct feedback toggles on and off without using latest", async () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    fireEvent.click(view.getByRole("button", { name: "正确" }));
    await waitFor(() => assert.equal(requests.length, 1));
    assert.equal(requests[0].method, "PUT");
    assert.equal(requests[0].body?.reaction, "up");
    assert.ok(requests[0].url.includes("assistant-message-42"));
    assert.equal(requests[0].url.includes("latest"), false);

    fireEvent.click(view.getByRole("button", { name: "正确" }));
    await waitFor(() => assert.equal(requests.length, 2));
    assert.equal(requests[1].body?.reaction, "none");
  });

  await test("doctor partial feedback keeps its explicit category and a second click cancels it", async () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    fireEvent.click(view.getByRole("button", { name: "部分正确" }));
    assert.ok(view.getByText("这条回答有什么问题？"));
    fireEvent.change(view.getByPlaceholderText("可选：补充说明具体哪里不对"), { target: { value: "缺少妊娠期建议" } });
    fireEvent.click(view.getByRole("button", { name: "保存反馈" }));
    await waitFor(() => assert.equal(requests.length, 1));
    assert.equal(requests[0].body?.reaction, "down");
    assert.equal(requests[0].body?.case_type, "partial_answer");
    assert.equal(requests[0].body?.note, "缺少妊娠期建议");
    assert.equal(view.getByRole("button", { name: "部分正确" }).getAttribute("aria-pressed"), "true");
    assert.ok(view.getByRole("button", { name: "修改反馈" }));

    fireEvent.click(view.getByRole("button", { name: "部分正确" }));
    await waitFor(() => assert.equal(requests.length, 2));
    assert.equal(requests[1].body?.reaction, "none");
  });

  await test("legacy gap answer labels the evidence as document source instead of reviewed knowledge", () => {
    const gap: Envelope = {
      messageId: "assistant-gap-1",
      answer: {
        answer_status: "possible_distillation_gap",
        knowledge_citations: [],
        raw_block_matches: [{
          source_key: "raw_1234567890abcdef1234567890abcdef",
          block_id: "block-1",
          page_no: 8,
          matched_excerpt: "妊娠期用药的相关原文定位。",
        }],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={gap} />);
    assert.ok(view.getByText("可能存在蒸馏遗漏"));
    assert.ok(view.getByText("文献原文"));
    assert.equal(view.queryByText("已审核知识的原文证据"), null);
  });

  await test("source-only direct answer is concise, labelled, and does not duplicate evidence in the answer", () => {
    const sourceOnly: Envelope = {
      messageId: "assistant-source-1",
      answer: {
        answer_status: "possible_distillation_gap",
        answerability: "direct",
        answer_text: "该共识未给出所有抗癫痫药统一的年龄范围，应按具体药物和人群判断。",
        evidence_tier: "source_document",
        retrieval_mode: "hybrid",
        reranker_applied: true,
        knowledge_citations: [],
        raw_block_matches: [{
          source_key: "raw_1234567890abcdef1234567890abcdef",
          run_id: "run-1",
          page_no: 8,
          locator: "block:block_internal:window:2",
          matched_excerpt: "儿童、育龄女性和老年患者需分别考虑药代动力学及风险。",
        }],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={sourceOnly} />);
    assert.ok(view.getByText("基于文献原文"));
    assert.ok(view.getByText("尚未整理为已审核知识"));
    assert.equal(view.getAllByText(/该共识未给出所有抗癫痫药统一的年龄范围/).length, 1);
    assert.ok(view.getByText("查看依据"));
    assert.ok(view.getByText("文献原文"));
    assert.equal(view.queryByText(/block_internal/), null);
  });

  await test("a natural-language flow hit carries its exact Mermaid pair", () => {
    const structured: Envelope = {
      messageId: "assistant-structure-1",
      answer: {
        answer_status: "possible_distillation_gap",
        answerability: "direct",
        answer_text: "异常时进入复查。",
        evidence_tier: "source_document",
        knowledge_citations: [],
        raw_block_matches: [{
          source_key: "raw_structure_1234567890abcdef",
          page_no: 9,
          matched_excerpt: "流程连线：检查结果 -> [异常] -> 复查",
          structural_ref: {
            unit_kind: "figure_edge",
            figure_id: "figure-1",
            edge_id: "edge-1",
            paired_structure_kind: "mermaid",
            paired_structure_hash: "sha256:structure",
            structure_hydration_status: "exact",
            structure_raw: "flowchart TD\n  n1 -->|异常| n2",
          },
        }],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={structured} />);
    assert.ok(view.getByText("流程连线证据"));
    assert.equal(view.queryByText("技术详情"),null);
    assert.equal(view.queryByText(/flowchart TD/),null);
    cleanup();
    setRole("admin");
    const admin = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={structured} />);
    const details=admin.getByText("技术详情").closest("details")!;
    assert.equal(admin.queryByText(/flowchart TD/),null);
    details.open=true;
    fireEvent(details,new window.Event("toggle"));
    assert.ok(admin.getByText(/flowchart TD/));
    assert.ok(admin.getByText("流程连线证据"));
    setRole("member");
  });

  await test("an over-broad question asks for clarification instead of displaying a related claim", () => {
    const clarification: Envelope = {
      messageId: "assistant-clarify-1",
      answer: {
        answer_status: "needs_clarification",
        answerability: "needs_clarification",
        answer_text: "",
        clarifying_question: "请明确具体抗癫痫药物，以及关注儿童、成人、孕妇还是老年人。",
        evidence_tier: "none",
        knowledge_citations: [],
        raw_block_matches: [],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={clarification} />);
    assert.ok(view.getByText("需要进一步明确"));
    assert.ok(view.getByText(/请明确具体抗癫痫药物/));
    assert.equal(view.queryByText("查看依据"), null);
  });

  await test("contract validation failure is distinct from document not found", () => {
    const validationFailure: Envelope = {
      messageId: "assistant-validation-failure-1",
      answer: {
        answer_status: "evidence_validation_failed",
        decision_status: "contract_invalid",
        knowledge_citations: [],
        raw_block_matches: [],
      },
    };
    const view = render(
      <DocumentGroundedAnswerCard sessionId="session-1" envelope={validationFailure} />,
    );
    assert.ok(view.getByText("证据引用校验失败"));
    assert.ok(view.getByText(/证据引用校验未通过/));
    assert.equal(view.queryByText(/未检索到足够依据/), null);
    assert.equal(view.queryByText(/不替代患者个体化临床判断/), null);
  });

  await test("multi-document answers stay grouped and never expose validation feedback or source reload", () => {
    const multi: Envelope = {
      messageId: "assistant-multi-1",
      answer: {
        answer_status: "covered_by_approved_multi_document_knowledge",
        knowledge_citations: [],
        raw_block_matches: [],
        multi_source_notice: "以下内容来自多份独立文档，各来源的适用条件和表述可能不同；系统未自动合并或裁决差异。",
        document_groups: [
          {
            document_id: "doc-a",
            document_title: "指南 A",
            version_id: "version-a",
            version_number: 1,
            knowledge_citations: [{
              item_id: "item-a",
              claim_text: "指南 A 的结论。",
              source_refs: [{
                source_key: "approved_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                page_no: 2,
                quote_text: "指南 A 的完整原文证据。",
              }],
            }],
          },
          {
            document_id: "doc-b",
            document_title: "指南 B",
            version_id: "version-b",
            version_number: 3,
            knowledge_citations: [{
              item_id: "item-b",
              claim_text: "指南 B 的结论。",
              source_refs: [{
                source_key: "approved_bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                page_no: 4,
                quote_text: "指南 B 的完整原文证据。",
              }],
            }],
          },
        ],
      },
    };
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={multi}
        feedbackEnabled={false}
        allowFullSource={false}
      />,
    );
    assert.ok(view.getByText("基于多份文档的已审核知识"));
    assert.ok(view.getByText("指南 A"));
    assert.ok(view.getByText("指南 B"));
    assert.ok(view.getByText(/未自动合并或裁决差异/));
    assert.equal(view.queryByTestId("document-answer-feedback"), null);
    assert.equal(view.queryByRole("button", { name: "查看完整原文" }), null);
    assert.equal(requests.length, 0);
  });

  await test("approved evidence previews the validated excerpt and keeps the full quote openable", async () => {
    const envelope: Envelope = {
      messageId: "assistant-message-77",
      answer: {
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
            source_key: "approved_1234567890abcdef1234567890abcdef",
            page_no: 5,
            document_id: "doc_52a1fa2e",
            quote_text: "第 5 页原始整段：伏立康唑是治疗 ICA 的首选药物，其余内容与本结论无关。",
            quote_hash: "sha256:test",
            matched_excerpt: "伏立康唑是治疗 ICA 的首选药物",
          }],
        }],
        raw_block_matches: [],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={envelope} />);
    fireEvent.click(view.getByText("查看依据"));
    // The compact preview is the validated support, not the whole stored quote.
    assert.ok(view.getByText(/“伏立康唑是治疗 ICA 的首选药物”/));
    assert.equal(view.queryByText(/其余内容与本结论无关/), null);
    // The immutable quote is still reachable through the source detail route.
    fireEvent.click(view.getByRole("button", { name: "查看完整原文" }));
    await waitFor(() => assert.ok(view.getByText(/服务端按消息和来源哈希校验/)));
    assert.ok(requests[0].url.includes("approved_1234567890abcdef1234567890abcdef"));
  });

  await test("a raw source without a matched excerpt still previews its quote", () => {
    const envelope: Envelope = {
      messageId: "assistant-message-78",
      answer: {
        contract_version: "default_agent_kb_decision_v2",
        decision_status: "ok",
        answerability: "direct",
        answer_status: "possible_distillation_gap",
        answer_text: "颅内曲霉菌病又称中枢神经系统曲霉菌病",
        evidence_tier: "source_document",
        knowledge_citations: [],
        raw_block_matches: [{
          source_key: "raw_1234567890abcdef1234567890abcdef",
          document_id: "doc_52a1fa2e",
          page_no: 1,
          quote_text: "颅内曲霉菌病又称中枢神经系统曲霉菌病，是一种侵袭性真菌病。",
        }],
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={envelope} />);
    fireEvent.click(view.getByText("查看依据"));
    assert.ok(view.getByTestId("raw-source-locator"));
    assert.ok(view.getByText(/是一种侵袭性真菌病/));
  });

  await test("grounded fact results show coverage and logical source position without vendor names", () => {
    const envelope: Envelope = {
      messageId: "assistant-grounded-1",
      answer: {
        contract_version: "grounded_fact_set/v1",
        answer_status: "answered",
        knowledge_citations: [{
          item_id: "fact-1",
          claim_text: "阿司匹林 100 mg，每日一次",
          source_refs: [{
            source_key: "runtime_1234567890abcdef1234567890abcdef",
            page_no: 1,
            page_semantics: "logical_partition",
            quote_text: "患者口服阿司匹林 100 mg，每日一次。",
          }],
        }],
        raw_block_matches: [],
        grounded_facts: [{
          fact_id: "fact-1",
          fact_type: "medication",
          value: { text: "阿司匹林 100 mg，每日一次" },
          status: "verified",
          alignment_status: "exact",
        }],
        coverage: { eligible_units: 2, processed_units: 2, failed_units: 0, complete: true },
      },
    };
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={envelope} />);
    assert.ok(view.getByText("结构化事实抽取"));
    assert.ok(view.getByText("已处理 2/2 个原文单元"));
    assert.ok(view.getByText("覆盖完整"));
    assert.ok(view.getByText("阿司匹林 100 mg，每日一次"));
    fireEvent.click(view.getByText("查看依据"));
    assert.ok(view.getByText("文档/逻辑分区"));
    assert.doesNotMatch(view.container.textContent || "", /LangExtract|AnyDoc|\bLEX\b|\bADX\b/i);
  });

  await test("every modern status renders visible content", () => {
    const base = {
      contract_version: "default_agent_kb_decision_v2",
      decision_status: "ok" as const,
      knowledge_citations: [],
      raw_block_matches: [],
    };
    const cases: Array<{ answer: Envelope["answer"]; expect: RegExp }> = [
      {
        answer: { ...base, answer_status: "answered", answerability: "direct", answer_text: "可见的直接答案", evidence_tier: "approved_knowledge" },
        expect: /可见的直接答案/,
      },
      {
        answer: { ...base, answer_status: "partial", answerability: "partial", answer_text: "已回答的部分", missing_information: "尚未覆盖的问题单元", evidence_tier: "source_document" },
        expect: /尚未覆盖的问题单元/,
      },
      {
        answer: { ...base, answer_status: "needs_clarification", answerability: "needs_clarification", clarifying_question: "请把各个问题分开提问。", evidence_tier: "none" },
        expect: /请把各个问题分开提问。/,
      },
      {
        answer: { ...base, answer_status: "evidence_conflict", answerability: "conflict", evidence_tier: "none" },
        expect: /检索到的直接依据存在冲突/,
      },
      {
        answer: { ...base, answer_status: "evidence_validation_failed", decision_status: "contract_invalid", evidence_tier: "none" },
        expect: /证据引用校验未通过/,
      },
    ];
    for (const { answer, expect } of cases) {
      cleanup();
      const view = render(
        <DocumentGroundedAnswerCard
          sessionId="session-1"
          envelope={{ messageId: "assistant-message-79", answer }}
        />,
      );
      const rendered = view.getByText(expect);
      assert.ok(rendered, answer.answer_status);
      assert.ok((rendered.textContent || "").trim().length > 0, answer.answer_status);
    }
  });

  await test("document miss exposes one explicit model-general action", () => {
    let requested = 0;
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-message-80",
          answer: {
            answer_status: "not_found_in_document",
            answerability: "none",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
          },
        }}
        onRequestModelGeneral={() => { requested += 1; }}
      />,
    );
    fireEvent.click(view.getByRole("button", { name: "使用模型通用知识补充" }));
    assert.equal(requested, 1);
  });

  await test("unanswered prose RAG shows related source text with safety copy and document link", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-related-1",
          answer: {
            answer_status: "not_found_in_document",
            answerability: "none",
            answer_text: "",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "未能从文献中形成可验证答案。以下为检索到的相关原文片段，仅供核对，不代表完整医学结论。",
              items: [{
                candidate_id: "candidate-related-1",
                exact_excerpt: "这是检索到的连续原文片段。",
                excerpt_truncated: false,
                doc_id: "doc-1",
                doc_title: "治疗共识.pdf",
                page_no: 9,
                source_type: "prose",
                source_identity: {
                  doc_id: "doc-1",
                  file_id: "file-1",
                  page_no: 9,
                  version_id: null,
                  active_parse_run_id: "parse-1",
                  active_projection_id: "projection-1",
                },
                evidence_text_hash: "sha256:evidence",
              }],
            },
          },
        }}
      />,
    );

    assert.ok(view.getByTestId("related-evidence-preview"));
    assert.ok(view.getByText("相关原文（尚未形成可验证答案）"));
    assert.ok(view.getByText("以下内容是检索到的原文片段，不代表完整医学结论，请结合原文上下文核对。"));
    assert.ok(view.getByText("治疗共识.pdf"));
    assert.ok(view.getByText("第 9 页"));
    assert.ok(view.getByText(/这是检索到的连续原文片段/));
    const link = view.getByRole("link", { name: "查看文档" });
    assert.equal(link.getAttribute("href"), "/library?category=my_files&file_id=file-1");
    assert.equal(link.getAttribute("href")?.startsWith("/library/files/"), false);
  });

  await test("evidence review renders excerpts without presenting an answer or citation", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-evidence-review-1",
          answer: {
            answer_status: "evidence_review_required",
            answerability: "none",
            answer_text: "",
            answer_markdown: "",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "相关原文",
              items: [{
                candidate_id: "candidate-review-1",
                exact_excerpt: "这是供用户核对的连续文献原文。",
                excerpt_truncated: false,
                doc_id: "doc-review",
                doc_title: "诊疗共识.pdf",
                page_no: 6,
                source_type: "prose",
                source_identity: {
                  doc_id: "doc-review",
                  file_id: "file-review",
                  page_no: 6,
                },
                evidence_text_hash: "sha256:evidence-review",
              }],
            },
          },
        }}
      />,
    );

    assert.ok(view.getByText("相关文献原文"));
    assert.ok(view.getByText(/当前未生成结论性回答/));
    assert.ok(view.getByText("相关文献节选"));
    assert.ok(view.getByText(/不是正式引用，也不代表完整医学结论/));
    assert.ok(view.getByText("节选"));
    assert.ok(view.getByText("第 6 页"));
    assert.ok(view.getByText(/供用户核对的连续文献原文/));
    assert.equal(view.queryByText("查看依据"), null);
    assert.equal(view.queryByRole("button", { name: "使用模型通用知识补充" }), null);
    assert.equal(view.getByRole("link", { name: "查看文档" }).getAttribute("href"), "/library?category=my_files&file_id=file-review");
  });

  await test("evidence review omits navigation when no public file identity exists", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-evidence-review-no-file",
          answer: {
            answer_status: "evidence_review_required",
            answerability: "none",
            answer_text: "",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "相关原文",
              items: [{
                candidate_id: "candidate-review-no-file",
                exact_excerpt: "无法导航但仍可安全展示的节选。",
                excerpt_truncated: false,
                doc_id: "doc-review-no-file",
                doc_title: "指南.pdf",
                page_no: null,
                source_type: "prose",
                source_identity: { doc_id: "doc-review-no-file" },
                evidence_text_hash: null,
              }],
            },
          },
        }}
      />,
    );

    assert.ok(view.getByText("页码待核"));
    assert.equal(view.queryByRole("link", { name: "查看文档" }), null);
  });

  await test("related evidence document link encodes a special-character file id", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-related-special-file-id",
          answer: {
            answer_status: "not_found_in_document",
            answerability: "none",
            answer_text: "",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "相关原文",
              items: [{
                candidate_id: "candidate-special-file-id",
                exact_excerpt: "连续原文",
                excerpt_truncated: false,
                doc_id: "doc-special",
                doc_title: "指南.pdf",
                page_no: 1,
                source_type: "prose",
                source_identity: {
                  doc_id: "doc-special",
                  file_id: "a b&c=d",
                  page_no: 1,
                  version_id: null,
                  active_parse_run_id: "parse-special",
                  active_projection_id: "projection-special",
                },
                evidence_text_hash: null,
              }],
            },
          },
        }}
      />,
    );

    const link = view.getByRole("link", { name: "查看文档" });
    assert.equal(link.getAttribute("href"), "/library?category=my_files&file_id=a+b%26c%3Dd");
    assert.equal(link.getAttribute("href")?.includes("/library/files/"), false);
  });

  await test("related evidence hides the document link for an empty file id", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-related-empty-file-id",
          answer: {
            answer_status: "not_found_in_document",
            answerability: "none",
            answer_text: "",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "相关原文",
              items: [{
                candidate_id: "candidate-empty-file-id",
                exact_excerpt: "连续原文",
                excerpt_truncated: false,
                doc_id: "doc-empty",
                doc_title: "指南.pdf",
                page_no: 1,
                source_type: "prose",
                source_identity: {
                  doc_id: "doc-empty",
                  file_id: "   ",
                  page_no: 1,
                  version_id: null,
                  active_parse_run_id: "parse-empty",
                  active_projection_id: "projection-empty",
                },
                evidence_text_hash: null,
              }],
            },
          },
        }}
      />,
    );

    assert.equal(view.queryByRole("link", { name: "查看文档" }), null);
  });

  await test("none related evidence stays hidden", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-related-none",
          answer: {
            answer_status: "not_found_in_document",
            answerability: "none",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "none",
              message: "未能从文献中形成可验证答案。以下为检索到的相关原文片段，仅供核对，不代表完整医学结论。",
              items: [],
            },
          },
        }}
      />,
    );

    assert.equal(view.queryByTestId("related-evidence-preview"), null);
  });

  await test("composable answer displays every publication source with page original and link", () => {
    const publication = {
      schema_version: "document-source-excerpt-publication/v7",
      template_version: "document-source-excerpt-literal-markdown/v7",
      mode: "controlled_full_unit_excerpt",
      status: "published",
      body_markdown: "已发布原文",
      rendered_body_hash: `sha256:${"1".repeat(64)}`,
      document: { document_id: "doc-1", document_title: "PPI临床资料.pdf", source_file_id: "file-1" },
      excerpts: [{
        unit_ref: "unit-1", source_ref: `sha256:${"2".repeat(64)}`,
        document_id: "doc-1", source_type: "paragraph", text: "完整核验原文。",
        page_no: 7, locator: "page:7#paragraph:2", content_hash: `sha256:${"3".repeat(64)}`,
      }],
      sources: [{
        source_ref: `sha256:${"2".repeat(64)}`, document_id: "doc-1",
        document_title: "PPI临床资料.pdf", parse_run_id: "parse-1", projection_id: "projection-1",
        page_no: 7, locator: "page:7#paragraph:2", content_hash: `sha256:${"3".repeat(64)}`,
      }],
      medical_support: "not_evaluated",
      answer_completeness: "not_evaluated",
      patient_applicability: "not_evaluated",
      publication_hash: `sha256:${"4".repeat(64)}`,
    };
    const envelope = {
      messageId: "mixed-message-1",
      publications: [publication],
      answer: {
        answer_status: "answered",
        answerability: "not_evaluated",
        answer_origin: "document_evidence",
        answer_text: "普通任务和资料结果",
        answer_markdown: "普通任务和资料结果",
        knowledge_citations: [],
        raw_block_matches: [],
        publication,
      },
    } as unknown as Envelope;
    const view = render(<ComposableEvidenceActions sessionId="session-1" envelope={envelope} />);
    assert.ok(view.getByText("资料依据"));
    assert.ok(view.getByText(/PPI临床资料\.pdf/));
    assert.equal(view.getAllByText(/第 7 页/).length, 3); // Group label, exact locator and original-page button.
    assert.ok(view.getByRole("button", {name:"第 7 页"}));
    assert.ok(view.getByText("建议核对原文"));
    assert.equal(requests.length, 0); // The original file is read only on click.
    assert.equal(view.getAllByText("完整核验原文。").length, 2); // Preview and retained original.
    const link = view.getByRole("link", { name: "打开对应资料" });
    assert.equal(link.getAttribute("href")?.includes("file-1"), true);
  });

  await test("truncated related evidence shows an external excerpt marker", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-related-truncated",
          answer: {
            answer_status: "not_found_in_selected_documents",
            answerability: "none",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            related_evidence: {
              status: "available",
              message: "未能从文献中形成可验证答案。以下为检索到的相关原文片段，仅供核对，不代表完整医学结论。",
              items: [{
                candidate_id: "candidate-truncated",
                exact_excerpt: "没有省略号进入逐字引文",
                excerpt_truncated: true,
                doc_id: "doc-2",
                doc_title: "指南.pdf",
                page_no: 3,
                source_type: "prose",
                source_identity: {
                  doc_id: "doc-2",
                  file_id: null,
                  page_no: 3,
                  version_id: "version-2",
                  active_parse_run_id: null,
                  active_projection_id: null,
                },
                evidence_text_hash: null,
              }],
            },
          },
        }}
      />,
    );

    assert.ok(view.getByText("节选"));
    assert.ok(view.getByText(/没有省略号进入逐字引文/));
    assert.equal(view.queryByRole("link", { name: "查看文档" }), null);
  });

  await test("direct and partial answers suppress related evidence defensively", () => {
    const related = {
      status: "available" as const,
      message: "不应显示",
      items: [{
        candidate_id: "candidate-hidden",
        exact_excerpt: "不应显示的相关原文",
        excerpt_truncated: false,
        doc_id: "doc-hidden",
        doc_title: "隐藏文档",
        page_no: 1,
        source_type: "prose" as const,
        source_identity: {
          doc_id: "doc-hidden",
          file_id: null,
          page_no: 1,
          version_id: "version-hidden",
          active_parse_run_id: null,
          active_projection_id: null,
        },
        evidence_text_hash: null,
      }],
    };
    const answers: Envelope["answer"][] = [
      {
        answer_status: "answered",
        answerability: "direct",
        answer_text: "正式直接答案",
        evidence_tier: "source_document",
        knowledge_citations: [],
        raw_block_matches: [],
        related_evidence: related,
      },
      {
        answer_status: "partial",
        answerability: "partial",
        answer_text: "正式部分答案",
        evidence_tier: "source_document",
        knowledge_citations: [],
        raw_block_matches: [],
        related_evidence: related,
      },
    ];

    for (const answer of answers) {
      cleanup();
      const view = render(
        <DocumentGroundedAnswerCard
          sessionId="session-1"
          envelope={{ messageId: `assistant-${answer.answer_status}`, answer }}
        />,
      );
      assert.equal(view.queryByTestId("related-evidence-preview"), null);
      assert.equal(view.queryByText("不应显示的相关原文"), null);
      assert.equal(view.queryByText("相关文献原文"), null);
      assert.equal(view.queryByText(/当前未生成结论性回答/), null);
    }
  });

  await test("structural direct does not inherit evidence-review presentation", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-structural-direct",
          answer: {
            answer_status: "answered",
            answerability: "direct",
            answer_text: "表格中该单元格的值为 10。",
            evidence_tier: "source_document",
            knowledge_citations: [],
            raw_block_matches: [{
              source_key: "structural-public-source",
              page_no: 2,
              matched_excerpt: "值为 10",
            }],
          },
        }}
      />,
    );

    assert.ok(view.getByText("表格中该单元格的值为 10。"));
    assert.equal(view.queryByText("相关文献原文"), null);
    assert.equal(view.queryByText("相关文献节选"), null);
  });

  await test("partial answer exposes the narrower supplement action once", () => {
    let requested = 0;
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-message-80-partial",
          answer: {
            answer_status: "partial",
            answerability: "partial",
            answer_text: "文献已覆盖的部分。",
            missing_information: "尚未覆盖的部分",
            evidence_tier: "source_document",
            knowledge_citations: [],
            raw_block_matches: [],
          },
        }}
        onRequestModelGeneral={() => { requested += 1; }}
      />,
    );
    fireEvent.click(view.getByRole("button", { name: "用模型补充未覆盖部分" }));
    assert.equal(requested, 1);
  });

  await test("model-general answer keeps its warning label and never renders sources", () => {
    const view = render(
      <DocumentGroundedAnswerCard
        sessionId="session-1"
        envelope={{
          messageId: "assistant-message-81",
          answer: {
            answer_status: "model_general_answer",
            answer_origin: "model_general_knowledge",
            answerability: "none",
            answer_text: "这是模型通用知识。",
            evidence_tier: "none",
            knowledge_citations: [],
            raw_block_matches: [],
            limitations: ["model_general_knowledge", "not_verified_by_document"],
          },
        }}
      />,
    );
    assert.ok(view.getByText("模型通用知识补充"));
    assert.ok(view.getByText("未经当前文献验证"));
    assert.equal(view.queryByText("查看依据"), null);
    assert.equal(view.queryByRole("button", { name: "使用模型通用知识补充" }), null);
  });

  cleanup();
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed > 0 ? 1 : 0);
}

void run();
