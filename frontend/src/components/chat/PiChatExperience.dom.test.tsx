/**
 * Run with: npx tsx src/components/chat/PiChatExperience.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import { mock } from "./entry-audit-test-support";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/chat/session-1" });
Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
for (const name of ["HTMLElement", "Element", "Node", "Event", "CustomEvent", "MutationObserver"]) {
  Object.defineProperty(globalThis, name, {
    value: (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => window.setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => window.clearTimeout(handle),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

mock("../../lib/auth-context",{useOptionalAuth:()=>({user:{role:"admin"},loading:false})});

async function main() {
  const { cleanup, fireEvent, render, within } = await import("@testing-library/react");
  const { GroundedCitationMarkdown } = await import("./GroundedCitationMarkdown");
  const { PiChatExecutionRail } = await import("./PiChatExecutionRail");

  const grounding = {
    status: "used" as const,
    scope: "skill_kb",
    sources: [
      {
        source_ref: "source-secret-a",
        source_kind: "kb" as const,
        document_id: "document-secret-a",
        document_name: "抗菌药物临床应用指导原则",
        chunk_id: "chunk-secret-a",
        page_no: 12,
        locator_kind: "chunk" as const,
        excerpt: "围手术期预防用药一般不超过 24 小时。",
        usage: "citation" as const,
      },
      {
        source_ref: "source-secret-b",
        source_kind: "kb" as const,
        document_id: "document-secret-b",
        document_name: "头孢曲松说明书",
        chunk_id: "chunk-secret-b",
        page_no: 8,
        locator_kind: "chunk" as const,
        excerpt: "应根据患者情况调整给药方案。",
        usage: "citation" as const,
      },
    ],
  };

  let selected = "";
  const cited = render(
    <GroundedCitationMarkdown
      content={'结论依据：《抗菌药物临床应用指导原则》第12页；并依据：《头孢曲松说明书》第8页。\n\n[普通链接](#pi-citation-1-0)\n\n`依据：《头孢曲松说明书》第8页`'}
      grounding={grounding}
      onSelectSource={(sourceRef) => { selected = sourceRef; }}
    />,
  );
  const citations = cited.getAllByTestId("pi-inline-citation");
  assert.equal(citations.length, 2, "each uniquely bound prose citation becomes interactive; code stays literal");
  assert.equal(cited.getByRole("link", { name: "普通链接" }).getAttribute("href"), "#pi-citation-1-0");
  fireEvent.click(citations[1]);
  assert.equal(selected, "source-secret-b");
  assert.equal(cited.container.textContent?.includes("source-secret-a"), false);
  assert.equal(cited.container.textContent?.includes("document-secret-a"), false);
  cleanup();

  selected = "";
  const shortCitations = render(
    <GroundedCitationMarkdown
      content={"第一项 [1]，第二项 [2]，不存在的编号保持普通文本 [9]。"}
      grounding={grounding}
      onSelectSource={(sourceRef) => { selected = sourceRef; }}
    />,
  );
  const shortButtons = shortCitations.getAllByTestId("pi-inline-citation");
  assert.equal(shortButtons.length, 2, "only host-projected short ids become interactive");
  fireEvent.click(shortButtons[1]);
  assert.equal(selected, "source-secret-b");
  assert.ok(shortCitations.container.textContent?.includes("[9]"));
  cleanup();

  selected = "";
  const sameDocumentPage = { ...grounding.sources[0], source_ref: "source-secret-c", page_no: 21, excerpt: "另一页的完整原文。" };
  const fastCitations = render(<GroundedCitationMarkdown content="第一句 [1]，第二句 [2]，第三句 [3]。"
    grounding={{ ...grounding, sources: [...grounding.sources, sameDocumentPage] }}
    showExcerpts onSelectSource={sourceRef => { selected = sourceRef; }} />);
  assert.equal(fastCitations.queryByText("另一页的完整原文。"), null);
  fireEvent.click(fastCitations.getByRole("button", { name: /查看引用 2/ }));
  const second = fastCitations.getByTestId("inline-citation-excerpt");
  assert.match(second.textContent ?? "", /头孢曲松说明书 · 第 8 页/);
  assert.ok(within(second).getByText("应根据患者情况调整给药方案。"));
  assert.equal(selected, "", "opening an excerpt does not request the file preview");
  cleanup();
  const thirdCitation = render(<GroundedCitationMarkdown content="第三句 [3]。"
    grounding={{ ...grounding, sources: [...grounding.sources, sameDocumentPage] }} showExcerpts />);
  fireEvent.click(thirdCitation.getByRole("button", { name: /查看引用 3/ }));
  assert.match(thirdCitation.getByTestId("inline-citation-excerpt").textContent ?? "", /第 21 页另一页的完整原文/);
  cleanup();

  const activity = {
    contract_version: "pi_chat_activity/v1" as const,
    snapshot_seq: 4,
    revision: "a".repeat(64),
    run_status: "success" as const,
    duration_ms: 4200,
    actions: [
      {
        action_id: "tool:1",
        kind: "knowledge_search" as const,
        title: "检索：奥美拉唑适应证",
        summary: "知识库检索 · 5 条结果",
        status: "success" as const,
        duration_ms: 1200,
      },
      {
        action_id: "finalize:1",
        kind: "finalization" as const,
        title: "生成并验证回答",
        status: "success" as const,
        duration_ms: 800,
      },
    ],
    summary: { tool_calls: 1, adopted_documents: 2, verification: "passed" as const },
    admin: {
      run_id: "run-admin-only",
      finalization_receipt_id: "finalization-admin-only",
      completion_receipt_id: "completion-admin-only",
      model_calls: 2,
      verification: "passed" as const,
    },
  };
  const rail = render(
    <PiChatExecutionRail
      activity={activity}
      grounding={grounding}
      selectedRef="source-secret-b"
      onSelectRef={() => {}}
    />,
  );
  const desktop = within(rail.getByTestId("pi-execution-rail"));
  assert.equal(desktop.getAllByTestId("pi-activity-action").length, 2);
  assert.equal(rail.queryAllByTestId("execution-timeline").length,1,"one responsive timeline, not duplicated desktop/mobile trees");
  assert.equal(desktop.getByRole("list",{name:"执行步骤"}).querySelectorAll("button, details").length,0);
  fireEvent.click(desktop.getByRole("button",{name:"收起过程（2）"}));
  assert.equal(desktop.queryByTestId("pi-activity-action"),null);
  assert.ok(rail.getByText("2 份"),"citations remain available independently of collapsing process");
  fireEvent.click(desktop.getByRole("button",{name:"查看过程（2）"}));
  assert.ok(desktop.getByText("检索：奥美拉唑适应证"));
  assert.equal(desktop.getAllByText(/已完成/).length >= 2, true);
  assert.ok(rail.getByText("2 份"));
  assert.ok(rail.getByText("应根据患者情况调整给药方案。"));
  assert.equal(desktop.queryByText("run-admin-only"), null);
  const diagnostics=desktop.getByText("技术详情").closest("details")!;
  diagnostics.open=true;fireEvent(diagnostics,new window.Event("toggle"));
  assert.ok(desktop.getByText("run-admin-only"));
  cleanup();

  const statusRail = render(
    <PiChatExecutionRail
      activity={{
        ...activity,
        run_status: "running",
        actions: [
          { ...activity.actions[0], action_id: "running", title: "动作进行", status: "running" },
          { ...activity.actions[0], action_id: "success", title: "动作成功", status: "success" },
          { ...activity.actions[0], action_id: "failed", title: "动作失败", status: "failed" },
          { ...activity.actions[0], action_id: "cancelled", title: "动作停止", status: "cancelled" },
        ],
      }}
      grounding={null}
      onSelectRef={() => {}}
    />,
  );
  const statusRows = within(statusRail.getByTestId("pi-execution-rail")).getAllByTestId("pi-activity-action");
  assert.ok(within(statusRows[0]).getByText(/进行中/));
  assert.ok(within(statusRows[1]).getByText(/已完成/));
  assert.ok(within(statusRows[2]).getByText(/没跑完/));
  assert.ok(within(statusRows[3]).getByText(/已停止/));
  cleanup();

  const starting = render(
    <PiChatExecutionRail activity={undefined} grounding={null} onSelectRef={() => {}} />,
  );
  const startingDesktop = within(starting.getByTestId("pi-execution-rail"));
  assert.ok(startingDesktop.getByTestId("pi-activity-skeleton"));
  assert.equal(startingDesktop.queryByTestId("pi-activity-action"), null);
  assert.equal(startingDesktop.queryByText("理解问题"), null);
  cleanup();

  const fastPending = render(
    <PiChatExecutionRail
      activity={undefined}
      grounding={null}
      pendingKind="kb_fast_answer"
      pendingProgress={{ stage: "retrieving", message: "正在检索并核验资料" }}
      onSelectRef={() => {}}
    />,
  );
  const fastPendingDesktop = within(fastPending.getByTestId("pi-execution-rail"));
  assert.ok(fastPendingDesktop.getByText("资料检索"));
  assert.ok(fastPendingDesktop.getByText("正在检索并核验资料"));
  assert.equal(fastPendingDesktop.getByTestId("pi-kb-fast-progress").getAttribute("data-stage"), "retrieving");
  assert.equal(fastPendingDesktop.queryByTestId("pi-activity-action"), null);
  assert.equal(fastPendingDesktop.queryByText(/个实际动作/), null);
  cleanup();

  // The mode label follows what the run did: calling a capability is task handling.
  const label = (props: Record<string, unknown>) => {
    const view = render(<PiChatExecutionRail grounding={null} onSelectRef={() => {}} {...props} />);
    const rail = view.getByTestId("pi-execution-rail");
    const text = rail.textContent || "";
    cleanup();
    return text;
  };
  assert.match(label({ activity: { ...activity, actions: [{ ...activity.actions[0], kind: "skill_call" }] } }), /任务处理/);
  assert.match(label({ activity: { ...activity, actions: [{ ...activity.actions[0], kind: "knowledge_search" }] } }), /回答与核对/);
  assert.match(label({ pendingKind: "task" }), /任务处理/);
  assert.match(label({}), /回答与核对/);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
