import type { Nodes, Parent, PhrasingContent, Root, RootContent, Text } from "mdast";
import type { VFile } from "vfile";

const pair = /(?<!\*)\*\*(?!\*)([^*\r\n]+)\*\*(?!\*)/g;
const chinesePunctuation = /^[，。！？；：、（）《》〈〉【】「」『』“”‘’…—]$/u;

function escaped(source: string, index: number): boolean {
  let start = index;
  while (start > 0 && source[start - 1] === "\\") start--;
  return (index - start) % 2 !== 0;
}

function recoverBold(node: Text, source: string): PhrasingContent[] | null {
  const { value, position } = node;
  if (!value.includes("**") || position?.start.offset === undefined || position.end.offset === undefined) return null;
  const raw = source.slice(position.start.offset, position.end.offset);
  // CommonMark decodes escapes and strips list indentation. Align the stars
  // by order, then require the entire pair to exist verbatim in the source.
  const rawStars = [...raw.matchAll(/\*/g)].map((match) => match.index!);
  const stars = [...value.matchAll(/\*/g)].map((match) => match.index!);
  if (rawStars.length !== stars.length) return null;
  const rawOffset = new Map(stars.map((index, i) => [index, rawStars[i]]));
  const parts: PhrasingContent[] = [];
  let cursor = 0;
  for (const match of value.matchAll(pair)) {
    const at = match.index!;
    const bold = match[1];
    if (bold !== bold.trim()) continue;
    const before = /[\p{L}\p{N}]$/u.test(value.slice(0, at));
    const after = /^[\p{L}\p{N}]/u.test(value.slice(at + match[0].length));
    if (!(before && chinesePunctuation.test(bold[0])) &&
        !(after && chinesePunctuation.test(bold[bold.length - 1]))) continue;
    const start = rawOffset.get(at)!;
    const end = rawOffset.get(at + match[0].length - 1)! + 1;
    if (raw.slice(start, end) !== match[0] || escaped(raw, start)) continue;
    if (cursor < at) parts.push({ type: "text", value: value.slice(cursor, at) });
    parts.push({ type: "strong", children: [{ type: "text", value: bold }] });
    cursor = at + match[0].length;
  }
  if (cursor === 0) return null;
  if (cursor < value.length) parts.push({ type: "text", value: value.slice(cursor) });
  return parts;
}

/** Recover plain-text bold pairs affected by punctuation flanking. */
export function remarkChineseMarkdownBold() {
  return (tree: Root, file: VFile) => {
    const source = String(file.value);
    const visit = (node: Nodes) => {
      if (!("children" in node)) return;
      const parent: Parent = node;
      parent.children = parent.children.flatMap((child): RootContent[] => {
        if (child.type === "text") return recoverBold(child, source) ?? [child];
        visit(child);
        return [child];
      });
    };
    visit(tree);
  };
}
