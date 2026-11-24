/**
 * Run with: npx tsx src/components/skill-run/RunWorkbench.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/skill-runs/run-1" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...props }, ref) => <a ref={ref} href={href} {...props}>{children}</a>,
    ),
  },
} as never;

const sourcePath = require.resolve("@/components/knowledge-sources/AnswerSourcesWithPreview");
require.cache[sourcePath] = {
  id: sourcePath,
  filename: sourcePath,
  loaded: true,
  exports: { AnswerSourcesWithPreview: () => <div data-testid="sources-module">引用依据</div> },
} as never;

const platformPath = require.resolve("@/components/review-detail/PlatformContextSection");
require.cache[platformPath] = {
  id: platformPath,
  filename: platformPath,
  loaded: true,
  exports: { PlatformContextSection: () => <div data-testid="platform-module">平台上下文</div> },
} as never;

const structuredPath = require.resolve("@/components/shared/StructuredResultPreview");
require.cache[structuredPath] = {
  id: structuredPath,
  filename: structuredPath,
  loaded: true,
  exports: { StructuredResultPreview: () => <div data-testid="structured-module">结构化结果模块</div> },
} as never;

let authRole = "member";
const authPath = require.resolve("@/lib/auth-context");
const existingAuth = require(authPath);
require.cache[authPath] = {
  id: authPath, filename: authPath, loaded: true,
  exports: { ...existingAuth, useOptionalAuth: () => ({ user: { role: authRole }, loading: false }) },
} as never;

const { fireEvent, render, cleanup, act } = require("@testing-library/react") as typeof import("@testing-library/react");
const { RunExecutionLog } = require("./RunExecutionLog") as typeof import("./RunExecutionLog");
const { RunResultRenderer } = require("./RunResultRenderer") as typeof import("./RunResultRenderer");
const { RunWorkbenchShell } = require("./RunWorkbenchShell") as typeof import("./RunWorkbenchShell");
type SkillRunDetail = import("@/lib/api").SkillRunDetail;
type SkillRunProgressEvent = import("@/lib/api").SkillRunProgressEvent;

const detail: SkillRunDetail = {
  run_id: "run-1",
  runner_scope: "general",
  status: "success",
  analysis_result: {
    output: "这是可直接阅读的运行结论。",
    artifacts: [{ name: "答复单.docx" }],
    warnings: ["仍需人工复核。"],
  },
  events: [],
  platform_context: {} as SkillRunDetail["platform_context"],
};

{
  const view = render(<RunResultRenderer detail={detail} />);
  assert.match(view.container.textContent || "", /这是可直接阅读的运行结论/);
  assert.match(view.container.textContent || "", /答复单\.docx/);
  assert.match(view.container.textContent || "", /仍需人工复核/);
  assert.ok(view.getByTestId("sources-module"));
  assert.ok(view.getByTestId("platform-module"));
  cleanup();
}

{
  const structuredDetail: SkillRunDetail = {
    ...detail,
    analysis_result: { output: { conclusion: "结构化结论" } },
    platform_context: null,
  };
  const view = render(<RunResultRenderer detail={structuredDetail} />);
  assert.ok(view.getByTestId("structured-module"));
  cleanup();
}

{
  const groupedEvents: SkillRunProgressEvent[] = [
    {
      event_id: "step-start",
      run_id: "run-1",
      seq: 1,
      event_type: "workflow_node_started",
      status: "running",
      category: "workflow",
      group: "workflow_step:abc123",
      title: "正在执行生成回答",
      summary: "工作流正在处理这一步",
      created_at: "2026-08-12T10:00:00Z",
    },
    {
      event_id: "step-finish",
      run_id: "run-1",
      seq: 2,
      event_type: "workflow_node_finished",
      status: "success",
      category: "workflow",
      group: "workflow_step:abc123",
      title: "生成回答已完成",
      summary: "这一步已处理完成",
      created_at: "2026-08-12T10:00:01Z",
    },
  ];
  const view = render(<RunExecutionLog runId="run-1" events={groupedEvents} runStatus="success" eventCount={2} />);
  assert.equal(view.container.querySelectorAll("article").length, 1, "one workflow step is rendered as one business record");
  assert.match(view.container.textContent || "", /生成回答已完成/);
  assert.doesNotMatch(view.container.textContent || "", /正在执行生成回答/);
  cleanup();
}

{
  const events: SkillRunProgressEvent[] = Array.from({ length: 500 }, (_, index) => ({
    event_id: `event-${index + 1}`,
    run_id: "run-1",
    seq: index + 1,
    event_type: index === 499 ? "completed" : "workflow_node_finished",
    status: index === 499 ? "success" : "done",
    category: "workflow",
    group: "workflow_steps",
    title: `业务步骤 ${index + 1}`,
    summary: `已完成第 ${index + 1} 项处理`,
    created_at: "2026-08-12T10:00:00Z",
  }));
  const view = render(<RunExecutionLog runId="run-1" events={events} runStatus="success" eventCount={500} />);
  assert.match(view.container.textContent || "", /业务步骤 1/);
  assert.match(view.container.textContent || "", /业务步骤 500/);
  assert.equal(view.container.querySelectorAll("article").length, 500, "all 500 business records stay accessible");
  assert.doesNotMatch(view.container.textContent || "", /payload|command|\/output\//);
  cleanup();
}

{
  let rerunRequested = false;
  const view = render(
    <RunWorkbenchShell
      title="制度问答助手"
      status={<span>已完成</span>}
      actions={<button onClick={() => { rerunRequested = true; }}>用这份材料再跑一次</button>}
      workspace={<div>模块化结果</div>}
      records={<div>文字执行记录</div>}
    />,
  );
  assert.ok(view.getByText("已完成"));
  fireEvent.click(view.getByRole("button", { name: "用这份材料再跑一次" }));
  assert.equal(rerunRequested, true);
  assert.match(view.container.textContent || "", /模块化结果/);
  assert.doesNotMatch(view.container.textContent || "", /文字执行记录/);
  fireEvent.click(view.getByRole("tab", { name: "执行过程" }));
  assert.match(view.container.textContent || "", /文字执行记录/);
  assert.doesNotMatch(view.container.textContent || "", /模块化结果/);
  cleanup();
}

{
  const { batchProcessProgress } = require("./batchCompletionCopy") as typeof import("./batchCompletionCopy");
  const completed = { total: 3, completed: 2, manual: 1, incomplete: 1, processing: 0, coverage_unknown: 0, label: "" };
  const summary = { status: "success", completion_counts: completed, items: [{ execution_status: "failed" }] };
  const progress = batchProcessProgress("success", summary);
  assert.equal(progress.completion, "2 份完成，1 份没跑完");
  assert.equal(progress.reason, "1 份运行失败，1 份仍需人工核对，可查看逐份结果。");
  assert.equal(batchProcessProgress("success", { ...summary, completion_counts: { ...completed, total: 4 } }).completion, "这次没有记录完成份数");
  assert.equal(batchProcessProgress("cancelled", { execution_status: "not_run" }).completion, "这批尚未开始检查");
  assert.equal(batchProcessProgress("success", { writing_counts: { completed: 2, unfinished: 0, running: 0 } }).completion, "2 份全部完成");

  const receipt: import("@/lib/check-result-completion").CheckCompletionValue = {
    state: "complete", label: "", coverage_known: true, expected: 1, checked: 1,
    manual_count: 0, issue_count: 0, can_claim_clear: true, pending: [], manual: [], stop_reasons: [],
  };
  assert.equal(batchProcessProgress("success", { counts: { total: 2 }, items: [
    { result_completion: receipt }, { result_completion: { ...receipt, state: "incomplete" } },
  ] }).completion, "1 份完成，1 份没跑完");
  assert.equal(batchProcessProgress("success", { counts: { total: 2 }, items: [
    { result_completion: receipt }, {},
  ] }).completion, "这次没有记录完成份数");

  const events: SkillRunProgressEvent[] = [{
    run_id: "r", seq: 1, title: "批量执行已结束", event_type: "workflow_node_finished", category: "workflow",
    status: "success", group: "workflow", created_at: "2026-10-01",
  }, {
    run_id: "child", seq: 2, title: "受限子运行调用", event_type: "tool_call_started", category: "tool",
    status: "running", group: "", created_at: "2026-10-01",
  }, {
    run_id: "child", seq: 3, title: "受限子运行事件", event_type: "workflow_node_finished", category: "workflow",
    status: "success", group: "", created_at: "2026-10-01",
  }];
  function run() {
    return <RunExecutionLog runId="r" events={events} batchProgress={progress} durationMs={50_000} runStatus="success" technicalAccess />;
  }
  const view = render(run());
  assert.ok(view.getByText("共用时 50 秒，2 份完成，1 份没跑完。"));
  assert.ok(view.getByText(progress.reason!));
  assert.equal(view.queryByText("技术详情"), null);
  authRole = "admin";
  view.rerender(run());
  assert.ok(view.getByText("技术详情"));
  assert.equal(view.queryByText("批量执行已结束"), null);
  const disclosure = view.container.querySelector("details")!;
  act(() => { disclosure.open = true; fireEvent(disclosure, new window.Event("toggle")); });
  assert.ok(view.getByText("批量执行已结束"));
  assert.equal(view.queryByText("受限子运行调用"), null);
  assert.equal(view.queryByText("受限子运行事件"), null);
  assert.ok(view.getByText(progress.reason!));
  cleanup();
}
console.log("Run Workbench DOM tests passed");
