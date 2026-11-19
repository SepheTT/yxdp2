import assert from "node:assert/strict";
import { test } from "node:test";
import {
  ApiRequestError, adoptRecordQuestionnaire, createAuthoringForm, getAuthoringForm,
  listAuthoringForms, updateAuthoringForm, prepareAuthoringForm, generateAuthoringForm, draftAuthoringFormFromText,
  confirmAuthoringQuestion, completeAuthoringQuestionnaire, confirmAuthoringQuestionGroup, confirmAuthoringShape,
  type AuthoringFormAssetRole, type AuthoringFormDraft, type AuthoringFormInput,
} from "./api";

test('group and shape confirmation send one family and the exact displayed scope/source attestations',async()=>{
  const payload={expected_revision:7,request_id:'group-request',family_id:'G6.availability',group_members_hash:'a'.repeat(64),
    group_readback_hash:'b'.repeat(64),decision_bundle_hash:'c'.repeat(64),targets_before_hash:'d'.repeat(64),displayed_coverage_hash:'e'.repeat(64),
    acknowledges_displayed_scope:true as const,source_context_attestations:{'decision:0':'f'.repeat(64)}};
  await withFetch({success:true,data:{form_draft_id:'same-draft'}},200,async calls=>{
    await confirmAuthoringQuestionGroup('a/b','G6.availability',payload);
    assert.ok(calls[0].url.endsWith('/forms/a%2Fb/question-groups/G6.availability/confirm'));
    assert.deepEqual(JSON.parse(String(calls[0].init.body)),payload);
    const shape={kind:'row' as const,show:'all',fields:[{key:'content',label:'合成内容',type:'text',options:[],multi:false}],sections:[],conclusion:null};
    await confirmAuthoringShape('a/b',7,shape,{...payload,family_id:'G8.shape'});
    assert.deepEqual(JSON.parse(String(calls[1].init.body)),{expected_revision:7,shape,group_confirmation:{...payload,family_id:'G8.shape'}});
    assert.equal(calls.length,2);
  });
});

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

test('record questionnaire adoption sends only the revision and preserves the inapplicable detail code', async () => {
  const detail = 'record_questionnaire_adoption_not_applicable';
  await withFetch({detail}, 422, async calls => {
    await assert.rejects(adoptRecordQuestionnaire('a/b', 7), (error: unknown) =>
      error instanceof ApiRequestError && error.status === 422 && error.error_code === detail);
    assert.equal(calls.length, 1);
    assert.ok(calls[0].url.endsWith('/general-authoring/forms/a%2Fb/record-questionnaire'));
    assert.equal(calls[0].init.method, 'POST');
    assert.deepEqual(JSON.parse(String(calls[0].init.body)), {expected_revision: 7});
  });
});

test('questionnaire writes transport only the writable marker and typed edits; actions bind the readback', async () => {
  const marker = {schema_version: 'authoring_questions/v1' as const, original_requirement: '  作者原话\r\n仅、不、除外 '};
  const questionForm = {...form, authoring_questions: marker};
  await withFetch({success:true,data:draft},200,async calls => {
    await createAuthoringForm({create_request_id:'request',form:questionForm,authoring_flow:'questions_v1'});
    await updateAuthoringForm('a/b',{expected_revision:1,form:questionForm,request_id:'edit-request',questionnaire_edits:[
      {action:'add_item',kind:'aspect',label:'合成方面'}]});
    const hashes={answer_hash:'a'.repeat(64),readback_hash:'b'.repeat(64),source_hash:'c'.repeat(64),target_before_hash:'d'.repeat(64)};
    await confirmAuthoringQuestion('a/b','q/1',{expected_revision:2,request_id:'confirm-request',disposition:'author',...hashes});
    await completeAuthoringQuestionnaire('a/b',{expected_revision:3,request_id:'complete-request',readback_hash:'e'.repeat(64)});
    assert.ok(calls[2].url.endsWith('/forms/a%2Fb/questions/q%2F1/confirm'));
    assert.ok(calls[3].url.endsWith('/forms/a%2Fb/complete'));
    assert.deepEqual(JSON.parse(String(calls[0].init.body)).form.authoring_questions,marker);
    assert.deepEqual(JSON.parse(String(calls[2].init.body)),{expected_revision:2,request_id:'confirm-request',disposition:'author',...hashes});
    assert.ok(calls.every(call=>!/(prepare|generate|proposal|session)/.test(call.url)));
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

test('creation availability is a read-only uncached lookup, without draft, model or approval overrides', async () => {
  const { getAuthoringBridgeAvailability } = await import('./api');
  const previous = globalThis.fetch;
  const requests: { url: string; init: RequestInit }[] = [];
  globalThis.fetch = async (url, init = {}) => {
    requests.push({ url: String(url), init });
    return new Response(JSON.stringify({ success: true, data: { available: false, reason: 'bridge_runtime_approval_required' } }),
      { status: 200, headers: { 'content-type': 'application/json' } });
  };
  try {
    assert.deepEqual(await getAuthoringBridgeAvailability(), { available: false, reason: 'bridge_runtime_approval_required' });
    assert.equal(requests.length, 1);
    assert.match(requests[0].url, /\/general-authoring\/forms\/bridge-availability$/);
    assert.equal(requests[0].init.cache, 'no-store');
    assert.equal(requests[0].init.body, undefined);
    assert.ok(!requests[0].init.method || requests[0].init.method === 'GET');
  } finally { globalThis.fetch = previous; }
});
