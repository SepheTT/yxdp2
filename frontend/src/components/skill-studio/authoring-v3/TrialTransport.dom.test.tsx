/** Real headless TestRunner transport; fake HTTP and persisted owner, never network/model. */
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent, localStorage: dom.window.localStorage,
  requestAnimationFrame: (cb: FrameRequestCallback) => dom.window.setTimeout(() => cb(0), 0),
  cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id), getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  IS_REACT_ACT_ENVIRONMENT: true, React })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
let mode = "success";
const requests: any[] = [];
const snapshots: any[] = [];
const realApi = require("@/lib/api");
const resolved = require.resolve("@/lib/api");
require.cache[resolved] = { id: resolved, filename: resolved, loaded: true, exports: { ...realApi,
  getSavedVersionPreview: async (id: string) => ({ run_id: id, skill_id: "skill", skill_version_id: "version", run_purpose: "studio_eval",
    status: mode === "failed" ? "failed" : "success", output: "持久答案", error_text: mode === "failed" ? "authoring_result_text_empty" : null,
    artifacts: [], warnings: [] }),
} } as never;
globalThis.fetch = async (url: any, init: any) => {
  requests.push({ url: String(url), payload: JSON.parse(init.body), signal: init.signal });
  if (mode === "network") throw new Error("连接中断");
  // Like a browser: an abort before the response arrives rejects the request.
  await new Promise(resolve => setTimeout(resolve, 0));
  if (init.signal?.aborted) throw Object.assign(new Error("aborted"), { name: "AbortError" });
  return { ok: mode !== "http", status: 422, headers: { get: () => mode === "no-id" ? null : "run" },
    text: async () => JSON.stringify({ detail: { error: "missing_required_fields", fields: ["input"] } }),
    body: { getReader: () => ({ read: async () => {
      if (mode === "broken-stream") throw new Error("流已断开");
      return { done: true };
    } }) },
  } as any;
};
const { render, cleanup, waitFor } = require("@testing-library/react");
const { default: TestRunner } = require("@/components/skill-editor/TestRunner");
async function run(strict = false) {
  const runner = <TestRunner promptTemplate="" inputs={{ input: "  原文\n " }} inputFiles={["sample"]}
    modelConfig={{ model: "", temperature: 0, max_tokens: 0 }} skillId="skill" skillVersionId="version"
    savedVersionPreview hideControls suppressDetailPolling autoRunToken={1} onSavedVersionRunChange={(s: unknown) => snapshots.push(s)} />;
  render(strict ? <React.StrictMode>{runner}</React.StrictMode> : runner);
  return waitFor(() => {
    const final = snapshots.at(-1);
    assert.equal(final?.running, false);
    assert.ok(final?.error || ["success", "failed"].includes(final?.detail?.status));
    return final;
  });
}
afterEach(() => { cleanup(); requests.length = 0; snapshots.length = 0; mode = "success"; });
test("real saved-version transport uses exact version, input body and file ID without model overrides", async () => {
  const final = await run();
  assert.ok(requests[0].url.endsWith("/skill-editor/skill/versions/version/preview-stream"));
  assert.deepEqual(requests[0].payload, { inputs: { input: "  原文\n " }, input_files: ["sample"], runtime_options: {} });
  assert.equal(final.detail.status, "success"); assert.equal(final.running, false);
});
test("missing X-Run-Id is a caller-visible failure even when the stream ends", async () => {
  mode = "no-id"; const final = await run(); assert.equal(final.detail, null); assert.equal(final.runId, null);
  assert.match(final.error, /未收到试跑记录编号/);
});
test("HTTP missing inputs carries the existing human-readable reason to the headless caller", async () => {
  mode = "http"; const final = await run(); assert.equal(final.detail, null); assert.match(final.error, /缺少必填输入：input/);
});
test("connection failure cannot fabricate a completed run", async () => {
  mode = "network"; const final = await run(); assert.equal(final.detail, null); assert.equal(final.error, "连接中断");
});
test("broken stream recovers real terminal detail and failed persisted status stays failed", async () => {
  mode = "broken-stream"; let final = await run(); assert.equal(final.detail.output, "持久答案"); assert.equal(final.detail.status, "success");
  cleanup(); snapshots.length = 0; mode = "failed"; final = await run(); assert.equal(final.detail.status, "failed");
  assert.equal(final.detail.error_text, "authoring_result_text_empty");
});
test("the preview API uses the reader reason in the page and keeps the authorized diagnostic", async () => {
  const originalFetch = globalThis.fetch;
  const code = "check_items_host_submission_required";
  const reason = "运行遇到系统错误，请稍后重新运行。";
  globalThis.fetch = async url => {
    assert.match(String(url), /\/skill-editor\/previews\/run$/);
    return new Response(JSON.stringify({ run_id: "run", status: "failed", technical_access: true,
      error_text: code, reader_error_text: reason, answer_diagnostics: [code], trace: { steps: [{ tool: "read_skill_kb_section" }] } }));
  };
  try {
    const detail = await realApi.getSavedVersionPreview("run");
    assert.equal(detail.error_text, reason);
    assert.deepEqual(detail.answer_diagnostics, [code]);
    assert.deepEqual(detail.trace.steps, [{ tool: "read_skill_kb_section" }]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
test("development strict mode remount neither aborts nor duplicates the auto run", async () => {
  const final = await run(true);
  assert.equal(requests.length, 1); assert.equal(requests[0].signal.aborted, false);
  assert.equal(final.detail.status, "success"); assert.equal(final.running, false); assert.equal(final.error, undefined);
});
