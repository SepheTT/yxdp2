"use client";

// A single draft started from an old batch plan keeps the plan's summary words
// as a hint; the batch plan editor itself retired with the old flow pages.
export function BatchSummaryHint({ text }: {text: string}) {
  return text.trim() ? <div className="space-y-1 rounded-md bg-secondary p-3 text-sm">
    <p>这几句看起来是整批汇总要求。如果不需要每份都做，可在每份稿里删掉。</p>
    <p className="whitespace-pre-wrap break-words">{text}</p>
  </div> : null;
}
