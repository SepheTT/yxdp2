import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordEncounter, PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "Element",
  "Node",
  "MutationObserver",
  "Event",
]) {
  Object.defineProperty(globalThis, name, {
    value:
      name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

const encounter: PatientRecordEncounter = {
  encounter_id: "encounter-1",
  uploaded_by: "member-a",
  hospital: "济南市儿童医院",
  source: null,
  display_summary: null,
  encounter_time: null,
  created_at: "2026-09-26",
  revision: 1,
  identifier_summary: [
    { identifier_type: "medical_record_no", raw_value: "124010052" },
    { identifier_type: "admission_date", raw_value: "2024年01月02日" },
    { identifier_type: "inpatient_no", raw_value: "0000123456789" },
  ],
  latest_active_version_id: "version-1",
  default_readable_version_id: "version-1",
  version_count: 1,
  active_version_count: 1,
  voided_version_count: 0,
  voided: false,
};
const version: PatientRecordVersion = {
  version_id: "version-1",
  encounter_id: "encounter-1",
  uploaded_by: "member-a",
  upload_sequence: 1,
  original_name: "record.pdf",
  file_size_bytes: 100,
  created_at: "2026-09-26",
  status: "active",
  revision: 1,
  processing_status: "received",
  page_count: 49,
};
let scenario: "missing" | "forbidden" | "single" | "multiple" = "missing";
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
    listPatientRecordRuns: async () => ({ items: [], total: 0 }),
    getPatientRecordEncounter: async () => {
      if (scenario === "missing") throw { status: 404 };
      if (scenario === "forbidden") throw { status: 403 };
      return { ...encounter, version_count: scenario === "multiple" ? 2 : 1,
        default_readable_version_id: scenario === "multiple" ? "version-2" : "version-1" };
    },
    listPatientRecordEncounterVersions: async () => ({
      items:
        scenario === "multiple"
          ? [version, { ...version, version_id: "version-2", upload_sequence: 2 }]
          : [version],
      total: scenario === "multiple" ? 2 : 1,
    }),
    getPatientRecordVersion: async () => version,
    readPatientRecordVersion: async () => ({ version_id: "version-1" }),
  },
} as never;
const navPath = require.resolve("next/navigation");
const routes: string[] = [];
const router = { push(url: string) { routes.push(url); }, replace(url: string) { routes.push(url); } };
const searchParams = new URLSearchParams();
require.cache[navPath] = {
  id: navPath,
  filename: navPath,
  loaded: true,
  exports: {
    useParams: () => ({ encounterId: "encounter-1" }),
    useSearchParams: () => searchParams,
    useRouter: () => router,
  },
} as never;
const authPath = require.resolve("@/lib/auth-context");
const user = { role: "viewer", access_profile: "standard" };
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user }) },
} as never;
let workspaceRenders=0;
for (const [path, component] of [
  ["@/components/layout/header", "Header"],
  ["@/components/layout/main", "Main"],
  ["@/components/patient-records/RecordReader", "RecordReader"],
  ["@/components/patient-records/RecordProgress", "RecordProgress"],
  ["@/components/patient-records/RecordWorkspace", "RecordWorkspace"],
  ["@/components/patient-records/RecordActionDialog", "RecordActionDialog"],
] as const) {
  const resolved = require.resolve(path);
  require.cache[resolved] = {
    id: resolved,
    filename: resolved,
    loaded: true,
    exports: {
      [component]:
        component === "Main"
          ? ({ children }: { children: React.ReactNode }) => <main>{children}</main>
          : () => {if(component === "RecordWorkspace")workspaceRenders++;return null;},
    },
  } as never;
}

async function run() {
  const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
  const { default: PatientRecordDetailPage } = await import(
    "../../app/(reviewer)/patient-records/[encounterId]/page"
  );

  render(<PatientRecordDetailPage />);
  await waitFor(() =>
    assert.ok(screen.getByText("没有找到这份病历，可能已被删除或您没有查看权限。")),
  );
  assert.ok(screen.getByRole("button", { name: "返回病历中心" }));
  assert.equal(screen.queryByLabelText("上传版本"), null);
  assert.equal(screen.queryByText("姓名未填写"), null);
  cleanup();

  scenario = "forbidden";
  render(<PatientRecordDetailPage />);
  await waitFor(() =>
    assert.ok(screen.getByText("没有找到这份病历，可能已被删除或您没有查看权限。")),
  );
  assert.equal(screen.queryByLabelText("上传版本"), null);
  cleanup();

  scenario = "single";
  render(<PatientRecordDetailPage />);
  await waitFor(() =>
    assert.ok(screen.getByRole("heading", { name: "病案号 124010052 · 济南市儿童医院" })),
  );
  assert.ok(screen.getByText("入院日期 2024年01月02日 · 住院号 0000123456789"));
  assert.equal(screen.queryByText(/当前查看：第/), null);
  cleanup();

  scenario = "multiple";
  render(<PatientRecordDetailPage />);
  await waitFor(() => assert.ok(screen.getByText(/当前查看：第1版/)));
  cleanup();
}

test("missing records render a clean state and version guidance needs multiple versions", run);


test("confirmed HIS version uses snapshot workspace and blocks unready skill entry",async()=>{
  const {render,screen,waitFor,fireEvent,cleanup}=await import("@testing-library/react");
  const {default:Page}=await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  const old={...version};scenario="single";user.role="member";
  version.source_kind="mda_medcase";version.page_count=null;
  searchParams.set('version','version-1');
  searchParams.set('from','/patient-records?tab=his&hisPage=2');
  try {
    const before=workspaceRenders;
    render(<Page />);
    await waitFor(()=>assert.ok(workspaceRenders>before));
    assert.ok(workspaceRenders>before);
    assert.equal(document.querySelectorAll("img").length,0);
    assert.equal((screen.getByRole("button",{name:"运行能力"}) as HTMLButtonElement).disabled,true);
    assert.ok(screen.getByText("病历分类信息还在整理，完成后再运行"));
    fireEvent.click(screen.getByRole('button',{name:/返回病历中心/}));
    assert.equal(routes.at(-1),'/patient-records?tab=his&hisPage=2');
  } finally {cleanup();Object.assign(version,old);delete version.source_kind;user.role="viewer";searchParams.delete('version');searchParams.delete('from');}
});
