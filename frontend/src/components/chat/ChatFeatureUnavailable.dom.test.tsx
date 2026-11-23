import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock, notices } from "./entry-audit-test-support";

const routes: string[] = [];
const router = { replace: (href: string) => routes.push(href) };
let profile: "standard" | "chat_first";
let readFlags = async () => ({ flags: { chat: false, product_shell_v1: false }, available: true });
mock("next/navigation", { useRouter: () => router, useSearchParams: () => new URLSearchParams() });
mock("@/lib/auth-context", { useAuth: () => ({ user: { access_profile: profile }, login() {} }) });
mock("@/lib/api", { ...require("@/lib/api"), getFeatureFlagsResult: () => readFlags() });
mock("./ChatSessionSidebarNav", { ChatSessionSidebarNav: () => null });
mock("./ChatShellHeader", { ChatShellHeader: () => null });
globalThis.fetch = async (url, init) => {
  assert.match(String(url), /\/auth\/login$/);
  assert.equal(init?.method, "POST");
  return Response.json({ data: { user_id: "synthetic", role: "member", access_profile: profile } });
};

const { render, cleanup, fireEvent, waitFor, act } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const LoginPage = require("@/app/login/page").default;
const ChatLayout = require("@/app/(reviewer)/chat/layout").default;
afterEach(() => { cleanup(); routes.length = 0; notices.length = 0; });

for (const accessProfile of ["chat_first", "standard"] as const) {
  test(`login explains the actual destination when chat is off (${accessProfile})`, async () => {
    profile = accessProfile;
    const view = render(<LoginPage />);
    fireEvent.change(view.getByLabelText("用户名"), { target: { value: "synthetic" } });
    fireEvent.change(view.getByLabelText("密码"), { target: { value: "synthetic" } });
    fireEvent.submit(view.getByLabelText("用户名").closest("form")!);
    await waitFor(() => assert.deepEqual(routes, [accessProfile === "chat_first" ? "/chat" : "/"]));
    assert.deepEqual(notices, [accessProfile === "chat_first" ? "对话暂不可用" : "对话暂不可用，正在进入首页"]);
  });
}

test("direct chat access explains only the redirect that happens", async () => {
  profile = "chat_first";
  let resolveFlags: (result: Awaited<ReturnType<typeof readFlags>>) => void = () => assert.fail();
  readFlags = () => new Promise((resolve) => { resolveFlags = resolve; });
  const view = render(<ChatLayout><p>合成对话</p></ChatLayout>);
  assert.ok(view.getByText("正在检查对话功能…"));
  const disabled = { flags: { chat: false, product_shell_v1: false }, available: false };
  await act(async () => resolveFlags(disabled));
  assert.ok(view.getByRole("heading", { name: "对话暂不可用" }));
  assert.deepEqual(routes, []);
  assert.equal(notices.some(text => text.includes("首页")), false);
  cleanup();
  readFlags = async () => disabled;
  profile = "standard";
  render(<ChatLayout><p>合成对话</p></ChatLayout>);
  await waitFor(() => assert.deepEqual(routes, ["/"]));
  assert.deepEqual(notices, ["对话暂不可用，正在返回首页"]);
});
