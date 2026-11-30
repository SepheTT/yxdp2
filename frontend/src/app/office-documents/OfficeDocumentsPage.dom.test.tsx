import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { ExplorerConfig } from "@brftech/filex-react";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "https://office.example.test:3000/office-documents" });
for (const [name, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Node: dom.window.Node,
  MutationObserver: dom.window.MutationObserver,
})) {
  Object.defineProperty(globalThis, name, { value, configurable: true });
}
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });

function mockModule(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}

let user: { user_id: string } | null = null;
let getCredential: (signal: AbortSignal) => Promise<{ token: string }>;
const managerConfigs: ExplorerConfig[] = [];

mockModule("@/lib/auth-context", { useAuth: () => ({ user }) });
class ApiRequestError extends Error {}
mockModule("@/lib/api", { ApiRequestError });
mockModule("@/lib/hospital-api", {
  getFilexCredential: (signal: AbortSignal) => getCredential(signal),
});
mockModule("next/dynamic", {
  __esModule: true,
  default: () => function FileManager({ config, onError }: { config: ExplorerConfig; onError: () => void }) {
    managerConfigs.push(config);
    return <button onClick={onError}>模拟文档操作失败</button>;
  },
});

const { default: OfficeDocumentsPage } = require("./page") as typeof import("./page");
const { act, cleanup, fireEvent, render, waitFor } = require("@testing-library/react") as typeof import("@testing-library/react");

test("打开令牌可访问的目录，账号切换和退出立即卸载文件管理器", async (t) => {
  t.after(cleanup);
  let initialSignal: AbortSignal | undefined;
  let switchedSignal: AbortSignal | undefined;
  let completeSwitch: ((value: { token: string }) => void) | undefined;
  const requests: Array<{ url: string; options?: RequestInit }> = [];
  t.mock.method(globalThis, "fetch", async (url: string, options?: RequestInit) => {
    requests.push({ url, options });
    return url.includes("/api/files/manager")
      ? Response.json({ adapter: "test-store", dirname: "test-store://scoped" })
      : new Response(null, { status: 200 });
  });
  user = { user_id: "test-user-a" };
  getCredential = async (signal) => {
    initialSignal = signal;
    return { token: "synthetic-a" };
  };
  const page = render(<OfficeDocumentsPage />);
  await page.findByRole("button", { name: "模拟文档操作失败" });
  const port = process.env.NODE_ENV === "development" ? 5173 : 8134;
  assert.deepEqual(requests.map(({ url }) => url), [
    `https://office.example.test:${port}/api/auth/me`,
    `https://office.example.test:${port}/api/files/manager?action=index`,
  ]);
  for (const { options } of requests) {
    assert.equal(options?.credentials, "omit");
    assert.equal(options?.cache, "no-store");
    assert.equal(options?.redirect, "error");
    assert.equal(options?.signal, initialSignal);
    assert.equal(new Headers(options?.headers).get("Authorization"), "Bearer synthetic-a");
  }
  assert.deepEqual(managerConfigs.at(-1)?.auth, { kind: "bearer", token: "synthetic-a" });
  assert.equal(managerConfigs.at(-1)?.initialPath, "test-store://scoped");
  assert.equal(managerConfigs.at(-1)?.pathPersist, "none");
  assert.equal(managerConfigs.at(-1)?.rememberFolderView, false);

  user = { user_id: "test-user-b" };
  getCredential = (signal) => new Promise((resolve) => {
    switchedSignal = signal;
    completeSwitch = resolve;
  });
  page.rerender(<OfficeDocumentsPage />);
  assert.equal(initialSignal?.aborted, true);
  assert.equal(page.queryByRole("button", { name: "模拟文档操作失败" }), null);

  user = null;
  page.rerender(<OfficeDocumentsPage />);
  assert.equal(switchedSignal?.aborted, true);
  await act(async () => completeSwitch?.({ token: "synthetic-b" }));
  assert.equal(requests.length, 2);
  assert.equal(page.queryByRole("button", { name: "模拟文档操作失败" }), null);
  assert.equal(window.localStorage.length, 0);
  assert.equal(window.sessionStorage.length, 0);
});

test("操作失败复核身份，保留有效会话并卸载失效会话", async (t) => {
  t.after(cleanup);
  let status = 200;
  const requests = t.mock.method(globalThis, "fetch", async (url: string) => (
    url.includes("/api/files/manager")
      ? Response.json({ adapter: "test-store", dirname: "test-store://" })
      : new Response(null, { status })
  ));
  user = { user_id: "test-user-a" };
  getCredential = async () => ({ token: "synthetic-a" });
  const page = render(<OfficeDocumentsPage />);
  const operationError = await page.findByRole("button", { name: "模拟文档操作失败" });

  fireEvent.click(operationError);
  await waitFor(() => assert.equal(requests.mock.callCount(), 3));
  assert.match(String(requests.mock.calls.at(-1)?.arguments[0]), /\/api\/auth\/me$/);
  assert.ok(page.queryByRole("button", { name: "模拟文档操作失败" }));

  status = 403;
  fireEvent.click(operationError);
  assert.match((await page.findByRole("alert")).textContent ?? "", /凭据已失效/);
  assert.equal(page.queryByRole("button", { name: "模拟文档操作失败" }), null);
});

test("网络失败可重试，无存储时保留 FileX 默认目录行为", async (t) => {
  t.after(cleanup);
  let offline = true;
  let activeSignal: AbortSignal | undefined;
  t.mock.method(globalThis, "fetch", async (url: string) => {
    if (offline) throw new TypeError("Failed to fetch");
    return url.includes("/api/files/manager")
      ? Response.json({ adapter: "", dirname: "", storages: [], files: [] })
      : new Response(null, { status: 200 });
  });
  user = { user_id: "test-user-a" };
  getCredential = async (signal) => {
    activeSignal = signal;
    return { token: "synthetic-a" };
  };
  const page = render(<OfficeDocumentsPage />);
  assert.match((await page.findByRole("alert")).textContent ?? "", /暂时无法连接办公文档/);

  offline = false;
  fireEvent.click(page.getByRole("button", { name: "重新连接" }));
  await page.findByRole("button", { name: "模拟文档操作失败" });
  assert.equal(managerConfigs.at(-1)?.initialPath, undefined);
  page.unmount();
  assert.equal(activeSignal?.aborted, true);
});
