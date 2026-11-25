import ReactMarkdown from "react-markdown";
import React, { type ReactNode } from "react";
import { markdownRemarkPlugins } from "@/lib/markdown-utils";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { evidenceFloorMarkdown, resultTableBreaks } from "@/lib/result-markdown";
import type { Components } from "react-markdown";
import type { ResultSource } from "@/lib/api";
import { sourceIdentity, sourceLabel } from "./SourcePanel";

const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (body: ReactNode) => string };

// Source ids are matched in Markdown text nodes, after emphasis and lists have
// been parsed. An id inside a link, code, or raw HTML never becomes a button.
const REF_ID = "[PBRFSE]\\d{1,6}";
const REF_LIST = `${REF_ID}(?:\\s*[、,，;；/／]\\s*${REF_ID})*`;
const REF_PREFIX = "(?:见(?:病历)?事实|依据|见(?:原文|出处)|病历原文)";
const INLINE_REF = new RegExp(`(?<![A-Za-z0-9])(${REF_ID})(?![A-Za-z0-9])`, "g");
const MARKED_REF = new RegExp(
  `【出处[：:]\\s*${REF_LIST}\\s*】|[（(]\\s*${REF_PREFIX}\\s*[：:/／]?\\s*(?<parenthesized>${REF_LIST})\\s*[）)]|(?<prefix>${REF_PREFIX}\\s*[：:]?\\s*)(?<bare>${REF_LIST})(?![A-Za-z0-9])`,
  "g",
);
const REF_TOKEN = new RegExp(REF_ID, "g");
const WRITING_REF = /(?:【出处[：:]\s*[PBRFS]\d+(?:\s*[、,，;；]\s*[PBRFS]\d+)*\s*】)+/g;

type MarkdownNode = {
  type: string;
  value?: string;
  children?: MarkdownNode[];
  data?: Record<string, unknown>;
};

function sourcePlugin(refs: Record<string, ResultSource>, writing: boolean, fallbackSources: string[], oneSourcePerBlock: boolean, cleanRecordWrappers: boolean) {
  const text = (value: string): MarkdownNode => ({ type: "text", value });
  const cited = new Set<string>();
  const linkedOriginals = new Set<string>();
  const bound = (id: string) => Object.prototype.hasOwnProperty.call(refs, id) && !!refs[id];
  let inParagraph = new Set<string>();
  let paragraphGroups = new Set<string>();
  let itemEntries: Set<string> | null = null;
  const source = (ids: string[], placement: "plain" | "prefixed" | "inSentence" = "plain"): MarkdownNode[] => {
    const unique = new Map<string, string>();
    for (const id of ids) {
      const identity = sourceIdentity(refs[id], id, refs);
      if (!unique.has(identity)) unique.set(identity, id);
    }
    // A named single reference belongs to its occurrence. A reference in
    // a sentence can also complete the grammar of the surrounding prose.
    const perOccurrence = placement === "inSentence" || placement === "prefixed" && unique.size === 1;
    if (!perOccurrence) {
      const entries = itemEntries ?? (placement === "prefixed" ? paragraphGroups : null);
      if (entries) {
        const entry = JSON.stringify([...unique.keys()].sort());
        if (entries.has(entry)) return [];
        entries.add(entry);
      } else {
        for (const identity of unique.keys()) {
          if (inParagraph.has(identity) || oneSourcePerBlock && cited.has(identity)) unique.delete(identity);
        }
      }
    }
    for (const [identity, id] of unique) {
      inParagraph.add(identity);
      cited.add(identity);
      for (const ref of refs[id].refs || []) {
        if (bound(ref)) linkedOriginals.add(sourceIdentity(refs[ref], ref, refs));
      }
    }
    const remaining = [...unique.values()];
    return remaining.length ? [{ type: "resultSource", data: {
      hName: "button", hProperties: { "data-source-ids": remaining.join(",") }, hChildren: [],
    } }] : [];
  };
  const inline = (value: string, inSentence = false): MarkdownNode[] => {
    if (writing) return value ? [text(value)] : [];
    const parts: MarkdownNode[] = [];
    let end = 0;
    for (const match of value.matchAll(INLINE_REF)) {
      if (!bound(match[1])) continue;
      const at = match.index ?? 0;
      const prefix = value.slice(end, at);
      const wrapper = refs[match[1]].source_kind === "record" || refs[match[1]].source_kind === "record_fact"
        ? /[（(](?:病历原文\s*[/／]?\s*)?$/.exec(prefix) : null;
      const suffix = wrapper && /^[\s/／]*[）)]/.exec(value.slice(at + match[0].length));
      const prose = suffix ? prefix.slice(0, -wrapper![0].length) : prefix;
      if (prose) parts.push(text(prose));
      parts.push(...source([match[1]], inSentence ? "inSentence" : "plain"));
      end = at + match[0].length + (suffix ? suffix[0].length : 0);
    }
    if (end < value.length) parts.push(text(value.slice(end)));
    return parts;
  };
  const replace = (value: string): MarkdownNode[] => {
    const parts: MarkdownNode[] = [];
    let end = 0;
    if (cleanRecordWrappers) {
      value = value.replace(/[（(]([RF]\d+(?:\s*[/／]\s*[RF]\d+)+)[）)]/g, (original, list: string) => {
        const ids = list.match(/[RF]\d+/g) || [];
        return ids.every(id => ["record", "record_fact"].includes(refs[id]?.source_kind || ""))
          ? `【出处：${ids.join("、")}】` : original;
      });
    }
    if (cleanRecordWrappers && fallbackSources.some(id => ["record", "record_fact"].includes(refs[id]?.source_kind || ""))) {
      value = value.replace(/[（(]病历原文\s*[/／]\s*[）)]/g, "");
    }
    const matches = value.matchAll(writing ? WRITING_REF : MARKED_REF);
    for (const match of matches) {
      const at = match.index;
      parts.push(...inline(value.slice(end, at)));
      end = at + match[0].length;
      const {prefix, bare, parenthesized} = match.groups ?? {};
      const ids = [...new Set((bare ?? match[0]).match(REF_TOKEN) || [])];
      const valid = ids.filter(bound);
      if (prefix) {
        if (!valid.length) parts.push(text(match[0]));
        else {
          parts.push(text(prefix));
          parts.push(...(valid.length === ids.length ? source(valid, "inSentence") : inline(bare, true)));
        }
        continue;
      }
      if (writing || parenthesized || oneSourcePerBlock && valid.length === ids.length
          && valid.every(id => ["record", "record_fact"].includes(refs[id]?.source_kind || ""))) {
        if (valid.length) parts.push(...source(valid, parenthesized ? "prefixed" : "plain"));
      } else for (const id of valid) parts.push(...source([id]));
      if (valid.length < ids.length) parts.push(text("（出处未核实）"));
    }
    parts.push(...inline(value.slice(end)));
    return parts;
  };
  return () => (tree: MarkdownNode) => {
    const walk = (node: MarkdownNode) => {
      if (["link", "linkReference", "code", "inlineCode", "html"].includes(node.type)) return;
      if (!node.children) return;
      const previous = inParagraph;
      const previousGroups = paragraphGroups;
      const previousItem = itemEntries;
      if (["paragraph", "heading", "tableCell"].includes(node.type)) {
        inParagraph = new Set<string>();
        paragraphGroups = new Set<string>();
      }
      if (oneSourcePerBlock && node.type === "listItem") itemEntries = new Set<string>();
      node.children = node.children.flatMap(child => {
        if (child.type === "text" && typeof child.value === "string") return replace(child.value);
        walk(child);
        return [child];
      });
      inParagraph = previous;
      paragraphGroups = previousGroups;
      itemEntries = previousItem;
    };
    walk(tree);
    if (!tree.children || !fallbackSources.length) return;
    const remaining = fallbackSources.filter(id => {
      if (!bound(id)) return false;
      const identity = sourceIdentity(refs[id], id, refs);
      return !cited.has(identity) && !linkedOriginals.has(identity);
    });
    const buttons = remaining.flatMap(id => source([id]));
    if (buttons.length) tree.children.push({ type: "paragraph", children: buttons });
  };
}

/** The page and Word export share Markdown, escaping, and source-id handling. */
function sourceKind(source: ResultSource) {
  return ["record", "record_fact", "mda_medcase"].includes(source.source_kind || "") ? "病历"
    : source.source_kind === "table_object" ? "原表" : "依据";
}

export function AuthorResultBody({ text, refs, fallbackSources = [], selected = null, onSelect, exportMode = false,
  writing = false, wordAnchor, floor = false, oneSourcePerBlock = false, cleanRecordWrappers = oneSourcePerBlock }: {
  text: string; refs: Record<string, ResultSource>; selected?: string | null;
  fallbackSources?: string[];
  onSelect?: (ids: string[]) => void; exportMode?: boolean; writing?: boolean;
  wordAnchor?: (ids: string[]) => string;
  floor?: boolean;
  oneSourcePerBlock?: boolean;
  cleanRecordWrappers?: boolean;
}) {
  const body = floor ? evidenceFloorMarkdown(text) : text;
  const plugins = [resultTableBreaks, sourcePlugin(refs, writing, fallbackSources, oneSourcePerBlock, cleanRecordWrappers)];
  const components: Components = { button: ({ node }) => {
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
      return <button type="button" data-author-citation onClick={() => onSelect?.(ids)} aria-pressed={selected === group}
        data-writing-citation={writing ? ids.length : undefined}
        title={label} aria-label={label}
        className={`mx-0.5 whitespace-nowrap rounded px-1 text-sm underline-offset-2 ${selected === group ? "bg-primary text-primary-foreground" : "text-primary underline"}`}>
        {entry}</button>;
    } };
  return exportMode
    ? <ReactMarkdown remarkPlugins={[...markdownRemarkPlugins(), ...plugins]} components={components}>{body}</ReactMarkdown>
    : <MarkdownRenderer content={body} remarkPlugins={plugins} components={components}
        className="prose prose-sm max-w-none break-words dark:prose-invert [&_p]:whitespace-pre-wrap" />;
}

export function authorBodyWordHtml(text: string, refs: Record<string, ResultSource>, wordAnchor?: (ids: string[]) => string, fallbackSources?: string[], floor = false): string {
  return renderToStaticMarkup(<AuthorResultBody text={text} floor={floor} refs={refs} fallbackSources={fallbackSources} writing={!!wordAnchor} wordAnchor={wordAnchor} exportMode />);
}
