import assert from "node:assert/strict";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import type { ImportBatch } from "./medcase-import";

const importService = import("./medcase-import");

test("next.config.js no longer forwards to a hard-coded hospital import server", async () => {
  const config = (await import("../../next.config.js")).default as { rewrites?: () => Promise<{ source: string }[]> };
  const rules = (await config.rewrites?.()) ?? [];
  assert.equal(rules.some((rule) => rule.source.startsWith("/aimcapi")), false);
});

test("batch recovery retains items rejected before the task was queued", async () => {
  const { batchFinished, importStorageKey, mergeImportBatch, normalizeImportCodes, restoreImportBatch,
    validateInpatientCodes } = await importService;
  const batch: ImportBatch = {
    batch_id: "batch", source: "oracle", total: 2,
    items: [
      { mc_code: "A-1", status: "pending", task_id: "task", message: "pending", source: "oracle" },
      { mc_code: "B-2", status: "failed", message: "rejected", source: "oracle" },
    ],
  };
  const key = importStorageKey("platform-admin", "D100001");
  assert.notEqual(key, importStorageKey("other-account", "D100001"));
  const restored = restoreImportBatch({ getItem: (name) => name === key ? JSON.stringify(batch) : null }, key);
  assert.deepEqual(restored, batch);
  const current = { ...batch, items: [{ ...batch.items[0], status: "success" as const }] };
  const merged = mergeImportBatch(batch, current);
  assert.equal(merged.total, 2);
  assert.equal(batchFinished(merged), true);
  assert.deepEqual(merged.items.map((item) => item.mc_code), ["A-1", "B-2"]);
  assert.deepEqual(normalizeImportCodes("A-1，B-2\nA-1"), ["A-1", "B-2"]);
  assert.equal(validateInpatientCodes(["A-1", "B-2"]), null);
  assert.match(validateInpatientCodes(["A"]) ?? "", /格式不正确/);
});

test("import queries and mutations all go through the authenticated platform proxy", async (t) => {
  const { createMedcaseImportApi, MED_EXT_API } = await importService;
  const { API_BASE } = await import("./api");
  const dom = new JSDOM("", { url: "http://127.0.0.1/" });
  Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
  const oldStorage = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
  Object.defineProperty(globalThis, "localStorage", { value: dom.window.localStorage, configurable: true });
  t.after(() => {
    Reflect.deleteProperty(globalThis, "window");
    if (oldStorage) Object.defineProperty(globalThis, "localStorage", oldStorage);
    else Reflect.deleteProperty(globalThis, "localStorage");
    dom.window.close();
  });
  assert.equal(MED_EXT_API, "/medcase-import");
  const fetch = t.mock.method(globalThis, "fetch", async () => Response.json({ success: true }));
  const api = createMedcaseImportApi("D100001");
  await api.listInpatientTasks(1, 20);
  await api.getBatch("batch/a");
  await api.retryBatchTask("task/a");
  await api.listTasks("4", 2, 50);
  await api.getTask("task/b");
  await api.getLogs("task/b");
  await api.taskAction("task/b", "cancel");
  await api.taskAction("task/b", "retry");

  const calls = fetch.mock.calls as unknown as { arguments: [string, RequestInit] }[];
  assert.deepEqual(calls.map(({ arguments: [url, init] }) => [url, init.method]), [
    [`${API_BASE}/medcase-import/medical-record-import/tasks?page=1&page_size=20`, undefined],
    [`${API_BASE}/medcase-import/medical-record-import/batch/batch%2Fa`, undefined],
    [`${API_BASE}/medcase-import/retry`, "POST"],
    [`${API_BASE}/medcase-import/tasks?page=2&page_size=50&scope=all&status=4`, undefined],
    [`${API_BASE}/medcase-import/tasks/taskInfo?task_id=task%2Fb&include_logs=false`, undefined],
    [`${API_BASE}/medcase-import/tasks/task%2Fb/logs?limit=50`, undefined],
    [`${API_BASE}/medcase-import/cancel`, "POST"],
    [`${API_BASE}/medcase-import/retry`, "POST"],
  ]);
  for (const { arguments: [, init] } of calls) {
    const headers = new Headers(init.headers);
    for (const name of ["X-Ext-Token", "X-Inst-Id"]) assert.equal(headers.has(name), false);
  }
  assert.deepEqual(JSON.parse(String(calls[2].arguments[1].body)), { kind: "inpatient", task_id: "task/a" });
  assert.deepEqual(JSON.parse(String(calls[6].arguments[1].body)), { kind: "discharged", task_id: "task/b" });
  assert.deepEqual(JSON.parse(String(calls[7].arguments[1].body)), { kind: "discharged", task_id: "task/b" });
  await assert.rejects(createMedcaseImportApi("").listTasks("all", 1, 20), /未配置医疗外部系统用户 ID/);
  assert.equal(calls.length, 8);
});

test("explicit mine scope retains pagination, status and the caller's abort signal", async (t) => {
  const { createMedcaseImportApi } = await importService;
  const controller = new AbortController();
  let requestSignal: AbortSignal | null = null;
  const fetch = t.mock.method(globalThis, "fetch", async (_url: string, init: RequestInit) => {
    requestSignal = init.signal as AbortSignal;
    return new Promise<Response>((_resolve, reject) => {
      requestSignal!.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError")), { once: true });
    });
  });
  const pending = createMedcaseImportApi("synthetic-ext").listTasks("4", 3, 10, controller.signal, "mine");
  const { API_BASE } = await import("./api");
  assert.equal(fetch.mock.calls[0].arguments[0], `${API_BASE}/medcase-import/tasks?page=3&page_size=10&scope=mine&status=4`);
  assert.equal(requestSignal!.aborted, false);
  controller.abort();
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(requestSignal!.aborted, true);
});
