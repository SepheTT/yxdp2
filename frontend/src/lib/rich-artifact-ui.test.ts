/**
 * Pure UI policy tests for rich artifact chat chips and panel actions.
 * Run with: npx tsx src/lib/rich-artifact-ui.test.ts
 */
import assert from "node:assert/strict";

import { capabilitiesForRichArtifact, richArtifactFixtures } from "./rich-artifacts";
import {
  normalizeRichArtifactPath,
  richArtifactChipSuffix,
  richArtifactCopyTooltip,
  richArtifactDownloadTooltip,
  richArtifactPathsMatch,
  shouldShowRichArtifactCopyAction,
  shouldShowRichArtifactDownloadAction,
} from "./rich-artifact-ui";

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    throw error;
  }
}

console.log("rich-artifact-ui tests:");

test("normalizes output-prefixed paths for rich fallback matching", () => {
  assert.equal(normalizeRichArtifactPath("/output/reports/summary.md"), "reports/summary.md");
  assert.equal(normalizeRichArtifactPath("output/reports/summary.md"), "reports/summary.md");
  assert.equal(normalizeRichArtifactPath("reports\\summary.md"), "reports/summary.md");
  assert.equal(normalizeRichArtifactPath("reports//summary.md"), "reports/summary.md");
  assert.equal(richArtifactPathsMatch("/output/reports/summary.md", "reports/summary.md"), true);
  assert.equal(richArtifactPathsMatch("other.md", "reports/summary.md"), false);
});

test("rejects unsafe relative rich artifact paths in UI matching", () => {
  assert.equal(normalizeRichArtifactPath("../summary.md"), "");
  assert.equal(normalizeRichArtifactPath("/output/reports/../summary.md"), "");
  assert.equal(richArtifactPathsMatch("../summary.md", "summary.md"), false);
});

test("chat chip suffix reflects actual rich artifact type", () => {
  assert.equal(richArtifactChipSuffix(richArtifactFixtures.table), "· 表格");
  assert.equal(richArtifactChipSuffix(richArtifactFixtures.barChart), "· 图表");
  assert.equal(richArtifactChipSuffix(richArtifactFixtures.document), "· 文档");
  assert.equal(richArtifactChipSuffix(richArtifactFixtures.file), "· 文件");
});

test("copy action follows capabilities instead of showing for every rich artifact", () => {
  assert.equal(shouldShowRichArtifactCopyAction(richArtifactFixtures.table), true);
  assert.equal(richArtifactCopyTooltip(richArtifactFixtures.table, false), "复制结构化数据");
  assert.equal(shouldShowRichArtifactCopyAction(richArtifactFixtures.document), true);
  assert.equal(richArtifactCopyTooltip(richArtifactFixtures.document, false), "复制内容");
  assert.equal(shouldShowRichArtifactCopyAction(richArtifactFixtures.file), false);
  assert.equal(richArtifactCopyTooltip(richArtifactFixtures.file, false), "暂无可复制内容");
});

test("download action labels follow available fallback capability", () => {
  assert.equal(shouldShowRichArtifactDownloadAction(richArtifactFixtures.barChart), true);
  assert.equal(richArtifactDownloadTooltip(richArtifactFixtures.barChart), "下载完整内容");
  assert.equal(shouldShowRichArtifactDownloadAction(richArtifactFixtures.file), true);
  assert.equal(richArtifactDownloadTooltip(richArtifactFixtures.file), "下载原始文件");
});

test("chart capabilities advertise fallback download until image export exists", () => {
  assert.deepEqual(capabilitiesForRichArtifact("chart"), {
    copy: "data",
    download: "fallback",
    edit: "none",
    export: ["json"],
    viewSource: true,
  });
});

console.log("6 passed, 0 failed");
