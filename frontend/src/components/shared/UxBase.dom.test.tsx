import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import { AdminTechnicalDetails } from "./AdminTechnicalDetails";
import { PageHeader } from "./PageHeader";
import { RunResultStatusBadge } from "./RunResultStatusBadge";
import { AuthProvider, useAuth } from "@/lib/auth-context";
import { getAuthToken, getUserId, normalizeAccessProfile, setAuthToken, setUserId } from "@/lib/api";
import type { RunResultStatusInput } from "@/lib/run-result-status";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://localhost" });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
for (const name of ["window", "self", "document", "navigator", "localStorage", "HTMLElement", "Node", "Event", "MutationObserver"]) {
  Object.defineProperty(globalThis, name, {
    configurable: true,
    value: name === "window" ? dom.window : dom.window[name],
  });
}

const testing = import("@testing-library/react");
afterEach(async () => {
  (await testing).cleanup();
  dom.window.localStorage.clear();
});

test("PageHeader has an accessible breadcrumb, one page title and an optional description", async () => {
  const { render, screen, within } = await testing;
  const view = render(<PageHeader title="用户管理" description="管理账号和角色。"
    breadcrumbs={[{ label: "管理", href: "/platform-config" }]} />);
  const nav = screen.getByRole("navigation", { name: "面包屑" });
  assert.equal(within(nav).getByRole("link", { name: "管理" }).getAttribute("href"), "/platform-config");
  assert.equal(nav.querySelector('[aria-current="page"]')?.textContent, "用户管理");
  assert.equal(screen.getAllByRole("heading", { level: 1 }).length, 1);
  assert.ok(screen.getByText("管理账号和角色。"));
  view.rerender(<PageHeader title="用户管理" />);
  assert.equal(screen.queryByRole("navigation"), null);
  assert.equal(screen.queryByText("管理账号和角色。"), null);
});

test("the same run paints the same visible badge in three synthetic surfaces", async () => {
  const { render, screen } = await testing;
  const run: RunResultStatusInput = {
    status: "success", result_status_facts: { kind: "check", state: "incomplete", has_issues: true, needs_manual: true },
  };
  render(<>{["首页", "运行记录", "运行详情"].map(name => <section aria-label={name} key={name}>
    <RunResultStatusBadge run={run} />
  </section>)}</>);
  const badges = screen.getAllByText("有问题");
  assert.equal(badges.length, 3);
  assert.ok(badges.every(node => node.classList.contains("text-danger-fg")));
});

test("no badge is rendered for an unavailable status; the page can show its own reason", async () => {
  const { render, screen } = await testing;
  const view = render(<><p>当前无权查看此运行</p><RunResultStatusBadge run={{
    status: "unavailable", result_status_facts: { kind: "check", state: "complete", has_issues: true },
  }} /></>);
  assert.ok(screen.getByText("当前无权查看此运行"));
  assert.equal(view.container.querySelector('[data-slot="badge"]'), null);
});

test("technical details are absent without auth and leave a public reason intact", async () => {
  const { render, screen } = await testing;
  render(<><p>未能核对出处，请重试</p><AdminTechnicalDetails>{() => { throw new Error("must stay unmounted"); }}</AdminTechnicalDetails></>);
  assert.ok(screen.getByText("未能核对出处，请重试"));
  assert.equal(screen.queryByText("技术详情"), null);
});

test("admin disclosure is lazy, intersects the resource grant and drops content on revocation", async t => {
  const { render, screen, fireEvent } = await testing;
  let role = "admin";
  t.mock.method(globalThis, "fetch", async () => ({
    ok: true, json: async () => ({ data: { user_id: "synthetic", username: "synthetic", role } }),
  }));
  let renders = 0;
  function RoleProbe() {
    const { user, loading } = useAuth();
    return !loading && user ? <span data-testid="loaded-role">{user.role}</span> : null;
  }
  const page = (authorized: boolean, key: string) => (
    <AppRouterContext.Provider value={{} as never}><AuthProvider key={key}>
      <RoleProbe />
      <p>本次没查全，可重试。</p>
      <AdminTechnicalDetails authorized={authorized} title="限额技术详情">{() => {
        renders += 1;
        return <pre>diagnostic-only</pre>;
      }}</AdminTechnicalDetails>
    </AuthProvider></AppRouterContext.Provider>
  );
  const view = render(page(true, "admin"));
  assert.equal(screen.queryByText("限额技术详情"), null);
  const summary = await screen.findByText("限额技术详情");
  const details = summary.closest("details")!;
  assert.equal(renders, 0);
  assert.equal(details.open, false);
  details.open = true;
  fireEvent(details, new dom.window.Event("toggle"));
  assert.ok(screen.getByText("diagnostic-only"));
  assert.ok(renders > 0);
  view.rerender(page(false, "admin"));
  assert.equal(screen.queryByText("限额技术详情"), null);
  assert.equal(screen.queryByText("diagnostic-only"), null);
  assert.ok(screen.getByText("本次没查全，可重试。"));

  role = "member";
  view.rerender(page(true, "member"));
  assert.equal((await screen.findByTestId("loaded-role")).textContent, "member");
  assert.equal(screen.queryByText("限额技术详情"), null);
});

for (const credential of ["jwt", "legacy"]) {
  for (const outcome of ["success", "error"]) {
    test(`initial ${credential} ${outcome} cannot overwrite a member login in the same provider`, async t => {
      const { act, render, screen, fireEvent } = await testing;
      setUserId("old-admin");
      if (credential === "jwt") setAuthToken("old-fixture");

      let finishBody!: (value: unknown) => void;
      let rejectBody!: (reason: Error) => void;
      let bodyRead = false;
      const body = new Promise((resolve, reject) => {
        finishBody = resolve;
        rejectBody = reject;
      });
      const fetchMock = t.mock.method(globalThis, "fetch", async (_url: string, _init: RequestInit) => ({
        ok: true,
        json: () => {
          bodyRead = true;
          return body;
        },
      }));
      function Session() {
        const { user, loading, login } = useAuth();
        return <>
          <button type="button" onClick={() => login("new-fixture", {
            user_id: "new-member", username: "new-member", role: "member",
            display_name: null, access_profile: normalizeAccessProfile(null), department: null,
            is_department_head: false, is_clinical_reviewer: false,
          })}>切换账号</button>
          <p>{loading ? "加载账号" : user?.user_id}</p>
          <AdminTechnicalDetails>仅管理员可读</AdminTechnicalDetails>
        </>;
      }
      await act(async () => {
        render(<AppRouterContext.Provider value={{} as never}><AuthProvider><Session /></AuthProvider></AppRouterContext.Provider>);
      });
      assert.ok(bodyRead);
      const headers = new Headers(fetchMock.mock.calls[0]?.arguments[1]?.headers);
      assert.equal(headers.get(credential === "jwt" ? "Authorization" : "X-User-Id"),
        credential === "jwt" ? "Bearer old-fixture" : "old-admin");
      fireEvent.click(screen.getByRole("button", { name: "切换账号" }));
      assert.ok(screen.getByText("new-member"));
      await act(async () => {
        if (outcome === "success") finishBody({ data: { user_id: "old-admin", username: "old-admin", role: "admin" } });
        else rejectBody(new Error("delayed auth response failed"));
      });
      assert.ok(screen.getByText("new-member"));
      assert.equal(screen.queryByText("技术详情"), null);
      assert.equal(getUserId(), "new-member");
      assert.equal(getAuthToken(), "new-fixture");
    });
  }
}
