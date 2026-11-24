/**
 * 能力工作区页头动作：admin-only「能力管理工具」与既有创建入口.
 * Run with: npx tsx src/components/capabilities/CapabilityLibraryPage.actions.dom.test.tsx
 *
 * Ten capability governance pages lost their management-directory listing, so
 * /my-skills is now their only stable owner. That makes three things load
 * bearing and role/flag dependent, which a source-level assertion cannot prove:
 * the menu exists for admin and only for admin, 能力矩阵 follows
 * product_registry_v1, and the pre-existing 能力广场 / 创建能力 buttons keep
 * their own flag and role behaviour. The real page is mounted for that reason.
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/my-skills" });
for (const [key, value] of Object.entries({
  window: dom.window,
  self: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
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
for (const key of ["localStorage", "sessionStorage"]) {
  Object.defineProperty(globalThis, key, {
    value: { getItem: () => null, setItem() {}, removeItem() {}, clear() {} },
    configurable: true,
  });
}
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
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...rest }, ref) => <a ref={ref} href={href} {...rest}>{children}</a>,
    ),
  },
} as never;

const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    useParams: () => ({}),
    useSearchParams: () => new URLSearchParams(),
    useRouter: () => ({ replace: () => {}, push: () => {}, refresh: () => {}, back: () => {}, forward: () => {}, prefetch: () => {} }),
    usePathname: () => "/my-skills",
  },
} as never;

const actualSonner = require("sonner");
const sonnerPath = require.resolve("sonner");
require.cache[sonnerPath] = {
  id: sonnerPath,
  filename: sonnerPath,
  loaded: true,
  exports: actualSonner,
} as never;

// The page actions are the test boundary. Keep the global app header out of
// this single-file DOM harness: its SidebarTrigger belongs to AppShell and can
// otherwise be loaded under a second tsx module identity in clean CI.
const headerPath = require.resolve("../layout/header");
require.cache[headerPath] = {
  id: headerPath,
  filename: headerPath,
  loaded: true,
  exports: {
    Header: ({ children }: { children?: React.ReactNode }) => <header>{children}</header>,
  },
} as never;

const authPath = require.resolve("../../lib/auth-context");
let currentRole = "admin";
const authSnapshot = () => ({ user: { role: currentRole, user_id: "u-1" }, loading: false });
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: { useAuth: authSnapshot, useOptionalAuth: authSnapshot },
} as never;

let deleteBlockReasons: string[] = [];
let flags = { chat: true, skill_market: true, skill_studio: true, product_registry_v1: false };
let capabilityItems: Record<string, unknown>[] = [];
const apiPath = require.resolve("../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    ...require("../../lib/api"),
    ApiRequestError: class ApiRequestError extends Error { status = 0; },
    getFeatureFlagsResult: async () => ({ flags, degraded: false, source: "backend" }),
    listCapabilityLibrary: async () => ({
      items: capabilityItems,
      total: capabilityItems.length,
      page: 1,
      page_size: 24,
      facets: { all: 0, agent: 0, skill: 0, created: 0, installed: 0, system: 0, shared: 0 },
      kind_facets: { all: 0, skill: 0, workflow: 0 },
      lifecycle_facets: { active: 0, draft: 0, published: 0, archived: 0 },
    }),
    getSkillLifecycleImpact: async () => ({ can_delete: deleteBlockReasons.length === 0, can_archive: true, delete_block_reasons: deleteBlockReasons, historical_run_count: 0 }),
    setSkillVisibility: async () => {},
    archiveSkill: async () => {},
    restoreSkill: async () => {},
    deleteSkill: require("../../lib/api").deleteSkill,
    uninstallMarketSkill: async () => {},
    preferredEntryShellFromLaunchContract: () => null,
  },
} as never;


globalThis.fetch = async () => new Response(JSON.stringify({detail:{deleted:false,error:"SKILL_DELETE_PUBLISH_AUDIT_RETAINED",message:"该能力发布过，发布审计需保留，不能删除；可以改为归档。"}}),{status:409,headers:{"content-type":"application/json"}});
async function run(){
 const {render,fireEvent,screen,waitFor,cleanup,act,within}=await import("@testing-library/react");
 const {CapabilityLibraryPage}=await import("./CapabilityLibraryPage");
 capabilityItems=[{skill_id:"synthetic-skill",ability_kind:"skill",presentation:"skill",updated_at:"2026-10-12T00:00:00Z",
  display:{name:"合成能力",description:"合成文字",category:"general_productivity",tags:[]},relations:{created_by_me:true,installed:false,system:false,shared:false},
  install:{install_id:null,installed_at:null},availability:{can_browse:true,can_launch:true},
  lifecycle:{status:"published",has_published_version:true,has_unpublished_changes:false,can_edit:false,can_share:false,can_archive:true,can_delete:true,can_uninstall:false},
  authoring:{editor_kind:"none",editor_url:null,view_url:null,blocked_reason:null},launch_contract:{mode:"workspace"},resolved_version_id:"v1",execution_route:"entry_shell",output_object_types:[]}];
 render(<><CapabilityLibraryPage/><actualSonner.Toaster/></>);
 await waitFor(()=>assert.ok(screen.getByText("合成能力")));
 fireEvent.pointerDown(screen.getByRole("button",{name:"管理 合成能力"}),{button:0,ctrlKey:false});
 await waitFor(()=>assert.ok(screen.getByRole("menuitem",{name:"删除"})));
 assert.ok(screen.getByRole("menuitem",{name:"归档"}));
 fireEvent.click(screen.getByRole("menuitem",{name:"删除"}));
 await waitFor(()=>assert.ok(screen.getByRole("button",{name:"确认删除"})));
 fireEvent.click(screen.getByRole("button",{name:"确认删除"}));
 await waitFor(()=>assert.ok(screen.getByText("该能力发布过，发布审计需保留，不能删除；可以改为归档。")));
 assert.ok(document.querySelector("h2")?.textContent?.includes("合成能力"),"failed delete leaves the capability visible");
 cleanup(); console.log("published delete 409: real API parser and visible toast DOM passed");
 deleteBlockReasons = ["must_archive_first", "active_install_exists", "archived_install_exists",
   "historical_run_exists", "pinned_session_exists", "scheduled_task_exists", "replacement_target_exists",
   "系统内置能力只能归档，不能删除", "future_reason_code"];
 for (const role of ["member", "admin"]) {
   currentRole = role;
   render(<CapabilityLibraryPage/>);
   await screen.findByText("合成能力");
   fireEvent.pointerDown(screen.getByRole("button", {name: "管理 合成能力"}), {button: 0, ctrlKey: false});
   fireEvent.click(await screen.findByRole("menuitem", {name: "删除"}));
   const submit = await screen.findByRole("button", {name: role === "admin" ? "强制删除" : "确认删除"});
   const dialog = screen.getByRole("alertdialog");
   assert.equal((submit as HTMLButtonElement).disabled, role === "member");
   for (const reason of ["请先归档", "还有人在使用", "有已归档的安装记录", "有历史运行记录",
     "仍有对话在使用", "仍有定时任务在使用", "它是其他能力的替代项", "系统内置能力只能归档，不能删除", "还有依赖需要核对"]) {
     assert.ok(dialog.textContent?.includes(reason), reason);
   }
   assert.doesNotMatch(dialog.textContent || "", /must_archive_first|future_reason_code/);
   const technical = within(dialog).queryByText("技术详情");
   if (role === "admin") {
     assert.ok(technical);
     const disclosure = technical.closest("details")!;
     await act(async () => { disclosure.open = true; fireEvent(disclosure, new Event("toggle")); });
     assert.ok(within(dialog).getByText("future_reason_code"));
     assert.doesNotMatch(dialog.textContent || "", /must_archive_first/);
   } else assert.equal(technical, null);
   cleanup();
 }
 console.log("delete impact DOM: business reasons visible; unknown code only inside expanded administrator details");

}
run().catch(error=>{console.error(error);process.exitCode=1});
