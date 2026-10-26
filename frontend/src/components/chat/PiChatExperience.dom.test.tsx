/**
 * Run with: npx tsx src/components/chat/PiChatExperience.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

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
  // 2026-09-26 口径：思考一进入终态（正文已经出来）就**自动收起**（ExecutionProcessCard）。
  // 所以这里先点开再看内容。
  fireEvent.click(desktop.getByRole("button",{name:"查看过程（2）"}));
  assert.equal(desktop.getAllByTestId("pi-activity-action").length, 2);
  assert.equal(rail.queryAllByTestId("execution-timeline").length,1,"one responsive timeline, not duplicated desktop/mobile trees");
  assert.equal(desktop.getByRole("list",{name:"执行步骤"}).querySelectorAll("button, details").length,0);
  fireEvent.click(desktop.getByRole("button",{name:"收起过程（2）"}));
  assert.equal(desktop.queryByTestId("pi-activity-action"),null);
  // 「引用文献」块已按用户口径移到**答案正文之后**（ChatView 渲染 <AnswerSourceWorkspace/>），
  // 不再属于这条进程轨，所以这里不再断言 "2 份" / 摘录文本；那段位置由 ChatView 侧负责。
  fireEvent.click(desktop.getByRole("button",{name:"查看过程（2）"}));
  assert.ok(desktop.getByText("检索：奥美拉唑适应证"));
  assert.equal(desktop.getAllByText(/已完成/).length >= 2, true);
  assert.equal(desktop.queryByText("2 份"), null, "引用文献不再画在进程轨里（已移到答案下方）");
  assert.equal(desktop.queryByText("应根据患者情况调整给药方案。"), null);
  // 「技术详情」折叠块已按用户口径删除（"没啥用"）：原先点开才出现的 run_id 不再有任何入口。
  assert.equal(desktop.queryByRole("button", { name: /技术详情/ }), null, "技术详情入口已移除");
  assert.equal(desktop.queryByText("run-admin-only"), null);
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
  // 口径（2026-09-26，用户："这个改成耗时，然后也别居右了，居左吧"）：步骤行只在**非成功**状态
  // 才额外写状态词；成功行只写「耗时 X 秒」。所以成功行不该再出现「已完成」（那是卡片首行的词）。
  assert.equal(within(statusRows[1]).queryByText(/已完成/), null);
  assert.ok(within(statusRows[1]).getByText(/耗时/));
  assert.ok(within(statusRows[2]).getByText(/未完成/));
  assert.ok(within(statusRows[3]).getByText(/已停止/));
  cleanup();

  const starting = render(
    <PiChatExecutionRail activity={undefined} grounding={null} onSelectRef={() => {}} />,
  );
  // 口径（2026-09-25，用户："我发完问题之后，它会提示已提交，正在开始一个蓝加载特效，太丑了，
  // 第二个甚至都没什么必要。"）：还没有任何真实活动、也没有检索进度时**整块不渲染** ——
  // 见 PiChatExecutionRail.tsx 的 `if (!activity && !(isKbFastPending && pendingProgress)) return null;`。
  // 所以原先断言的「占位骨架 pi-activity-skeleton」已按该口径删除；
  // 这条与 `ChatView.pi-runtime.dom.test.tsx` 的口径一致（那里断言骨架数量为 0）。
  assert.equal(starting.queryByTestId("pi-execution-rail"), null);
  assert.equal(starting.queryByTestId("pi-activity-skeleton"), null);
  assert.equal(starting.queryByTestId("pi-activity-action"), null);
  assert.equal(starting.queryByText("理解问题"), null);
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
  assert.match(label({ activity: { ...activity, actions: [{ ...activity.actions[0], kind: "knowledge_search" }] } }), /增强核验/);
  assert.match(label({ pendingKind: "task" }), /任务处理/);
  assert.match(label({}), /增强核验/);
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
