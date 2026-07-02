import React from "react";

import type {
  RichArtifactEntry,
  RichArtifactRenderer,
  RichChartSpecV1,
  RichTableSpecV1,
} from "../../../lib/rich-artifacts";

type RichArtifactRendererProps = {
  entry: RichArtifactEntry;
  sourceContent?: string;
};

type RendererComponent = (props: RichArtifactRendererProps) => React.ReactElement;

const PALETTE = ["#2563eb", "#16a34a", "#f59e0b", "#dc2626", "#7c3aed", "#0891b2"];
const SOFT_GRID = "#e2e8f0";
const AXIS = "#94a3b8";

export const richArtifactRendererRegistry: Record<RichArtifactRenderer, RendererComponent> = {
  "document.v1": DocumentArtifactRenderer,
  "table.v1": TableArtifactRenderer,
  "chart.v1": ChartArtifactRenderer,
  "file.v1": FileArtifactRenderer,
};

export function RichArtifactView({ entry, sourceContent }: RichArtifactRendererProps) {
  const Renderer = richArtifactRendererRegistry[entry.renderer];
  if (!Renderer) {
    return <RichArtifactErrorState title={entry.title} message="暂不支持此 Artifact 类型。" />;
  }
  return <Renderer entry={entry} sourceContent={sourceContent} />;
}

export function TableArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "inline_table") {
    return <RichArtifactErrorState title={entry.title} message="表格声明无效，已保留 fallback 文件。" />;
  }
  const tableSpec = entry.source.spec;
  const numericColumns = new Set(tableSpec.columns.filter((column) => column.type === "number").map((column) => column.key));
  const filledCellCount = tableSpec.rows.reduce((count, row) => (
    count + tableSpec.columns.filter((column) => row[column.key] !== null && row[column.key] !== undefined && row[column.key] !== "").length
  ), 0);
  return (
    <section className="overflow-hidden rounded-[18px] bg-background text-foreground" data-rich-artifact-renderer="table.v1">
      <RichArtifactHeader entry={entry} subtitle={`${tableSpec.rows.length} 行 · ${tableSpec.columns.length} 列`} />
      <div className="grid gap-2 px-4 pb-3 sm:grid-cols-3">
        <MetricPill label="行数" value={String(tableSpec.rows.length)} />
        <MetricPill label="列数" value={String(tableSpec.columns.length)} />
        <MetricPill label="有效单元格" value={String(filledCellCount)} />
      </div>
      <div className="max-h-[68vh] overflow-x-auto overflow-y-auto rounded-[16px] bg-muted/15">
        <table className="min-w-full border-separate border-spacing-0 text-sm">
          <thead>
            <tr className="bg-muted/45">
              {tableSpec.columns.map((column) => (
                <th
                  key={column.key}
                  data-column-type={column.type || "text"}
                  className={[
                    "sticky top-0 z-10 bg-muted/85 px-3 py-2.5 text-left text-xs font-semibold text-muted-foreground shadow-[0_1px_0_rgba(148,163,184,0.18)] backdrop-blur",
                    numericColumns.has(column.key) ? "text-right tabular-nums" : "",
                  ].filter(Boolean).join(" ")}
                >
                  {column.label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {tableSpec.rows.map((row, index) => (
              <tr key={index} className="group odd:bg-background even:bg-muted/20 hover:bg-muted/35">
                {tableSpec.columns.map((column) => (
                  <td
                    key={column.key}
                    className={[
                      "border-b border-border-faint/55 px-3 py-2.5 align-top leading-5 group-last:border-b-0",
                      numericColumns.has(column.key) ? "text-right font-medium tabular-nums" : "min-w-[9rem]",
                    ].filter(Boolean).join(" ")}
                  >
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
    <section className="overflow-hidden rounded-[18px] bg-background text-foreground" data-rich-artifact-renderer="chart.v1">
      <RichArtifactHeader entry={entry} subtitle={chart.subtitle} />
      <div className="px-4 pb-3 text-xs text-muted-foreground">
        <span className="font-medium text-foreground">{chart.summary}</span>
      </div>
      <div className="overflow-x-auto px-4 pb-4">
        <div className="inline-block min-w-full rounded-[18px] bg-muted/15 p-3">
          {chart.svg}
        </div>
      </div>
      <RichArtifactFallback entry={entry} />
    </section>
  );
}

export function DocumentArtifactRenderer({ entry, sourceContent }: RichArtifactRendererProps) {
  if (entry.source.kind !== "path") {
    return <RichArtifactErrorState title={entry.title} message="文档声明无效。" />;
  }
  const preview = buildDocumentPreview(sourceContent || "");
  return (
    <section className="overflow-hidden rounded-[18px] bg-background" data-rich-artifact-renderer="document.v1">
      <RichArtifactHeader entry={entry} subtitle={entry.source.contentType || "文档"} />
      <DocumentPreviewHero preview={preview} />
      {preview.blocks.length ? (
        <article className="max-h-[68vh] overflow-y-auto px-4 pb-5 pt-2">
          <div className="mx-auto max-w-[76ch] rounded-[18px] bg-muted/15 px-5 py-4 text-sm leading-6 text-foreground sm:px-7 sm:py-6">
            {preview.blocks.map((block, index) => {
              if (block.type === "heading") {
                return <h4 key={index} className="pt-2 text-base font-semibold leading-7 text-foreground first:pt-0">{block.text}</h4>;
              }
              if (block.type === "list") {
                return (
                  <ul key={index} className="space-y-1.5 rounded-[14px] bg-background/75 px-5 py-3 text-muted-foreground">
                    {block.items.map((item, itemIndex) => <li key={itemIndex} className="list-disc">{item}</li>)}
                  </ul>
                );
              }
              if (block.type === "table") {
                return (
                  <div key={index} className="overflow-x-auto rounded-[14px] bg-muted/15" data-document-preview-table="true">
                    <table className="min-w-full border-separate border-spacing-0 text-sm">
                      <thead>
                        <tr className="bg-muted/50">
                          {block.headers.map((header) => (
                            <th key={header} className="px-3 py-2 text-left text-xs font-semibold text-muted-foreground">
                              {header}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {block.rows.map((row, rowIndex) => (
                          <tr key={rowIndex} className="odd:bg-background even:bg-muted/20">
                            {block.headers.map((header, cellIndex) => (
                              <td key={`${header}-${cellIndex}`} className="border-b border-border-faint/55 px-3 py-2 align-top text-muted-foreground">
                                {row[cellIndex] || ""}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                );
              }
              return <p key={index} className="text-muted-foreground">{block.text}</p>;
            })}
          </div>
        </article>
      ) : (
        <div className="px-4 py-5">
          <p className="max-w-[62ch] text-sm leading-6 text-muted-foreground">
            完整正文已保存为可下载的 fallback Artifact。内容加载完成后会在这里显示阅读预览。
          </p>
        </div>
      )}
      <footer className="px-4 pb-3 text-xs text-muted-foreground">
        <RichArtifactPathLine source={entry.source} />
      </footer>
    </section>
  );
}

export function FileArtifactRenderer({ entry }: RichArtifactRendererProps) {
  if (entry.source.kind !== "path") {
    return <RichArtifactErrorState title={entry.title} message="文件声明无效。" />;
  }
  const filename = entry.source.title || entry.source.path.split("/").filter(Boolean).pop() || entry.source.path;
  const fileType = sourceTypeLabel(entry.source);
  return (
    <section className="overflow-hidden rounded-[18px] bg-background" data-rich-artifact-renderer="file.v1">
      <RichArtifactHeader entry={entry} subtitle={entry.source.path} />
      <div className="px-4 pb-5 pt-1">
        <div className="grid gap-4 rounded-[18px] bg-muted/15 p-4 sm:grid-cols-[1fr_auto] sm:items-center">
          <div>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="rounded-full bg-background px-2.5 py-1 text-xs font-medium text-foreground">{fileType}</span>
              <span className="text-xs text-muted-foreground">下载型交付文件</span>
            </div>
            <p className="max-w-[62ch] text-sm leading-6 text-muted-foreground">
              这个结果以原始文件为准，适合导入表格软件、归档或交给下游系统处理。使用上方下载按钮可直接保存文件。
            </p>
            <RichArtifactPathLine source={entry.source} />
          </div>
          <div className="min-w-[12rem] rounded-[16px] bg-background px-4 py-3 text-xs text-muted-foreground shadow-[inset_0_0_0_1px_rgba(148,163,184,0.16)]">
            <span className="block text-[11px] font-medium uppercase tracking-normal text-muted-foreground">文件名</span>
            <span className="mt-1 block break-all font-medium text-foreground">{filename}</span>
          </div>
        </div>
      </div>
    </section>
  );
}

function RichArtifactHeader({ entry, subtitle }: { entry: RichArtifactEntry; subtitle?: string }) {
  return (
    <header className="flex flex-wrap items-start justify-between gap-3 px-4 pb-2 pt-3">
      <div>
        <p className="text-[11px] font-medium uppercase tracking-normal text-muted-foreground">{richArtifactTypeLabel(entry)}</p>
        <h3 className="mt-0.5 text-base font-semibold leading-6">{entry.title}</h3>
        {subtitle ? <p className="text-xs text-muted-foreground">{subtitle}</p> : null}
      </div>
      <span className="rounded-full bg-muted/40 px-2.5 py-1 text-[11px] font-medium text-muted-foreground">
        {richArtifactCapabilityLabel(entry)}
      </span>
    </header>
  );
}

function MetricPill({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-[14px] bg-muted/20 px-3 py-2">
      <span className="block text-[11px] text-muted-foreground">{label}</span>
      <span className="mt-0.5 block text-sm font-semibold text-foreground tabular-nums">{value}</span>
    </div>
  );
}

function RichArtifactFallback({ entry }: { entry: RichArtifactEntry }) {
  if (!entry.fallback) return null;
  return (
    <footer className="px-4 pb-3 pt-1 text-xs text-muted-foreground">
      <span className="font-medium text-foreground">完整内容</span>
      <span className="mx-2">·</span>
      <span>{entry.fallback.title || entry.fallback.path}</span>
      {entry.fallback.contentType ? <span className="ml-2 rounded-full bg-muted/35 px-1.5 py-0.5">{sourceTypeLabel(entry.fallback)}</span> : null}
    </footer>
  );
}

function richArtifactTypeLabel(entry: RichArtifactEntry): string {
  if (entry.artifactType === "table") return "表格";
  if (entry.artifactType === "chart") return "图表";
  if (entry.artifactType === "document") return "文档";
  return "文件";
}

function richArtifactCapabilityLabel(entry: RichArtifactEntry): string {
  if (entry.capabilities.download && entry.capabilities.download !== "none") return "可下载";
  if (entry.capabilities.copy && entry.capabilities.copy !== "none") return "可复制";
  return "只读";
}

function RichArtifactPathLine({ source }: { source: { path: string; title?: string; contentType?: string } }) {
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      <span className="rounded-full bg-muted/35 px-2 py-1 font-mono">{source.path}</span>
      {source.contentType ? <span>{sourceTypeLabel(source)}</span> : null}
      {source.title && source.title !== source.path ? <span>{source.title}</span> : null}
    </div>
  );
}

function RichArtifactErrorState({ title, message }: { title: string; message: string }) {
  return (
    <section className="rounded-[18px] bg-muted/25 p-4" data-rich-artifact-renderer="error">
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="mt-2 text-sm text-muted-foreground">{message}</p>
    </section>
  );
}

function renderChartSvg(spec: RichChartSpecV1): { svg: React.ReactElement; subtitle: string; summary: string } | null {
  if (spec.chart_kind === "pie") return renderPieChart(spec);
  if (spec.chart_kind === "line") return renderLineChart(spec);
  return renderBarChart(spec);
}

function renderBarChart(spec: Extract<RichChartSpecV1, { chart_kind: "bar" }>) {
  const height = 320;
  const denseLabels = spec.data.length > 8;
  const veryDense = spec.data.length > 36;
  const padding = { top: 24, right: 24, bottom: denseLabels ? 88 : 64, left: 48 };
  const values = spec.data.map((point) => numeric(point[spec.encoding.y]));
  if (!values.length || values.some((value) => value == null)) return null;
  const numericValues = values.map((value) => value ?? 0);
  const max = Math.max(...numericValues, 0);
  const min = Math.min(...numericValues, 0);
  const range = Math.max(1, max - min);
  const total = numericValues.reduce((sum, value) => sum + value, 0);
  const barGap = veryDense ? 4 : denseLabels ? 8 : 12;
  const barWidth = veryDense ? 10 : denseLabels ? 18 : 28;
  const chartWidth = Math.max(568, spec.data.length * barWidth + Math.max(0, spec.data.length - 1) * barGap);
  const width = padding.left + chartWidth + padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const yForValue = (value: number) => padding.top + ((max - value) / range) * chartHeight;
  const zeroY = yForValue(0);
  const gridValues = Array.from(new Set([min, min + range * 0.25, min + range * 0.5, min + range * 0.75, max, 0]));
  return {
    subtitle: `${spec.data.length} 项 · 柱状图`,
    summary: min < 0
      ? `合计 ${formatNumber(total)} · 范围 ${formatNumber(min)}–${formatNumber(max)}`
      : `总计 ${formatNumber(total)} · 最大值 ${formatNumber(max)}`,
    svg: (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="bar chart" className="h-auto max-w-none min-w-[520px]">
        {gridValues.map((value) => {
          const y = yForValue(value);
          return <line key={value} x1={padding.left} y1={y} x2={width - padding.right} y2={y} stroke={value === 0 ? AXIS : SOFT_GRID} strokeDasharray={value === 0 ? undefined : "3 5"} />;
        })}
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} stroke={AXIS} />
        {spec.data.map((point, index) => {
          const value = numericValues[index] || 0;
          const valueY = yForValue(value);
          const barHeight = Math.abs(valueY - zeroY);
          const x = padding.left + index * (barWidth + barGap);
          const y = Math.min(valueY, zeroY);
          const label = String(point[spec.encoding.x] ?? "");
          const labelX = x + barWidth / 2;
          const labelY = height - padding.bottom + (denseLabels ? 44 : 20);
          const labelEvery = denseLabels ? Math.max(1, Math.ceil(spec.data.length / 12)) : 1;
          const showLabel = index === spec.data.length - 1 || index % labelEvery === 0;
          const showValue = spec.data.length <= 24;
          return (
            <g key={index}>
              <title>{label}: {formatNumber(value)}</title>
              <rect x={x} y={y} width={barWidth} height={barHeight} rx={5} fill={PALETTE[index % PALETTE.length]} />
              {showValue ? <text x={labelX} y={value >= 0 ? y - 6 : y + barHeight + 14} textAnchor="middle" className="fill-foreground text-[11px]">{formatNumber(value)}</text> : null}
              {showLabel ? (
                <text
                  x={labelX}
                  y={labelY}
                  textAnchor={denseLabels ? "end" : "middle"}
                  transform={denseLabels ? `rotate(-38 ${labelX} ${labelY})` : undefined}
                  className="fill-muted-foreground text-[11px]"
                >
                  {truncate(label, denseLabels ? 10 : 8)}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>
    ),
  };
}

function renderLineChart(spec: Extract<RichChartSpecV1, { chart_kind: "line" }>) {
  const height = 320;
  const denseLabels = spec.data.length > 12;
  const seriesKey = spec.encoding.series;
  const padding = { top: 24, right: seriesKey ? 132 : 24, bottom: denseLabels ? 72 : 56, left: 48 };
  const values = spec.data.map((point) => numeric(point[spec.encoding.y]));
  if (!values.length || values.some((value) => value == null)) return null;
  const numericValues = values.map((value) => value ?? 0);
  const max = Math.max(...numericValues, 1);
  const min = Math.min(...numericValues, 0);
  const latest = numericValues[numericValues.length - 1] || 0;
  const xLabels = uniqueInOrder(spec.data.map((point) => String(point[spec.encoding.x] ?? ""))).filter(Boolean);
  const chartWidth = Math.max(568, Math.max(1, xLabels.length - 1) * 42);
  const width = padding.left + chartWidth + padding.right;
  const chartHeight = height - padding.top - padding.bottom;
  const series = buildLineSeries(spec, xLabels, numericValues, { min, max, chartHeight, chartWidth, padding });
  return {
    subtitle: series.length > 1 ? `${xLabels.length} 个节点 · ${series.length} 组 · 折线图` : `${spec.data.length} 项 · 折线图`,
    summary: series.length > 1
      ? `范围 ${formatNumber(min)}–${formatNumber(max)} · 多组趋势`
      : `范围 ${formatNumber(min)}–${formatNumber(max)} · 最新 ${formatNumber(latest)}`,
    svg: (
      <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="line chart" className="h-auto max-w-none min-w-[520px]">
        {[0.25, 0.5, 0.75, 1].map((ratio) => {
          const y = height - padding.bottom - ratio * chartHeight;
          return <line key={ratio} x1={padding.left} y1={y} x2={width - padding.right} y2={y} stroke={SOFT_GRID} strokeDasharray="3 5" />;
        })}
        <line x1={padding.left} y1={height - padding.bottom} x2={width - padding.right} y2={height - padding.bottom} stroke={AXIS} />
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} stroke={AXIS} />
        {series.map((item, seriesIndex) => (
          <g key={item.name}>
            <path d={item.path} fill="none" stroke={PALETTE[seriesIndex % PALETTE.length]} strokeWidth={3} strokeLinecap="round" strokeLinejoin="round" />
            {item.points.map((point, pointIndex) => (
              <circle key={`${item.name}-${pointIndex}`} cx={point.x} cy={point.y} r={series.length > 1 ? 3.5 : 4} fill={PALETTE[seriesIndex % PALETTE.length]}>
                <title>{item.name === "总量" ? "" : `${item.name} · `}{point.label}: {formatNumber(point.value)}</title>
              </circle>
            ))}
          </g>
        ))}
        {series[0]?.points.map((point, index) => {
          const labelEvery = denseLabels ? Math.max(1, Math.ceil(xLabels.length / 10)) : 1;
          const showLabel = index === xLabels.length - 1 || index % labelEvery === 0;
          const showValue = series.length === 1 && xLabels.length <= 18;
          return (
            <g key={index}>
              <title>{point.label}: {formatNumber(point.value)}</title>
              {showValue ? <text x={point.x} y={point.y - 10} textAnchor="middle" className="fill-foreground text-[11px]">{formatNumber(point.value)}</text> : null}
              {showLabel ? (
                <text
                  x={point.x}
                  y={height - padding.bottom + (denseLabels ? 36 : 20)}
                  textAnchor={denseLabels ? "end" : "middle"}
                  transform={denseLabels ? `rotate(-35 ${point.x} ${height - padding.bottom + 36})` : undefined}
                  className="fill-muted-foreground text-[11px]"
                >
                  {truncate(point.label, denseLabels ? 10 : 8)}
                </text>
              ) : null}
            </g>
          );
        })}
        {series.length > 1 ? (
          <g>
            {series.slice(0, 6).map((item, index) => (
              <g key={`legend-${item.name}`}>
                <rect x={width - padding.right - 96} y={padding.top + index * 22} width={10} height={10} rx={2} fill={PALETTE[index % PALETTE.length]} />
                <text x={width - padding.right - 80} y={padding.top + 9 + index * 22} className="fill-foreground text-[12px]">
                  <title>{item.name}</title>
                  {truncate(item.name, 12)}
                </text>
              </g>
            ))}
            {series.length > 6 ? (
              <text x={width - padding.right - 96} y={padding.top + 9 + 6 * 22} className="fill-muted-foreground text-[12px]">
                其余 {series.length - 6} 组见完整内容
              </text>
            ) : null}
          </g>
        ) : null}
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
  const width = 560;
  const legendItems = spec.data
    .map((point, index) => ({
      index,
      label: String(point[spec.encoding.category] ?? ""),
      value: Math.max(0, numericValues[index] || 0),
    }))
    .sort((a, b) => b.value - a.value);
  const visibleLegend = legendItems.slice(0, 12);
  const hiddenLegendCount = Math.max(0, legendItems.length - visibleLegend.length);
  const height = Math.max(320, 112 + visibleLegend.length * 28 + (hiddenLegendCount ? 28 : 0));
  const cx = 145;
  const cy = 160;
  const radius = 96;
  let currentAngle = -Math.PI / 2;
  return {
    subtitle: `${spec.data.length} 项 · 饼图`,
    summary: `总计 ${formatNumber(total)} · 最大占比 ${Math.round((Math.max(...numericValues) / total) * 100)}%`,
    svg: (
      <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`} role="img" aria-label="pie chart" className="h-auto w-full min-w-[300px]">
        {spec.data.map((point, index) => {
          const value = Math.max(0, numericValues[index] || 0);
          const nextAngle = currentAngle + (value / total) * Math.PI * 2;
          const path = describeArc(cx, cy, radius, currentAngle, nextAngle);
          currentAngle = nextAngle;
          const label = String(point[spec.encoding.category] ?? "");
          return (
            <g key={index}>
              <path d={path} fill={PALETTE[index % PALETTE.length]}>
                <title>{label}: {formatNumber(value)} · {Math.round((value / total) * 100)}%</title>
              </path>
            </g>
          );
        })}
        {visibleLegend.map((item, legendIndex) => {
          const legendLabel = truncate(item.label, 22);
          return (
            <g key={`legend-${item.index}`}>
              <rect x={290} y={88 + legendIndex * 28} width={12} height={12} rx={2} fill={PALETTE[item.index % PALETTE.length]} />
              <text x={310} y={98 + legendIndex * 28} className="fill-foreground text-[12px]">
                <title>{item.label}</title>
                {legendLabel} · {formatNumber(item.value)} · {Math.round((item.value / total) * 100)}%
              </text>
            </g>
          );
        })}
        {hiddenLegendCount ? (
          <text x={290} y={98 + visibleLegend.length * 28} className="fill-muted-foreground text-[12px]">
            其余 {hiddenLegendCount} 项见完整内容
          </text>
        ) : null}
      </svg>
    ),
  };
}

type DocumentPreviewBlock =
  | { type: "heading"; text: string }
  | { type: "paragraph"; text: string }
  | { type: "list"; items: string[] }
  | { type: "table"; headers: string[]; rows: string[][] };

type DocumentPreview = {
  blocks: DocumentPreviewBlock[];
  stats: string;
  title: string;
  lead: string;
  sectionCount: number;
  tableCount: number;
  listCount: number;
};

function buildDocumentPreview(content: string): DocumentPreview {
  const trimmed = content.trim();
  if (!trimmed) return { blocks: [], stats: "等待正文加载", title: "文档预览", lead: "", sectionCount: 0, tableCount: 0, listCount: 0 };
  const lines = trimmed.split(/\r?\n/);
  const nonEmptyLines = lines.filter((line) => line.trim()).length;
  const blocks: DocumentPreviewBlock[] = [];
  let paragraph: string[] = [];
  let listItems: string[] = [];
  const flushParagraph = () => {
    if (!paragraph.length) return;
    blocks.push({ type: "paragraph", text: paragraph.join(" ").trim() });
    paragraph = [];
  };
  const flushList = () => {
    if (!listItems.length) return;
    blocks.push({ type: "list", items: listItems });
    listItems = [];
  };
  for (let index = 0; index < lines.length; index += 1) {
    if (blocks.length >= 16) break;
    const rawLine = lines[index];
    const line = rawLine.trim();
    if (!line) {
      flushParagraph();
      flushList();
      continue;
    }
    const heading = line.match(/^#{1,4}\s+(.+)$/);
    if (heading) {
      flushParagraph();
      flushList();
      blocks.push({ type: "heading", text: stripInlineMarkdown(heading[1]) });
      continue;
    }
    const list = line.match(/^[-*]\s+(.+)$/) || line.match(/^\d+[.)]\s+(.+)$/);
    if (list) {
      flushParagraph();
      listItems.push(stripInlineMarkdown(list[1]));
      continue;
    }
    if (looksLikeMarkdownTableLine(line)) {
      flushParagraph();
      flushList();
      const tableLines = [line];
      while (index + 1 < lines.length && looksLikeMarkdownTableLine(lines[index + 1].trim())) {
        index += 1;
        tableLines.push(lines[index].trim());
      }
      const table = parseDocumentPreviewTable(tableLines);
      if (table) {
        blocks.push(table);
        continue;
      }
    }
    flushList();
    paragraph.push(stripInlineMarkdown(line));
  }
  flushParagraph();
  flushList();
  const headings = blocks.filter((block): block is Extract<DocumentPreviewBlock, { type: "heading" }> => block.type === "heading");
  const firstParagraph = blocks.find((block): block is Extract<DocumentPreviewBlock, { type: "paragraph" }> => block.type === "paragraph");
  const tableCount = blocks.filter((block) => block.type === "table").length;
  const listCount = blocks.filter((block) => block.type === "list").length;
  return {
    blocks: blocks.slice(0, 16),
    stats: `${nonEmptyLines} 行 · ${trimmed.length} 字`,
    title: headings[0]?.text || "阅读型文档",
    lead: firstParagraph?.text || "",
    sectionCount: headings.length,
    tableCount,
    listCount,
  };
}

function DocumentPreviewHero({ preview }: { preview: DocumentPreview }) {
  return (
    <div className="px-4 pb-3">
      <div className="rounded-[18px] bg-muted/15 px-4 py-3">
        <div className="space-y-3">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-normal text-muted-foreground">阅读型文档 · 阅读预览</p>
            <h4 className="mt-1 text-base font-semibold leading-6 text-foreground">{preview.title}</h4>
            {preview.lead ? <p className="mt-1 line-clamp-2 max-w-[74ch] text-sm leading-6 text-muted-foreground">{preview.lead}</p> : null}
          </div>
          <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
            <MetricPill label="规模" value={preview.stats} />
            <MetricPill label="小节" value={String(preview.sectionCount)} />
            <MetricPill label="列表" value={String(preview.listCount)} />
            <MetricPill label="表格" value={String(preview.tableCount)} />
          </div>
        </div>
      </div>
    </div>
  );
}

function looksLikeMarkdownTableLine(line: string): boolean {
  return line.startsWith("|") && line.endsWith("|") && line.includes("|", 1);
}

function parseDocumentPreviewTable(lines: string[]): Extract<DocumentPreviewBlock, { type: "table" }> | null {
  const parsed = lines
    .map((line) => line.replace(/^\|/, "").replace(/\|$/, "").split("|").map((cell) => stripInlineMarkdown(cell.trim())))
    .filter((row) => row.length > 1);
  const rows = parsed.filter((row) => !row.every((cell) => /^:?-{3,}:?$/.test(cell)));
  if (rows.length < 2) return null;
  const headers = rows[0].slice(0, 6);
  const body = rows.slice(1, 8).map((row) => row.slice(0, headers.length));
  if (!headers.length || !body.length) return null;
  return { type: "table", headers, rows: body };
}

type LineChartPoint = { x: number; y: number; label: string; value: number };

function buildLineSeries(
  spec: Extract<RichChartSpecV1, { chart_kind: "line" }>,
  xLabels: string[],
  numericValues: number[],
  layout: {
    min: number;
    max: number;
    chartHeight: number;
    chartWidth: number;
    padding: { top: number; right: number; bottom: number; left: number };
  },
): Array<{ name: string; path: string; points: LineChartPoint[] }> {
  const seriesKey = spec.encoding.series;
  const range = Math.max(1, layout.max - layout.min);
  const yForValue = (value: number) => layout.padding.top + ((layout.max - value) / range) * layout.chartHeight;
  const xForLabel = (label: string) => {
    const index = Math.max(0, xLabels.indexOf(label));
    return layout.padding.left + (index / Math.max(1, xLabels.length - 1)) * layout.chartWidth;
  };
  if (!seriesKey) {
    const points = spec.data.map((point, index) => {
      const label = String(point[spec.encoding.x] ?? "");
      const value = numericValues[index] || 0;
      return { x: xForLabel(label), y: yForValue(value), label, value };
    });
    return [{ name: "总量", path: pointsToPath(points), points }];
  }

  const grouped = new Map<string, LineChartPoint[]>();
  spec.data.forEach((point, index) => {
    const groupName = String(point[seriesKey] ?? "").trim() || "未分组";
    const label = String(point[spec.encoding.x] ?? "");
    const value = numericValues[index] || 0;
    const series = grouped.get(groupName) || [];
    series.push({ x: xForLabel(label), y: yForValue(value), label, value });
    grouped.set(groupName, series);
  });

  return Array.from(grouped.entries()).map(([name, points]) => ({
    name,
    path: pointsToPath(points),
    points,
  }));
}

function pointsToPath(points: LineChartPoint[]): string {
  return points.map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`).join(" ");
}

function uniqueInOrder(values: string[]): string[] {
  const seen = new Set<string>();
  const result: string[] = [];
  for (const value of values) {
    if (seen.has(value)) continue;
    seen.add(value);
    result.push(value);
  }
  return result;
}

function stripInlineMarkdown(value: string): string {
  return value
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/\[([^\]]+)\]\([^)]+\)/g, "$1")
    .trim();
}

function sourceTypeLabel(source: { path: string; contentType?: string }): string {
  const extension = source.path.split(".").pop()?.toLowerCase() || "";
  if (extension === "csv") return "CSV";
  if (extension === "tsv") return "TSV";
  if (extension === "xlsx" || extension === "xls") return "Excel";
  if (extension === "pdf") return "PDF";
  if (extension === "json") return "JSON";
  if (extension === "md" || extension === "markdown") return "markdown";
  if (extension === "txt") return "text";
  return source.contentType || "download";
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
  if (typeof value === "number") return formatNumber(value);
  return String(value);
}

function truncate(value: string, max: number): string {
  return value.length <= max ? value : `${value.slice(0, max - 1)}…`;
}

function formatNumber(value: number): string {
  return new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 2 }).format(value);
}
