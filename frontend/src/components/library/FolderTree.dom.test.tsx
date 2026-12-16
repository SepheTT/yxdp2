/**
 * 资料库目录树：计数含子目录、未归类节点、找目录、目录操作菜单。
 * Run with: npx tsx src/components/library/FolderTree.dom.test.tsx
 *
 * What this pins:
 * * a folder's number is its own files plus every descendant's, and the tooltip
 *   spells out both halves, so a parent never reads "0" while its children hold files;
 * * counts are requested with the list's own filter (count_for_picker + category);
 * * 未归类 selects the `__unfiled__` id the list endpoint understands;
 * * 删除目录 is refused up front, with the reason, when the folder is not empty.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost/" });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent, KeyboardEvent: dom.window.KeyboardEvent, PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });

const folders = [
  { folder_id: "a", folder_name: "药品说明书", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: null, sort_order: 0, file_count: 3 },
  { folder_id: "b", folder_name: "抗菌药", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: "a", sort_order: 0, file_count: 5 },
  { folder_id: "c", folder_name: "头孢类", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: "b", sort_order: 0, file_count: 0 },
  { folder_id: "d", folder_name: "空目录", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: null, sort_order: 1, file_count: 0 },
  { folder_id: "e", folder_name: "只有子目录", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: null, sort_order: 2, file_count: 0 },
  { folder_id: "f", folder_name: "空子目录", visibility_scope: "user", owner_user_id: "owner", parent_folder_id: "e", sort_order: 0, file_count: 0 },
  { folder_id: "x", folder_name: "他人目录", visibility_scope: "user", owner_user_id: "other", parent_folder_id: null, sort_order: 3, file_count: 2 },
  { folder_id: "s", folder_name: "系统目录", visibility_scope: "system", owner_user_id: "system", parent_folder_id: null, sort_order: 0, file_count: 9 },
];
const calls: string[] = [];
const listArgs: unknown[][] = [];

const apiPath = require.resolve("../../lib/api");
const actual = require("../../lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    ...actual,
    listLibraryFolders: async (...args: unknown[]) => {
      listArgs.push(args);
      return { folders, totals: { all: 20, unfiled: 12 } };
    },
    createLibraryFolder: async (payload: unknown) => { calls.push(`create:${JSON.stringify(payload)}`); return {}; },
    updateLibraryFolder: async (id: string, body: unknown) => { calls.push(`update:${id}:${JSON.stringify(body)}`); return {}; },
    deleteLibraryFolder: async (id: string) => { calls.push(`delete:${id}`); return { folder_id: id, deleted: true }; },
  },
} as never;
const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath, filename: authPath, loaded: true,
  exports: { useAuth: () => ({ user: { role: "member", user_id: "owner" } }) },
} as never;

async function main() {
  const { render, fireEvent, waitFor, within, cleanup } = await import("@testing-library/react");
  const { default: FolderTree, UNFILED_FOLDER_ID, rollUpFolderCounts, folderCountTooltip } = await import("./FolderTree");

  // Pure roll-up.
  const counts = rollUpFolderCounts(folders);
  assert.deepEqual(counts.get("a"), { own: 3, descendants: 5, total: 8 });
  assert.deepEqual(counts.get("c"), { own: 0, descendants: 0, total: 0 });
  assert.equal(folderCountTooltip(counts.get("a")!), "本层 3 份 · 子目录 5 份 · 共 8 份");
  assert.equal(UNFILED_FOLDER_ID, "__unfiled__");

  const selections: unknown[][] = [];
  const labels: string[] = [];
  const view = render(
    <FolderTree
      selectedFolderId={null}
      selectedScope="user"
      onSelect={(...args) => { selections.push(args); }}
      onSelectedLabelChange={(label) => { labels.push(label); }}
      mode="user_only"
    />,
  );
  await waitFor(() => assert.ok(view.getByTestId("folder-row-a")));

  // Counted with the list's own filter.
  assert.deepEqual(listArgs[0], ["user", { category: "my_files" }]);
  // One header, totals on the fixed nodes, no old virtual root.
  assert.ok(view.getByRole("button", { name: "新建目录" }));
  assert.ok(view.getByRole("button", { name: "刷新目录" }));
  assert.equal(view.queryByText("我的文件夹"), null);
  assert.equal(view.queryByText("目录导航"), null);
  assert.equal(view.getByTestId("folder-node-all").textContent, "全部文件");
  assert.equal(view.getByTestId("folder-node-all-count").textContent, "20");
  assert.equal(view.getByTestId("folder-node-unfiled-count").textContent, "12");
  assert.equal(view.queryByTestId("folder-row-s"), null, "system folders stay on the system tab");
  assert.equal(labels.at(-1), "全部文件");

  // Roll-up shown right-aligned with its breakdown.
  const countA = view.getByTestId("folder-count-a");
  assert.equal(countA.textContent, "8");
  assert.equal(countA.getAttribute("title"), "本层 3 份 · 子目录 5 份 · 共 8 份");
  assert.equal(view.getByTestId("folder-count-b").textContent, "5");

  // 未归类 passes the list's sentinel id.
  fireEvent.click(view.getByTestId("folder-node-unfiled"));
  assert.deepEqual(selections.at(-1), ["__unfiled__", "user"]);
  fireEvent.click(view.getByTestId("folder-node-all"));
  assert.deepEqual(selections.at(-1), [null, "user"]);
  fireEvent.click(within(view.getByTestId("folder-row-b")).getByRole("button", { name: "抗菌药" }));
  assert.deepEqual(selections.at(-1), ["b", "user", "owner"]);

  // 找目录 keeps ancestors of a match.
  fireEvent.change(view.getByRole("textbox", { name: "找目录" }), { target: { value: "头孢" } });
  assert.ok(view.getByTestId("folder-row-a"));
  assert.ok(view.getByTestId("folder-row-b"));
  assert.ok(view.getByTestId("folder-row-c"));
  assert.equal(view.queryByTestId("folder-row-d"), null);
  fireEvent.change(view.getByRole("textbox", { name: "找目录" }), { target: { value: "" } });

  // No inline × and no menu on a folder the user cannot write.
  assert.equal(view.queryByRole("button", { name: "删除文件夹" }), null);
  assert.equal(within(view.getByTestId("folder-row-x")).queryByRole("button", { name: "目录操作" }), null);

  // Right-click opens the menu; a non-empty folder explains why it cannot be deleted.
  fireEvent.contextMenu(view.getByTestId("folder-row-a"));
  await waitFor(() => assert.ok(view.getByRole("menuitem", { name: "删除目录" })));
  assert.equal(view.getByRole("menuitem", { name: "删除目录" }).getAttribute("aria-disabled"), "true");
  assert.equal(view.getByTestId("folder-delete-reason").textContent, "里面还有 8 份文件，先移走或删掉才能删目录");
  assert.ok(view.getByRole("menuitem", { name: "新建子目录" }));
  assert.ok(view.getByRole("menuitem", { name: "重命名" }));
  assert.ok(view.getByRole("menuitem", { name: "移动到…" }));
  fireEvent.keyDown(view.getByRole("menuitem", { name: "重命名" }), { key: "Escape" });
  await waitFor(() => assert.equal(view.queryByRole("menuitem", { name: "删除目录" }), null));

  fireEvent.contextMenu(view.getByTestId("folder-row-e"));
  await waitFor(() => assert.equal(view.getByTestId("folder-delete-reason").textContent, "里面还有子目录，先删子目录"));
  fireEvent.keyDown(view.getByRole("menuitem", { name: "重命名" }), { key: "Escape" });
  await waitFor(() => assert.equal(view.queryByRole("menuitem", { name: "删除目录" }), null));

  // An empty folder can be deleted, after confirmation.
  fireEvent.contextMenu(view.getByTestId("folder-row-d"));
  await waitFor(() => assert.ok(view.getByRole("menuitem", { name: "删除目录" })));
  assert.equal(view.queryByTestId("folder-delete-reason"), null);
  fireEvent.click(view.getByRole("menuitem", { name: "删除目录" }));
  await waitFor(() => assert.ok(view.getByRole("alertdialog")));
  assert.deepEqual(calls, [], "nothing is deleted before confirmation");
  fireEvent.click(within(view.getByRole("alertdialog")).getByRole("button", { name: "删除" }));
  await waitFor(() => assert.deepEqual(calls, ["delete:d"]));
  calls.length = 0;

  // 移动到… offers top level and writable folders, never the folder itself or its subtree.
  fireEvent.contextMenu(view.getByTestId("folder-row-b"));
  await waitFor(() => assert.ok(view.getByRole("menuitem", { name: "移动到…" })));
  fireEvent.click(view.getByRole("menuitem", { name: "移动到…" }));
  await waitFor(() => assert.ok(view.getByRole("dialog")));
  const moveDialog = within(view.getByRole("dialog"));
  fireEvent.keyDown(moveDialog.getByRole("combobox", { name: "放在" }), { key: "ArrowDown" });
  const moveOptions = (await view.findAllByRole("option")).map((option) => option.textContent || "");
  assert.ok(moveOptions.includes("顶层"));
  assert.ok(moveOptions.includes("药品说明书"));
  assert.ok(!moveOptions.some((label) => /抗菌药|头孢类|他人目录|系统目录/.test(label)));
  fireEvent.click(view.getByRole("option", { name: "顶层" }));
  fireEvent.click(moveDialog.getByRole("button", { name: "移动" }));
  await waitFor(() => assert.deepEqual(calls, ['update:b:{"parent_folder_id":""}']));
  calls.length = 0;

  // 新建目录: scope is fixed by the tab; preselected under the menu's folder for 新建子目录.
  fireEvent.contextMenu(view.getByTestId("folder-row-a"));
  await waitFor(() => assert.ok(view.getByRole("menuitem", { name: "新建子目录" })));
  fireEvent.click(view.getByRole("menuitem", { name: "新建子目录" }));
  await waitFor(() => assert.ok(view.getByRole("dialog")));
  const dialog = within(view.getByRole("dialog"));
  assert.equal(dialog.getByTestId("folder-create-scope").textContent, "谁能看到：仅自己");
  assert.match(dialog.getByRole("combobox", { name: "放在" }).textContent || "", /药品说明书/);
  fireEvent.change(dialog.getByRole("textbox", { name: "目录名称" }), { target: { value: "心血管" } });
  fireEvent.click(dialog.getByRole("button", { name: "创建" }));
  await waitFor(() => assert.deepEqual(calls, ['create:{"folder_name":"心血管","visibility_scope":"user","parent_folder_id":"a"}']));
  calls.length = 0;
  cleanup();

  // System tab: its own totals node label and the system category for counts.
  listArgs.length = 0;
  const system = render(
    <FolderTree selectedFolderId={UNFILED_FOLDER_ID} selectedScope="system" onSelect={() => {}} mode="system_kb"
      onSelectedLabelChange={(label) => { labels.push(label); }} />,
  );
  await waitFor(() => assert.ok(system.getByTestId("folder-row-s")));
  assert.deepEqual(listArgs[0], ["system_kb", { category: "system_knowledge_base" }]);
  assert.equal(system.getByTestId("folder-node-all").textContent, "全部系统资料");
  assert.equal(labels.at(-1), "未归类");
  assert.equal(system.queryByRole("button", { name: "新建目录" }), null, "only admins create system folders");
  assert.equal(within(system.getByTestId("folder-row-s")).queryByRole("button", { name: "目录操作" }), null);
  cleanup();

  // EX-026: own nonempty folders can archive without deleting, and restore.
  const lifecycle = render(<FolderTree selectedFolderId="a" selectedScope="user" onSelect={() => {}} />);
  await waitFor(() => assert.ok(lifecycle.getByTestId("folder-row-a")));
  fireEvent.contextMenu(lifecycle.getByTestId("folder-row-a"));
  fireEvent.click(await lifecycle.findByRole("menuitem", { name: "归档目录" }));
  await waitFor(() => assert.ok((calls as string[]).includes('update:a:{"lifecycle_action":"archive"}')));
  assert.equal((calls as string[]).some(c => c.startsWith('delete:')), false);
  fireEvent.click(lifecycle.getByLabelText("显示已归档目录"));
  await waitFor(() => assert.equal((listArgs.at(-1)?.[1] as any)?.include_archived, true));
  (folders[0] as any).lifecycle_status = "archived";
  fireEvent.click(lifecycle.getByRole("button", { name: "刷新目录" }));
  fireEvent.contextMenu(lifecycle.getByTestId("folder-row-a"));
  fireEvent.click(await lifecycle.findByRole("menuitem", { name: "恢复目录" }));
  await waitFor(() => assert.ok((calls as string[]).includes('update:a:{"lifecycle_action":"restore"}')));
  cleanup();
  console.log("FolderTree DOM test: passed");
}

void main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
