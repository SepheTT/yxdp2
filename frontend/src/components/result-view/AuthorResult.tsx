"use client";

import { useRef, useState } from "react";
import { resultAttention, attentionGroups } from "./resultAttention";
import { ApiRequestError, editResultView, type AuthorResultView, type ResultEditMark, type ResultSource } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { downloadBlob, wrapWordHtml } from "@/lib/artifact-export";
import { SourceGroupPanel, SourcePanel, sourceIdentity, sourceLabel } from "./SourcePanel";
import { AuthorResultBody, authorBodyWordHtml } from "./AuthorResultBody";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import type { PacketResultSummary } from "@/components/skill-run/packet-result-model";
import { isPlatformResultState } from "@/lib/run-result-status";
export { SourcePanel } from "./SourcePanel";

const PENDING = "待人工判断";

function when(at: string) {
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? at : date.toLocaleString("zh-CN", { hour12: false });
}

function SourceChips({ ids, refs, selected, onSelect }: { ids: string[]; refs: Record<string, ResultSource>; selected: string | null; onSelect: (id: string) => void }) {
  if (!ids.length) return null;
  return <span className="ml-1 inline-flex min-w-0 max-w-full flex-wrap gap-1 align-baseline">
    {ids.map(id => <button key={id} type="button" onClick={() => onSelect(id)} aria-pressed={selected === id}
      title={sourceLabel(refs[id], id, refs)} aria-label={sourceLabel(refs[id], id, refs)}
      className={`inline-flex h-7 min-w-7 items-center justify-center rounded-full border px-2 text-sm font-medium ${selected === id ? "border-primary bg-primary text-primary-foreground" : "border-faint bg-secondary text-primary hover:border-primary"}`}>
      {sourceLabel(refs[id], id, refs)}</button>)}
  </span>;
}

const INLINE_REF = /(?<![A-Za-z0-9])([PBRFS]\d{1,3})(?![A-Za-z0-9])/g;

/** A marker made only of source ids, e.g. “【出处：B1】” or “【出处：B1、R2】”; prose inside the brackets is left alone. */
const WRAPPED_REF = /【出处[：:]\s*([PBRFS]\d{1,3}(?:\s*[、,，;；]\s*[PBRFS]\d{1,3})*)\s*】/g;

/** Model prose may name a source by its id (“F1”, “B1”); only ids this result really cites become clickable. */
function RefText({ text, ids, refs, selected, onSelect }: { text: string; ids: string[]; refs: Record<string, ResultSource>; selected: string | null; onSelect: (id: string) => void }) {
  const parts: React.ReactNode[] = [];
  const seen = new Set<string>();
  const chip = (id: string, at: number) => {
    const key = sourceIdentity(refs[id], id, refs);
    if (seen.has(key)) return null;
    seen.add(key);
    const label = sourceLabel(refs[id], id, refs);
    return <button key={`${id}-${at}`} type="button" onClick={() => onSelect(id)} aria-pressed={selected === id}
      title={label} aria-label={label}
      className={`mx-0.5 rounded px-1 text-sm underline-offset-2 ${selected === id ? "bg-primary text-primary-foreground" : "text-primary underline"}`}>
      {label}</button>;
  };
  const inline = (segment: string, offset: number) => {
    let last = 0;
    for (const match of segment.matchAll(INLINE_REF)) {
      const id = match[1], at = match.index ?? 0;
      if (!refs[id]) continue;
      parts.push(segment.slice(last, at), chip(id, offset + at));
      last = at + id.length;
    }
    parts.push(segment.slice(last));
  };
  let last = 0;
  for (const match of text.matchAll(WRAPPED_REF)) {
    const at = match.index ?? 0, ids = [...match[1].matchAll(INLINE_REF)].map(m => m[1]);
    inline(text.slice(last, at), last);
    // The bracket is markup around ids: keep the clickable source, never show an id that was not cited.
    ids.filter(id => refs[id]).forEach((id, n) => parts.push(chip(id, at + n)));
    if (ids.some(id => !refs[id])) parts.push("（出处未核实）");
    last = at + match[0].length;
  }
  inline(text.slice(last), last);
  return <>{parts}{ids.filter(id => refs[id]).map((id, index) => chip(id, text.length + index))}</>;
}

function EditNote({ mark }: { mark?: ResultEditMark | null }) {
  if (!mark) return null;
  const original = Array.isArray(mark.original) ? mark.original.join("、") : String(mark.original ?? "");
  return <p className="text-xs text-muted-foreground">
    已修改 · {when(mark.at)}{mark.reason ? ` · 理由：${mark.reason}` : ""} · 原文：{original || "（空）"} · 改过的文字平台不再核对出处，导出用改后的
  </p>;
}

type Editing = { path: string; value: string | string[]; reason: string } | null;

const escapeHtml = (text: string) => text.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

function writingSummary(view: AuthorResultView): string {
  const integer = (n: unknown): n is number => typeof n === "number" && Number.isSafeInteger(n) && n >= 0;
  const raw = view.kind === "sections" ? (view.result_completion as unknown as { record_writing?: unknown })?.record_writing : null;
  if (!raw || typeof raw !== "object") return "";
  const w = raw as { subheading_count?: unknown; segments?: unknown };
  if (!integer(w.subheading_count) || !w.segments || typeof w.segments !== "object" || Array.isArray(w.segments)) return "";
  const s = w.segments as Record<string, unknown>;
  const counts = ["source_checked", "verified", "flagged", "unreviewed", "blocked"].map(k => s[k]);
  if (!counts.slice(2).every(integer) || !counts.slice(0, 2).some(integer) || !counts.filter(n => n !== undefined).every(integer)) return "";
  const total = counts.reduce<number>((sum, n) => sum + (integer(n) ? n : 0), 0);
  const manual = counts.slice(2).reduce<number>((sum, n) => sum + (n as number), 0);
  return `正文 ${total} 句，其中 ${manual} 句待核；小标题 ${w.subheading_count} 处`;
}

/** The Word body uses the same citations as the page, with writing excerpts in a linked appendix. */
export function sectionsWordHtml(view: AuthorResultView): string {
  const parts: string[] = [];
  if (view.decision) {
    const d = view.decision;
    const c = view.conclusion;
    parts.push(`<h1>${escapeHtml(c?.edit ? c.value || PENDING : d.conclusion.id === 'manual' ? PENDING : d.conclusion.label)}</h1>`);
    if (c?.edit) parts.push(`<p>人工改判；系统原结论：${escapeHtml(d.conclusion.label)}；${escapeHtml(c.edit.reason || '')}</p>`);
    parts.push(`<p>${escapeHtml((d.conclusion.reasons || []).join('；'))}</p><table><tr><th>评分项</th><th>得分</th></tr>`);
    for (const n of d.rules.calculations) {
      const field = view.fields.find(f => f.key === n.id || f.label === n.label);
      parts.push(`<tr><td>${escapeHtml(n.label)}</td><td>${escapeHtml(String(field?.edit ? field.value : d.calculations[n.id] ?? PENDING))}</td></tr>`);
    }
    parts.push('</table><h2>补充评价说明（不参与评分）</h2>');
    for (const section of view.supplementary_sections || []) parts.push(`<h3>${escapeHtml(section.title)}</h3><p>${escapeHtml(section.text).replace(/\n/g, '<br>')}</p>`);
    if (!view.supplementary_sections?.length) parts.push(`<p>${escapeHtml(d.supplementary_output || '')}</p>`);
    parts.push('<h2>出处</h2>');
    for (const group of Object.values(d.source_catalog)) for (const source of group) parts.push(`<p>${escapeHtml(source.document_name || '原文')}${source.page_no ? ` 第${escapeHtml(String(source.page_no))}页` : ''}：${escapeHtml(source.quote || source.excerpt || '')}</p>`);
    return parts.join('\n');
  }
  const attention = resultAttention(view);
  const summary = writingSummary(view);
  const writing = !!view.writing_metrics;
  const groups = new Map<string, {anchor: string; ids: string[]}>();
  const wordAnchor = (ids: string[]) => {
    const key = ids.join(",");
    const anchor = groups.get(key)?.anchor || `writing-source-${groups.size + 1}`;
    groups.set(key, { anchor, ids });
    return "#" + anchor;
  };
  if (summary) parts.push(`<p>${escapeHtml(summary)}</p>`);
  if (writing && view.result_completion?.scope_note) parts.push(`<p>${escapeHtml(view.result_completion.scope_note)}</p>`);

  if (view.conclusion) parts.push(`<p><b>${escapeHtml(view.conclusion.label)}：</b>${escapeHtml(view.conclusion.display)}</p>`);
  if (view.conclusion?.edit && view.conclusion.value !== view.conclusion.display) {
    parts.push(`<p>人工修改结论：${escapeHtml(view.conclusion.value || '')}（检查覆盖情况另列）</p>`);
  }
  for (const section of view.sections) {
    if (!section.text.trim()) continue;
    parts.push(`<h2>${escapeHtml(section.title)}${section.unverified ? " · 待人工判断" : ""}</h2>`,
      authorBodyWordHtml(section.text, view.refs, writing ? wordAnchor : undefined, writing ? section.sources : undefined));
    if (writing) continue;
    const cited = section.sources.map(id => view.refs[id]).filter(Boolean).map(source => {
      // A record fact is a restatement; the record's own words come through its linked excerpts, as in the source panel.
      if (source.source_kind === "record_fact") {
        const original = (source.refs || []).map(ref => view.refs[ref]?.quote).filter(Boolean);
        return `病历事实：${source.quote || ""}${original.length ? `（病历原文：${original.join(" / ")}）` : ""}`;
      }
      return `${sourceLabel(source, "")}${source.quote ? `：${source.quote}` : ""}`;
    });
    if (cited.length) parts.push(`<p style="font-size:12px;color:#555">出处：${cited.map(escapeHtml).join("；")}</p>`);
  }

  if (attention.length) parts.push(`<h2>需人工核实</h2>${attentionGroups(attention, !!view.writing_metrics).map(g => `<h3>${escapeHtml(g.title)}</h3><ul>${g.items.map(item => `<li>${escapeHtml(item.text)}</li>`).join("")}</ul>`).join("")}`);
  if (view.supplementary_notes?.length) {
    parts.push("<h2>补充说明</h2>", `<ul>${view.supplementary_notes.map(note => `<li>${escapeHtml(note).replace(/\n/g, '<br>')}</li>`).join("")}</ul>`);
  }
  if (groups.size) {
    parts.push("<h2>出处</h2>");
    for (const [index, {anchor, ids}] of [...groups.values()].entries()) {
      parts.push(`<h3 id="${anchor}"><a name="${anchor}"></a>出处组 ${index + 1}（${ids.length} 处原文）</h3><ol>`);
      for (const id of ids) {
        const source = view.refs[id];
        const original = (source.refs || []).map(ref => view.refs[ref]?.quote).filter(Boolean);
        parts.push(`<li>${escapeHtml(sourceLabel(source, id, view.refs))}：${escapeHtml([source.quote || source.excerpt, ...original].filter(Boolean).join(" / "))}</li>`);
      }
      parts.push("</ol>");
    }
  }
  return parts.join("\n");
}

export function AuthorResult({ runId, view, onChange, showExport = true, warnings = [], technicalAccess, packetSummary, attentionId, headerStatus }: {
  warnings?: unknown[]; runId: string; view: AuthorResultView; onChange?: (view: AuthorResultView) => void; showExport?: boolean;
  technicalAccess?: boolean; packetSummary?: PacketResultSummary; attentionId?: string;
  headerStatus?: string;
}) {
  const [citation, setCitation] = useState<{runId: string; ids: string[]} | null>(null);
  const group = citation?.runId === runId ? citation.ids.filter(id => view.refs[id]) : [];
  const selected = group[0] || null;
  const setGroup = (ids: string[]) => setCitation({runId, ids});
  const setSelected = (id: string) => setGroup([id]);
  const [editing, setEditing] = useState<Editing>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const firstUnverified = useRef<HTMLElement>(null);
  const edited = !!(view.conclusion?.edit || view.fields.some(f => f.edit) || view.sections.some(s => s.edit));

  async function save() {
    if (!editing || busy) return;
    setBusy(true); setError("");
    try {
      const next = await editResultView(runId, { path: editing.path, value: editing.value, reason: editing.reason.trim() || null,
        expected_revision: view.revision, request_id: crypto.randomUUID() });
      setEditing(null);
      onChange?.(next);
    } catch (err) {
      setError(err instanceof ApiRequestError && err.status === 409 ? "结果刚被改过，请刷新后再改。" : "没能保存修改，请稍后重试。");
    } finally { setBusy(false); }
  }

  function editor(path: string, options?: string[], multi?: boolean) {
    if (!editing || editing.path !== path) return null;
    return <div className="space-y-2 rounded-md border border-faint p-3">
      {options ? <div className="flex flex-wrap gap-2" role="group" aria-label="选择">
        {options.map(option => {
          const picked = Array.isArray(editing.value) ? editing.value.includes(option) : editing.value === option;
          return <Button key={option} type="button" size="sm" variant={picked ? "default" : "outline"} onClick={() => setEditing({
            ...editing, value: multi ? (picked ? (editing.value as string[]).filter(v => v !== option) : [...(editing.value as string[]), option]) : option })}>{option}</Button>;
        })}
      </div> : <Textarea aria-label="修改内容" value={String(editing.value)} onChange={e => setEditing({ ...editing, value: e.target.value })} rows={4} />}
      {path === "conclusion" ? <Textarea aria-label="修改理由" placeholder="为什么改（可不填）" rows={2} value={editing.reason}
        onChange={e => setEditing({ ...editing, reason: e.target.value })} /> : null}
      <div className="flex gap-2"><Button size="sm" disabled={busy} onClick={() => void save()}>保存</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => setEditing(null)}>取消</Button></div>
    </div>;
  }

  const attention = resultAttention(view, warnings);
  const summary = writingSummary(view);
  const writing = !!view.writing_metrics;
  const visibleSections = view.sections.filter(section => section.text.trim() || editing?.path === `sections.${section.key}`);
  const sectionNotes = (title: string) => attention.filter(item =>
    item.text.startsWith(`${title}：`) && (item.sources.includes("unverified") || item.sources.includes("manual")));
  const affectedSection = view.kind === "sections" ? visibleSections.find(section =>
    section.unverified || sectionNotes(section.title).length || writing && section.text.includes("（待核：")) : undefined;
  const referenceField = attentionId ? view.fields.find(field => field.unverified) : undefined;
  const referenceSection = attentionId && !referenceField ? visibleSections.find(section => section.unverified) : undefined;
  const hasReferenceTarget = Boolean(referenceField || referenceSection);
  const localNotes = new Set(visibleSections.flatMap(section => sectionNotes(section.title)));
  const runtime = view.result_completion?.runtime_limits;
  const shownStates = [writing ? view.result_completion?.scope_note : null, view.conclusion?.display, view.state_label,
    packetSummary?.heading, packetSummary?.scopeReview];
  const publicReminders = [...new Set([
    ...attention.filter(item => !localNotes.has(item)).map(item => item.text),
    ...(!attention.some(item => item.sources.includes("runtime_limits")) && runtime?.message ? [runtime.message] : []),
    ...(runtime?.info_messages || []),
  ])].filter(text => !shownStates.includes(text));
  const stateBadge = headerStatus || view.state === "done" ? null
    : <Badge variant={view.state === "not_checked" ? "danger" : "warning"}>{view.state_label || PENDING}</Badge>;
  const packetHeading = packetSummary && [
    !(headerStatus && isPlatformResultState(packetSummary.heading)) && packetSummary.heading,
    packetSummary.authorReferenceReview,
  ]
    .filter(Boolean).join("，");
  const packetReason = packetSummary?.referenceReason;
  if (packetReason && !publicReminders.includes(packetReason)) publicReminders.push(packetReason);
  const showAuthorConclusion = !!view.conclusion
    && (!headerStatus || view.state === "done" && !isPlatformResultState(view.conclusion.display))
    && (!packetHeading || view.state === "done" && !isPlatformResultState(view.conclusion.display));
  const arrangedConclusion = !view.result_completion && view.state !== "done" ? view.conclusion?.value : null;
  return <div className="flex flex-wrap items-start gap-4" data-testid="author-result">
    <div className={`min-w-0 space-y-5 ${writing ? "flex-[3_1_460px]" : "flex-[3_1_560px]"}`}>
      {packetHeading && <div className="space-y-1"><h2 className="text-lg font-semibold">{packetHeading}</h2>
        {!headerStatus && packetSummary?.detailNote && <p className="text-sm text-muted-foreground">{packetSummary.detailNote}</p>}
        {packetSummary?.referenceReview && <p className="text-sm text-warning-fg">{packetSummary.referenceReview}</p>}
        {packetSummary?.scopeReview && <p className="text-sm text-muted-foreground">{packetSummary.scopeReview}</p>}
      </div>}
      {view.conclusion && (showAuthorConclusion || view.editable || view.conclusion.edit || arrangedConclusion) ? <div className="group space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          {showAuthorConclusion && <><span className="text-sm text-muted-foreground">{view.conclusion.label}</span>
            <span className="rounded-full bg-secondary px-4 py-1 text-lg font-semibold">{view.conclusion.display}</span></>}
          {/* The platform state is what counts; the arranged conclusion stays visible beside it for whoever decides. */}
          {view.conclusion.edit && (!showAuthorConclusion || view.conclusion.value !== view.conclusion.display) ? <span className="text-sm text-muted-foreground">人工修改结论：{view.conclusion.value}（检查覆盖情况另列）</span>
            : arrangedConclusion ? <span className="text-sm text-muted-foreground">整理时给的：{arrangedConclusion}</span> : null}
          {view.editable && editing?.path !== "conclusion" ? <Button size="sm" variant="outline" className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
            setEditing({ path: "conclusion", value: view.state === "done" ? view.conclusion!.value || PENDING : PENDING, reason: "" })}>改结论</Button> : null}
        </div>
        {editor("conclusion", [...view.conclusion.options, PENDING])}
      </div> : !packetHeading && stateBadge}
      {(publicReminders.length > 0 || affectedSection || attentionId && !hasReferenceTarget) && <section id={hasReferenceTarget ? undefined : attentionId}
        tabIndex={attentionId && !hasReferenceTarget ? -1 : undefined}
        aria-label="需人工核实" className="space-y-1 rounded-lg border border-warning-border bg-warning-bg px-4 py-3 text-sm leading-7">
        {affectedSection && <p className="flex flex-wrap items-center gap-3"><strong>有内容待人工判断</strong>
          <button type="button" className="text-primary underline" onClick={() => {
            firstUnverified.current?.scrollIntoView?.({block: "start"});
            firstUnverified.current?.focus();
          }}>查看需核对处</button></p>}
        {publicReminders.map(text => <p key={text}>{text}</p>)}
        {attentionId && !hasReferenceTarget && <p>报告中有内容未找到对应的已核实原文，请人工核对。</p>}
      </section>}
      <EditNote mark={view.conclusion?.edit} />
      {summary ? <p className="text-sm text-muted-foreground">{summary}</p> : null}
      {writing && view.result_completion?.scope_note ? <p className="text-sm text-muted-foreground">{view.result_completion.scope_note}</p> : null}
      {view.stale_edits.length ? <p role="status" className="text-sm text-warning-fg">原结果已重新生成，之前的 {view.stale_edits.length} 处修改没有带过来。</p> : null}
      {view.fields.map(field => {
        const path = `values.${field.key}`;
        const value = Array.isArray(field.value) ? field.value : field.value ? [field.value] : [];
        const hasValue = value.some(v => v.trim());
        if (!hasValue && !field.unverified && editing?.path !== path) return null;
        return <section key={field.key} className="group space-y-1">
          <div className="flex items-center gap-2"><h3 className="text-base font-semibold">{field.label}</h3>
            {field.type === "choice" && <SourceChips ids={field.sources.filter(id => view.refs[id])} refs={view.refs} selected={selected} onSelect={setSelected} />}
            {view.editable && editing?.path !== path ? <button type="button" className="text-xs text-primary underline opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
              setEditing({ path, value: field.type === "choice" ? (field.multi ? [...value] : value[0] || "") : String(field.value || ""), reason: "" })}>改这一格</button> : null}</div>
          {editing?.path === path ? editor(path, field.type === "choice" ? field.options : undefined, field.multi) : hasValue && (field.type === "choice"
            ? <div className="flex flex-wrap gap-1">{value.map(v => <Badge key={v} variant="outline">{v}</Badge>)}</div>
            : <p className="whitespace-pre-wrap break-words text-[15px] leading-8"><RefText text={value[0]} ids={field.sources} refs={view.refs} selected={selected} onSelect={setSelected} />
</p>)}
          {field.unverified ? <p id={field === referenceField ? attentionId : undefined} tabIndex={field === referenceField ? -1 : undefined}
            className="scroll-mt-4 text-xs text-warning-fg">这一格未能找到对应的已核实原文，请人工核对。</p> : null}
          <EditNote mark={field.edit} />
        </section>;
      })}
      {visibleSections.map(section => {
        const path = `sections.${section.key}`;
        const first = section === affectedSection;
        const notes = sectionNotes(section.title);
        const referenceNote = section === referenceSection ? notes.find(note => note.sources.includes("unverified")) : undefined;
        return <section key={section.key} ref={first ? firstUnverified : undefined} tabIndex={first ? -1 : undefined} className="group scroll-mt-4 space-y-1">
          <div className="flex flex-wrap items-center gap-2"><h3 className="max-w-full shrink-0 break-words text-base font-semibold">{section.title}</h3>
            {view.editable && editing?.path !== path ? <button type="button" className="shrink-0 text-xs text-primary underline opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
              setEditing({ path, value: section.text, reason: "" })}>修改此段</button> : null}</div>
          {editing?.path === path ? editor(path) : <div className="prose prose-sm max-w-none break-words text-[15px] leading-8 dark:prose-invert [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto">
            <AuthorResultBody text={section.text} refs={view.refs} fallbackSources={section.sources} writing={writing}
              selected={writing ? group.join(",") : selected}
              onSelect={ids => writing ? setGroup(ids) : setSelected(ids[0])} />
          </div>}
          {notes.map(note => <p key={note.text} id={note === referenceNote ? attentionId : undefined}
            tabIndex={note === referenceNote ? -1 : undefined}
            className="scroll-mt-4 text-xs text-warning-fg">{note.text.slice(section.title.length + 1)}</p>)}
          {section === referenceSection && !referenceNote && <p id={attentionId} tabIndex={-1}
            className="scroll-mt-4 text-xs text-warning-fg">这一段未能找到对应的已核实原文，请人工核对。</p>}
          <EditNote mark={section.edit} />
        </section>;
      })}
      {(view.attention_technical?.length || runtime?.hits?.length) ? <AdminTechnicalDetails authorized={technicalAccess === true}>
        {() => <pre className="whitespace-pre-wrap break-all text-xs">{[
          ...(view.attention_technical || []),
          ...(runtime?.hits?.length ? [JSON.stringify(runtime.hits, null, 2)] : []),
        ].join("\n")}</pre>}
      </AdminTechnicalDetails> : null}
      {view.supplementary_notes?.length ? <section aria-label="补充说明" className="space-y-2">
        <h2 className="text-base font-semibold">补充说明</h2>
        <ul className="list-disc space-y-1 pl-5 text-sm">{view.supplementary_notes.map((note, i) =>
          <li className="whitespace-pre-wrap break-words" key={i}>{note}</li>)}</ul>
      </section> : null}
      {view.show === "problems_only" && view.kind === "row" ? <p className="border-t border-faint pt-3 text-xs text-muted-foreground">按作者设定只写有问题的方面。</p> : null}
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
      {edited ? <p className="text-xs text-muted-foreground">有人工修改；导出和计数都用改后的内容。</p> : null}
      {showExport && view.kind === "sections" ? <Button size="sm" variant="outline" onClick={() => downloadBlob(
        new Blob(["\ufeff" + wrapWordHtml(sectionsWordHtml(view))], { type: "application/msword" }), "结果.doc")}>导出 Word</Button> : null}
    </div>
    <aside key={writing ? group.join(",") : undefined}
      className={`sticky top-4 max-h-[calc(100vh-2rem)] min-w-0 self-start overflow-y-auto rounded-md border border-faint p-4 ${writing ? "flex-[1_1_280px]" : "flex-[2_1_420px]"}`} aria-label="出处">
      {writing && group.length > 1 ? <SourceGroupPanel ids={group} refs={view.refs} runId={runId} />
        : <SourcePanel id={writing ? group[0] || null : selected} source={view.refs[writing ? group[0] : selected || ""]} refs={view.refs} runId={runId} />}
    </aside>
  </div>;
}
