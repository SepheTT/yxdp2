import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordPage, PatientRecordProgress } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "Event", "MouseEvent"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
let poll: (() => void) | null = null;
let cleared = 0;
Object.defineProperty(dom.window, "setInterval", { configurable: true, value: (callback: () => void) => { poll = callback; return 1; } });
Object.defineProperty(dom.window, "clearInterval", { configurable: true, value: () => { poll = null; cleared++; } });

const running: PatientRecordProgress = {
  version_id: "v", parse_run_id: "run", voided: false, total_pages: 119,
  processed_pages: 68, success_pages: 65, failed_pages: 3, pending_pages: 51,
  low_confidence_pages: 2, needs_review_pages: 1, suspected_blank_pages: 0,
  stage: "partially_readable", recognition_status: "running", updated_at: "t1",
};
const complete: PatientRecordProgress = {
  ...running, processed_pages: 119, success_pages: 116, pending_pages: 0,
  stage: "readable", recognition_status: "complete", updated_at: "t2",
};
const failedPage: PatientRecordPage = {
  parse_run_id: "run", page_no: 34, status: "failed", recognition_method: "ocr",
  quality_grade: "识别失败", failure_reason: "识别服务暂时无响应", attempts: 2,
  updated_at: "t1", quality_reasons: [], quality_signals: [], geometry: null,
};
let current = running;
let retried: number[][] = [];
let progressCalls = 0;
let pageCalls=0;let snapshotRetries=0;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    getPatientRecordProgress: async () => { progressCalls++; return current; },
    listPatientRecordPages: async () => { pageCalls++;return { items: [failedPage], total: 1 }; },
    retryPatientRecordSnapshot: async () => {snapshotRetries++;current={...current,operation_status:"queued",recognition_status:"running"};return {status:"queued"};},
    retryPatientRecordPages: async (_id: string, numbers: number[]) => {
      retried.push(numbers); return { scheduled_pages: numbers };
    },
  },
} as never;

test("maintenance remains active under the global pause and stops on failure", async () => {
  const { act, cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  const rebuilding = "病历结构已更新，用药整理正在重建。本次先按病历原文查找。";
  current = { ...complete,
    document_structure: { status: "complete", label: "目录", completed_windows: 1, total_windows: 1 },
    sourceqa_index: { status: "complete" },
    facts: { status: "running", label: "用药整理", completed: 1, total: 3, failed: 0,
      reason: "stale_structure", maintenance_status: "running", notice: rebuilding },
  };
  render(<RecordProgress versionId="v" canRetry={false} />);
  await waitFor(() => {
    assert.ok(screen.getByText(`整理分类信息：${rebuilding}`));
    assert.ok(poll);
  });
  const failed = "病历结构已更新，用药整理暂未完成。你可以先查看原文；需要完整用药清单的检查请稍后重试。";
  current = { ...current, facts: { ...current.facts!, status: "failed", maintenance_status: "failed", notice: failed } };
  await act(async () => { poll?.(); });
  await waitFor(() => assert.ok(screen.getByText(`整理分类信息：${failed}`)));
  assert.equal(poll, null);
  cleanup(); current = running;
});

test("real progress polls while running, stops at completion, and retries a failed page", async () => {
  const { act, cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  render(<RecordProgress versionId="v" canRetry onPage={() => {}} />);
  await waitFor(() => assert.match(screen.getByRole("status").textContent ?? "", /68\/119 页：成功 65 页 · 失败 3 页 · 待处理 51 页/));
  assert.ok(poll);
  assert.ok(screen.getByText("关闭页面也会继续处理"));
  fireEvent.click(screen.getByRole("button", { name: "展开" }));
  await waitFor(() => assert.ok(screen.getByText(/第 34 页：识别服务暂时无响应/)));
  fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await waitFor(() => assert.deepEqual(retried, [[34]]));
  await waitFor(() => assert.ok(progressCalls >= 2 && poll));
  current = complete;
  await act(async () => { poll?.(); });
  await waitFor(() => assert.match(screen.getByRole("status").textContent ?? "", /逐页识别已结束 119\/119/));
  assert.equal(poll, null);
  assert.ok(cleared > 0);
  cleanup();
});

test("document directory stage remains visible and polling continues after recognition", async () => {
  const { act, cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  current = { ...complete, document_structure: { status: "running", label: "整理文书目录",
    completed_windows: 2, total_windows: 4 } };
  render(<RecordProgress versionId="v" canRetry={false} />);
  fireEvent.click(screen.getByRole("button", { name: "展开" }));
  await waitFor(() => assert.ok(screen.getAllByText(/整理文书目录：进行中（2\/4）/).length));
  assert.ok(poll);
  current = { ...current, document_structure: { ...current.document_structure!, status: "complete" } };
  await act(async () => { poll?.(); });
  await waitFor(() => assert.ok(screen.getAllByText(/整理文书目录：已完成/).length));
  assert.equal(poll, null);
  cleanup();
});

test("classification stage shows completed work and keeps polling until publication", async () => {
  const { act, cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  current = { ...complete,
    document_structure: { status: "complete", label: "整理文书目录", completed_windows: 4, total_windows: 4 },
    facts: { status: "running", label: "整理分类信息", completed: 2, total: 5, failed: 0 },
  };
  render(<RecordProgress versionId="v" canRetry={false} />);
  fireEvent.click(screen.getByRole("button", { name: "展开" }));
  await waitFor(() => assert.ok(screen.getAllByText(/整理分类信息：整理中（2\/5）/).length));
  assert.ok(poll);
  current = { ...current, facts: { ...current.facts!, status: "published", completed: 5 } };
  await act(async () => { poll?.(); });
  await waitFor(() => assert.ok(screen.getAllByText(/整理分类信息：已整理/).length));
  assert.equal(poll, null);
  cleanup();
});


test("paused classification stops polling and says the original stays readable", async () => {
  const { act, cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  current = { ...complete,
    document_structure: { status: "complete", label: "整理文书目录", completed_windows: 4, total_windows: 4 },
    facts: { status: "running", label: "整理分类信息", completed: 0, total: 0, failed: 0 },
  };
  render(<RecordProgress versionId="v" canRetry={false} />);
  await waitFor(() => assert.ok(poll));
  current = { ...current, facts: { status: "paused", label: "整理分类信息（已暂停）", completed: 0, total: 0, failed: 0 } };
  await act(async () => { poll?.(); });
  fireEvent.click(screen.getByRole("button", { name: "展开" }));
  await waitFor(() => assert.ok(screen.getAllByText(/整理分类信息：分类信息整理已停用；文书目录完成后即可运行，原文仍可查阅/).length));
  assert.equal(poll, null);
  cleanup();
});

test("QA index keeps polling after other stages and displays success or failure", async () => {
  const { act, cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  for (const status of ["complete", "failed"] as const) {
    current = { ...complete,
      document_structure: { status: "failed", label: "整理文书目录", completed_windows: 0, total_windows: 1 },
      sourceqa_index: { status: "pending" },
    };
    render(<RecordProgress versionId="v" canRetry={false} />);
    await waitFor(() => assert.ok(screen.getByText("问答索引：建立中")));
    assert.ok(poll);
    current = { ...current, sourceqa_index: { status, reason: "检索端点未获授权" } };
    await act(async () => { poll?.(); });
    await waitFor(() => assert.ok(screen.getByText(status === "complete" ? "问答索引：已完成" : "问答索引：失败：检索端点未获授权")));
    assert.equal(poll, null);
    cleanup();
  }
});


test("HIS progress counts details, polls and retries transcription without page APIs",async()=>{
  const {render,screen,waitFor,fireEvent,cleanup,act}=await import("@testing-library/react");
  const {RecordProgress}=await import("./RecordProgress");
  current={...running,source_kind:"mda_medcase",total_pages:0,processed_pages:0,total_details:2,processed_details:0,
    operation_status:"queued",operation_id:"op",read_at:"2026-10-08T12:00:00Z"};
  const before=pageCalls;
  render(<RecordProgress versionId="his" canRetry />);
  await waitFor(()=>assert.match(screen.getByRole("status").textContent??"",/0\/2 条明细/));
  assert.ok(poll);assert.equal(screen.queryByRole("button",{name:"展开"}),null);
  current={...current,recognition_status:"complete",operation_status:"failed"};
  await act(async()=>{poll?.();});
  await waitFor(()=>assert.ok(screen.getByRole("button",{name:"重试转录"})));
  fireEvent.click(screen.getByRole("button",{name:"重试转录"}));
  await waitFor(()=>assert.equal(snapshotRetries,1));
  await waitFor(()=>assert.ok(poll));
  current={...current,recognition_status:"complete",operation_status:"succeeded",processed_details:2};
  await act(async()=>{poll?.();});
  await waitFor(()=>assert.match(screen.getByRole("status").textContent??"",/2\/2 条明细/));
  assert.equal(poll,null);assert.equal(pageCalls,before);
  assert.equal(screen.queryByText(/数据截至现在/),null);
  cleanup();
});


test("zero-detail snapshot shows a terminal explanation and Beijing read time", async () => {
 const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
 const { RecordProgress } = await import("./RecordProgress");
 current={...running,source_kind:"mda_medcase",total_details:0,processed_details:0,read_at:"2026-10-08T16:19:25.366059+00:00",operation_status:"queued"};
 render(<RecordProgress versionId="empty" canRetry />);
 await waitFor(()=>assert.match(screen.getByRole("status").textContent??"",/HIS 中这次就诊没有病历内容/));
 assert.ok(screen.getByText("读取时间：10月9日 00:19"));
 assert.equal(document.body.textContent?.includes("等待处理"),false);
 assert.equal(poll,null);cleanup();
});

test("compact hospital detail gives a single status line and preserves the same-version read overview", async () => {
  const { render, fireEvent, screen, cleanup } = await import("@testing-library/react");
  const { RecordProgress } = await import("./RecordProgress");
  current = { ...complete, source_kind: "mda_medcase", total_details: 3, processed_details: 3, is_readable: true,
    read_at: "2026-11-14T16:05:25Z", operation_status: "succeeded",
    document_structure: { status: "complete", label: "目录", completed_windows: 1, total_windows: 1 } };
  try {
    render(<RecordProgress versionId="v" canRetry={false} compact />);
    await screen.findByText("已读入 · 11-15");
    const disclosure = screen.getByText("读入详情");
    assert.equal(disclosure.closest("details")?.open, false);
    fireEvent.click(disclosure);
    assert.equal(disclosure.closest("details")?.open, true);
    assert.ok(screen.getByText("3 / 3 条明细"));
  } finally { cleanup(); }
});
