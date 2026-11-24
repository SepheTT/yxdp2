import type { Root } from "mdast";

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

/** Host evidence-floor markers can precede a Markdown heading in saved results. */
export function evidenceFloorMarkdown(text: string) {
  let fence: string | undefined;
  return text.split("\n").map(line => {
    const token = /^ {0,3}(?:【需人工】)?(`{3,}|~{3,})(.*)$/.exec(line);
    if (token) {
      if (!fence) fence = token[1];
      else if (token[1][0] === fence[0] && token[1].length >= fence.length && !token[2].trim()) fence = undefined;
      return line;
    }
    return fence ? line : line.replace(/^( {0,3})【需人工】(#{1,6}[ \t]+)(.+)$/, "$1$2$3 （待核）");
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
  return title.trim().replace(/^#{1,6}[ \t]+/, "");
}

