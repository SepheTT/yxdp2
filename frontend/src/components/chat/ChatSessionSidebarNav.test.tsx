/**
 * Run with: npx tsx src/components/chat/ChatSessionSidebarNav.test.tsx
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import React, { useMemo, useState } from "react";
import { JSDOM } from "jsdom";
import type { ChatSession } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/",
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
    matches: false,
    addListener() {},
    removeListener() {},
    addEventListener() {},
    removeEventListener() {},
  }),
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

function session(index: number, title: string): ChatSession {
  return {
    session_id: `session-${index}`,
    title,
    user_id: "user-1",
    status: "active",
    model_name: "model",
    message_count: index,
    created_at: `2026-07-2${index}T08:00:00Z`,
    updated_at: `2026-07-2${index}T09:00:00Z`,
    last_message_at: `2026-07-2${index}T09:00:00Z`,
  };
}

async function main() {
  const { cleanup, fireEvent, render } = await import("@testing-library/react");
  const { ChatSessionListContent } = await import("./ChatSessionSidebarNav");
  const { filterRecentChatSessionTitles } = await import("./chat-session-list");

  const records = {
    newCount: 0,
    loadMoreCount: 0,
    clearAllCount: 0,
    deleteIds: [] as string[],
    renameIds: [] as string[],
    navigations: 0,
  };
  const sessions = [
    session(4, "病例复盘"),
    session(3, "资料整理"),
    session(2, "报告生成"),
    session(1, "药物咨询"),
  ];

  function Harness({ embedded = false }: { embedded?: boolean }) {
    const [query, setQuery] = useState("");
    const [editingId, setEditingId] = useState<string | null>(null);
    const [editingTitle, setEditingTitle] = useState("");
    const filtered = useMemo(
      () => filterRecentChatSessionTitles(sessions, query),
      [query],
    );

    return (
      <div style={{ height: 700 }}>
        <ChatSessionListContent
          embedded={embedded}
          sessions={sessions}
          filteredSessions={filtered}
          loadedSessionCount={sessions.length}
          rawTotal={70}
          activeSessionId="session-4"
          pathname="/chat/session-4"
          loading={false}
          loadingMore={false}
          searchQuery={query}
          editingSessionId={editingId}
          editingTitle={editingTitle}
          savingRenameId={null}
          clearingAll={false}
          onNew={() => {
            records.newCount += 1;
          }}
          onSearchChange={setQuery}
          onLoadMore={() => {
            records.loadMoreCount += 1;
          }}
          onNavigate={(event) => {
            event.preventDefault();
            records.navigations += 1;
          }}
          onStartRename={(event, item) => {
            event.preventDefault();
            event.stopPropagation();
            setEditingId(item.session_id);
            setEditingTitle(item.title);
          }}
          onEditingTitleChange={setEditingTitle}
          onCancelRename={() => {
            setEditingId(null);
            setEditingTitle("");
          }}
          onRename={(sessionId) => {
            records.renameIds.push(sessionId);
            setEditingId(null);
          }}
          onDelete={(event, sessionId) => {
            event.preventDefault();
            event.stopPropagation();
            records.deleteIds.push(sessionId);
          }}
          onRequestClearAll={() => {
            records.clearAllCount += 1;
          }}
        />
      </div>
    );
  }

  const view = render(<Harness />);
  const scrollArea = view.container.querySelector('[data-slot="scroll-area"]');
  assert.ok(scrollArea);
  assert.ok(
    scrollArea.querySelector('[data-slot="scroll-area-viewport"] > div'),
  );
  assert.match(
    scrollArea.className,
    /\[&_\[data-slot=scroll-area-viewport\]>div\]:!block/,
  );
  assert.match(
    scrollArea.className,
    /\[&_\[data-slot=scroll-area-viewport\]>div\]:!w-full/,
  );
  assert.equal(view.queryByText(/当前搜索范围/), null);
  assert.equal(view.container.textContent?.includes("共 70 条会话"), false);

  fireEvent.click(view.getByRole("button", { name: "新建任务" }));
  assert.equal(records.newCount, 1);

  fireEvent.change(view.getByRole("searchbox", { name: "搜索任务" }), {
    target: { value: "病例" },
  });
  assert.ok(view.getByRole("link", { name: /病例\s*复盘/ }));
  assert.equal((view.getByRole("link", { name: /病例\s*复盘/ }).textContent?.match(/(?:\d{4}\/)?\d{1,2}\/\d{1,2}\s+\d{2}:\d{2}(?::\d{2})?/g) ?? []).length, 1, "搜索结果只显示一处时间");
  assert.ok(view.getByText("搜索全部可见任务的标题和消息，最多显示 50 条。"));
  assert.ok(view.getByText("搜索结果（1）"));
  assert.equal(view.queryByText("资料整理"), null);

  fireEvent.change(view.getByRole("searchbox", { name: "搜索任务" }), {
    target: { value: "" },
  });
  fireEvent.keyDown(view.getByRole("button", { name: "任务操作 病例复盘" }), {
    key: "Enter",
  });
  fireEvent.click(await view.findByRole("menuitem", { name: "重命名 病例复盘" }));
  const renameInput = view.getByRole("textbox", { name: "重命名 病例复盘" });
  fireEvent.change(renameInput, { target: { value: "病例复盘（更新）" } });
  fireEvent.keyDown(renameInput, { key: "Enter" });
  assert.deepEqual(records.renameIds, ["session-4"]);

  fireEvent.keyDown(view.getByRole("button", { name: "任务操作 资料整理" }), {
    key: "Enter",
  });
  fireEvent.click(await view.findByRole("menuitem", { name: "删除 资料整理" }));
  assert.deepEqual(records.deleteIds, ["session-3"]);
  fireEvent.keyDown(document, { key: "Escape" });

  fireEvent.click(view.getByRole("button", { name: "加载更多" }));
  assert.equal(records.loadMoreCount, 1);

  fireEvent.keyDown(view.getByRole("button", { name: "最近任务操作" }), {
    key: "Enter",
  });
  fireEvent.click(await view.findByRole("menuitem", { name: "清空最近任务" }));
  assert.equal(records.clearAllCount, 1);

  fireEvent.click(view.getByRole("link", { name: /药物咨询/ }));
  assert.equal(records.navigations, 1);
  cleanup();

  const embeddedView = render(<Harness embedded />);
  const embeddedSearch = embeddedView.getByRole("searchbox", { name: "搜索任务" });
  const embeddedActiveTask = embeddedView.getByRole("link", { name: /病例复盘/ });
  assert.match(embeddedSearch.className, /bg-transparent/);
  assert.match(embeddedActiveTask.className, /bg-sidebar-accent/);
  assert.doesNotMatch(embeddedActiveTask.className, /bg-surface-subtle/);
  assert.match(
    embeddedView.getByText("病例复盘").className,
    /text-sidebar-accent-foreground/,
  );
  assert.match(
    embeddedView.getByRole("button", { name: "加载更多" }).className,
    /hover:!text-sidebar-accent-foreground/,
  );
  assert.equal(embeddedView.queryByText("⌘K"), null);
  cleanup();

  const source = readFileSync(
    new URL("./ChatSessionSidebarNav.tsx", import.meta.url),
    "utf8",
  );
  assert.match(source, /aria-label="打开任务列表"/);
  assert.match(source, /<Sheet open=\{mobileOpen\} onOpenChange=\{setMobileOpen\}>/);
  assert.match(source, /onNavigate: \(\) => setMobileOpen\(false\)/);
  assert.match(source, /w-\[236px\]/);
  assert.match(source, /<AlertDialogTitle>清空所有最近任务？<\/AlertDialogTitle>/);
  assert.match(source, /clearChatSessions\(\)/);
  assert.match(source, /<DropdownMenuContent align="end" className="w-44">/);
  assert.match(source, /className="whitespace-nowrap text-red-600/);
  // 合并取舍：文案按本地 UI v2（「会话记录」，原来是「最近任务」）；
  // 搜索时显示结果条数是上游新增的行为，两条都断言。
  assert.match(source, /会话记录/);
  assert.match(source, /搜索结果（\$\{filteredSessions.length\}）/);

  console.log("ChatSessionSidebarNav tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
