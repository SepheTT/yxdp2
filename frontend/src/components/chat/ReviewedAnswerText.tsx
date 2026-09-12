import React from "react";

// A small, non-generative view of the exact reviewed text. No HTML, links,
// images, tables, inferred headings, sentence splitting or item reordering.
// Unsupported syntax stays visible as text; copy/export use the publication.
function emphasis(text: string): React.ReactNode[] {
  return text.split(/(\*\*[^*\n]+\*\*)/g).map((part, index) =>
    /^\*\*[^*\n]+\*\*$/.test(part)
      ? <strong key={index} className="font-semibold">{part.slice(2, -2)}</strong>
      : part,
  );
}

function marker(line: string) {
  const heading = /^(#{2,3}) (\S.*)$/.exec(line);
  if (heading) return { kind: heading[1].length === 2 ? "heading" : "subheading", text: heading[2] } as const;
  const bullet = /^- (\S.*)$/.exec(line);
  if (bullet) return { kind: "bullet", text: bullet[1] } as const;
  const numbered = /^(\d{1,3})\. (\S.*)$/.exec(line);
  if (numbered) return { kind: "numbered", text: numbered[2], number: Number(numbered[1]) } as const;
  return null;
}

export function ReviewedAnswerText({ text }: { text: string }) {
  const lines = text.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let i = 0;
  while (i < lines.length) {
    if (!lines[i].trim()) { i++; continue; }
    const start = i;
    const current = marker(lines[i]);
    if (current?.kind === "heading" || current?.kind === "subheading") {
      const Tag = current.kind === "heading" ? "h3" : "h4";
      blocks.push(<Tag key={start} className={current.kind === "heading"
        ? "pt-2 text-[18px] font-semibold leading-7 first:pt-0"
        : "pt-1 text-[16px] font-semibold leading-7 first:pt-0"}>{emphasis(current.text)}</Tag>);
      i++;
    } else if (current?.kind === "bullet" || current?.kind === "numbered") {
      const items: React.ReactNode[] = [];
      const kind = current.kind;
      while (i < lines.length) {
        const item = marker(lines[i]);
        if (!item || item.kind !== kind) break;
        items.push(<li key={i} value={item.kind === "numbered" ? item.number : undefined}
          className="pl-1">{emphasis(item.text)}</li>);
        i++;
      }
      blocks.push(kind === "bullet"
        ? <ul key={start} className="list-disc space-y-1 pl-6 marker:text-muted-foreground">{items}</ul>
        : <ol key={start} className="list-decimal space-y-1 pl-6 marker:font-medium">{items}</ol>);
    } else {
      const paragraph: string[] = [lines[i++]];
      // Fenced examples are literal, including any formatting-looking lines.
      const literal = /^\s*```/.test(paragraph[0]);
      if (literal) {
        while (i < lines.length) {
          const line = lines[i++]; paragraph.push(line);
          if (/^\s*```/.test(line)) break;
        }
      } else {
        while (i < lines.length && lines[i].trim() && !marker(lines[i]) && !/^\s*```/.test(lines[i])) {
          paragraph.push(lines[i++]);
        }
      }
      blocks.push(<p key={start} className="whitespace-pre-wrap">{literal ? paragraph.join("\n") : emphasis(paragraph.join("\n"))}</p>);
    }
  }
  return <div className="min-w-0 space-y-3 break-words text-[15px] leading-7 text-foreground [overflow-wrap:anywhere]"
    data-testid="reviewed-answer-text">{blocks}</div>;
}
