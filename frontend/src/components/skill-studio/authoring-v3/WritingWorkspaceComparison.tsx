"use client";

import { useEffect, useState } from "react";
import { AuthorResultBody } from "@/components/result-view/AuthorResultBody";
import { SourceGroupPanel } from "@/components/result-view/SourcePanel";
import { getSavedVersionPreview, type AuthorResultView, type AuthoringWorkspace, type WorkspaceResultUnit } from "@/lib/api";

type Side = { runId: string; result: AuthorResultView; units: Map<string, WorkspaceResultUnit> };

function Paragraph({ unit, side }: { unit: WorkspaceResultUnit; side: Side }) {
  const [sources, setSources] = useState<string[]>([]);
  const row = side.result.table_rows?.find(item => item.id === unit.unit_id);
  const ids = side.result.table_rows ? row?.sources ?? [] : unit.source_ids;
  const refs = Object.fromEntries(ids.flatMap(id => side.result.refs[id] ? [[id, side.result.refs[id]]] : []));
  const parts = unit.reader_parts as {text: string; reason?: string}[] | undefined;
  const text = side.result.table_rows ? row?.state === "done" ? Object.values(row.values).join("\n") : "待人工核对"
    : parts?.length ? parts.map(part => part.text + (part.reason ? `（待核：${part.reason}）` : "")).join("") : unit.text;
  return <div className="min-w-0 space-y-2 break-words">
    <AuthorResultBody text={text} refs={refs} fallbackSources={Object.keys(refs)}
      selected={sources.join(",")} onSelect={ids => setSources(ids.join(",") === sources.join(",") ? [] : ids)} writing />
    {row?.coverage_note && <p className="text-muted-foreground">{row.coverage_note}</p>}
    {sources.length > 0 && <SourceGroupPanel key={sources.join(",")} ids={sources} refs={side.result.refs} runId={side.runId} />}
  </div>;
}

export function WritingWorkspaceComparison({ comparison, views }: {
  comparison: NonNullable<AuthoringWorkspace["comparison"]>; views: AuthoringWorkspace["views"];
}) {
  const [open, setOpen] = useState(false);
  const [results, setResults] = useState<AuthorResultView[]>();
  const [error, setError] = useState(false);
  const { before_run_id: before, after_run_id: after } = comparison;

  useEffect(() => {
    if (!open) return;
    const stop = new AbortController();
    setResults(undefined);
    setError(false);
    void Promise.all([before, after].map(async runId => {
      const report = await getSavedVersionPreview(runId, stop.signal);
      if (report.run_id !== runId || !report.result_view) throw new Error("result unavailable");
      return report.result_view;
    })).then(value => { if (!stop.signal.aborted) setResults(value); })
      .catch(() => { if (!stop.signal.aborted) setError(true); });
    return () => stop.abort();
  }, [open, before, after]);

  const sides: Side[] = results?.map((result, index) => {
    const runId = index === 0 ? before : after;
    return { runId, result, units: new Map(views[runId]?.units.map(unit => [unit.unit_id, unit])) };
  }) || [];

  return <details className="space-y-4 rounded-md border p-4" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">逐段对照改前和改后</summary>
    {open && (error ? <p role="alert">目前无法同时读取两份结果。</p> : !sides.length ? <p role="status">正在读取两份结果…</p> : <>
      <div className="grid grid-cols-2 gap-4 font-semibold"><p>改前</p><p>改后</p></div>
      {comparison.groups.map(group => {
        const title = sides.slice().reverse().flatMap(({ result }) => [...result.sections, ...(result.supplementary_sections || [])])
          .find(section => section.key === group.key)?.title;
        return <section key={group.key} className="space-y-2">
          {title && <h3 className="font-semibold">{title}</h3>}
          {group.rows.map((row, index) => <div key={index}
            className={`grid grid-cols-2 gap-4 rounded border p-3 text-sm ${row.changed ? "bg-accent" : ""}`}>
            {[row.before, row.after].map((ids, sideIndex) => {
              const side = sides[sideIndex];
              return <div key={side.runId} className="min-w-0 space-y-2">
                {ids.length ? ids.map(id => {
                  const unit = side.units.get(id);
                  return unit && <Paragraph key={id} unit={unit} side={side} />;
                }) : <p className="text-muted-foreground">此处没有段落</p>}
              </div>;
            })}
          </div>)}
        </section>;
      })}
    </>)}
  </details>;
}
