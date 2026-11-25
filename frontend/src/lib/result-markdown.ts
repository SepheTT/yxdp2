import type { Root } from "mdast";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { markdownRemarkPlugins } from "./markdown-utils";

type Node = { type: string; value?: string; children?: Node[] };

/** Interpret only the line break token used by saved result tables. */
export function resultTableBreaks() {
  return (root: Root) => {
    const walk = (node: Node, inCell = false) => {
      const cell = inCell || node.type === "tableCell";
      if (cell && node.type === "html" && /^<br\s*\/?>$/i.test(node.value ?? "")) {
        node.type = "break";
        delete node.value;
      }
      node.children?.forEach(child => walk(child, cell));
    };
    walk(root);
  };
}

/** Move host review markers inside the syntax they annotate. */
export function evidenceFloorMarkdown(text: string) {
  let fence: string | undefined;
  return text.split(/\r?\n/).map(line => {
    const token = /^ {0,3}(?:【需人工】)?(`{3,}|~{3,})(.*)$/.exec(line);
    if (token) {
      if (!fence) fence = token[1];
      else if (token[1][0] === fence[0] && token[1].length >= fence.length && !token[2].trim()) fence = undefined;
      return line;
    }
    return fence ? line : line.replace(
      /^([ \t]*)【需人工】[ \t]*(#{1,6}[ \t]+|(?:[*+-]|\d{1,9}[.)])[ \t]+)(.+)$/,
      "$1$2$3 （待核）",
    );
  }).join("\n");
}

export function resultTextList(value: string | string[]): string[] | null {
  if (Array.isArray(value)) return value;
  if (!value.trimStart().startsWith("[")) return null;
  try {
    const parsed: unknown = JSON.parse(value);
    return Array.isArray(parsed) && parsed.every(item => typeof item === "string") ? parsed : null;
  } catch {
    return null;
  }
}

export function cleanSourceTitle(title: string) {
  return title.trim().replace(/^(?:#{1,6}|[-*+])[ \t]+/, "");
}

export function readerCitationNotice(text: string) {
  return text.replace(/部分引用未通过本次交付原文核对/g, "部分引用没能对照原文核实");
}

const resultParser = unified().use(remarkParse).use(markdownRemarkPlugins());
const pipeRow = /^\s*\|.+\|\s*$/;
const rowKey = (text: string) => text.trim().replace(/^【需人工】\s*/, "").replace(/\s+/g, " ");

/** Index exact table rows and list items that are already visible in the result. */
export function resultEvidencePositions(body: string) {
  const lines = body.split(/\r?\n/);
  const rows = new Map<string, number>();
  const items = new Map<string, number>();
  function add(node: import("mdast").Nodes, positions: Map<string, number>, ordinal: number) {
    if (!node.position || node.position.start.line !== node.position.end.line) return;
    const key = rowKey(lines[node.position.start.line - 1]);
    if (!positions.has(key)) positions.set(key, ordinal);
  }
  function walk(node: import("mdast").Nodes) {
    if (node.type === "table") {
      node.children.slice(1).forEach((row, index) => add(row, rows, index + 1));
    }
    if (node.type === "list") {
      node.children.forEach((item, index) => add(item, items, (node.start ?? 1) + index));
    }
    if ("children" in node) node.children.forEach(walk);
  }
  walk(resultParser.parse(body) as Root);
  return (excerpt: string) => {
    if (excerpt.trim().includes("\n")) return undefined;
    const key = rowKey(excerpt);
    const row = pipeRow.test(key) ? rows.get(key) : undefined;
    if (row !== undefined) return {group: '表格', label: `第 ${row} 行的出处`};
    const item = items.get(key);
    return item === undefined ? undefined : {group:'要点', label:`第 ${item} 项的出处`};
  };
}

/** A standalone original row has cells but no saved column headers. */
export function resultExcerptMarkdown(text: string) {
  const lines = text.trim().split(/\r?\n/);
  if (!lines.length || !lines.every(line => pipeRow.test(line))) return { content: text, rowFragment: false };
  const alreadyTable = (resultParser.parse(text) as Root).children.some(node => node.type === "table");
  if (alreadyTable) return { content: text, rowFragment: false };
  const columns = [...lines[0].trim().slice(1, -1).matchAll(/(?<!\\)\|/g)].length + 1;
  const separator = "|" + " --- |".repeat(columns);
  return { content: [lines[0], separator, ...lines.slice(1)].join("\n"), rowFragment: true };
}

