/**
 * Run contract round-trip tests for useSkillEditorState conversion functions.
 * Run with: npx tsx src/components/skill-editor/useSkillEditorState.run-contract.test.ts
 */
import assert from "node:assert/strict";
import {
  applySkillScopeToDraft,
  createEmptyEditorDraft,
  versionToEditorDraft,
  editorDraftToPayload,
} from "./useSkillEditorState";
import { createDefaultLaunchContract, createDefaultRunContract } from "./types";
import type { SkillVersion } from "../../lib/api";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (e) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${e}`);
    failed++;
  }
}

test("new policy inherits host budgets and old explicit limits round-trip", () => {
  const draft = createEmptyEditorDraft();
  const policy = JSON.parse(draft.agent_policy_text || "{}");
  assert.equal(policy.max_steps, undefined);
  assert.equal(policy.timeout_seconds, undefined);
  const legacy = versionToEditorDraft({
    skill_version_id: "legacy", skill_id: "s", runtime_mode: "deep_agent",
    execution_protocol: "tool_runtime_v1", agent_policy_json: JSON.stringify({max_steps:10, timeout_seconds:120}),
  } as SkillVersion);
  const payload = editorDraftToPayload(legacy);
  assert.deepEqual(payload.agent_policy, {max_steps:10, timeout_seconds:120});
});

const baseVersion: SkillVersion = {
  skill_version_id: "v1",
  skill_id: "s1",
  version_label: "draft",
  logic_notes: "test",
  input_schema: { source: "prompt_editor", fields: [] },
  output_schema: {},
  section_schema: {
    schema_id: "chart_qc_inpatient_v1",
    sections: [{ code: "admission_note" }, { code: "discharge_note" }],
  },
  facts_contract: {
    required_facts: ["chief_complaint", "medication_names"],
  },
  report_template: {
    sections: [{ key: "summary" }, { key: "findings" }, { key: "actions" }],
  },
  authoring_meta: {
    checkpoints: ["schema-reviewed"],
  },
  rule_templates: [],
  risk_mapping_rules: [],
  compiled_dsl: {},
  validation_messages: [],
  is_published: false,
  created_at: "2026-01-01T00:00:00Z",
  skill_config: {
    required_case_views: ["patient_facts", "clinical_typing"],
    required_assets: ["rule_assets", "reference_kb"],
    run_contract: {
      needs_case: true,
      supports_case_upload: true,
      needs_data_source: false,
      needs_kb_selector: true,
      needs_rule_selector: false,
    },
    derived_views: {
      enabled: true,
      optional_views: ["clinical_phase_draft", "risk_event_draft"],
      required_local_views: ["medication_timeline_draft"],
      persistence: "run_local",
    },
    evidence_policy: { priority: ["rule_asset"] },
  },
  launch_contract: {
    mode: "job",
    entry_label: "开始分析",
    result_surface: "review_detail",
    supports_inline_edit: false,
    export_formats: [],
    history_mode: "runs",
  },
};

test("versionToEditorDraft extracts run_contract from skill_config", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.deepEqual(draft.run_contract, {
    needs_case: true,
    supports_case_upload: true,
    needs_data_source: false,
    needs_kb_selector: true,
    needs_rule_selector: false,
  });
});

test("versionToEditorDraft hydrates explicit launch_contract when present", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.deepEqual(draft.launch_contract, baseVersion.launch_contract);
});

test("versionToEditorDraft hydrates entry_shell_policy and normalizes it by scope", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    skill_scope: "general",
    entry_shell_policy: "chat",
  });
  assert.equal(draft.entry_shell_policy, "chat");

  const caseDraft = versionToEditorDraft({
    ...baseVersion,
    skill_scope: "case",
    entry_shell_policy: "chat",
  });
  assert.equal(caseDraft.entry_shell_policy, "auto");
});

test("versionToEditorDraft maps legacy general_run entry shell policy to chat for general skills", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    skill_scope: "general",
    entry_shell_policy: "general_run" as any,
  });
  assert.equal(draft.entry_shell_policy, "chat");
});

test("versionToEditorDraft preserves _rawSkillConfig for merge-safe saves", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.equal(
    (draft._rawSkillConfig as any)?.evidence_policy?.priority?.[0],
    "rule_asset",
    "_rawSkillConfig must carry non-run_contract fields"
  );
});

test("versionToEditorDraft hydrates platform authoring fields as first-class draft state", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.equal((draft.section_schema as any)?.schema_id, "chart_qc_inpatient_v1");
  assert.equal((draft.facts_contract as any)?.required_facts?.length, 2);
  assert.equal((draft.report_template as any)?.sections?.length, 3);
  assert.equal((draft.authoring_meta as any)?.checkpoints?.[0], "schema-reviewed");
});

test("versionToEditorDraft extracts required_case_views / required_assets / derived_views", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.deepEqual(draft.required_case_views, ["patient_facts", "clinical_typing"]);
  assert.deepEqual(draft.required_assets, ["rule_assets", "reference_kb"]);
  assert.deepEqual(draft.derived_views, {
    enabled: true,
    optional_views: ["clinical_phase_draft", "risk_event_draft"],
    required_local_views: ["medication_timeline_draft"],
    persistence: "run_local",
  });
});

test("versionToEditorDraft removes optional/required derived view overlaps", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    skill_config: {
      ...baseVersion.skill_config,
      derived_views: {
        enabled: true,
        optional_views: ["clinical_phase_draft", "risk_event_draft"],
        required_local_views: ["clinical_phase_draft"],
      },
    },
  });
  assert.deepEqual(draft.derived_views.optional_views, ["risk_event_draft"]);
  assert.deepEqual(draft.derived_views.required_local_views, ["clinical_phase_draft"]);
});

test("versionToEditorDraft hydrates empty config with safe defaults", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    skill_config: null,
    launch_contract: null,
  });
  assert.deepEqual(draft.required_case_views, []);
  assert.deepEqual(draft.required_assets, []);
  assert.deepEqual(draft.derived_views, {
    enabled: false,
    optional_views: [],
    required_local_views: [],
    persistence: "run_local",
  });
  assert.deepEqual(draft.run_contract, {
    needs_case: true,
    supports_case_upload: true,
    needs_data_source: false,
    needs_kb_selector: false,
    needs_rule_selector: false,
  });
  assert.deepEqual(draft.launch_contract, createDefaultLaunchContract("case", "default"));
  assert.equal(draft.entry_shell_policy, "auto");
});

test("editorDraftToPayload includes merged skill_config (run_contract + config fields + preserved fields)", () => {
  const draft = versionToEditorDraft(baseVersion);
  const payload = editorDraftToPayload(draft);
  const sc = payload.skill_config as Record<string, unknown>;
  assert.ok(sc, "skill_config must be present");
  assert.deepEqual((sc.run_contract as any).needs_kb_selector, true);
  assert.deepEqual((sc.required_case_views as any[])[0], "patient_facts");
  assert.deepEqual((sc.required_assets as any[])[0], "rule_assets");
  assert.deepEqual((sc.derived_views as any).required_local_views[0], "medication_timeline_draft");
  assert.deepEqual((sc.evidence_policy as any).priority[0], "rule_asset");
  assert.equal((payload.section_schema as any)?.schema_id, "chart_qc_inpatient_v1");
  assert.equal((payload.facts_contract as any)?.required_facts?.length, 2);
  assert.equal((payload.report_template as any)?.sections?.length, 3);
  assert.equal((payload.authoring_meta as any)?.checkpoints?.[0], "schema-reviewed");
});

test("editorDraftToPayload removes legacy meta keys from _rawSkillConfig passthrough", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    skill_config: {
      ...baseVersion.skill_config,
      skill_scope: "general",
      capability_type: "chart_qc",
    },
  });
  const payload = editorDraftToPayload(draft);
  const sc = payload.skill_config as Record<string, unknown>;
  assert.equal("skill_scope" in sc, false);
  assert.equal("capability_type" in sc, false);
});

test("editorDraftToPayload reflects run_contract mutations from SET_RUN_CONTRACT", () => {
  const draft = versionToEditorDraft(baseVersion);
  const updatedDraft = { ...draft, run_contract: { ...draft.run_contract, needs_rule_selector: true } };
  const payload = editorDraftToPayload(updatedDraft);
  assert.equal((payload.skill_config as any).run_contract.needs_rule_selector, true);
  assert.equal((payload.skill_config as any).run_contract.needs_kb_selector, true);
});

test("editorDraftToPayload omits brand-new platform fields when draft keeps them undefined", () => {
  const draft = createEmptyEditorDraft("case");
  const payload = editorDraftToPayload(draft);
  assert.equal("section_schema" in payload, false);
  assert.equal("facts_contract" in payload, false);
  assert.equal("report_template" in payload, false);
  assert.equal("authoring_meta" in payload, false);
});

test("applySkillScopeToDraft normalizes incompatible entry_shell_policy values", () => {
  const generalDraft = createEmptyEditorDraft("general");
  const caseDraft = applySkillScopeToDraft(
    { ...generalDraft, entry_shell_policy: "chat" },
    "case",
  );
  assert.equal(caseDraft.entry_shell_policy, "auto");
});

test("editorDraftToPayload preserves explicit null platform fields from hydrated legacy versions", () => {
  const draft = versionToEditorDraft({
    ...baseVersion,
    section_schema: null,
    facts_contract: null,
    report_template: null,
    authoring_meta: null,
  });
  const payload = editorDraftToPayload(draft);
  assert.equal(payload.section_schema, null);
  assert.equal(payload.facts_contract, null);
  assert.equal(payload.report_template, null);
  assert.equal(payload.authoring_meta, null);
});

test("applySkillScopeToDraft('general') clears required_case_views and forces general run_contract flags", () => {
  const draft = versionToEditorDraft(baseVersion);
  const updated = applySkillScopeToDraft(draft, "general");
  assert.deepEqual(updated.required_case_views, []);
  assert.equal(updated.run_contract.needs_case, false);
  assert.equal(updated.run_contract.supports_case_upload, false);
  assert.equal(updated.run_contract.needs_kb_selector, true);
  assert.equal(updated.launch_contract.mode, "job");
});

test("applySkillScopeToDraft('case') restores case run_contract flags", () => {
  const draft = createEmptyEditorDraft("general");
  const updated = applySkillScopeToDraft(
    {
      ...draft,
      run_contract: {
        ...draft.run_contract,
        needs_data_source: true,
      },
    },
    "case",
  );
  assert.equal(updated.run_contract.needs_case, true);
  assert.equal(updated.run_contract.supports_case_upload, true);
  assert.equal(updated.run_contract.needs_data_source, true);
});

test("createDefaultRunContract('case'): needs_case=true, supports_case_upload=true", () => {
  const rc = createDefaultRunContract("case");
  assert.equal(rc.needs_case, true, "case scope: needs_case must be true");
  assert.equal(rc.supports_case_upload, true, "case scope: supports_case_upload must be true");
  assert.equal(rc.needs_kb_selector, false);
  assert.equal(rc.needs_rule_selector, false);
  assert.equal(rc.needs_data_source, false);
});

test("createDefaultRunContract('general'): needs_case=false, supports_case_upload=false", () => {
  const rc = createDefaultRunContract("general");
  assert.equal(rc.needs_case, false, "general scope: needs_case must be false");
  assert.equal(rc.supports_case_upload, false, "general scope: supports_case_upload must be false");
  assert.equal(rc.needs_kb_selector, false);
});

test("createDefaultRunContract('unknown') falls back to case-like (aligned with backend infer_skill_scope)", () => {
  const rc = createDefaultRunContract("unknown_scope");
  assert.equal(rc.needs_case, true, "unknown scope: should default to case-like (needs_case=true)");
  assert.equal(rc.supports_case_upload, true, "unknown scope: should default to case-like (supports_case_upload=true)");
});

test("createDefaultLaunchContract('general') defaults to chat", () => {
  const contract = createDefaultLaunchContract("general", "default");
  assert.equal(contract.mode, "chat");
  assert.equal(contract.result_surface, "chat_session");
});

test("createDefaultLaunchContract('case', 'deep_agent') defaults to workspace", () => {
  const contract = createDefaultLaunchContract("case", "deep_agent");
  assert.equal(contract.mode, "workspace");
  assert.equal(contract.result_surface, "workspace_editor");
});

// ─── Three-value semantic tests (undefined / null / object) ─────────

test("versionToEditorDraft preserves undefined section_schema as undefined (carry-forward)", () => {
  // When backend returns a version without section_schema, the draft should be undefined (inherit)
  const version: SkillVersion = {
    ...baseVersion,
    // section_schema not set → property is undefined on the version object
  };
  // Delete the field to simulate backend not returning it
  delete (version as Record<string, unknown>).section_schema;
  const draft = versionToEditorDraft(version);
  assert.equal(draft.section_schema, undefined, "missing field → undefined (inherit)");
});

test("versionToEditorDraft preserves explicit null section_schema as null (explicit clear)", () => {
  const version: SkillVersion = {
    ...baseVersion,
    section_schema: null as unknown as undefined,
  };
  const draft = versionToEditorDraft(version);
  assert.equal(draft.section_schema, null, "explicit null → null (explicit clear)");
});

test("versionToEditorDraft preserves object section_schema as object (override)", () => {
  const obj = { schema_id: "test", sections: [{ code: "a" }] };
  const version: SkillVersion = {
    ...baseVersion,
    section_schema: obj as unknown as undefined,
  };
  const draft = versionToEditorDraft(version);
  assert.deepStrictEqual(draft.section_schema, obj, "object → object (override)");
});

test("editorDraftToPayload omits undefined fields, sends null fields, sends object fields", () => {
  const draft = createEmptyEditorDraft("case");
  draft.section_schema = undefined;      // carry-forward: should NOT appear in payload
  draft.facts_contract = null;           // explicit clear: should appear as null
  draft.report_template = { template_id: "x" }; // override: should appear as object
  draft.authoring_meta = undefined;      // carry-forward: should NOT appear in payload

  const payload = editorDraftToPayload(draft);
  assert.equal("section_schema" in payload, false, "undefined → not in payload");
  assert.equal("authoring_meta" in payload, false, "undefined → not in payload");
  assert.equal(payload.facts_contract, null, "null → sent as null");
  assert.deepStrictEqual(payload.report_template, { template_id: "x" }, "object → sent as object");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
