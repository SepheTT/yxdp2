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
let failure: Error | null = null;
let redirects: string[] = [];
let editorOverride: any = null;
let batchRetryFailure = false;
let usageUnavailable = false;
let usageRecord = false;
let usageOverride: ((id: string) => object) | undefined;
let batchStatus: 'ready' | 'unavailable' | 'error' = 'unavailable';
const router = { replace: (href: string) => redirects.push(href) };
mock("next/link", { __esModule: true, default: React.forwardRef(({ href, children, ...rest }: any, ref: any) => <a href={href} ref={ref} {...rest}>{children}</a>) });
mock("next/navigation", { useParams: () => ({ skillId: "s" }), useSearchParams: () => params, useRouter: () => router });
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: role === "admin" ? "admin" : "owner", access_profile: "standard" } }) });
mock("@/components/layout/header", { Header: ({ breadcrumbs }: any) => <header>{breadcrumbs.map((b: any) => b.href ? <a key={b.label} href={b.href}>{b.label}</a> : <span key={b.label}>{b.label}</span>)}</header> });
mock("@/components/skill-run/RunResultRenderer", { RunResultRenderer: ({ detail, sourceOwner }: any) => <div data-source={sourceOwner.runId}>{detail.analysis_result.output}{detail.result_view && <p>统一作者结果：{detail.result_view.fields[0].value}</p>}<span>{detail.error}</span></div> });
const original = require("@/lib/api");
const resource = (id: string) => ({ skill_id: "s", version: { skill_version_id: id }, groups: [{ kind: "package_file", items: noFiles ? [] : [
  { resource_id: id + "-md", path: "SKILL.md", size_bytes: 20, content: role === "admin" ? "原文-" + id : null },
  { resource_id: id + "-bin", path: "assets/example.docx", size_bytes: 80, content: null,
    ...(fileMetadata ? { sha256: (id === "v1" ? "a" : "b").repeat(64), source_kind: "library_file", source_file_id: "archived-source" } : {}) },
] }] });
const runs = (query: any) => ({ items: [{ run_id: "r-" + query.skill_version_id + "-" + query.page, display_title: "正式-" + query.skill_version_id + "-" + query.page, status: query.page === 1 ? "success" : "failed", created_at: "2026-10-09", case_name: "运行" }], total: 11, page: query.page, page_size: 10 });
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
  getEncounterTrialReadiness: async () => ({ trial_valid: true, approved: true, can_approve: false }),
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
  listCapabilityLibrary: async () => ({ items: [] }),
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
const { render, screen, fireEvent, cleanup, waitFor, act } = require("@testing-library/react");
const { SkillDetailPage } = require("./SkillDetailPage");
const EditEntry = require("@/app/skills/[skillId]/edit/page").default;
const Studio = require("@/app/(admin)/skill-studio/page").default;
function reset() {
  usageUnavailable = false;
  usageRecord = false;
  usageOverride = undefined;
  batchRetryFailure = false;
  batchStatus = 'unavailable';
  editorOverride = null;
  params = new URLSearchParams(); role = "admin"; enabled = true; calls = []; redirects = []; resourceDelay = null; runDelay = null; noFiles = false; fileMetadata = false; trialFailure = false; trialArchived = false; trialView = null; previewDelay = null; trialVersion = "v1"; failure = null;
  detail = { skill_id: "s", skill_name: "能力名称", skill_category: "prompt", owner_user_id: "owner", domain_engine: "general", execution_profile: "general_flexible", runnable_version_id: "v1" };
  versions = ["v1", "v2"].map(id => ({ skill_version_id: id, skill_id: "s", version_label: id, is_published: id === "v1", snapshot_digest: id, created_at: "2026-10-09", authoring_meta: { form_source: { form_draft_id: "draft" } } }));
  window.history.replaceState({}, "", "/skills/s");
}
afterEach(async () => { await act(async () => cleanup()); });
async function mount() {
  // Flush the mocked loading promises before assertions. Polling for a node
  // before act completes couples startup to the runner's wall-clock load.
  await act(async () => { render(<SkillDetailPage />); });
  assert.ok(screen.getByLabelText("当前版本"));
}
async function tab(label: string) { fireEvent.mouseDown(screen.getByRole("tab", { name: label }), { button: 0, ctrlKey: false }); await act(async () => {}); }
function select(id: string) { fireEvent.change(screen.getByLabelText("当前版本"), { target: { value: id } }); }

test("three primary tabs, readonly text and manifest-only binary", async () => {
  reset(); await mount(); for (const name of ["能力文件", "版本", "运行记录"]) assert.ok(screen.getByRole("tab", { name }));
  assert.ok(screen.getByText("example.docx")); assert.ok(screen.getByText("仅文件信息"));
  fireEvent.click(screen.getByRole("button", { name: "查看" })); await waitFor(() => assert.ok(screen.queryByText("原文-v1")));
});
test("copied binary displays exact-version hash and origin without a source-file preview", async () => {
  reset(); fileMetadata = true; await mount();
  assert.ok(screen.getByText("已从上传资料复制到能力目录"));
  assert.ok(screen.getByText("SHA-256: " + "a".repeat(64)));
  assert.equal(screen.getAllByRole("button", { name: "查看" }).length, 1);
  select("v2"); await waitFor(() => assert.ok(screen.queryByText("SHA-256: " + "b".repeat(64))));
  assert.equal(screen.queryByText("SHA-256: " + "a".repeat(64)), null);
  assert.equal(screen.queryByText("archived-source"), null);
});
test("same-name version options include distinct times and publication states in both selectors", async () => {
  reset();
  versions = Array.from({ length: 8 }, (_, index) => ({ ...versions[0],
    skill_version_id: `v${index + 1}`, version_label: "authoring-revise",
    created_at: `2026-10-09T18:${20 + index}:00`, is_published: index === 1,
    snapshot_digest: index === 7 ? null : `snapshot-${index}`,
  }));
  params.set("version_id", "v1");
  await mount();
  const current = screen.getByLabelText("当前版本") as HTMLSelectElement;
  const labels = Array.from(current.options, option => option.textContent || "");
  assert.equal(new Set(labels).size, 8);
  labels.forEach((label, index) => assert.equal(label,
    `authoring-revise · 2026/10/9 18:${20 + index} · ${index === 1 ? "当前发布" : index === 7 ? "草稿" : "历史发布"}`));
  assert.equal(current.value, "v1");
  await tab("版本");
  const comparison = screen.getByLabelText("对比版本") as HTMLSelectElement;
  const options = Array.from(comparison.options).filter(option => option.value);
  assert.equal(options.length, 6);
  assert.equal(new Set(options.map(option => option.textContent)).size, 6);
  for (const option of options) {
    assert.equal(option.textContent, labels[Number(option.value.slice(1)) - 1]);
    assert.match(option.textContent || "", /2026\/10\/9 18:\d{2} · (当前发布|历史发布)$/);
  }
  assert.ok(options.some(option => option.value === "v2" && option.textContent?.includes("当前发布")));
  assert.ok(screen.getByText("2026/10/9 18:20"));
  fireEvent.change(comparison, { target: { value: "v2" } });
  fireEvent.click(screen.getByRole("button", { name: "对比当前版本" }));
  await waitFor(() => assert.deepEqual(calls.find(call => call[0] === "compare"), ["compare", "s", "v2", "v1"]));
});
test("same-name versions saved within one minute remain distinguishable in both selectors", async () => {
  reset();
  versions.push({ ...versions[1], skill_version_id: "v3" });
  versions.forEach(item => { item.version_label = "authoring-revise"; item.created_at = "2026-10-09T18:20:00"; });
  await mount();
  await tab("版本");
  for (const label of ["当前版本", "对比版本"]) {
    const selector = screen.getByLabelText(label) as HTMLSelectElement;
    const options = Array.from(selector.options).filter(option => option.value);
    assert.equal(new Set(options.map(option => option.textContent)).size, options.length);
    for (const option of options) assert.match(option.textContent || "", /authoring-revise · 2026\/10\/9 18:20 · (当前发布|历史发布)/);
    assert.ok(options.find(option => option.value === "v2")?.textContent?.includes("v2"));
    assert.ok(options.find(option => option.value === "v3")?.textContent?.includes("v3"));
  }
});
test("version switching ignores late resource and run responses, resets page and preview", async () => {
  reset(); await mount(); let resolveOld: any;
  await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByText("正式-v1-1")));
  fireEvent.click(screen.getByRole("button", { name: "下一页" })); await waitFor(() => assert.ok(screen.queryByText("正式-v1-2")));
  runDelay = q => q.skill_version_id === "v1" ? new Promise(resolve => { resolveOld = resolve; }) : Promise.resolve(runs(q));
  fireEvent.click(screen.getByRole("button", { name: "上一页" })); await act(async () => {});
  select("v2"); await waitFor(() => assert.ok(screen.queryByText("正式-v2-1")));
  await act(async () => resolveOld(runs({ skill_version_id: "v1", page: 1 })));
  assert.equal(screen.queryByText("正式-v1-1"), null);
  await tab("能力文件"); let oldResource: any;
  resourceDelay = id => id === "v1" ? new Promise(resolve => { oldResource = resolve; }) : Promise.resolve(resource(id));
  // Flush each change and its immediate loading promises before polling the DOM.
  await act(async () => select("v1"));
  assert.equal(typeof oldResource, "function");
  await act(async () => select("v2"));
  await waitFor(() => assert.ok(screen.queryByText("SKILL.md")));
  await act(async () => oldResource(resource("v1")));
  fireEvent.click(screen.getByRole("button", { name: "查看" })); await waitFor(() => assert.ok(screen.queryByText("原文-v2")));
});
test("exact selected version is downloaded; unpublished directory has no false download", async () => {
  reset(); await mount(); select("v2"); await act(async () => {}); fireEvent.click(screen.getByRole("button", { name: "下载目录包" }));
  await waitFor(() => assert.deepEqual(calls.find(c => c[0] === "download"), ["download", "s", "v2"])); cleanup();
  reset(); versions[0].snapshot_digest = null; versions[0].is_published = false; params.set("version_id", "v1"); await mount();
  assert.equal(screen.getByRole("button", { name: "下载目录包" }).disabled, true);
});
test("professional edit is exact-version and route/role/flag aware", async () => {
  reset(); editorOverride = { editor_kind: 'form', editor_url: '/skill-studio/create?skill_id=s&version_id=v1' };
  await mount(); assert.match(screen.getByRole("link", { name: "继续编辑" }).getAttribute("href"), /^\/skill-studio\/create\?skill_id=s&version_id=v1&returnTo=/);
  assert.equal(screen.getByRole('link', { name: '继续编辑' }).title, '创建能力表单');
  cleanup(); reset(); role = 'member'; await mount();
  assert.match(screen.getByRole('link', { name: '继续编辑' }).getAttribute('href'), /^\/skill-studio\/create\?skill_id=s&version_id=v1&returnTo=/);
  cleanup(); reset(); role = "member"; detail.skill_category = "workflow"; await mount(); assert.ok(screen.getByRole("link", { name: "专业编辑" }));
  for (const [nextRole, flag] of [["viewer", true], ["admin", false]] as const) {
    cleanup(); reset(); role = nextRole; enabled = flag; await mount(); assert.equal(screen.queryByRole("link", { name: "继续编辑" }), null);
  }
});

test("non-form capabilities explain why online editing is unavailable", async () => {
  reset(); editorOverride = { editor_kind: 'none', editor_url: null, blocked_reason: 'non_form_authoring_unsupported' };
  await mount();
  assert.equal(screen.queryByRole('link', { name: '继续编辑' }), null);
  assert.ok(screen.getByText('这个能力不是用创建页做的，暂不支持在线编辑'));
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
  await mount();
  assert.equal(screen.queryByRole('tab', { name: '目录文件' }), null);
  assert.equal(screen.queryByRole('tab', { name: '随附资料' }), null);
  const tree = screen.getByRole('list', { name: '能力资源目录' });
  assert.match(tree.textContent, /能力名称.*v1/);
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
  assert.ok(screen.getByText('索引：成功 · 可读'));
  assert.ok(screen.getByText('无权查看'));
  assert.equal(screen.queryByText('不应出现的标题'), null);
  assert.equal(tree.innerHTML.includes('secret-file'), false);
  const row = guide.closest('li')!;
  fireEvent.click(row.querySelector('button')!);
  await waitFor(() => assert.ok(screen.queryByText('参考正文')));
  fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
  fireEvent.click(screen.getByRole('button', { name: '下载目录包' }));
  await waitFor(() => assert.ok(calls.some(c => c[0] === 'download' && c[2] === 'v1')));
});

test('empty sample group is collapsed and version attachments stay in the tree', async () => {
  reset(); noFiles = true;
  resourceDelay = async id => ({ ...resource(id), groups: [...resource(id).groups,
    { kind: 'attached_file', items: [{ resource_id: 'f', file_id: 'f', title: '随附模板', actions: { read: { state: 'ready' }, preview: { state: 'ready' } } }] },
  ] });
  await mount();
  assert.equal(screen.getByText('样例文件（0）').closest('details')?.open, false);
  assert.ok(screen.getByText('随附资料（1）'));
  assert.equal(screen.getByRole('link', { name: '查看资料' }).getAttribute('href'), '/library?file_id=f');
});

test('viewers see user instructions without fetching technical resources', async () => {
  reset(); role = 'viewer'; detail.owner_user_id = 'other';
  await act(async () => { render(<SkillDetailPage />); });
  assert.ok(screen.getByText('使用说明示例'));
  assert.ok(screen.getByText('检查材料（必填）'));
  assert.equal(screen.queryByRole('list', { name: '能力资源目录' }), null);
  assert.equal(calls.some(call => call[0] === 'resources'), false);
  assert.equal(screen.queryByRole('button', { name: '下载目录包' }), null);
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
    assert.equal(screen.queryByRole('link', {name: '打开运行页'}), null);
  } else {
    assert.ok(screen.getByText('本次输入文字（必填）'));
    assert.ok(screen.getByRole('link', {name: '打开运行页'}));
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
  assert.equal(screen.queryByRole('link', { name: '打开运行页' }), null);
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
  await mount(); assert.ok(screen.getByText('这个能力由「内容发布」统一管理。请在最初创建它的平台修改，再发布新版。'));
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
  assert.equal(screen.queryByRole("button", { name: "查看" }), null); assert.equal(screen.queryByRole("button", { name: "下载目录包" }), null);
  runDelay = async () => { throw new Error("没有运行记录访问权限"); }; await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByRole("alert")));
});
test("versions use table, switch files, and compare the two exact published snapshots", async () => {
  reset(); await mount(); await tab("版本"); assert.ok(screen.getByRole("table"));
  fireEvent.change(screen.getByLabelText("对比版本"), { target: { value: "v2" } }); fireEvent.click(screen.getByRole("button", { name: "对比当前版本" }));
  await waitFor(() => assert.deepEqual(calls.find(c => c[0] === "compare"), ["compare", "s", "v2", "v1"]));
});
test("production requests filter exact IDs with pagination and result links preserve return", async () => {
  reset(); params.set("return_to", "/my-skills?relation=created"); await mount(); await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByText("正式-v1-1")));
  assert.deepEqual(calls.find(c => c[0] === "runs")[1], { skill_id: "s", skill_version_id: "v1", page: 1, page_size: 10 });
  assert.equal(new URL(screen.getByRole("link", { name: "查看结果" }).getAttribute("href"), "http://localhost").searchParams.get("returnTo"), "/skills/s?version_id=v1&returnTo=%2Fmy-skills%3Frelation%3Dcreated");
  assert.equal(new URL(screen.getByRole("link", { name: "继续编辑" }).getAttribute("href"), "http://localhost").searchParams.get("returnTo"), "/skills/s?version_id=v1&returnTo=%2Fmy-skills%3Frelation%3Dcreated");
  assert.equal(screen.getByRole("link", { name: "能力" }).getAttribute("href"), "/my-skills?relation=created");
});
test("trial is separate, exact, owner-bound and renders the persisted failure", async () => {
  reset(); await mount(); await tab("运行记录"); await tab("发布前试跑"); fireEvent.click(await screen.findByRole("button", {name:"查看这次试跑"})); await waitFor(() => assert.ok(screen.queryByText("试跑原结果"))); assert.ok(screen.getByText("运行失败：缺少输入"));
  select("v2"); await waitFor(() => assert.ok(screen.queryByText("暂无可查看的发布前试跑"))); assert.equal(screen.queryByText("试跑原结果"), null);
});
test("trial permission failure and missing files are explicit empty states", async () => {
  reset(); noFiles = true;
  let resolveFiles!: (value: any) => void;
  const filesReady = new Promise(resolve => { resolveFiles = resolve; });
  resourceDelay = () => filesReady;
  let rejectPreview!: (error: Error) => void;
  const previewReady = new Promise((_resolve, reject) => { rejectPreview = reject; });
  previewDelay = () => previewReady;
  await mount();
  assert.equal(screen.getByRole("status").textContent, "正在加载文件…");
  assert.equal(screen.queryByText("暂时没有可查看的文件"), null);
  assert.deepEqual(calls.find(call => call[0] === "resources"), ["resources", "v1"]);
  await act(async () => resolveFiles(resource("v1")));
  assert.ok(screen.getByText("暂时没有可查看的文件"));
  await tab("运行记录"); await tab("发布前试跑");
  fireEvent.click(await screen.findByRole("button", {name:"查看这次试跑"}));
  assert.deepEqual(calls.find(call => call[0] === "preview"), ["preview", "preview"]);
  await act(async () => rejectPreview(new Error("403")));
  assert.match(screen.getByRole("alert").textContent || "", /没有访问权限/);
  assert.equal(screen.queryByText("试跑原结果"), null);
});
test("invalid version and detail load failure never substitute a different version", async () => {
  reset(); params.set("version_id", "foreign"); render(<SkillDetailPage />); await waitFor(() => assert.match(screen.getByRole("alert").textContent, /找不到所选版本/)); assert.equal(calls.length, 0);
  cleanup(); reset(); failure = new Error("能力不存在"); render(<SkillDetailPage />); await waitFor(() => assert.match(screen.getByRole("alert").textContent, /能力不存在/));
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
  assert.equal(screen.getAllByRole("link", { name: /新建能力/ }).length, 1);
  assert.equal(screen.getByRole("link", { name: /新建能力/ }).getAttribute("href"), "/skill-studio/create?returnTo=%2Fskill-studio");
  assert.equal(screen.queryByRole("link", { name: "专业模式" }), null);
  assert.equal(screen.queryByRole("link", { name: /创建流程/ }), null);
  assert.equal(screen.getByRole("link", { name: "导入已有能力" }).getAttribute("href"), "/skill-studio/import");
  assert.ok(screen.getByRole("heading", { name: "继续最近工作" }));
});

test("empty production records are explicit and do not offer fabricated results", async () => {
  reset(); runDelay = async () => ({ items: [], total: 0, page: 1, page_size: 10 }); await mount();
  await tab("运行记录"); await waitFor(() => assert.ok(screen.queryByText("暂无可查看的运行记录")));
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
  await mount();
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
  await mount();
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
    assert.equal(screen.queryByRole('button', {name:'生成批量草稿'}), null);
  }
});

test('workflow detail uses fixed display, exact trial and unchanged exact formal history', async () => {
  reset(); detail.skill_category='workflow';versions[0].workflow_cards_display_snapshot={steps:[{step_id:'a',label:'旧业务步骤',skill_name:'固定子能力',skill_id:'child',skill_version_id:'child-old',version_label:'旧固定版',node_map:{container:'call',skill:'call',extracts:[],merge:null}}]};
  await mount();assert.ok(screen.getByText(/child-old/));
  assert.equal(new URL(screen.getByRole('link',{name:'运行已发布能力'}).getAttribute('href'),'http://localhost').searchParams.get('skill_version_id'),'v1');
  await tab('运行记录');await waitFor(()=>assert.ok(screen.queryByText('正式-v1-1')));
  await tab('发布前试跑');await waitFor(()=>assert.ok(screen.queryByRole('button',{name:'查看这次试跑'})));
  assert.deepEqual(calls.find(c=>c[0]==='workflow-trials'),['workflow-trials','s','v1']);
  fireEvent.click(screen.getByRole('button',{name:'查看这次试跑'}));await waitFor(()=>assert.ok(screen.queryByText('试跑原结果')));
  select('v2');await waitFor(()=>assert.ok(calls.find(c=>c[0]==='workflow-trials'&&c[2]==='v2')));
  assert.equal(screen.queryByText('试跑原结果'),null);assert.equal(screen.queryByText(/child-old/),null);
  assert.equal(screen.queryByRole('link',{name:'运行已发布能力'}),null);
});
test('workflow public reader gets minimal fixed dependency display without private trials',async()=>{
  reset();role='viewer';detail.skill_category='workflow';versions[0].workflow_cards_display_snapshot={steps:[{step_id:'a',label:'可公开步骤',skill_name:'公开能力名',skill_id:'child',skill_version_id:'fixed-old',version_label:'固定版',node_map:{container:'c',skill:'c',merge:null,extracts:[]}}]};
  await mount();assert.ok(screen.getByText(/fixed-old/));await tab('运行记录');await tab('发布前试跑');
  assert.equal(calls.some(c=>c[0]==='workflow-trials'||c[0]==='preview'),false);assert.ok(screen.getByText('暂无可查看的发布前试跑'));
});
test('workflow trial wrong version is refused without borrowing another result',async()=>{
  reset();detail.skill_category='workflow';trialVersion='v2';await mount();await tab('运行记录');await tab('发布前试跑');
  await waitFor(()=>assert.ok(screen.queryByRole('button',{name:'查看这次试跑'})));fireEvent.click(screen.getByRole('button',{name:'查看这次试跑'}));
  await waitFor(()=>assert.ok(screen.queryByRole('alert')));assert.equal(screen.queryByText('试跑原结果'),null);
});

test('real general-category workflow defaults to readonly steps and reads durable trial without form pointer',async()=>{
  reset();detail.skill_category='general';detail.skill_kind='workflow';noFiles=true;
  versions[0].authoring_meta={};
  versions[0].workflow_cards_display_snapshot={steps:[{step_id:'a',label:'说明书禁忌要点摘录',skill_name:'固定子能力',skill_id:'child',skill_version_id:'child-v1',version_label:'固定旧版',node_map:{container:'call',skill:'call',extracts:[],merge:null}}]};
  await mount();
  assert.ok(screen.getByRole('tab',{name:'流程步骤'}));
  assert.equal(screen.getByRole('tab',{name:'流程步骤'}).getAttribute('data-state'),'active');
  assert.ok(screen.getByText(/说明书禁忌要点摘录/));assert.ok(screen.getByText(/child-v1/));
  assert.equal(screen.queryByText('暂时没有可查看的文件'),null);
  assert.equal(calls.some(c=>c[0]==='resources'),false);
  assert.equal(new URL(screen.getByRole('link',{name:'运行已发布能力'}).getAttribute('href'),'http://localhost').searchParams.get('skill_version_id'),'v1');
  runDelay=async()=>({items:[{run_id:'pinned',display_title:'流程对话运行',status:'success',created_at:'2026-10-10'}],total:1});
  await tab('运行记录');await waitFor(()=>assert.ok(screen.queryByText('流程对话运行')));
  assert.match(screen.getByRole('link',{name:'查看结果'}).getAttribute('href'),/^\/skill-runs\/pinned\?/);
  await tab('发布前试跑');await waitFor(()=>assert.ok(screen.queryByRole('button',{name:'查看这次试跑'})));
  assert.deepEqual(calls.find(c=>c[0]==='workflow-trials'),['workflow-trials','s','v1']);
  assert.match(screen.getByText(/这里只显示当前精确版本/).textContent,/试跑/);
  fireEvent.click(screen.getByRole('button',{name:'查看这次试跑'}));await waitFor(()=>assert.ok(screen.queryByText('试跑原结果')));
});

test('general-category workflow public reader sees steps but never private studio history',async()=>{
  reset();role='viewer';detail.skill_category='general';detail.skill_kind='workflow';
  versions[0].workflow_cards_display_snapshot={steps:[{step_id:'a',label:'公开步骤',skill_name:'能力名',skill_id:'child',skill_version_id:'fixed',version_label:'固定版',node_map:{container:'call',skill:'call',extracts:[],merge:null}}]};
  await mount();assert.ok(screen.getByText(/公开步骤/));await tab('运行记录');await tab('发布前试跑');
  assert.equal(calls.some(c=>c[0]==='workflow-trials'||c[0]==='preview'),false);
});

test('workflow trial access failure is explicit without borrowing a result',async()=>{
  reset();detail.skill_category='general';detail.skill_kind='workflow';trialFailure=true;
  await mount();await tab('运行记录');await tab('发布前试跑');
  await waitFor(()=>assert.ok(screen.queryByRole('button',{name:'查看这次试跑'})));
  fireEvent.click(screen.getByRole('button',{name:'查看这次试跑'}));await waitFor(()=>assert.match(screen.getByRole('alert').textContent,/没有访问权限/));
  assert.equal(screen.queryByText('试跑原结果'),null);
});

test("F07 viewer may read published details but cannot launch any shell", async () => {
  for (const shell of ['run', 'chat', 'case']) {
    reset(); role = 'viewer'; detail.preferred_entry_shell = shell;
    await mount(); assert.equal(!!screen.queryByRole('link', { name: '运行已发布能力' }), false);
    assert.ok(screen.getByText('当前账号只能查看，不能运行能力。')); cleanup();
  }
});

test('release settings switch and rollback use the selected exact version', async () => {
  reset(); versions.forEach(v => v.version_label = '同名版本'); versions[0].default_agent_auto_select_eligible = true; await mount();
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
  cleanup(); reset(); await act(async()=>render(<SkillDetailPage readOnly/>));assert.equal(screen.queryByRole('checkbox',{name:'对话自动选用'}),null);
});
test('rollback refusal keeps the current release and explains missing reference snapshot',async()=>{
  reset();await mount();await act(async()=>select('v2'));window.confirm=()=>true;
  assert.ok(screen.getByText(/回滚会同时恢复该版的依据资料/));
  failure=new Error('无可验证资料快照：请基于该版创建草稿、确认资料并重新试跑发布');
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'回滚到此版本'})));
  assert.ok(screen.getByRole('alert').textContent.includes('无可验证资料快照'));
  assert.equal(versions.find(v=>v.is_published).skill_version_id,'v1');
});

test("rule-only tab uses exact selected version and shows historical published date", async () => {
  reset(); versions = versions.map(v => ({...v,output_schema:{decision_rules:{schema_version:'decision/v1'}},published_at:'2026-10-29T00:00:00Z'}));
  await mount(); await tab('评分规则');
  assert.ok(screen.getByText('评分规则-v1')); assert.deepEqual(calls.filter(c => c[0]==='decision'),[['decision','v1']]);
  await act(async () => select('v2'));
  assert.ok(screen.getByText('评分规则-v2')); assert.ok(screen.getByText('正在查看历史版本，现在使用的是 2026-10-29 发布的版本'));
  assert.equal(screen.queryByText('评分规则-v1'),null); assert.ok(screen.getByRole('link',{name:'继续编辑'}));
});

test("ordinary skills have no scoring-rules tab", async () => {
  reset(); await mount(); assert.equal(screen.queryByRole('tab',{name:'评分规则'}),null);
});

test('trial entry forwards the persisted author result to the unified renderer', async()=>{
 reset();trialView={fields:[{value:'技能详情作者视图'}]};await mount();await tab('运行记录');await tab('发布前试跑');
 fireEvent.click(await screen.findByRole('button',{name:'查看这次试跑'}));
 await screen.findByText('统一作者结果：技能详情作者视图');
});

test("admin archives and restores a trial through its version history", async () => {
  reset();
  await mount();
  await tab("运行记录");
  await tab("发布前试跑");
  fireEvent.click(await screen.findByRole("button", { name: "归档" }));
  await waitFor(() => assert.ok(!screen.queryByRole("button", { name: "查看这次试跑" })));
  assert.deepEqual(calls.filter(c => c[0] === "archive"), [["archive", "preview", true]]);
  fireEvent.change(screen.getByRole("combobox", { name: "归档状态" }), { target: { value: "archived" } });
  fireEvent.click(await screen.findByRole("button", { name: "恢复" }));
  await waitFor(() => assert.ok(!screen.queryByRole("button", { name: "恢复" })));
  assert.deepEqual(calls.filter(c => c[0] === "archive"), [["archive", "preview", true], ["archive", "preview", false]]);
});

test("member can read their trial without archive controls", async () => {
  reset();
  role = "member";
  await mount();
  await tab("运行记录");
  await tab("发布前试跑");
  assert.ok(await screen.findByRole("button", { name: "查看这次试跑" }));
  assert.equal(screen.queryByRole("combobox", { name: "归档状态" }), null);
  assert.equal(screen.queryByRole("button", { name: "归档" }), null);
});
