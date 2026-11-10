/**
 * 资料库页头「管理」菜单的角色可见性与计数入口.
 * Run with: npx tsx "src/app/(admin)/library/LibraryGovernanceActions.dom.test.tsx"
 *
 * The header's five competing buttons became one 管理 menu. Merging them is a
 * layout change; *losing* an entry for a role would be a permission change, so
 * visibility is still asserted per role against the real component:
 *
 * * 资料提交与审批 and 规则工作台 are member-visible in the capability registry.
 *   An admin-only menu would have silently taken them away from member.
 * * 文档知识任务 and 存储完整性 stay admin-only; 重复文件管理 stays admin/member.
 * * viewer manages nothing and must not get an empty trigger.
 *
 * The unfinished-task count moved onto the trigger as a badge. It has to link to
 * the tab that actually has rows — a fixed `tab=running` shows an empty table
 * whenever the outstanding work is review or attention.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(dom.window, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    // forwardRef because Radix `asChild` hands the item ref to the anchor.
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

// The admin menu now also reads the pending text-supplement count. Keep this
// DOM contract offline rather than issuing a request to the local application.
const apiPath = require.resolve("../../../lib/api");
const api = require(apiPath);
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: { ...api, getSupplementQueue: async () => ({ items: [], actionable_pending_count: 0, total: 0 }) },
} as never;

async function run() {
  const { cleanup, fireEvent, render, waitFor, within } = await import("@testing-library/react");
  const { LibraryManagementMenu } = await import("./LibraryManagementMenu");

  const taskOpens: string[] = [];
  let storageOpens = 0;
  let duplicateOpens = 0;

  function mount(role: string, taskActivity: Record<string, number> | null = null) {
    return render(
      <LibraryManagementMenu
        role={role}
        taskActivity={taskActivity as never}
        onOpenStorageIntegrity={() => { storageOpens += 1; }}
        onOpenDuplicateManager={() => { duplicateOpens += 1; }}
        onOpenDocumentTasks={(tab: string) => { taskOpens.push(tab); }}
      />,
    );
  }

  async function openMenu(role: string, taskActivity: Record<string, number> | null = null) {
    const view = mount(role, taskActivity);
    const trigger = view.queryByLabelText("管理");
    if (!trigger) return { view, items: null as string[] | null };
    fireEvent.pointerDown(trigger, { button: 0, buttons: 1, ctrlKey: false, pointerType: "mouse" });
    fireEvent.keyDown(trigger, { key: "ArrowDown", code: "ArrowDown" });
    const menu = await waitFor(() => {
      const found = dom.window.document.querySelector('[role="menu"]');
      assert.ok(found, "menu should open");
      return found as HTMLElement;
    });
    const items = [...within(menu).getAllByRole("menuitem")].map((item) => {
      const href = item.getAttribute("href") ?? (item as HTMLElement).querySelector("a")?.getAttribute("href");
      return href ? `${item.textContent?.trim()} ${href}` : String(item.textContent?.trim());
    });
    return { view, items };
  }

  // viewer: read-only, nothing to manage, no trigger at all.
  {
    const { view, items } = await openMenu("viewer");
    assert.equal(items, null, "viewer must not see 管理");
    assert.equal(view.queryByTestId("library-management-trigger"), null);
    cleanup();
  }

  // member: keeps its two registry-audience governance entries and 重复文件管理,
  // and must not be shown the two admin-only ones.
  {
    const { items } = await openMenu("member");
    assert.deepEqual(items, [
      "资料提交与审批 /kb-submissions",
      "规则工作台 /rule-assets",
      "重复文件管理",
    ]);
    cleanup();
  }

  // admin: everything, with 文档知识任务 first.
  {
    const { items } = await openMenu("admin");
    assert.deepEqual(items, [
      "文档知识任务",
      "正文补录待确认",
      "资料提交与审批 /kb-submissions",
      "规则工作台 /rule-assets",
      "知识库管理 /kb",
      "存储完整性",
      "重复文件管理",
    ]);
    cleanup();
  }

  // No unfinished work → no badge and no counts line.
  {
    const view = mount("admin", { running_count: 0, review_pending_count: 0, attention_count: 0, total_count: 0 });
    assert.equal(view.queryByTestId("library-management-task-badge"), null);
    cleanup();
  }

  // Unfinished work → a compact badge, a per-tab breakdown, and a link into the
  // tab that actually has rows.
  {
    const { view } = await openMenu("admin", {
      running_count: 0,
      review_pending_count: 2,
      attention_count: 1,
      total_count: 3,
    });
    assert.equal(view.getByTestId("library-management-task-badge").textContent, "3");
    const menu = dom.window.document.querySelector('[role="menu"]') as HTMLElement;
    assert.match(
      within(menu).getByTestId("library-management-task-counts").textContent || "",
      /进行中 0 · 等待审核 2 · 需要处理 1/,
    );
    fireEvent.click(within(menu).getByTestId("library-management-document-tasks"));
    await waitFor(() => assert.equal(taskOpens.length, 1));
    assert.equal(taskOpens[0], "review", "nothing is running, so 进行中 would be an empty table");
    cleanup();
  }

  // Member never sees the count, because member never receives the projection.
  {
    const view = mount("member", { running_count: 3, review_pending_count: 0, attention_count: 0, total_count: 3 });
    assert.equal(view.queryByTestId("library-management-task-badge"), null);
    cleanup();
  }

  // Owner wiring: the 资料库 page renders this menu, the superseded standalone
  // buttons are gone, and 上传文件 stays a first-class action beside it.
  const page = readFileSync(resolve(process.cwd(), "src/app/(admin)/library/page.tsx"), "utf8");
  assert.match(page, /<LibraryManagementMenu/);
  assert.match(page, /role=\{user\?\.role\}/);
  assert.match(page, /library-upload-action/);
  assert.doesNotMatch(page, /LibraryGovernanceActions/, "the replaced component must not linger");
  assert.doesNotMatch(page, /library-target-activity-count/, "the standalone activity button is now a badge");
  assert.doesNotMatch(
    page,
    /getDocumentTargetActivitySummary/,
    "the counts arrive with the file table's projection, not a second workbench scan",
  );

  console.log("LibraryManagementMenu DOM test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});
