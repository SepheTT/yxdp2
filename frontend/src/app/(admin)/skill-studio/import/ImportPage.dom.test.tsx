/**
 * 导入完成页：技能打开这一版的试跑并发布，流程进只读历史。
 * Run with: npx tsx "src/app/(admin)/skill-studio/import/ImportPage.dom.test.tsx"
 */
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio/import", pretendToBeVisual: true });
for (const key of ["self", "window", "document", "navigator", "HTMLElement", "HTMLInputElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "FocusEvent"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });
globalThis.fetch = async () => { throw new Error("Unexpected real fetch in import page DOM test"); };

function mock(path: string, exports: unknown) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}
let packFormat = "prompt_md";
const api = require("@/lib/api") as typeof import("@/lib/api");
mock("@/lib/api", { ...api,
  importRemoteSkillPackage: async () => ({ package: { package_id: "pkg-one", compatibility_status: "compatible" }, ability_kind: packFormat === "general_workflow_v2" ? "workflow" : "skill", already_staged: false }),
  materializeSkillPackage: async () => ({ package_id: "pkg-one", skill_id: "skill one", version_id: "version/1", pack_format: packFormat }),
});
mock("sonner", { toast: { success: () => undefined, error: () => undefined } });
mock("@/components/layout/header", { Header: () => <header>现有页头</header> });
mock("@/components/skill-studio/import/ImportDetectionReport", { ImportDetectionReport: () => <p>检测报告</p> });
mock("@/components/skill-studio/import/ImportSourcePicker", { ImportSourcePicker: (props: any) =>
  <button onClick={() => { props.onModeChange("remote"); props.onRemoteUrlChange("https://github.com/example/skill"); }}>填入网址</button> });
const { render, cleanup, fireEvent, screen } = require("@testing-library/react") as typeof import("@testing-library/react");
const { default: ImportPage } = require("./page") as typeof import("./page");
async function settle() { await React.act(async () => { await Promise.resolve(); await Promise.resolve(); }); }
async function click(name: string) { fireEvent.click(screen.getByRole("button", { name })); await settle(); }
afterEach(() => { cleanup(); packFormat = "prompt_md"; });

async function importToCompletion() {
  render(<ImportPage />); await settle();
  await click("填入网址"); await click("检测能力包"); await click("确认并创建个人草稿");
  const label = packFormat === "general_workflow_v2" ? "查看导入的能力" : "前往试跑并发布";
  return screen.getByRole("link", { name: label }).getAttribute("href");
}

test("imported skill opens trial and publish on its exact version", async () => {
  assert.equal(await importToCompletion(), "/skills/skill%20one?version_id=version%2F1#imported-trial");
  assert.ok(screen.getByText(/导入的正文只读，要修改请重新导入新包/));
});

test("imported workflow opens the read-only flow history", async () => {
  packFormat = "general_workflow_v2";
  assert.equal(await importToCompletion(), "/skill-studio/flow/skill one?format=general_workflow_v2&version_id=version/1");
});
