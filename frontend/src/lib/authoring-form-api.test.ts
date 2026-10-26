import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ApiRequestError, createAuthoringForm, getAuthoringForm,
  listAuthoringForms, updateAuthoringForm, prepareAuthoringForm, generateAuthoringForm, draftAuthoringFormFromText,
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

test("create transports partial raw form and six asset roles without model or owner fields", async () => {
  await withFetch({ success: true, data: draft, error: null }, 200, async (calls) => {
    assert.deepEqual(await createAuthoringForm({ create_request_id: "request", form }), draft);
    assert.ok(calls[0].url.endsWith("/general-authoring/forms"));
    assert.equal(calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { create_request_id: "request", form });
    assert.deepEqual(form.assets.map((a) => a.role), roles);
  });
});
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
test("update preserves raw strings and sends expected_revision", async () => {
  await withFetch({ success: true, data: { ...draft, revision: 1 }, error: null }, 200, async (calls) => {
    assert.equal((await updateAuthoringForm("draft-1", { expected_revision: 0, form })).revision, 1);
    assert.equal(calls[0].init.method, "PUT");
    const payload = JSON.parse(String(calls[0].init.body));
    assert.equal(payload.expected_revision, 0);
    assert.equal(payload.form.purpose, form.purpose);
    assert.deepEqual(Object.keys(payload).sort(), ["expected_revision", "form"]);
  });
});
test("409 and 422 propagate without retrying or changing caller input", async () => {
  for (const status of [409, 422]) {
    await withFetch({ detail: status === 409 ? "form_revision_conflict" : "form_file_not_accessible" }, status, async (calls) => {
      const snapshot = JSON.stringify(form);
      await assert.rejects(updateAuthoringForm("draft-1", { expected_revision: 0, form }), (error: unknown) =>
        error instanceof ApiRequestError && error.status === status);
      assert.equal(calls.length, 1);
      assert.equal(JSON.stringify(form), snapshot);
    });
  }
});
test("prepare and generate bind the saved revision, checks review and explicit mode", async () => {
  const payload = { expected_revision: 2, prepared_hash: "prepared", checks_review_hash: "review", review_mode: "raw_only" as const };
  await withFetch({ success: true, data: { skill_id: "s", version_id: "v", editor_url: "/s" } }, 200, async (calls) => {
    await prepareAuthoringForm("a/b", { expected_revision: 2, retry_checks: true, no_concern_reference_check_ids: ["check_1"] });
    const result = await generateAuthoringForm("a/b", payload);
    assert.equal(result.version_id, "v");
    assert.ok(calls[0].url.endsWith("/forms/a%2Fb/prepare"));
    assert.ok(calls[1].url.endsWith("/forms/a%2Fb/generate"));
    assert.deepEqual(JSON.parse(String(calls[1].init.body)), payload);
  });
});
test("describe first posts only the raw text and propagates the reason code", async () => {
  const text = "  原话\r\n第二行 ";
  const suggestion = { processing: "material", multi_step: false, name: "名称", fallback: false, fallback_reason: null, empty_sections: [],
    sections: { purpose: "原话", input: "", checks: "", steps: "", output: "", basis: "", notes: "第二行" } };
  await withFetch({ success: true, data: suggestion, error: null }, 200, async (calls) => {
    assert.deepEqual(await draftAuthoringFormFromText(text), suggestion);
    assert.ok(calls[0].url.endsWith("/general-authoring/forms/draft-from-text"));
    assert.equal(calls[0].init.method, "POST");
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), { text });
  });
  await withFetch({ detail: "route_unavailable" }, 409, async () => {
    await assert.rejects(draftAuthoringFormFromText(text), (error: unknown) =>
      error instanceof ApiRequestError && error.status === 409 && error.error_code === "route_unavailable");
  });
});
