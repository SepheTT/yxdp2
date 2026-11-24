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
let skillQuery: unknown;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    BATCH_OBJECT_MAX: 100,
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
    listPatientRecordRuns: async () => ({ items: [], total: 0 }),
    listSkills: async (args: unknown) => {
      skillQuery = args;
      return [
        { skill_id: "ready-skill", runnable_version_id: "ready-version", skill_name: "可用能力", run_available: true },
        { skill_id: "blocked-skill", runnable_version_id: "blocked-version", skill_name: "需要整理的能力",
          run_available: false, run_block_message: "这份病历尚缺少整理结果" },
      ];
    },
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
  await waitFor(() => assert.ok(screen.getByText(/当前查看：第 1 版/)));
  cleanup();
}

test("missing records render a clean state and version guidance needs multiple versions", run);


test("record detail omits internal institution codes but keeps readable hospital names", async () => {
  const { render, screen, cleanup } = await import("@testing-library/react");
  const { default: Page } = await import("../../app/(reviewer)/patient-records/[encounterId]/page");
  const original = { ...encounter };
  scenario = "single";
  try {
    for (const location of [
      { hospital: "ABC2", source: "H-22", header_location: "ABC2", expected: " · ABC2" },
      { hospital: "4211", source: "4211", header_location: "", expected: "" },
      { hospital: null, source: "H-22", header_location: "C-99", expected: " · C-99" },
    ]) {
      Object.assign(encounter, { hospital: location.hospital, source: location.source,
        header_location: location.header_location });
      render(<Page />);
      const title = await screen.findByRole("heading", { level: 1 });
      assert.equal(title.textContent, `病案号 124010052${location.expected}`);
      cleanup();
    }
    Object.assign(encounter, { display_summary: "合成记录", hospital: "ABC2", source: "H-22", header_location: "ABC2" });
    render(<Page />);
    assert.ok(await screen.findByRole("heading", { name: "合成记录" }));
    assert.ok(screen.getByText("病案号 124010052 · ABC2"));
  } finally {
    cleanup();
    Object.assign(encounter, original);
    delete encounter.header_location;
  }
});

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
    assert.ok(screen.getByText("病历还在整理，完成后可运行"));
    fireEvent.click(screen.getByRole('button',{name:/返回病历中心/}));
    assert.equal(routes.at(-1),'/patient-records?tab=his&hisPage=2');
  } finally {cleanup();Object.assign(version,old);delete version.source_kind;user.role="viewer";searchParams.delete('version');searchParams.delete('from');}
});

test("record entry disables unavailable choices and opens the exact run on selection", async () => {
  const { render, screen, fireEvent, cleanup } = await import("@testing-library/react");
  const { RecordRunEntry } = await import("./RecordRunSection");
  try {
    render(<RecordRunEntry encounterId="encounter-1" versionId="version-1" disabled={false} />);
    fireEvent.click(screen.getByRole("button", { name: "运行能力" }));
    const blocked = await screen.findByRole<HTMLOptionElement>("option", { name: /需要整理的能力（暂不可用）/ });
    assert.equal(blocked.disabled, true);
    assert.match(screen.getByRole("status").textContent || "", /这份病历尚缺少整理结果/);
    assert.deepEqual(skillQuery, { active_published: true, encounter_input: true, record_version_ids: ["version-1"] });
    fireEvent.change(screen.getByLabelText("选择病历能力"), { target: { value: "ready-skill" } });
    const destination = new URL(routes.at(-1)!, "http://local");
    assert.equal(destination.pathname, "/skills/ready-skill/run");
    assert.equal(destination.searchParams.get("skill_version_id"), "ready-version");
    assert.equal(destination.searchParams.get("record_version_id"), "version-1");
    assert.equal(screen.queryByRole("button", { name: "填写运行输入" }), null);
  } finally {
    cleanup();
  }
});

test("batch controls keep selection and fixed notice space while the set of records changes", async () => {
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const { BatchRecordLaunch } = await import("./BatchRecordLaunch");
  try {
    const view = render(<BatchRecordLaunch resources={[]} />);
    const option = await screen.findByRole<HTMLOptionElement>("option", { name: /需要整理的能力/ });
    assert.equal(option.disabled, false);
    const control = screen.getByLabelText<HTMLSelectElement>("选择已发布的能力");
    fireEvent.change(control, { target: { value: "blocked-skill" } });
    const notice = screen.getByRole("status");
    assert.match(notice.className, /\bh-6\b/);
    view.rerender(<BatchRecordLaunch resources={[{ encounter_id: "encounter-1", version_id: "version-1" }]} />);
    await waitFor(() => assert.match(notice.textContent || "", /这份病历尚缺少整理结果/));
    assert.equal(control.value, "blocked-skill");
    assert.equal(screen.getByRole("status"), notice);
    assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "批量检查" }).disabled, true);
  } finally {
    cleanup();
  }
});
