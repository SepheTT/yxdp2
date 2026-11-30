import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

// The old flow canvas retired: /skill-studio/flow/[skillId] shows published steps read-only.
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio/flow/flow-1?version_id=v2" });
for (const key of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent"] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
globalThis.fetch = async () => { throw new Error("Unexpected live fetch"); };
function mock(path: string, exports: unknown) { const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never; }
let flagOn = true;
const versions = [
  { skill_version_id: "v2", version_label: "第二版", is_published: 1, created_at: "2026-11-01", release_note: "上线",
    compiled_dsl: { format: "general_workflow_v2", nodes: [{ id: "a", label: "逐份检查" }, { id: "b", label: "汇总问题" }] } },
  { skill_version_id: "draft", version_label: "草稿", is_published: 0, compiled_dsl: { format: "general_workflow_v2", nodes: [] } },
  // Publishing V2 cleared V1's is_published; a V1 bookmark must still show V1.
  { skill_version_id: "v1", version_label: "第一版", is_published: 0, created_at: "2026-10-01",
    compiled_dsl: { format: "general_workflow_v2", nodes: [{ id: "x", label: "旧版只读一份" }] } },
  { skill_version_id: "old-format", version_label: "旧格式", is_published: 0, compiled_dsl: { format: "general_workflow_v1", nodes: [] } },
];
mock("@/lib/api", { getFeatureFlags: async () => ({ general_workflow_v2: flagOn }), listSkillVersions: async () => versions,
  getBatchCheckReadiness: async () => ({ ready: true }), createRecordBatchDraft: async () => ({}) });
mock("next/navigation", { useSearchParams: () => new URL(window.location.href).searchParams });
mock("next/link", { __esModule: true, default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
const { render, screen, cleanup, waitFor } = require("@testing-library/react");
const { WorkflowEditorPage } = require("./WorkflowEditorPage");
afterEach(() => { cleanup(); flagOn = true; window.history.replaceState(null, "", "/skill-studio/flow/flow-1?version_id=v2"); });
function open(versionId: string) { window.history.replaceState(null, "", `/skill-studio/flow/flow-1?version_id=${versionId}`); }

test("an old flow link opens published steps read-only with a way to create anew", async () => {
  render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText("旧的流程编辑页已停用，已发布的流程照常运行。")));
  assert.ok(await screen.findByText("1. 逐份检查")); assert.ok(screen.getByText("2. 汇总问题"));
  assert.equal(screen.queryByText("草稿"), null, "unpublished drafts are not offered");
  assert.equal(screen.getByRole("link", { name: "新建技能" }).getAttribute("href"), "/skill-studio/create");
  assert.equal(screen.getByRole("link", { name: "查看技能详情" }).getAttribute("href"), "/skills/flow-1");
  assert.equal(screen.queryAllByRole("button").length, 0, "nothing on the page edits, tests or publishes");
});
test("with the flow runtime off, the page keeps the frozen-runtime notice", async () => {
  flagOn = false;
  render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText(/新版流程当前未开放/)));
  assert.equal(screen.queryByRole("link", { name: "新建技能" }), null);
});
test("a bookmark of V1 shows V1's steps after V2 became the published version", async () => {
  open("v1"); render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText("1. 旧版只读一份")));
  assert.equal(screen.queryByText("1. 逐份检查"), null, "the current V2 steps are not shown for a V1 link");
  assert.ok(screen.getByText("这是你打开的历史版本，不是当前发布的版本。"));
  assert.ok(screen.getByText("第一版"));
});
test("a missing or old-format requested version gets a note about that version", async () => {
  open("gone"); render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText(/你打开的这个流程版本已找不到/)));
  cleanup(); open("old-format"); render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText(/你打开的这个流程版本是旧格式/)));
  assert.equal(screen.queryByText("1. 逐份检查"), null);
});
test("查看批量设置 keeps the batch entry's exact version and opens that version read-only", async () => {
  const { RecordBatchStatus } = require("@/components/skills/RecordBatchDraft");
  // The entry's editor_url as the backend issues it (_editor_contract) for the wrapper's version V1.
  const settingsHref = "/skill-studio/flow/flow-1?format=general_workflow_v2&from=general_authoring&version_id=v1";
  render(<RecordBatchStatus skillId="single" versionId="single-v1" settingsHref={settingsHref} />);
  const link = await waitFor(() => screen.getByRole("link", { name: "查看批量设置" }));
  const target = new URL(link.getAttribute("href"), "http://localhost");
  assert.equal(target.searchParams.get("version_id"), "v1");
  cleanup(); window.history.replaceState(null, "", target.pathname + target.search);
  render(<WorkflowEditorPage skillId="flow-1" />);
  await waitFor(() => assert.ok(screen.getByText("1. 旧版只读一份")));
});
