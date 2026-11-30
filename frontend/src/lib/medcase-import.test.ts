import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import type { IncomingMessage } from "node:http";
import { resolve } from "node:path";
import { test } from "node:test";
import { JSDOM } from "jsdom";
import type { Rewrite } from "next/dist/lib/load-custom-routes";
import { getPathMatch } from "next/dist/shared/lib/router/utils/path-match";
import { parseUrl } from "next/dist/shared/lib/router/utils/parse-url";
import { matchHas, prepareDestination } from "next/dist/shared/lib/router/utils/prepare-destination";
import type { ImportBatch } from "./medcase-import";

const importService = (async () => {
  const previous = process.env.NEXT_PUBLIC_MED_EXT_API;
  process.env.NEXT_PUBLIC_MED_EXT_API = "http://192.0.2.10:18080/";
  try {
    return await import("./medcase-import");
  } finally {
    if (previous === undefined) delete process.env.NEXT_PUBLIC_MED_EXT_API;
    else process.env.NEXT_PUBLIC_MED_EXT_API = previous;
  }
})();

test("Next.js forwards /aimcapi to the fixed import server regardless of request host and environment", () => {
  const readRewrite = (nodeEnv: "development" | "production", overrides: Record<string, string> = {}): Rewrite =>
    JSON.parse(execFileSync(process.execPath, ["-e", "require('./next.config.js')(require('next/constants').PHASE_DEVELOPMENT_SERVER).rewrites()" +
      ".then((rules) => process.stdout.write(JSON.stringify(rules.find((rule) => rule.source === '/aimcapi/:path*'))))"], {
      cwd: resolve(__dirname, "../.."),
      env: { NODE_ENV: nodeEnv, ...overrides },
      encoding: "utf8",
    }));

  const hosts = [
    "192.0.2.10",
    "192.0.2.10:3000",
    "192.0.2.20",
    "192.0.2.20:8080",
    "medcase.example.test",
    "MEDCASE.Example.Test:443",
    "localhost",
    "localhost:3000",
  ];
  const paths = [
    "/aimcapi",
    "/aimcapi/medical-record-import",
    "/aimcapi/medical-record-import/tasks?page=1&page_size=20",
    "/aimcapi/medical-record-import/batch/batch%2Fa",
    "/aimcapi/tasks?page=2&page_size=50&scope=mine&status=4",
    "/aimcapi/tasks/taskInfo?task_id=task%2Fb&include_logs=false",
    "/aimcapi/tasks/task%2Fb/logs?limit=50&tag=first&tag=second",
  ];
  const envOverrides: Record<string, string>[] = [
    {},
    { MEDCASE_IMPORT_API_URL: "http://backend-override.test:19090" },
    { VITE_MED_EXT_API: "http://vite-override.test:19090" },
    { NEXT_PUBLIC_MED_EXT_API: "http://public-override.test:19090" },
  ];
  for (const nodeEnv of ["development", "production"] as const) {
    for (const overrides of envOverrides) {
      const rewrite = readRewrite(nodeEnv, overrides);
      assert.equal(rewrite.has, undefined);
      const matchPath = getPathMatch(rewrite.source);
      for (const host of hosts) {
        for (const path of paths) {
          const original = parseUrl(path);
          const pathParams = matchPath(original.pathname);
          const hasParams = matchHas({ headers: { host } } as IncomingMessage, original.query, rewrite.has);
          assert.ok(pathParams, `${nodeEnv}: ${path}`);
          assert.ok(hasParams, `${nodeEnv}: ${host}`);
          const { parsedDestination } = prepareDestination({
            appendParamsToQuery: true,
            destination: rewrite.destination,
            params: { ...pathParams, ...hasParams },
            query: original.query,
          });
          assert.equal(parsedDestination.protocol, "http:");
          assert.equal(parsedDestination.hostname, "192.0.2.10");
          assert.equal(parsedDestination.port, "18080");
          assert.equal(parsedDestination.pathname, original.pathname);
          assert.deepEqual(parsedDestination.query, original.query);
        }
      }
    }
  }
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

test("task polling uses source headers and mutations go through the authenticated platform", async (t) => {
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
  assert.equal(MED_EXT_API, "/aimcapi");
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
    [`/aimcapi/medical-record-import/tasks?page=1&page_size=20`, "GET"],
    [`/aimcapi/medical-record-import/batch/batch%2Fa`, "GET"],
    [`${API_BASE}/medcase-import/retry`, "POST"],
    [`/aimcapi/tasks?page=2&page_size=50&scope=all&status=4`, "GET"],
    [`/aimcapi/tasks/taskInfo?task_id=task%2Fb&include_logs=false`, "GET"],
    [`/aimcapi/tasks/task%2Fb/logs?limit=50`, "GET"],
    [`${API_BASE}/medcase-import/cancel`, "POST"],
    [`${API_BASE}/medcase-import/retry`, "POST"],
  ]);
  for (const { arguments: [url, init] } of calls) {
    if (!url.startsWith("/aimcapi/")) continue;
    assert.equal(init.credentials, "omit");
    assert.deepEqual(init.headers, {
      "X-Ext-Token": "test-token",
      "X-User-Id": "D100001",
      "X-Inst-Id": "H2000",
    });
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
  assert.equal(fetch.mock.calls[0].arguments[0], "/aimcapi/tasks?page=3&page_size=10&scope=mine&status=4");
  assert.equal(requestSignal!.aborted, false);
  controller.abort();
  await assert.rejects(pending, { name: "AbortError" });
  assert.equal(requestSignal!.aborted, true);
});
