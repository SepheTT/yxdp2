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

const tablePath = require.resolve("@/components/RunReportTableBatch");
require.cache[tablePath] = {
  id: tablePath,
  filename: tablePath,
  loaded: true,
  exports: { RunReportTableBatch: () => <div data-testid="table-module">表格结果模块</div> },
} as never;

const { fireEvent, render, cleanup } = require("@testing-library/react") as typeof import("@testing-library/react");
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
    table_batch_report: { schema_version: "v2", rows: [] },
  },
  events: [],
  platform_context: {} as SkillRunDetail["platform_context"],
};

{
  const view = render(<RunResultRenderer detail={detail} />);
  assert.match(view.container.textContent || "", /这是可直接阅读的运行结论/);
  assert.match(view.container.textContent || "", /答复单\.docx/);
  assert.match(view.container.textContent || "", /仍需人工复核/);
  assert.ok(view.getByTestId("table-module"));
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
      statusLabel="运行完成"
      onRunAgain={() => { rerunRequested = true; }}
      workspace={<div>模块化结果</div>}
      records={<div>文字执行记录</div>}
    />,
  );
  fireEvent.click(view.getByRole("button", { name: "再次运行" }));
  assert.equal(rerunRequested, true);
  assert.match(view.container.textContent || "", /模块化结果/);
  assert.doesNotMatch(view.container.textContent || "", /文字执行记录/);
  fireEvent.click(view.getByRole("tab", { name: "执行记录" }));
  assert.match(view.container.textContent || "", /文字执行记录/);
  assert.doesNotMatch(view.container.textContent || "", /模块化结果/);
  cleanup();
}

console.log("Run Workbench DOM tests passed");
