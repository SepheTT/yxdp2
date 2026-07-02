/**
 * Pure function tests for rich artifact manifest helpers.
 * Run with: npx tsx src/lib/rich-artifacts.test.ts
 */
import assert from "node:assert/strict";

import {
  capabilitiesForRichArtifact,
  richArtifactFixtures,
  validateRichArtifactManifest,
} from "./rich-artifacts";

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    throw error;
  }
}

console.log("rich-artifacts tests:");

function validTableManifest() {
  return {
    schema_version: "yxdp2.rich_artifact.v1",
    producer: "default_agent",
    artifacts: [
      {
        id: "medication-table",
        role: "primary",
        title: "药品清单",
        artifact_type: "table",
        renderer: "table.v1",
        source: {
          kind: "inline",
          spec: richArtifactFixtures.table.source.kind === "inline_table"
            ? richArtifactFixtures.table.source.spec
            : null,
        },
        fallback: {
          kind: "path",
          artifact_id: "art-medications",
          path: "medications.md",
          title: "药品清单.md",
        },
      },
    ],
  };
}

test("validates a table manifest into a normalized rich entry", () => {
  const result = validateRichArtifactManifest(validTableManifest());
  assert.equal(result.valid, true);
  assert.equal(result.primaryId, "medication-table");
  assert.equal(result.entries[0].source.kind, "inline_table");
  assert.equal(result.entries[0].fallback?.artifactId, "art-medications");
});

test("rejects markdown table path sources instead of guessing prose", () => {
  const manifest = validTableManifest();
  manifest.artifacts[0].source = { kind: "path", path: "medications.md" } as never;
  const result = validateRichArtifactManifest(manifest);
  assert.equal(result.valid, false);
  assert(result.errors.some((error) => error.code === "table_source_invalid"));
});

test("rejects non-finite chart values", () => {
  const manifest = {
    schema_version: "yxdp2.rich_artifact.v1",
    producer: "default_agent",
    artifacts: [
      {
        id: "bad-chart",
        role: "primary",
        title: "坏图表",
        artifact_type: "chart",
        renderer: "chart.v1",
        source: {
          kind: "inline",
          spec: {
            chart_kind: "bar",
            data: [{ category: "A", value: Number.NaN }],
            encoding: { x: "category", y: "value" },
          },
        },
        fallback: { kind: "path", artifact_id: "art-chart", path: "chart-data.md" },
      },
    ],
  };
  const result = validateRichArtifactManifest(manifest);
  assert.equal(result.valid, false);
  assert(result.errors.some((error) => error.code === "chart_encoding_invalid"));
});

test("rejects negative pie chart values", () => {
  const manifest = {
    schema_version: "yxdp2.rich_artifact.v1",
    producer: "default_agent",
    artifacts: [
      {
        id: "bad-pie",
        role: "primary",
        title: "坏饼图",
        artifact_type: "chart",
        renderer: "chart.v1",
        source: {
          kind: "inline",
          spec: {
            chart_kind: "pie",
            data: [{ category: "A", value: -1 }],
            encoding: { category: "category", value: "value" },
          },
        },
        fallback: { kind: "path", artifact_id: "art-chart", path: "chart-data.md" },
      },
    ],
  };
  const result = validateRichArtifactManifest(manifest);
  assert.equal(result.valid, false);
  assert(result.errors.some((error) => error.code === "chart_encoding_invalid"));
});

test("file artifact capabilities are download-oriented", () => {
  assert.deepEqual(capabilitiesForRichArtifact("file"), {
    copy: "none",
    download: "fallback",
    edit: "none",
    export: [],
    viewSource: false,
  });
});

test("chart artifact capabilities only advertise implemented fallback download", () => {
  assert.deepEqual(capabilitiesForRichArtifact("chart"), {
    copy: "data",
    download: "fallback",
    edit: "none",
    export: ["json"],
    viewSource: true,
  });
});

test("fixtures cover table, chart, document, and file v1 renderers", () => {
  assert.equal(richArtifactFixtures.table.renderer, "table.v1");
  assert.equal(richArtifactFixtures.barChart.renderer, "chart.v1");
  assert.equal(richArtifactFixtures.document.renderer, "document.v1");
  assert.equal(richArtifactFixtures.file.renderer, "file.v1");
});
