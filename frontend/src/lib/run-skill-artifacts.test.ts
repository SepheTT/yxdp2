/**
 * Pure function tests for run-skill artifact helpers.
 * Run with: npx tsx src/lib/run-skill-artifacts.test.ts
 */
import {
  buildRunSkillPanelData,
  formatArtifactSize,
  isStoredHtmlArtifact,
  parseRunSkillResult,
} from "./run-skill-artifacts";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    passed++;
    console.log(`  ✓ ${name}`);
  } catch (e) {
    failed++;
    console.log(`  ✗ ${name}`);
    console.log(`    ${e}`);
  }
}

function assert(condition: boolean, msg = "assertion failed") {
  if (!condition) throw new Error(msg);
}

console.log("run-skill-artifacts tests:");

test("parseRunSkillResult parses JSON strings", () => {
  const parsed = parseRunSkillResult('{"skill_name":"demo","output":"# hi","output_format":"markdown"}');
  assert(parsed?.skill_name === "demo");
  assert(parsed?.output_format === "markdown");
});

test("isStoredHtmlArtifact accepts stored html payloads", () => {
  assert(isStoredHtmlArtifact({
    kind: "stored_html",
    artifact_type: "html",
    title: "Demo",
    run_id: "run-1",
    filename: "demo.html",
    summary: "summary",
    size_bytes: 1,
    source: "artifact_file",
  }));
});

test("buildRunSkillPanelData returns stored artifact payload for stored html", () => {
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    inline_artifact: {
      kind: "stored_html",
      artifact_type: "html",
      title: "Demo HTML",
      run_id: "run-1",
      filename: "demo.html",
      summary: "summary",
      size_bytes: 10,
      source: "artifact_file",
    },
  }, "tool-1");
  assert(panel?.type === "html");
  assert(panel?.code === "");
  assert(panel?.storedArtifact?.runId === "run-1");
});

test("buildRunSkillPanelData returns markdown payload for markdown output", () => {
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    output: "# heading",
    output_format: "markdown",
  }, "tool-2");
  assert(panel?.type === "markdown");
  assert(panel?.code === "# heading");
});

test("buildRunSkillPanelData returns null for plain text output", () => {
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    output: "plain text",
    output_format: "text",
  }, "tool-3");
  assert(panel === null);
});

test("formatArtifactSize formats kilobytes and ignores empty values", () => {
  assert(formatArtifactSize() === "");
  assert(formatArtifactSize(1536) === "1.5KB");
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
