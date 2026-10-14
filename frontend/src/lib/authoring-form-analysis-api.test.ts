import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ApiRequestError, beginAuthoringFormAnalysis, analyzeAuthoringFormTarget,
  getAuthoringFormAnalysis, cancelAuthoringFormAnalysis,
  type AuthoringFormAnalysis, type AuthoringAnnotation,
} from "./api";

const analysis: AuthoringFormAnalysis = {
  analysis_id: "ana_1", form_draft_id: "f1", revision: 0, form_hash: "form", snapshot_hash: "snapshot", dependency_hash: "deps",
  mode: "ability", available_modes: ["ability", "workflow"], workflow_analysis_available: true,
  status: "ready", scope: ["purpose"], full_scope: false, started_at: 1, deadline: 241, message: null,
  platform_issues: [], targets: [],
};
async function mockFetch(body: unknown, status: number, run: (calls: { url: string; init: RequestInit }[]) => Promise<void>) {
  const previous = globalThis.fetch;
  const calls: { url: string; init: RequestInit }[] = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  try { await run(calls); } finally { globalThis.fetch = previous; }
}

test("initialization sends only saved revision, request and selected ability sections", async () => {
  const payload = { expected_revision: 0, request_id: "request", targets: ["purpose" as const] };
  await mockFetch({ success: true, data: analysis }, 200, async (calls) => {
    assert.deepEqual(await beginAuthoringFormAnalysis("a/b", payload), analysis);
    assert.ok(calls[0].url.endsWith("/forms/a%2Fb/analyses"));
    assert.equal(calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), payload);
    assert.equal(calls.length, 1);
  });
});
test("target/manual retry sends exact attempt without chaining targets", async () => {
  await mockFetch({ success: true, data: analysis }, 200, async (calls) => {
    for (const attempt_id of ["first", "retry"]) {
      await analyzeAuthoringFormTarget("a/b", "ana/x", { target_id: "checks", attempt_id });
    }
    assert.equal(calls.length, 2);
    assert.ok(calls.every((c) => c.url.endsWith("/forms/a%2Fb/analyses/ana%2Fx/targets")));
    assert.deepEqual(calls.map((c) => JSON.parse(String(c.init.body))), [
      { target_id: "checks", attempt_id: "first" }, { target_id: "checks", attempt_id: "retry" },
    ]);
  });
});
test("query bypasses cache and cancellation calls the server lifecycle", async () => {
  await mockFetch({ success: true, data: { ...analysis, status: "cancelled" } }, 200, async (calls) => {
    await getAuthoringFormAnalysis("a/b", "ana/x");
    assert.equal((await cancelAuthoringFormAnalysis("a/b", "ana/x")).status, "cancelled");
    assert.ok(calls[0].url.endsWith("/forms/a%2Fb/analyses/ana%2Fx"));
    assert.equal(calls[0].init.cache, "no-store");
    assert.equal(calls[0].init.body, undefined);
    assert.ok(calls[1].url.endsWith("/forms/a%2Fb/analyses/ana%2Fx/cancel"));
    assert.equal(calls[1].init.method, "POST");
    assert.equal(calls[1].init.body, undefined);
  });
});
test("stale and ability/workflow boundary remain explicit", async () => {
  await mockFetch({ success: true, data: { ...analysis, status: "stale", message: "待重新分析" } }, 200, async () => {
    const result = await getAuthoringFormAnalysis("f1", "ana_1");
    assert.equal(result.status, "stale");
    assert.equal(result.message, "待重新分析");
    assert.equal(result.mode, "ability");
    assert.deepEqual(result.available_modes, ["ability", "workflow"]);
    assert.equal(result.workflow_analysis_available, true);
  });
});
test("409, expiry, platform and service errors do not cause automatic model retries", async () => {
  for (const status of [404, 409, 422, 503]) {
    await mockFetch({ detail: "frozen_reason" }, status, async (calls) => {
      await assert.rejects(analyzeAuthoringFormTarget("f1", "ana_1", { target_id: "purpose", attempt_id: "a1" }),
        (error: unknown) => error instanceof ApiRequestError && error.status === status);
      assert.equal(calls.length, 1);
    });
  }
});
test("saved-form mode mismatch never silently changes the requested mode", async () => {
  await mockFetch({ detail: "form_analysis_mode_mismatch" }, 422, async (calls) => {
    await assert.rejects(beginAuthoringFormAnalysis("f1", { expected_revision: 0, request_id: "wf", mode: "workflow" }));
    assert.equal(JSON.parse(String(calls[0].init.body)).mode, "workflow");
    assert.equal(calls.length, 1);
  });
});
test("annotation contract preserves quote, UTF16 coordinates and host authority", () => {
  const annotation: AuthoringAnnotation = {
    section: "checks", step_id: null, field_key: "checks", id: "ann", quote: "😀原文\r\n", kind: "must_fix", category: "platform_limit",
    problem: "平台问题", advice: "修改后重新核对", cannot_do_id: "rule", source: "platform",
    anchor: { status: "unique", start_utf16: 0, end_utf16: 6, matches: [{ start_utf16: 0, end_utf16: 6 }] }, related_locations: [],
    rule_evidence: { code: "form_email_unavailable", owner_ref: "authoring_form_compile_service.operation_requirements", fact_hash: "hash" },
  };
  assert.equal(annotation.quote.slice(annotation.anchor.start_utf16!, annotation.anchor.end_utf16!), annotation.quote);
  assert.equal(annotation.rule_evidence!.code, "form_email_unavailable");
});

test("workflow transport preserves selected card IDs and exact workflow mode", async () => {
  const payload = { expected_revision: 3, request_id: "workflow", mode: "workflow" as const, targets: ["output", "step:stable_card"] };
  await mockFetch({ success: true, data: { ...analysis, mode: "workflow", scope: payload.targets } }, 200, async calls => {
    const result = await beginAuthoringFormAnalysis("f1", payload);
    assert.equal(result.mode, "workflow"); assert.deepEqual(result.scope, payload.targets);
    await analyzeAuthoringFormTarget("f1", result.analysis_id, { target_id: "step:stable_card", attempt_id: "one" });
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), payload);
    assert.deepEqual(JSON.parse(String(calls[1].init.body)), { target_id: "step:stable_card", attempt_id: "one" });
    assert.equal(calls.length, 2);
  });
});
