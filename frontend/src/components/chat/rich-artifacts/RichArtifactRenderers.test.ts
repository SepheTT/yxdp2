/**
 * Static renderer tests for rich artifact fixtures.
 * Run with: npx tsx src/components/chat/rich-artifacts/RichArtifactRenderers.test.ts
 */
import assert from "node:assert/strict";
import React from "react";

import { richArtifactFixtures, type RichArtifactEntry } from "../../../lib/rich-artifacts";
import { RichArtifactView, richArtifactRendererRegistry } from "./RichArtifactRenderers";

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
  } catch (error) {
    console.error(`  ✗ ${name}`);
    throw error;
  }
}

function render(entry: RichArtifactEntry, sourceContent?: string): string {
  return renderNode(React.createElement(RichArtifactView, { entry, sourceContent }));
}

console.log("RichArtifactRenderers tests:");

test("registry exposes all v1 renderers", () => {
  assert.equal(typeof richArtifactRendererRegistry["document.v1"], "function");
  assert.equal(typeof richArtifactRendererRegistry["table.v1"], "function");
  assert.equal(typeof richArtifactRendererRegistry["chart.v1"], "function");
  assert.equal(typeof richArtifactRendererRegistry["file.v1"], "function");
});

test("table renderer produces a responsive table with fallback footer", () => {
  const html = render(richArtifactFixtures.table);
  assert(html.includes('data-rich-artifact-renderer="table.v1"'));
  assert(html.includes("<table"));
  assert(html.includes("overflow-x-auto"));
  assert(html.includes("data-column-type=\"number\""));
  assert(html.includes("tabular-nums"));
  assert(html.includes("有效单元格"));
  assert(html.includes("阿司匹林"));
  assert(html.includes("完整内容"));
  assert(!html.includes("[object Object]"));
});

test("bar chart renderer produces deterministic svg markup", () => {
  const html = render(richArtifactFixtures.barChart);
  assert(html.includes('data-rich-artifact-renderer="chart.v1"'));
  assert(html.includes("<svg"));
  assert(html.includes('aria-label="bar chart"'));
  assert(html.includes("<rect"));
  assert(html.includes("总计"));
  assert(html.includes("min-w-[520px]"));
});

test("bar chart expands svg width for larger valid datasets instead of clipping bars", () => {
  const large = {
    ...richArtifactFixtures.barChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "bar",
        data: Array.from({ length: 60 }, (_, index) => ({ category: `C${index + 1}`, value: index + 1 })),
        encoding: { x: "category", y: "value" },
      },
    },
  } as RichArtifactEntry;
  const html = render(large);
  assert(html.includes('width="908"'));
  assert(html.includes("C60"));
  assert(html.includes("rotate(-38"));
});

test("bar chart handles negative values without negative rect heights", () => {
  const mixed = {
    ...richArtifactFixtures.barChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "bar",
        data: [
          { category: "减少", value: -4 },
          { category: "增加", value: 6 },
        ],
        encoding: { x: "category", y: "value" },
      },
    },
  } as RichArtifactEntry;
  const html = render(mixed);
  assert(html.includes("范围 -4–6"));
  assert(!html.includes('height="-'));
  assert(html.includes("减少"));
});

test("bar chart renders near-cap datasets with a wider svg", () => {
  const large = {
    ...richArtifactFixtures.barChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "bar",
        data: Array.from({ length: 200 }, (_, index) => ({ category: `B${index + 1}`, value: index + 1 })),
        encoding: { x: "category", y: "value" },
      },
    },
  } as RichArtifactEntry;
  const html = render(large);
  assert(html.includes('width="2868"'));
  assert(html.includes("B200"));
  assert(html.includes("<title>B200: 200</title>"));
});

test("pie chart renderer produces arc paths and legend labels", () => {
  const html = render(richArtifactFixtures.pieChart);
  assert(html.includes('aria-label="pie chart"'));
  assert(html.includes("<path"));
  assert(html.includes("最大占比"));
  assert(html.includes("降压药"));
});

test("pie chart expands svg height for longer legends", () => {
  const large = {
    ...richArtifactFixtures.pieChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "pie",
        data: Array.from({ length: 20 }, (_, index) => ({ category: `类别${index + 1}`, value: index + 1 })),
        encoding: { category: "category", value: "value" },
      },
    },
  } as RichArtifactEntry;
  const html = render(large);
  assert(html.includes('height="476"'));
  assert(html.includes("其余 8 项见完整内容"));
  assert(html.includes("<title>类别20: 20 · 10%</title>"));
});

test("pie chart truncates long legend labels while preserving the full title", () => {
  const longLabel = "这是一个非常非常长的药品类别名称用于移动端测试";
  const entry = {
    ...richArtifactFixtures.pieChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "pie",
        data: [{ category: longLabel, value: 10 }],
        encoding: { category: "category", value: "value" },
      },
    },
  } as RichArtifactEntry;
  const html = render(entry);
  assert(html.includes("<title>这是一个非常非常长的药品类别名称用于移动端测试</title>"));
  assert(html.includes("这是一个非常非常长的药品类别名称用于移动端…"));
});

test("line chart renderer produces a line path with points", () => {
  const html = render(richArtifactFixtures.lineChart);
  assert(html.includes('aria-label="line chart"'));
  assert(html.includes("strokeWidth"));
  assert(html.includes("<circle"));
});

test("line chart renderer supports multi-series trend data", () => {
  const entry = {
    ...richArtifactFixtures.lineChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "line",
        data: [
          { day: "D1", category: "抗凝药", count: 2 },
          { day: "D2", category: "抗凝药", count: 3 },
          { day: "D1", category: "降压药", count: 5 },
          { day: "D2", category: "降压药", count: 4 },
        ],
        encoding: { x: "day", y: "count", series: "category" },
      },
    },
  } as RichArtifactEntry;
  const html = render(entry);
  assert(html.includes("2 个节点 · 2 组 · 折线图"));
  assert(html.includes("多组趋势"));
  assert(html.includes("抗凝药"));
  assert(html.includes("降压药"));
});

test("file renderer communicates download-first behavior", () => {
  const html = render(richArtifactFixtures.file);
  assert(html.includes('data-rich-artifact-renderer="file.v1"'));
  assert(html.includes("下载型交付文件"));
  assert(html.includes("details.xlsx"));
  assert(html.includes("Excel"));
  assert(html.includes("可下载"));
  assert(!html.includes("完成后即可编辑"));
});

test("document renderer communicates readable fallback behavior", () => {
  const html = render(richArtifactFixtures.document, [
    "# 药品审阅报告",
    "",
    "## 背景",
    "患者存在多药并用，需要交接重点核对。",
    "",
    "- 核对抗凝药",
    "- 关注肾功能",
    "",
    "| 药品 | 风险 |",
    "| --- | --- |",
    "| 华法林 | 出血 |",
  ].join("\n"));
  assert(html.includes('data-rich-artifact-renderer="document.v1"'));
  assert(html.includes("阅读型文档"));
  assert(html.includes("阅读预览"));
  assert(html.includes("小节"));
  assert(html.includes("列表"));
  assert(html.includes("药品审阅报告"));
  assert(html.includes("患者存在多药并用"));
  assert(html.includes("核对抗凝药"));
  assert(html.includes("华法林"));
  assert(html.includes('data-document-preview-table="true"'));
  assert(html.includes("8 行"));
});

test("document renderer keeps a loading state when fallback content is unavailable", () => {
  const html = render(richArtifactFixtures.document);
  assert(html.includes("等待正文加载"));
  assert(html.includes("内容加载完成后会在这里显示阅读预览"));
});

test("invalid chart declaration falls back to error state instead of blank svg", () => {
  const invalid = {
    ...richArtifactFixtures.barChart,
    source: {
      kind: "inline_chart",
      spec: {
        chart_kind: "bar",
        data: [{ category: "A", value: "not-a-number" }],
        encoding: { x: "category", y: "value" },
      },
    },
  } as unknown as RichArtifactEntry;
  const html = render(invalid);
  assert(html.includes('data-rich-artifact-renderer="error"'));
  assert(!html.includes("<svg"));
});

function renderNode(node: React.ReactNode): string {
  if (node === null || node === undefined || typeof node === "boolean") return "";
  if (typeof node === "string" || typeof node === "number") return escapeHtml(String(node));
  if (Array.isArray(node)) return node.map(renderNode).join("");
  if (!React.isValidElement(node)) return "";

  if (node.type === React.Fragment) {
    return renderNode(node.props.children);
  }

  if (typeof node.type === "function") {
    const Component = node.type as (props: unknown) => React.ReactNode;
    return renderNode(Component(node.props));
  }

  if (typeof node.type !== "string") return "";

  const tag = String(node.type);
  const attrs = Object.entries(node.props as Record<string, unknown>)
    .filter(([key, value]) => key !== "children" && key !== "key" && value !== undefined && value !== null && typeof value !== "function")
    .map(([key, value]) => {
      const attr = key === "className" ? "class" : key;
      return `${attr}="${escapeHtml(String(value))}"`;
    })
    .join(" ");
  const open = attrs ? `<${tag} ${attrs}>` : `<${tag}>`;
  return `${open}${renderNode(node.props.children)}</${tag}>`;
}

function escapeHtml(value: string): string {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
