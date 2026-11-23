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
let pageRows: HisSourceRecord[][] | null = null;
let batchRead: ((id: string, key: string) => Promise<unknown>) | null = null;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  BATCH_OBJECT_MAX: 100,
  listHisSourceRecords: async (...args: unknown[]) => {
    calls.push(args); if (listFailed) throw new Error("temporary");
    if (pageRows) return { total: pageRows.flat().length, items: pageRows[Number(args[2]) / 50] || [] };
    return { total, items: total ? [row] : [] };
  },
  readHisSourceRecord: async (id: string, key: string) => { readKeys.push(key); if (batchRead) return batchRead(id, key); if (failed) { failed = false; throw new Error("temporary"); } return { version: { version_id: "frozen" } }; },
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
  assert.ok(screen.getByText("约 7 条明细")); assert.ok(screen.getByText("尚未读入"));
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
  assert.ok(screen.getByText("约 0 条明细")); assert.ok(screen.getByText("无明细").classList.contains("text-muted-foreground"));
  assert.ok(screen.getByText("最近读入 · 10月9日 00:19"));
  const button = screen.getByRole("button", { name: "读入：院内病案没有明细，无法读入。" });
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

const synthetic = (n: number): HisSourceRecord => ({ ...row, source_record_id: `s${n}`, mc_code: `code-${n}`, detail_count: 3,
  last_read_at: null, last_version_id: null, last_encounter_id: null });

test("selection survives paging; selected records read 3 at a time with one key each and a status per row", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  pageRows = [Array.from({ length: 50 }, (_, n) => synthetic(n)), [synthetic(50), { ...synthetic(51), detail_count: 0 }]];
  const keysById = new Map<string, string[]>();
  let active = 0, peak = 0, failOnce = true;
  batchRead = async (id, key) => {
    keysById.set(id, [...(keysById.get(id) || []), key]);
    active++; peak = Math.max(peak, active);
    await new Promise((resolve) => setTimeout(resolve, 10));
    active--;
    if (id === "s1" && failOnce) { failOnce = false; throw new Error("temporary"); }
    return { version: { version_id: `v-${id}` } };
  };
  const routesBefore = routes.length;
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByText("code-0")));
  assert.ok((screen.getByRole("button", { name: "读入所选" }) as HTMLButtonElement).disabled);
  for (const n of [0, 1, 2, 3]) fireEvent.click(screen.getByLabelText(`选择院内病案 code-${n}`));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() => assert.ok(screen.getByText("code-50")));
  assert.ok((screen.getByLabelText("选择院内病案 code-51") as HTMLInputElement).disabled);
  fireEvent.click(screen.getByLabelText("选择院内病案 code-50"));
  assert.ok(screen.getByText("已选 5 / 100 份"));
  fireEvent.click(screen.getByRole("button", { name: "读入所选" }));
  await waitFor(() => assert.ok(screen.getByText(/已读入 4 份 · 失败 1 份 · 未完成 0 份/)));
  assert.equal(peak, 3);
  await waitFor(() => assert.ok(screen.getByText("code-50")));
  assert.ok(screen.getByText("已读入"));
  fireEvent.click(screen.getByRole("button", { name: "上一页" }));
  await waitFor(() => assert.ok(screen.getByText("code-1")));
  assert.ok(screen.getByText(/^失败：/));
  assert.equal(screen.getAllByText("已读入").length, 3);
  assert.ok(screen.getByText("已选 1 / 100 份"));
  assert.ok((screen.getByLabelText("选择院内病案 code-1") as HTMLInputElement).checked);
  fireEvent.click(screen.getByRole("button", { name: "读入所选" }));
  await waitFor(() => assert.ok(screen.getByText(/已读入 5 份 · 失败 0 份/)));
  const s1 = keysById.get("s1")!;
  assert.equal(s1.length, 2); assert.equal(s1[0], s1[1]);
  const firstKeys = [...keysById.values()].map((keys) => keys[0]);
  assert.equal(new Set(firstKeys).size, 5);
  assert.equal(routes.length, routesBefore);
  cleanup();
  pageRows = null; batchRead = null;
});

test("select / unselect the whole page; selection stops at 100 with a notice", async () => {
  const { render, screen, waitFor, fireEvent, cleanup } = await import("@testing-library/react");
  pageRows = [0, 1, 2].map((page) => Array.from({ length: 50 }, (_, n) => synthetic(page * 50 + n)));
  pageRows[0][0] = { ...pageRows[0][0], detail_count: 0 };
  render(<Harness />);
  await waitFor(() => assert.ok(screen.getByText("code-1")));
  assert.ok(screen.getByText("已选 0 / 100 份"));
  fireEvent.click(screen.getByRole("button", { name: "全选本页" }));
  assert.ok(screen.getByText("已选 49 / 100 份"));
  assert.equal((screen.getByLabelText("选择院内病案 code-0") as HTMLInputElement).checked, false);
  fireEvent.click(screen.getByRole("button", { name: "取消本页" }));
  assert.ok(screen.getByText("已选 0 / 100 份"));
  fireEvent.click(screen.getByRole("button", { name: "全选本页" }));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() => assert.ok(screen.getByText("code-50")));
  fireEvent.click(screen.getByRole("button", { name: "全选本页" }));
  assert.ok(screen.getByText("已选 99 / 100 份"));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await waitFor(() => assert.ok(screen.getByText("code-100")));
  fireEvent.click(screen.getByRole("button", { name: "全选本页" }));
  assert.ok(screen.getByText("已选 100 / 100 份"));
  assert.ok(screen.getByText("最多选 100 份，本页还有 49 份没有勾选。"));
  assert.ok((screen.getByLabelText("选择院内病案 code-100") as HTMLInputElement).checked);
  assert.ok((screen.getByLabelText("选择院内病案 code-101") as HTMLInputElement).disabled);
  assert.ok(screen.getByRole("button", { name: "全选本页" }));
  fireEvent.click(screen.getByRole("button", { name: "清空选择" }));
  assert.ok(screen.getByText("已选 0 / 100 份"));
  assert.equal(screen.queryByText(/最多选 100 份/), null);
  assert.equal((screen.getByLabelText("选择院内病案 code-101") as HTMLInputElement).disabled, false);
  cleanup();
  pageRows = null;
});
