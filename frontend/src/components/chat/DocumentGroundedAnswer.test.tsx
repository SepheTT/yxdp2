import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/chat/session-1" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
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
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { DocumentGroundedAnswerCard } = await import("./DocumentGroundedAnswer");
  type Envelope = React.ComponentProps<typeof DocumentGroundedAnswerCard>["envelope"];
  const requests: Array<{ url: string; method: string; body: Record<string, unknown> | null }> = [];

  Object.defineProperty(globalThis, "fetch", {
    configurable: true,
    value: async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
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

  await test("reviewed conclusion and disclaimer share one compact header while evidence stays distinct", () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    const heading = view.getByText("已审核结论");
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

  await test("thumbs up toggles on and off without using latest", async () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    fireEvent.click(view.getByRole("button", { name: "这条回答正确" }));
    await waitFor(() => assert.equal(requests.length, 1));
    assert.equal(requests[0].method, "PUT");
    assert.equal(requests[0].body?.reaction, "up");
    assert.ok(requests[0].url.includes("assistant-message-42"));
    assert.equal(requests[0].url.includes("latest"), false);

    fireEvent.click(view.getByRole("button", { name: "取消正确反馈" }));
    await waitFor(() => assert.equal(requests.length, 2));
    assert.equal(requests[1].body?.reaction, "none");
  });

  await test("thumbs down collects an issue type and a second click cancels it", async () => {
    const view = render(<DocumentGroundedAnswerCard sessionId="session-1" envelope={approvedEnvelope} />);
    fireEvent.click(view.getByRole("button", { name: "这条回答有问题" }));
    assert.ok(view.getByText("这条回答有什么问题？"));
    fireEvent.click(view.getByRole("radio", { name: "内容有遗漏" }));
    fireEvent.change(view.getByPlaceholderText("可选：补充说明具体哪里不对"), { target: { value: "缺少妊娠期建议" } });
    fireEvent.click(view.getByRole("button", { name: "保存反馈" }));
    await waitFor(() => assert.equal(requests.length, 1));
    assert.equal(requests[0].body?.reaction, "down");
    assert.equal(requests[0].body?.case_type, "missing_knowledge");
    assert.equal(requests[0].body?.note, "缺少妊娠期建议");
    assert.ok(view.getByRole("button", { name: "取消问题反馈" }));
    assert.ok(view.getByRole("button", { name: "修改反馈" }));

    fireEvent.click(view.getByRole("button", { name: "取消问题反馈" }));
    await waitFor(() => assert.equal(requests.length, 2));
    assert.equal(requests[1].body?.reaction, "none");
  });

  await test("gap answer labels raw text as pending review instead of formal evidence", () => {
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
    assert.ok(view.getByText("原文定位（待审核）"));
    assert.equal(view.queryByText("原文证据"), null);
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
    assert.ok(view.getByText("多文档已审核结论"));
    assert.ok(view.getByText("指南 A"));
    assert.ok(view.getByText("指南 B"));
    assert.ok(view.getByText(/未自动合并或裁决差异/));
    assert.equal(view.queryByTestId("document-answer-feedback"), null);
    assert.equal(view.queryByRole("button", { name: "查看完整原文" }), null);
    assert.equal(requests.length, 0);
  });

  cleanup();
  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed > 0 ? 1 : 0);
}

void run();
