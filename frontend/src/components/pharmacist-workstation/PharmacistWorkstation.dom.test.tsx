import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { CreateScheduledTaskReq, PatientRecordEncounter } from "@/lib/api";

let user = { user_id: "pharmacist", role: "member", access_profile: "standard", display_name: "测试药师" };
let scheduler = true;
let failed = false;
let workflowList = true;
let submitted: CreateScheduledTaskReq | null = null;
const routes: string[] = [];
const patients: PatientRecordEncounter[] = [
  { encounter_id: "p1", display_summary: "患者甲", clinical_context: { department: "心内科", diagnoses: ["高血压", "心力衰竭"], admission_status: "inpatient" as const, bed_no: "01" } },
  { encounter_id: "p2", display_summary: "患者乙", clinical_context: { department: "内分泌科", diagnoses: ["糖尿病"], admission_status: "inpatient" as const } },
  { encounter_id: "p3", display_summary: "患者丙", default_run_ready: false, clinical_context: { department: "心内科", diagnoses: ["高血压"] } },
  { encounter_id: "p4", display_summary: "患者丁", clinical_context: null },
].map((item) => ({ uploaded_by: "pharmacist", hospital: "测试医院", source: "his", encounter_time: "2026-11-01", created_at: "2026-11-01", revision: 1, identifier_summary: [], default_readable_version_id: `v-${item.encounter_id}`, latest_active_version_id: `v-${item.encounter_id}`, default_run_ready: true, version_count: 1, active_version_count: 1, voided_version_count: 0, voided: false, ...item }));
const agents = [
  { skill_id: "agent", skill_name: "用药检查", skill_kind: "prompt", runnable_version_id: "agent-v3", can_run: true },
  { skill_id: "group", skill_name: "联合查房", skill_kind: "workflow", can_run: true },
  { skill_id: "denied", skill_name: "无权运行", skill_kind: "prompt", runnable_version_id: "denied-v1", can_run: false },
];
mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/navigation", { usePathname: () => "/", useRouter: () => ({ push: (route: string) => routes.push(route) }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
mock("@/lib/branding-context", { useBranding: () => ({ branding: { app_name: "院内药师工作站" } }), workstationName: () => "院内药师工作站" });
mock("@/lib/auth-context", { useAuth: () => ({ user }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
class ApiRequestError extends Error { constructor(public status: number) { super("测试接口错误"); } }
mock("@/lib/api", {
  BATCH_OBJECT_MAX: 2, ApiRequestError,
  getFeatureFlagsResult: async () => ({ flags: { scheduler, chat: false }, statusUnknown: false }),
  listRunnableEncounters: async () => { if (failed) throw new ApiRequestError(503); return { items: patients, total: patients.length }; },
  listSkills: async (filters: { encounter_input?: boolean }) => filters.encounter_input ? agents.filter((item) => item.skill_kind !== "workflow") : agents,
  listPatientRecordFacts: async (id: string, dimension: string) => ({ items: [{ fact_id: id, dimension, fields: { name: dimension === "medication_order" ? `来源药品-${id}` : `来源检验-${id}`, dose: "源剂量", unit: "源单位", frequency: "源频次", start_time: "2026-11-01" }, quality: "confirmed", sources: [] }], total: 1 }),
  getPatientRecordDirectory: async () => ({ items: [{ document_id: "doc", document_type: "入院记录", source_kind: "pdf", start_page: 1, end_page: 2 }], document_structure: { status: "complete" } }),
  listSkillRuns: async () => ({ items: [] }),
  listScheduledTasks: async () => ({ items: [] }),
  getSkillRunConfigV2: async () => ({ workflow_format: "general_workflow_v2", can_run: true, selected_version_id: "group-v2", input_schema: { fields: [{ key: "patients", type: workflowList ? "list<encounter>" : "encounter", label: "患者", required: true }] } }),
  listSelectableScheduledSkills: async () => agents.filter((item) => item.skill_id !== "denied"),
  previewCron: async () => ({ next_runs: [] }),
  createScheduledTask: async (payload: CreateScheduledTaskReq) => { submitted = payload; return { task_id: "new" }; },
});
const { render, screen, fireEvent, waitFor, cleanup, act } = require("@testing-library/react");
const { PharmacistWorkstation } = require("./PharmacistWorkstation");
afterEach(() => { cleanup(); scheduler = true; failed = false; workflowList = true; submitted = null; routes.length = 0; user = { ...user, role: "member", user_id: "pharmacist" }; sessionStorage.clear(); });
async function open() {
  const view = render(<PharmacistWorkstation />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看患者 患者甲" })));
  return view;
}

test("department and disease intersect; changing scope clears selection; missing metadata never matches", async () => {
  await open();
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.change(screen.getByLabelText("按科室筛选"), { target: { value: "心内科" } });
  assert.equal(screen.queryByRole("checkbox", { name: "选择患者 患者乙" }), null);
  assert.equal(screen.queryByRole("checkbox", { name: "选择患者 患者丁" }), null);
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者甲" }).checked, false);
  fireEvent.change(screen.getByLabelText("按疾病筛选"), { target: { value: "心力衰竭" } });
  assert.equal(screen.queryByRole("checkbox", { name: "选择患者 患者丙" }), null);
  fireEvent.change(screen.getByLabelText("搜索患者"), { target: { value: "不存在" } });
  assert.ok(screen.getByText("没有符合条件的患者"));
  fireEvent.click(screen.getByRole("button", { name: "重置" }));
  assert.ok(screen.getByRole("checkbox", { name: "选择患者 患者丁" }));
});

test("batch handoff keeps exact patient/version pairs; unready/denied rows and over-limit selection cannot launch", async () => {
  await open();
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者丙" }).disabled, true);
  assert.equal(screen.queryByRole("option", { name: "无权运行" }), null);
  fireEvent.click(screen.getByRole("button", { name: "选择筛选结果" }));
  assert.ok(screen.getByRole("alert").textContent.includes("最多选择 2"));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者乙" }));
  fireEvent.change(screen.getByLabelText("选择智能体"), { target: { value: "agent" } });
  fireEvent.click(screen.getByRole("button", { name: "运行智能体（2）" }));
  const url = new URL(routes[0], "http://local");
  assert.equal(url.pathname, "/skills/agent/run");
  assert.equal(url.searchParams.get("skill_version_id"), "agent-v3");
  assert.deepEqual(JSON.parse(sessionStorage.getItem(`batch-check-selection:${url.searchParams.get("batch_selection")}`)!), [
    { encounter_id: "p1", version_id: "v-p1" }, { encounter_id: "p2", version_id: "v-p2" },
  ]);
});

test("groups resolve their published input; single-patient workflow cannot silently drop a batch", async () => {
  workflowList = false;
  await open();
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者乙" }));
  fireEvent.click(screen.getByRole("button", { name: "智能体组", exact: true }));
  fireEvent.change(screen.getByLabelText("选择智能体组"), { target: { value: "group" } });
  await waitFor(() => assert.ok(screen.getByText(/每次只接收一位患者/)));
  assert.equal(screen.getByRole("button", { name: "运行智能体组（2）" }).disabled, true);
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者乙" }));
  fireEvent.click(screen.getByRole("button", { name: "运行智能体组（1）" }));
  assert.match(routes[0], /skill_version_id=group-v2/);
});

test("schedule submits scope requirements and pinned group version, never the selected patient snapshot", async () => {
  await open();
  fireEvent.change(screen.getByLabelText("按科室筛选"), { target: { value: "心内科" } });
  fireEvent.change(screen.getByLabelText("按疾病筛选"), { target: { value: "高血压" } });
  fireEvent.click(screen.getByRole("button", { name: "智能体组", exact: true }));
  fireEvent.change(screen.getByLabelText("选择智能体组"), { target: { value: "group" } });
  await waitFor(() => assert.equal(screen.getByRole("button", { name: "设为定时任务" }).disabled, false));
  fireEvent.click(screen.getByRole("button", { name: "设为定时任务" }));
  await waitFor(() => assert.equal(screen.getByRole("button", { name: "创建定时任务" }).disabled, false));
  assert.equal(screen.getByLabelText("任务名称 *").value, "心内科 · 联合查房");
  fireEvent.click(screen.getByRole("button", { name: "创建定时任务" }));
  await waitFor(() => assert.ok(submitted));
  assert.equal(submitted!.skill_version_id, "group-v2");
  assert.match(submitted!.input_text!, /科室：心内科\n疾病：高血压/);
  assert.match(submitted!.input_text!, /本次执行时/);
  assert.doesNotMatch(submitted!.input_text!, /p1|v-p1|患者甲/);
});

test("viewer and disabled scheduler retain browsing but remove write controls", async () => {
  user.role = "viewer";
  await open();
  assert.equal(screen.queryByRole("button", { name: /运行智能体/ }), null);
  assert.equal(screen.queryByRole("checkbox"), null);
  assert.equal(screen.queryByRole("link", { name: "定时任务" }), null);
  cleanup(); user.role = "member"; scheduler = false;
  await open();
  assert.equal(screen.queryByRole("button", { name: "设为定时任务" }), null);
  assert.ok(screen.getByText("定时任务功能尚未启用。"));
});

test("patient failure is retryable and account changes discard the previous selection", async () => {
  failed = true;
  const view = render(<PharmacistWorkstation />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "重试加载患者" })));
  failed = false;
  fireEvent.click(screen.getByRole("button", { name: "重试加载患者" }));
  await waitFor(() => assert.ok(screen.getByRole("checkbox", { name: "选择患者 患者甲" })));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  user = { ...user, user_id: "another-pharmacist" };
  await act(async () => view.rerender(<PharmacistWorkstation />));
  await waitFor(() => assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者甲" }).checked, false));
});

test("patient focus is independent of selection and clinical tabs use the focused version", async () => {
  await open();
  await waitFor(() => assert.ok(screen.getByText("来源药品-v-p1")));
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.click(screen.getByRole("button", { name: "查看患者 患者乙" }));
  await waitFor(() => assert.ok(screen.getByText("来源药品-v-p2")));
  assert.equal(screen.queryByText("来源药品-v-p1"), null);
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者甲" }).checked, true);
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者乙" }).checked, false);
  fireEvent.keyDown(screen.getByRole("tab", { name: "医嘱用药" }), { key: "ArrowRight" });
  await waitFor(() => assert.ok(screen.getByText("来源检验-v-p2")));
  assert.equal(screen.getByRole("tab", { name: "检验检查" }).getAttribute("aria-selected"), "true");
  fireEvent.click(screen.getByRole("tab", { name: "病历原文" }));
  await waitFor(() => assert.ok(screen.getByRole("link", { name: /入院记录/ })));
  assert.equal(screen.getByRole("link", { name: /入院记录/ }).getAttribute("href"), "/patient-records/p2?version=v-p2");
});

test("late clinical response for a previous patient cannot replace the current patient's data", async () => {
  const api = require("@/lib/api");
  const original = api.listPatientRecordFacts;
  let release: (value: unknown) => void = () => {};
  const pending = new Promise((resolve) => { release = resolve; });
  api.listPatientRecordFacts = (...args: unknown[]) => args[0] === "v-p1" ? pending : original(...args);
  try {
    await open();
    fireEvent.click(screen.getByRole("button", { name: "查看患者 患者乙" }));
    await waitFor(() => assert.ok(screen.getByText("来源药品-v-p2")));
    await act(async () => release({ items: [{ fact_id: "old", fields: { name: "迟到的旧患者资料" }, quality: "confirmed" }], total: 1 }));
    assert.ok(screen.getByText("来源药品-v-p2"));
    assert.equal(screen.queryByText("迟到的旧患者资料"), null);
  } finally { api.listPatientRecordFacts = original; }
});
