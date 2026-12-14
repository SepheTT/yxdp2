import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLFormElement: dom.window.HTMLFormElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  File: dom.window.File,
  sessionStorage: dom.window.sessionStorage,
  HTMLInputElement: dom.window.HTMLInputElement,
  HTMLSelectElement: dom.window.HTMLSelectElement,
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
  requestAnimationFrame: (callback: FrameRequestCallback) => dom.window.setTimeout(() => callback(0), 0),
  cancelAnimationFrame: (handle: number) => dom.window.clearTimeout(handle),
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  localStorage: { getItem: () => null, setItem: () => undefined, removeItem: () => undefined },
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

type RunConfig = import("@/lib/api").SkillRunConfigV2;

/** Every host read the page makes, and every run it would submit. */
const calls: Array<{ name: string; args: unknown[] }> = [];
let runConfig: RunConfig;
/** When set, the host answers by the requested version instead of always with runConfig. */
let configFor: ((versionId: unknown) => RunConfig | Error) | null = null;
let maintenance: { create_accept: boolean; retry_after_seconds: number; status_page_path: string; message: string } | Error | null = null;
const accepting = { create_accept: true, retry_after_seconds: 0, status_page_path: "/status/skill-runs-maintenance", message: "" };
let skillAvailable = true;
let refreshStatus: 'not_needed' | 'failed' | 'updated' = 'not_needed';

const apiPath = require.resolve("@/lib/api");
const realApi = require("@/lib/api") as Record<string, unknown>;
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ...realApi,
    refreshPatientRecordBeforeRun: async (version_id: string) => ({ status: refreshStatus, version_id,
      read_at: '2026-10-01T03:04:00Z', ...(refreshStatus === 'updated' ? {new_version_id: 'new'} : {}) }),
    getSkillRunConfigV2: async (...args: unknown[]) => {
      calls.push({ name: "run-config", args });
      const answer = configFor ? configFor(args[1]) : runConfig;
      if (answer instanceof Error) throw answer;
      return answer;
    },
    createUnifiedSkillRun: async (...args: unknown[]) => {
      calls.push({ name: "create-run", args });
      return { run_id: "run_1" };
    },
    listLibraryFilesForChat: async () => ({items:[{file_id:"supplement_1",original_name:"化验单.csv"}],total:1}),
    uploadCaseFiles: async (...args: unknown[]) => {
      calls.push({ name: "upload", args });
      return ["file_uploaded_1"];
    },
    getUnifiedSkillRunDetail: async () => ({ run_id: "run_1", status: "success", events: [] }),
    getUnifiedSkillRunProgress: async () => ({
      run_id: "run_1",
      runner_scope: "general",
      status: "running",
      current_step: null,
      events: [],
      next_after_seq: 0,
      event_count: 0,
      technical_access: false,
    }),
    listSkillBindings: async (...args: unknown[]) => {
      calls.push({ name: "kb-bindings", args });
      return [];
    },
    listSkillDataTables: async (...args: unknown[]) => {
      calls.push({ name: "data-tables", args });
      return [];
    },
    listRuleCollections: async (...args: unknown[]) => {
      calls.push({ name: "rule-collections", args });
      return [];
    },
    listSkills: async (...args: unknown[]) => { calls.push({ name: "skills", args }); return [{ skill_id: "skill_1", skill_name: "用药点评", run_available: skillAvailable, run_block_message: skillAvailable ? null : "分类信息已暂停整理，请改用只读原文的版本。", runnable_version_id: "sv1", runnable_version_label: "package-technical", runnable_version_number: 3 }]; },
    listPatientRecordEncounters: async () => ({ items: [encounter], total: 1 }),
    listRunnableEncounters: async () => ({items:[encounter],total:1,selectable_count:encounter.default_run_ready ? 1 : 0,returned_count:1}),
    getPatientRecordEncounter: async () => encounter,
    listPatientRecordEncounterVersions: async () => ({ items: versions, total: versions.length }),
    listPatientRecordRuns: async () => ({ items: [
      { run_id: "failed", skill_name: "用药点评", version_label: "v0.3", upload_sequence: 1, status: "failed", report_status: "failed", created_at: "2026-10-01", record_evidence_status: "blocked", basis_status: "not_found" },
      { run_id: "partial", skill_name: "用药点评", version_label: "v0.3", upload_sequence: 1, status: "success", report_status: "partial", created_at: "2026-10-01", record_evidence_status: "partial", basis_status: "unverified", record_version_status: "voided" },
    ], total: 2 }),
    getBatchCheckReadiness: async (...args: unknown[]) => { calls.push({name:"batch-readiness",args}); return {ready:true}; },
    createBatchCheck: async (...args: unknown[]) => { calls.push({name:'create-batch',args}); return {run_id:'batch'}; },
    getSkillRunsMaintenanceStatus: async () => {
      calls.push({ name: "maintenance", args: [] });
      if (maintenance instanceof Error) throw maintenance;
      return maintenance;
    },
    getFeatureFlagsResult: async () => ({ flags: { chat: false } }),
  },
} as never;

const authPath = require.resolve("@/lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: {
    useAuth: () => ({ user: { user_id: "u1", role: "admin" } }),
    useOptionalAuth: () => ({ user: { user_id: "u1", role: "admin" } }),
  },
} as never;

let query = new URLSearchParams();
const pushes: string[] = [];
require('sonner').toast.warning = (...args: unknown[]) => calls.push({name:'refresh-toast',args});
const navPath = require.resolve("next/navigation");
require.cache[navPath] = {
  id: navPath,
  filename: navPath,
  loaded: true,
  exports: { useRouter: () => ({ push: (url: string) => pushes.push(url), replace: () => undefined }), useSearchParams: () => query },
} as never;

// The app chrome needs the sidebar provider and is not what this test is about.
const headerPath = require.resolve("@/components/layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: { Header: () => React.createElement("header") },
} as never;


const encounter = { encounter_id: "e1", uploaded_by: "u1", hospital: "测试医院", identifier_summary: [], version_count: 2, active_version_count: 2, default_readable_version_id: "v2", default_run_ready: true };
const versions = [1, 2].map((n) => ({ version_id: `v${n}`, encounter_id: "e1", upload_sequence: n, status: "active", processing: { classification: { status: "published", has_published: true } }, created_at: "2026-10-01" }));
const { UnifiedSkillRunPage } = require("./UnifiedSkillRunPage");
const { default: SkillRunEntryPage } = require("../../app/skills/[skillId]/run/page");
const { RecordRunEntry, RecordRunResults } = require("../patient-records/RecordRunSection");
const { BatchRecordLaunch } = require("../patient-records/BatchRecordLaunch");
const { RunResultRenderer } = require("./RunResultRenderer");
const { render, screen, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const base = { skill_id: "skill_1", skill_code: "fixture", skill_category: "general", skill_name: "用药点评", skill_scope: "general", execution_profile: "general_flexible", runtime_mode: "deep_agent", selected_version_id: "sv1", selected_version_label: "v0.3", can_run: true, is_owner: true, preferred_entry_shell: "chat", skill_config_json: {}, output_schema_json: {}, input_schema: { fields: [{ key: "record", label: "一次就诊", type: "encounter", required: true }, { key: "focus", label: "关注范围", type: "text" }] } } as RunConfig;

async function submit() {
  fireEvent.change(screen.getByLabelText("关注范围"), { target: { value: "关注用药" } });
  const button = screen.getByRole("button", { name: "开始运行" });
  fireEvent.click(button);
  await waitFor(() => assert.equal(calls.filter((c) => c.name === "create-run").length, 1));
  return calls.find((c) => c.name === "create-run")!.args[0] as Record<string, unknown>;
}

async function addSupplement() {
  fireEvent.click(screen.getByRole("button", { name: "从资料库选择" }));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "化验单.csv" })));
  fireEvent.click(screen.getByRole("button", { name: "化验单.csv" }));
  fireEvent.change(screen.getByLabelText("化验单.csv的资料用途"), {target:{value:"patient_data"}});
  fireEvent.click(screen.getByLabelText("我确认这份资料属于当前这位病人"));
}

async function run() {
  for (const [kind, label] of [["text", "关注范围"], ["string", undefined], ["textarea", "医保疑点"]] as const) {
    runConfig = { ...base, input_schema: { fields: [base.input_schema!.fields![0],
      { key: "focus_scope", type: kind, ...(label ? { label } : {}) }] } } as RunConfig;
    render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "sv1", fixedEncounter: { encounter_id: "e1", version_id: "v1" } }));
    await waitFor(() => assert.equal((screen.getByRole("button", { name: "开始运行" }) as HTMLButtonElement).disabled, false));
    const control = screen.getByLabelText(label || "关注范围");
    assert.equal(control.tagName, "TEXTAREA");
    const finding = "疑点项目：合成项目\n疑点问题：" + "合成说明".repeat(80);
    fireEvent.change(control, { target: { value: finding } });
    fireEvent.click(screen.getByRole("button", { name: "开始运行" }));
    await waitFor(() => assert.equal(calls.filter(c => c.name === "create-run").length, 1));
    assert.equal((calls.find(c => c.name === "create-run")!.args[0] as any).general_input.focus_scope, finding);
    cleanup(); calls.length = 0;
  }
  pushes.length = 0;
  runConfig = base;
  const readyProjection = versions[0].processing;
  versions[0].processing = { classification: { status: "pending", has_published: false } };
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "sv1", fixedEncounter: {encounter_id:"e1",version_id:"v1"} }));
  await waitFor(() => assert.match(document.body.textContent || "", /预选病历暂不可运行/));
  assert.equal((screen.getByRole("button", {name:"开始运行"}) as HTMLButtonElement).disabled, true);
  fireEvent.click(screen.getByRole("button", {name:"开始运行"}));
  assert.equal(calls.filter(c=>c.name==='create-run').length,0);
  cleanup(); calls.length=0;
  versions[0].processing = readyProjection;
  runConfig = base;
  render(React.createElement(RecordRunEntry, { encounterId: "e1", versionId: "v1", disabled: false }));
  fireEvent.click(screen.getByRole("button", { name: "运行能力" }));
  await waitFor(() => assert.ok(screen.getByRole("option", { name: "用药点评 · 第 3 版" })));
  assert.deepEqual(calls.find((c) => c.name === "skills")!.args[0], { active_published: true, encounter_input: true, record_version_ids: ["v1"] });
  fireEvent.change(screen.getByLabelText("选择病历能力"), { target: { value: "skill_1" } });
  await waitFor(() => assert.equal(pushes.length, 1));
  query = new URLSearchParams(pushes[0].split("?")[1]);
  assert.equal(query.get("record_version_id"), "v1");
  assert.equal(query.get("skill_version_id"), "sv1");
  cleanup(); calls.length = 0;
  render(React.createElement(SkillRunEntryPage, { params: { skillId: "skill_1" } }));
  await waitFor(() => assert.match(document.body.textContent || "", /已选 1 份病历/));
  assert.equal(screen.queryByLabelText("病历版本"), null);
  assert.equal(screen.queryByRole("link", {name:"打开对话入口"}), null);
  assert.deepEqual(calls.find((c) => c.name === "run-config")!.args, ["skill_1", "sv1"]);
  await addSupplement();
  const primary = await submit();
  assert.deepEqual(primary.supplementary_files,[{file_id:"supplement_1",role:"patient_data",association_confirmed:true}]);
  assert.deepEqual((primary.general_input as Record<string, unknown>).record, { encounter_id: "e1", version_id: "v1" });
  assert.equal(typeof (primary.general_input as Record<string, unknown>).record, "object");
  cleanup(); calls.length = 0; query = new URLSearchParams();

  assert.ok(pushes.includes('/skill-runs/run_1'), 'single run navigates to its result');
  for (const status of ['updated', 'failed'] as const) {
    refreshStatus = status;
    render(React.createElement(UnifiedSkillRunPage, { skillId: 'skill_1', versionId: 'sv1', fixedEncounter: {encounter_id:'e1',version_id:'v1'} }));
    await waitFor(() => assert.equal((screen.getByRole('button', {name:'开始运行'}) as HTMLButtonElement).disabled, false));
    fireEvent.change(screen.getByLabelText("关注范围"), {target:{value:"关注用药"}});
    fireEvent.click(screen.getByRole('button', {name:'开始运行'}));
    await waitFor(() => assert.match(document.body.textContent || '', status === 'updated' ? /院内数据有更新/ : /未能刷新院内数据，本次使用/));
    if (status === 'updated') {
      assert.equal(calls.filter(c => c.name === 'create-run').length, 0);
      assert.equal(screen.getByRole('link', {name:'查看新版本准备进度与确认'}).getAttribute('href'), '/patient-records/uploads/new');
    } else {
      await waitFor(() => assert.equal(calls.filter(c => c.name === 'create-run').length, 1));
      assert.deepEqual((calls.find(c => c.name === 'create-run')!.args[0] as any).general_input.record, {encounter_id:'e1',version_id:'v1'});
    }
    cleanup(); calls.length = 0;
  }
  refreshStatus = 'not_needed';

  refreshStatus='not_needed'; query=new URLSearchParams();
  runConfig = { ...base, runtime_mode: "default", input_schema: { fields: [{ key: "focus", label: "关注范围", type: "text" }] } };
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1" }));
  await waitFor(() => assert.ok(screen.getByLabelText("关注范围")));
  assert.equal(screen.queryByTestId("encounter-selector"), null);
  cleanup();

  render(React.createElement(RecordRunResults, { encounterId: "e1" }));
  await waitFor(() => assert.equal(screen.getAllByRole("link", { name: "查看结果" }).length, 2));
  assert.ok(screen.getByText("未完成"));
  assert.match(document.body.textContent || "", /部分结果/);
  assert.ok(screen.getByText("引用的病历版本已作废"));
  assert.equal(screen.getAllByRole("link", { name: "查看结果" }).length, 2);
  cleanup();

  const statuses = { record_evidence_status: "partial", basis_status: "not_found", clinical_review_status: "pending_pharmacist_review" };
  const report = { ...statuses, encounter_ref: { encounter_id: "e1", version_id: "v1" }, facts: [
    { ...statuses, record_evidence_status: "verified", fact_id: "f1", assertion: "头孢噻肟钠2g", raw_fields: { dose: "2g" }, record_refs: [{ source_ref: "r1", page_no: 3, unit_id: "unit-3", excerpt: "头孢噻肟钠2g", scan_origin: true, page_handwriting_signal: true }] },
    { ...statuses, record_evidence_status: "blocked", fact_id: "blocked", assertion: "被阻断的伪造事实", raw_fields: {}, record_refs: [] },
  ], issues: [{ ...statuses, problem: "💊阿司匹林100mg", trigger: "{fact:f1}", reasoning: "请核对", recommendation: "药师审核", fact_ids: ["f1"], basis_refs: [], unreferenced_mentions: [{ field: "problem", text: "阿司匹林", start: 1, end: 5 }, { field: "problem", text: "100mg", start: 5, end: 10 }] }], gaps: [] };
  render(React.createElement(RunResultRenderer, { detail: { run_id: "partial", status: "success", runner_scope: "general", events: [], record_version_status: "voided", analysis_result: { output: "未经投影的正文", output_object: report, patient_record_report: { contract: "patient_record" } } } }));
  assert.ok(screen.getByText("引用的病历版本已作废"));
  assert.ok(screen.getByRole("heading", { name: "已核实原文事实" }));
  assert.ok(screen.getByRole("heading", { name: "发现的问题" }));
  assert.match(document.body.textContent || "", /💊阿司匹林100mg（本段部分内容未核实）/);
  assert.equal(screen.queryByText("被阻断的伪造事实"), null);
  assert.equal(screen.queryByText("未经投影的正文"), null);
  assert.equal(screen.getByRole("link", { name: "原文 · 第 3 页" }).getAttribute("href"), "/patient-records/e1?version=v1&page=3&unit=unit-3");
  assert.match(document.body.textContent || "", /扫描来源/);
  assert.match(document.body.textContent || "", /含手写/);
  cleanup();
  // A running record run has no result yet: neither its empty slots nor the live version label are shown as one.
  render(React.createElement(RunResultRenderer, { detail: { run_id: "running", status: "running", runner_scope: "general", events: [], record_version_status: "active", analysis_result: { output: null, artifacts: [], warnings: [] } } }));
  assert.ok(screen.getByText("运行结果将在完成后显示在这里。"));
  assert.doesNotMatch(document.body.textContent || "", /record version status|active|分析结果|artifacts/);
  cleanup();
  // Source QA uses a virtual chunk as unit_id; only the excerpt's physical span is a page target.
  const ref = report.facts[0].record_refs[0];
  const fragmentReport = { ...report, facts: [{ ...report.facts[0], record_refs: [{ ...ref,
    unit_id: "prqa:virtual", start: 6, end: 10,
    physical_spans: [{ unit_id: "before-excerpt", chunk_start: 0, chunk_end: 5 },
      { unit_id: "actual-table", chunk_start: 5, chunk_end: 12 }] }] }] };
  render(React.createElement(RunResultRenderer, { detail: { run_id: "fragment", status: "success", runner_scope: "general", events: [], analysis_result: { output_object: fragmentReport, patient_record_report: {} } } }));
  assert.equal(screen.getByRole("link", { name: "原文 · 第 3 页" }).getAttribute("href"), "/patient-records/e1?version=v1&page=3&unit=actual-table");
  assert.equal(document.querySelector('a[href*="prqa"]'), null);
  cleanup();
  const ledgerReport = { ...report, ledger_status: "partial", ledger_missing_entries: [
    { entry_id: "missing-m4", name: "缺失合成药", source_role: "order" },
  ], ledger: [
    { entry_id: "m1", name: "已查合成药", source_role: "order", verdict: "no_concern", reason: "已检查适应证、剂量、频次、途径" },
    { entry_id: "m2", name: "问题合成药", source_role: "discharge_medication", verdict: "issue:I1", reason: "待审核" },
    { entry_id: "m3", name: "未查合成药", source_role: "order", verdict: "not_checked", reason: "资料不足" },
  ], facts: [{ ...report.facts[0], model_text_status: "unverified" }],
    issues: [{ ...report.issues[0], issue_id: "I1" }],
    gaps: [{ code: "coverage_incomplete", fact_ids: [], detail: "逐药检查未完整覆盖" }] };
  render(React.createElement(RunResultRenderer, { detail: { run_id: "ledger", status: "success", runner_scope: "general", events: [], analysis_result: { output_object: ledgerReport, patient_record_report: {} } } }));
  assert.ok(screen.getByRole("heading", { name: "逐药检查台账" }));
  for (const name of ["见问题", "没查成"]) assert.ok(screen.getByRole("table", { name }));
  const missing = screen.getByRole("alert");
  assert.match(missing.textContent || "", /缺失合成药/);
  assert.ok(missing.classList.contains("text-red-600"));
  assert.ok(missing.compareDocumentPosition(screen.getByRole("table", { name: "见问题" })) & Node.DOCUMENT_POSITION_FOLLOWING);
  assert.equal(screen.getByRole("link", { name: "见问题 I1" }).getAttribute("href"), "#patient-record-issue-I1");
  assert.ok(document.getElementById("patient-record-issue-I1"));
  assert.match(document.body.textContent || "", /回答中所写的原文未能核实/);
  assert.equal(document.body.textContent?.includes("missing-m4"), false);
  assert.equal(document.querySelector('[title="missing-m4"]')?.textContent, "缺失合成药");
  assert.match(document.body.textContent || "", /逐药检查未完整覆盖/);
  cleanup();
  const scopedReport = { ...report, gaps: [{ code: "coverage_incomplete", fact_ids: [] }],
    reading_notice: "已读取病历原文 63 条。预整理条目 242 条，本次交付 16 条，还有 226 条未交付。",
    material_coverage: { expected_count: 242, delivered_count: 16, pending_count: 226, question_scoped: true } };
  render(React.createElement(RunResultRenderer, { detail: { run_id: "scoped", status: "success", runner_scope: "general", events: [], analysis_result: { output_object: scopedReport, patient_record_report: {} } } }));
  assert.match(document.body.textContent || "", /信息缺口：本次回答提示：部分内容未能完成核查，需人工复核/);
  assert.equal(document.body.textContent?.includes("信息缺口：coverage_incomplete"), false);
  assert.match(document.body.textContent || "", /已读取病历原文 63 条。预整理条目 242 条，本次交付 16 条，还有 226 条未交付。/);
  cleanup();
  const supplementReport = {...report, facts:[{...report.facts[0],source_type:"supplemental_patient_data",record_refs:[{
    source_ref:"sup_1",excerpt:"体重60 kg",general_run_id:"supplement_run",channel:"supplemental_patient_data",document_name:"化验单.csv",location:{sheet:"Sheet1",row:2,cell:"B2"},page_no:null,
  }]}],issues:[],supplement_conflicts:[{field:"weight",record_fact_id:"m1",record_value:"70 kg",supplement_fact_id:"s1",supplement_value:"60 kg"}]};
  render(React.createElement(RunResultRenderer,{detail:{run_id:"supplement_run",status:"success",runner_scope:"general",events:[],analysis_result:{output_object:supplementReport,patient_record_report:{contract:"patient_record"}}}}));
  assert.ok(screen.getByRole("button",{name:"查看补充原文"}));
  assert.match(document.body.textContent || "",/Sheet1 · 第2行 · B2/);
  assert.match(document.body.textContent || "",/信息不一致，需人工核对/);
  assert.equal(document.querySelector('a[href^="/patient-records/"]'),null);
  cleanup();
  render(React.createElement(RunResultRenderer, { detail: { run_id: "ordinary", status: "success", runner_scope: "general", events: [], analysis_result: { output: "普通运行结果" } } }));
  assert.ok(screen.getByText("普通运行结果"));
  assert.equal(screen.queryByText("引用的病历版本已作废"), null);
  assert.equal(screen.queryByTestId("patient-record-report"), null);
  cleanup();
  // EX-012: unavailable prerequisites are visible before selection/start;
  // an alternative keeps the exact selected record instead of dropping it.
  skillAvailable = false;
  render(React.createElement(RecordRunEntry, { encounterId: "e1", versionId: "v1", disabled: false }));
  fireEvent.click(screen.getByRole("button", { name: "运行能力" }));
  await waitFor(() => assert.equal((screen.getByRole("option", { name: /暂不可用/ }) as HTMLOptionElement).disabled, true));
  assert.ok(screen.getByText(/分类信息已暂停整理/));
  cleanup();
  skillAvailable = true;
  const batch = render(React.createElement(BatchRecordLaunch, {resources:[{encounter_id:'e1',version_id:'v1'}]}));
  await waitFor(() => assert.ok(screen.getByRole('option', {name:'用药点评 · 第 3 版'})));
  fireEvent.change(screen.getByLabelText('选择已发布的能力'), {target:{value:'skill_1'}});
  assert.equal((screen.getByRole('button', {name:'批量检查'}) as HTMLButtonElement).disabled, false);
  skillAvailable = false;
  const navigationCount = pushes.length;
  batch.rerender(React.createElement(BatchRecordLaunch, {resources:[{encounter_id:'e2',version_id:'v2'}]}));
  await waitFor(() => assert.ok(screen.getByText(/分类信息已暂停整理/)));
  assert.equal((screen.getByRole('button', {name:'批量检查'}) as HTMLButtonElement).disabled, true);
  assert.equal((screen.getByLabelText('选择已发布的能力') as HTMLSelectElement).value, 'skill_1');
  const unavailable = screen.getByRole('option', {name:'用药点评（暂不可用） · 第 3 版'}) as HTMLOptionElement;
  assert.equal(unavailable.disabled, true);
  fireEvent.click(screen.getByRole('button', {name:'批量检查'}));
  assert.equal(pushes.length, navigationCount);
  cleanup();
  runConfig = {...base, can_run:false,block_message:"分类信息已暂停整理，请改用只读原文的版本。",
    alternative_versions:[{version_id:"original-v2",label:"只读原文版"}]};
  render(React.createElement(UnifiedSkillRunPage, {skillId:"skill_1",fixedEncounter:{encounter_id:"e1",version_id:"v1"}}));
  await waitFor(() => assert.ok(screen.getByRole("link", {name:"改用 其他已发布版本"})));
  assert.equal((screen.getByRole("button", {name:"开始运行"}) as HTMLButtonElement).disabled,true);
  const alternative=new URL(screen.getByRole("link",{name:"改用 其他已发布版本"}).getAttribute("href")!,"http://localhost");
  assert.equal(alternative.searchParams.get("skill_version_id"),"original-v2");
  assert.equal(alternative.searchParams.get("record_version_id"),"v1");
  cleanup();
  // 「用这份材料再跑一次」 from a run on a version that is no longer published: once new runs are accepted, the page
  // asks once more without the old version, runs the version published now with the same record, refills nothing.
  const replaced = { ...base, selected_version_id: null, can_run: false, block_reason: "requested_version_not_runnable",
    block_message: "指定的版本不可运行：请确认它属于该能力且已发布" } as RunConfig;
  const published = { ...base, selected_version_published: true } as RunConfig;
  const movedText = "上次运行用的版本已更新，这次按当前版本运行；上次的填写内容请重新填写。";
  const configCalls = () => calls.filter(c => c.name === "run-config");
  sessionStorage.setItem("run-again-values:old-run", JSON.stringify({ skill_id: "skill_1", version_id: "old-v", values: { focus: "上次填写" } }));
  configFor = versionId => versionId === "old-v" ? replaced : published;
  maintenance = accepting;
  calls.length = 0;
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", runAgain: true, valuesFromRunId: "old-run",
    fixedEncounter: { encounter_id: "e1", version_id: "v1" } }));
  await waitFor(() => assert.ok(screen.getByText(movedText)));
  await waitFor(() => assert.match(document.body.textContent || "", /已选 1 份病历/));
  assert.deepEqual(configCalls().slice(0, 2).map(c => c.args.slice(0, 2)), [["skill_1", "old-v"], ["skill_1"]]);
  assert.ok(configCalls().slice(2).every(c => c.args[1] === "sv1"), "later checks use the selected version");
  assert.equal((screen.getByLabelText("关注范围") as HTMLInputElement).value, "");
  const moved = await submit();
  assert.equal(moved.skill_version_id, "sv1");
  assert.deepEqual((moved.general_input as Record<string, unknown>).record, { encounter_id: "e1", version_id: "v1" });
  cleanup(); calls.length = 0;
  // A block that depends on the chosen record is checked after choosing, as on any run page: still moves on.
  configFor = versionId => versionId === "old-v" ? replaced
    : ({ ...published, can_run: false, block_reason: "PATIENT_RECORD_FACTS_PAUSED", block_message: "分类信息已暂停整理。也可选择已有分类信息的病历。" }) as RunConfig;
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", runAgain: true }));
  await waitFor(() => assert.ok(screen.getByText("上次运行用的版本已更新，这次按当前版本运行。")));
  cleanup(); calls.length = 0;
  // The dedicated entry says the same and loads the version actually selected.
  configFor = versionId => versionId === "old-v" ? replaced : ({ ...published, skill_scope: "case" }) as RunConfig;
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", runAgain: true, valuesFromRunId: "old-run" }));
  await waitFor(() => assert.ok(screen.getByText(movedText)));
  await waitFor(() => assert.ok(configCalls().length >= 3));
  assert.deepEqual(configCalls()[2].args.slice(0, 2), ["skill_1", "sv1"]);
  cleanup(); calls.length = 0;
  // The same link on a version that is still runnable is unchanged; no notice, no extra reads.
  configFor = versionId => ({ ...published, selected_version_id: String(versionId) }) as RunConfig;
  render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "sv1", runAgain: true, fixedEncounter: { encounter_id: "e1", version_id: "v1" } }));
  await waitFor(() => assert.match(document.body.textContent || "", /已选 1 份病历/));
  assert.equal(screen.queryByText(/上次运行用的版本已更新/), null);
  assert.equal(configCalls()[0].args[1], "sv1");
  cleanup(); calls.length = 0;
  // No move: what the second read offers is not a published, usable version, or it cannot be read.
  for (const [name, second] of [
    ["nothing published", { ...replaced, block_reason: "no_published_version" }],
    ["unpublished form version", { ...base, selected_version_published: false }],
    ["install required", { ...published, can_run: false, block_reason: "install_required" }],
    ["archived", { ...published, can_run: false, block_reason: "archived" }],
    ["material unavailable", { ...published, can_run: false, block_reason: "workspace_material_unavailable" }],
    ["no bound files", { ...published, can_run: false, block_reason: "no_bound_files" }],
    ["workflow disabled", { ...published, can_run: false, block_reason: "workflow_v2_disabled" }],
    ["table batch unavailable", { ...published, can_run: false, block_reason: "table_batch_unavailable" }],
    ["unknown block", { ...published, can_run: false, block_reason: null }],
    ["refused", new Error("没有权限")],
  ] as const) {
    configFor = versionId => versionId === "old-v" ? replaced : second as RunConfig | Error;
    render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", runAgain: true }));
    await waitFor(() => assert.ok(screen.getByText("所选版本不可用，请重新选择")), name);
    assert.equal(configCalls().length, 2, name);
    assert.equal(screen.queryByText(/上次运行用的版本已更新/), null);
    cleanup(); calls.length = 0;
  }
  // No move while new runs are refused or when that cannot be checked: the current version is not even read.
  for (const [name, state] of [["maintenance", { ...accepting, create_accept: false }], ["unreachable", new Error("网络异常")], ["unknown", null]] as const) {
    maintenance = state;
    configFor = versionId => versionId === "old-v" ? replaced : published;
    render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", runAgain: true }));
    await waitFor(() => assert.ok(screen.getByText("所选版本不可用，请重新选择")), name);
    assert.equal(configCalls().length, 1, name);
    assert.equal(screen.queryByText(/上次运行用的版本已更新/), null);
    cleanup(); calls.length = 0;
  }
  maintenance = accepting;
  // Other refusals of the old version, and links that are not 「再跑一次」, never move to another version.
  for (const [props, answer] of [
    [{ runAgain: true }, { ...replaced, block_reason: "archived" }],
    [{ runAgain: true }, { ...replaced, block_reason: "install_required" }],
    [{}, replaced],
  ] as const) {
    configFor = versionId => versionId === "old-v" ? answer as RunConfig : published;
    render(React.createElement(UnifiedSkillRunPage, { skillId: "skill_1", versionId: "old-v", ...props }));
    await waitFor(() => assert.ok(screen.getByText("所选版本不可用，请重新选择")));
    assert.equal(configCalls().length, 1);
    assert.equal(calls.filter(c => c.name === "maintenance").length, 0);
    cleanup(); calls.length = 0;
  }
  maintenance = null;
  configFor = null;
  console.log("S4 DOM: primary pin, secondary selector, identical object request, failed/partial list, structured report and ordinary run passed");
}
void run().catch((error) => { console.error(error); process.exitCode = 1; });
