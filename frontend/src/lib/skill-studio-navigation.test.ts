/**
 * Pure function tests for skill-studio navigation helpers.
 * Run with: npx tsx src/lib/skill-studio-navigation.test.ts
 */
import {
  buildStudioReturnView,
  buildEvalWorkbenchHref,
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

test("normalizeStudioReturnHref rejects external and non-studio paths", () => {
  assert(normalizeStudioReturnHref("https://example.com/evil") === "/skill-studio");
  assert(normalizeStudioReturnHref("/skills") === "/skill-studio");
});

test("normalizeStudioEditorHref allows prompt, flow, and generic editor paths for same skill", () => {
  assert(
    normalizeStudioEditorHref("skill-1", "/skill-studio/prompt/skill-1?returnTo=%2Fskill-studio")
      === "/skill-studio/prompt/skill-1?returnTo=%2Fskill-studio",
  );
  assert(normalizeStudioEditorHref("skill-1", "/skill-studio/flow/skill-1") === "/skill-studio/flow/skill-1");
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

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
