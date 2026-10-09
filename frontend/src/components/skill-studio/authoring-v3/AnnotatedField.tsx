"use client";

import { useState } from "react";
import { Textarea } from "@/components/ui/textarea";
import type { AuthoringAnnotation } from "@/lib/api";
import type { FieldKey } from "./form-content";

// Validate the server's UTF-16 range against the current raw text, never indexOf
// the first occurrence of an ambiguous quote. Split overlaps without losing IDs.
export function annotationRange(text: string, item: AuthoringAnnotation) {
  const { start_utf16: start, end_utf16: end, status } = item.anchor;
  if (status !== "unique" || start === null || end === null || !Number.isInteger(start) || !Number.isInteger(end)
      || start < 0 || end <= start || end > text.length || !item.quote || text.slice(start, end) !== item.quote) return null;
  return { start, end };
}
export function highlightedParts(text: string, annotations: AuthoringAnnotation[]) {
  const ranges = annotations.flatMap(item => { const range = annotationRange(text, item); return range ? [{ ...range, id: item.id }] : []; });
  const boundaries = [...new Set([0, text.length, ...ranges.flatMap(range => [range.start, range.end])])].sort((a, b) => a - b);
  return boundaries.slice(0, -1).map((start, index) => ({ start, end: boundaries[index + 1],
    text: text.slice(start, boundaries[index + 1]), ids: ranges.filter(range => range.start <= start && range.end >= boundaries[index + 1]).map(range => range.id) }));
}

export function AnnotatedField({ field, title, required, value, disabled, onChange, annotations, stale, selected, onSelect }: {
  field: FieldKey; title: string; required: boolean; value: string; disabled: boolean; onChange: (value: string) => void;
  annotations: AuthoringAnnotation[]; stale: boolean; selected: string | null; onSelect: (ids: string[]) => void;
}) {
  const [composing, setComposing] = useState(false);
  const visible = stale || composing ? [] : annotations;
  const parts = highlightedParts(value, visible);
  return <div className="min-w-0 space-y-3">
    <Textarea id={`form-${field}`} aria-label={title} aria-required={required} readOnly={disabled} value={value}
      onChange={event => { if (!disabled) onChange(event.target.value); }}
      onCompositionStart={() => setComposing(true)} onCompositionEnd={() => setComposing(false)}
      className="min-h-28 min-w-0 resize-y" />
    {parts.some(part => part.ids.length) && <div className="min-w-0 space-y-2">
      <p className="text-xs text-muted-foreground">原文批注 · 点击高亮查看意见，修改请在上方填写。</p>
      <div aria-label={`${title}原文批注`} className="max-h-48 min-w-0 overflow-y-auto whitespace-pre-wrap break-words rounded-md border p-3 text-sm leading-6 [overflow-wrap:anywhere]">
        {parts.map(part => part.ids.length ? <mark key={part.start} data-annotation-ids={part.ids.join(" ")}
          className={`rounded-sm ${selected && part.ids.includes(selected) ? "bg-primary/20 ring-1 ring-primary" : "bg-amber-100 dark:bg-amber-900/40"}`}>
          <button type="button" className="inline whitespace-pre-wrap text-left [overflow-wrap:anywhere]" aria-label={`查看批注：${part.text}`}
            onClick={() => onSelect(part.ids)}>{part.text}</button>
        </mark> : <span key={part.start}>{part.text}</span>)}
      </div>
    </div>}
  </div>;
}
