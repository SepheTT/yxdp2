import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", {
  url: "http://127.0.0.1/med-cases/import",
  pretendToBeVisual: true,
});
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "NodeFilter", "DocumentFragment", "MutationObserver", "Event", "MouseEvent", "KeyboardEvent", "CustomEvent", "HTMLInputElement", "HTMLSelectElement", "HTMLTextAreaElement", "localStorage"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, {
  React,
  IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: dom.window.requestAnimationFrame.bind(dom.window),
  cancelAnimationFrame: dom.window.cancelAnimationFrame.bind(dom.window),
  ResizeObserver: class { observe() {} unobserve() {} disconnect() {} },
});
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value: () => false, configurable: true });
}
function mock(path: string, exports: object) {
  const id = require.resolve(path);
  require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
mock("@/lib/auth-context", { useAuth: () => ({ user: { user_id: "synthetic-user", role: "member", access_profile: "standard" } }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
mock("@/components/medcases/MedcaseCategoryTree", { MedcaseCategorySelector: () => null });
mock("@/components/medcases/MedcaseAutoRead", {
  MedcaseAutoReadStatus: () => null,
  useMedcaseAutoReads: () => ({ byTask: new Map(), unresolved: [], enabled: false, error: null, refresh: () => {} }),
});
// 页面现在用 ?task_id= 直达任务详情：测试里给一个固定的查询串和 router 记录。
let search = "";
const replaced: string[] = [];
mock("next/navigation", {
  useRouter: () => ({ replace: (url: string) => replaced.push(url), push() {}, refresh() {} }),
  usePathname: () => "/med-cases/import",
  useSearchParams: () => new URLSearchParams(search),
});
let submissions = 0;
// 查询走真实 hospital-api 的后端代理（/api/v1/medcase-import/...），只替换资料与提交。
const hospitalApi = require("@/lib/hospital-api");
mock("@/lib/hospital-api", {
  ...hospitalApi,
  getMedcaseImportProfile: async () => ({ med_ext_id: "synthetic-ext" }),
  getMedcaseImportConfig: async () => ({ auto_read_enabled: false }),
  submitMedcaseImport: async () => { submissions++; return { success: true, message: "已提交" }; },
});
// 把后端代理路径还原成导入服务的相对路径，便于断言。
const proxied = (input: string) => new URL(input, "http://127.0.0.1").pathname.replace(/^.*?\/medcase-import(?=\/)/, "");
const MedCaseImport = require("./page").default;

test("discharged task scope follows filters, pagination, refresh and creation, and resets on a new visit", async (t) => {
  const { render, screen, fireEvent, waitFor, within, cleanup } = await import("@testing-library/react");
  t.after(cleanup);
  const queries: URLSearchParams[] = [];
  t.mock.method(globalThis, "fetch", async (input: string) => {
    const url = new URL(input, "http://127.0.0.1");
    if (proxied(input) === "/tasks") {
      queries.push(url.searchParams);
      return Response.json({ tasks: [], total: 100, page: Number(url.searchParams.get("page")), page_size: 20,
        stats: { total: 100, completed: 80, failed: 5, pending: 10, running: 3, retry: 2, cancelled: 0 } });
    }
    assert.equal(proxied(input), "/medical-record-import/tasks");
    return Response.json({ items: [], total: 0, summary: { total: 0, success: 0, failed: 0, processing: 0 } });
  });
  const expectQuery = async (scope: string, page: number, status?: string) => {
    await waitFor(() => {
      const query = queries.at(-1);
      assert.equal(query?.get("scope"), scope);
      assert.equal(query?.get("page"), String(page));
      assert.equal(query?.get("status"), status ?? null);
      assert.equal(query?.get("page_size"), "20");
    });
  };
  const choose = (label: string, option: string) => {
    fireEvent.keyDown(screen.getByRole("combobox", { name: label }), { key: "ArrowDown" });
    fireEvent.click(screen.getByRole("option", { name: option }));
  };
  const discharged = () => within(screen.getByRole("tabpanel", { name: "出院批量导入" }));
  let view = render(<MedCaseImport />);
  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "出院批量导入" })));
  assert.ok(within(screen.getByRole("tabpanel", { name: "在院批量导入" })).getByRole("region", { name: "全部任务统计" }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "出院批量导入" }), { button: 0, ctrlKey: false });
  await expectQuery("all", 1);
  assert.equal(screen.getByRole("combobox", { name: "任务归属" }).textContent, "全部");
  fireEvent.click(discharged().getByRole("button", { name: "下一页" }));
  await expectQuery("all", 2);
  choose("任务归属", "我的");
  await expectQuery("mine", 1);
  assert.ok(discharged().getByRole("region", { name: "我的任务统计" }));
  fireEvent.click(discharged().getByRole("button", { name: "下一页" }));
  await expectQuery("mine", 2);
  await waitFor(() => assert.equal((discharged().getByRole("button", { name: "刷新" }) as HTMLButtonElement).disabled, false));
  const beforeRefresh = queries.length;
  fireEvent.click(discharged().getByRole("button", { name: "刷新" }));
  await waitFor(() => assert.ok(queries.length > beforeRefresh));
  await expectQuery("mine", 2);
  choose("任务状态", "失败");
  await expectQuery("mine", 1, "4");
  fireEvent.click(discharged().getByRole("button", { name: "下一页" }));
  await expectQuery("mine", 2, "4");
  fireEvent.click(discharged().getByRole("button", { name: "创建任务" }));
  const dialog = within(screen.getByRole("dialog", { name: "出院病案批量导入" }));
  fireEvent.change(dialog.getByPlaceholderText("请输入病案号，每行一个"), { target: { value: "SYN-1" } });
  fireEvent.click(dialog.getByRole("button", { name: "创建任务" }));
  await waitFor(() => assert.equal(submissions, 1));
  await expectQuery("mine", 1, "4");
  view.unmount();
  view = render(<MedCaseImport />);
  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "出院批量导入" })));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "出院批量导入" }), { button: 0, ctrlKey: false });
  await expectQuery("all", 1);
  assert.ok(discharged().getByRole("region", { name: "全部任务统计" }));
  view.unmount();
});

test("带 ?task_id= 直接展开任务详情，关闭后清掉参数", async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  t.after(cleanup);
  search = "task_id=t-9";
  replaced.length = 0;
  const calls: string[] = [];
  const task = {
    id: "t-9", task_type: "discharged", status: 4, current_step: "done", priority: 0,
    created_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T00:10:00Z", result: {},
  };
  t.mock.method(globalThis, "fetch", async (input: string) => {
    const url = new URL(input, "http://127.0.0.1");
    calls.push(proxied(input));
    if (proxied(input) === "/tasks/taskInfo") return Response.json(task);
    if (proxied(input) === "/tasks/t-9/logs") return Response.json({ logs: [], total: 0 });
    if (proxied(input) === "/tasks") {
      return Response.json({ tasks: [], total: 0, page: 1, page_size: 20,
        stats: { total: 0, completed: 0, failed: 0, pending: 0, running: 0, retry: 0, cancelled: 0 } });
    }
    return Response.json({ items: [], total: 0, summary: { total: 0, success: 0, failed: 0, processing: 0 } });
  });

  render(<MedCaseImport />);

  await waitFor(() => assert.ok(screen.getByText("任务详情")));
  assert.ok(calls.includes("/tasks/taskInfo"));

  fireEvent.click(screen.getByRole("button", { name: "关闭" }));
  await waitFor(() => assert.deepEqual(replaced, ["/med-cases/import"]));
});

test("点任务详情的详情按钮也把任务id写进地址栏", async (t) => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  t.after(cleanup);
  search = "";
  replaced.length = 0;
  const task = {
    id: "t-9", task_type: "discharged", status: 4, current_step: "done", priority: 0,
    created_at: "2026-01-01T00:00:00Z", completed_at: "2026-01-01T00:10:00Z", result: {},
  };
  t.mock.method(globalThis, "fetch", async (input: string) => {
    const url = new URL(input, "http://127.0.0.1");
    if (proxied(input) === "/tasks/taskInfo") return Response.json({ ...task, id: "t-9" });
    if (proxied(input) === "/tasks/t-9/logs") return Response.json({ logs: [], total: 0 });
    if (proxied(input) === "/tasks") {
      return Response.json({ tasks: [task], total: 1, page: 1, page_size: 20,
        stats: { total: 1, completed: 1, failed: 0, pending: 0, running: 0, retry: 0, cancelled: 0 } });
    }
    return Response.json({ items: [], total: 0, summary: { total: 0, success: 0, failed: 0, processing: 0 } });
  });

  render(<MedCaseImport />);

  await waitFor(() => assert.ok(screen.getByRole("tab", { name: "出院批量导入" })));
  fireEvent.mouseDown(screen.getByRole("tab", { name: "出院批量导入" }), { button: 0, ctrlKey: false });
  await waitFor(() => assert.ok(screen.getAllByRole("button", { name: "详情" }).length > 0));
  fireEvent.click(screen.getAllByRole("button", { name: "详情" })[0]);
  await waitFor(() => assert.deepEqual(replaced, ["/med-cases/import?task_id=t-9"]));
  await waitFor(() => assert.ok(screen.getByText("任务详情")));
});

test("导入服务未配置时只显示未开通提示，历史表不另报加载失败", async (t) => {
  const { render, screen, waitFor, cleanup } = await import("@testing-library/react");
  t.after(cleanup);
  search = "";
  t.mock.method(globalThis, "fetch", async () => Response.json(
    { detail: "病案导入服务尚未开通，请联系管理员" }, { status: 503 }));

  render(<MedCaseImport />);

  await waitFor(() => assert.ok(screen.getAllByText(/病案导入服务尚未开通/).length > 0));
  await waitFor(() => assert.ok(screen.getByText("导入服务开通后，这里会列出导入记录")));
  assert.equal(screen.queryByText("历史记录加载失败，请重试"), null);
});
