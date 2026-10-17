import assert from "node:assert/strict";
import { beforeEach, afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordEncounter, PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/patient-records", pretendToBeVisual: true });
for (const key of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "Event", "CustomEvent", "MutationObserver", "getComputedStyle", "sessionStorage", "requestAnimationFrame", "cancelAnimationFrame"]) {
  Object.defineProperty(globalThis, key, { value: key === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[key], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
const encounter: PatientRecordEncounter = {
  encounter_id: "synthetic-encounter", uploaded_by: "synthetic-owner", hospital: "合成测试医院", source: null,
  display_summary: "合成测试病历", encounter_time: null, created_at: "2026-10-14", revision: 1, identifier_summary: [],
  latest_active_version_id: "synthetic-new-processing", default_readable_version_id: "synthetic-readable",
  version_count: 2, active_version_count: 2, voided_version_count: 0, voided: false,
};
const version: PatientRecordVersion = {
  version_id: "synthetic-readable", encounter_id: encounter.encounter_id, uploaded_by: "synthetic-owner", upload_sequence: 1,
  original_name: "synthetic.pdf", file_size_bytes: 10, created_at: "2026-10-14", status: "active", revision: 1,
  is_readable: true, processing_status: "success", processing: { classification: { status: "not_started" } },
};
let user = { role: "member", access_profile: "standard" as "standard" | "chat_first" };
let chat = true, flagsFail = false, recordFail = 0, createFail = false, bindFail = false, listFail = false;
let params = new URLSearchParams(), creates = 0, reads = 0;
let gate: Promise<void> | null = null;
let missingVersion = false;
const routes: string[] = [], bindings: unknown[] = [];
const router = { push: (url: string) => routes.push(url), replace: () => {} };
for (const [path, exports] of [
  ["next/navigation", { useRouter: () => router, useSearchParams: () => params, useParams: () => ({ encounterId: encounter.encounter_id }) }],
  ["@/lib/auth-context", { useAuth: () => ({ user }) }],
  ["@/lib/api", {
    ENCOUNTER_BATCH_MAX: 100,
    API_BASE: "/api/v1", userHeaders: () => ({}),
    getFeatureFlagsResult: async () => { if (flagsFail) throw Error("synthetic"); return { flags: { chat } }; },
    getPatientRecordVersion: async (id: string) => { if (recordFail) throw { status: recordFail }; const detail = { ...version, version_id: id }; if (detail.source_kind !== "mda_medcase") delete detail.is_readable; return detail; },
    createChatSession: async (body: unknown) => { assert.deepEqual(body, { session_type: "patient_record" }); creates++; if (createFail) throw { status: 503 }; return { session_id: "synthetic-session" }; },
    listPatientRecordVersions: async () => ({ items: [], total: 0 }),
    listPatientRecordEncounters: async (status: string) => { if (listFail) throw { status: 404 }; return { items: status === "active" ? [encounter] : [], total: status === "active" ? 1 : 0 }; },
    getPatientRecordEncounter: async () => { if (recordFail) throw { status: recordFail }; return encounter; },
    listPatientRecordEncounterVersions: async () => { reads++; if (gate) await gate; if (recordFail) throw { status: recordFail }; return { items: missingVersion ? [] : [{ ...version, version_id: params.get("version") || version.version_id }], total: missingVersion ? 0 : 1 }; },
    readPatientRecordVersion: async (_eid: string, id?: string) => ({ version_id: id || encounter.default_readable_version_id }),
    listPatientRecordRuns: async () => ({ items: [], total: 0 }),
  }],
  ["@/components/layout/header", { Header: () => null }],
  ["@/components/layout/main", { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }],
  ["@/components/patient-records/BatchRecordLaunch", { BatchRecordLaunch: () => null }],
  ["@/components/patient-records/RecordWorkspace", { RecordWorkspace: () => null }],
  ["@/components/patient-records/RecordProgress", { RecordProgress: () => null }],
] as const) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}
globalThis.fetch = (async (_input, init) => {
  assert.equal(init?.method, "PUT");
  bindings.push(JSON.parse(String(init?.body)));
  return new Response(JSON.stringify(bindFail ? { detail: "PATIENT_RECORD_NOT_READABLE" } : {}), { status: bindFail ? 409 : 200 });
}) as typeof fetch;

async function setup() {
  const testing = await import("@testing-library/react");
  const { RecordAskEntry } = await import("./RecordAskEntry");
  return { ...testing, RecordAskEntry };
}
beforeEach(() => {
  user = { role: "member", access_profile: "standard" }; chat = true; flagsFail = false;
  recordFail = 0; createFail = false; bindFail = false; listFail = false; gate = null; missingVersion = false;
  version.status = "active"; version.is_readable = true; delete version.source_kind;
  encounter.default_readable_version_id = "synthetic-readable";
  params = new URLSearchParams(); creates = 0; reads = 0; routes.length = 0; bindings.length = 0;
});
afterEach(async () => { const { cleanup } = await setup(); cleanup(); });

test("readable original creates and binds an exact version without waiting for classification", async () => {
  const { render, screen, fireEvent, waitFor, RecordAskEntry } = await setup();
  render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
  fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
  await waitFor(() => assert.deepEqual(routes, ["/chat/synthetic-session"]));
  assert.equal(creates, 1);
  assert.deepEqual(bindings, [{ encounter_id: encounter.encounter_id, version_id: version.version_id, revision: 0 }]);
});
for (const [name, mode] of [["管理员", "admin"], ["只读本人", "viewer"], ["院内快照", "snapshot"]]) {
  test(`${name} reuses the same record binding`, async () => {
    const { render, screen, fireEvent, waitFor, RecordAskEntry } = await setup();
    if (mode === "snapshot") version.source_kind = "mda_medcase"; else user.role = mode;
    render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
    fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
    await waitFor(() => assert.equal(routes.length, 1)); assert.equal(bindings.length, 1);
  });
}
for (const [name, mode] of [["chat关闭", "off"], ["开关请求失败", "flags"], ["chat_first", "profile"], ["无账号", "user"]]) {
  test(`${name} hides the entry`, async () => {
    const { render, screen, act, RecordAskEntry } = await setup();
    if (mode === "off") chat = false;
    if (mode === "flags") flagsFail = true;
    if (mode === "profile") user.access_profile = "chat_first";
    if (mode === "user") user = null as never;
    await act(async () => { render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />); });
    assert.equal(screen.queryByRole("button", { name: "就这份病历提问" }), null);
    assert.equal(creates, 0);
  });
}
for (const [name, props, message] of [
  ["待确认身份", {}, "请先确认病历身份，再提问。"],
  ["暂无可读版", { encounterId: "synthetic-encounter" }, "病历还没有可读取的内容，处理完成后请刷新再提问。"],
  ["已作废", { encounterId: "synthetic-encounter", versionId: "synthetic-readable", unavailableReason: "这个版本已作废，请恢复后再提问。" }, "这个版本已作废，请恢复后再提问。"],
] as const) {
  test(`${name} explains why it cannot open`, async () => {
    const { render, screen, fireEvent, RecordAskEntry } = await setup();
    render(<RecordAskEntry {...props} />);
    const button = await screen.findByRole("button", { name: "就这份病历提问" });
    assert.equal((button as HTMLButtonElement).disabled, true); assert.ok(screen.getByText(message));
    fireEvent.click(button); assert.equal(reads, 0); assert.equal(creates, 0);
  });
}
for (const mode of ["permission", "void", "unreadable", "create", "bind"]) {
  test(`${mode} failure stays on the record page with a Chinese explanation`, async () => {
    const { render, screen, fireEvent, waitFor, RecordAskEntry } = await setup();
    if (mode === "permission") recordFail = 404;
    if (mode === "void") version.status = "voided";
    if (mode === "unreadable") version.is_readable = false;
    if (mode === "create") createFail = true;
    if (mode === "bind") bindFail = true;
    render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
    fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
    await screen.findByRole("alert");
    assert.equal(routes.length, 0);
    assert.match(screen.getByRole("alert").textContent!, /病历|版本|操作|内容/);
    if (["permission", "void", "unreadable"].includes(mode)) assert.equal(creates, 0);
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "就这份病历提问" }) as HTMLButtonElement).disabled, false));
  });
}
test("double click creates one session and unmount during preflight creates none", async () => {
  const { render, screen, fireEvent, waitFor, act, cleanup, RecordAskEntry } = await setup();
  let release!: () => void; gate = new Promise(resolve => { release = resolve; });
  render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
  const button = await screen.findByRole("button", { name: "就这份病历提问" });
  fireEvent.click(button); fireEvent.click(button); assert.equal(reads, 1);
  await act(async () => { release(); }); await waitFor(() => assert.equal(routes.length, 1)); assert.equal(creates, 1);
  cleanup(); creates = 0; routes.length = 0; gate = new Promise(resolve => { release = resolve; });
  const view = render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
  fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
  view.unmount(); await act(async () => { release(); }); assert.equal(creates, 0); assert.equal(routes.length, 0);
});
test("list row asks the backend default readable version rather than newest processing upload", async () => {
  const { render, screen, fireEvent, waitFor } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  render(<Page />); fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
  await waitFor(() => assert.equal(routes.length, 1));
  assert.deepEqual(bindings[0], { encounter_id: encounter.encounter_id, version_id: "synthetic-readable", revision: 0 });
});
test("detail asks the viewed version, including historical and merged encounter", async () => {
  const { render, screen, fireEvent, waitFor } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  params.set("version", "synthetic-history"); encounter.resolved_encounter_id = "synthetic-merged";
  try {
    render(<Page />); fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
    await waitFor(() => assert.equal(routes.length, 1));
    assert.deepEqual(bindings[0], { encounter_id: "synthetic-merged", version_id: "synthetic-history", revision: 0 });
  } finally { delete encounter.resolved_encounter_id; }
});
test("detail denied by backend shows no ask entry", async () => {
  const { render, screen } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  recordFail = 404; render(<Page />);
  await screen.findByText("没有找到这份病历，可能已被删除或您没有查看权限。");
  assert.equal(screen.queryByRole("button", { name: "就这份病历提问" }), null);
});
test("list denied by backend shows no ask entry", async () => {
  const { render, screen } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  listFail = true; render(<Page />); await screen.findByRole("alert");
  assert.equal(screen.queryByRole("button", { name: "就这份病历提问" }), null);
});
test("version missing from authorized encounter list cannot create a session", async () => {
  const { render, screen, fireEvent, RecordAskEntry } = await setup();
  missingVersion = true;
  render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} />);
  fireEvent.click(await screen.findByRole("button", { name: "就这份病历提问" }));
  await screen.findByText("病历版本已变化，请返回列表刷新后再提问。");
  assert.equal(creates, 0); assert.equal(routes.length, 0);
});
test("version switching blocks the entry", async () => {
  const { render, screen, fireEvent, RecordAskEntry } = await setup();
  render(<RecordAskEntry encounterId={encounter.encounter_id} versionId={version.version_id} disabled />);
  const button = await screen.findByRole("button", { name: "就这份病历提问" });
  assert.equal((button as HTMLButtonElement).disabled, true);
  fireEvent.click(button); assert.equal(reads, 0); assert.equal(creates, 0);
});
test("list with no readable version explains disabled entry", async () => {
  const { render, screen } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/page");
  encounter.default_readable_version_id = null; render(<Page />);
  const button = await screen.findByRole("button", { name: "就这份病历提问" });
  assert.equal((button as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText("病历还没有可读取的内容，处理完成后请刷新再提问。"));
});
test("unreadable detail uses backend version-list readiness and stays on page", async () => {
  const { render, screen, fireEvent } = await setup();
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  version.is_readable = false; render(<Page />);
  const button = await screen.findByRole("button", { name: "就这份病历提问" });
  assert.equal((button as HTMLButtonElement).disabled, true);
  assert.ok(screen.getByText("病历还没有可读取的内容，处理完成后请刷新再提问。"));
  fireEvent.click(button); assert.equal(creates, 0); assert.equal(routes.length, 0);
});
