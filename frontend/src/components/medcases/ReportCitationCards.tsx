"use client";

import { ChevronDown } from "lucide-react";
import { Fragment, useEffect, useId, useState } from "react";

import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { originalSourceLinks } from "@/components/skill-run/ReportSources";
import type { ReportSource } from "@/lib/hospital-api";
import { cn } from "@/lib/utils";
import {
  splitCitationAppendix,
  type QuoteNode,
  type ReportCitation,
} from "./report-citations";

const QUALITY_LABEL: Record<string, string> = {
  snapshot_original: "院内原始快照",
  ocr: "OCR 识别",
  needs_review: "需人工核对",
};

/** 来源位置：附录首行括号里的说法优先，缺了再用 sources_json 的文档名和页码。 */
const citationWhere = (
  citation: Pick<ReportCitation, "where">,
  source?: ReportSource | null,
) =>
  citation.where ||
  [source?.document_name, source?.page_no ? `第${source.page_no}页` : ""]
    .filter(Boolean)
    .join(" ");

/** 跳到病历原文的链接：沿用主线结果页的同一套定位（需要知道是哪份病历）。 */
const citationLinks = (source?: ReportSource | null) =>
  source?.encounter_id && source.source_ref
    ? originalSourceLinks(
        { ...source, source_ref: source.source_ref, excerpt: source.quote || "",
          source_kind: source.source_kind || undefined, document_name: source.document_name || undefined,
          version_id: source.version_id || undefined, unit_id: source.unit_id || undefined,
          original_page_url: source.original_source_url || source.original_page_url || undefined },
        { encounter_id: source.encounter_id, version_id: source.version_id || "" },
      )
    : [];

/** 收起时的一行摘要：把固定行拍平成一句，让 S1/S2 这种同类引用也能分开。 */
const citationPreview = (citation: ReportCitation) =>
  citation.nodes
    .map((node) =>
      node.kind === "field"
        ? `${node.key} ${node.value}`
        : node.text,
    )
    .join(" ")
    .slice(0, 80);

type QuoteGroup =
  | { kind: "fields"; rows: { key: string; value: string }[] }
  | { kind: "node"; node: QuoteNode };

/** 连续的字段行合成一组，键的宽度才能对齐，虚线也只画一次。 */
function groupQuoteNodes(nodes: QuoteNode[]): QuoteGroup[] {
  const groups: QuoteGroup[] = [];
  for (const node of nodes) {
    const last = groups[groups.length - 1];
    if (node.kind === "field") {
      if (last?.kind === "fields") last.rows.push(node);
      else groups.push({ kind: "fields", rows: [node] });
      continue;
    }
    groups.push({ kind: "node", node });
  }
  return groups;
}

/** 原文片段的固定行：小节标题、字段行（键值）、普通段落。 */
export function CitationQuote({
  nodes,
  className,
}: {
  nodes: QuoteNode[];
  className?: string;
}) {
  return (
    <div className={cn("space-y-2 text-[13px] leading-6", className)}>
      {groupQuoteNodes(nodes).map((group, index) => {
        if (group.kind === "fields")
          return (
            <dl
              key={index}
              className="grid grid-cols-[minmax(4rem,auto)_1fr] gap-x-3 gap-y-1"
            >
              {group.rows.map((row, rowIndex) => {
                const divider =
                  rowIndex === group.rows.length - 1
                    ? ""
                    : "border-b border-dashed border-border/60 pb-1";
                return (
                  <Fragment key={rowIndex}>
                    <dt
                      className={cn(
                        "min-w-0 break-words text-xs text-muted-foreground",
                        divider,
                      )}
                    >
                      {row.key}
                    </dt>
                    <dd className={cn("min-w-0 break-words", divider)}>
                      {row.value}
                    </dd>
                  </Fragment>
                );
              })}
            </dl>
          );
        const node = group.node;
        if (node.kind === "section")
          return (
            <div
              key={index}
              className="flex items-center gap-1.5 pt-1 text-xs font-semibold text-foreground/80 first:pt-0"
            >
              <span className="h-3 w-0.5 rounded-full bg-primary/60" />
              {node.text}
            </div>
          );
        if (node.kind === "label")
          return (
            <div key={index} className="text-xs font-medium text-muted-foreground">
              {node.text}
            </div>
          );
        if (node.kind === "text")
          return (
            <p key={index} className="break-words">
              {node.text}
            </p>
          );
        return null;
      })}
    </div>
  );
}

/** 一条引用：默认收成一行，点行或点正文里的 [S1] 才展开原文。 */
function ReportCitationRow({
  citation,
  source,
  expanded,
  anchorId,
  onToggle,
}: {
  citation: ReportCitation;
  source?: ReportSource | null;
  expanded: boolean;
  anchorId: string;
  onToggle: () => void;
}) {
  const where = citationWhere(citation, source);
  const quality = QUALITY_LABEL[source?.quality || ""] || "";
  const preview = citationPreview(citation);
  return (
    <article id={anchorId} className="overflow-hidden rounded-lg border bg-card">
      <button
        type="button"
        aria-expanded={expanded}
        onClick={onToggle}
        className="flex w-full items-center gap-2 px-3 py-2 text-left hover:bg-muted/40"
      >
        <span className="rounded bg-primary/10 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-primary">
          {citation.id}
        </span>
        <span className="shrink-0 text-xs font-medium">{citation.label}</span>
        {where ? (
          <span className="shrink-0 text-xs text-muted-foreground">{where}</span>
        ) : null}
        {quality ? (
          <span className="shrink-0 rounded border px-1.5 text-[11px] text-muted-foreground">
            {quality}
          </span>
        ) : null}
        {expanded ? null : (
          <span className="min-w-0 truncate text-xs text-muted-foreground/80">
            {preview}
          </span>
        )}
        <ChevronDown
          className={cn(
            "ml-auto h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform",
            expanded && "rotate-180",
          )}
        />
      </button>
      {expanded ? (
        <div className="border-t px-3 py-2.5">
          {citation.nodes.length ? (
            <CitationQuote nodes={citation.nodes} />
          ) : (
            <p className="text-xs text-muted-foreground">（本次未取得原文片段）</p>
          )}
          {citationLinks(source).map(({ url, label }) => (
            <a
              key={url}
              href={url}
              target="_blank"
              rel="noreferrer"
              className="mr-3 mt-2 inline-block text-xs text-primary underline"
            >
              {label}
            </a>
          ))}
        </div>
      ) : null}
    </article>
  );
}

/**
 * 报告正文：附录之前的正文照旧渲染，引用原文逐条收成一行。
 * 点正文里的 [S1] 胶囊就展开对应的那条，并滚到它上面。
 */
export function ReportMarkdown({
  content,
  sources,
  className,
}: {
  content: string | null | undefined;
  sources?: Record<string, ReportSource> | null;
  className?: string;
}) {
  const { body, citations } = splitCitationAppendix(content);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [pendingScroll, setPendingScroll] = useState<string | null>(null);
  const anchorPrefix = `citation-${useId().replace(/[:]/g, "")}`;
  const anchorId = (id: string) => `${anchorPrefix}-${id}`;

  useEffect(() => {
    if (!pendingScroll) return;
    document
      .getElementById(anchorId(pendingScroll))
      ?.scrollIntoView({ behavior: "smooth", block: "center" });
    setPendingScroll(null);
    // anchorId 只依赖稳定的前缀，展开后滚动一次即可。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingScroll]);

  const citationIds = Array.from(
    new Set([
      ...Object.keys(sources || {}),
      ...citations.map((citation) => citation.id),
    ]),
  );

  const handleCitationClick = (id: string) => {
    if (!citations.some((citation) => citation.id === id)) return;
    setExpandedId(id);
    setPendingScroll(id);
  };

  return (
    <div className={cn("report-sheet max-w-none", className)}>
      {body ? (
        <MarkdownRenderer
          content={body}
          citationIds={citationIds}
          onCitationClick={handleCitationClick}
        />
      ) : null}
      {citations.length ? (
        <section className="mt-4">
          <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <span className="font-medium">引用原文 · {citations.length} 条</span>
            <span className="ml-auto">内容据原件整理，使用时请对照原文。</span>
          </div>
          <div className="grid gap-2">
            {citations.map((citation) => (
              <ReportCitationRow
                key={citation.id}
                citation={citation}
                source={sources?.[citation.id]}
                expanded={expandedId === citation.id}
                anchorId={anchorId(citation.id)}
                onToggle={() =>
                  setExpandedId(expandedId === citation.id ? null : citation.id)
                }
              />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}
