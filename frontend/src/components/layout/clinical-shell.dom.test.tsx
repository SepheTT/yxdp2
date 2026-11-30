/** 院内外壳：固定菜单按角色/开关过滤，外壳渲染侧栏与品牌名，确认框居中可用。 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/med-cases/jobs" });
for (const [key, value] of Object.entries({
  window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, HTMLAnchorElement: dom.window.HTMLAnchorElement, Element: dom.window.Element,
  Node: dom.window.Node, NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window), React, IS_REACT_ACT_ENVIRONMENT: true,
})) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", { value: class { observe() {} disconnect() {} unobserve() {} }, configurable: true });

function stub(relative: string, exports: Record<string, unknown>) {
  const path = require.resolve(relative);
  require.cache[path] = { id: path, filename: path, loaded: true, exports } as never;
}

const currentUser: Record<string, unknown> = { role: "member", user_id: "u1", username: "pharm", access_profile: "standard" };
stub("next/navigation", {
  usePathname: () => "/med-cases/jobs",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push() {}, replace() {}, prefetch() {} }),
});
const LinkStub = React.forwardRef<HTMLAnchorElement, Record<string, unknown>>(function LinkStub({ href, prefetch: _p, replace: _r, scroll: _s, ...props }, ref) {
  return <a ref={ref} href={String(href)} {...(props as Record<string, unknown>)} />;
});
stub("next/link", { __esModule: true, default: LinkStub });
stub("../../lib/auth-context", { useAuth: () => ({ user: currentUser, logout() {} }) });
stub("../../lib/branding-context", {
  useBranding: () => ({ branding: { app_name: "测试医院药学平台" } }),
  workstationName: (name?: string | null) => name?.trim() || "默认平台",
});
const allFlags = { scheduler: true, chat: true, skill_studio: true, skill_market: false };
stub("../../lib/api", { getFeatureFlagsResult: async () => ({ statusUnknown: false, flags: allFlags }) });

async function run() {
  const { getHospitalNav } = await import("../../config/hospital-menu");
  const labels = (role: "viewer" | "member" | "admin", flags: Record<string, boolean> = allFlags, accessProfile: "standard" | "chat_first" = "standard") =>
    getHospitalNav({ role, accessProfile, featureFlags: flags }).flatMap(entry => "children" in entry ? [entry.label, ...entry.children.map(c => c.label)] : [entry.label]);

  const viewer = labels("viewer");
  for (const hidden of ["患者病历", "病历管理", "病案导入", "智能体报告", "工作台", "药库管理", "新创建助手", "管理中心", "定时任务"]) {
    assert.ok(!viewer.includes(hidden), `viewer must not see ${hidden}`);
  }
  for (const shown of ["智能体中心", "运行记录", "资料库", "对话"]) assert.ok(viewer.includes(shown), `viewer sees ${shown}`);
  assert.deepEqual(labels("member", allFlags, "chat_first"), []);
  const member = labels("member");
  for (const shown of ["患者病历", "病历管理", "病案导入", "新创建助手", "定时任务", "对话", "药库管理"]) assert.ok(member.includes(shown), `member sees ${shown}`);
  assert.ok(!member.includes("管理中心") && !member.includes("内容发布"));
  const admin = labels("admin");
  for (const shown of ["管理中心", "内容发布", "用户管理"]) assert.ok(admin.includes(shown));
  for (const removed of ["数据字典", "菜单管理", "角色管理", "IM 助手", "单点登录"]) assert.ok(!admin.includes(removed));
  const flagsOff = labels("admin", { scheduler: false, chat: false, skill_studio: false });
  for (const hidden of ["定时任务", "对话", "新创建助手"]) assert.ok(!flagsOff.includes(hidden), `flag off hides ${hidden}`);

  const { render, waitFor, fireEvent, cleanup, act } = await import("@testing-library/react");
  const { ClinicalShell } = await import("./clinical-shell");
  const { ConfirmHost, confirm } = await import("../ui/confirm");
  const view = render(<><ClinicalShell variant="standard"><div>页面内容</div></ClinicalShell><ConfirmHost /></>);
  assert.ok(view.getByText("页面内容"));
  await waitFor(() => assert.ok(view.getAllByText("测试医院药学平台").length > 0));
  await waitFor(() => assert.ok(view.getByText("药师工作站")));
  // 当前路由所在组默认展开，最长匹配的二级项高亮。
  await waitFor(() => assert.equal(view.getByText("智能体任务").getAttribute("aria-current"), "page"));
  assert.ok(!view.queryByText("管理中心"));

  let answer: Promise<boolean> | null = null;
  act(() => { answer = confirm("确定删除这条记录？"); });
  const dialog = await waitFor(() => view.getByRole("alertdialog"));
  assert.equal(dialog.getAttribute("data-overlay-kind"), "modal");
  assert.ok(view.getByText("确定删除这条记录？"));
  fireEvent.click(view.getByRole("button", { name: /确定|确认/ }));
  assert.equal(await answer, true);
  cleanup();
  console.log("clinical shell: hospital menu filtering, shell render and centered confirm passed");
}

void run().catch(error => { console.error(error); process.exit(1); });
