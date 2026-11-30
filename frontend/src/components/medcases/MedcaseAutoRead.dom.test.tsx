import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { MedcaseAutoRead } from "@/lib/hospital-api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true });
const retries: string[] = [];
const apiPath = require.resolve("@/lib/hospital-api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  retryMedcaseAutoRead: async (id: string) => { retries.push(id); },
} } as never;
const { MedcaseAutoReadStatus, MedcaseReadStatus } = require("./MedcaseAutoRead");
const { isMedcaseReadActive } = require("./medcase-format");

test("auto-read distinguishes review, processing and completed; retries only local read", async () => {
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const base: MedcaseAutoRead = { job_id: "job", kind: "inpatient", mc_code: "SYN-1", remote_task_id: "task",
    status: "needs_manual", error_code: "AUTO_READ_IDENTITY_CONFLICT", version_id: "version", encounter_id: null,
    updated_at: "2026-11-11", can_retry: true };
  let refreshed = 0;
  const refresh = () => { refreshed++; };
  const view = render(<MedcaseAutoReadStatus job={base} enabled refresh={refresh} />);
  assert.ok(screen.getByText("待人工处理"));
  assert.match(screen.getByRole("link", { name: "人工确认" }).getAttribute("href")!, /\/patient-records\/uploads\/version/);
  fireEvent.click(screen.getByRole("button", { name: "重试读入" }));
  await waitFor(() => assert.equal(refreshed, 1));
  assert.deepEqual(retries, ["job"]);
  view.rerender(<MedcaseAutoReadStatus job={{ ...base, status: "processing", encounter_id: "encounter", error_code: null, can_retry: false }} enabled={false} refresh={refresh} />);
  assert.ok(screen.getByText("自动读入已暂停"));
  view.rerender(<MedcaseAutoReadStatus job={{ ...base, status: "succeeded", encounter_id: "encounter", error_code: null, can_retry: false }} enabled refresh={refresh} />);
  assert.ok(screen.getByText("已完成"));
  assert.match(screen.getByRole("link", { name: "查看病历" }).getAttribute("href")!, /\/patient-records\/encounter\?version=version/);
  assert.equal(screen.queryByRole("button", { name: "重试读入" }), null);
  cleanup();
});

test("waiting, historical and stalled states use distinct read labels", async () => {
  const { render, screen, cleanup } = await import("@testing-library/react");
  const base = { detail_count: 2, version_id: null, encounter_id: null,
    has_version: true, status: "not_ready", using_previous: false, job: null };
  const view = render(<MedcaseReadStatus state={base} />);
  assert.ok(screen.getByText("尚未就绪"));
  assert.equal(isMedcaseReadActive({ read_state: base }), false);

  const waiting = { ...base, status: "waiting_processing" };
  view.rerender(<MedcaseReadStatus state={waiting} />);
  assert.ok(screen.getByText("等待整理"));
  assert.equal(isMedcaseReadActive({ read_state: waiting }), true);
  assert.equal(screen.queryByText("正在读入"), null);

  const stalled = { ...base, status: "failed", version_id: "earlier", encounter_id: "encounter",
    using_previous: true, job: { job_id: "job", kind: "manual", mc_code: "SYN-1", remote_task_id: null,
      status: "failed", error_code: "AUTO_READ_PROCESSING_STALLED", version_id: null, encounter_id: null,
      updated_at: "2026-11-19", can_retry: true } satisfies MedcaseAutoRead };
  view.rerender(<MedcaseReadStatus state={stalled} />);
  assert.ok(screen.getByText("病历整理长时间无进展，可重试读入。"));
  assert.ok(screen.getByText("当前使用上次成功读入的版本"));
  assert.equal(isMedcaseReadActive({ read_state: stalled }), false);
  cleanup();
});
