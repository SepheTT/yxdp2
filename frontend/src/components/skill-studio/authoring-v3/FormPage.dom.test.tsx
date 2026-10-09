import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormPrepared, LibraryFile } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/skill-studio/create", pretendToBeVisual: true });
for (const key of ["window", "document", "navigator", "HTMLElement", "HTMLInputElement", "HTMLTextAreaElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "FocusEvent", "localStorage"] as const) {
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });
Object.assign(globalThis, { requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window), cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window) });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
dom.window.HTMLElement.prototype.scrollIntoView = () => undefined;
dom.window.HTMLElement.prototype.hasPointerCapture = () => false;
dom.window.HTMLElement.prototype.setPointerCapture = () => undefined;
dom.window.HTMLElement.prototype.releasePointerCapture = () => undefined;
// Radix Dialog/Select carry separate focus-scope versions in the shared deps.
// jsdom cannot arbitrate their nested focus traps; keyboard/focus QA is browser-owned.
dom.window.HTMLElement.prototype.focus = () => undefined;
dom.window.confirm = () => true;
// No test can silently contact a service or model.
globalThis.fetch = async () => { throw new Error("Unexpected real fetch in PR3 DOM tests"); };

const api = require("@/lib/api") as typeof import("@/lib/api");
const { emptyForm, sections, assetRoles, assetPath } = require("./form-content") as typeof import("./form-content");
const calls: { name: string; args: any[] }[] = [];
let stored = draft();
let saveError: Error | null = null;
let loadError: Error | null = null;
let delayedSave: (() => Promise<AuthoringFormDraft>) | null = null;
let delayedPrepare: (() => Promise<AuthoringFormPrepared>) | null = null;
let prepareResult: AuthoringFormPrepared | null = null;
let pickerProps: any;
function clone<T>(value: T): T { return JSON.parse(JSON.stringify(value)); }
function draft(form: AbilityAuthoringFormInput = { ...emptyForm }): AuthoringFormDraft {
  return { form_draft_id: "draft-one", schema_version: "authoring_form_v1", revision: 0, state: "editing",
    created_at: "2026-10-09T00:00:00Z", updated_at: "2026-10-09T00:00:00Z", form: clone(form) };
}
function file(id: string, name = `${id}.md`): LibraryFile {
  return { file_id: id, original_name: name, availability_state: "ready", doc_id: `doc-${id}`, is_searchable: true,
    parse_status: "completed", index_status: "completed", lifecycle_status: "active" } as LibraryFile;
}
function prepared(): AuthoringFormPrepared {
  return { source_revision: stored.revision, prepared_hash: "server-hash", checks_review_hash: "checks-hash",
    checks_status: stored.form.checks ? "organized" : "empty", checks: stored.form.checks ? [
      { check_id: "duplicate", label: "重复用药", instruction: "核对重复用药", source_quote: stored.form.checks, no_concern_basis_roles: ["object_original"] },
    ] : [], issues: [], preview: { body: "SERVER BODY\n" + stored.form.purpose, skill_md: "runtime_mode: deep_agent\nSERVER BODY\n" + stored.form.purpose,
      bundle_files: [{ path: "README.md", content: "server README" }] } };
}
function mock(path: string, exports: unknown) {
  const resolved = require.resolve(path);
  require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports } as never;
}
mock("@/lib/api", { ...api,
  createAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "create", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = draft(args[0].form); return clone(stored);
  },
  updateAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "update", args: clone(args) });
    if (saveError) throw saveError;
    if (delayedSave) return delayedSave();
    stored = { ...stored, revision: stored.revision + 1, form: clone(args[1].form), generation: undefined }; return clone(stored);
  },
  getAuthoringForm: async (...args: any[]) => { calls.push({ name: "get", args }); if (loadError) throw loadError; return clone(stored); },
  prepareAuthoringForm: async (...args: any[]) => {
    calls.push({ name: "prepare", args: clone(args) });
    if (delayedPrepare) return delayedPrepare();
    const result = clone(prepareResult || prepared());
    if (args[1].no_concern_reference_check_ids) result.checks.forEach(item => {
      item.no_concern_basis_roles = args[1].no_concern_reference_check_ids.includes(item.check_id)
        ? ["object_original", "reference_original"] : ["object_original"];
    });
    return result;
  },
  listAuthoringForms: async (...args: any[]) => { calls.push({ name: "list", args }); return { items: [stored], total: 1, page: 1, page_size: 10 }; },
  getLibraryFile: async (id: string) => file(id, id === "binary" ? "报告.xlsx" : id === "guide" ? "指南.pdf" : `${id}.md`),
  uploadLibraryFiles: async (...args: any[]) => { calls.push({ name: "upload", args }); return {
    files: [{ file_id: "uploaded", original_name: "sample.md" }], skipped: [], failed: [], summary: {},
  }; },
});
mock("@/components/layout/header", { Header: () => <header>现有页头</header> });
mock("@/components/skill-editor/EnhancedFilePicker", { __esModule: true, default: (props: any) => {
  pickerProps = props;
  return props.open ? <div role="dialog" aria-label="现有依据选择器"><button onClick={() => props.onConfirm([{ file: file("guide", "指南.pdf"), role: "reference" }])}>选定指南</button></div> : null;
} });
const { render, cleanup, fireEvent, screen, within } = require("@testing-library/react") as typeof import("@testing-library/react");
const { FormPage } = require("./FormPage") as typeof import("./FormPage");
const { AssetRoleDialog } = require("./AssetRoleDialog") as typeof import("./AssetRoleDialog");
async function settle() { await React.act(async () => { await Promise.resolve(); await Promise.resolve(); }); }
async function mount(saved = false) {
  window.history.replaceState(null, "", `/skill-studio/create${saved ? "?draft_id=draft-one" : ""}`);
  render(<FormPage />); await settle();
}
function input(key: string) { return document.getElementById(`form-${key}`) as HTMLTextAreaElement; }
function edit(key: string, value: string) { fireEvent.change(input(key), { target: { value } }); }
function button(label: string) { return screen.getByRole("button", { name: label }); }
async function click(label: string) { fireEvent.click(button(label)); await settle(); }
afterEach(() => {
  cleanup(); calls.length = 0; stored = draft(); saveError = null; loadError = null; delayedSave = null;
  delayedPrepare = null; prepareResult = null; dom.window.confirm = () => true;
});

test("seven raw fields round-trip exactly, only purpose/input/output are required", async () => {
  await mount();
  assert.equal(document.querySelectorAll("textarea").length, 7);
  const raw = "  原文\n\n```python\n  x = 1\n```\n  ";
  for (const section of sections) { edit(section.key, raw + section.key); assert.equal(input(section.key).getAttribute("aria-required"), String(section.required)); }
  await click("保存草稿");
  const sent = calls.find(call => call.name === "create")!.args[0].form;
  for (const section of sections) assert.equal(sent[section.key], raw + section.key);
  assert.ok(screen.getByText("已保存"));
  cleanup(); await mount(true);
  for (const section of sections) assert.equal(input(section.key).value, raw + section.key);
});
test("restored CRLF is sent unchanged when another field changes", async () => {
  const original = "  原文\r\n\r\n```\r\n x\r\n```\r\n ";
  stored = draft({ ...emptyForm, purpose: original });
  await mount(true); edit("input", "输入"); await click("保存草稿");
  assert.equal(calls.find(call => call.name === "update")!.args[1].form.purpose, original);
});
test("examples switch among three writing references without replacing the seven fields", async () => {
  await mount(); edit("purpose", "我自己的原文");
  await click("用途 · 什么时候用看例子");
  for (const title of ["病历用药梳理", "审核后出报告", "处方点评"]) {
    fireEvent.mouseDown(screen.getByRole("tab", { name: title })); fireEvent.click(screen.getByRole("tab", { name: title })); await settle();
    assert.equal(input("purpose").value, "我自己的原文");
  }
});
test("processing switch invalidates server preview and checklist confirmation", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mount(true);
  await click("整理检查项"); assert.ok(screen.getByText("1. 重复用药"));
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  assert.ok(screen.getByText(/本次核对已确认/));
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  assert.equal(screen.queryByText("1. 重复用药"), null); assert.equal(screen.queryByText(/本次核对已确认/), null);
  assert.ok(screen.getByText("待服务器确认正文和文件落点。"));
  await click("保存草稿"); assert.equal(calls.find(call => call.name === "update")!.args[1].form.processing, "material");
});
test("all three processing choices persist and record report choice is explicit", async () => {
  await mount();
  for (const title of ["表格逐行或分组", "一次住院病历", "一份材料"]) {
    fireEvent.click(screen.getByRole("radio", { name: new RegExp(title) })); await click("保存草稿");
  }
  assert.deepEqual(calls.filter(call => ["create", "update"].includes(call.name)).map(call => call.args.at(-1).form.processing), ["table", "encounter", "material"]);
  fireEvent.keyDown(screen.getByRole("radio", { name: /一份材料/ }), { key: "ArrowRight" });
  assert.equal(screen.getByRole("radio", { name: /表格逐行或分组/ }).getAttribute("aria-checked"), "true");
});
test("table checklist uses server quotes, per-item basis setting and resets confirmation", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "核对重复用药" }); await mount(true);
  await click("整理检查项");
  assert.ok(screen.getByText("原文：核对重复用药")); assert.equal(input("checks").value, "核对重复用药");
  fireEvent.click(screen.getByRole("checkbox", { name: "我已核对检查项" })); await settle();
  fireEvent.click(screen.getByRole("checkbox", { name: "重复用药未见问题须引资料" })); await settle();
  assert.deepEqual(calls.filter(call => call.name === "prepare").at(-1)!.args[1], { expected_revision: 0, no_concern_reference_check_ids: ["duplicate"] });
  assert.equal((screen.getByRole("checkbox", { name: "我已核对检查项" }) as HTMLButtonElement).getAttribute("data-state"), "unchecked");
  assert.equal(screen.getByRole("checkbox", { name: "重复用药未见问题须引资料" }).getAttribute("data-state"), "checked");
  edit("checks", "新的原文"); assert.equal(screen.queryByText("1. 重复用药"), null);
});
test("organizing failure keeps raw text; table cannot confirm a fabricated list", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "原文" }); prepareResult = { source_revision: 0, checks_status: "failed", checks: [], issues: [] };
  await mount(true); await click("整理检查项");
  assert.equal(input("checks").value, "原文"); assert.ok(screen.getByText(/表格检查需要逐项清单/));
  assert.equal(screen.queryByRole("checkbox", { name: "我已核对检查项" }), null);
  prepareResult = null; await click("整理检查项"); assert.ok(screen.getByText("1. 重复用药"));
});
test("six asset roles restore with the correct planned paths, without declaring binary materialized", async () => {
  stored = draft({ ...emptyForm, assets: assetRoles.map(role => ({ file_id: role.key, role: role.key })) }); await mount(true);
  for (const role of assetRoles) assert.ok(screen.getAllByText(new RegExp(assetPath(role.key, `${role.key}.md`).replace(/[.*+?^${}()|[\]\\]/g, "\\$&"))).length > 0);
  stored.form.assets.push({ file_id: "binary", role: "template" }); cleanup(); await mount(true);
  prepareResult = { ...prepared(), external_assets: [{ file_id: "binary", role: "template", name: "报告.xlsx", status: "library_only", message: "保存在文件库，尚未进入目录" }] };
  await click("SKILL.md"); assert.ok(screen.getAllByText("保存在文件库，尚未进入目录").length > 0);
  const aside = document.querySelector("aside")!;
  assert.equal(within(aside).queryByRole("button", { name: "assets/templates/报告.xlsx" }), null);
});
test("upload goes through library then explicit role confirmation before saving", async () => {
  await mount();
  fireEvent.change(screen.getByLabelText("上传随附文件"), { target: { files: [new dom.window.File(["text"], "sample.md")] } }); await settle();
  assert.ok(screen.getByText("这些文件用来做什么？")); assert.equal(calls.filter(call => call.name === "create").length, 0);
  await click("确认用途"); await click("保存草稿");
  assert.deepEqual(calls.find(call => call.name === "create")!.args[0].form.assets, [{ file_id: "uploaded", role: "input_sample" }]);
  assert.equal(calls.find(call => call.name === "upload")!.args[0].library_category, "my_files");
  assert.equal(calls.find(call => call.name === "upload")!.args[0].upload_origin, "authoring_form");
});
test("asset role dialog uses the existing Select and displays all six landing paths", async () => {
  let selected: unknown;
  render(<AssetRoleDialog files={[{ file_id: "one", original_name: "file.md" }]} onClose={() => undefined} onConfirm={value => { selected = value; }} />);
  for (const role of assetRoles) {
    fireEvent.keyDown(screen.getByRole("combobox"), { key: "ArrowDown" }); await settle();
    fireEvent.click(screen.getByRole("option", { name: role.title })); await settle();
    assert.ok(screen.getByText(`预定落点：${assetPath(role.key, "file.md")} · 待服务器核对`));
  }
  await click("确认用途"); assert.deepEqual(selected, [{ file_id: "one", role: "readme" }]);
});
test("basis picker is restricted to reference documents and selected IDs persist separately", async () => {
  await mount(); await click("选择依据资料"); assert.equal(pickerProps.referenceDocumentsOnly, true);
  await click("选定指南"); await click("保存草稿");
  assert.deepEqual(calls.find(call => call.name === "create")!.args[0].form.basis_file_ids, ["guide"]);
  assert.deepEqual(stored.form.assets, []); assert.ok(screen.getByText("指南.pdf"));
  cleanup(); await mount(true); assert.ok(screen.getByRole("button", { name: "移除依据 指南.pdf" }));
  await click("移除依据 指南.pdf"); await click("保存草稿"); assert.deepEqual(stored.form.basis_file_ids, []);
});
test("partial form autosaves with stable draft ID and manual save uses the latest revision", async () => {
  await mount(); edit("purpose", "暂时只填用途");
  await React.act(async () => { await new Promise(resolve => setTimeout(resolve, 1650)); });
  assert.equal(calls.filter(call => call.name === "create").length, 1);
  assert.equal(new URL(window.location.href).searchParams.get("draft_id"), "draft-one");
  edit("notes", "补充"); await click("保存草稿");
  assert.equal(calls.find(call => call.name === "update")!.args[1].expected_revision, 0); assert.equal(stored.form.input, "");
});
test("save failure preserves original text and explicit retry reuses create request ID", async () => {
  saveError = new Error("offline"); await mount(); edit("purpose", "不丢失"); await click("保存草稿");
  assert.equal(input("purpose").value, "不丢失"); assert.ok(screen.getByRole("alert"));
  saveError = null; await click("保存草稿");
  const creates = calls.filter(call => call.name === "create"); assert.equal(creates[0].args[0].create_request_id, creates[1].args[0].create_request_id);
  assert.ok(screen.getByText("已保存"));
});
test("409 never overwrites local text; server reload requires user choice", async () => {
  await mount(true); edit("purpose", "本页未保存原文"); saveError = new api.ApiRequestError(409, "conflict", "form_revision_conflict");
  await click("保存草稿"); assert.equal(input("purpose").value, "本页未保存原文");
  assert.equal(input("purpose").readOnly, true); assert.equal(input("purpose").disabled, false, "conflict text remains focusable and copyable");
  dom.window.confirm = () => false; await click("重新加载服务器内容"); assert.equal(input("purpose").value, "本页未保存原文");
  stored.form.purpose = "服务器内容"; dom.window.confirm = () => true; saveError = null;
  await click("重新加载服务器内容"); assert.equal(input("purpose").value, "服务器内容");
});
test("continue lists saved forms and restores seven fields and server generation with confirmation reset", async () => {
  stored = draft({ ...emptyForm, purpose: "之前保存的用途", checks: "检查" }); stored.generation = prepared();
  await mount(); await click("继续填写"); assert.ok(screen.getByText(/这里只列出你本人/));
  fireEvent.click(screen.getByRole("button", { name: /填写草稿 1/ })); await settle();
  assert.equal(input("purpose").value, "之前保存的用途"); assert.ok(screen.getByText("1. 重复用药"));
  assert.equal(screen.getByRole("checkbox", { name: "我已核对检查项" }).getAttribute("data-state"), "unchecked");
});
test("SKILL preview uses the server response only", async () => {
  await mount(); edit("purpose", "原文"); await click("SKILL.md");
  assert.ok(screen.getByText("SERVER BODY 原文", { exact: false }));
  assert.equal(screen.queryByText(/runtime_mode/), null);
  assert.deepEqual(calls.filter(call => call.name === "prepare")[0].args, ["draft-one", { expected_revision: 0 }]);
});
test("late save preserves edits made while the request was pending", async () => {
  await mount(); edit("purpose", "请求时的正文");
  let resolve!: (value: AuthoringFormDraft) => void;
  delayedSave = () => new Promise(done => { resolve = done; });
  fireEvent.click(button("保存草稿")); await settle(); edit("purpose", "后来写的正文");
  await React.act(async () => { resolve(draft({ ...emptyForm, purpose: "请求时的正文" })); }); await settle();
  assert.equal(input("purpose").value, "后来写的正文"); assert.ok(screen.getByText("有未保存的修改"));
});
test("late prepare is discarded after a processing change", async () => {
  stored = draft({ ...emptyForm, processing: "table", checks: "原文" }); await mount(true);
  let resolve!: (value: AuthoringFormPrepared) => void;
  delayedPrepare = () => new Promise(done => { resolve = done; });
  fireEvent.click(button("整理检查项")); await settle();
  fireEvent.click(screen.getByRole("radio", { name: /一份材料/ })); await settle();
  await React.act(async () => { resolve(prepared()); }); await settle();
  assert.equal(screen.queryByText("1. 重复用药"), null); assert.ok(screen.getByText("待服务器确认正文和文件落点。"));
});
test("failed initial restore cannot silently create a different draft", async () => {
  loadError = new api.ApiRequestError(404, "missing"); await mount(true);
  assert.equal((button("保存草稿") as HTMLButtonElement).disabled, true); assert.ok(screen.getByRole("alert"));
  loadError = null; await click("重新加载填写内容"); assert.equal(calls.filter(call => call.name === "create").length, 0);
});
test("dirty form warns on close and cancelling internal navigation keeps raw text", async () => {
  await mount(); edit("purpose", "未保存原文");
  const before = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(before); assert.equal(before.defaultPrevented, true);
  const link = document.createElement("a"); link.href = "/skills"; document.body.appendChild(link);
  dom.window.confirm = () => false;
  const event = new MouseEvent("click", { bubbles: true, cancelable: true }); link.dispatchEvent(event);
  assert.equal(event.defaultPrevented, true); assert.equal(input("purpose").value, "未保存原文"); link.remove();
  const taskButton = document.createElement("button"); taskButton.setAttribute("aria-label", "新建任务"); document.body.appendChild(taskButton);
  const taskEvent = new MouseEvent("click", { bubbles: true, cancelable: true }); taskButton.dispatchEvent(taskEvent);
  assert.equal(taskEvent.defaultPrevented, true); taskButton.remove();
});
