import assert from "node:assert/strict";
import { test } from "node:test";
import React, { useState } from "react";
import { JSDOM } from "jsdom";

test("FileX binding saves and removes a binding, preserves it on failure, and clears the password on close", async (t) => {
  const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
  const browserGlobals = {
    window: dom.window,
    document: dom.window.document,
    navigator: dom.window.navigator,
    HTMLElement: dom.window.HTMLElement,
    HTMLInputElement: dom.window.HTMLInputElement,
    MutationObserver: dom.window.MutationObserver,
    Node: dom.window.Node,
    NodeFilter: dom.window.NodeFilter,
    CustomEvent: dom.window.CustomEvent,
    Event: dom.window.Event,
    FormData: dom.window.FormData,
    getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
    localStorage: dom.window.localStorage,
    React,
  };
  for (const [key, value] of Object.entries(browserGlobals)) {
    Object.defineProperty(globalThis, key, { value, configurable: true });
  }
  const { act, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { FilexBindingDialog } = await import("./filex-binding-dialog");
  // 解除绑定改用页面内确认框（ui/confirm），测试需挂上确认框宿主并点“确定”。
  const { ConfirmHost } = await import("@/components/ui/confirm");
  let finishPut: (result: Response) => void = () => {};
  const requests: { url: RequestInfo | URL; init?: RequestInit }[] = [];
  t.mock.method(globalThis, "fetch", (url: RequestInfo | URL, init?: RequestInit) => {
    requests.push({ url, init });
    if (init?.method === "PUT") {
      return new Promise<Response>((resolve) => { finishPut = resolve; });
    }
    return Promise.resolve(Response.json({ success: true, data: { has_filex_binding: false }, error: null }));
  });

  function Harness() {
    const [bound, setBound] = useState(true);
    const [open, setOpen] = useState(true);
    return (
      <>
        <button onClick={() => setOpen(true)}>打开绑定</button>
        <span>{bound ? "列表已绑定" : "列表未绑定"}</span>
        <ConfirmHost />
        {open ? (
          <FilexBindingDialog
            user={{ user_id: "user/id", username: "demo", has_filex_binding: bound }}
            onClose={() => setOpen(false)}
            onSaved={(userId, isBound) => {
              assert.equal(userId, "user/id");
              setBound(isBound);
            }}
          />
        ) : null}
      </>
    );
  }

  const view = render(<Harness />);
  t.after(() => { view.unmount(); dom.window.close(); });
  const password = screen.getByLabelText<HTMLInputElement>("新的个人 Token");
  const token = "synthetic-filex-test-token";
  assert.equal(password.type, "password");
  assert.equal(password.value, "");
  assert.equal(screen.queryByLabelText("FileX 用户 ID"), null);
  assert.equal(screen.queryByLabelText("FileX Token ID"), null);
  fireEvent.change(password, { target: { value: token } });
  assert.ok(password.form);
  act(() => {
    fireEvent.submit(password.form!);
    fireEvent.submit(password.form!);
  });
  assert.equal(requests.length, 1);
  assert.match(String(requests[0].url), /\/users\/user%2Fid\/filex-binding$/);
  assert.deepEqual(JSON.parse(String(requests[0].init?.body)), { token });
  assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "解除绑定" }).disabled, true);
  assert.equal(screen.getByRole<HTMLButtonElement>("button", { name: "取消" }).disabled, true);

  finishPut(Response.json({ detail: token }, { status: 400 }));
  const alert = await screen.findByRole("alert");
  assert.equal(alert.textContent, "请核对 xFile 个人 Token 及其读取权限。");
  assert.ok(screen.getByText("列表已绑定"));

  fireEvent.submit(password.form!);
  const configurationError = "请将当前 SaaS 页面来源加入 CORS_ALLOW_ORIGINS";
  finishPut(Response.json({ detail: configurationError }, { status: 503 }));
  assert.equal((await screen.findByRole("alert")).textContent, configurationError);

  fireEvent.click(screen.getByRole("button", { name: "关闭" }));
  assert.equal(screen.queryByRole("dialog"), null);
  fireEvent.click(screen.getByRole("button", { name: "打开绑定" }));
  assert.equal(screen.getByLabelText<HTMLInputElement>("新的个人 Token").value, "");
  fireEvent.click(screen.getByRole("button", { name: "解除绑定" }));
  fireEvent.click(await screen.findByRole("button", { name: "确定" }));
  await waitFor(() => assert.ok(screen.getByText("列表未绑定")));
  assert.equal(requests.length, 3);
  assert.equal(requests[2].init?.method, "DELETE");
  assert.equal(requests[2].init?.body, undefined);
  assert.equal(screen.queryByRole("dialog"), null);

  fireEvent.click(screen.getByRole("button", { name: "打开绑定" }));
  fireEvent.change(screen.getByLabelText("个人 Token"), { target: { value: token } });
  fireEvent.click(screen.getByRole("button", { name: "绑定 Token" }));
  assert.equal(requests[3].init?.method, "PUT");
  finishPut(Response.json({ success: true, data: { has_filex_binding: true }, error: null }));
  await waitFor(() => assert.ok(screen.getByText("列表已绑定")));
  assert.equal(screen.queryByRole("dialog"), null);
});
