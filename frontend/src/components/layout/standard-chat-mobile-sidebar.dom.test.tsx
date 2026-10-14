/**
 * Run with: npx tsx src/components/layout/standard-chat-mobile-sidebar.dom.test.tsx
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/chat",
});

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "self", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "Element", { value: dom.window.Element, configurable: true });
Object.defineProperty(globalThis, "Node", { value: dom.window.Node, configurable: true });
Object.defineProperty(globalThis, "NodeFilter", { value: dom.window.NodeFilter, configurable: true });
Object.defineProperty(globalThis, "DocumentFragment", { value: dom.window.DocumentFragment, configurable: true });
Object.defineProperty(globalThis, "MutationObserver", { value: dom.window.MutationObserver, configurable: true });
Object.defineProperty(globalThis, "getComputedStyle", {
  value: dom.window.getComputedStyle.bind(dom.window),
  configurable: true,
});
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "CustomEvent", { value: dom.window.CustomEvent, configurable: true });
Object.defineProperty(globalThis, "FocusEvent", { value: dom.window.FocusEvent, configurable: true });
Object.defineProperty(globalThis, "PointerEvent", { value: dom.window.MouseEvent, configurable: true });
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
  configurable: true,
});
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({
    matches: true,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

async function main() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const {
    Sidebar,
    SidebarContent,
    SidebarProvider,
    SidebarTrigger,
  } = await import("@/components/ui/sidebar");

  const view = render(
    <SidebarProvider>
      <Sidebar>
        <SidebarContent>
          <nav aria-label="测试产品导航">
            <a href="/chat">任务</a>
            <a href="/my-skills">能力</a>
            <a href="/library">知识</a>
            <a href="/scheduled-tasks">定时执行</a>
            <a href="/skill-runs">运行记录</a>
          </nav>
          <section aria-label="最近任务">最近任务</section>
        </SidebarContent>
      </Sidebar>
      <SidebarTrigger
        aria-label="打开产品导航"
        data-testid="standard-chat-product-sidebar-trigger"
      />
    </SidebarProvider>,
  );

  assert.equal(view.queryByRole("navigation", { name: "测试产品导航" }), null);
  fireEvent.click(view.getByTestId("standard-chat-product-sidebar-trigger"));
  assert.ok(await view.findByRole("navigation", { name: "测试产品导航" }));
  assert.ok(view.getByRole("region", { name: "最近任务" }));
  for (const label of ["任务", "能力", "知识", "定时执行", "运行记录"]) {
    assert.ok(view.getByRole("link", { name: label }));
  }
  cleanup();

  const chatLayoutSource = readFileSync(
    new URL("../../app/(reviewer)/chat/layout.tsx", import.meta.url),
    "utf8",
  );
  const appSidebarSource = readFileSync(new URL("./app-sidebar.tsx", import.meta.url), "utf8");
  const productSidebarSource = readFileSync(
    new URL("./product-sidebar-body.tsx", import.meta.url),
    "utf8",
  );
  const navGroupSource = readFileSync(new URL("./nav-group.tsx", import.meta.url), "utf8");
  assert.match(chatLayoutSource, /data-testid="standard-chat-product-sidebar-trigger"/);
  // UI v2（2026-09-26）：手机端展开按钮抽成了**全站唯一实现** ProductMobileNavTrigger
  // （标准：40×40 / 圆角 10 / 图标 26px / 只有新建会话页不带底色，其它页面带半透明底）。
  // 所以 chat/layout 里不再有 aria-label 字面量，这里改断言"用了那个组件 + 新建会话页传 bare"，
  // 并把标准本身断言在组件文件里（避免标准又散回各页）。
  assert.match(chatLayoutSource, /ProductMobileNavTrigger/);
  assert.match(chatLayoutSource, /bare=\{isNewSessionPage\}/);
  const triggerSource = readFileSync(
    new URL("./product-mobile-nav-trigger.tsx", import.meta.url),
    "utf8",
  );
  assert.match(triggerSource, /aria-label="打开产品导航"/);
  assert.match(triggerSource, /h-\[40px\] w-\[40px\] rounded-\[10px\]/);
  assert.match(triggerSource, /bg-white\/70/);
  assert.match(triggerSource, /bg-transparent/);
  // UI v2：侧栏里的会话列表换成设计稿那版简版列表（只有「会话记录」标题 + 会话条目），
  // 原来的 ChatSessionSidebarNav（带搜索/清空/重命名/删除）只留在 /chat 页面自己那列。
  // 这里守住两件事：侧栏用的还是真实会话接口；侧栏确实渲染了会话条目。
  assert.match(appSidebarSource, /showHistory=\{showEmbeddedTasks\}/);
  assert.match(productSidebarSource, /listChatSessions\(RECENT_SESSION_LIMIT, 0\)/);
  assert.match(productSidebarSource, /'ps-history-item'/);
  assert.match(productSidebarSource, /ps-history-head'>会话记录/);
  assert.match(navGroupSource, /selectionStyle === 'band' \? 'gap-1\.5'/);
  assert.match(navGroupSource, /selectionStyle === 'band' \? 'h-10 product-shell-nav-item'/);

  console.log("standard chat mobile Product Sidebar DOM tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
