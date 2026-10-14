/**
 * Pure function tests for skill-studio navigation helpers.
 * Run with: npx tsx src/lib/skill-studio-navigation.test.ts
 */
import {
  buildStudioReturnView,
  buildEvalWorkbenchHref,
  getLegacySkillStudioEntryHref,
  getSkillStudioEditorHref,
  getSkillStudioEditorLabel,
  getSkillStudioProductProfileHref,
  normalizeRunReturnHref,
  skillRunDetailHref,
  normalizeStudioEditorHref,
  normalizeStudioReturnHref,
  withStudioEvalContext,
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
  assert(normalizeStudioReturnHref("/skill-packages/pkg-1") === "/skill-packages/pkg-1");
  assert(normalizeStudioReturnHref("/agents/skill-1") === "/agents/skill-1");
});

test("normalizeStudioReturnHref rejects external and non-studio paths", () => {
  assert(normalizeStudioReturnHref("https://example.com/evil") === "/skill-studio");
  assert(normalizeStudioReturnHref("/reviews") === "/skill-studio");
});

test("normalizeStudioEditorHref allows prompt, flow, chart, and generic editor paths for same skill", () => {
  assert(
    normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-1?returnTo=%2Fskill-studio")
      === "/skill-studio/prompt/skill-1?returnTo=%2Fskill-studio",
  );
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/flow/skill-1") === "/skill-studio/flow/skill-1");
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/chart/skill-1") === "/skill-studio/chart/skill-1");
  assert(normalizeStudioEditorHref("skill-1", "/skills/skill-1/edit") === "/skills/skill-1/edit");
});

test("normalizeStudioEditorHref falls back to generic editor when no explicit studio fallback is supplied", () => {
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-2") === "/skills/skill-1/edit");
  assert(normalizeStudioEditorHref("skill-1", "https://example.com/editor") === "/skills/skill-1/edit");
});

test("normalizeStudioEditorHref keeps an explicit per-surface fallback when provided", () => {
  assert(
    normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-2", "/skill-studio/prompt/skill-1")
      === "/skill-studio/prompt/skill-1",
  );
  assert(
    normalizeStudioEditorHref("skill-1", "https://example.com/editor", "/skill-studio/flow/skill-1")
      === "/skill-studio/flow/skill-1",
  );
});

test("withStudioReturnTo injects sanitized returnTo into local hrefs", () => {
  assert(
    withStudioReturnTo("/skill-studio/prompt/skill-1", "/skill-studio?type=workflow")
    === "/skill-studio/prompt/skill-1?returnTo=%2Fskill-studio%3Ftype%3Dworkflow",
  );
});

test("product profile deep links use the editor that owns the product tab", () => {
  assert(
    getSkillStudioProductProfileHref("skill-1")
    === "/skill-studio/prompt/skill-1?tab=product",
  );
  assert(
    withStudioReturnTo(
      getSkillStudioProductProfileHref("skill-1"),
      "/skills/agent-exposure",
    )
    === "/skill-studio/prompt/skill-1?tab=product&returnTo=%2Fskills%2Fagent-exposure",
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
    === "/skill-studio/prompt/skill-1?tab=product",
  );
  assert(
    getLegacySkillStudioEntryHref(chartSkill, "external-api")
    === "/skill-studio/prompt/skill-1?tab=external-api",
  );
  assert(
    getLegacySkillStudioEntryHref(chartSkill, null)
    === "/skill-studio/chart/skill-1",
  );
});

test("buildEvalWorkbenchHref carries sanitized returnTo and editorHref", () => {
  const href = buildEvalWorkbenchHref("skill-1", "/skill-studio?sort=updated", "/skills/skill-1/edit");
  assert(
    href
    === "/skill-studio/eval/skill-1?returnTo=%2Fskill-studio%3Fsort%3Dupdated&editorHref=%2Fskills%2Fskill-1%2Fedit",
  );
});

test("buildEvalWorkbenchHref falls back to generic editor when editorHref is missing or invalid", () => {
  const href = buildEvalWorkbenchHref("skill-1", "/skill-studio?sort=updated", "https://example.com/editor");
  assert(
    href
    === "/skill-studio/eval/skill-1?returnTo=%2Fskill-studio%3Fsort%3Dupdated&editorHref=%2Fskills%2Fskill-1%2Fedit",
  );
});

test("withStudioEvalContext preserves the target path while adding sanitized params", () => {
  const href = withStudioEvalContext(
    "/skill-studio/eval/skill-1/benchmark",
    "skill-1",
    "/skill-studio?view=workflow",
    "/skill-studio/prompt/skill-1",
  );
  assert(
    href
    === "/skill-studio/eval/skill-1/benchmark?returnTo=%2Fskill-studio%3Fview%3Dworkflow&editorHref=%2Fskill-studio%2Fprompt%2Fskill-1",
  );
});

test("withStudioEvalContext preserves existing target query params", () => {
  const href = withStudioEvalContext(
    "/skill-studio/eval/skill-1?tab=compare",
    "skill-1",
    "/skill-studio?view=workflow",
    "/skill-studio/prompt/skill-1",
  );
  assert(
    href
    === "/skill-studio/eval/skill-1?tab=compare&returnTo=%2Fskill-studio%3Fview%3Dworkflow&editorHref=%2Fskill-studio%2Fprompt%2Fskill-1",
  );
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

  assert(getSkillStudioEditorHref(base) === "/skill-studio/prompt/skill-1");
  assert(getSkillStudioEditorLabel(base) === "编辑");
  assert(
    getSkillStudioEditorHref({ ...base, skill_category: "workflow" })
    === "/skill-studio/flow/skill-1",
  );
  assert(
    getSkillStudioEditorHref({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_case" })
    === "/skill-studio/chart/skill-1",
  );
  assert(
    getSkillStudioEditorHref({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_table_batch" })
    === "/skill-studio/chart/skill-1",
  );
  assert(
    getSkillStudioEditorLabel({ ...base, execution_profile: "medical_strict", runtime_adapter: "clinical_case" })
    === "工作台",
  );
});


test("run return destinations reuse local normalization and reject external paths", () => {
  for (const path of ['/chat?session_id=one','/skill-runs?page=2','/scheduled-tasks/task','/skills/s?tab=runs','/external-apis?skill_id=s']) assert(normalizeRunReturnHref(path) === path);
  for (const path of ['https://other.invalid/chat','//other.invalid/chat','/\\other.invalid/chat','/unknown','/chatty']) assert(normalizeRunReturnHref(path) === '/skill-runs');
  assert(skillRunDetailHref('run/id','/chat?session_id=one') === '/skill-runs/run%2Fid?returnTo=%2Fchat%3Fsession_id%3Done');
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
