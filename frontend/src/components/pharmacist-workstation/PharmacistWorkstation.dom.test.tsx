import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { CreateScheduledTaskReq } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import type { MedcaseRecord } from "@/lib/hospital-api";

let user = { user_id: "pharmacist", role: "member", access_profile: "standard", display_name: "测试药师" };
let scheduler = true;
let chat = true;
let failed = false;
let workflowList = true;
let submitted: CreateScheduledTaskReq | null = null;
const routes: string[] = [];
const railRuns: Array<Record<string, unknown>> = [];
let conversationTurns: Array<Record<string, unknown>> = [];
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
const agentGroups = [
  { id: "g1", name: "入院评估", description: "入院药学评估", status: 1, type: 0, member_count: 1, created_at: "2026-11-01", updated_at: "2026-11-01", members: [{ agent_id: "agent", name: "用药检查", idx: 0 }] },
  { id: "g2", name: "药物重整", description: "", status: 1, type: 0, member_count: 0, created_at: "2026-11-01", updated_at: "2026-11-01", members: [] },
];
const runnable = (patient: PatientRecordEncounter) => !patient.voided && patient.default_run_ready === true
  && Boolean(patient.default_readable_version_id);
const medcases: MedcaseRecord[] = patients.map((patient) => ({
  id: `case-${patient.encounter_id}`, userid: "pharmacist", platform_user_id: null, instid: "test",
  patient_name: patient.display_summary, patient_code: `code-${patient.encounter_id}`, mc_code: `mc-${patient.encounter_id}`,
  visit_number: `visit-${patient.encounter_id}`, visit_type: 2, visit_date: patient.encounter_time,
  created_at: patient.created_at, updated_at: patient.created_at, note: null, can_edit: true, can_delete: true,
  department: patient.clinical_context?.department,
  diagnosis: patient.clinical_context?.diagnoses?.join("；"),
  admission_status: patient.clinical_context?.admission_status,
  read_state: { version_id: runnable(patient) ? patient.default_readable_version_id : null,
    encounter_id: runnable(patient) ? patient.encounter_id : null, detail_count: 3,
    status: runnable(patient) ? "succeeded" : "unread", has_version: runnable(patient), using_previous: false, job: null },
}));
medcases.push({ ...medcases[0], id: "case-unread", patient_name: "未读入患者", patient_code: "unread-code",
  visit_number: "unread-visit", mc_code: "unread-mc", department: "未读入科室", diagnosis: "源病案诊断",
  read_state: { version_id: null, encounter_id: null, detail_count: 3, status: "unread", has_version: false, using_previous: false, job: null } });
const sourceCalls: Array<Record<string, string | number>> = [];
mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/navigation", { usePathname: () => "/pharmacist-workstation", useSearchParams: () => new URLSearchParams(), useRouter: () => ({ push: (route: string) => routes.push(route), replace: (route: string) => routes.push(route) }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
mock("@/lib/branding-context", { useBranding: () => ({ branding: { app_name: "院内药师工作站" } }), workstationName: () => "院内药师工作站" });
mock("@/lib/auth-context", { useAuth: () => ({ user }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
class ApiRequestError extends Error { constructor(public status: number) { super("测试接口错误"); } }
// 院内接口已拆到 @/lib/hospital-api；两个模块用同一组替身。
const apiStubs = {
  BATCH_OBJECT_MAX: 2, ApiRequestError,
  getFeatureFlagsResult: async () => ({ flags: { scheduler, chat }, statusUnknown: false }),
  listMedcases: async (filters: Record<string, string | number>) => {
    sourceCalls.push(filters);
    if (failed) throw new ApiRequestError(503);
    const matches = medcases.filter((row) => (!filters.q || [row.patient_name, row.patient_code, row.visit_number, row.mc_code].some(value => value?.includes(String(filters.q))))
      && (!filters.read_status || Boolean(row.read_state?.version_id) === (filters.read_status === "read"))
      && (!filters.department || row.department?.includes(String(filters.department)))
      && (!filters.diagnosis || row.diagnosis?.includes(String(filters.diagnosis)))
      && (!filters.admission || row.admission_status === filters.admission));
    const start = (Number(filters.page) - 1) * Number(filters.page_size);
    return { items: matches.slice(start, start + Number(filters.page_size)), total: matches.length };
  },
  getMedcaseWorkspace: async (id: string) => {
    const medcase = medcases.find(row => row.id === id)!;
    return { medcase, summary: null, categories: [], record: medcase.read_state };
  },
  listSkills: async (filters: { encounter_input?: boolean }) => filters.encounter_input ? agents.filter((item) => item.skill_kind !== "workflow") : agents,
  getPatientRecordEncounter: async (id: string) => patients.find((item) => item.encounter_id === id),
  listPatientRecordFacts: async (id: string, dimension: string) => ({ items: [{ fact_id: id, dimension, fields: { name: dimension === "medication_order" ? `来源药品-${id}` : `来源检验-${id}`, dose: "源剂量", unit: "源单位", frequency: "源频次", start_time: "2026-11-01" }, quality: "confirmed", sources: [] }], total: 1 }),
  getPatientRecordFactsSummary: async (version: string) => ({
    version_id: version, parse_run_id: "run", voided: false, has_published: true,
    dimensions: {
      basic_info: { count: 4, needs_review: 0 }, diagnosis: { count: 1, needs_review: 0 },
      medication_order: { count: 2, needs_review: 0 }, lab_result: { count: 3, needs_review: 1 },
    },
    facts: { status: "published", label: "已整理", completed: 1, total: 1, failed: 0 },
    failures: [],
  }),
  getPatientRecordDirectory: async () => ({ items: [{ document_id: "doc", document_type: "入院记录", source_kind: "pdf", start_page: 1, end_page: 2 }], document_structure: { status: "complete" } }),
  listSkillRuns: async () => ({ items: [], total: 0 }),
  listScheduledTasks: async () => ({ items: [] }),
  listPatientRecordRuns: async () => { throw new Error("报告栏不得查询运行记录"); },
  listMedcaseReports: async (params: Record<string, unknown>) => {
    assert.equal(params.medcase_id, "case-p1");
    return { items: [
      { id: "report-1", report_kind: "item", title: "已保存的单项报告", agent_name: "用药检查", status: 0, created_at: "2026-11-10T02:00:00Z" },
      { id: "summary-1", report_kind: "summary", title: "已保存的综合报告", agent_name: "患者综合报告", status: 1, created_at: "2026-11-10T02:00:00Z" },
    ], total: 2 };
  },
  listAgentGroups: async () => ({ items: agentGroups.map(({ members, ...group }) => group), total: agentGroups.length }),
  getAgentGroup: async (id: string) => agentGroups.find((group) => group.id === id) ?? agentGroups[0],
  getSkillRunConfigV2: async () => ({ workflow_format: "general_workflow_v2", can_run: true, selected_version_id: "group-v2", input_schema: { fields: [{ key: "patients", type: workflowList ? "list<encounter>" : "encounter", label: "患者", required: true }] } }),
  createSkillConversationTurn: async (payload: Record<string, unknown>) => {
    railRuns.push(payload);
    const runId = `rail-run-${railRuns.length}`;
    return { run_id: runId, status: "queued", question: String(payload.content || ""), conversation_key: "conversation-1" };
  },
  listSkillConversationTurns: async () => ({ items: conversationTurns, conversation_key: "conversation-1" }),
  getUnifiedSkillRunProgress: async () => ({ run_id: "rail-run-1", runner_scope: "general", status: "running", technical_access: false, next_after_seq: 1, event_count: 1,
    events: [{ seq: 1, event_type: "started", status: "running", category: "run_state", group: "run_state", title: "开始执行" }] }),
  streamSkillRunProgress: async (_runId: string, options: { onUpdate: (update: Record<string, unknown>) => void }) => {
    options.onUpdate({ status: "success", terminal: true, next_after_seq: 2, event_count: 2,
      events: [{ seq: 2, event_type: "completed", status: "done", category: "run_state", group: "run_state", title: "执行完成" }] });
  },
  getUnifiedSkillRunDetail: async () => ({ run_id: "rail-run-1", status: "success", runner_scope: "general" }),
  refreshPatientRecordBeforeRun: async (versionId: string) => ({ status: "not_needed", version_id: versionId }),
  // 主线定时任务对话框：精确版本经 listSelectableScheduledSkills({skill_id, skill_version_id}) 交接。
  listSelectableScheduledSkills: async (target?: { skill_id: string; skill_version_id: string }) =>
    agents.filter((item) => item.skill_id !== "denied" && (!target || item.skill_id === target.skill_id))
      .map((item) => ({ skill_id: item.skill_id, skill_name: item.skill_name, skill_version_id: target?.skill_version_id ?? item.runnable_version_id ?? "", requires_input_text: false, supports_sandbox_settings: false })),
  previewCron: async () => ({ next_runs: [] }),
  createScheduledTask: async (payload: CreateScheduledTaskReq) => { submitted = payload; return { task_id: "new" }; },
};
mock("@/lib/api", apiStubs);
mock("@/lib/hospital-api", apiStubs);
const { render, screen, fireEvent, waitFor, cleanup, act } = require("@testing-library/react");
const { PharmacistWorkstation } = require("./PharmacistWorkstation");
const { PatientWorkspaceView } = require("./PatientWorkspaceView");
const { clearWardPatientSummaryCache } = require("@/lib/pharmacist-workstation-summary");
afterEach(() => {
  cleanup(); scheduler = true; chat = true; failed = false; workflowList = true; submitted = null;
  routes.length = 0; sourceCalls.length = 0; railRuns.length = 0; conversationTurns = []; user = { ...user, role: "member", user_id: "pharmacist" };
  sessionStorage.clear(); clearWardPatientSummaryCache();
});
async function open() {
  const view = render(<PharmacistWorkstation />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看患者 患者甲" })));
  return view;
}
/** 患者工作台是独立路由：直接用地址参数渲染，不走列表页点击。 */
function renderWorkspace(encounterId: string, search = "") {
  return render(<PatientWorkspaceView encounterId={encounterId} search={search} />);
}

async function resizableWorkspace() {
  await act(async () => { renderWorkspace("p1"); });
  await waitFor(() => assert.ok(screen.getByRole("separator", { name: "调整患者列表宽度" })));
  const leftDivider = screen.getByRole("separator", { name: "调整患者列表宽度" }) as HTMLDivElement;
  const rightDivider = screen.getByRole("separator", { name: "调整助手宽度" }) as HTMLDivElement;
  const workspace = leftDivider.parentElement!;
  let width = 1038;
  const sizes = () => ({
    left: parseFloat(workspace.style.getPropertyValue("--patient-col-width")) || 190,
    right: parseFloat(workspace.style.getPropertyValue("--assistant-col-width")) || 250,
  });
  const box = (size: number) => ({ width: size, height: 600, top: 0, left: 0, bottom: 600, right: size, x: 0, y: 0, toJSON() {} });
  workspace.getBoundingClientRect = () => box(width);
  workspace.firstElementChild!.getBoundingClientRect = () => box(sizes().left);
  workspace.lastElementChild!.getBoundingClientRect = () => box(sizes().right);
  return { leftDivider, rightDivider, workspace, sizes, setWidth: (value: number) => { width = value; } };
}

// jsdom has no PointerEvent constructor or pointer capture; dispatch the native fields React reads.
function pointer(target: HTMLElement, type: string, clientX: number, pointerId = 1) {
  const event = new window.MouseEvent(type, { clientX, button: 0, bubbles: true });
  Object.defineProperty(event, "pointerId", { value: pointerId });
  fireEvent(target, event);
}

test("工作台两条分割线独立拖动，保留中栏和侧栏最小宽度，结束或取消后停止调整", async () => {
  const { leftDivider, rightDivider, workspace, sizes } = await resizableWorkspace();
  assert.equal(workspace.style.getPropertyValue("--patient-col-width"), "", "首次进入保留 CSS 的默认宽度");
  let captured = 0;
  Object.defineProperty(leftDivider, "setPointerCapture", { value: (id: number) => { captured = id; } });
  pointer(leftDivider, "pointerdown", 190);
  assert.equal(captured, 1);
  assert.equal(document.activeElement, leftDivider);
  pointer(leftDivider, "pointermove", 290, 2);
  assert.deepEqual(sizes(), { left: 190, right: 250 }, "其他指针不能拖动");
  pointer(leftDivider, "pointermove", 290);
  assert.deepEqual(sizes(), { left: 290, right: 250 });
  pointer(leftDivider, "pointermove", 2000);
  assert.deepEqual(sizes(), { left: 428, right: 250 }, "中栏至少保留 360px");
  pointer(leftDivider, "pointermove", -200);
  assert.deepEqual(sizes(), { left: 190, right: 250 });
  pointer(leftDivider, "pointerup", -200);
  pointer(leftDivider, "pointermove", 400);
  assert.deepEqual(sizes(), { left: 190, right: 250 });
  assert.equal(leftDivider.hasAttribute("data-dragging"), false);

  pointer(rightDivider, "pointerdown", 788);
  pointer(rightDivider, "pointermove", 688);
  assert.deepEqual(sizes(), { left: 190, right: 350 }, "右分割线向左拖只增加右栏");
  pointer(rightDivider, "pointermove", -2000);
  assert.deepEqual(sizes(), { left: 190, right: 488 });
  pointer(rightDivider, "pointermove", 2000);
  assert.deepEqual(sizes(), { left: 190, right: 250 });
  pointer(rightDivider, "pointercancel", 2000);
  pointer(rightDivider, "pointermove", 600);
  assert.deepEqual(sizes(), { left: 190, right: 250 });
  assert.equal(rightDivider.hasAttribute("data-dragging"), false);
});

test("工作台分割线支持方向键，后续调整按当前工作区宽度钳制", async () => {
  const { leftDivider, rightDivider, sizes, setWidth } = await resizableWorkspace();
  assert.equal(leftDivider.tabIndex, 0);
  assert.equal(rightDivider.getAttribute("aria-orientation"), "vertical");
  fireEvent.keyDown(leftDivider, { key: "ArrowRight" });
  assert.deepEqual(sizes(), { left: 206, right: 250 });
  assert.equal(leftDivider.getAttribute("aria-valuenow"), "206");
  fireEvent.keyDown(rightDivider, { key: "ArrowLeft" });
  assert.deepEqual(sizes(), { left: 206, right: 266 });
  fireEvent.keyDown(rightDivider, { key: "ArrowRight" });
  assert.deepEqual(sizes(), { left: 206, right: 250 });
  fireEvent.keyDown(leftDivider, { key: "ArrowLeft" });
  assert.deepEqual(sizes(), { left: 190, right: 250 });
  setWidth(900);
  pointer(leftDivider, "pointerdown", 190);
  pointer(leftDivider, "pointermove", 2000);
  assert.deepEqual(sizes(), { left: 290, right: 250 }, "不使用缩窗前的可拖动上限");
  assert.equal(leftDivider.getAttribute("aria-valuemax"), "290");
  pointer(leftDivider, "lostpointercapture", 2000);
  pointer(leftDivider, "pointermove", 200);
  assert.deepEqual(sizes(), { left: 290, right: 250 });
  assert.equal(leftDivider.hasAttribute("data-dragging"), false);
});

async function batchMode() {
  fireEvent.click(screen.getByRole("button", { name: "批量选择" }));
  await waitFor(() => assert.ok(screen.getByRole("checkbox", { name: "选择患者 患者甲" })));
}

test("department and disease intersect; changing scope clears selection; missing metadata never matches", async () => {
  await open();
  await batchMode();
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.change(screen.getByLabelText("按科室筛选"), { target: { value: "心内科" } });
  await waitFor(() => assert.ok(screen.queryByRole("checkbox", { name: "选择患者 患者乙" }) === null));
  assert.equal(screen.queryByRole("checkbox", { name: "选择患者 患者丁" }), null);
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者甲" }).checked, false);
  fireEvent.change(screen.getByLabelText("按疾病筛选"), { target: { value: "高血压；心力衰竭" } });
  await waitFor(() => assert.ok(screen.queryByRole("checkbox", { name: "选择患者 患者丙" }) === null));
  fireEvent.change(screen.getByLabelText("搜索患者"), { target: { value: "不存在" } });
  await waitFor(() => assert.ok(screen.getByText("没有符合条件的患者")));
  fireEvent.click(screen.getByRole("button", { name: "重置" }));
  await waitFor(() => assert.ok(screen.getByRole("checkbox", { name: "选择患者 患者丁" })));
});

test("工作台包含未读入的源病案，详情复用病历管理入口且不能混入运行名单", async () => {
  await open();
  assert.ok(sourceCalls.some(call => call.page === 1 && call.page_size === 9));
  assert.ok(screen.getByRole("button", { name: "查看患者 未读入患者" }));
  await waitFor(() => assert.ok(screen.getAllByText("源病案诊断").length));
  await batchMode();
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 未读入患者" }).disabled, true);
  fireEvent.click(screen.getByRole("button", { name: "查看患者 未读入患者" }));
  assert.equal(routes.at(-1), "/med-cases?id=case-unread");
  fireEvent.change(screen.getByLabelText("搜索患者"), { target: { value: "unread-mc" } });
  await waitFor(() => assert.ok(screen.queryByRole("button", { name: "查看患者 患者甲" }) === null));
  assert.ok(screen.getByRole("button", { name: "查看患者 未读入患者" }));
  assert.ok(sourceCalls.some(call => call.q === "unread-mc"));
});

test("病案深链使用该病案的版本，左轨仍包含未读入源病案", async () => {
  renderWorkspace("p2", "medcase=case-p2");
  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "医嘱" })));
  fireEvent.click(screen.getByRole("tab", { name: "医嘱" }));
  await waitFor(() => assert.ok(screen.getByText("来源药品-v-p2")));
  const unread = screen.getByRole("button", { name: /未读入患者/ });
  fireEvent.click(unread);
  assert.equal(routes.at(-1), "/med-cases?id=case-unread");
});

test("batch handoff keeps exact patient/version pairs; unready/denied rows and over-limit selection cannot launch", async () => {
  await open();
  await batchMode();
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者丙" }).disabled, true);
  assert.equal(screen.queryByRole("option", { name: "无权运行" }), null);
  fireEvent.click(screen.getByRole("button", { name: "选择筛选结果" }));
  await waitFor(() => assert.ok(screen.getByRole("alert").textContent!.includes("最多选择 2")));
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
  await batchMode();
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
  await batchMode();
  fireEvent.change(screen.getByLabelText("按科室筛选"), { target: { value: "心内科" } });
  fireEvent.change(screen.getByLabelText("按疾病筛选"), { target: { value: "高血压；心力衰竭" } });
  fireEvent.click(screen.getByRole("button", { name: "智能体组", exact: true }));
  fireEvent.change(screen.getByLabelText("选择智能体组"), { target: { value: "group" } });
  await waitFor(() => assert.equal(screen.getByRole("button", { name: "设为定时任务" }).disabled, false));
  fireEvent.click(screen.getByRole("button", { name: "设为定时任务" }));
  await waitFor(() => assert.equal(screen.getByRole("button", { name: "创建任务" }).disabled, false));
  assert.equal(screen.getByLabelText("任务名称 *").value, "心内科 · 联合查房");
  fireEvent.click(screen.getByRole("button", { name: "创建任务" }));
  await waitFor(() => assert.ok(submitted));
  assert.equal(submitted!.skill_version_id, "group-v2");
  assert.match(submitted!.input_text!, /科室：心内科\n疾病：高血压；心力衰竭/);
  assert.match(submitted!.input_text!, /本次执行时/);
  assert.doesNotMatch(submitted!.input_text!, /p1|v-p1|患者甲/);
});

test("viewer and disabled scheduler retain browsing but remove write controls", async () => {
  user.role = "viewer";
  await open();
  assert.equal(screen.queryByRole("button", { name: "批量选择" }), null);
  assert.equal(screen.queryByRole("checkbox"), null);
  assert.equal(screen.queryByRole("button", { name: "运行智能体" }), null);
  cleanup(); user.role = "member"; scheduler = false;
  await open();
  await batchMode();
  assert.equal(screen.queryByRole("button", { name: "设为定时任务" }), null);
  assert.ok(screen.getByText("定时任务功能尚未启用。"));
});

test("patient failure is retryable and account changes discard the previous selection", async () => {
  failed = true;
  const view = render(<PharmacistWorkstation />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "重试加载患者" })));
  failed = false;
  fireEvent.click(screen.getByRole("button", { name: "重试加载患者" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看患者 患者甲" })));
  await batchMode();
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  user = { ...user, user_id: "another-pharmacist" };
  await act(async () => view.rerender(<PharmacistWorkstation />));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "查看患者 患者甲" })));
  assert.equal(screen.queryByRole("checkbox", { name: "选择患者 患者甲" }), null);
  await batchMode();
  assert.equal(screen.getByRole("checkbox", { name: "选择患者 患者甲" }).checked, false);
});

test("选择患者进入独立工作台路由，临床页签用这位患者的版本", async () => {
  await open();
  await batchMode();
  fireEvent.click(screen.getByRole("checkbox", { name: "选择患者 患者甲" }));
  fireEvent.click(screen.getByRole("button", { name: "查看患者 患者乙" }));
  await waitFor(() => assert.equal(routes.at(-1), "/patient-workspace/p2?medcase=case-p2"));
  cleanup();
  routes.length = 0;
  renderWorkspace("p2");
  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "医嘱" })));
  fireEvent.click(screen.getByRole("tab", { name: "医嘱" }));
  await waitFor(() => assert.ok(screen.getByText("来源药品-v-p2")));
  assert.equal(screen.queryByText("来源药品-v-p1"), null);
  fireEvent.click(screen.getByRole("tab", { name: "检验" }));
  await waitFor(() => assert.ok(screen.getByText("来源检验-v-p2")));
  fireEvent.click(screen.getByRole("tab", { name: "病历原文" }));
  await waitFor(() => assert.ok(screen.getByRole("link", { name: /入院记录/ })));
  assert.equal(screen.getByRole("link", { name: /入院记录/ }).getAttribute("href"), "/patient-records/p2?version=v-p2");
  fireEvent.click(screen.getByRole("button", { name: /返回列表/ }));
  await waitFor(() => assert.equal(routes.at(-1), "/pharmacist-workstation"));
});

test("late clinical response for a previous patient cannot replace the current patient's data", async () => {
  const api = require("@/lib/api");
  const original = api.listPatientRecordFacts;
  let release: (value: unknown) => void = () => {};
  const pending = new Promise((resolve) => { release = resolve; });
  api.listPatientRecordFacts = (...args: unknown[]) => args[0] === "v-p1" && args[1] === "medication_order" ? pending : original(...args);
  try {
    const view = renderWorkspace("p1");
    await waitFor(() => assert.ok(screen.getByRole("tab", { name: "医嘱" })));
    fireEvent.click(screen.getByRole("tab", { name: "医嘱" }));
    // 左轨切换患者 = 换地址：新患者自己的数据先回来，旧患者的迟到响应一律丢弃。
    await act(async () => view.rerender(<PatientWorkspaceView encounterId="p2" search="" />));
    await waitFor(() => assert.ok(screen.getByRole("tab", { name: "医嘱" })));
    fireEvent.click(screen.getByRole("tab", { name: "医嘱" }));
    await waitFor(() => assert.ok(screen.getByText("来源药品-v-p2")));
    await act(async () => release({ items: [{ fact_id: "old", fields: { name: "迟到的旧患者资料" }, quality: "confirmed" }], total: 1 }));
    assert.ok(screen.getByText("来源药品-v-p2"));
    assert.equal(screen.queryByText("迟到的旧患者资料"), null);
  } finally { api.listPatientRecordFacts = original; }
});

test("cards show diagnosis from the record", async () => {
  await open();
  await waitFor(() => assert.ok(screen.getAllByText("来源检验-v-p1").length >= 1));
});

test("药学监护 lists every agent group, its sub-agents in the rail and the conversation reports", async () => {
  renderWorkspace("p1", "medcase=case-p1");
  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "入院评估" })));
  assert.ok(screen.getByRole("tab", { name: "药物重整" }));
  await waitFor(() => assert.ok(screen.getByRole("option", { name: /用药检查/ })));
  await waitFor(() => assert.ok(screen.getByText("已保存的单项报告")));
  assert.ok(screen.getByText("已保存的综合报告"));
  assert.deepEqual(screen.getAllByRole("link", { name: "查看报告" }).map((link: HTMLElement) => link.getAttribute("href")), [
    "/med-cases/reports?report_id=report-1&report_kind=item",
    "/med-cases/reports?report_id=summary-1&report_kind=summary",
  ]);
  assert.equal(screen.queryByText("尚未存为报告"), null);
  fireEvent.click(screen.getByRole("tab", { name: "药物重整" }));
  await waitFor(() => assert.ok(screen.getByText("这个智能体组还没有配置智能体")));
  fireEvent.click(screen.getByRole("tab", { name: "入院评估" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "发送消息" })));
  fireEvent.click(screen.getByRole("button", { name: "发送消息" }));
  await waitFor(() => assert.equal(railRuns.length, 1));
  assert.equal(railRuns[0].skill_id, "agent");
  assert.equal(railRuns[0].encounter_id, "p1");
  assert.equal(railRuns[0].version_id, "v-p1");
  assert.equal(railRuns[0].content, "");
  await waitFor(() => assert.ok(screen.getByText(/这一轮没有生成报告正文/)));
  assert.equal(screen.queryByRole("link", { name: /查看完整报告/ }), null,
    "运行详情属于中间过程，不给读者入口");
  assert.equal(routes.length, 0, "inline ask must not leave the workstation");
});

test("re-entering a patient re-attaches to the background conversation instead of asking again", async () => {
  conversationTurns = [{ run_id: "rail-run-1", status: "running", question: "本次关注出血风险", conclusion: "", created_at: null, ended_at: null }];
  renderWorkspace("p1");
  await waitFor(() => assert.ok(screen.getByText(/本次关注出血风险/)), "the stored turn is rendered, not a blank form");
  assert.equal(screen.queryByRole("link", { name: /查看完整报告/ }), null,
    "运行详情属于中间过程，不给读者入口");
});

test("按病案号搜索后科室筛选框仍在（选项保留已见过的科室）", async () => {
  await open();
  assert.ok(screen.getByLabelText("按科室筛选"));
  fireEvent.change(screen.getByLabelText("搜索患者"), { target: { value: "不存在" } });
  await waitFor(() => assert.ok(screen.getByText("没有符合条件的患者")));
  const department = screen.getByLabelText("按科室筛选") as HTMLSelectElement;
  assert.ok([...department.options].some((option) => option.value === "心内科"));
});

test("带病案号打开或刷新后，科室框仍列出本浏览器记住的科室", async () => {
  localStorage.clear();
  try {
    localStorage.setItem("hospital.workstation.departments.pharmacist:member:standard", "肾内科");
    await open();
    const department = screen.getByLabelText("按科室筛选") as HTMLSelectElement;
    assert.ok([...department.options].some((option) => option.value === "肾内科"), "remembered before this page loaded");
    assert.match(localStorage.getItem("hospital.workstation.departments.pharmacist:member:standard") || "", /心内科/);
  } finally {
    localStorage.clear();
  }
});

test("刷新后回到上次选的智能体组和子智能体（本浏览器记住）", async () => {
  localStorage.clear();
  agentGroups[0].members.push({ agent_id: "denied", name: "无权运行", idx: 1 });
  try {
    localStorage.setItem("hospital.workstation.agent.g1", "denied");
    const first = renderWorkspace("p1");
    await waitFor(() => assert.equal((screen.getByLabelText("子智能体") as HTMLSelectElement).value, "denied"));
    fireEvent.change(screen.getByLabelText("子智能体"), { target: { value: "agent" } });
    assert.equal(localStorage.getItem("hospital.workstation.agent.g1"), "agent");
    fireEvent.click(screen.getByRole("tab", { name: "药物重整" }));
    assert.equal(localStorage.getItem("hospital.workstation.group"), "g2");
    first.unmount();
    renderWorkspace("p1");
    await waitFor(() => assert.equal(screen.getByRole("tab", { name: "药物重整" }).getAttribute("aria-selected"), "true"));
  } finally {
    agentGroups[0].members.pop();
    localStorage.clear();
  }
});
