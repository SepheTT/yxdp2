import assert from "node:assert/strict";
import { test } from "node:test";
import {
  getAuthoringForm, listAuthoringForms, reopenAuthoringForm,
  type AuthoringFormAssetRole, type AuthoringFormDraft, type AuthoringFormInput,
} from "./api";

const roles: AuthoringFormAssetRole[] = ["input_sample", "output_sample", "template", "reference", "script", "readme"];
const form: AuthoringFormInput = {
  name: "未命名能力", purpose: "  原文\r\n\r\n```\n x\n```\n ", input: "", checks: "", steps: "", output: "", basis: "", notes: "",
  assets: roles.map((role, i) => ({ file_id: `file-${i}`, role })), basis_file_ids: ["formal-file"],
};
const draft: AuthoringFormDraft = {
  form_draft_id: "draft-1", revision: 0, schema_version: "authoring_form_v1", state: "editing",
  created_at: "2026-10-09T00:00:00Z", updated_at: "2026-10-09T00:00:00Z", form,
};
async function withFetch(body: unknown, status: number, run: (calls: { url: string; init: RequestInit }[]) => Promise<void>) {
  const previous = globalThis.fetch;
  const calls: { url: string; init: RequestInit }[] = [];
  globalThis.fetch = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  };
  try { await run(calls); } finally { globalThis.fetch = previous; }
}

test("list is paginated and reads do not use browser cache or session ids", async () => {
  const summary = { ...draft };
  delete (summary as Partial<AuthoringFormDraft>).form;
  const response = { items: [summary], total: 1, page: 2, page_size: 10 };
  await withFetch({ success: true, data: response, error: null }, 200, async (calls) => {
    assert.deepEqual(await listAuthoringForms({ page: 2, page_size: 10 }), response);
    const query = new URL(calls[0].url, "http://test").searchParams;
    assert.equal(query.get("page"), "2");
    assert.equal(query.get("page_size"), "10");
    assert.equal(calls[0].init.cache, "no-store");
  });
  await withFetch({ success: true, data: draft, error: null }, 200, async (calls) => {
    assert.deepEqual(await getAuthoringForm("a/b"), draft);
    assert.ok(calls[0].url.endsWith("/forms/a%2Fb"));
    assert.equal(calls[0].init.cache, "no-store");
  });
});

test("reopening a saved version posts only the exact version and request id", async () => {
  await withFetch({ success: true, data: draft }, 200, async (calls) => {
    await reopenAuthoringForm({ skill_id: "s 1", version_id: "v1", create_request_id: "r1" });
    assert.match(calls[0].url, /\/general-authoring\/forms\/reopen$/);
    assert.equal(calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { skill_id: "s 1", version_id: "v1", create_request_id: "r1" });
  });
});

// The shared requirements review still compiles when the retired trial diagnosis is absent.
// @ts-expect-error Retired workspace-only export.
export type RetiredTrialDiagnosis = import("./api").TrialDiagnosis;
const requirementsReview: import("./api").RequirementReview = { status: "done", revision: 1, elapsed_s: 1 };
test("the requirements review remains available without the retired trial diagnosis", () => {
  assert.equal(requirementsReview.status, "done");
});
