import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { HisSourceRecord } from "@/lib/api";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "MutationObserver", "getComputedStyle", "Event", "MouseEvent", "CustomEvent", "KeyboardEvent", "DocumentFragment"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React, self: dom.window });
const calls: unknown[][] = [], routes: string[] = [], readKeys: string[] = [];
let failed = true, listFailed = false, total = 51;
let row: HisSourceRecord = { source_record_id: "s", mc_code: "synthetic", visit_type: 2, visit_date: "2026-01-01", detail_count: 7, last_read_at: null, last_version_id: null, last_encounter_id: null };
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  listHisSourceRecords: async (...args: unknown[]) => { calls.push(args); if (listFailed) throw new Error("temporary"); return { total, items: total ? [row] : [] }; },
  readHisSourceRecord: async (_id: string, key: string) => { readKeys.push(key); if (failed) { failed = false; throw new Error("temporary"); } return { version: { version_id: "frozen" } }; },
} } as never;
const navPath = require.resolve("next/navigation");
require.cache[navPath] = { id: navPath, filename: navPath, loaded: true, exports: { useRouter: () => ({ push: (route: string) => routes.push(route) }) } } as never;
function Harness() {
  const [page, setPage] = React.useState(1);
  const { HisSourceList } = require("./HisSourceList");
  return <HisSourceList from={`/patient-records?tab=his${page > 1 ? `&hisPage=${page}` : ""}`} page={page} onPageChange={setPage} />;
}

test("shared table, pagination, Enter/code and immediate/date filters; retry uses same read key", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  assert.ok(screen.getByText("7")); assert.ok(screen.getByText("尚未读入"));
  assert.equal(screen.getByRole("table").getAttribute("data-slot"), "table");
  assert.ok(screen.getAllByRole("columnheader").every((head) => head.classList.contains("text-left")));
  assert.ok(screen.getByText("共 51 条 · 第 1 / 2 页"));
  assert.ok(screen.getByRole("button", { name: "上一页" }).hasAttribute("disabled"));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() => assert.deepEqual(calls.at(-1), ["", "", 50]));
  await waitFor(() => assert.ok(screen.getByText("共 51 条 · 第 2 / 2 页")));
  assert.ok(screen.getByRole("button", { name: "下一页" }).hasAttribute("disabled"));
  fireEvent.change(screen.getByLabelText("病案号"), { target: { value: "test-code" } });
  fireEvent.keyDown(screen.getByLabelText("病案号"), { key: "Enter" });
  await waitFor(() => assert.deepEqual(calls.at(-1), ["test-code", "", 0]));
  fireEvent.change(screen.getByLabelText("就诊日期"), { target: { value: "2026-01-01" } });
  await waitFor(() => assert.deepEqual(calls.at(-1), ["test-code", "2026-01-01", 0]));
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "读入" })));
  fireEvent.click(screen.getByRole("button", { name: "读入" }));
  await waitFor(() => assert.ok(screen.getByRole("alert")));
  assert.ok(screen.getByText("synthetic"));
  fireEvent.click(screen.getByRole("button", { name: "读入" }));
  await waitFor(() => assert.deepEqual(routes, ["/patient-records/uploads/frozen?from=%2Fpatient-records%3Ftab%3Dhis"]));
  assert.equal(readKeys.length, 2); assert.equal(readKeys[0], readKeys[1]);
  cleanup();
});

test("zero details use secondary explanation, disable read and explain on hover", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  row = { ...row, detail_count: 0, last_read_at: "2026-10-08T16:19:25.366059+00:00" };
  const before = readKeys.length;
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByText("无明细")));
  assert.ok(screen.getByText("0")); assert.ok(screen.getByText("无明细").classList.contains("text-muted-foreground"));
  assert.ok(screen.getByText("10月9日 00:19"));
  const button = screen.getByRole("button", { name: /读入/ });
  assert.ok(button.hasAttribute("disabled"));
  assert.equal(button.parentElement?.title, "院内病案没有明细，无法读入。");
  fireEvent.click(button); assert.equal(readKeys.length, before);
  cleanup(); row = { ...row, detail_count: 7, last_read_at: null };
});

test("typing debounce and shared empty/loading/error states", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  fireEvent.change(screen.getByLabelText("病案号"), { target: { value: "debounced" } });
  await waitFor(() => assert.deepEqual(calls.at(-1), ["debounced", "", 0]));
  cleanup(); total = 0;
  render(<Harness />);
  assert.ok(screen.getByRole("status").classList.contains("text-muted-foreground"));
  await waitFor(() => assert.ok(screen.getByText("没有符合当前条件的院内病案。")));
  assert.ok(screen.getByText("没有符合当前条件的院内病案。").parentElement?.classList.contains("border-dashed"));
  assert.equal(screen.queryByRole("table"), null); assert.equal(screen.queryByRole("button", { name: "下一页" }), null);
  cleanup(); total = 1; listFailed = true;
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByRole("alert")));
  listFailed = false; fireEvent.click(screen.getByRole("button", { name: "重试" }));
  await waitFor(() => assert.ok(screen.getByText("synthetic")));
  cleanup();
});

test("read rows link directly to the exact encounter/version and put reread in More", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  row = { ...row, last_read_at: "2026-10-08T16:19:25Z", last_version_id: "version/a", last_encounter_id: "encounter/a" };
  total = 51;
  const before = readKeys.length;
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByRole("link", { name: "查看" })));
  assert.equal(screen.getByRole("link", { name: "查看" }).getAttribute("href"),
    "/patient-records/encounter%2Fa?version=version%2Fa&from=%2Fpatient-records%3Ftab%3Dhis");
  assert.equal(screen.queryByRole("button", { name: "读入" }), null);
  assert.equal(screen.queryByText("重新读入"), null);
  assert.equal(readKeys.length, before);
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() => assert.ok(screen.getByText("共 51 条 · 第 2 / 2 页")));
  assert.equal(new URL(screen.getByRole("link", { name: "查看" }).getAttribute("href")!, "http://local").searchParams.get("from"),
    "/patient-records?tab=his&hisPage=2");
  fireEvent.keyDown(screen.getByRole("button", { name: "更多" }), { key: "Enter" });
  await waitFor(() => assert.ok(screen.getByRole("menuitem", { name: "重新读入" })));
  fireEvent.click(screen.getByRole("menuitem", { name: "重新读入" }));
  await waitFor(() => assert.equal(readKeys.length, before + 1));
  await waitFor(() => assert.equal(routes.at(-1), "/patient-records/uploads/frozen?from=%2Fpatient-records%3Ftab%3Dhis%26hisPage%3D2"));
  cleanup();
});

test("pending identity keeps the version entry; zero details allow View but disable reread with reason", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  row = { ...row, last_version_id: "pending", last_encounter_id: null, detail_count: 0 };
  const before = readKeys.length;
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByRole("link", { name: "查看" })));
  assert.equal(screen.getByRole("link", { name: "查看" }).getAttribute("href"),
    "/patient-records/uploads/pending?from=%2Fpatient-records%3Ftab%3Dhis");
  fireEvent.keyDown(screen.getByRole("button", { name: "更多" }), { key: "Enter" });
  await waitFor(() => assert.ok(screen.getByRole("menuitem", { name: /重新读入/ })));
  const item = screen.getByRole("menuitem", { name: /重新读入/ });
  assert.equal(item.getAttribute("aria-disabled"), "true");
  assert.ok(screen.getByText("院内病案没有明细，无法读入。"));
  fireEvent.click(item);
  assert.equal(readKeys.length, before);
  cleanup();
  // A historical timestamp alone (e.g. all versions voided) cannot enable View.
  row = { ...row, last_version_id: null, detail_count: 7 };
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "读入" })));
  assert.equal(screen.queryByRole("link", { name: "查看" }), null);
  cleanup();
  row = { ...row, last_read_at: null };
});
