import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node",
  "MutationObserver", "Event", "CustomEvent", "DocumentFragment", "NodeFilter", "HTMLInputElement"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.assign(globalThis, { getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });

const base: PatientRecordVersion = {
  version_id: "v1", encounter_id: "e1", uploaded_by: "a", upload_sequence: 1,
  original_name: "one.pdf", file_size_bytes: 1, created_at: "2026-09-25T10:00:00Z",
  status: "voided", revision: 2, processing_status: "success",
  processing: { recognition: { status: "success" }, classification: { status: "published" } },
};
const versions: PatientRecordVersion[] = [
  base,
  { ...base, version_id: "v2", upload_sequence: 2, status: "active",
    created_at: "2026-09-26T10:00:00Z", processing: {
      recognition: { status: "success" }, classification: { status: "published" },
    } },
  { ...base, version_id: "v3", upload_sequence: 3, status: "active",
    created_at: "2026-09-27T10:00:00Z", processing: { recognition: { status: "running" } } },
];

test("version panel shows status, current/default markers and version-specific actions", async () => {
  const { render, screen, fireEvent, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordVersionPanel } = await import("./RecordVersionPanel");
  const viewed: string[] = [];
  const actions: string[] = [];
  render(<RecordVersionPanel open onOpenChange={() => {}} versions={versions} currentId="v2" recordId="e1"
    defaultId="v2" canWrite switchingId={null} onView={(id) => viewed.push(id)}
    onAction={(kind, id) => actions.push(`${kind}:${id}`)} />);
  await waitFor(() => assert.ok(screen.getByRole("dialog", { name: "上传版本" })));
  assert.equal(screen.getAllByText("正在识别").length, 1);
  assert.equal(screen.getAllByText("分析就绪").length, 1);
  assert.equal(screen.getAllByText("已作废").length, 1);
  assert.ok(screen.getByText("当前查看 · 默认查看"));
  assert.equal(screen.getByRole("button", { name: "查看第 2 版" }).hasAttribute("disabled"), true);
  fireEvent.click(screen.getByRole("button", { name: "查看第 1 版" }));
  assert.deepEqual(viewed, ["v1"]);
  fireEvent.click(screen.getByRole("button", { name: "恢复第 1 版" }));
  assert.deepEqual(actions, ["restore-version:v1"]);
  assert.equal(document.querySelectorAll('[data-slot="sheet-content"]').length, 1);
  cleanup();
});

test("merged versions retain their original numbering and show their origin", async () => {
  const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
  const { RecordVersionPanel } = await import("./RecordVersionPanel");
  const merged = [versions[0], { ...versions[0], version_id: "other-v1", encounter_id: "e2",
    status: "active" as const, processing: { recognition: { status: "failed" } } }];
  render(<RecordVersionPanel open onOpenChange={() => {}} versions={merged} currentId="v1"
    defaultId="v1" recordId="e1" canWrite={false} switchingId={null}
    onView={() => {}} onAction={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText("合并前记录 1 的上传")));
  assert.ok(screen.getByText("这条记录原有的上传"));
  assert.ok(screen.getByText("识别未完成"));
  assert.ok(screen.getByRole("button", { name: "查看第 1 版（合并前记录 1 的上传）" }));
  cleanup();
});


test("snapshot version labels read time and remains unavailable for analysis",async()=>{
  const {render,screen,waitFor,cleanup}=await import("@testing-library/react");
  const {RecordVersionPanel}=await import("./RecordVersionPanel");
  const snapshot={...base,source_kind:"mda_medcase" as const,status:"active" as const,is_readable:true,read_at:"2026-10-08T12:00:00Z"};
  render(<RecordVersionPanel open onOpenChange={()=>{}} versions={[snapshot]} currentId="v1" recordId="e1"
    defaultId={null} canWrite={false} switchingId={null} onView={()=>{}} onAction={()=>{}} />);
  await waitFor(()=>assert.ok(screen.getByText(/读取时间：/)));
  assert.ok(screen.getByText("可查阅 · 问答与技能尚未开放"));
  assert.ok(screen.getByText(/读取时间：10月8日 20:00/));
  assert.equal(screen.queryByText("默认查看"),null);assert.equal(screen.queryByText("分析就绪"),null);
  cleanup();
});
