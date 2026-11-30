/**
 * 新建技能是唯一创建入口：旧书签、旧草稿、旧版本都落到新工作台或只读页，不报错、不白屏。
 * Run with: node --import tsx --test src/components/skill-studio/authoring-v3/AuthoringCreatePage.dom.test.tsx
 */
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<html><body></body></html>", { url: "http://localhost/skill-studio/create" });
for (const key of ["window", "document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "FocusEvent"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });
function mock(path: string, exports: unknown) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

class TestApiRequestError extends Error {
  constructor(readonly status: number, readonly error_code?: string) { super(error_code || String(status)); }
}
const drafts: Record<string, any> = {};
const created: any[] = [];
const reopened: any[] = [];
let reopenResult: any;
let listed: any[] = [];
const versionReads: string[] = [];
let versions: any[] = [];
mock("next/navigation", { useSearchParams: () => new URLSearchParams(window.location.search) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
mock("@/components/decision-rules/DecisionRulesView", { DecisionRulesView: ({ rules }: any) => <section>规则包只读 {rules.title}</section> });
mock("./NewAuthoringWorkspace", { NewAuthoringWorkspace: ({ initial, notice }: any) =>
  <div data-testid="workspace">新建技能工作台 {initial?.form_draft_id || "空白"}{notice ? ` · ${notice}` : ""}</div> });
mock("@/lib/api", {
  ApiRequestError: TestApiRequestError,
  getFeatureFlags: async () => ({ general_workflow_v2: true }),
  listSkillVersions: async (id: string) => { versionReads.push(id); return versions; },
  getAuthoringForm: async (id: string) => { if (!drafts[id]) throw new TestApiRequestError(404); return drafts[id]; },
  reopenAuthoringForm: async (request: any) => { reopened.push(request); if (reopenResult instanceof Error) throw reopenResult; return reopenResult; },
  createAuthoringWorkspace: async (id: string, adapter: string | null, form: any) => {
    created.push({ id, adapter, form });
    const draft = { form_draft_id: "new-ws", form, workspace: { adapter_key: adapter } };
    drafts["new-ws"] = draft;
    return draft;
  },
  listAuthoringForms: async () => ({ items: listed, total: listed.length, page: 1, page_size: 10 }),
});
const { render, cleanup, fireEvent, screen, waitFor } = require("@testing-library/react") as typeof import("@testing-library/react");
const { AuthoringCreatePage } = require("./AuthoringCreatePage") as typeof import("./AuthoringCreatePage");
const { ResumeFormsDialog } = require("./ResumeFormsDialog") as typeof import("./ResumeFormsDialog");
const { WRITING_WORKSPACE_KEY } = require("./writing-workspace-ui") as typeof import("./writing-workspace-ui");

const blankForm = { mode: "ability", processing: "material", name: "旧检查稿", purpose: "", input: "", checks: "", steps: "",
  output: "", basis: "", notes: "", assets: [], basis_file_ids: [] };
function open(query: string) {
  window.history.replaceState(null, "", `/skill-studio/create${query}`);
  return render(<AuthoringCreatePage />);
}
afterEach(() => {
  cleanup();
  for (const key of Object.keys(drafts)) delete drafts[key];
  created.length = 0; reopened.length = 0; reopenResult = undefined; listed = [];
  versionReads.length = 0; versions = [];
});

test("no parameters opens a blank 新建技能 without any old entry", () => {
  open("");
  assert.equal(screen.getByTestId("workspace").textContent, "新建技能工作台 空白");
});

for (const query of ["?entry=legacy", "?mode=workflow", "?retired=flow", "?workflow_context=old", "?skill_id=s1"]) {
  test(`old entry bookmark ${query} opens 新建技能 with one line of explanation`, () => {
    open(query);
    assert.match(screen.getByTestId("workspace").textContent || "", /旧创建入口已下线，已为你打开新的技能创建工作台/);
  });
}

test("a saved 新建技能 draft opens in the workspace", async () => {
  drafts.ws = { form_draft_id: "ws", form: blankForm, workspace: { adapter_key: "table-checking" } };
  open("?draft_id=ws");
  await waitFor(() => assert.equal(screen.getByTestId("workspace").textContent, "新建技能工作台 ws"));
});

test("an old draft is read-only and its original words start a 新建技能 draft", async () => {
  drafts.old = { form_draft_id: "old", legacy_authoring_read_only: true, form: { ...blankForm,
    basis_file_ids: ["ref-1"], authoring_entry: { original_text: "逐行核对合成处方的剂量。", route: "table" } } };
  open("?draft_id=old&entry=legacy&returnTo=%2Fmy-skills");
  await waitFor(() => screen.getByText("逐行核对合成处方的剂量。"));
  assert.ok(screen.getByRole("note").textContent?.includes("已不再支持继续编辑"));
  assert.equal(document.querySelectorAll("textarea, input").length, 0);
  fireEvent.click(screen.getByRole("button", { name: "带原话去新建" }));
  await waitFor(() => assert.equal(screen.getByTestId("workspace").textContent, "新建技能工作台 new-ws"));
  assert.equal(created.length, 1);
  assert.equal(created[0].adapter, null);
  assert.deepEqual(created[0].form.authoring_entry, { original_text: "逐行核对合成处方的剂量。", route: null });
  assert.deepEqual(created[0].form.basis_file_ids, ["ref-1"]);
  const url = new URL(window.location.href);
  assert.equal(url.searchParams.get("draft_id"), "new-ws");
  assert.equal(url.searchParams.get("entry"), null);
});

test("an old seven-column draft and an old questionnaire show every written word", async () => {
  drafts.cols = { form_draft_id: "cols", legacy_authoring_read_only: true, form: { ...blankForm, purpose: "核对合成病历", output: "列出问题" } };
  drafts.quest = { form_draft_id: "quest", legacy_authoring_read_only: true, form: { ...blankForm,
    authoring_questions: { schema_version: "authoring_questions/v3", original_requirement: "合成问卷原话" } } };
  const page = open("?draft_id=cols");
  await waitFor(() => screen.getByText(/用途 · 什么时候用\s+核对合成病历\s+输出要求\s+列出问题/));
  page.unmount();
  open("?draft_id=quest");
  await waitFor(() => screen.getByText("合成问卷原话"));
});

test("an old flow draft shows its plan words and steps", async () => {
  drafts.flow = { form_draft_id: "flow", legacy_authoring_read_only: true, form: { mode: "workflow", name: "旧流程",
    purpose: "", input: "", checks: "", steps: "", output: "", basis: "", notes: "", assets: [], basis_file_ids: [],
    cards: { steps: [{ description: "先读病历" }, { description: "再写摘要" }] } } };
  open("?draft_id=flow");
  await waitFor(() => screen.getByText(/步骤\s+1\. 先读病历\s+2\. 再写摘要/));
});

test("an old rule-package draft shows its rules read-only", async () => {
  drafts.rules = { form_draft_id: "rules", legacy_authoring_read_only: true, form: { ...blankForm, purpose: "按评分表评价",
    decision: { schema_version: "decision/v1", title: "合成评分表", inputs: [], calculations: [], checks: [], manual: [], conclusion: {} } } };
  open("?draft_id=rules");
  await waitFor(() => screen.getByText("规则包只读 合成评分表"));
});

test("an old writing draft copies its words and section plan to the writing workspace", async () => {
  const suggestion = { writing_sections: [{ title: "用药小结", source_quotes: ["写小结"] }] };
  drafts.writing = { form_draft_id: "writing", legacy_writing_read_only: true, form: { ...blankForm, processing: "encounter",
    author_shape: { sections: [{ key: "s1", title: "用药小结" }] }, writing_section_source_priorities: { s1: ["医嘱"] },
    authoring_entry: { original_text: "写小结", route: "encounter", suggestion } } };
  open("?draft_id=writing");
  fireEvent.click(await screen.findByRole("button", { name: "复制原话去新建报告" }));
  await waitFor(() => assert.equal(created.length, 1));
  assert.equal(created[0].adapter, WRITING_WORKSPACE_KEY);
  assert.equal(created[0].form.processing, "encounter");
  assert.deepEqual(created[0].form.authoring_entry.suggestion.writing_sections[0].priority_sources, ["医嘱"]);
});

test("a version made in 新建技能 reopens its draft; an old version opens its words read-only", async () => {
  reopenResult = { form_draft_id: "root", form: blankForm, workspace: { adapter_key: "document-file" } };
  const page = open("?skill_id=s1&version_id=v1");
  await waitFor(() => assert.equal(screen.getByTestId("workspace").textContent, "新建技能工作台 root"));
  assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "root");
  assert.equal(new URL(window.location.href).searchParams.get("skill_id"), null);
  page.unmount();
  reopenResult = { form_draft_id: "old-source", legacy_authoring_read_only: true,
    form: { ...blankForm, authoring_entry: { original_text: "旧版本的原话", route: "material" } } };
  const old = open("?skill_id=s2&version_id=v2");
  await waitFor(() => screen.getByText("旧版本的原话"));
  assert.ok(screen.getByRole("button", { name: "带原话去新建" }));
  old.unmount();
  reopenResult = new TestApiRequestError(409, "form_version_source_unavailable");
  open("?skill_id=s4&version_id=v4");
  await waitFor(() => screen.getByText(/这个版本是用旧方式创建的，已不能在这里修改；已发布的照常运行/));
  assert.equal(screen.getByRole("link", { name: "查看技能详情" }).getAttribute("href"), "/skills/s4");
  cleanup();
  reopenResult = new TestApiRequestError(409, "imported_read_only");
  open("?skill_id=s3&version_id=v3");
  await waitFor(() => screen.getByText(/导入的技能正文只读；要修改，请重新导入新包/));
  assert.equal(screen.getByRole("link", { name: "前往技能详情试跑并发布" }).getAttribute("href"), "/skills/s3?version_id=v3#imported-trial");
});

test("a draft that cannot be read says so and can be reloaded", async () => {
  open("?draft_id=missing");
  await waitFor(() => screen.getByText("找不到这份草稿，可能已删除或不属于你。"));
  drafts.missing = { form_draft_id: "missing", form: blankForm, workspace: { adapter_key: "document-file" } };
  fireEvent.click(screen.getByRole("button", { name: "重新加载" }));
  await waitFor(() => assert.equal(screen.getByTestId("workspace").textContent, "新建技能工作台 missing"));
});

test("a shared workflow bookmark reads the exact version without reopening an author draft", async () => {
  reopenResult = new TestApiRequestError(404);
  versions = [
    { skill_version_id: "latest", is_published: true, compiled_dsl: { format: "general_workflow_v2", nodes: [{ id: "step", label: "新版步骤" }] } },
    { skill_version_id: "requested", is_published: true, compiled_dsl: { format: "general_workflow_v2", nodes: [{ id: "step", label: "书签指向的步骤" }] } },
  ];
  open("?mode=workflow&skill_id=shared&version_id=requested");
  assert.ok(await screen.findByText(/书签指向的步骤/));
  assert.equal(screen.queryByText(/新版步骤/), null);
  assert.ok(versionReads.length > 0 && versionReads.every(id => id === "shared"));
  assert.deepEqual(reopened, []);
});

test("the resume list marks drafts made the old way as read-only", async () => {
  listed = [
    { form_draft_id: "a", name: "新草稿", workspace_entry: "table-checking", updated_at: "2026-11-30T00:00:00Z" },
    { form_draft_id: "b", name: "旧草稿", updated_at: "2026-11-01T00:00:00Z" },
  ];
  const picked: string[] = [];
  render(<ResumeFormsDialog open onClose={() => undefined} onSelect={id => picked.push(id)} />);
  const old = await screen.findByRole("button", { name: /旧草稿 · 旧草稿（只读）/ });
  const fresh = screen.getByRole("button", { name: /^新草稿/ });
  assert.ok(!fresh.textContent?.includes("只读"));
  fireEvent.click(old);
  assert.deepEqual(picked, ["b"]);
});
