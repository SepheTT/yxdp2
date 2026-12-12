"use client";

import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";

const SUMMARY_LIMIT = 120;

/** The opening of a saved description; the whole text (often the full work instructions) stays one click away. */
export function DescriptionSummary({ text }: { text: string }) {
  const whole = text.trim();
  const first = whole.split(/\n\s*\n/)[0].trim();
  const stop = first.lastIndexOf("。", SUMMARY_LIMIT);
  const summary = first.length <= SUMMARY_LIMIT ? first
    : stop > 0 ? first.slice(0, stop + 1) : `${first.slice(0, SUMMARY_LIMIT)}…`;
  if (summary === whole) return <MarkdownRenderer content={whole} />;
  return <>
    <MarkdownRenderer content={summary} />
    <details className="text-sm">
      <summary className="cursor-pointer text-primary">查看完整要求</summary>
      <div className="mt-2"><MarkdownRenderer content={whole} /></div>
    </details>
  </>;
}

export function RunDescription({ description }: { description: string }) {
  return <div className="text-sm leading-7 text-muted-foreground"><DescriptionSummary text={description} /></div>;
}
