import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skills/s", pretendToBeVisual: true });
for (const key of ["window", "document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "FocusEvent", "localStorage"] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window), requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window), cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window) });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
dom.window.HTMLElement.prototype.scrollIntoView = () => {};
dom.window.HTMLElement.prototype.hasPointerCapture = () => false;
dom.window.HTMLElement.prototype.setPointerCapture = () => {};
dom.window.HTMLElement.prototype.releasePointerCapture = () => {};
dom.window.HTMLElement.prototype.focus = () => {};
globalThis.fetch = async () => { throw new Error("Unexpected live fetch"); };
function mock(path: string, exports: unknown) {
  const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
let params = new URLSearchParams();
let role = "admin";
let enabled = true;
let detail: any;
let versions: any[];
let calls: any[] = [];
let resourceDelay: ((id: string) => Promise<any>) | null = null;
let runDelay: ((query: any) => Promise<any>) | null = null;
let noFiles = false;
let fileMetadata = false;
let trialFailure = false;
let trialArchived = false;
let trialView: any = null;
let previewDelay: (() => Promise<any>) | null = null;
let trialVersion = "v1";
let readiness: any;
let workspaceReadiness: any;
let recent: any[];
let failure: Error | null = null;
let redirects: string[] = [];
let editorOverride: any = null;
let importGate: any;
let batchRetryFailure = false;
let usageUnavailable = false;
let usageRecord = false;
let usageOverride: ((id: string) => object) | undefined;
let batchStatus: 'ready' | 'unavailable' | 'error' = 'unavailable';
const router = { replace: (href: string) => redirects.push(href) };
mock("next/link", { __esModule: true, default: React.forwardRef(({ href, children, ...rest }: any, ref: any) => <a href={href} ref={ref} {...rest}>{children}</a>) });
mock("next/navigation", { useParams: () => ({ skillId: "s" }), useSearchParams: () => params, useRouter: () => router });
const auth = () => ({ user: { role, user_id: role === "admin" ? "admin" : "owner", access_profile: "standard" }, loading: false });
mock("@/lib/auth-context", { useAuth: auth, useOptionalAuth: auth });
mock("@/components/layout/header", { Header: ({ breadcrumbs }: any) => <header>{breadcrumbs.map((b: any) => b.href ? <a key={b.label} href={b.href}>{b.label}</a> : <span key={b.label}>{b.label}</span>)}</header> });
mock("@/components/skill-run/RunResultRenderer", { RunResultRenderer: ({ detail, sourceOwner }: any) => <div data-source={sourceOwner.runId} data-error-stage={detail.error_stage}>{detail.analysis_result.output}{detail.result_view && <p>统一作者结果：{detail.result_view.fields[0].value}</p>}<span>{detail.error}</span></div> });
const original = require("@/lib/api");
const resource = (id: string) => ({ skill_id: "s", version: { skill_version_id: id }, groups: [{ kind: "package_file", items: noFiles ? [] : [
  { resource_id: id + "-md", path: "SKILL.md", size_bytes: 20, content: role === "admin" ? "原文-" + id : null },
  { resource_id: id + "-bin", path: "assets/example.docx", size_bytes: 80, content: null,
    ...(fileMetadata ? { sha256: (id === "v1" ? "a" : "b").repeat(64), source_kind: "library_file", source_file_id: "archived-source" } : {}) },
] }] });
const runs = (query: any) => ({ items: [{
  run_id: "r-" + query.page,
  display_title: "正式-" + query.page,
  status: query.page === 1 ? "success" : "failed",
  created_at: "2026-10-09",
  capability_version_number: query.page === 1 ? 1 : 2,
  capability_version_created_at: "2026-10-09",
  case_name: "运行",
}], total: 11, page: query.page, page_size: 10 });
mock("@/lib/api", { ...original,
  getSkillRunConfigV2: async (_skill: string, id: string) => {
    calls.push(['usage', id]);
    if (usageUnavailable) throw Error('network');
    if (usageOverride) return usageOverride(id);
    return {selected_version_id: id, can_run: true, description: '使用说明示例',
      input_schema: {fields: [usageRecord ? {key: 'record', type: 'encounter', label: '病历', required: true}
        : {key: 'input', label: '检查材料', required: true}]}};
  },
  getBatchCheckReadiness: async (s: string, v: string) => {
    calls.push(['batch-status', s, v]);
    if (batchStatus === 'error') throw Error('network');
    return {ready: batchStatus === 'ready'};
  },
  listPendingEncounterTrials: async () => ({ items: [{ skill_id: "s", version_id: "v2", run_id: "preview",
    skill_name: "合成能力", version_label: "合成版本", readiness_state: "needs_check" }] }),
  getEncounterTrialReadiness: async (...args: any[]) => {
    calls.push(["readiness", ...args]);
    if (readiness instanceof Error) throw readiness;
    return readiness;
  },
  getWorkspaceReviewReadiness: async () => workspaceReadiness,
  approveEncounterTrial: async (...args: any[]) => { calls.push(["approve", ...args]); readiness = { ...readiness, approved: true }; },
  createRecordBatchDraft: async (...args: any[]) => { calls.push(['batch-retry', ...args]); return batchRetryFailure
    ? {record_batch_entry:null,record_batch_message:'批量草稿暂未生成：生成服务暂时不可用，可在能力详情点「生成批量草稿」重试'}
    : {record_batch_entry:{skill_id:'batch',version_id:'bv1',editor_url:'/skill-studio/flow/batch?version_id=bv1'}}; },
  getDecisionRules: async (_s: string, v: string) => { calls.push(['decision',v]); return {decision: {...require('../../../../backend/tests/fixtures/decision_rules/b_record_quality.json'),title:'评分规则-'+v}}; },
  getFeatureFlagsResult: async () => ({ flags: { skill_studio: enabled } }),
  getSkillDetail: async () => { if (failure) throw failure; return detail; },
  getCapabilityEditor: async (_s: string, v: string) => editorOverride || {
    editor_kind: detail.skill_category === 'workflow' ? 'workflow_v2' : 'form',
    editor_url: detail.skill_category === 'workflow' ? `/skill-studio/flow/s?version_id=${v}` : `/skill-studio/create?skill_id=s&version_id=${v}`,
    blocked_reason: null,
  },
  getDecisionPublishGate: async (skillId: string, versionId: string) => {
    calls.push(["import-gate", skillId, versionId]); return importGate;
  },
  requestSavedVersionPreviewStream: async (skillId: string, versionId: string, payload: object) => {
    calls.push(["start-import-preview", skillId, versionId, payload]);
    return new Response("", { headers: { "X-Run-Id": "preview" } });
  },
  publishSkillVersion: async (skillId: string, versionId: string, _note?: string, runId?: string, digest?: string) => {
    if (runId) {
      calls.push(["publish-workspace", skillId, versionId, runId, digest]);
      throw new Error("fixture response");
    }
    calls.push(["publish-import", skillId, versionId]);
    versions = versions.map(v => ({ ...v, is_published: v.skill_version_id === versionId }));
    return { status: "published" };
  },
  listSkillVersions: async () => versions,
  getSkillResources: async (_s: string, id: string) => { calls.push(["resources", id]); return resourceDelay ? resourceDelay(id) : resource(id); },
  listSkillRuns: async (q: any) => { calls.push(["runs", q]); return runDelay ? runDelay(q) : runs(q); },
  listWorkflowV2TestRuns: async (s: string, v: string) => { calls.push(['workflow-trials',s,v]); return { skill_id:s, version_id:v, items: [{ run_id:'preview',skill_id:s,skill_version_id:v,status:'failed',test_scope:'full_workflow',started_at:'fixture' }], total:1 }; },
  downloadSkillVersionBundle: async (...args: any[]) => { calls.push(["download", ...args]); },
  diffSkillVersionSnapshots: async (...args: any[]) => { calls.push(["compare", ...args]); return { added_files: ["README.md"], removed_files: [], changed_files: [] }; },
  listSavedVersionPreviews: async (_skillId: string, versionId: string, _page: number, _signal: AbortSignal, archived = false) => {
    const visible = versionId === trialVersion && archived === trialArchived;
    return { items: visible ? [{run_id:"preview",status:"failed",created_at:"2026-11-22",
      can_archive: role === "admin", archived_at: trialArchived ? "2026-11-23" : null}] : [], total: visible ? 1 : 0, page_size:20 };
  },
  setSkillRunArchived: async (id: string, archive: boolean) => {
    calls.push(["archive", id, archive]);
    trialArchived = archive;
    return {run_id: id, archived_at: archive ? "2026-11-23" : null};
  },
  getSavedVersionPreview: async (id: string) => { calls.push(["preview", id]); if (previewDelay) return previewDelay(); if (trialFailure) throw new Error("403"); return { result_view: trialView, result_view_source: trialView ? "author" : null, run_id: "preview", skill_id: "s", skill_version_id: trialVersion, status: "failed", error_text: "缺少输入", run_purpose: "studio_eval", output: "试跑原结果", artifacts: [], warnings: [] }; },
  rollbackSkillVersion: async (...args: any[]) => { calls.push(['rollback', ...args]); if (failure) throw failure; versions = versions.map(v => ({...v,is_published:v.skill_version_id===args[1]})); },
  updateDefaultAgentAutoSelect: async (...args: any[]) => { calls.push(['auto',...args]); versions = versions.map(v=>v.skill_version_id===args[1]?{...v,default_agent_auto_select_enabled:args[2]}:v); },
  listSkills: async () => [detail],
  listCapabilityLibrary: async () => ({ items: recent }),
});
const archiveControls = require("@/components/skill-run/RunArchiveControls");
mock("@/components/skill-run/RunArchiveControls", {
  ...archiveControls,
  RunArchiveFilter: ({ archived, onChange }: { archived: boolean; onChange: (value: boolean) => void }) => (
    <select aria-label="归档状态" value={archived ? "archived" : "current"}
      onChange={event => onChange(event.target.value === "archived")}>
      <option value="current">当前记录</option>
      <option value="archived">已归档</option>
    </select>
  ),
});
const { render, screen, fireEvent, cleanup, waitFor, act, within } = require("@testing-library/react");
const { SkillDetailPage } = require("./SkillDetailPage");
const EditEntry = require("@/app/skills/[skillId]/edit/page").default;
const { PendingEncounterTrials } = require("./PendingEncounterTrials");
const TrialPage = require("@/app/skills/[skillId]/trials/[runId]/page").default;
const Studio = require("@/app/(admin)/skill-studio/page").default;
function reset() {
  readiness = { trial_valid: true, approved: true, can_approve: false };
  workspaceReadiness = undefined;
  recent = [];
  usageUnavailable = false;
  usageRecord = false;
  usageOverride = undefined;
  batchRetryFailure = false;
  batchStatus = 'unavailable';
  editorOverride = null;
  importGate = { ready: true, items: [] };
  params = new URLSearchParams(); role = "admin"; enabled = true; calls = []; redirects = []; resourceDelay = null; runDelay = null; noFiles = false; fileMetadata = false; trialFailure = false; trialArchived = false; trialView = null; previewDelay = null; trialVersion = "v1"; failure = null;
  detail = { skill_id: "s", skill_name: "能力名称", skill_category: "prompt", owner_user_id: "owner", domain_engine: "general", execution_profile: "general_flexible", runnable_version_id: "v1" };
  versions = ["v1", "v2"].map(id => ({ skill_version_id: id, skill_id: "s", version_label: "internal-" + id, published_version_number: Number(id.slice(1)), is_published: id === "v1", snapshot_digest: id, created_at: "2026-10-09", authoring_meta: { form_source: { form_draft_id: "draft" } } }));
  window.history.replaceState({}, "", "/skills/s");
}
afterEach(async () => { await act(async () => cleanup()); });
async function mount() {
  // Flush the mocked loading promises before assertions. Polling for a node
  // before act completes couples startup to the runner's wall-clock load.
  await act(async () => { render(<SkillDetailPage />); });
  assert.ok(screen.getByRole("heading", { name: "能力名称" }));
}
async function tab(label: string) { fireEvent.mouseDown(screen.getByRole("tab", { name: label }), { button: 0, ctrlKey: false }); await act(async () => {}); }

function importedDraft() {
  params.set("version_id", "v2");
  versions[1] = { ...versions[1], snapshot_digest: null, published_version_number: null, authoring_meta: null };
  editorOverride = { editor_kind: "none", editor_url: null, blocked_reason: "imported_read_only", trial_import_version_id: "v2" };
}

test("管理员读取原交审清单，保留作者原因、逐句依据及第三跑变动", async () => {
  reset();
  params.set("version_id", "v2");
  versions[1] = { ...versions[1], snapshot_digest: null, published_version_number: null,
    authoring_meta: { form_source: { form_draft_id: "draft", workspace_root_id: "root" } } };
  const once = {value: "按一次收费", basis: [{key: "once", quote: "每项计费一次。"}]};
  const twice = {value: "按两次收费", basis: [{key: "twice", quote: "每项计费两次。"}]};
  const column = (run_id: string, version_number: number, trial_number: number, result: unknown) =>
    ({run_id, version_number, trial_number, result});
  const different = {key: "fee", label: "收费频次", result_changed: true, source_changed: true, review_reasons: ["changed"],
    feedback: [], before: column("old", 1, 1, once), runs: [column("current", 2, 1, once), column("preview", 2, 2, once)],
    other_runs: [column("third", 2, 3, twice)]};
  const old = {value: "改前", basis: [], claims: [{text: "旧版原句。", basis: [{key: "old", quote: "原有整句依据。", page: 1}]}]};
  const next = {value: "改后", basis: [], claims: [{text: "新版原句。", basis: [{key: "new", quote: "只剩标题。", page: 1}]}]};
  const manual = {key: "sentence", label: "资料范围", result_changed: true, source_changed: true, choice: "unfixed", review_reasons: ["execution", "unfixed"],
    feedback: [{mark_id: "m", text: "原文要照录。", route: "execution", run_id: "old", version_number: 1, trial_number: 1}],
    before: column("old", 1, 1, old), runs: [column("preview", 2, 2, next)], other_runs: []};
  const reference = "补充的参考资料是否被逐章看到和引用，系统暂时还核对不了";
  workspaceReadiness = {ready: true, run_id: "preview", review_digest: "review-digest", message: "已提交试跑。", limits: [reference], review_items: [manual, different]};
  await mount();
  await tab("版本");
  assert.ok(screen.getByText(reference));
  assert.equal(screen.queryByText(/表格的试跑方式/), null);
  const list = within(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  const authors = within(list.getByRole("region", {name: "作者要核对或先不定"}));
  for (const text of ["作者看过：没改好", "原文要照录。", "旧版原句。", "原有整句依据。", "新版原句。", "只剩标题。"]) {
    assert.ok(authors.getByText(text));
  }
  assert.ok(authors.getByText(/要求已写清，这次没做到/));
  const other = list.getByText("其他有变化的项目（1 项）").closest("details")!;
  assert.equal(other.open, false);
  other.open = true;
  const fees = within(other);
  assert.equal(fees.getAllByText("按一次收费").length, 3);
  assert.equal(fees.getAllByText("每项计费一次。").length, 3);
  assert.ok(fees.getByText("其他有变化的复跑（1 次）"));
  assert.ok(fees.getByText("第 3 次试跑"));
  assert.ok(fees.getByText("按两次收费"));
  assert.ok(fees.getByText("每项计费两次。"));
  assert.equal(list.queryByRole("button"), null);
  fireEvent.click(screen.getByRole("button", {name: "确认并发布本版"}));
  await screen.findByText("提交的试跑已变化或发布未完成，请刷新后核对。");
  assert.deepEqual(calls.find(call => call[0] === "publish-workspace"), ["publish-workspace", "s", "v2", "preview", "review-digest"]);
});

test("管理员清单显示首跑名单逐项评价缺口，不再写没有要核对的项目", async () => {
  reset();
  params.set("version_id", "v2");
  versions[1] = { ...versions[1], snapshot_digest: null, published_version_number: null,
    authoring_meta: { form_source: { form_draft_id: "draft", workspace_root_id: "root" } } };
  const result = {value: "地塞米松：合理。", basis: []};
  const gap = {key: "part:eval", label: "重点药品逐一评价", result_changed: false, source_changed: false,
    row_source_changed: false, row_sources_unbound: false, pairing_changed: false, review_reasons: ["name_list"],
    feedback: [], choice: null, evidence_digest: "e", before: {run_id: "preview", version_number: 2, trial_number: 1, result},
    runs: [], other_runs: [],
    name_list_gaps: [{trial_number: 1, section_title: "重点药品逐一评价", uncovered: ["地塞米松", "氯化钾"], undelivered: ["维生素C"]}]};
  workspaceReadiness = {ready: true, run_id: "preview", review_digest: "review-digest", message: "已提交试跑。", limits: [], review_items: [gap]};
  await mount();
  await tab("版本");
  const list = within(screen.getByRole("region", {name: "交给管理员时要看的地方"}));
  const gaps = within(list.getByRole("region", {name: "名单逐项评价要核对"}));
  assert.ok(gaps.getByText("第 1 次试跑：名单里的地塞米松、氯化钾在病历中查到了，但「重点药品逐一评价」里未能按编号确认逐项评价，请人工核对这一节是否写到。"));
  assert.ok(gaps.getByText("第 1 次试跑：名单里的维生素C在病历中查到了，但相关原文没有送到「重点药品逐一评价」的写作材料里，请人工核对。"));
  assert.ok(gaps.getByText("名单有项目要核对"));
  assert.ok(gaps.getByText("这次试跑"));
  assert.equal(list.queryByText("没有需要管理员额外核对的项目。"), null);
  assert.equal(list.queryByText(/其他有变化的项目/), null);
});

test("管理员打开旧凭证，能查看已提交试跑并看到重新提交提示", async () => {
  reset();
  params.set("version_id", "v2");
  versions[1] = { ...versions[1], snapshot_digest: null, published_version_number: null,
    authoring_meta: { form_source: { form_draft_id: "draft", workspace_root_id: "root" } } };
  const notice = "这次交审使用旧清单，请作者重新提交。";
  workspaceReadiness = {ready: false, run_id: "preview", message: notice, legacy_notice: notice, review_items: []};
  await mount();
  await tab("版本");
  assert.ok(screen.getByText(notice));
  assert.ok(screen.getByRole("link", {name: "查看提交的试跑"}));
  assert.equal(screen.queryByRole("region", {name: "交给管理员时要看的地方"}), null);
  assert.equal(screen.queryByRole("button", {name: "确认并发布本版"}), null);
});

test("an imported draft shows the exact-version trial and explains the unmet publish gate", async () => {
  reset();
  importedDraft();
  trialVersion = "v2";
  previewDelay = async () => ({ run_id: "preview", skill_id: "s", skill_version_id: "v2", run_purpose: "studio_eval",
    status: "success", output: "合成结果", artifacts: [] });
  importGate = { ready: false, items: [{ code: "review", passed: false, message: "还需要管理员核对试跑结果" }] };
  await mount();
  assert.ok(screen.getByRole("heading", { name: "试跑并发布" }));
  assert.ok(screen.getByText("还需要管理员核对试跑结果"));
  assert.ok(screen.getByRole("link", { name: "查看试跑结果" }));
  assert.equal((screen.getByRole("button", { name: "发布", exact: true }) as HTMLButtonElement).disabled, true);
  assert.ok(calls.some(call => call.join(":") === "import-gate:s:v2"));
  assert.equal(screen.queryByRole("link", { name: "继续编辑" }), null);
});

test("an imported draft can trial its materials and publish after the gate passes", async () => {
  reset();
  importedDraft();
  previewDelay = async () => ({ run_id: "preview", skill_id: "s", skill_version_id: "v2", run_purpose: "studio_eval",
    status: "success", output: "合成结果", artifacts: [] });
  await mount();
  assert.ok(screen.getByText("请使用当前版本完成一次试跑后再发布。"));
  fireEvent.change(screen.getByLabelText("输入内容"), { target: { value: "合成材料" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "开始试跑" })); });
  assert.deepEqual(calls.find(call => call[0] === "start-import-preview")?.slice(1, 3), ["s", "v2"]);
  assert.match(screen.getByRole("link", { name: "查看试跑结果" }).getAttribute("href") || "", /\/skills\/s\/trials\/preview\?version_id=v2/);
  const publish = screen.getByRole("button", { name: "发布", exact: true }) as HTMLButtonElement;
  assert.equal(publish.disabled, false);
  await act(async () => { fireEvent.click(publish); });
  assert.deepEqual(calls.find(call => call[0] === "publish-import"), ["publish-import", "s", "v2"]);
  assert.ok(screen.getByText("这一版已发布"));
  assert.equal(screen.queryByRole("heading", { name: "试跑并发布" }), null);
});

test("the trial section stays hidden for a released version and a managed delivery", async () => {
  reset();
  importedDraft();
  params.set("version_id", "v1");
  await mount();
  assert.equal(screen.queryByRole("heading", { name: "试跑并发布" }), null);
  cleanup();
  reset();
  importedDraft();
  editorOverride = { editor_kind: "none", editor_url: null, blocked_reason: "content_release_managed" };
  await mount();
  assert.equal(screen.queryByRole("heading", { name: "试跑并发布" }), null);
});

test("an imported workflow trials the draft's declared input while the released workflow stays read-only", async () => {
  reset();
  importedDraft();
  detail.skill_category = "workflow";
  versions[1].compiled_dsl = { format: "general_workflow_v2" };
  versions[1].input_schema = { fields: [
    { key: "question", label: "试跑问题", type: "text", required: true },
    { key: "detailed", label: "展开说明", type: "boolean", required: true },
  ] };
  editorOverride = { editor_kind: "workflow_v2", editor_url: "/skill-studio/flow/s?version_id=v2",
    blocked_reason: null, trial_import_version_id: "v2" };
  await mount();
  fireEvent.change(screen.getByLabelText(/试跑问题/), { target: { value: "合成输入" } });
  await act(async () => { fireEvent.click(screen.getByRole("button", { name: "开始试跑" })); });
  const trial = calls.find(call => call[0] === "start-import-preview");
  assert.deepEqual(trial?.slice(1, 3), ["s", "v2"]);
  assert.deepEqual((trial?.[3] as { inputs?: object })?.inputs, { question: "合成输入", detailed: "false" });
  cleanup();

  params.set("version_id", "v1");
  editorOverride = { editor_kind: "workflow_v2", editor_url: "/skill-studio/flow/s?version_id=v1", blocked_reason: null };
  await mount();
  assert.ok(screen.getByRole("link", { name: "查看流程步骤" }));
  assert.equal(screen.queryByRole("heading", { name: "试跑并发布" }), null);
});

test("an unavailable previous trial allows a new trial", async () => {
  reset();
  importedDraft();
  trialVersion = "v2";
  previewDelay = async () => { throw new original.ApiRequestError(404, "Preview run not found"); };
  await mount();
  assert.ok(screen.getByText("这次试跑已无法查看，请重新试跑。"));
  fireEvent.change(screen.getByLabelText("输入内容"), { target: { value: "合成材料" } });
  assert.equal((screen.getByRole("button", { name: "开始试跑" }) as HTMLButtonElement).disabled, false);
});

test("a legacy edit bookmark for an imported draft opens the exact trial section", async () => {
  reset();
  importedDraft();
  await act(async () => { render(<EditEntry />); });
  assert.deepEqual(redirects, ["/skills/s?version_id=v2&returnTo=%2Fskills#imported-trial"]);
});

function select(id: string) { fireEvent.change(screen.getByLabelText("查看的版本"), { target: { value: id } }); }
async function expandTrialHistory() {
  const disclosure = screen.getByText("发布前试跑", { selector: "summary" }).closest("details")!;
  await act(async () => { disclosure.open = true; fireEvent(disclosure, new Event("toggle")); });
}
async function openTrialReport(href: string) {
  const url = new URL(href, "http://localhost");
  cleanup();
  params = url.searchParams;
  await act(async () => { render(<TrialPage params={{ skillId: "s", runId: decodeURIComponent(url.pathname.split("/").at(-1)!) }} />); });
}

test("usage opens by default and authorized file tree still previews exact text", async () => {
  reset(); await mount();
  assert.equal(screen.getByRole("tab", {name: "使用说明"}).getAttribute("data-state"), "active");
  for (const name of ["技能内容", "版本", "运行记录"]) assert.ok(screen.getByRole("tab", { name }));
  assert.equal(calls.some(call => call[0] === "resources"), false);
  await tab("技能内容");
  assert.ok(screen.getByText("example.docx")); assert.ok(screen.getByText("仅文件信息"));
  fireEvent.click(screen.getByRole("button", { name: "查看" })); await waitFor(() => assert.ok(screen.queryByText("原文-v1")));
});

test("file digest is lazy and admin-only, with no source-file preview for a binary", async () => {
  reset(); fileMetadata = true; await mount(); await tab("技能内容");
  assert.ok(screen.getByText("已从上传资料复制到能力目录"));
  assert.equal(screen.queryByText(/SHA-256/), null);
  const details = screen.getByText("技术详情").closest("details")!;
  await act(async () => { details.open = true; fireEvent(details, new Event("toggle")); });
  assert.ok(screen.getByText(/SHA-256.*aaaa/));
  assert.equal(screen.getAllByRole("button", { name: "查看" }).length, 1);
  assert.equal(screen.queryByText("archived-source"), null);
  cleanup(); reset(); fileMetadata = true; role = "member"; await mount(); await tab("技能内容");
  assert.equal(screen.queryByText("技术详情"), null);
  assert.equal(screen.queryByText(/SHA-256/), null);
});

test("version selectors share server numbering and the Shanghai creation date", async () => {
  reset();
  versions[0].created_at = "2026-10-09T18:20:00Z";
  versions[0].published_at = "2026-10-13T01:20:00Z";
  params.set("version_id", "v1");
  await mount(); await tab("版本");
  const current = screen.getByLabelText("查看的版本") as HTMLSelectElement;
  assert.match(current.options[0].textContent || "", /第 1 版（2026\/10\/10）/);
  assert.doesNotMatch(current.textContent || "", /internal-|2026\/10\/13/);
  fireEvent.change(screen.getByLabelText("对比版本"), { target: { value: "v2" } });
  fireEvent.click(screen.getByRole("button", { name: "对比选定版本" }));
  await waitFor(() => assert.deepEqual(calls.find(call => call[0] === "compare"), ["compare", "s", "v2", "v1"]));
});

test("legacy unnumbered versions omit internal labels and preserve exact selection", async () => {
  reset();
  versions.push({ ...versions[1], skill_version_id: "private-v3" });
  versions.forEach(item => { delete item.published_version_number; item.version_label = "authoring-revise"; });
  await mount(); await tab("版本");
  for (const label of ["查看的版本", "对比版本"]) {
    const selector = screen.getByLabelText(label) as HTMLSelectElement;
    assert.doesNotMatch(selector.textContent || "", /authoring-revise|private-v3/);
    assert.ok(Array.from(selector.options).some(option => option.value === "private-v3"));
  }
});

test("member run history uses the run publication date without a visible historical version and marks unknown dates", async () => {
  reset();
  role = "member";
  detail.owner_user_id = "another-author";
  versions = [versions[0]];
  runDelay = async query => {
    const result = runs(query);
    const row = result.items[0];
    return { ...result, items: [
      { ...row, run_id: "historical", display_title: "历史运行", capability_version_id: "inaccessible-version",
        capability_version_number: null, capability_version_created_at: "2026-10-09",
        capability_version_published_at: "2026-11-05T17:00:00Z" },
      { ...row, run_id: "unknown", display_title: "未知版本运行", capability_version_id: null,
        capability_version_number: null, capability_version_created_at: null },
    ] };
  };
  await mount(); await tab("运行记录");
  const historical = (await screen.findByRole("cell", { name: "历史运行" })).closest("tr")!;
  assert.ok(within(historical).getByRole("cell", { name: "2026/11/06" }));
  const unknown = screen.getByRole("cell", { name: "未知版本运行" }).closest("tr")!;
  assert.ok(within(unknown).getByRole("cell", { name: "—" }));
});

test("unnumbered historical version and current release use readable labels when dates are missing", async () => {
  reset();
  versions = versions.map(version => ({ ...version, published_version_number: null, published_at: null,
    output_schema: { decision_rules: { schema_version: "decision/v1" } } }));
  const previousConfirm = window.confirm;
  let question = "";
  window.confirm = (text?: string) => { question = text || ""; return false; };
  try {
    await mount(); await tab("版本"); await act(async () => select("v2"));
    fireEvent.click(screen.getByRole("button", { name: "回滚到此版本" }));
    assert.equal(question, "确定回滚到该历史版本并恢复该版依据资料？");
    assert.ok(!calls.some(call => call[0] === "rollback"));
    await tab("评分规则");
    assert.ok(screen.getByText("正在查看历史版本，当前发布：已发布版本"));
  } finally {
    window.confirm = previousConfirm;
  }
});

test("maintenance selection leaves the exact run target and production page unchanged", async () => {
  reset(); await mount();
  const run = screen.getByRole("link", {name: "开始使用"});
  await tab("运行记录");
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByText("正式-2");
  await tab("版本"); await act(async () => select("v2"));
  assert.equal(screen.getByRole("link", {name: "开始使用"}), run);
  assert.match(run.getAttribute("href") || "", /skill_version_id=v1$/);
  await tab("运行记录"); await screen.findByText("正式-2");
  assert.deepEqual(calls.filter(c => c[0] === "usage"), [["usage", "v1"]]);
  assert.deepEqual(calls.filter(c => c[0] === "runs").map(c => c[1].page), [1, 2, 2]);
  assert.equal(calls.some(c => c[0] === "runs" && "skill_version_id" in c[1]), false);
});

test("exact selected version is downloaded; unpublished directory has no false download", async () => {
  reset(); await mount(); await tab("版本"); select("v2"); await act(async () => {}); fireEvent.click(screen.getByRole("button", { name: "下载技能内容" }));
  await waitFor(() => assert.deepEqual(calls.find(c => c[0] === "download"), ["download", "s", "v2"])); cleanup();
  reset(); versions[0].snapshot_digest = null; versions[0].is_published = false; params.set("version_id", "v1"); await mount(); await tab("版本");
  assert.equal(screen.queryByRole("button", { name: "下载技能内容" }), null);
});
test("作者本人和管理员都能下载技能内容，其他成员看不到", async () => {
  for (const [who, owner, visible] of [["member", "owner", true], ["admin", "owner", true], ["member", "unrelated", false]] as const) {
    cleanup(); reset(); role = who; detail.owner_user_id = owner; await mount();
    if (visible) { await tab("版本"); assert.ok(screen.getByRole("button", { name: "下载技能内容" }), `${who} ${owner}`); }
    else assert.equal(screen.queryByRole("button", { name: "下载技能内容" }), null);
  }
});
test("professional edit is exact-version and route/role/flag aware", async () => {
  reset(); editorOverride = { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=s&version_id=v1' };
  await mount(); assert.match(screen.getByRole("link", { name: "继续编辑" }).getAttribute("href"), /^\/skill-studio\/create\?skill_id=s&version_id=v1&returnTo=/);
  assert.equal(screen.getByRole('link', { name: '继续编辑' }).title, '创建能力表单');
  cleanup(); reset(); role = 'member'; await mount();
  assert.match(screen.getByRole('link', { name: '继续编辑' }).getAttribute('href'), /^\/skill-studio\/create\?skill_id=s&version_id=v1&returnTo=/);
  cleanup(); reset(); role = "member"; detail.skill_category = "workflow"; await mount(); assert.ok(screen.getByRole("link", { name: "查看流程步骤" }), "an old flow opens its read-only steps");
  for (const [nextRole, flag] of [["viewer", true], ["admin", false]] as const) {
    cleanup(); reset(); role = nextRole; enabled = flag; await mount(); assert.equal(screen.queryByRole("link", { name: "继续编辑" }), null);
  }
});

test("non-form capabilities explain why online editing is unavailable", async () => {
  reset(); editorOverride = { editor_kind: 'none', editor_url: null, blocked_reason: 'non_form_authoring_unsupported' };
  await mount();
  assert.equal(screen.queryByRole('link', { name: '继续编辑' }), null);
  await tab('版本'); assert.ok(screen.getByText('这个能力不是用创建页做的，暂不支持在线编辑'));
});

test('readonly resource tree nests paths, keeps preview and folds empty groups', async () => {
  reset();
  resourceDelay = async id => ({ ...resource(id), groups: [
    { kind: 'package_file', items: [
      ...resource(id).groups[0].items,
      { resource_id: 'nested', path: 'references/nested/guide.md', size_bytes: 8, content: '参考正文' },
      { resource_id: 'script', path: 'scripts/check.py', content: 'print(1)' },
    ] },
    { kind: 'kb_document', items: [
      { resource_id: 'doc', title: '已绑定文档', index_status: 'success', file_id: 'f', actions: { read: { state: 'ready' }, preview: { state: 'ready' }, bind: { state: 'disabled', reason_code: 'permission_denied' } } },
      { resource_id: 'denied-1', title: '不应出现的标题', file_id: 'secret-file', actions: { read: { state: 'disabled', reason_code: 'permission_denied' } } },
    ] },
    { kind: 'sample_file', items: [] }, { kind: 'data_table', items: [] }, { kind: 'rule_asset', items: [] },
  ] });
  await mount(); await tab('技能内容');
  assert.equal(screen.queryByRole('tab', { name: '目录文件' }), null);
  assert.equal(screen.queryByRole('tab', { name: '随附资料' }), null);
  const tree = screen.getByRole('list', { name: '能力资源目录' });
  assert.match(tree.textContent, /能力名称.*第 1 版/);
  const guide = screen.getByText('guide.md');
  assert.equal(guide.closest('ul')?.parentElement?.querySelector(':scope > summary')?.textContent, 'nested/');
  assert.equal(guide.closest('ul')?.parentElement?.parentElement?.closest('details')?.querySelector(':scope > summary')?.textContent, 'references/');
  for (const name of ['文件包目录（4）', '绑定资料（2）']) {
    assert.equal(screen.getByText(name).closest('details')?.open, true);
  }
  assert.ok(screen.getByText('样例文件（1）'));
  for (const name of ['数据表（0）', '规则资产（0）']) {
    assert.equal(screen.getByText(name).closest('details')?.open, false);
  }
  assert.ok(screen.getByText('脚本（1）'));
  assert.ok(screen.getByText('已绑定文档'));
  assert.ok(screen.getByText('可读'));
  assert.ok(screen.getByText('无权查看'));
  assert.equal(screen.queryByText('不应出现的标题'), null);
  assert.equal(tree.innerHTML.includes('secret-file'), false);
  const row = guide.closest('li')!;
  fireEvent.click(row.querySelector('button')!);
  await waitFor(() => assert.ok(screen.queryByText('参考正文')));
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  await tab('版本');
  fireEvent.click(screen.getByRole('button', { name: '下载技能内容' }));
  await waitFor(() => assert.ok(calls.some(c => c[0] === 'download' && c[2] === 'v1')));
});

test('empty sample group is collapsed and version attachments stay in the tree', async () => {
  reset(); noFiles = true;
  resourceDelay = async id => ({ ...resource(id), groups: [...resource(id).groups,
    { kind: 'attached_file', items: [{ resource_id: 'f', file_id: 'f', title: '随附模板', actions: { read: { state: 'ready' }, preview: { state: 'ready' } } }] },
  ] });
  await mount(); await tab('技能内容');
  assert.equal(screen.getByText('样例文件（0）').closest('details')?.open, false);
  assert.ok(screen.getByText('随附资料（1）'));
  assert.equal(screen.getByRole('link', { name: '查看资料' }).getAttribute('href'), '/library?file_id=f');
});

test('使用说明只显示工作说明开头，完整内容收在“查看完整要求”里', async () => {
  reset(); role = 'viewer'; detail.owner_user_id = 'other';
  const whole = '根据一份记录写一份合成报告。\n\n第一部分写基本情况。\n\n第二部分写处理经过，按时间先后。';
  usageOverride = id => ({selected_version_id: id, can_run: true, description: whole,
    input_schema: {fields: [{key: 'input', label: '检查材料', required: true}]}});
  await act(async () => { render(<SkillDetailPage />); });
  const more = screen.getByText('查看完整要求').closest('details') as HTMLDetailsElement;
  assert.equal(more.open, false);
  assert.ok(screen.getAllByText('根据一份记录写一份合成报告。').some((node: HTMLElement) => !more.contains(node)));
  assert.ok(within(more).getByText(/第二部分写处理经过/));
});

test('viewers see user instructions without fetching technical resources', async () => {
  reset(); role = 'viewer'; detail.owner_user_id = 'other';
  await act(async () => { render(<SkillDetailPage />); });
  assert.ok(screen.getByText('使用说明示例'));
  assert.ok(screen.getByText('检查材料（必填）'));
  assert.equal(screen.queryByRole('list', { name: '能力资源目录' }), null);
  assert.equal(calls.some(call => call[0] === 'resources'), false);
  assert.equal(screen.queryByRole('button', { name: '下载技能内容' }), null);
});
for (const state of ['ready', 'unavailable', 'error'] as const) test(`固定版本的使用说明区分批量状态 ${state}`, async () => {
  reset(); batchStatus = state;
  params = new URLSearchParams('version_id=v1&view=usage');
  role = 'member'; detail.owner_user_id = 'unrelated';
  versions[0].input_schema = { fields: [{ key: 'record', type: 'encounter' }] };
  await act(async () => { render(<SkillDetailPage />); });
  const status = state === 'ready' ? /已发布，可在运行页选择多份病历/ : state === 'error'
    ? /暂时无法读取批量状态/ : /当前没有可运行的病历批量版本/;
  assert.ok(await screen.findByText(status));
  assert.ok(calls.some(call => JSON.stringify(call) === JSON.stringify(['batch-status', 's', 'v1'])));
  if (state === 'ready') assert.equal(screen.getByRole('link', { name: '开始批量运行' }).getAttribute('href'),
    '/skills/s/run?skill_version_id=v1&batch=1');
  assert.equal(screen.queryByRole('button', { name: '生成批量草稿' }), null);
});
for (const [kind, table] of [
  ['直接表格', {table_review_profile: 'user_table_review/v1'}],
  ['关联批量', {table_batch_entry: {skill_id: 'wrapper', skill_version_id: 'wv'}}],
] as const) test(`固定版使用说明显示${kind}需要的表格、列与模板`, async () => {
  reset(); role = 'member'; detail.owner_user_id = 'unrelated';
  params = new URLSearchParams('version_id=v1&view=usage');
  usageOverride = id => ({...table, skill_id: 's', selected_version_id: id, can_run: true,
    input_schema: {fields: [{key: 'text', label: '本次输入文字', required: true}]},
    table_columns: id === 'v1' ? [{label: '收费编号', required: true}, {label: '核对备注', required: false}]
      : [{label: '其他版本列', required: true}]});
  await act(async () => { render(<SkillDetailPage />); });
  assert.ok(screen.getByText(/CSV.*XLSX/));
  assert.ok(screen.getByText(/收费编号（必需）、核对备注（选填）/));
  assert.equal(screen.queryByText(/本次输入文字|其他版本列/), null);
  assert.deepEqual(calls.filter(call => call[0] === 'usage'), [['usage', 'v1']]);
  const template = screen.getByRole('link', {name: '下载空白表格模板'});
  assert.equal(decodeURIComponent(template.getAttribute('href')!.split(',')[1]), '\uFEFF"收费编号","核对备注"\r\n');
});

for (const state of ['未声明', '无权限', '读取失败'] as const) test(`表格说明区分${state}`, async () => {
  reset(); role = 'member'; detail.owner_user_id = 'unrelated';
  params = new URLSearchParams('version_id=v1&view=usage');
  usageUnavailable = state === '读取失败';
  usageOverride = id => ({skill_id: 's', selected_version_id: id, table_review_profile: 'user_table_review/v1',
    can_run: state !== '无权限', block_message: '你暂时无法运行这个能力。', table_columns: [],
    input_schema: {fields: [{key:'text', label:'本次输入文字', required:true}]}});
  await act(async () => { render(<SkillDetailPage />); });
  assert.equal(screen.queryByRole('link', {name: '下载空白表格模板'}), null);
  if (state === '未声明') assert.ok(screen.getByText('这个能力还没有提供表格模板或必需列说明。'));
  else {
    assert.equal(screen.queryByText(/没有提供表格模板/), null);
    if (state === '读取失败') assert.match(screen.getByRole('alert').textContent, /读取失败/);
    else assert.ok(screen.getByText('你暂时无法运行这个能力。'));
  }
  assert.equal(screen.queryByText(/本次输入文字/), null);
});

for (const blocked of [true, false]) test(`关联表格入口状态与单对象材料一致 blocked=${blocked}`, async () => {
  reset(); role = 'member'; detail.owner_user_id = 'unrelated';
  params = new URLSearchParams('version_id=v1&view=usage');
  usageOverride = id => ({skill_id: 's', selected_version_id: id, table_object_skill: true, table_batch_entry: null,
    can_run: !blocked, block_reason: blocked ? 'table_batch_unavailable' : null,
    block_message: blocked ? '当前版本的表格流程暂不可用，请联系创建者。' : null,
    input_schema: {fields: [{key: 'text', label: '本次输入文字', required: true}]}});
  await act(async () => { render(<SkillDetailPage />); });
  if (blocked) {
    assert.ok(screen.getByText('当前版本的表格流程暂不可用，请联系创建者。'));
    assert.ok(!screen.queryByText('本次输入文字（必填）'), '关联批量不可用时应收起文字材料');
    assert.equal(screen.queryByRole('link', {name: '开始使用'}), null);
  } else {
    assert.ok(screen.getByText('本次输入文字（必填）'));
    assert.ok(screen.getByRole('link', {name: '开始使用'}));
  }
});

test('安装私有能力的成员可以重试读取固定版使用说明和批量状态', async () => {
  reset();
  role = 'member'; detail.owner_user_id = 'unrelated';
  usageUnavailable = true; usageRecord = true; batchStatus = 'ready';
  params = new URLSearchParams('version_id=v1&view=usage');
  assert.equal(versions[0].input_schema, undefined);
  await act(async () => { render(<SkillDetailPage />); });
  assert.match(screen.getByRole('alert').textContent, /读取失败/);
  assert.equal(screen.queryByRole('link', { name: '开始使用' }), null);
  assert.deepEqual(calls.filter(call => call[0] === 'batch-status'), []);

  usageUnavailable = false;
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: '重试读取说明' })); });
  assert.equal(screen.queryByRole('alert'), null);
  assert.deepEqual(calls.filter(call => call[0] === 'usage'), [['usage','v1'], ['usage','v1']]);
  assert.deepEqual(calls.filter(call => call[0] === 'batch-status'), [['batch-status','s','v1']]);
  assert.equal(screen.getByRole('link', { name: '开始批量运行' }).getAttribute('href'),
    '/skills/s/run?skill_version_id=v1&batch=1');
  assert.equal(screen.queryByRole('button', { name: '生成批量草稿' }), null);
});
test('form and managed detail entries consume the common backend contract', async () => {
  reset(); editorOverride = { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=s&version_id=v1', blocked_reason: null };
  await mount(); assert.match(screen.getByRole('link', { name: '继续编辑' }).getAttribute('href'), /^\/skill-studio\/create\?skill_id=s&version_id=v1&returnTo=/);
  assert.equal(screen.getByRole('link', { name: '继续编辑' }).title, '创建能力表单');
  cleanup(); reset(); editorOverride = { editor_kind: 'none', editor_url: null, blocked_reason: 'content_release_managed' };
  await mount();
  assert.equal(screen.queryByText('请在原平台修改，再发布新版。'), null);
  await tab('版本'); assert.equal(screen.getAllByText('请在原平台修改，再发布新版。').length, 1);
  assert.equal(screen.queryByRole('link', { name: '继续编辑' }), null);
});
test('admin edits another authors published and draft forms through the latest form', async () => {
  for (const id of ['v1', 'v2']) {
    cleanup(); reset(); params.set('version_id', id);
    assert.notEqual(detail.owner_user_id, 'admin');
    editorOverride = { editor_kind: 'form', editor_url: `/skill-studio/create?skill_id=s&version_id=${id}`, blocked_reason: null };
    await mount();
    assert.match(screen.getByRole('link', { name: '继续编辑' }).getAttribute('href') || '',
      new RegExp(`^/skill-studio/create\\?skill_id=s&version_id=${id}&returnTo=`));
  }
});
test("nonowner summary has no text preview or export; runs retain permission error", async () => {
  reset(); role = "member"; detail.owner_user_id = "other"; await act(async () => { render(<SkillDetailPage />); });
  assert.equal(screen.queryByRole("button", { name: "查看" }), null); assert.equal(screen.queryByRole("button", { name: "下载技能内容" }), null);
  runDelay = async () => { throw new Error("没有运行记录访问权限"); }; await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByRole("alert")));
});
test("versions use table, switch files, and compare the two exact published snapshots", async () => {
  reset(); await mount(); await tab("版本"); assert.ok(screen.getByRole("table"));
  assert.equal(screen.queryByRole("columnheader", { name: "改动" }), null);
  assert.ok(screen.getByText("当前使用第 1 版。历史列表也包含后来曾发布的版本。"));
  fireEvent.change(screen.getByLabelText("对比版本"), { target: { value: "v2" } }); fireEvent.click(screen.getByRole("button", { name: "对比选定版本" }));
  await waitFor(() => assert.deepEqual(calls.find(c => c[0] === "compare"), ["compare", "s", "v2", "v1"]));
});
test("versions show recorded rollback and keep a populated changes column", async () => {
  reset();
  versions[0].current_release_rolled_back = true;
  versions[1].release_note = "补充使用说明";
  await mount(); await tab("版本");
  assert.ok(screen.getByText("当前使用第 1 版（已回滚）。"));
  assert.ok(screen.getByRole("columnheader", { name: "改动" }));
  assert.ok(screen.getByText("补充使用说明"));
});
test("production lists all direct versions with result return and a neutral legacy status", async () => {
  reset(); params.set("return_to", "/my-skills?relation=created"); await mount(); await tab("运行记录");
  await screen.findByText("正式-1");
  assert.deepEqual(calls.find(c => c[0] === "runs")[1], { skill_id: "s", page: 1, page_size: 10 });
  assert.ok(screen.getByText("第 1 版（2026/10/09）"));
  assert.match(screen.getByText("已完成").className, /bg-surface-subtle/);
  const href = new URL(screen.getByRole("link", {name: "查看结果"}).getAttribute("href"), "http://localhost");
  assert.equal(href.searchParams.get("returnTo"), "/skills/s?tab=runs&manage_version_id=v1&returnTo=%2Fmy-skills%3Frelation%3Dcreated");
  assert.equal(screen.getByRole("link", { name: "能力" }).getAttribute("href"), "/my-skills?relation=created");
});

test("trial history does not load the persisted report until its own route opens", async () => {
  reset(); await mount(); await tab("运行记录"); await expandTrialHistory();
  const link = await screen.findByRole("link", {name: "查看这次试跑"});
  assert.equal(calls.some(c => c[0] === "preview"), false);
  await openTrialReport(link.getAttribute("href")!);
  assert.ok(await screen.findByText("试跑原结果"));
  assert.ok(screen.getByText("缺少输入"));
});

test("trial permission failure and missing files are explicit", async () => {
  reset(); noFiles = true; await mount(); await tab("技能内容");
  assert.ok(await screen.findByText("暂时没有可查看的文件"));
  await tab("运行记录"); await expandTrialHistory();
  trialFailure = true;
  await openTrialReport((await screen.findByRole("link", {name: "查看这次试跑"})).getAttribute("href")!);
  assert.ok(await screen.findByText("无法读取这次试跑。请确认版本和查看权限。"));
  assert.equal(screen.queryByText("试跑原结果"), null);
});

test("invalid version and detail load failure never substitute a different version", async () => {
  reset(); params.set("version_id", "foreign"); render(<SkillDetailPage />); await waitFor(() => assert.match(screen.getByRole("alert").textContent, /找不到所选版本/)); assert.equal(calls.some(c => c[0] === "usage"), false);
  cleanup(); reset(); failure = new Error("能力不存在"); render(<SkillDetailPage />); await waitFor(() => assert.match(screen.getByRole("alert").textContent, /暂时无法加载/));
});
test("legacy edit forwards only version, supported tab and safe return for general/clinical/workflow", async () => {
  for (const [kind, expected] of [["prompt", "create?skill_id=s&version_id=v2"], ["workflow", "flow/s?version_id=v2"], ["clinical", "create?skill_id=s&version_id=v2"], ["imported", "create?skill_id=s&version_id=v2"]]) {
    cleanup(); reset(); params = new URLSearchParams("version_id=v2&return_to=%2Fskills%2Fs&arbitrary=bad");
    detail.skill_category = kind; if (kind === "clinical") { detail.skill_scope = "case"; }
    // The backend now gives a general version without form provenance (e.g. imported) the form editor.
    if (kind === "imported") editorOverride = { editor_kind: "form", editor_url: "/skill-studio/create?skill_id=s&version_id=v2", blocked_reason: null };
    render(<EditEntry />); await waitFor(() => assert.equal(redirects.length, 1)); assert.equal(redirects[0], `/skill-studio/${expected}&returnTo=%2Fskills%2Fs`);
  }
  cleanup(); reset(); params = new URLSearchParams("tab=product&version_id=v2&returnTo=https://evil.invalid"); render(<EditEntry />);
  await waitFor(() => assert.equal(redirects[0], "/skills/s?version_id=v2&returnTo=%2Fskill-studio"));
});
test("direct edit of a content-managed ability shows the shared message without redirecting", async () => {
  reset();
  params.set("version_id", "v2");
  editorOverride = { editor_kind: "none", editor_url: null, blocked_reason: "content_release_managed" };
  render(<EditEntry />);
  assert.ok(await screen.findByText("这个能力由「内容发布」统一管理。请在最初创建它的平台修改，再发布新版。"));
  assert.deepEqual(redirects, []);
});
test("studio has one new ability entry, secondary import and no separate workflow card", async () => {
  reset(); render(<Studio />); await act(async () => {});
  assert.equal(screen.getAllByRole("link", { name: /新建技能/ }).length, 1);
  assert.equal(screen.getByRole("link", { name: /新建技能/ }).getAttribute("href"), "/skill-studio/create?returnTo=%2Fskill-studio");
  assert.equal(screen.queryByRole("link", { name: "用原来的方式创建" }), null);
  assert.equal(screen.queryByRole("link", { name: "专业模式" }), null);
  assert.equal(screen.queryByRole("link", { name: /创建流程/ }), null);
  assert.equal(screen.getByRole("link", { name: "导入已有能力" }).getAttribute("href"), "/skill-studio/import");
  assert.ok(screen.getByRole("heading", { name: "继续最近工作" }));
});

test("empty production records are explicit and do not offer fabricated results", async () => {
  reset(); runDelay = async () => ({ items: [], total: 0, page: 1, page_size: 10 }); await mount();
  await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByText("还没有可查看的运行")));
  assert.equal(screen.queryByRole("link", { name: "查看结果" }), null);
});
test("real frontend clients serialize exact resources and run archive filters", async () => {
  reset(); const requests: string[] = [];
  const writes: RequestInit[] = [];
  globalThis.fetch = async (url: any, options) => {
    requests.push(String(url));
    if (options?.method === "PATCH") writes.push(options);
    return { ok: true, status: 200, json: async () => ({ code: 0, data: {} }) } as any;
  };
  try {
    await original.getSkillResources("s", "v/2");
    await original.listSkillRuns({ skill_id: "s", skill_version_id: "v/2", page: 2, page_size: 10 });
    await original.getCapabilityEditor('s', 'v/2');
    await original.reopenAuthoringForm({ skill_id: 's', version_id: 'v/2', create_request_id: 'request-one' });
    await original.createRecordBatchDraft('s/1', 'v/2');
    assert.match(requests[0], /\/skills\/s\/resources\?version_id=v%2F2$/);
    const url = new URL(requests[1], "http://localhost");
    assert.equal(url.searchParams.get("skill_id"), "s"); assert.equal(url.searchParams.get("skill_version_id"), "v/2");
    assert.equal(url.searchParams.get("page"), "2");
    assert.match(requests[2], /\/capability-library\/s\/editor\?version_id=v%2F2$/);
    assert.match(requests[3], /\/general-authoring\/forms\/reopen$/);
    assert.match(requests[4], /\/skills\/s%2F1\/versions\/v%2F2\/record-batch-draft$/);
    await original.listSavedVersionPreviews("s", "v/2", 2, undefined, true);
    await original.listWorkflowV2TestRuns("s", "v/2", true);
    await original.getScheduledTask("task", true);
    await original.listAdminExternalRuns({ tenant_id: "tenant", archived: true });
    await original.getAdminExternalTenant("tenant", true);
    assert.deepEqual(requests.slice(5).map(path => new URL(path, "http://localhost").searchParams.get("archived")),
      ["true", "true", "true", "true", "true"]);
    await original.setSkillRunArchived("run/1", false);
    assert.match(requests[10], /\/skill-runs\/run%2F1\/archive$/);
    assert.equal(writes[0].body, JSON.stringify({ archived: false }));
  } finally { globalThis.fetch = async () => { throw new Error("Unexpected live fetch"); }; }
});

test('published record detail retries without republishing and displays the existing draft link', async () => {
  reset(); role = 'member'; batchRetryFailure = true;
  versions[0].input_schema = {fields:[{key:'record',type:'encounter'}]};
  await mount(); await tab('版本');
  fireEvent.click(screen.getByRole('button', {name:'生成批量草稿'})); await act(async () => {});
  assert.ok(screen.getByText(/批量草稿暂未生成：生成服务暂时不可用/));
  batchRetryFailure = false;
  fireEvent.click(screen.getByRole('button', {name:'生成批量草稿'})); await act(async () => {});
  assert.deepEqual(calls.filter(c => c[0] === 'batch-retry'), [['batch-retry','s','v1'],['batch-retry','s','v1']]);
  assert.equal(screen.getByRole('link', {name:'查看批量设置'}).getAttribute('href'), '/skill-studio/flow/batch?version_id=bv1');
  select('v2'); await act(async () => {});
  assert.equal(screen.queryByRole('button', {name:'生成批量草稿'}), null);
  assert.equal(screen.queryByRole('link', {name:'查看批量设置'}), null);
  cleanup(); reset();
  versions[0].input_schema = {fields:[{key:'record',type:'encounter'}]};
  versions[0].authoring_meta.record_batch_entry = {skill_id:'existing',version_id:'old',editor_url:'/existing-draft'};
  await mount(); await tab('版本');
  assert.equal(screen.getByRole('link', {name:'查看批量设置'}).getAttribute('href'), '/existing-draft');
  assert.equal(screen.queryByRole('button', {name:'生成批量草稿'}), null);
  assert.equal(calls.some(c => c[0] === 'batch-retry'), false);
});

test('batch generation is limited to owners or admins of published record versions', async () => {
  for (const variant of ['viewer', 'nonowner', 'draft', 'text', 'readonly']) {
    cleanup(); reset();
    versions[0].input_schema = {fields:[{key:'record',type:'encounter'}]};
    if (variant === 'viewer') role = 'viewer';
    if (variant === 'nonowner') { role = 'member'; detail.owner_user_id = 'someone-else'; }
    if (variant === 'draft') { versions[0].is_published = false; params.set('version_id','v1'); }
    if (variant === 'text') versions[0].input_schema = {fields:[{key:'input',type:'text'}]};
    await act(async () => { render(<SkillDetailPage readOnly={variant === 'readonly'} />); });
    if (screen.queryByRole('tab', {name: '版本'})) await tab('版本');
    assert.equal(screen.queryByRole('button', {name:'生成批量草稿'}), null);
  }
});

test("workflow keeps authorized steps without exposing raw dependency labels", async () => {
  reset(); detail.skill_category = "general"; detail.skill_kind = "workflow";
  versions[0].workflow_cards_display_snapshot = { steps: [{step_id: "a", label: "旧业务步骤", skill_name: "固定子能力", skill_id: "child", skill_version_id: "child-old", version_label: "旧固定版", node_map: {container: "call", skill: "call", extracts: [], merge: null}}] };
  await mount(); await tab("流程步骤");
  assert.ok(screen.getByText(/旧业务步骤.*固定子能力/));
  assert.equal(screen.queryByText(/child-old|旧固定版/), null);
  assert.equal(calls.some(c => c[0] === "resources"), false);
  await tab("运行记录"); await expandTrialHistory();
  assert.deepEqual(calls.find(c => c[0] === "workflow-trials"), ["workflow-trials", "s", "v1"]);
  trialVersion = "v2";
  await openTrialReport((await screen.findByRole("link", {name: "查看这次试跑"})).getAttribute("href")!);
  assert.ok(await screen.findByRole("alert"));
  assert.equal(screen.queryByText("试跑原结果"), null);
});

test("workflow nonowner cannot request private studio history or resources", async () => {
  reset(); role = "viewer"; detail.owner_user_id = "other"; detail.skill_kind = "workflow";
  await mount(); assert.equal(screen.queryByRole("tab", {name: "流程步骤"}), null);
  await tab("运行记录"); assert.equal(screen.queryByText("发布前试跑"), null);
  assert.equal(calls.some(c => ["workflow-trials", "resources", "preview"].includes(c[0])), false);
});

test("F07 viewer may read published details but cannot launch any shell", async () => {
  for (const shell of ['run', 'chat', 'case']) {
    reset(); role = 'viewer'; detail.preferred_entry_shell = shell;
    await mount(); assert.equal(!!screen.queryByRole('link', { name: '开始使用' }), false);
    assert.ok(screen.getByText('当前账号只能查看，不能运行能力。')); cleanup();
  }
});

test('release settings switch and rollback use the selected exact version', async () => {
  reset(); versions.forEach(v => v.version_label = '同名版本'); versions[0].default_agent_auto_select_eligible = true; await mount(); await tab('版本');
  await act(async () => fireEvent.click(screen.getByRole('checkbox', {name:'对话自动选用'})));
  assert.deepEqual(calls.find(c=>c[0]==='auto'), ['auto','s','v1',true]);
  await act(async () => select('v2'));
  window.confirm = () => true;
  fireEvent.change(screen.getByLabelText('回滚原因'), {target:{value:'恢复此前版本'}});
  await act(async () => fireEvent.click(screen.getByRole('button',{name:'回滚到此版本'})));
  assert.deepEqual(calls.find(c=>c[0]==='rollback'), ['rollback','s','v2','恢复此前版本']);
  assert.equal(screen.queryByRole('button',{name:'回滚到此版本'}),null);
});
test('viewer and read-only detail cannot change release settings',async()=>{
  reset();role='viewer';await mount();assert.equal(screen.queryByRole('checkbox',{name:'对话自动选用'}),null);
  cleanup(); reset(); await act(async()=>render(<SkillDetailPage readOnly/>));await tab('版本');assert.equal(screen.queryByRole('checkbox',{name:'对话自动选用'}),null);
});
test('rollback refusal keeps the current release and explains missing reference snapshot',async()=>{
  reset();await mount();await tab('版本');await act(async()=>select('v2'));window.confirm=()=>true;
  assert.ok(screen.getByText(/回滚会同时恢复该版的依据资料/));
  failure=new Error('无可验证资料快照：请基于该版创建草稿、确认资料并重新试跑发布');
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'回滚到此版本'})));
  assert.ok(screen.getByRole('alert').textContent.includes('没有可验证的依据资料'));
  assert.equal(versions.find(v=>v.is_published).skill_version_id,'v1');
});

test("rule-only tab uses exact selected version and shows historical published date", async () => {
  reset(); versions = versions.map(v => ({...v,output_schema:{decision_rules:{schema_version:'decision/v1'}},published_at:'2026-10-29T00:00:00Z'}));
  await mount(); await tab('评分规则');
  assert.ok(screen.getByText('评分规则-v1')); assert.deepEqual(calls.filter(c => c[0]==='decision'),[['decision','v1']]);
  await tab('版本'); await act(async () => select('v2')); await tab('评分规则');
  assert.ok(screen.getByText('评分规则-v2')); assert.ok(screen.getByText(/当前发布：第 1 版/));
  assert.equal(screen.queryByText('评分规则-v1'),null); assert.ok(screen.getByRole('link',{name:'继续编辑'}));
});

test("ordinary skills have no scoring-rules tab", async () => {
  reset(); await mount(); assert.equal(screen.queryByRole('tab',{name:'评分规则'}),null);
});

test("both old draft deep links expose one exact trial entry without changing the launch target", async () => {
  for (const tabQuery of ["", "&tab=runs"]) {
    cleanup(); reset(); trialVersion = "v2";
    params = new URLSearchParams("version_id=v2" + tabQuery);
    versions[1].input_schema = {fields:[{key:"record", type:"encounter"}]};
    readiness = {run_id: "preview", trial_valid: true, approved: false, can_approve: true};
    trialView = {fields:[{value:"合成作者结果"}]};
    await mount();
    const link = await screen.findByRole("link", {name: "去核对试跑"});
    assert.equal(screen.queryByRole("button", {name: /批准这一版/}), null);
    assert.equal(calls.some(c => c[0] === "preview"), false);
    assert.match(screen.getByRole("link", {name: "开始使用"}).getAttribute("href"), /skill_version_id=v1/);
    await openTrialReport(link.getAttribute("href")!);
    assert.ok(await screen.findByText("统一作者结果：合成作者结果"));
    await act(async () => fireEvent.click(screen.getByRole("button", {name: /批准这一版/})));
    assert.deepEqual(calls.find(c => c[0] === "approve")?.slice(0, 4), ["approve", "s", "v2", "preview"]);
  }
});

test("late file responses cannot replace a different maintenance version", async () => {
  reset(); await mount();
  let resolveOld!: (value: any) => void;
  resourceDelay = id => id === "v1" ? new Promise(resolve => { resolveOld = resolve; }) : Promise.resolve(resource(id));
  await tab("技能内容");
  await tab("版本"); await act(async () => select("v2")); await tab("技能内容");
  await act(async () => resolveOld(resource("v1")));
  fireEvent.click(screen.getByRole("button", { name: "查看" }));
  assert.ok(await screen.findByText("原文-v2"));
  assert.equal(screen.queryByText("原文-v1"), null);
});

test("the pending queue opens the exact trial and shows its full proof only after opening", async () => {
  for (const valid of [false, true]) {
    cleanup(); reset(); trialVersion = "v2";
    versions[1].input_schema = { fields: [{ key: "record", type: "encounter" }] };
    readiness = {run_id: "preview", trial_valid: valid, approved: !valid, can_approve: valid,
      message_zh: valid ? null : "材料有更新，请重新试跑。"};
    await act(async () => { render(<PendingEncounterTrials />); });
    assert.ok(screen.getByRole("heading", {name: "待核对的病历能力试跑"}));
    assert.equal(calls.some(c => c[0] === "readiness" || c[0] === "preview"), false);
    await openTrialReport(screen.getByRole("link", {name: /合成能力/}).getAttribute("href")!);
    assert.deepEqual(calls.filter(c => c[0] === "readiness"), [["readiness", "s", "v2", "preview"]]);
    assert.ok(screen.getByText("试跑原结果"));
    assert.equal(screen.getByRole("link", {name: "返回待核对列表"}).getAttribute("href"), "/platform-config/encounter-trials");
    if (valid) {
      assert.ok(screen.getByRole("button", {name: /批准这一版/}));
    } else {
      assert.ok(screen.getByText("材料有更新，请重新试跑。"));
      assert.equal(screen.queryByRole("button", {name: /批准这一版/}), null);
    }
  }
});

test("the pending trial still gets the existing proof reason when its report cannot be read", async () => {
  reset(); trialVersion = "v2"; trialFailure = true;
  readiness = new original.ApiRequestError(409, "材料不可用", undefined, undefined, {
    publish_gate_readiness: {code: "encounter_trial_active_record_required",
      message_zh: "试跑使用的病历版本已不可用，请选择有效病历重新试跑。"},
  });
  await openTrialReport("/skills/s/trials/preview?version_id=v2&returnTo=%2Fplatform-config%2Fencounter-trials");
  assert.deepEqual(calls.filter(c => c[0] === "readiness"), [["readiness", "s", "v2", "preview"]]);
  assert.ok(screen.getByText(/病历版本已不可用/));
  assert.equal(screen.queryByText("正在读取核对状态…"), null);
  assert.equal(screen.queryByRole("button", {name: /批准这一版/}), null);
});

for (const reportState of ["loading", "unavailable", "mismatched"] as const) {
  test(`the pending trial hides approval while its report is ${reportState}`, async () => {
    reset();
    trialVersion = reportState === "mismatched" ? "v1" : "v2";
    trialFailure = reportState === "unavailable";
    if (reportState === "loading") previewDelay = () => new Promise(() => {});
    versions[1].input_schema = {fields: [{key: "record", type: "encounter"}]};
    const publishMessage = "等待管理员核对病历事实与出处并批准；批准后再点“发布这一版”，大家才能用到。";
    readiness = {run_id: "preview", trial_valid: true, can_approve: true, approved: false,
      publish_reason: "encounter_trial_fact_check_required", publish_message_zh: publishMessage};

    await openTrialReport("/skills/s/trials/preview?version_id=v2&returnTo=%2Fplatform-config%2Fencounter-trials");

    assert.deepEqual(calls.filter(c => c[0] === "readiness"), [["readiness", "s", "v2", "preview"]]);
    assert.ok(screen.getByText(reportState === "loading" ? "正在读取试跑报告…" : "无法读取这次试跑。请确认版本和查看权限。"));
    assert.equal(screen.queryAllByRole("button", {name: /批准这一版/}).length, 0);
    assert.equal(screen.queryByRole("textbox", {name: "核对说明"}), null);
    assert.equal(screen.queryByText("请核对试跑报告中的病历事实与出处。批准后再点“发布这一版”，大家才能用到。"), null);
    assert.equal(screen.queryByText(publishMessage), null);
  });
}

test("a mismatched readiness run cannot be approved from a valid trial report", async () => {
  reset(); trialVersion = "v1";
  versions[0].input_schema = {fields:[{key:"record", type:"encounter"}]};
  readiness = {run_id:"different", trial_valid:true, can_approve:true, approved:false};
  await openTrialReport("/skills/s/trials/preview?version_id=v1");
  assert.ok(await screen.findByText("试跑原结果"));
  assert.equal(screen.queryByRole("button", {name:/批准这一版/}), null);
});

test("studio links to an editable draft or the view for a managed release", async () => {
  reset();
  const lifecycle = { status: "published", has_published_version: true, has_unpublished_changes: true };
  recent = [
    { skill_id: "draft", display: { name: "可编辑草稿" }, lifecycle, authoring: { editor_url: "/skill-studio/create?skill_id=draft", blocked_reason: null } },
    { skill_id: "archived", display: { name: "已归档的能力" }, lifecycle: { ...lifecycle, status: "archived" }, authoring: { editor_url: null, blocked_reason: null } },
    { skill_id: "managed", display: { name: "受管能力" }, lifecycle, authoring: { editor_url: null, blocked_reason: "content_release_managed" } },
  ];
  await act(async () => { render(<Studio />); });
  assert.equal(screen.getByRole("link", {name:"继续编辑未发布的更改"}).getAttribute("href"), "/skill-studio/create?skill_id=draft");
  assert.ok(screen.getAllByRole("link", {name:"查看详情"}).some((link: HTMLElement) => link.getAttribute("href") === "/skills/managed?returnTo=%2Fskill-studio"));
  assert.ok(screen.getByText("已发布 · 有草稿"));
  assert.match(screen.getByText("已归档").className, /bg-surface-subtle/);
  assert.equal(screen.queryByText("当前没有可编辑草稿"), null);
});

for (const [name, nextReadiness, expected, link] of [
  ["已批准", {run_id: "preview", trial_valid: true, approved: true, can_approve: false}, "管理员已核对试跑。", true],
  ["试跑失效", {run_id: "preview", trial_valid: false, approved: false, can_approve: false, message_zh: "材料有更新，请重新试跑。"}, "材料有更新，请重新试跑。", true],
  ["尚无试跑", {run_id: null, trial_valid: false, approved: false, can_approve: false}, "这版还没有可核对的试跑。", false],
] as const) test(`深链草稿：${name}在版本区显示一次`, async () => {
  reset();
  trialVersion = "v2";
  params = new URLSearchParams("version_id=v2&tab=runs");
  versions[1].input_schema = {fields: [{key: "record", type: "encounter"}]};
  readiness = nextReadiness;
  await mount();
  assert.equal(screen.queryByText(expected), null);
  await tab("版本");
  await screen.findByText(expected);
  assert.equal(screen.getAllByText(expected).length, 1);
  const reportLink = screen.queryByRole("link", {name: "查看试跑"});
  if (link) {
    const url = new URL(reportLink!.getAttribute("href"), "http://localhost");
    assert.equal(url.pathname, "/skills/s/trials/preview");
    assert.equal(url.searchParams.get("version_id"), "v2");
  } else assert.equal(reportLink, null);
  assert.equal(calls.some(c => c[0] === "preview"), false);
});

test("pending draft switches from banner to one summary in the Versions tab", async () => {
  reset();
  params = new URLSearchParams("version_id=v2");
  versions[1].input_schema = {fields: [{key: "record", type: "encounter"}]};
  readiness = {run_id: "preview", trial_valid: true, approved: false, can_approve: true};
  await mount();
  await screen.findByRole("link", {name: "去核对试跑"});
  await tab("版本");
  assert.equal(screen.getAllByRole("link", {name: "去核对试跑"}).length, 1);
  assert.equal(screen.getAllByText("这份试跑等待管理员核对。").length, 1);
  assert.equal(calls.some(c => c[0] === "preview"), false);
});

test("a direct management tab with no saved versions resolves to Usage", async () => {
  for (const name of ["files", "versions"]) {
    cleanup(); reset();
    params = new URLSearchParams("tab=" + name);
    versions = [];
    await mount();
    assert.equal(screen.getByRole("tab", {name: "使用说明"}).getAttribute("data-state"), "active");
    assert.equal(screen.queryByText("正在加载文件…"), null);
    assert.equal(calls.some(c => c[0] === "resources"), false);
  }
});

test("rollback shows the safe business explanation from a 422", async () => {
  reset(); await mount(); await tab("版本");
  await act(async () => select("v2"));
  window.confirm = () => true;
  failure = new original.ApiRequestError(422, "请先确认新版引用的资料。", "synthetic_transition_error");
  await act(async () => fireEvent.click(screen.getByRole("button", {name: "回滚到此版本"})));
  const alert = screen.getByRole("alert");
  assert.equal(alert.textContent, "请先确认新版引用的资料。");
  assert.doesNotMatch(alert.textContent || "", /synthetic_transition_error/);
  assert.equal(versions.find(v => v.is_published).skill_version_id, "v1");
});

test("unknown formal and trial status omits the badge while preserving result access", async () => {
  reset();
  runDelay = async q => ({...runs(q), items: [{...runs(q).items[0], status: "hidden_status"}]});
  params = new URLSearchParams("tab=runs");
  await mount();
  await screen.findByText("正式-1");
  assert.equal(screen.queryByText("没跑完"), null);
  assert.equal(screen.queryByText("已完成"), null);
  assert.ok(screen.getByRole("link", {name: "查看结果"}));
  previewDelay = async () => ({run_id: "preview", skill_id: "s", skill_version_id: "v1",
    run_purpose: "studio_eval", status: "hidden_status", error_text: "unrecognized_error_code", error_stage: "internal_stage_code", artifacts: [], warnings: [], output: "已有结果"});
  await openTrialReport("/skills/s/trials/preview?version_id=v1");
  await screen.findByText("已有结果");
  assert.ok(screen.getByText("暂时无法确认试跑情况，请重试。"));
  assert.equal(screen.queryByText(/没跑完|没有记录检查结论|unrecognized_error_code/), null);
  assert.equal(document.querySelector("[data-error-stage]"), null);
});

test("admin archives and restores a trial through its version history", async () => {
  reset();
  await mount();
  await tab("运行记录");
  await expandTrialHistory();
  const trialLink = { name: "查看这次试跑" };
  const reportUrl = new URL((await screen.findByRole("link", trialLink)).getAttribute("href")!, "http://localhost");
  assert.equal(reportUrl.pathname, "/skills/s/trials/preview");
  assert.equal(reportUrl.searchParams.get("version_id"), "v1");
  fireEvent.click(await screen.findByRole("button", { name: "归档" }));
  await screen.findByText("这版暂无可查看的试跑");
  assert.equal(screen.queryByRole("link", trialLink), null);
  assert.deepEqual(calls.filter(c => c[0] === "archive"), [["archive", "preview", true]]);
  fireEvent.change(screen.getByRole("combobox", { name: "归档状态" }), { target: { value: "archived" } });
  await screen.findByRole("link", trialLink);
  fireEvent.click(screen.getByRole("button", { name: "恢复" }));
  await screen.findByText("这版暂无可查看的试跑");
  assert.equal(screen.queryByRole("button", { name: "恢复" }), null);
  assert.deepEqual(calls.filter(c => c[0] === "archive"), [["archive", "preview", true], ["archive", "preview", false]]);
});

test("member can read their trial without archive controls", async () => {
  reset();
  role = "member";
  await mount();
  await tab("运行记录");
  await expandTrialHistory();
  assert.ok(await screen.findByRole("link", { name: "查看这次试跑" }));
  assert.equal(screen.queryByRole("combobox", { name: "归档状态" }), null);
  assert.equal(screen.queryByRole("button", { name: "归档" }), null);
});
