import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordIdentityState, PatientRecordVersion } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of [
  "window",
  "document",
  "navigator",
  "HTMLElement",
  "Element",
  "Node",
  "MutationObserver",
  "getComputedStyle",
  "Event",
  "CustomEvent",
  "MouseEvent",
  "KeyboardEvent",
  "FocusEvent",
  "DocumentFragment",
  "NodeFilter",
  "HTMLInputElement",
  "HTMLButtonElement",
]) {
  Object.defineProperty(globalThis, name, {
    value:
      name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

let poll: (() => void) | undefined;
Object.defineProperty(dom.window, "setInterval", {
  value: (callback: () => void, delay: number) => {
    assert.equal(delay, 2500);
    poll = callback;
    return 1;
  },
  configurable: true,
});
Object.defineProperty(dom.window, "clearInterval", {
  value: () => {
    poll = undefined;
  },
  configurable: true,
});

const version: PatientRecordVersion = {
  version_id: "upload-1",
  encounter_id: null,
  uploaded_by: "member-a",
  upload_sequence: 1,
  original_name: "record.pdf",
  file_size_bytes: 100,
  created_at: "2026-09-26",
  status: "active",
  revision: 1,
  processing_status: "awaiting_identity_confirmation",
  page_count: 49,
};
const pending = null;
const found: PatientRecordIdentityState = {
  status: "found",
  candidates: [
    {
      candidate_id: "candidate-1",
      field: "medical_record_no",
      value: "1217263",
      snippet: "病案号 1217263",
      page_no: 1,
    },
  ],
  processed_pages: [1],
  error_code: null,
  revision: 2,
};
let identityRequests = 0;
let matchMode: "none" | "unconfirmed" | "date" | "both" | "conflict" = "none";
let appendCalls = 0;
const identitySourceReads: [string, string][] = [];
const originalDownloads: string[] = [];
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    getPatientRecordVersion: async () => version,
    getPatientRecordIdentitySource: async (versionId: string, candidateId: string) => {
      identitySourceReads.push([versionId, candidateId]);
      return {version_id:versionId,json_pointer:"/info/mc_code",value:"1217263",voided:false};
    },
    downloadPatientRecordOriginal: async (versionId: string) => { originalDownloads.push(versionId); },
    getPatientRecordIdentity: async () => (++identityRequests === 1 ? pending : found),
    matchPatientRecordIdentity: async () => ({ items: matchMode === "none" ? [] : [{
      encounter_id: "existing", revision: 2,
      matched_by: matchMode === "date" || matchMode === "both"
        ? "medical_record_no+admission_date" : "medical_record_no+admission_count",
      conflicts: matchMode === "conflict" ? ["admission_count"] : [],
      warnings: matchMode === "both" ? ["hospital_unconfirmed", "admission_count_missing"]
        : matchMode === "unconfirmed" ? ["hospital_unconfirmed"]
        : matchMode === "date" ? ["admission_count_missing"] : [],
    }] }),
    getPatientRecordEncounter: async () => ({
      encounter_id: "existing", uploaded_by: "member-a", hospital: null, source: null,
      display_summary: "已有就诊", version_count: 1, identifier_summary: [],
    }),
    confirmPatientRecordIdentity: async () => { appendCalls++; return { encounter_id: "existing", version_id: "upload-1" }; },
  },
} as never;
const navPath = require.resolve("next/navigation");
const router = { push() {}, replace() {} };
const searchParams = new URLSearchParams();
require.cache[navPath] = {
  id: navPath,
  filename: navPath,
  loaded: true,
  exports: {
    useParams: () => ({ uploadId: "upload-1" }),
    useSearchParams: () => searchParams,
    useRouter: () => router,
  },
} as never;
const authPath = require.resolve("@/lib/auth-context");
const user = { user_id: "member-a", role: "member", access_profile: "standard" };
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: () => ({ user }), useOptionalAuth: () => ({ user, loading: false }) },
} as never;
for (const [path, component] of [
  ["@/components/layout/header", "Header"],
  ["@/components/layout/main", "Main"],
  ["@/components/patient-records/RecordReader", "RecordReader"],
  ["@/components/patient-records/RecordProgress", "RecordProgress"],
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
          : () => null,
    },
  } as never;
}

async function run() {
  const { act, render, screen, waitFor, fireEvent, cleanup } = await import(
    "@testing-library/react"
  );
  const { default: PatientRecordUploadPage } = await import(
    "../../app/(reviewer)/patient-records/uploads/[uploadId]/page"
  );
  render(<PatientRecordUploadPage />);
  await waitFor(() => assert.match(screen.getByText(/record.pdf/).textContent ?? "", /49 页/));
  assert.equal(screen.queryByText("1217263"), null);
  assert.ok(
    screen.getByLabelText("号码类型"),
    "without recognized numbers, manual entry starts open",
  );
  assert.ok(poll, "empty initial identity status must still start polling");
  await act(async () => {
    poll?.();
  });
  await waitFor(() => assert.ok(screen.getByText("1217263")));
  assert.equal(identityRequests, 2);
  assert.equal(screen.queryByLabelText("号码类型"), null);
  fireEvent.click(screen.getByRole("button", { name: "+ 添加其他号码" }));
  assert.ok(screen.getByLabelText("号码类型"));
  cleanup();
}

test("empty identity after upload polls until candidates appear without reload", run);

test("hospital-unconfirmed append is selectable only after explicit confirmation; conflicts stay disabled", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  const { default: PatientRecordUploadPage } = await import(
    "../../app/(reviewer)/patient-records/uploads/[uploadId]/page"
  );
  identityRequests = 1;
  matchMode = "unconfirmed";
  appendCalls = 0;
  render(<PatientRecordUploadPage />);
  await waitFor(() => assert.ok(screen.getByText("1217263")));
  fireEvent.click(screen.getByLabelText("保存为已有就诊的新版本"));
  await waitFor(() => assert.ok(screen.getByText(/医院未确认，请核对/)));
  assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "确认并进入病历" }).disabled, true);
  fireEvent.click(document.querySelector('input[name="encounter-match"]')!);
  assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "确认并进入病历" }).disabled, false);
  // An in-app dialog (not window.confirm) asks for the explicit hospital check.
  fireEvent.click(screen.getByRole("button", { name: "确认并进入病历" }));
  await waitFor(() => assert.ok(screen.getByRole("dialog")));
  assert.match(screen.getByRole("dialog").textContent ?? "", /医院未确认/);
  fireEvent.click(screen.getByRole("button", { name: "返回核对" }));
  await waitFor(() => assert.equal(screen.queryByRole("dialog"), null));
  assert.equal(appendCalls, 0);
  fireEvent.click(screen.getByRole("button", { name: "确认并进入病历" }));
  await waitFor(() => assert.ok(screen.getByRole("dialog")));
  fireEvent.click(screen.getByRole("button", { name: "是同一次就诊，追加新版本" }));
  await waitFor(() => assert.equal(appendCalls, 1));
  cleanup();

  identityRequests = 1;
  matchMode = "conflict";
  render(<PatientRecordUploadPage />);
  await waitFor(() => assert.ok(screen.getByText("1217263")));
  fireEvent.click(screen.getByLabelText("保存为已有就诊的新版本"));
  await waitFor(() => assert.ok(screen.getByText(/住院次数/)));
  assert.equal((document.querySelector('input[name="encounter-match"]') as HTMLInputElement).disabled, true);
  assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "确认并进入病历" }).disabled, true);
  cleanup();
});

test("admission-date append requires one in-app check for one or both warnings", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  const { default: PatientRecordUploadPage } = await import(
    "../../app/(reviewer)/patient-records/uploads/[uploadId]/page"
  );
  for (const kind of ["date", "both"] as const) {
    identityRequests = 1;
    matchMode = kind;
    appendCalls = 0;
    render(<PatientRecordUploadPage />);
    await waitFor(() => assert.ok(screen.getByText("1217263")));
    fireEvent.click(screen.getByLabelText("保存为已有就诊的新版本"));
    await waitFor(() => assert.ok(screen.getByText(/没有住院次数，按入院日期匹配，请核对/)));
    const radio = document.querySelector('input[name="encounter-match"]') as HTMLInputElement;
    assert.equal(radio.disabled, false);
    assert.equal(radio.checked, false);
    fireEvent.click(radio);
    fireEvent.click(screen.getByRole("button", { name: "确认并进入病历" }));
    const dialog = await waitFor(() => screen.getByRole("dialog"));
    assert.match(dialog.textContent ?? "", /没有住院次数，按入院日期匹配，请核对/);
    if (kind === "both") assert.match(dialog.textContent ?? "", /医院未确认，请核对/);
    assert.equal(screen.getAllByRole("dialog").length, 1);
    assert.equal(appendCalls, 0);
    fireEvent.click(screen.getByRole("button", { name: "是同一次就诊，追加新版本" }));
    await waitFor(() => assert.equal(appendCalls, 1));
    cleanup();
  }
});


test("HIS identity confirmation replays JSON fields without a PDF reader or fake page", async () => {
  const {render,screen,within,waitFor,fireEvent,cleanup}=await import("@testing-library/react");
  const {default:Page}=await import("../../app/(reviewer)/patient-records/uploads/[uploadId]/page");
  const original={...version}; const oldCandidate={...found.candidates[0]};
  version.source_kind="mda_medcase";version.page_count=null;version.original_name="hospital-record.json";version.read_at="2026-10-08T12:00:00Z";
  found.candidates[0]={...oldCandidate,page_no:null,locator:{kind:"snapshot_field",version_id:"upload-1",snapshot_sha256:"a".repeat(64),json_pointer:"/info/mc_code"}};
  try {
    for (const role of ["member", "admin"]) {
      user.role = role;
      identityRequests = 1;
      identitySourceReads.length = 0;
      originalDownloads.length = 0;
      render(<Page />);
      await screen.findByText("1217263");
      assert.equal(screen.queryByText(/第 1 页/),null);
      assert.ok(screen.getByText(/读取时间：10月8日 20:00/));
      fireEvent.click(screen.getByRole("button",{name:"查看原始字段"}));
      const panel = screen.getByRole("region",{name:"院内病案原件核对"});
      await within(panel).findByText("1217263");
      assert.deepEqual(identitySourceReads, [["upload-1", oldCandidate.candidate_id]]);
      assert.doesNotMatch(panel.textContent ?? "", /\/info\/mc_code/);
      if (role === "admin") {
        assert.equal(within(panel).queryByRole("button", { name: "下载 JSON 原件" }), null);
        fireEvent.click(within(panel).getByText("技术详情"));
        fireEvent.click(await within(panel).findByRole("button",{name:"下载 JSON 原件"}));
        await waitFor(()=>assert.deepEqual(originalDownloads,["upload-1"]));
      } else {
        assert.equal(within(panel).queryByRole("button",{name:"下载 JSON 原件"}),null);
      }
      assert.equal(document.querySelectorAll("img").length,0);
      cleanup();
    }
  } finally {
    cleanup(); user.role = "member";
    Object.assign(version,original); delete version.source_kind; delete version.read_at;
    found.candidates[0]=oldCandidate;
  }
});

test('two unchanged recognized candidates can be confirmed without a modification basis', async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import('@testing-library/react');
  const { default: Page } = await import('../../app/(reviewer)/patient-records/uploads/[uploadId]/page');
  const previous = found.candidates;
  found.candidates = [
    {candidate_id:'ip',field:'inpatient_no',value:'123456',snippet:'住院号123456',page_no:1},
    {candidate_id:'date',field:'admission_date',value:'2026-10-20 ',snippet:'入院日期2026-10-20 ',page_no:1},
  ];
  identityRequests = 1;
  try {
    render(<Page />);
    await waitFor(() => assert.ok(screen.getByText('123456')));
    assert.equal(screen.queryByText('修改依据'), null);
    const confirm = screen.getByRole('button', {name:'确认并进入病历'}) as HTMLButtonElement;
    assert.equal(confirm.disabled, false);
    fireEvent.click(screen.getAllByRole('button', {name:'修改候选值'})[0]);
    fireEvent.change(screen.getByLabelText(/按原件更正/), {target:{value:'654321'}});
    assert.ok(screen.getByText('修改依据'));
    assert.equal(confirm.disabled, true);
  } finally { cleanup(); found.candidates = previous; }
});

test('shared unconfirmed upload is readable without polling or identity edits', async () => {
  const { render, screen, waitFor, cleanup } = await import('@testing-library/react');
  const { default: Page } = await import('../../app/(reviewer)/patient-records/uploads/[uploadId]/page');
  user.user_id = 'same-department-reader';
  const before = identityRequests;
  poll = undefined;
  try {
    render(<Page />);
    await waitFor(() => assert.ok(screen.getByText(/record.pdf/)));
    assert.equal(identityRequests, before);
    assert.equal(poll, undefined);
    assert.equal(screen.queryByRole('button', { name: '作废这次上传' }), null);
    assert.equal(screen.queryByRole('button', { name: '确认并进入病历' }), null);
  } finally { cleanup(); user.user_id = 'member-a'; }
});
