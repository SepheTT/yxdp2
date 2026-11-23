import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/patient-records", pretendToBeVisual: true });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "getComputedStyle", "sessionStorage", "requestAnimationFrame", "cancelAnimationFrame"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });
let params = new URLSearchParams();
let user: { role: string; access_profile: string; user_id?: string } = { role: "member", access_profile: "standard", user_id: "owner" };
const routes: string[] = [];
let ownLoads = 0;
let versions: PatientRecordVersion[] = [];
let encounters = [{ encounter_id: "own", uploaded_by: "owner", uploader_name: "本人", display_summary: "本人演示", created_at: "2026", identifier_summary: [{identifier_type: "medical_record_no", raw_value: "自身-001"}], version_count: 1 }];
const router = { push: (url: string) => { routes.push(url); params = new URL(url, "http://local").searchParams; },
  replace: (url: string) => { routes.push(url); params = new URL(url, "http://local").searchParams; } };
for (const [path, exports] of [
  ["next/navigation", { useRouter: () => router, useSearchParams: () => params }],
  ["@/lib/auth-context", { useAuth: () => ({ user }) }],
  ["@/components/layout/header", { Header: () => null }],
  ["@/components/layout/main", { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }],
  ["@/components/patient-records/BatchRecordLaunch", { BatchRecordLaunch: () => <p>批量运行</p> }],
  ["@/lib/api", {
    BATCH_OBJECT_MAX: 100,
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
    listPatientRecordVersions: async () => { ownLoads++; return { items: versions, total: versions.length }; },
    listPatientRecordEncounters: async () => ({ items: encounters, total: encounters.length }),
    listHisSourceRecords: async () => ({ items: [{ source_record_id: "his", mc_code: "synthetic", detail_count: 2 }], total: 101 }),
    readHisSourceRecord: async () => ({ version: { version_id: "frozen" } }),
  }],
] as const) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}

test("tabs replace the table, keep URL through refresh/history and scope upload to My records", async () => {
  const { render, screen, fireEvent, waitFor, cleanup, act } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  const view = render(<Page />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看" })));
  assert.ok(screen.getByRole("button", { name: "上传病历" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "院内病案" }), { button: 0, ctrlKey: false });
  assert.equal(params.get("tab"), "his");
  await act(async () => view.rerender(<Page />));
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  assert.equal(screen.getAllByRole("table").length, 1);
  assert.equal(screen.queryByText("批量运行"), null);
  assert.equal(screen.queryByLabelText("搜索病案号、就诊号、科室或诊断"), null);
  assert.equal(screen.queryByRole("button", { name: "上传病历" }), null);
  cleanup();
  const before = ownLoads;
  const refreshed = render(<Page />);
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  assert.equal(screen.getByRole("tab", { name: "院内病案" }).getAttribute("aria-selected"), "true");
  assert.equal(ownLoads, before);
  fireEvent.mouseDown(screen.getByRole("tab", { name: "可查看病历" }), { button: 0, ctrlKey: false });
  await act(async () => refreshed.rerender(<Page />));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看" })));
  assert.equal(params.get("tab"), null);
  assert.equal(screen.queryByText("synthetic"), null);
  // Back navigation supplies the previous URL to useSearchParams.
  await act(async () => { params = new URLSearchParams("tab=his"); refreshed.rerender(<Page />); });
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  assert.equal(screen.getAllByRole("table").length, 1);
  cleanup();
});

test("department records show uploader and keep selection while hiding record management", async () => {
  const { render, screen, waitFor, cleanup, within } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  const previous = encounters;
  user = { user_id: "owner", role: "member", access_profile: "standard" };
  params = new URLSearchParams();
  encounters = [previous[0], { ...previous[0], encounter_id: "peer-record", uploaded_by: "peer",
    uploader_name: "同科室医生", display_summary: "同科室演示", identifier_summary: [{identifier_type: "medical_record_no", raw_value: "同科室-002"}] }];
  try {
    render(<Page />);
    await waitFor(() => assert.ok(screen.getByText("上传人：同科室医生")));
    const own = screen.getByText("病案号 自身-001").closest("tr")!;
    const peer = screen.getByText("病案号 同科室-002").closest("tr")!;
    assert.equal(within(own).queryByText("上传人：本人"), null);
    assert.ok(within(own).getByRole("button", { name: /更多操作/ }));
    assert.equal(within(peer).queryByRole("button", { name: /更多操作/ }), null);
    assert.ok(within(peer).getByRole("button", { name: "查看" }));
    assert.ok(within(peer).getByRole("checkbox"));
  } finally {
    cleanup(); encounters = previous;
  }
});

test("an empty HIS encounter shows its source and reason once", async () => {
  const { render, screen, cleanup, within } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  const previous = encounters;
  params = new URLSearchParams();
  const empty = { ...previous[0], hospital: "H2000", source: "H2000", default_empty_source: true };
  encounters = [empty];
  try {
    render(<Page />);
    const row = (await screen.findByText("病案号 自身-001")).closest("tr")!;
    assert.doesNotMatch(row.textContent || "", /H2000|本人演示/);
    assert.equal(within(row).getAllByText("HIS 中这次就诊没有病历内容").length, 1);
    assert.doesNotMatch(row.textContent || "", /分类信息还在整理/);
    assert.ok(screen.getByRole("columnheader", { name: "就诊概要" }));
  } finally {
    cleanup(); encounters = previous;
  }
});

test("HIS pagination persists in URL and read navigation carries the return destination", async () => {
  const { render, screen, fireEvent, waitFor, cleanup, act } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  params = new URLSearchParams("tab=his&hisPage=2");
  const view = render(<Page />);
  await waitFor(() => assert.ok(screen.getByText("共 101 条 · 第 2 / 3 页")));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  assert.equal(params.get("hisPage"), "3");
  await act(async () => view.rerender(<Page />));
  await waitFor(() => assert.ok(screen.getByText("共 101 条 · 第 3 / 3 页")));
  fireEvent.click(screen.getByRole("button", { name: "读入" }));
  await waitFor(() => assert.ok(routes.at(-1)?.startsWith("/patient-records/uploads/frozen")));
  const destination = new URL(routes.at(-1)!, "http://local");
  assert.equal(destination.searchParams.get("from"), "/patient-records?tab=his&hisPage=3");
  cleanup();
});

test("read permission hides HIS tab even when URL requests it", async () => {
  const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  for (const denied of [{ role: "viewer", access_profile: "standard" }, { role: "member", access_profile: "chat_first" }]) {
    user = denied;
    params = new URLSearchParams("tab=his");
    render(<Page />);
    await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看" })));
    assert.equal(screen.queryByRole("tab", { name: "院内病案" }), null);
    assert.equal(screen.queryByText("synthetic"), null);
    assert.equal(screen.queryByRole("button", { name: "上传病历" }), null);
    cleanup();
  }
});

test("pending HIS rows display frozen source number or HIS fallback while PDF filenames are omitted from the list", async () => {
  const { render, screen, waitFor, cleanup, fireEvent } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  user = { role: "member", access_profile: "standard" }; params = new URLSearchParams();
  const base = { encounter_id: null, uploaded_by: "owner", upload_sequence: 1, file_size_bytes: 5,
    created_at: "2026-10-01", status: "active", revision: 1, processing_status: "awaiting_identity_confirmation" } as const;
  versions = [
    { ...base, version_id: "his-with-number", original_name: "hospital-record.json", source_kind: "mda_medcase", source_record_number: " 00012345 " },
    { ...base, version_id: "his-without-number", original_name: "hospital-record.json", source_kind: "mda_medcase" },
    { ...base, version_id: "pdf", original_name: "上传病历.pdf", source_kind: "pdf", source_record_number: "ignored" },
  ];
  try {
    render(<Page />);
    await waitFor(() => assert.ok(screen.getByText("院内病案 · 病案号 00012345")));
    assert.ok(screen.getAllByText("院内病案").some(node => node.closest("tbody")));
    assert.equal(screen.queryByText("上传病历.pdf"), null);
    assert.ok(screen.getAllByText("上传病历").some(node => node.closest("tbody")));
    assert.equal(screen.queryByText("hospital-record.json"), null);
    fireEvent.change(screen.getByLabelText("搜索病案号、就诊号、科室或诊断"), { target: { value: "00012345" } });
    await waitFor(() => assert.equal(screen.queryByText("上传病历.pdf"), null));
    assert.ok(screen.getByText("院内病案 · 病案号 00012345"));
    assert.equal(versions[0].encounter_id, null);
    assert.equal(versions[0].original_name, "hospital-record.json");
  } finally { versions = []; cleanup(); }
});
