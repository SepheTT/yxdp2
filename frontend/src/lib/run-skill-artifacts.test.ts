/**
 * Pure function tests for run-skill artifact helpers.
 * Run with: npx tsx src/lib/run-skill-artifacts.test.ts
 */
import {
  buildDefaultAgentProducerSelectedPanelData,
  buildDefaultAgentRichPanelData,
  buildDefaultAgentRichPanelDataFromProjection,
  buildRunSkillAutoOpenPanelData,
  buildRunSkillPanelData,
  collectHiddenPinnedRunDownloads,
  formatArtifactSize,
  getRunSkillOutputDisplayType,
  isHiddenPinnedRunSkillPart,
  isStoredHtmlArtifact,
  parseRunSkillResult,
  sessionFilesFromRunSkillResult,
  type RunSkillResultPayload,
} from "./run-skill-artifacts";
import type { ArtifactMeta } from "./api";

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

function assertDeepEqual(actual: unknown, expected: unknown, msg = "deep equality assertion failed") {
  const actualJson = JSON.stringify(actual);
  const expectedJson = JSON.stringify(expected);
  if (actualJson !== expectedJson) {
    throw new Error(`${msg}: expected ${expectedJson}, got ${actualJson}`);
  }
}

function shortMultilineMarkdown(): string {
  return Array.from({ length: 24 }, (_, i) => `${i + 1}. 药品 ${i + 1}`).join("\n");
}

console.log("run-skill-artifacts tests:");

test("parseRunSkillResult parses JSON strings", () => {
  const parsed = parseRunSkillResult('{"skill_name":"demo","output":"# hi","output_format":"markdown"}');
  assert(parsed?.skill_name === "demo");
  assert(parsed?.output_format === "markdown");
});

test("sessionFilesFromRunSkillResult reads the stable child-file contract", () => {
  const files = sessionFilesFromRunSkillResult({
    session_files: [{
      artifact_id: "art-pptx-1",
      title: "宇宙的意义.pptx",
      source_run_id: "child-run-1",
      source_artifact_path: "宇宙的意义.pptx",
      size_bytes: 208604,
    }],
  });
  assertDeepEqual(files, [{
    artifactId: "art-pptx-1",
    title: "宇宙的意义.pptx",
    sourceRunId: "child-run-1",
    sourceArtifactPath: "宇宙的意义.pptx",
    sizeBytes: 208604,
  }]);
});

test("sessionFilesFromRunSkillResult supports persisted legacy terminal traces", () => {
  const files = sessionFilesFromRunSkillResult({
    trace: {
      terminal_result: {
        terminal_reason: "child_skill_success",
        status: "success",
        child_run_id: "legacy-child-run",
        artifacts: [{
          name: "宇宙的意义.pptx",
          path: "宇宙的意义.pptx",
          size_bytes: 208604,
        }],
        artifact_metas: [{
          artifact_id: "art-legacy-pptx",
          title: "宇宙的意义.pptx",
          content_type: "code",
          current_version: 1,
          editable: false,
          source_type: "job_run",
        }],
      },
    },
  });
  assertDeepEqual(files, [{
    artifactId: "art-legacy-pptx",
    title: "宇宙的意义.pptx",
    sourceRunId: "legacy-child-run",
    sourceArtifactPath: "宇宙的意义.pptx",
    sizeBytes: 208604,
  }]);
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
  assert(panel?.interactive === true);
});

test("buildRunSkillPanelData returns markdown payload for markdown output", () => {
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    output: "# heading\n\n" + "x".repeat(600),
    output_format: "markdown",
  }, "tool-2");
  assert(panel?.type === "markdown");
  assert(panel?.code?.startsWith("# heading") === true);
});

test("buildRunSkillPanelData returns null for plain text output", () => {
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    output: "plain text",
    output_format: "text",
  }, "tool-3");
  assert(panel === null);
});

test("buildRunSkillPanelData returns text panel only for long text with a single text job_run meta", () => {
  const output = Array.from({ length: 20 }, (_, i) => `${i + 1}. line`).join("\n");
  const panel = buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifact_metas: [
      {
        artifact_id: "art-text",
        title: "Demo Text",
        content_type: "text",
        current_version: 2,
        editable: true,
        source_type: "job_run",
      },
    ],
  }, "tool-text");

  assert(panel?.type === "text");
  assert(panel?.language === "text");
  assert(panel?.code === output);
  assert(panel?.artifactId === "art-text");
  assert(panel?.currentVersion === 2);
  assert(panel?.editable === true);
});

test("buildRunSkillPanelData rejects unsafe text artifact candidates", () => {
  const output = "x".repeat(600);
  const baseMeta: ArtifactMeta = {
    artifact_id: "art-text",
    title: "Demo Text",
    content_type: "text" as const,
    current_version: 1,
    editable: true,
    source_type: "job_run",
  };

  assert(buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifact_metas: [{ ...baseMeta, artifact_id: "" }],
  }, "empty-artifact-id") === null);

  assert(buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifact_metas: [{ ...baseMeta, source_type: "ai_generated" }],
  }, "wrong-source") === null);

  assert(buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifact_metas: [{ ...baseMeta, content_type: "markdown" }],
  }, "wrong-content-type") === null);

  assert(buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifact_metas: [
      baseMeta,
      { ...baseMeta, artifact_id: "art-second" },
    ],
  }, "multiple-metas") === null);

  assert(buildRunSkillPanelData({
    skill_name: "demo",
    output,
    output_format: "text",
    artifacts: [{ name: "report.txt", path: "report.txt" }],
    artifact_metas: [baseMeta],
  }, "competing-artifacts") === null);
});

test("buildRunSkillAutoOpenPanelData preserves old auto-open surface and excludes text", () => {
  const textPanel = buildRunSkillAutoOpenPanelData({
    skill_name: "demo",
    output: "x".repeat(600),
    output_format: "text",
    artifact_metas: [
      {
        artifact_id: "art-text",
        title: "Demo Text",
        content_type: "text",
        current_version: 1,
        editable: true,
        source_type: "job_run" as const,
      },
    ],
  }, "tool-text-auto");
  assert(textPanel === null);

  const markdownPanel = buildRunSkillAutoOpenPanelData({
    skill_name: "demo",
    output: "# heading\n\n" + "x".repeat(600),
    output_format: "markdown",
  }, "tool-markdown-auto");
  assert(markdownPanel?.type === "markdown");
});

test("producer-selected helper opens short multiline markdown without widening shared helpers", () => {
  const output = shortMultilineMarkdown();
  assert(output.length < 500);
  const payload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output,
    output_format: "markdown",
    run_id: "run-1",
    artifact_metas: [
      {
        artifact_id: "art-markdown",
        title: "药品清单",
        content_type: "markdown" as const,
        current_version: 1,
        editable: true,
        source_type: "job_run",
      },
    ],
    answer_projection: {
      mode: "summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-markdown",
    },
  };

  assert(buildRunSkillPanelData(payload, "shared-helper") === null);
  assert(buildRunSkillAutoOpenPanelData(payload, "shared-auto-open") === null);

  const panel = buildDefaultAgentProducerSelectedPanelData(payload, "default-agent-primary");
  assert(panel?.type === "markdown");
  assert(panel?.code === output);
  assert(panel?.artifactId === "art-markdown");
  assert(panel?.title === "Default Agent");
});

test("producer-selected helper accepts a primary meta among multiple artifact metas", () => {
  const output = shortMultilineMarkdown();
  const payload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output,
    output_format: "markdown",
    run_id: "run-1",
    artifact_metas: [
      {
        artifact_id: "art-a",
        title: "A",
        content_type: "markdown" as const,
        current_version: 1,
        editable: true,
        source_type: "job_run",
      },
      {
        artifact_id: "art-b",
        title: "B",
        content_type: "markdown" as const,
        current_version: 2,
        editable: true,
        source_type: "job_run",
      },
    ],
    answer_projection: {
      mode: "summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-b",
    },
  };

  const panel = buildDefaultAgentProducerSelectedPanelData(payload, "default-agent-multi-primary");
  assert(panel?.artifactId === "art-b");
  assert(panel?.currentVersion === 2);
});

test("producer-selected helper rejects file summaries, mismatches, and competing files", () => {
  const output = shortMultilineMarkdown();
  const basePayload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output,
    output_format: "markdown",
    run_id: "run-1",
    artifact_metas: [
      {
        artifact_id: "art-markdown",
        title: "药品清单",
        content_type: "markdown" as const,
        current_version: 1,
        editable: true,
        source_type: "job_run",
      },
    ],
    answer_projection: {
      mode: "summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-markdown",
    },
  };

  assert(buildDefaultAgentProducerSelectedPanelData({
    ...basePayload,
    answer_projection: {
      ...basePayload.answer_projection,
      mode: "file_summary_plus_artifact",
    },
  }, "file-summary") === null);

  assert(buildDefaultAgentProducerSelectedPanelData({
    ...basePayload,
    answer_projection: {
      ...basePayload.answer_projection,
      artifact_id: "art-other",
    },
  }, "mismatch") === null);

  assert(buildDefaultAgentProducerSelectedPanelData({
    ...basePayload,
    artifacts: [{ name: "report.md", path: "report.md" }],
  }, "competing-file") === null);
});

test("rich producer-selected helper builds a rich panel from validated projection", () => {
  const payload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output: "已生成表格 Artifact。",
    output_format: "markdown",
    run_id: "run-1",
    artifacts: [{ name: "medications.md", path: "medications.md" }],
    artifact_metas: [
      {
        artifact_id: "art-med",
        title: "medications.md",
        content_type: "markdown" as const,
        current_version: 1,
        editable: true,
        source_type: "job_run",
      },
    ],
    answer_projection: {
      mode: "rich_summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-med",
      rich_primary_id: "med-table",
      rich_artifacts: [{
        id: "med-table",
        role: "primary",
        artifact_type: "table",
        renderer: "table.v1",
        title: "药品清单",
        source: {
          kind: "inline",
          spec: {
            columns: [
              { key: "name", label: "药品", type: "text" },
              { key: "dose", label: "用法", type: "text" },
            ],
            rows: [{ name: "阿司匹林", dose: "100mg qd" }],
          },
        },
        fallback: {
          kind: "path",
          path: "medications.md",
          artifact_id: "art-med",
          content_type: "markdown",
          title: "medications.md",
        },
      }],
    },
  };

  const panel = buildDefaultAgentRichPanelData(payload, "default-agent-rich");
  assert(panel?.richArtifact?.renderer === "table.v1");
  assert(panel?.richArtifact?.source.kind === "inline_table");
  assert(panel?.artifactId === "art-med");
  assert(panel?.editable === false);
  assertDeepEqual(panel?.storedArtifact, {
    runId: "run-1",
    filename: "medications.md",
  });
});

test("rich file panel data carries source file download target", () => {
  const payload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output: "已生成文件 Artifact。",
    output_format: "markdown",
    run_id: "run-file",
    artifact_metas: [{
      artifact_id: "art-file",
      title: "药品明细.csv",
      content_type: "code",
      current_version: 1,
      editable: false,
      source_type: "job_run",
    }],
    answer_projection: {
      mode: "rich_summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-file",
      rich_primary_id: "file",
      rich_artifacts: [{
        id: "file",
        role: "primary",
        artifact_type: "file",
        renderer: "file.v1",
        title: "药品明细 CSV",
        source: {
          kind: "path",
          path: "exports/medications.csv",
          artifact_id: "art-file",
          content_type: "code",
          title: "药品明细.csv",
        },
      }],
    },
  };

  const panel = buildDefaultAgentRichPanelData(payload, "default-agent-rich-file");
  assert(panel?.richArtifact?.renderer === "file.v1");
  assertDeepEqual(panel?.storedArtifact, {
    runId: "run-file",
    filename: "exports/medications.csv",
  });
});

test("finish rich projection normalizes raw entries and derives capabilities", () => {
  const panel = buildDefaultAgentRichPanelDataFromProjection({
    mode: "rich_summary_plus_artifact",
    artifact_id: "art-doc",
    rich_primary_id: "doc",
    rich_artifacts: [{
      id: "doc",
      role: "primary",
      artifact_type: "document",
      renderer: "document.v1",
      title: "用药分析报告",
      capabilities: { copy: "none", download: "none", edit: "none", export: [], viewSource: false },
      source: {
        kind: "path",
        path: "report.md",
        artifact_id: "art-doc",
        content_type: "markdown",
      },
      fallback: {
        kind: "path",
        path: "report.md",
        artifact_id: "art-doc",
        content_type: "markdown",
      },
    }],
  }, "default-agent-live", "run-doc");

  assert(panel?.richArtifact?.renderer === "document.v1");
  assert(panel?.richArtifact?.capabilities.copy === "rendered");
  assert(panel?.storedArtifact?.filename === "report.md");
});

test("rich producer-selected helper rejects artifact id mismatch", () => {
  const payload: RunSkillResultPayload = {
    skill_name: "Default Agent",
    output: "已生成表格 Artifact。",
    output_format: "markdown",
    run_id: "run-1",
    artifact_metas: [],
    answer_projection: {
      mode: "rich_summary_plus_artifact",
      primary_artifact: true,
      auto_open: true,
      artifact_id: "art-other",
      rich_primary_id: "med-table",
      rich_artifacts: [{
        id: "med-table",
        role: "primary",
        artifact_type: "table",
        renderer: "table.v1",
        title: "药品清单",
        source: {
          kind: "inline",
          spec: {
            columns: [{ key: "name", label: "药品", type: "text" }],
            rows: [{ name: "阿司匹林" }],
          },
        },
        fallback: {
          kind: "path",
          path: "medications.md",
          artifact_id: "art-med",
          content_type: "markdown",
          title: "medications.md",
        },
      }],
    },
  };

  assert(buildDefaultAgentRichPanelData(payload, "default-agent-rich-mismatch") === null);
});

test("getRunSkillOutputDisplayType treats plain text output as directly displayable", () => {
  assert(getRunSkillOutputDisplayType({
    skill_name: "demo",
    output: "plain text",
    output_format: "text",
  }) === "text");
  assert(getRunSkillOutputDisplayType({
    skill_name: "demo",
    output: "legacy plain text",
  }) === "text");
});

test("formatArtifactSize formats kilobytes and ignores empty values", () => {
  assert(formatArtifactSize() === "");
  assert(formatArtifactSize(1536) === "1.5KB");
});

test("isHiddenPinnedRunSkillPart only hides pinned run_skill parts followed by text", () => {
  const hiddenParts = [
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-turn-1",
        toolName: "run_skill",
        result: "{}",
      },
    },
    { type: "text", text: "技能执行完成。" },
  ];
  assert(isHiddenPinnedRunSkillPart(hiddenParts, 0) === true);

  const ordinaryParts = [
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "toolu-1",
        toolName: "run_skill",
        result: "{}",
      },
    },
    { type: "text", text: "done" },
  ];
  assert(isHiddenPinnedRunSkillPart(ordinaryParts, 0) === false);

  const noFollowingText = [
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-turn-2",
        toolName: "run_skill",
        result: "{}",
      },
    },
  ];
  assert(isHiddenPinnedRunSkillPart(noFollowingText, 0) === false);

  const nonRunSkill = [
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-turn-3",
        toolName: "search",
        result: "{}",
      },
    },
    { type: "text", text: "done" },
  ];
  assert(isHiddenPinnedRunSkillPart(nonRunSkill, 0) === false);
});

test("collectHiddenPinnedRunDownloads extracts artifacts from hidden pinned run_skill results", () => {
  const downloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-turn-1",
        toolName: "run_skill",
        result: JSON.stringify({
          run_id: "run-1",
          artifacts: [
            { name: "slides.pptx", path: "output/slides.pptx", size_bytes: 2048 },
            { name: "notes.md", size_bytes: 512 },
          ],
        }),
      },
    },
    { type: "text", text: "PPT 已生成。" },
  ]);

  assert(downloads.length === 1);
  assert(downloads[0].toolCallId === "pinned-turn-1");
  assert(downloads[0].runId === "run-1");
  assert(downloads[0].artifacts.length === 2);
  assert(downloads[0].artifacts[0].path === "output/slides.pptx");
  assert(downloads[0].artifacts[1].name === "notes.md");
});

test("collectHiddenPinnedRunDownloads dedupes by run and path or name", () => {
  const downloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-turn-1",
        toolName: "run_skill",
        result: {
          run_id: "run-1",
          artifacts: [
            { name: "slides.pptx", path: "output/slides.pptx" },
            { name: "slides-copy.pptx", path: "output/slides.pptx" },
            { name: "summary.md" },
            { name: "summary.md" },
            { name: "" },
            { path: "output/no-name.txt" },
          ],
        },
      },
    },
    { type: "text", text: "done" },
  ]);

  assert(downloads.length === 1);
  assert(downloads[0].artifacts.length === 2);
  assert(downloads[0].artifacts[0].name === "slides.pptx");
  assert(downloads[0].artifacts[1].name === "summary.md");
});

test("collectHiddenPinnedRunDownloads ignores visible, incomplete, or fileless tool results", () => {
  const visibleDownloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "toolu-ordinary",
        toolName: "run_skill",
        result: {
          run_id: "run-ordinary",
          artifacts: [{ name: "ordinary.pptx" }],
        },
      },
    },
    { type: "text", text: "ordinary done" },
  ]);
  assert(visibleDownloads.length === 0);

  const incompleteDownloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-no-text",
        toolName: "run_skill",
        result: {
          run_id: "run-no-text",
          artifacts: [{ name: "hidden.docx" }],
        },
      },
    },
  ]);
  assert(incompleteDownloads.length === 0);

  const filelessDownloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-no-artifacts",
        toolName: "run_skill",
        result: {
          run_id: "run-no-artifacts",
          artifacts: [],
        },
      },
    },
    { type: "text", text: "pinned no artifacts done" },
  ]);
  assert(filelessDownloads.length === 0);

  const missingRunDownloads = collectHiddenPinnedRunDownloads([
    {
      type: "tool-invocation",
      toolInvocation: {
        toolCallId: "pinned-no-run",
        toolName: "run_skill",
        result: {
          artifacts: [{ name: "missing-run-id.pptx" }],
        },
      },
    },
    { type: "text", text: "pinned no run done" },
  ]);
  assert(missingRunDownloads.length === 0);
});

// v5: artifact_metas propagation
test("buildRunSkillPanelData propagates artifactId/currentVersion/editable from artifact_metas", () => {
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
    artifact_metas: [
      {
        artifact_id: "art-42",
        title: "Demo HTML",
        content_type: "html",
        current_version: 3,
        editable: true,
        source_type: "job_run",
      },
    ],
  }, "tool-meta");
  assert(panel?.artifactId === "art-42", `expected art-42, got ${panel?.artifactId}`);
  assert(panel?.currentVersion === 3);
  assert(panel?.editable === true);
  assert(panel?.interactive === true);
});

console.log(`\n${passed} passed, ${failed} failed`);
if (failed > 0) process.exit(1);
