import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  savedVersionPreviewErrorMessage,
  savedVersionPreviewHttpErrorMessage,
} from "./saved-version-preview-error";

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`  ✓ ${name}`);
}

const testRunnerSource = readFileSync(new URL("./TestRunner.tsx", import.meta.url), "utf8");
const apiSource = readFileSync(new URL("../../lib/api.ts", import.meta.url), "utf8");
const skillEditorSource = readFileSync(new URL("./SkillEditorPage.tsx", import.meta.url), "utf8");
const inlineEditorSource = readFileSync(new URL("./InlineSkillEditor.tsx", import.meta.url), "utf8");
const generalWorkflowEditorSource = readFileSync(
  new URL("./workflow-mode/GeneralWorkflowEditorPage.tsx", import.meta.url),
  "utf8",
);

test("saved-version preview is an explicit opt-in prop, never derived from ids", () => {
  // Deriving it from `skillId && skillVersionId` silently turns every existing
  // editor's "test the unsaved draft" button into "run the last saved version",
  // and the route is general_flexible-only, so medical_strict would 404.
  assert.match(testRunnerSource, /savedVersionPreview\?: boolean;/);
  assert.match(
    testRunnerSource,
    /savedVersionPreview: savedVersionPreviewEnabled = false,/,
  );
  assert.match(
    testRunnerSource,
    /const savedVersionPreview = savedVersionPreviewEnabled && Boolean\(skillId && skillVersionId\);/,
  );
  assert.doesNotMatch(
    testRunnerSource,
    /const savedVersionPreview = Boolean\(skillId && skillVersionId\);/,
  );
});

test("the saved general Workflow preview opts in", () => {
  assert.match(generalWorkflowEditorSource, /\n\s+savedVersionPreview\n/);
  // The inline editor keeps testing the draft and has no target switch at all.
  assert.doesNotMatch(inlineEditorSource, /savedVersionPreview/);
});

test("ordinary skills default to draft; encounter trials use the saved version", () => {
  assert.match(skillEditorSource, /useState<"draft" \| "saved_version">\("draft"\)/);
  assert.match(skillEditorSource, /savedVersionPreview=\{useSavedVersionRun\}/);
  assert.match(
    skillEditorSource,
    /const useSavedVersionRun = savedVersionRunAvailable && \(testTarget === "saved_version" \|\| encounterVersion\);/,
  );
  assert.match(skillEditorSource, /const encounterVersion = baselineDraft\.input_schema\.some\(\(field\) => field\.type === "encounter"\);/);
  assert.match(skillEditorSource, /disabled=\{encounterVersion\}/);
  assert.doesNotMatch(skillEditorSource, /savedVersionPreview=\{Boolean\(/);
  assert.doesNotMatch(skillEditorSource, /savedVersionPreview\s*$/m);
});

test("the saved-version target is limited to general_flexible default/deep_agent versions", () => {
  const availability = skillEditorSource.match(
    /const savedVersionRunAvailable = Boolean\(([\s\S]*?)\);/,
  );
  assert.ok(availability, "savedVersionRunAvailable must stay a single explicit guard");
  const guard = availability[1];
  assert.match(guard, /isGeneralFlexible/); // medical_strict never reaches the route
  assert.match(guard, /selectedVersion/);
  assert.match(guard, /\["default", "deep_agent"\]\.includes/);
  // The run executes the persisted row, so the gate reads the saved version's
  // runtime, never the unsaved draft's.
  assert.match(guard, /selectedVersion\?\.runtime_mode/);
  assert.doesNotMatch(guard, /draft\.runtime_mode/);
});

test("a saved-version run fills the form from the saved input contract", () => {
  // Unsaved field edits must not shape a request the persisted version rejects.
  assert.match(
    skillEditorSource,
    /const previewFields = useSavedVersionRun \? baselineDraft\.input_schema : draft\.input_schema;/,
  );
  assert.match(skillEditorSource, /fields=\{previewFields\.filter\(\(field\) => field\.type !== "encounter"\)\}/);
  assert.match(skillEditorSource, /<EncounterSelector/);
  assert.doesNotMatch(skillEditorSource, /<FormPreview\s+fields=\{draft\.input_schema\}/);
});

test("switching test target remounts the runner so the previous result cannot linger", () => {
  assert.match(
    skillEditorSource,
    /key=\{useSavedVersionRun \? `saved:\$\{selectedVersionId\}` : "draft"\}/,
  );
  // A version switch resets the target instead of silently retargeting, and drops
  // the previous version's test proof so it cannot be attributed to the row just
  // switched to. The external-write choice is reset by its own owner
  // (`useExternalWriteRunControl`), which that hook's DOM test covers.
  const versionSwitchReset = /setTestTarget\("draft"\);[\s\S]{0,600}?\}, \[selectedVersionId\]\);/.exec(
    skillEditorSource,
  );
  assert.ok(versionSwitchReset, "a version switch resets the test target");
  assert.match(versionSwitchReset![0], /setWriteReadiness\(null\);/);
  assert.match(versionSwitchReset![0], /setTrialRunId\(null\);/);
  assert.match(skillEditorSource, /versionKey: selectedVersionId/, "the write control follows it too");
});

test("both editors honour the exact Version deep link Apply returns", () => {
  // SkillEditorPage defaults to the published row and GeneralWorkflowEditorPage
  // to the newest general version, so a revise of a published object would open
  // the wrong version without this.
  assert.match(skillEditorSource, /const requestedVersionId = searchParams\.get\("version_id"\);/);
  assert.match(skillEditorSource, /void loadData\(requestedVersionId \?\? undefined\);/);
  // An unknown/invisible requested version falls back instead of blanking.
  assert.match(
    skillEditorSource,
    /\?\? versionList\.find\(\(v\) => v\.is_published\)\s*\n\s*\?\? versionList\[0\];/,
  );
  assert.match(
    generalWorkflowEditorSource,
    /const requestedVersionId = searchParams\.get\("version_id"\);/,
  );
  assert.match(generalWorkflowEditorSource, /void reload\(requestedVersionId \?\? undefined\);/);
  assert.match(
    generalWorkflowEditorSource,
    /generalVersions\.find\(\(version\) => version\.skill_version_id === preferredVersionId\)\s*\n?\s*\?\? generalVersions\[0\];/,
  );
});

test("the copy states that unsaved edits are excluded from a saved-version run", () => {
  assert.match(skillEditorSource, /编辑区里未保存的修改不包含在这次运行中/);
  assert.match(skillEditorSource, /已保存版本（真实 Runtime）/);
  assert.match(skillEditorSource, /当前编辑内容/);
});

test("saved-version preview polling never uses the production general-tasks endpoint", () => {
  // /general-tasks reads production_skill_runs_view (run_purpose=production_review),
  // so a studio_eval preview always 404s there.
  assert.doesNotMatch(testRunnerSource, /getGeneralTask\(/);
  const polls = testRunnerSource.match(/await getSavedVersionPreview\(/g) ?? [];
  assert.equal(polls.length, 3, "all three preview polls must use the studio endpoint");
});

test("cancel keeps using the existing preview endpoint", () => {
  assert.match(testRunnerSource, /cancelSavedVersionPreview\(/);
  assert.match(apiSource, /\/skill-editor\/previews\/\$\{encodeURIComponent\(runId\)\}\/cancel/);
});

test("the client targets the owner-scoped studio preview route", () => {
  assert.match(apiSource, /export async function getSavedVersionPreview/);
  assert.match(apiSource, /`\/skill-editor\/previews\/\$\{encodeURIComponent\(runId\)\}`/);
  assert.match(apiSource, /run_purpose: "studio_eval"/);
});

test("a terminal failed preview shows the stable error code, not 'unavailable'", () => {
  assert.match(testRunnerSource, /detail\.status === "failed"/);
  assert.match(testRunnerSource, /latestDetail\.status === "failed"/);
  const calls = testRunnerSource.match(/savedVersionPreviewErrorMessage\(/g) ?? [];
  assert.equal(calls.length, 2, "both terminal reads must surface the failure reason");
});

test("known authoring result codes map to actionable Chinese copy", () => {
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_json_missing_keys:summary,decisions"),
    "输出缺少该版本要求的字段：summary,decisions。",
  );
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_json_invalid"),
    "输出不是合法 JSON，不符合该版本声明的结构化结果契约。",
  );
  assert.equal(
    savedVersionPreviewErrorMessage("authoring_result_text_empty"),
    "运行结束但没有产生任何文本输出。",
  );
  assert.equal(savedVersionPreviewErrorMessage("user_stop"), "本次运行已被手动停止。");
});

test("prefixed and unknown codes stay informative", () => {
  assert.match(
    savedVersionPreviewErrorMessage("deep_agent_preflight_failed:bundle missing"),
    /Deep Agent 运行环境预检失败.*bundle missing/,
  );
  assert.equal(savedVersionPreviewErrorMessage("weird_backend_code"), "运行失败：weird_backend_code");
  assert.equal(savedVersionPreviewErrorMessage(""), "运行失败，但没有返回具体原因。");
  assert.equal(savedVersionPreviewErrorMessage(null), "运行失败，但没有返回具体原因。");
});

test("FastAPI object details are converted to render-safe text", () => {
  assert.equal(
    savedVersionPreviewHttpErrorMessage(
      422,
      JSON.stringify({ detail: { error: "missing_required_fields", fields: ["text"] } }),
    ),
    "缺少必填输入：text",
  );
  assert.equal(
    savedVersionPreviewHttpErrorMessage(422, JSON.stringify({ detail: { error: "bad", fields: [] } })),
    '请求失败 (422)：{"error":"bad","fields":[]}',
  );
  assert.equal(savedVersionPreviewHttpErrorMessage(500, "plain failure"), "plain failure");
});

console.log(`saved-version-preview tests: ${passed} passed, 0 failed`);
