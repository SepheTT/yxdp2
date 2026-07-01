import React from "react";

import type {
  RichArtifactEntry,
  RichArtifactRenderer,
  RichChartSpecV1,
  RichTableSpecV1,
} from "../../../lib/rich-artifacts";

type RichArtifactRendererProps = {
  entry: RichArtifactEntry;
};

type RendererComponent = (props: RichArtifactRendererProps) => React.ReactElement;

const PALETTE = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2"];

export const richArtifactRendererRegistry: Record<RichArtifactRenderer, RendererComponent> = {
  "document.v1": DocumentArtifactRenderer,
  "table.v1": TableArtifactRenderer,
  "chart.v1": ChartArtifactRenderer,
  "file.v1": FileArtifactRenderer,
};

export function RichArtifactView({ entry }: RichArtifactRendererProps) {
  const Renderer = richArtifactRendererRegistry[entry.renderer];
  if (!Renderer) {
    return <RichArtifactErrorState title={entry.title} message="暂不支持此 Artifact 类型。" />;
  }
  return <Renderer entry={entry} />;
}

export function TableArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "inline_table") {
    return <RichArtifactErrorState title={entry.title} message="表格声明无效，已保留 fallback 文件。" />;
  }
  const tableSpec = entry.source.spec;
  return (
    <section className="rounded-md border border-border bg-background text-foreground" data-rich-artifact-renderer="table.v1">
      <RichArtifactHeader entry={entry} subtitle={`${tableSpec.rows.length} 行 · ${tableSpec.columns.length} 列`} />
      <div className="overflow-x-auto">
        <table className="min-w-full border-collapse text-sm">
          <thead>
            <tr className="border-y border-border bg-muted/40">
              {tableSpec.columns.map((column) => (
                <th key={column.key} className="px-3 py-2 text-left font-medium text-muted-foreground">
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tableSpec.rows.map((row, index) => (
              <tr key={index} className="border-b border-border last:border-b-0">
                {tableSpec.columns.map((column) => (
                  <td key={column.key} className="px-3 py-2 align-top">
                    {formatCell(row[column.key])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <RichArtifactFallback entry={entry} />
    </section>
  );
}

export function ChartArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "inline_chart") {
    return <RichArtifactErrorState title={entry.title} message="图表声明无效，已保留 fallback 文件。" />;
  }
  const chart = renderChartSvg(entry.source.spec);
  if (!chart) {
    return <RichArtifactErrorState title={entry.title} message="图表数据无法渲染，已保留 fallback 文件。" />;
  }
  return (
    <section className="rounded-md border border-border bg-background text-foreground" data-rich-artifact-renderer="chart.v1">
      <RichArtifactHeader entry={entry} subtitle={chart.subtitle} />
      <div className="overflow-x-auto px-4 pb-4">
        {chart.svg}
      </div>
      <RichArtifactFallback entry={entry} />
    </section>
  );
}

export function DocumentArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "path") {
    return <RichArtifactErrorState title={entry.title} message="文档声明无效。" />;
  }
  return (
    <section className="rounded-md border border-border bg-background p-4" data-rich-artifact-renderer="document.v1">
      <RichArtifactHeader entry={entry} subtitle={entry.source.contentType || "document"} />
      <p className="mt-3 text-sm text-muted-foreground">
        完整文档已保存为 Artifact，可打开或下载 fallback 文件查看。
      </p>
    </section>
  );
}

export function FileArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "path") {
    return <RichArtifactErrorState title={entry.title} message="文件声明无效。" />;
  }
  return (
    <section className="rounded-md border border-border bg-background p-4" data-rich-artifact-renderer="file.v1">
      <RichArtifactHeader entry={entry} subtitle={entry.source.path} />
      <p className="mt-3 text-sm text-muted-foreground">
        此 Artifact 以下载为主，预览不是必需能力。
      </p>
    </section>
  );
}

function RichArtifactHeader({ entry, subtitle }: { entry: RichArtifactEntry; subtitle?: string }) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
      <div>
        <h3 className="text-sm font-semibold leading-6">{entry.title}</h3>
        {subtitle ? <p className="text-xs text-muted-foreground">{subtitle}</p> : null}
      </div>
      <span className="rounded border border-border px-2 py-1 text-[11px] font-medium text-muted-foreground">
        {richArtifactTypeLabel(entry)}
      </span>
    </header>
  );
}

function RichArtifactFallback({ entry }: { entry: RichArtifactEntry }) {
  if (!entry.fallback) return null;
  return (
    <footer className="border-t border-border px-4 py-2 text-xs text-muted-foreground">
      完整内容：{entry.fallback.title || entry.fallback.path}
    </footer>
  );
}

function richArtifactTypeLabel(entry: RichArtifactEntry): string {
  if (entry.artifactType === "table") return "表格";
  if (entry.artifactType === "chart") return "图表";
  if (entry.artifactType === "document") return "文档";
  return "文件";
}

function RichArtifactErrorState({ title, message }: { title: string; message: string }) {
  return (
    <section className="rounded-md border border-dashed border-border bg-muted/20 p-4" data-rich-artifact-renderer="error">
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="mt-2 text-sm text-muted-foreground">{message}</p>
    </section>
  );
}

function renderChartSvg(spec: RichChartSpecV1): { svg: React.ReactElement; subtitle: string } | null {
  if (spec.chart_kind === "pie") return renderPieChart(spec);
  if (spec.chart_kind === "line") return renderLineChart(spec);
  return renderBarChart(spec);
}

function renderBarChart(spec: Extract<RichChartSpecV1, { chart_kind: "bar" }>) {
  const height = 320;
  const padding = { top: 24, right: 24, bottom: 64, left: 48 };
  const values = spec.data.map((point) => numeric(point[spec.encoding.y]));
  if (!values.length || values.some((value) => value == null)) return null;
  const max = Math.max(...values.map((value) => value || 0), 1);
  const barGap = 12;
  const barWidth = 24;
  const chartWidth = Math.max(568, spec.data.length * barWidth + Math.max(0, spec.data.length - 1) * barGap);
  const width = padding.left + chartWidth + padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  return {
    subtitle: `${spec.data.length} 项 · 柱状图`,
    svg: (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="bar chart" className="h-auto max-w-none min-w-[520px]">
        <line x1={padding.left} y1={height - padding.bottom} x2={width - padding.right} y2={height - padding.bottom} stroke="#94a3b8" />
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} stroke="#94a3b8" />
        {spec.data.map((point, index) => {
          const value = values[index] || 0;
          const barHeight = (value / max) * chartHeight;
          const x = padding.left + index * (barWidth + barGap);
          const y = height - padding.bottom - barHeight;
          const label = String(point[spec.encoding.x] ?? "");
          return (
            <g key={index}>
              <rect x={x} y={y} width={barWidth} height={barHeight} rx={4} fill={PALETTE[index % PALETTE.length]} />
              <text x={x + barWidth / 2} y={y - 6} textAnchor="middle" className="fill-foreground text-[11px]">{value}</text>
              <text x={x + barWidth / 2} y={height - padding.bottom + 20} textAnchor="middle" className="fill-muted-foreground text-[11px]">{truncate(label, 8)}</text>
            </g>
          );
        })}
      </svg>
    ),
  };
}

function renderLineChart(spec: Extract<RichChartSpecV1, { chart_kind: "line" }>) {
  const height = 320;
  const padding = { top: 24, right: 24, bottom: 56, left: 48 };
  const values = spec.data.map((point) => numeric(point[spec.encoding.y]));
  if (!values.length || values.some((value) => value == null)) return null;
  const max = Math.max(...values.map((value) => value || 0), 1);
  const min = Math.min(...values.map((value) => value || 0), 0);
  const chartWidth = Math.max(568, Math.max(1, spec.data.length - 1) * 32);
  const width = padding.left + chartWidth + padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const points = spec.data.map((point, index) => {
    const value = values[index] || 0;
    const x = padding.left + (index / Math.max(1, spec.data.length - 1)) * chartWidth;
    const y = padding.top + ((max - value) / Math.max(1, max - min)) * chartHeight;
    return { x, y, label: String(point[spec.encoding.x] ?? ""), value };
  });
  const path = points.map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`).join(" ");
  return {
    subtitle: `${spec.data.length} 项 · 折线图`,
    svg: (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="line chart" className="h-auto max-w-none min-w-[520px]">
        <line x1={padding.left} y1={height - padding.bottom} x2={width - padding.right} y2={height - padding.bottom} stroke="#94a3b8" />
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} stroke="#94a3b8" />
        <path d={path} fill="none" stroke="#2563eb" strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" />
        {points.map((point, index) => (
          <g key={index}>
            <circle cx={point.x} cy={point.y} r={4} fill="#2563eb" />
            <text x={point.x} y={height - padding.bottom + 20} textAnchor="middle" className="fill-muted-foreground text-[11px]">{truncate(point.label, 8)}</text>
          </g>
        ))}
      </svg>
    ),
  };
}

function renderPieChart(spec: Extract<RichChartSpecV1, { chart_kind: "pie" }>) {
  const values = spec.data.map((point) => numeric(point[spec.encoding.value]));
  if (!values.length || values.some((value) => value == null)) return null;
  const numericValues = values.map((value) => value || 0);
  const total = numericValues.reduce((sum, value) => sum + Math.max(0, value), 0);
  if (total <= 0) return null;
  const width = 640;
  const height = Math.max(320, 112 + spec.data.length * 28);
  const cx = 180;
  const cy = 160;
  const radius = 96;
  let currentAngle = -Math.PI / 2;
  return {
    subtitle: `${spec.data.length} 项 · 饼图`,
    svg: (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="pie chart" className="h-auto max-w-none min-w-[520px]">
        {spec.data.map((point, index) => {
          const value = Math.max(0, numericValues[index] || 0);
          const nextAngle = currentAngle + (value / total) * Math.PI * 2;
          const path = describeArc(cx, cy, radius, currentAngle, nextAngle);
          currentAngle = nextAngle;
          const label = String(point[spec.encoding.category] ?? "");
          return (
            <g key={index}>
              <path d={path} fill={PALETTE[index % PALETTE.length]} />
              <rect x={330} y={88 + index * 28} width={12} height={12} rx={2} fill={PALETTE[index % PALETTE.length]} />
              <text x={350} y={98 + index * 28} className="fill-foreground text-[12px]">{label} · {Math.round((value / total) * 100)}%</text>
            </g>
          );
        })}
      </svg>
    ),
  };
}

function describeArc(cx: number, cy: number, radius: number, startAngle: number, endAngle: number): string {
  const start = polar(cx, cy, radius, endAngle);
  const end = polar(cx, cy, radius, startAngle);
  const largeArc = endAngle - startAngle <= Math.PI ? 0 : 1;
  return [
    `M ${cx} ${cy}`,
    `L ${start.x} ${start.y}`,
    `A ${radius} ${radius} 0 ${largeArc} 0 ${end.x} ${end.y}`,
    "Z",
  ].join(" ");
}

function polar(cx: number, cy: number, radius: number, angle: number) {
  return { x: cx + radius * Math.cos(angle), y: cy + radius * Math.sin(angle) };
}

function numeric(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value);
}

function truncate(value: string, max: number): string {
  return value.length <= max ? value : `${value.slice(0, max - 1)}…`;
}
