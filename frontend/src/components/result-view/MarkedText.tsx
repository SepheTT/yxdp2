import { Fragment } from "react";

const MARKER = /\[\[source:([^\]\s]+)\]\]/g;

/** Saved text with the runtime's source markers shown as small 出处 tags instead of raw markup. */
export function MarkedText({ text }: { text: string | null | undefined }) {
  const value = String(text ?? "");
  const parts: Array<string | { ref: string }> = [];
  let last = 0;
  for (const match of value.matchAll(MARKER)) {
    parts.push(value.slice(last, match.index), { ref: match[1] });
    last = (match.index ?? 0) + match[0].length;
  }
  parts.push(value.slice(last));
  return <>{parts.map((part, index) => typeof part === "string"
    ? <Fragment key={index}>{part}</Fragment>
    : <sup key={index} title={`出处编号 ${part.ref}，原文见下方“查看出处”`}
        className="mx-0.5 rounded bg-secondary px-1 text-[11px] text-primary">出处</sup>)}</>;
}
