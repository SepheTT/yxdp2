import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordEncounter, PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node",
  "MutationObserver", "Event", "CustomEvent", "DocumentFragment", "NodeFilter", "HTMLInputElement"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });

const base: PatientRecordEncounter = {
  encounter_id: "e1", uploaded_by: "a", hospital: "医院甲", source: null, display_summary: null,
  encounter_time: null, created_at: "2026-09-25", revision: 1,
  identifier_summary: [{ identifier_type: "medical_record_no", raw_value: "12345" }],
  latest_active_version_id: "v3", default_readable_version_id: "v1",
  version_count: 3, active_version_count: 3, voided_version_count: 0, voided: false,
};
const versions: PatientRecordVersion[] = [1, 2, 3].map((number) => ({
  version_id: `v${number}`, encounter_id: "e1", uploaded_by: "a", upload_sequence: number,
  original_name: `v${number}.pdf`, file_size_bytes: 1, created_at: `2026-09-2${number}`,
  status: "active", revision: 1, processing_status: "success", page_count: number,
}));
let progressUpdate: ((value: any) => void) | undefined;
let record = { ...base };
let versionList = [...versions];
let failVersion = "";
let conflictWhole = false;
let statusCalls: string[] = [];
let readCalls: string[] = [];
const pending = new Map<string, { resolve: (value: { version_id: string }) => void; reject: (reason: unknown) => void }>();
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
    listPatientRecordRuns: async () => ({ items: [], total: 0 }),
    getPatientRecordEncounter: async () => ({ ...record }),
    listPatientRecordEncounterVersions: async () => ({ items: [...versionList], total: versionList.length }),
    readPatientRecordVersion: (id: string, requested?: string) => {
      const selected = requested || record.default_readable_version_id || "v1";
      readCalls.push(selected);
      if (pending.has(selected)) return new Promise((resolve, reject) => pending.set(selected, { resolve, reject }));
      return Promise.resolve({ version_id: selected });
    },
    getPatientRecordVersion: async (id: string) => {
      if (id === failVersion) throw { status: 404 };
      return versionList.find((item) => item.version_id === id);
    },
    voidPatientRecordEncounter: async () => {
      statusCalls.push("void-all");
      if (conflictWhole) {
        conflictWhole = false;
        record = { ...record, revision: 2, active_version_count: 2 };
        throw { status: 409 };
      }
      return record;
    },
    changePatientRecordVersionStatus: async (id: string, action: string) => {
      statusCalls.push(`${action}:${id}`);
      return versionList.find((item) => item.version_id === id);
    },
  },
} as never;
const navPath = require.resolve("next/navigation");
let searchParams = new URLSearchParams();
const pushed: string[] = [];
const replaced: string[] = [];
require.cache[navPath] = {
  id: navPath, filename: navPath, loaded: true,
  exports: {
    useParams: () => ({ encounterId: "e1" }),
    useSearchParams: () => searchParams,
    useRouter: () => ({ push: (url: string) => pushed.push(url),
      replace: (url: string) => replaced.push(url) }),
  },
} as never;
const authPath = require.resolve("@/lib/auth-context");
const user = { user_id: "a", role: "member", access_profile: "standard" };
require.cache[authPath] = {
  id: authPath, filename: authPath, loaded: true, exports: { useAuth: () => ({ user }) },
} as never;
for (const [path, exports] of [
  ["@/components/layout/header", { Header: () => null }],
  ["@/components/layout/main", { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> }],
  ["@/components/patient-records/RecordProgress", {
    RecordProgress: ({ versionId, onUpdate }: { versionId: string; onUpdate?: (value: any) => void }) => { progressUpdate = onUpdate; return <p data-testid="progress-version">{versionId}</p>; },
  }],
  ["@/components/patient-records/RecordWorkspace", {
    RecordWorkspace: ({ versionId, page }: { versionId: string; page: number }) => (
      <p data-testid="workspace-version" data-page={page}>{versionId}</p>
    ),
  }],
  ["@/components/ui/dropdown-menu", {
    DropdownMenu: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
    DropdownMenuTrigger: ({ children }: { children: React.ReactNode }) => children,
    DropdownMenuContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
    DropdownMenuItem: ({ children, onSelect }: { children: React.ReactNode; onSelect: () => void }) =>
      <button type="button" onClick={onSelect}>{children}</button>,
  }],
] as const) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}

function reset() {
  record = { ...base };
  versionList = [...versions];
  failVersion = "";
  conflictWhole = false;
  statusCalls = [];
  readCalls = [];
  pending.clear();
  searchParams = new URLSearchParams();
  pushed.length = 0;
  replaced.length = 0;
}

test("rapid switches keep one version across the workspace and drop stale responses", async () => {
  reset();
  const { render, screen, waitFor, act, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  const view = render(<Page />);
  await waitFor(() => assert.equal(screen.getByTestId("workspace-version").textContent, "v1"));
  assert.equal(screen.getByTestId("progress-version").textContent, "v1");
  assert.ok(replaced.some((url) => url.includes("version=v1")));
  pending.set("v2", { resolve: () => {}, reject: () => {} });
  pending.set("v3", { resolve: () => {}, reject: () => {} });
  await act(async () => { searchParams = new URLSearchParams("version=v2"); view.rerender(<Page />); });
  await waitFor(() => assert.ok(readCalls.includes("v2")));
  await act(async () => { searchParams = new URLSearchParams("version=v3"); view.rerender(<Page />); });
  await waitFor(() => assert.ok(readCalls.includes("v3")));
  await act(async () => { pending.get("v3")?.resolve({ version_id: "v3" }); });
  await waitFor(() => assert.equal(screen.getByTestId("workspace-version").textContent, "v3"));
  await act(async () => { pending.get("v2")?.resolve({ version_id: "v2" }); });
  assert.equal(screen.getByTestId("workspace-version").textContent, "v3");
  assert.equal(screen.getByTestId("progress-version").textContent, "v3");
  cleanup();
});

test("failed switch preserves the old version and historical banner links to default", async () => {
  reset();
  record.default_readable_version_id = "v3";
  searchParams = new URLSearchParams("version=v2&page=2");
  const { render, screen, waitFor, act, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  const view = render(<Page />);
  await waitFor(() => assert.equal(screen.getByTestId("workspace-version").textContent, "v2"));
  assert.equal(screen.getByTestId("workspace-version").getAttribute("data-page"), "2");
  assert.ok(screen.getByText(/当前查看：第 2 版（2026\/09\/22）。后续上传不会改变这里的内容/));
  assert.ok(screen.getByRole("button", { name: "查看最新有效版本" }));
  failVersion = "v1";
  await act(async () => { searchParams = new URLSearchParams("version=v1"); view.rerender(<Page />); });
  await waitFor(() => assert.ok(screen.getByText(/版本切换失败/)));
  assert.equal(screen.getByTestId("workspace-version").textContent, "v2");
  assert.equal(screen.getByTestId("progress-version").textContent, "v2");
  assert.equal(screen.getByTestId("workspace-version").getAttribute("data-page"), "2");
  assert.ok(replaced.at(-1)?.includes("version=v2"));
  assert.ok(replaced.at(-1)?.includes("page=2"));
  cleanup();
});

test("void and restore wording is version scoped; conflict refreshes count before reconfirmation", async () => {
  reset();
  searchParams = new URLSearchParams("version=v3");
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  render(<Page />);
  await waitFor(() => assert.equal(screen.getByTestId("workspace-version").textContent, "v3"));
  fireEvent.click(screen.getByRole("button", { name: "作废此版本" }));
  assert.ok(screen.getByText(/仅作废第 3 版，第 1、2 版仍可使用/));
  fireEvent.click(screen.getByRole("button", { name: "取消" }));
  fireEvent.click(screen.getByRole("button", { name: "作废整份病历" }));
  assert.ok(screen.getByText(/将作废当前共 3 个有效上传版本/));
  conflictWhole = true;
  fireEvent.click(screen.getByRole("button", { name: "确认作废" }));
  await waitFor(() => assert.ok(screen.getByText(/内容已被更新。请核对最新版本和数量/)));
  assert.ok(screen.getByText(/将作废当前共 2 个有效上传版本/));
  cleanup();

  reset();
  versionList[2] = { ...versionList[2], status: "voided" };
  record.active_version_count = 2;
  record.voided_version_count = 1;
  searchParams = new URLSearchParams("version=v3");
  render(<Page />);
  await waitFor(() => assert.equal(screen.getByTestId("workspace-version").textContent, "v3"));
  fireEvent.click(screen.getByRole("button", { name: "恢复此版本" }));
  assert.ok(screen.getByText(/仅恢复第 3 版（2026\/09\/23），同一次就诊的其他作废版本不会自动恢复/));
  fireEvent.click(screen.getByRole("button", { name: "确认恢复" }));
  await waitFor(() => assert.deepEqual(statusCalls, ["restore:v3"]));
  cleanup();
});

test("old encounter link announces destination and offers navigation", async () => {
  reset();
  record = { ...record, redirect_required: true, resolved_encounter_id: "target" };
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  render(<Page />);
  await waitFor(() => assert.ok(screen.getByText(/这条记录已合并到“病案号 12345 · 医院甲”/)));
  fireEvent.click(screen.getByRole("button", { name: "查看合并后的记录" }));
  assert.ok(pushed.some((url) => url.includes("/patient-records/target?version=v1")));
  cleanup();
});

test("record detail blocks unready runs and unlocks after published facts", async () => {
  reset();
  const { render, screen, waitFor, act, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  render(<Page />);
  await waitFor(() => assert.ok(screen.getByText("病历还在整理，完成后可运行")));
  assert.equal((screen.getByRole("button", {name:"运行能力"}) as HTMLButtonElement).disabled, true);
  versionList[0] = {...versionList[0], processing: {classification:{status:"published",has_published:true}}};
  await act(async () => progressUpdate?.({version_id:"v1",updated_at:"new",document_structure:{status:"complete"},facts:{status:"published"}}));
  await waitFor(() => assert.equal((screen.getByRole("button", {name:"运行能力"}) as HTMLButtonElement).disabled, false));
  assert.equal(screen.queryByText("病历还在整理，完成后可运行"), null);
  cleanup();
});

test("shared member keeps the run entry but cannot manage the record", async () => {
  reset();
  user.user_id = "same-department-reader";
  versionList[0] = { ...versionList[0], processing: { classification: { status: "published", has_published: true } } };
  const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  try {
    render(<Page />);
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "运行能力" }) as HTMLButtonElement).disabled, false));
    assert.equal(screen.queryByRole("button", { name: "更多操作" }), null);
    assert.equal(screen.queryByRole("button", { name: "合并病历" }), null);
  } finally {
    cleanup(); user.user_id = "a";
  }
});
