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
import { createDefaultRunContract } from "./types";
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

const baseVersion: SkillVersion = {
  skill_version_id: "v1",
  skill_id: "s1",
  version_label: "draft",
  logic_notes: "test",
  input_schema: { source: "prompt_editor", fields: [] },
  output_schema: {},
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

test("versionToEditorDraft preserves _rawSkillConfig for merge-safe saves", () => {
  const draft = versionToEditorDraft(baseVersion);
  assert.equal(
    (draft._rawSkillConfig as any)?.evidence_policy?.priority?.[0],
    "rule_asset",
    "_rawSkillConfig must carry non-run_contract fields"
  );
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

test("applySkillScopeToDraft('general') clears required_case_views and forces general run_contract flags", () => {
  const draft = versionToEditorDraft(baseVersion);
  const updated = applySkillScopeToDraft(draft, "general");
  assert.deepEqual(updated.required_case_views, []);
  assert.equal(updated.run_contract.needs_case, false);
  assert.equal(updated.run_contract.supports_case_upload, false);
  assert.equal(updated.run_contract.needs_kb_selector, true);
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

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
