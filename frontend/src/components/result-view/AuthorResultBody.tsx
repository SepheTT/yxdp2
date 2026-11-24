import ReactMarkdown from "react-markdown";
import React, { type ReactNode } from "react";
import { markdownRemarkPlugins } from "@/lib/markdown-utils";
import type { ResultSource } from "@/lib/api";
import { sourceIdentity, sourceLabel } from "./SourcePanel";

const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (body: ReactNode) => string };

// Source ids are matched in Markdown text nodes, after emphasis and lists have
// been parsed. An id inside a link, code, or raw HTML never becomes a button.
const INLINE_REF = /(?<![A-Za-z0-9])([PBRFS]\d{1,3})(?![A-Za-z0-9])/g;
const WRAPPED_REF = /【出处[：:]\s*([PBRFS]\d{1,3}(?:\s*[、,，;；]\s*[PBRFS]\d{1,3})*)\s*】/g;
const WRITING_REF = /(?:【出处[：:]\s*[PBRFS]\d+(?:\s*[、,，;；]\s*[PBRFS]\d+)*\s*】)+/g;

type MarkdownNode = {
  type: string;
  value?: string;
  children?: MarkdownNode[];
  data?: Record<string, unknown>;
};

function sourcePlugin(refs: Record<string, ResultSource>, writing: boolean, fallbackSources: string[]) {
  const text = (value: string): MarkdownNode => ({ type: "text", value });
  const cited = new Set<string>();
  let inParagraph = new Set<string>();
  const source = (ids: string[]): MarkdownNode[] => {
    const remaining = ids.filter(id => {
      const identity = sourceIdentity(refs[id], id, refs);
      if (inParagraph.has(identity)) return false;
      inParagraph.add(identity);
      cited.add(identity);
      return true;
    });
    return remaining.length ? [{ type: "resultSource", data: {
      hName: "button", hProperties: { "data-source-ids": remaining.join(",") }, hChildren: [],
    } }] : [];
  };
  const inline = (value: string): MarkdownNode[] => {
    if (writing) return value ? [text(value)] : [];
    const parts: MarkdownNode[] = [];
    let end = 0;
    for (const match of value.matchAll(INLINE_REF)) {
      if (!Object.prototype.hasOwnProperty.call(refs, match[1])) continue;
      const at = match.index ?? 0;
      if (at > end) parts.push(text(value.slice(end, at)));
      parts.push(...source([match[1]]));
      end = at + match[0].length;
    }
    if (end < value.length) parts.push(text(value.slice(end)));
    return parts;
  };
  const replace = (value: string): MarkdownNode[] => {
    const parts: MarkdownNode[] = [];
    let end = 0;
    for (const match of value.matchAll(writing ? WRITING_REF : WRAPPED_REF)) {
      const at = match.index ?? 0;
      parts.push(...inline(value.slice(end, at)));
      const matched = (writing ? match[0] : match[1]).match(/[PBRFS]\d+/g) || [];
      const ids = writing ? [...new Set(matched)] : matched;
      const valid = ids.filter(id => Object.prototype.hasOwnProperty.call(refs, id));
      if (writing && valid.length) parts.push(...source(valid));
      if (!writing) for (const id of valid) parts.push(...source([id]));
      if (valid.length < ids.length) parts.push(text("（出处未核实）"));
      end = at + match[0].length;
    }
    parts.push(...inline(value.slice(end)));
    return parts;
  };
  return () => (tree: MarkdownNode) => {
    const walk = (node: MarkdownNode) => {
      if (["link", "linkReference", "code", "inlineCode", "html"].includes(node.type)) return;
      if (!node.children) return;
      const previous = inParagraph;
      if (["paragraph", "heading", "tableCell"].includes(node.type)) inParagraph = new Set<string>();
      node.children = node.children.flatMap(child => {
        if (child.type === "text" && typeof child.value === "string") return replace(child.value);
        walk(child);
        return [child];
      });
      inParagraph = previous;
    };
    walk(tree);
    if (!tree.children || !fallbackSources.length) return;
    const remaining = fallbackSources.filter(id => refs[id] && !cited.has(sourceIdentity(refs[id], id, refs)));
    const buttons = remaining.flatMap(id => source([id]));
    if (buttons.length) tree.children.push({ type: "paragraph", children: buttons });
  };
}

/** The page and Word export share Markdown, escaping, and source-id handling. */
function sourceKind(source: ResultSource) {
  return ["record", "record_fact", "mda_medcase"].includes(source.source_kind || "") ? "病历"
    : source.source_kind === "table_object" ? "原表" : "依据";
}

export function AuthorResultBody({ text, refs, fallbackSources = [], selected = null, onSelect, exportMode = false, writing = false, wordAnchor }: {
  text: string; refs: Record<string, ResultSource>; selected?: string | null;
  fallbackSources?: string[];
  onSelect?: (ids: string[]) => void; exportMode?: boolean; writing?: boolean;
  wordAnchor?: (ids: string[]) => string;
}) {
  return <ReactMarkdown remarkPlugins={[...markdownRemarkPlugins(), sourcePlugin(refs, writing, fallbackSources)]}
    components={{ button: ({ node }) => {
      const group = String(node?.properties?.["data-source-ids"] || node?.properties?.dataSourceIds || "");
      const ids = group.split(",");
      const id = ids[0];
      const source = refs[id];
      if (!source) return null;
      const kinds = new Set(ids.map(ref => sourceKind(refs[ref])));
      const kind = kinds.size === 1 ? sourceKind(source) : "出处";
      const label = ids.length > 1 ? `查看本句 ${ids.length} 处原文` : sourceLabel(source, id, refs);
      const entry = ids.length > 1 ? `${kind}·${ids.length}` : label;
      if (exportMode && wordAnchor) return <a href={wordAnchor(ids)}>（{entry}）</a>;
      if (exportMode) return <span>（{label}）</span>;
      return <button type="button" onClick={() => onSelect?.(ids)} aria-pressed={selected === group}
        data-writing-citation={writing ? ids.length : undefined}
        title={label} aria-label={label}
        className={`mx-0.5 whitespace-nowrap rounded px-1 text-sm underline-offset-2 ${selected === group ? "bg-primary text-primary-foreground" : "text-primary underline"}`}>
        {entry}</button>;
    } }}>{text}</ReactMarkdown>;
}

export function authorBodyWordHtml(text: string, refs: Record<string, ResultSource>, wordAnchor?: (ids: string[]) => string, fallbackSources?: string[]): string {
  return renderToStaticMarkup(<AuthorResultBody text={text} refs={refs} fallbackSources={fallbackSources} writing={!!wordAnchor} wordAnchor={wordAnchor} exportMode />);
}
