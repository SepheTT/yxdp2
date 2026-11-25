import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock } from "@/components/chat/entry-audit-test-support";
import { DEFAULT_PLATFORM_APP_NAME } from "./branding-defaults";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });

const { cleanup, render, screen, act, fireEvent, waitFor } =
  require("@testing-library/react") as typeof import("@testing-library/react");
const { BrandingProvider, useBranding } = require("./branding-context") as typeof import("./branding-context");
const { DEFAULT_PLATFORM_BRANDING } = require("./api") as typeof import("./api");

function Probe() {
  const { branding, isLoaded, refreshBranding } = useBranding();
  return <>
    <span role="status">{isLoaded ? branding.app_name : "加载中"}</span>
    <button type="button" onClick={() => void refreshBranding()}>刷新品牌</button>
  </>;
}

function page() {
  return <BrandingProvider><Probe /></BrandingProvider>;
}

afterEach(() => {
  cleanup();
  window.history.replaceState(null, "", "/login");
  document.title = "";
});

test("a failed first brand request leaves the shared initial title in place", async () => {
  assert.equal(DEFAULT_PLATFORM_BRANDING.app_name, DEFAULT_PLATFORM_APP_NAME);
  let respond: (response: Response) => void = () => {};
  globalThis.fetch = async () => new Promise<Response>(resolve => { respond = resolve; });
  document.title = DEFAULT_PLATFORM_APP_NAME;
  render(page());
  assert.equal(document.title, DEFAULT_PLATFORM_APP_NAME);
  assert.equal(screen.getByRole("status").textContent, "加载中");
  await act(async () => respond(new Response(null, { status: 503 })));
  assert.equal(screen.getByRole("status").textContent, DEFAULT_PLATFORM_APP_NAME);
  assert.equal(document.title, DEFAULT_PLATFORM_APP_NAME);
});

test("hydration and a failed browser read preserve the configured server title", async () => {
  let respond: (response: Response) => void = () => {};
  globalThis.fetch = async () => new Promise<Response>(resolve => { respond = resolve; });
  document.title = "服务器合成品牌";
  render(page());
  assert.equal(document.title, "服务器合成品牌");
  await act(async () => respond(new Response(null, { status: 503 })));
  assert.equal(document.title, "服务器合成品牌");
});

test("a successful browser read of the default name replaces an older server title", async () => {
  globalThis.fetch = async () => Response.json({ app_name: DEFAULT_PLATFORM_APP_NAME });
  document.title = "服务器合成品牌";
  render(page());
  await waitFor(() => assert.equal(document.title, DEFAULT_PLATFORM_APP_NAME));
});

test("a saved brand name survives a failed follow-up read", async () => {
  mock("@/components/layout/header", { Header: () => null });
  mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
  const { default: BrandingConfigPage } =
    require("@/app/(admin)/platform-config/branding/page") as typeof import("@/app/(admin)/platform-config/branding/page");
  let patched = false;
  let failedRead = false;
  let finishOldRead: (response: Response) => void = () => {};
  let reads = 0;
  globalThis.fetch = async (input, init) => {
    const path = String(input);
    if (path.endsWith("/settings/branding") && init?.method === "PATCH") {
      assert.equal(JSON.parse(String(init.body)).app_name, "提交品牌");
      patched = true;
      return Response.json({ success: true, data: { app_name: "保存返回品牌" }, error: null });
    }
    assert.ok(path.endsWith("/branding"));
    if (patched) {
      failedRead = true;
      return new Response(null, { status: 503 });
    }
    if (++reads === 2) return new Promise(resolve => { finishOldRead = resolve; });
    return Response.json({ app_name: "旧品牌" });
  };
  document.title = "旧品牌";
  render(<BrandingProvider><BrandingConfigPage /></BrandingProvider>);
  const field = await screen.findByRole("textbox", { name: /产品或项目名称/ });
  fireEvent.change(field, { target: { value: "提交品牌" } });
  fireEvent.click(screen.getByRole("button", { name: "保存配置" }));
  await waitFor(() => assert.ok(failedRead));
  assert.equal(document.title, "保存返回品牌");
  await act(async () => finishOldRead(Response.json({ app_name: "迟到的旧品牌" })));
  assert.equal(document.title, "保存返回品牌");
});

test("a second failed refresh and route metadata resets keep the loaded brand", async () => {
  let requests = 0;
  globalThis.fetch = async () => ++requests === 1
    ? Response.json({ app_name: "合成品牌" })
    : new Response(null, { status: 503 });
  window.history.replaceState(null, "", "/patient-records/fixture");
  document.title = DEFAULT_PLATFORM_APP_NAME;
  render(page());
  await waitFor(() => assert.equal(document.title, "合成品牌"));
  await act(async () => fireEvent.click(screen.getByRole("button", { name: "刷新品牌" })));
  assert.equal(requests, 2);
  assert.equal(document.title, "合成品牌");
  for (const next of ["/patient-records/fixture", "/patient-records", "/patient-records?qref=fixture"]) {
    window.history.replaceState(null, "", next);
    const streamedTitle = document.createElement("title");
    streamedTitle.textContent = DEFAULT_PLATFORM_APP_NAME;
    document.head.querySelector("title")!.replaceWith(streamedTitle);
    await waitFor(() => assert.equal(document.title, "合成品牌"));
  }
  assert.equal(requests, 2);
});
