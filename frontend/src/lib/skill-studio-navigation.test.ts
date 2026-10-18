/**
 * Pure function tests for skill-studio navigation helpers.
 * Run with: npx tsx src/lib/skill-studio-navigation.test.ts
 */
import {
  buildStudioReturnView,
  getLegacySkillStudioEntryHref,
  getSkillStudioEditorHref,
  getSkillStudioEditorLabel,
  getSkillStudioProductProfileHref,
  importedEditorHref,
  normalizeRunReturnHref,
  skillRunDetailHref,
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
  withStudioReturnTo,
} from "./skill-studio-navigation";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed += 1;
    console.log(`  ✓ ${name}`);
  } catch (error) {
    failed += 1;
    console.log(`  ✗ ${name}`);
    console.log(`    ${error}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) {
    throw new Error(msg);
  }
}

console.log("skill-studio-navigation tests:");

test("normalizeStudioReturnHref keeps valid studio paths", () => {
  assert(
    normalizeStudioReturnHref("/skill-studio?type=workflow") === "/skill-studio?type=workflow",
  );
});

test("normalizeStudioReturnHref keeps safe skill return paths", () => {
  assert(normalizeStudioReturnHref("/skills?status=published") === "/skills?status=published");
  assert(normalizeStudioReturnHref("/my-skills") === "/my-skills");
  assert(normalizeStudioReturnHref("/skill-packages/pkg-1") === "/skill-studio");
  assert(normalizeStudioReturnHref("/agents/skill-1") === "/agents/skill-1");
});

test("normalizeStudioReturnHref rejects external and non-studio paths", () => {
  assert(normalizeStudioReturnHref("https://example.com/evil") === "/skill-studio");
  assert(normalizeStudioReturnHref("/reviews") === "/skill-studio");
});

test("normalizeStudioEditorHref allows prompt, flow, chart, and generic editor paths for same skill", () => {
  assert(
    normalizeStudioEditorHref("skill-1", "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1&returnTo=%2Fskill-studio")
      === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1&returnTo=%2Fskill-studio",
  );
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/flow/skill-1") === "/skill-studio/flow/skill-1");
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1") === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1");
  assert(normalizeStudioEditorHref("skill-1", "/skills/skill-1/edit") === "/skills/skill-1/edit");
});

test("normalizeStudioEditorHref falls back to generic editor when no explicit studio fallback is supplied", () => {
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-2") === "/skills/skill-1/edit");
  assert(normalizeStudioEditorHref("skill-1", "https://example.com/editor") === "/skills/skill-1/edit");
});

test("normalizeStudioEditorHref keeps an explicit per-surface fallback when provided", () => {
  assert(
    normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-2", "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1")
      === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1",
  );
  assert(
    normalizeStudioEditorHref("skill-1", "https://example.com/editor", "/skill-studio/flow/skill-1")
      === "/skill-studio/flow/skill-1",
  );
});

test("withStudioReturnTo injects sanitized returnTo into local hrefs", () => {
  assert(
    withStudioReturnTo("/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1", "/skill-studio?type=workflow")
    === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1&returnTo=%2Fskill-studio%3Ftype%3Dworkflow",
  );
});

test("product profile deep links use the editor that owns the product tab", () => {
  assert(
    getSkillStudioProductProfileHref("skill-1")
    === "/skills/skill-1",
  );
  assert(
    withStudioReturnTo(
      getSkillStudioProductProfileHref("skill-1"),
      "/skills/agent-exposure",
    )
    === "/skills/skill-1?returnTo=%2Fskills%2Fagent-exposure",
  );
});

test("legacy editor deep links preserve supported cross-editor tabs", () => {
  const chartSkill = {
    skill_id: "skill-1",
    skill_name: "Chart Skill",
    skill_code: "chart-skill",
    skill_category: "医疗质控",
    applicable_review_type: "medication_analysis_case_review",
    execution_profile: "medical_strict",
    runtime_adapter: "clinical_table_batch",
    status: "published",
    created_at: "2026-07-20T00:00:00Z",
    updated_at: "2026-07-20T00:00:00Z",
  } as const;

  assert(
    getLegacySkillStudioEntryHref(chartSkill, "product")
    === "/skills/skill-1",
  );
  assert(
    getLegacySkillStudioEntryHref(chartSkill, "external-api")
    === "/skills/skill-1",
  );
  assert(
    getLegacySkillStudioEntryHref(chartSkill, null)
    === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1",
  );
});

test("imported skills continue in the form on the exact version; flows keep the canvas", () => {
  assert(importedEditorHref({ skill_id: "s 1", version_id: "v/1", pack_format: "prompt_md" }, "skill")
    === "/skill-studio/create?skill_id=s+1&version_id=v%2F1");
  assert(normalizeStudioEditorHref("s 1", importedEditorHref({ skill_id: "s 1", version_id: "v1" }, "skill"))
    === "/skill-studio/create?skill_id=s+1&version_id=v1");
  assert(importedEditorHref({ skill_id: "s", version_id: "v", pack_format: "general_workflow_v2" }, "skill")
    === "/skill-studio/flow/s?format=general_workflow_v2&version_id=v");
  assert(importedEditorHref({ skill_id: "s", version_id: "v" }, "workflow")
    === "/skill-studio/flow/s?format=general_workflow_v2&version_id=v");
});

test("buildStudioReturnView strips studio context params but keeps list controls", () => {
  const href = buildStudioReturnView(
    "/skill-studio",
    "q=flow&type=workflow&returnTo=%2Ffoo&editorHref=%2Fbar&from=studio",
  );
  assert(href === "/skill-studio?q=flow&type=workflow");
});

test("getSkillStudioEditorHref routes workflow, chart, and prompt skills", () => {
  const base = {
    skill_id: "skill-1",
    skill_name: "Skill",
    skill_code: "skill",
    skill_category: "prompt",
    applicable_review_type: "medication_analysis_case_review",
    status: "draft",
    created_at: "2026-05-12T00:00:00Z",
    updated_at: "2026-05-12T00:00:00Z",
  } as const;

  assert(getSkillStudioEditorHref(base) === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1");
  assert(getSkillStudioEditorLabel(base) === "编辑");
  assert(
    getSkillStudioEditorHref({ ...base, skill_category: "workflow" })
    === "/skill-studio/flow/skill-1",
  );
  assert(
    getSkillStudioEditorHref({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_case" })
    === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1",
  );
  assert(
    getSkillStudioEditorHref({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_table_batch" })
    === "/skill-studio/ai-create?mode=revise&object_type=skill&skill_id=skill-1",
  );
  assert(
    getSkillStudioEditorLabel({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_case" })
    === "编辑",
  );
});


test("run return destinations reuse local normalization and reject external paths", () => {
  for (const path of ['/chat?session_id=one','/skill-runs?page=2','/scheduled-tasks/task','/skills/s?tab=runs','/external-apis?skill_id=s']) assert(normalizeRunReturnHref(path) === path);
  for (const path of ['https://other.invalid/chat','//other.invalid/chat','/\\other.invalid/chat','/unknown','/chatty']) assert(normalizeRunReturnHref(path) === '/skill-runs');
  assert(skillRunDetailHref('run/id','/chat?session_id=one') === '/skill-runs/run%2Fid?returnTo=%2Fchat%3Fsession_id%3Done');
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
