import React from "react";

export function ReportNotes({ notes = [], collapsible = false }: { notes?: string[]; collapsible?: boolean }) {
  const visible = notes.filter((text) => text.trim());
  if (!visible.length) return null;
  const content = <>
    <p className="text-sm text-muted-foreground">待药师审核，不计入问题数。</p>
    <ul className="space-y-2 text-sm">{visible.map((text, index) =>
      <li key={index} className="whitespace-pre-wrap break-words rounded-md border border-border p-3">{text}</li>)}
    </ul>
  </>;
  return collapsible ? <details className="space-y-3 border-t border-border pt-3">
    <summary className="cursor-pointer font-medium">说明（{visible.length} 条）</summary>
    {content}
  </details> : <section className="space-y-3" aria-label="说明">
    <h2 className="text-base font-semibold text-primary">说明</h2>
    {content}
  </section>;
}
