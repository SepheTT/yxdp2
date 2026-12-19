"use client";

import React, { useMemo } from "react";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import {
  knowledgeSourcesInCitationOrder,
  type KnowledgeGrounding,
  type KnowledgeGroundingSource,
} from "@/lib/knowledge-grounding";

import { CitationOriginalImages, knowledgeVisualRequests } from "./CitationOriginalImages";
import type { KnowledgeSourceOwner } from "@/lib/knowledge-source-preview";

type CitationBinding = { number: number; source: KnowledgeGroundingSource };

const NON_PROSE = new Set(["link", "linkReference", "code", "inlineCode", "image", "html", "definition", "footnoteDefinition"]);
const CITATION_RE = /依据\s*[:：]?\s*《([^》]{1,80})》(?:\s*第\s*(\d+)\s*页)?|\[(\d{1,2})\]/g;

function normalizedTitle(value: string): string {
  return value.normalize("NFKC").replace(/\s+/g, " ").trim();
}

function remarkGroundedCitations(
  sources: (KnowledgeGroundingSource | null)[],
  bindings: Map<string, CitationBinding>,
  illustrated: Set<KnowledgeGroundingSource>,
  showUncitedSources: boolean,
) {
  return () => (tree: any) => {
    bindings.clear();
    illustrated.clear();
    const numberByDocument = new Map<string, number>();
    for (const source of sources) {
      if (source && !numberByDocument.has(source.document_id)) {
        numberByDocument.set(source.document_id, numberByDocument.size + 1);
      }
    }

    const splitText = (node: any): any[] | null => {
      if (!node || typeof node !== "object") return null;
      if (node.type === "text") {
        const value = String(node.value || "");
        const children: any[] = [];
        let cursor = 0;
        for (const match of value.matchAll(CITATION_RE)) {
          const index = match.index ?? 0;
          const directNumber = match[3] ? Number(match[3]) : null;
          const title = normalizedTitle(match[1] || "");
          const page = match[2] ? Number(match[2]) : null;
          const matches = directNumber === null
            ? sources.filter((source): source is KnowledgeGroundingSource => (
                source !== null && normalizedTitle(source.document_name) === title
                && (page === null || source.page_no === page)
              ))
            : sources[directNumber - 1]
              ? [sources[directNumber - 1]]
              : [];
          if (matches.length !== 1) continue;
          if (index > cursor) children.push({ type: "text", value: value.slice(cursor, index) });
          const source = matches[0];
          if (!source) continue;
          const number = directNumber ?? numberByDocument.get(source.document_id)!;
          const token = `pi-citation-${number}-${bindings.size}`;
          bindings.set(token, { number, source });
          children.push({
            type: "piGroundedCitation",
            data: {
              hName: "button",
              hProperties: {
                type: "button",
                "data-pi-citation-token": token,
              },
            },
            children: [{ type: "text", value: `[${number}]` }],
          });
          cursor = index + match[0].length;
        }
        if (children.length > 0) {
          if (cursor < value.length) children.push({ type: "text", value: value.slice(cursor) });
          return children;
        }
      }
      return null;
    };
    const visit = (node: any, parent?: any) => {
      if (!node || typeof node !== "object" || NON_PROSE.has(node.type) || !Array.isArray(node.children)) return;
      const owner = ["table", "listItem"].includes(node.type) || (node.type === "paragraph" && !parent) ? node : parent;
      for (let index = 0; index < node.children.length; index += 1) {
        const child = node.children[index];
        const replacement = splitText(child);
        if (replacement) {
          if (owner) {
            const tokens = replacement.flatMap(item => {
              const token = item.data?.hProperties?.["data-pi-citation-token"];
              const binding = bindings.get(token);
              if (!binding || illustrated.has(binding.source)) return [];
              illustrated.add(binding.source);
              return [token];
            });
            const props = owner.data?.hProperties || {};
            owner.data = {...owner.data, hProperties: {...props, "data-visual-citations": [props["data-visual-citations"], ...tokens].filter(Boolean).join(" ")}};
          }
          node.children.splice(index, 1, ...replacement);
          index += replacement.length - 1;
          continue;
        }
        visit(child, owner);
      }
    };
    visit(tree);
    // Only prose transformed into actual citation buttons counts as coverage.
    if (!showUncitedSources) return;
    const cited = new Set(Array.from(bindings.values(), binding => binding.source));
    if (sources.some(source => source && (!cited.has(source) || !illustrated.has(source)))) {
      tree.children.push({ type: "uncitedKnowledgeSources", data: { hName: "div", hProperties: { "data-uncited-knowledge-sources": true } } });
    }
  };
}

export function GroundedCitationMarkdown({
  content,
  grounding,
  onSelectSource,
  sourceOwner,
  showExcerpts = false,
  showUncitedSources = false,
  className = "prose prose-sm max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words",
}: {
  content: string;
  grounding?: KnowledgeGrounding | null;
  onSelectSource?: (sourceRef: string) => void;
  sourceOwner?: KnowledgeSourceOwner | null;
  showExcerpts?: boolean;
  showUncitedSources?: boolean;
  className?: string;
}) {
  const sources = useMemo(() => knowledgeSourcesInCitationOrder(grounding), [grounding]);
  const bindings = useMemo(() => new Map<string, CitationBinding>(), [content, grounding]);
  const illustrated = useMemo(() => new Set<KnowledgeGroundingSource>(), [content, grounding]);
  const plugin = useMemo(
    () => remarkGroundedCitations(sources, bindings, illustrated, showUncitedSources),
    [bindings, illustrated, showUncitedSources, sources],
  );

  const images = (tokens: unknown) => {
    const selected = String(tokens || "").split(" ").flatMap(token => bindings.get(token) || []);
    return <CitationOriginalImages requests={knowledgeVisualRequests(sourceOwner, selected.map(b => b.source), selected.map(b => b.number))} />;
  };
  return <MarkdownRenderer
    content={content}
    className={className}
    remarkPlugins={[plugin]}
    components={{
      p: ({node, children}) => <><p>{children}</p>{images(node?.properties?.["data-visual-citations"])}</>,
      li: ({node, children, className}) => <li className={className}>{children}{images(node?.properties?.["data-visual-citations"])}</li>,
      table: ({node, children}) => <><table>{children}</table>{images(node?.properties?.["data-visual-citations"])}</>,
      button({ node, children, ...props }) {
        const token = node?.properties?.["data-pi-citation-token"] ?? node?.properties?.dataPiCitationToken;
        const binding = typeof token === "string" ? bindings.get(token) : undefined;
        if (!binding) return <button {...props}>{children}</button>;
        return <GroundedCitation binding={binding} showExcerpt={showExcerpts} onSelectSource={onSelectSource}>
          {children}
        </GroundedCitation>;
      },
      div({ node, children, ...props }) {
        if (!(node?.properties?.["data-uncited-knowledge-sources"] ?? node?.properties?.dataUncitedKnowledgeSources)) return <div {...props}>{children}</div>;
        const cited = new Set(Array.from(bindings.values(), binding => binding.source));
        return <div className="not-prose mt-3 flex flex-wrap items-center gap-2 border-t border-faint pt-2" data-testid="answer-sources">
          <span className="text-xs text-muted-foreground">参考来源</span>
          {sources.map((source, index) => source && !cited.has(source) && (
            <GroundedCitation key={index} binding={{ number: index + 1, source }}
              showExcerpt onSelectSource={onSelectSource} uncited>
              [{index + 1}] {source.document_name}{source.page_no ? ` · 第 ${source.page_no} 页` : ""}
            </GroundedCitation>
          ))}
          <CitationOriginalImages requests={sources.flatMap((source, index) => source && !illustrated.has(source)
            ? knowledgeVisualRequests(sourceOwner, [source], [index + 1]) : [])} />
        </div>;
      },
    }}
  />;
}

function GroundedCitation({ binding, children, onSelectSource, showExcerpt, uncited = false }: {
  binding: CitationBinding;
  children: React.ReactNode;
  onSelectSource?: (sourceRef: string) => void;
  showExcerpt: boolean;
  uncited?: boolean;
}) {
  const { number, source } = binding;
  const openFile = onSelectSource && source.source_ref ? () => onSelectSource(source.source_ref) : undefined;
  const showPopover = uncited || (showExcerpt && (Boolean(source.excerpt) || !openFile));
  const button = <button
    type="button"
    className="mx-0.5 inline-flex align-baseline font-medium text-primary underline decoration-primary/35 underline-offset-2 hover:decoration-primary focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    aria-label={`查看引用 ${number}：${source.document_name}`}
    data-testid={uncited ? "answer-source-chip" : "pi-inline-citation"}
    onClick={showPopover ? undefined : openFile}
  >{children}</button>;
  if (!showPopover) return button;
  return <Popover>
    <PopoverTrigger asChild>{button}</PopoverTrigger>
    <PopoverContent align="start" className="max-h-96 w-96 overflow-y-auto p-4"
      data-testid={uncited ? "answer-source-detail" : "inline-citation-excerpt"}>
      <p className="break-words text-sm font-medium">{source.document_name}{source.page_no ? ` · 第 ${source.page_no} 页` : ""}</p>
      {source.excerpt && <blockquote className="mt-2 whitespace-pre-wrap break-words border-l-2 border-border pl-3 text-sm leading-6">{
        source.excerpt.replace(/^\s*-[ \t]+(?=\S)(?![.．]?\p{Decimal_Number})/u, "")
      }</blockquote>}
      {openFile && <button type="button" className="mt-3 text-sm text-primary underline" onClick={openFile}>查看文件</button>}
    </PopoverContent>
  </Popover>;
}
