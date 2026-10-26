/**
 * UI v2 产品侧栏（ProductSidebarBody）：结构/接线回归。
 * Run with: npx tsx src/components/layout/product-sidebar.dom.test.tsx
 *
 * 为什么单独钉一遍：侧栏在 73 个页面里都渲染，而它挂在 AuthGuard 之后，SSR 返回的
 * HTML 里看不到它（页面 200 只证明编译通过）。这里用真实 <SidebarProvider> 渲染
 * 真实 AppSidebar，守住四件事：
 *   1. 产品壳导航就是设计稿的四项，且不再有「新建任务」按钮和「运行记录」；
 *   2. 「管理中心」只在底部区（.ps-bottom），不在顶部导航里；
 *   3. 会话记录用真实会话接口，条目指向 /chat/{session_id}；
 *   4. 品牌行按钮能把侧栏收起成窄栏（data-collapsed 翻转）。
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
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
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
// 平板档（781–1100px）由 AppSidebar 的 matchMedia 监听触发，其它查询一律 false：
// 否则 shadcn 的 useIsMobile（max-width:768px）会被误判成手机。
let tabletMatches = false;
Object.defineProperty(dom.window, "matchMedia", {
  value: (query: string) => ({
    matches: tabletMatches && typeof query === "string" && query.includes("1100px"),
    media: query,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
// jsdom 不实现 rAF（Radix 的浮层/折叠会用到）；用 setTimeout 顶替。
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: (time: number) => void) => setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: ReturnType<typeof setTimeout>) => clearTimeout(handle),
  configurable: true,
});

// The real modules drag in the app router, branding and a live API client.
const authPath = require.resolve("../../lib/auth-context");
require.cache[authPath] = {
  id: authPath,
  filename: authPath,
  loaded: true,
  exports: {
    useAuth: () => ({
      user: {
        role: "admin",
        user_id: "admin-1",
        access_profile: "standard",
        display_name: "张三",
        username: "zhangsan",
        department: "药学部",
      },
      logout: () => {},
    }),
  },
} as never;

const brandingPath = require.resolve("../../lib/branding-context");
require.cache[brandingPath] = {
  id: brandingPath,
  filename: brandingPath,
  loaded: true,
  exports: {
    useBranding: () => ({
      branding: { app_name: "用药助手", product_logo_mode: "default", product_logo_url: "" },
    }),
  },
} as never;

const apiPath = require.resolve("../../lib/api");
require.cache[apiPath] = {
  id: apiPath,
  filename: apiPath,
  loaded: true,
  exports: {
    // 冷缓存路径：AppSidebar 首帧拿不到快照，只能先用默认值、等 effect 里的
    // getFeatureFlagsResult 回来（本用例断言的就是最终渲染结果）。
    peekFeatureFlagsResult: () => null,
    getFeatureFlagsResult: async () => ({
      statusUnknown: false,
      flags: {
        product_shell_v1: true,
        chat: true,
        skill_studio: false,
        skill_market: false,
        scheduler: true,
        product_registry_v1: false,
        agent_catalog_v1: false,
      },
    }),
    listChatSessions: async () => ({
      items: [{ session_id: "s1", title: "示例会话" }],
      total: 1,
    }),
    updateChatSession: async (sessionId: string, data: { title?: string }) => ({
      session_id: sessionId,
      title: data.title ?? "",
    }),
    deleteChatSession: async () => null,
    getChatLifecycleOperation: async () => ({ state: "succeeded" }),
  },
} as never;

const linkPath = require.resolve("next/link");
require.cache[linkPath] = {
  id: linkPath,
  filename: linkPath,
  loaded: true,
  exports: {
    __esModule: true,
    default: React.forwardRef<HTMLAnchorElement, { href: string; children?: React.ReactNode }>(
      ({ href, children, ...props }, ref) => <a ref={ref} href={href} {...props}>{children}</a>,
    ),
  },
} as never;

const navigationPath = require.resolve("next/navigation");
require.cache[navigationPath] = {
  id: navigationPath,
  filename: navigationPath,
  loaded: true,
  exports: {
    usePathname: () => "/chat",
    useSearchParams: () => new URLSearchParams(),
    useRouter: () => ({ push() {}, replace() {}, refresh() {}, prefetch() {} }),
  },
} as never;

async function main() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { SidebarProvider } = await import("@/components/ui/sidebar");
  const { AppSidebar } = await import("./app-sidebar");

  const view = render(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>,
  );

  const sidebar = view.container.querySelector(".ps-sidebar");
  assert.ok(sidebar, "侧栏面板 .ps-sidebar 未渲染");

  // 1. 产品壳导航：设计稿的四项
  //    2026-09-28：用户口径"把定时任务隐藏左侧栏的" —— 侧栏不再有「定时任务」。
  //    2026-10-02：用户口径"把病例改成工作台" ⇒ 原「病历」改名「工作台」并指向新的工作台页
  //    /workbench（病例在页面里点「病例中心」再进 /patient-records）；
  //    同日又改："把侧边栏的工作台放到第二个吧，新建会话放在第一个" ⇒ 第一项是「新建会话」。
  await waitFor(() => assert.ok(view.getByRole("link", { name: "新建会话" })));
  for (const [label, href] of [
    ["新建会话", "/chat"],
    ["工作台", "/workbench"],
    ["智能体", "/my-skills"],
    ["知识库", "/library"],
  ]) {
    const link = view.getByRole("link", { name: label });
    assert.equal(link.getAttribute("href"), href, `${label} 的跳转地址不对`);
    assert.ok(link.className.includes("ps-nav-item"), `${label} 没有用设计稿的 .ps-nav-item`);
  }
  const orderedNavItems = view.container.querySelectorAll(".ps-nav .ps-nav-item");
  assert.equal(
    orderedNavItems[0]?.textContent?.includes("新建会话"),
    true,
    "侧栏第一项应是「新建会话」",
  );
  assert.equal(
    orderedNavItems[1]?.textContent?.includes("工作台"),
    true,
    "侧栏第二项应是「工作台」",
  );
  assert.equal(view.queryByRole("link", { name: "病历" }), null, "「病历」应已改名为「工作台」");
  assert.equal(view.queryByRole("link", { name: "定时任务" }), null, "侧栏不应再出现「定时任务」");
  assert.equal(view.queryByText("新建任务"), null, "设计稿没有「新建任务」按钮");
  assert.equal(view.queryByRole("link", { name: "运行记录" }), null, "产品壳导航里不应再有「运行记录」");
  // 记下竖栏「新建会话」的图标路径，稍后和手机底栏比对。
  // 注意按**图标所属的那一项**取，不能取"第一个 .ps-nav-item"——第一项现在是「工作台」。
  const chatLink = view.getByRole("link", { name: "新建会话" });
  const sidebarChatPath = chatLink.querySelector(".ps-icon svg path")?.getAttribute("d");
  assert.ok(sidebarChatPath, "竖栏「新建会话」没渲染出图标路径");
  // 图标里的两只眼睛（按需求加的：实心圆角竖条）——被换掉或漏掉都会红
  assert.equal(
    chatLink.querySelectorAll(".ps-icon svg rect").length,
    2,
    "「新建会话」图标应有两只看眼睛",
  );

  // 2. 管理中心：只在底部区
  const bottom = view.container.querySelector(".ps-bottom");
  assert.ok(bottom, "底部区 .ps-bottom 未渲染");
  const management = view.getByRole("link", { name: "管理中心" });
  assert.equal(management.getAttribute("href"), "/platform-config");
  assert.ok(bottom!.contains(management), "「管理中心」应在侧栏底部，而不是顶部导航");
  assert.equal(view.container.querySelector(".ps-nav")!.contains(management), false);

  // 3. 会话记录：真实会话接口 + 指向会话页
  await waitFor(() => assert.ok(view.getByRole("link", { name: "示例会话" })));
  assert.ok(view.getByText("会话记录"), "缺少「会话记录」标题");
  const sessionLink = view.getByRole("link", { name: "示例会话" });
  assert.equal(sessionLink.getAttribute("href"), "/chat/s1");
  assert.ok(sessionLink.className.includes("ps-history-item"));

  // 3b. 行上必须有「重命名 / 删除」两个按钮（鼠标经过时出现；无 hover 的设备常驻）
  assert.ok(view.getByRole("button", { name: "重命名 示例会话" }), "历史行缺少重命名按钮");
  assert.ok(view.getByRole("button", { name: "删除 示例会话" }), "历史行缺少删除按钮");
  // 点重命名 → 变成内联输入框
  fireEvent.click(view.getByRole("button", { name: "重命名 示例会话" }));
  await waitFor(() => assert.ok(view.getByLabelText("重命名 示例会话")));
  fireEvent.keyDown(view.getByLabelText("重命名 示例会话"), { key: "Escape" });
  await waitFor(() => assert.ok(view.getByRole("link", { name: "示例会话" })));

  // 4. 品牌行：默认 logo + 收起/展开按钮
  const logo = view.container.querySelector<HTMLImageElement>(".ps-brand-logo-img");
  assert.equal(logo?.getAttribute("src"), "/portal-logo.svg");
  assert.equal(view.container.querySelectorAll(".ps-brand-toggle svg").length, 1);

  fireEvent.click(view.getByLabelText("收起侧边栏"));
  await waitFor(() =>
    assert.equal(view.container.querySelector(".ps-sidebar")!.getAttribute("data-collapsed"), "true"),
  );
  assert.ok(view.getByLabelText("展开侧边栏"));

  // 4b. 窄栏状态下点导航不应自动展开（用户报过：点一下就自动展开）
  fireEvent.click(view.getByRole("link", { name: "知识库" }));
  await new Promise((resolve) => setTimeout(resolve, 30));
  assert.equal(
    view.container.querySelector(".ps-sidebar")!.getAttribute("data-collapsed"),
    "true",
    "窄栏状态下点导航不应自动展开侧栏",
  );
  cleanup();

  // 5. 标准路由的默认状态：清掉 cookie 后也应收起成窄栏（与 /portal 设计稿一致：
  //    预览页桌面首次打开就是 66px 窄栏）。用真实 SidebarLayout 走一遍接线。
  dom.window.document.cookie = "sidebar_state=; path=/; max-age=0";
  const { SidebarLayout } = await import("./sidebar-layout");
  const shell = render(
    <SidebarLayout variant="standard" routeKey="/my-skills">
      <div data-testid="page" />
    </SidebarLayout>,
  );
  await waitFor(() => assert.ok(shell.container.querySelector('[data-slot="sidebar"]')));
  assert.equal(
    shell.container.querySelector('[data-slot="sidebar"]')!.getAttribute("data-state"),
    "collapsed",
    "标准路由没有 cookie 时应默认收起成窄栏（defaultOpen=false）",
  );
  cleanup();

  // 6. 同一个标签在竖栏和手机底栏必须是同一枚图标。
  //    （真出现过一次不一致：竖栏是 chat 对话气泡，底栏还是 chatAi 终端框+星芒。）
  const { MobilePrimaryNavView } = await import("./mobile-primary-nav");
  const mobile = render(<MobilePrimaryNavView enabled chatEnabled pathname="/chat" />);
  const mobileChatPath = mobile.container.querySelector("svg path")?.getAttribute("d");
  assert.equal(
    mobileChatPath,
    sidebarChatPath,
    "手机底栏「新建会话」必须和竖栏用同一枚图标",
  );
  cleanup();

  // 7. 平板档（781–1100px）：展开状态下应自动收成窄栏（与设计稿 apply() 同规则）
  dom.window.document.cookie = "sidebar_state=; path=/; max-age=0";
  tabletMatches = true;
  const tablet = render(
    <SidebarProvider>
      <AppSidebar />
    </SidebarProvider>,
  );
  await waitFor(() =>
    assert.equal(
      tablet.container.querySelector(".ps-sidebar")!.getAttribute("data-collapsed"),
      "true",
      "781–1100px 时应自动收成窄栏",
    ),
  );
  tabletMatches = false;
  cleanup();

  console.log("product sidebar DOM tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
