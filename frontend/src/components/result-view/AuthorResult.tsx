"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { resultAttention, attentionGroups, readerAttentionLines } from "./resultAttention";
import { resultExcerptMarkdown, resultTextList } from "@/lib/result-markdown";
import { markdownExcerptText } from "@/lib/markdown-utils";
import { ResultExcerptMarkdown } from "./ResultExcerptMarkdown";
import { ApiRequestError, editResultView, getItemReviews, getResultView, type AuthorResultView, type ItemReview, type ResultEditMark, type ResultSource } from "@/lib/api";
import { scopeReviewStatusLabels } from "./ItemReviews";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { downloadBlob, wrapWordHtml } from "@/lib/artifact-export";
import { KnowledgeRefNotice, SourceGroupPanel, SourcePanel, sourceLabel, withLocatedQuotes } from "./SourcePanel";
import { AuthorResultBody, authorBodyWordHtml } from "./AuthorResultBody";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import type { PacketResultSummary } from "@/components/skill-run/packet-result-model";
import { isPlatformResultState } from "@/lib/run-result-status";
import { LEGACY_MANUAL_CHOICE as PENDING, MANUAL_COPY, readerManualLabel } from "@/lib/run-result-copy";
export { SourcePanel } from "./SourcePanel";

function when(at: string) {
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? at : date.toLocaleString("zh-CN", { hour12: false });
}

function SourceChips({ ids, refs, selected, onSelect, runId }: { runId?: string; ids: string[]; refs: Record<string, ResultSource>; selected: string | null; onSelect: (id: string) => void }) {
  if (!ids.length) return null;
  return <span className="ml-1 inline-flex min-w-0 max-w-full flex-wrap gap-1 align-baseline">
    {ids.map(id => <React.Fragment key={id}><button type="button" data-author-citation onClick={() => onSelect(id)} aria-pressed={selected === id}
      title={sourceLabel(refs[id], id, refs)} aria-label={sourceLabel(refs[id], id, refs)}
      className={`inline-flex h-7 min-w-7 items-center justify-center rounded-full border px-2 text-sm font-medium ${selected === id ? "border-primary bg-primary text-primary-foreground" : "border-faint bg-secondary text-primary hover:border-primary"}`}>
      {sourceLabel(refs[id], id, refs)}</button><KnowledgeRefNotice source={refs[id]} runId={runId}/></React.Fragment>)}
  </span>;
}

const VISIBLE_ROW_SOURCES = 15;

function EditNote({ mark }: { mark?: ResultEditMark | null }) {
  if (!mark) return null;
  const original = Array.isArray(mark.original) ? mark.original.join("、") : String(mark.original ?? "");
  return <p className="text-xs text-muted-foreground">
    已修改 · {when(mark.at)}{mark.reason ? ` · 理由：${mark.reason}` : ""} · 原文：{original || "（空）"} · 改过的文字平台不再核对出处，导出用改后的
  </p>;
}

type Editing = { path: string; value: string | string[]; reason: string; textList?: boolean } | null;

const escapeHtml = (text: string) => text.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]!);

function sectionBody(section: AuthorResultView["sections"][number]) {
  return section.reader_parts?.map(part => part.text + (part.reason ? "（待核）" : "")).join("").trim()
    ?? section.text;
}

type EvidenceReviewItem = NonNullable<AuthorResultView["evidence_review"]>[number];
const reviewReasonWords: Record<string, string> = {
  "答案没有给出可核对的资料原文。": "缺少可核对的资料原文",
  "引用的资料、页码或原文未在本次运行真实返回，需人工核实。": "引用的资料、页码或原文没能核实",
};

function reviewReasons(view: AuthorResultView) {
  const reasons = new Map<string, EvidenceReviewItem[]>();
  for (const item of view.evidence_review || []) {
    const itemReasons = item.reasons?.length ? item.reasons : ["需要人工核对"];
    for (const reason of new Set(itemReasons.map(original => reviewReasonWords[original] || original))) {
      const items = reasons.get(reason) || [];
      items.push(item);
      reasons.set(reason, items);
    }
  }
  return [...reasons];
}

function writingReviewReasons(view: AuthorResultView) {
  const groups = new Map<string, Set<string>>();
  for (const section of view.sections) {
    for (const part of section.reader_parts || []) {
      if (!part.reason) continue;
      const sections = groups.get(part.reason) || new Set<string>();
      sections.add(section.title);
      groups.set(part.reason, sections);
    }
  }
  return [...groups].map(([reason, sections]) => [reason, [...sections].join("、")] as const);
}

function EvidenceReviewDetails({view}: {view: AuthorResultView}) {
  const [selected, setSelected] = useState<number | null>(null);
  const preview = useRef<HTMLElement>(null);
  const item = view.evidence_review?.find(entry => entry.number === selected);
  useEffect(() => {
    if (!item) return;
    preview.current?.focus({preventScroll:true});
    preview.current?.scrollIntoView?.({block:"nearest"});
  }, [item]);
  if (!view.evidence_review?.length) return null;
  return <details className="space-y-2 text-sm">
    <summary className="cursor-pointer text-primary">查看待核内容</summary>
    {reviewReasons(view).map(([reason, entries]) => <details key={reason}>
      <summary className="cursor-pointer">{reason}（{entries.length} 处）</summary>
      <ul className="space-y-1 pl-4">{entries.map(entry => {
        const excerpt = entry.text && markdownExcerptText(resultExcerptMarkdown(entry.text).content);
        return <li key={entry.number}><button type="button" className="text-left text-primary underline"
          aria-pressed={selected === entry.number} onClick={() => setSelected(entry.number)}>
          {excerpt ? `第 ${entry.number} 处 · ${excerpt.slice(0, 48)}${excerpt.length > 48 ? "…" : ""}` : `第 ${entry.number} 处 · 未列入结果`}
        </button></li>;
      })}</ul>
    </details>)}
    {item && <section ref={preview} tabIndex={-1} className="rounded border border-faint p-3" aria-label="待核内容">
      <h3 className="font-medium">第 {item.number} 处</h3>
      {item.text ? <ResultExcerptMarkdown text={item.text}/> : <p>原文未核实，这段文字未列入结果。</p>}
    </section>}
  </details>;
}

/** The Word body uses the same citations as the page, with writing excerpts in a linked appendix. */
export function sectionsWordHtml(view: AuthorResultView): string {
  const parts: string[] = [];
  if (view.decision) {
    const d = view.decision;
    const c = view.conclusion;
    parts.push(`<h1>${escapeHtml(c?.edit ? readerManualLabel(c.value || PENDING) : d.conclusion.id === 'manual' ? MANUAL_COPY : d.conclusion.label)}</h1>`);
    if (c?.edit) parts.push(`<p>人工改判；系统原结论：${escapeHtml(d.conclusion.label)}；${escapeHtml(c.edit.reason || '')}</p>`);
    parts.push(`<p>${escapeHtml((d.conclusion.reasons || []).join('；'))}</p><table><tr><th>评分项</th><th>得分</th></tr>`);
    for (const n of d.rules.calculations) {
      const field = view.fields.find(f => f.key === n.id || f.label === n.label);
      parts.push(`<tr><td>${escapeHtml(n.label)}</td><td>${escapeHtml(readerManualLabel(String(field?.edit ? field.value : d.calculations[n.id] ?? PENDING)))}</td></tr>`);
    }
    parts.push('</table><h2>补充评价说明（不参与评分）</h2>');
    for (const section of view.supplementary_sections || []) parts.push(`<h3>${escapeHtml(section.title)}</h3><p>${escapeHtml(section.text).replace(/\n/g, '<br>')}</p>`);
    if (!view.supplementary_sections?.length) parts.push(`<p>${escapeHtml(d.supplementary_output || '')}</p>`);
    parts.push('<h2>出处</h2>');
    for (const group of Object.values(d.source_catalog)) for (const source of group) parts.push(`<p>${escapeHtml(source.document_name || '原文')}${source.page_no ? ` 第${escapeHtml(String(source.page_no))}页` : ''}：${escapeHtml(source.quote || source.excerpt || '')}</p>`);
    return parts.join('\n');
  }
  const attention = resultAttention(view).filter(item => !item.sources.includes("unverified"));
  const writing = !!view.writing_metrics;
  const groups = new Map<string, {anchor: string; ids: string[]}>();
  const wordAnchor = (ids: string[]) => {
    const key = ids.join(",");
    const anchor = groups.get(key)?.anchor || `writing-source-${groups.size + 1}`;
    groups.set(key, { anchor, ids });
    return "#" + anchor;
  };
  if (writing && view.result_completion?.scope_note) parts.push(`<p>${escapeHtml(view.result_completion.scope_note)}</p>`);

  if (view.conclusion) parts.push(`<p><b>${escapeHtml(view.conclusion.label)}：</b>${escapeHtml(readerManualLabel(view.conclusion.display))}</p>`);
  if (view.conclusion?.edit && view.conclusion.value !== view.conclusion.display) {
    parts.push(`<p>人工修改结论：${escapeHtml(readerManualLabel(view.conclusion.value || ''))}（检查覆盖情况另列）</p>`);
  }
  for (const section of view.sections) {
    if (!section.text.trim()) continue;
    parts.push(`<h2>${escapeHtml(section.title)}${section.unverified ? " · 待核" : ""}</h2>`,
      authorBodyWordHtml(sectionBody(section), view.refs, writing ? wordAnchor : undefined,
        writing ? section.sources : undefined, !!view.evidence_review && !section.edit));
    if (writing) continue;
    const cited = section.sources.filter(id => view.refs[id]).map(id => {
      const source = view.refs[id];
      // A record fact is a restatement; the record's own words come through its linked excerpts, as in the source panel.
      if (source.source_kind === "record_fact") {
        const original = (source.refs || []).map(ref => view.refs[ref]?.quote).filter(Boolean);
        return `病历事实：${source.quote || ""}${original.length ? `（病历原文：${original.join(" / ")}）` : ""}`;
      }
      return `${sourceLabel(source, id, view.refs)}${source.quote ? `：${source.quote}` : ""}`;
    });
    if (cited.length) parts.push(`<p style="font-size:12px;color:#555">出处：${cited.map(escapeHtml).join("；")}</p>`);
  }

  if (attention.length) {
    parts.push("<h2>需人工核实</h2>");
    for (const group of attentionGroups(attention, writing)) {
      const items = group.items.map(item => {
        const targets = item.targets?.length ? `<ul>${item.targets.map(target => `<li>${escapeHtml(target)}</li>`).join("")}</ul>` : "";
        return `<li>${escapeHtml(item.text)}${targets}</li>`;
      });
      parts.push(`<h3>${escapeHtml(group.title)}</h3><ul>${items.join("")}</ul>`);
    }
  }
  const writingReasons = writingReviewReasons(view);
  if (writingReasons.length) parts.push(`<ul>${writingReasons.map(([reason, sections]) =>
    `<li>${escapeHtml(reason)}（${escapeHtml(sections)}）</li>`).join("")}</ul>`);
  if (view.evidence_review?.length) {
    parts.push("<h2>待核内容</h2>");
    for (const [reason, items] of reviewReasons(view)) {
      parts.push(`<h3>${escapeHtml(reason)}（${items.length} 处）</h3><ul>${items.map(item =>
        `<li>第 ${item.number} 处${item.text ? authorBodyWordHtml(resultExcerptMarkdown(item.text).content, {}) : " · 未列入结果"}</li>`).join("")}</ul>`);
    }
  }
  if (view.supplementary_notes?.length) {
    parts.push("<h2>补充说明</h2>", `<ul>${view.supplementary_notes.map(note =>
      `<li>${authorBodyWordHtml(note, view.refs, undefined, undefined, false, true)}</li>`).join("")}</ul>`);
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

export function scopeReviewsWordHtml(items: ItemReview[]): string {
  const rows = items.filter(item => item.scope);
  if (!rows.length) return '';
  return '<h2>没能确认范围，需人工核对</h2><ul>' + rows.map(item => `<li>${escapeHtml([
    item.title, scopeReviewStatusLabels[item.status], item.review_notice, item.note,
    item.user_label, item.updated_at && when(item.updated_at),
  ].filter(Boolean).join(' · '))}</li>`).join('') + '</ul>';
}

/** "<name>-<YYYYMMDD>.doc"; the name keeps only characters a file system accepts. */
export function sectionsWordFilename(name: string | undefined, at = new Date()) {
  const safe = (name || "").replace(/[\\/:*?"<>|\r\n\t]+/g, " ").trim().slice(0, 80) || "结果";
  const day = `${at.getFullYear()}${String(at.getMonth() + 1).padStart(2, "0")}${String(at.getDate()).padStart(2, "0")}`;
  return `${safe}-${day}.doc`;
}

// Compose the Word file from a view the caller has just read from the server.
export async function downloadSectionsWord(view: AuthorResultView, runId: string, name?: string) {
  const reportHash = view.item_review_report_hash;
  if (reportHash === undefined) throw new Error('结果有更新，请刷新页面后重新导出。');
  let reviews = '';
  if (reportHash !== null) {
    const value = await getItemReviews(runId);
    if (value.report_hash !== reportHash) throw new Error('结果已更新，请刷新后重新导出。');
    reviews = scopeReviewsWordHtml(value.items);
  }
  // A locator-only source carries no text in the view; read it the way the source panel does.
  const located = { ...view, refs: await withLocatedQuotes(view.refs) };
  const at = new Date();
  const heading = `<h1>${escapeHtml(name || "结果")}</h1><p style="font-size:12px;color:#555">导出时间：${escapeHtml(at.toLocaleString("zh-CN", { hour12: false }))}</p>`;
  downloadBlob(new Blob(['\ufeff' + wrapWordHtml(heading + sectionsWordHtml(located) + reviews)], {type:'application/msword'}),
    sectionsWordFilename(name, at));
}

// Pages export through a fresh, uncached server read so revoked material never leaves through page state.
export async function exportSectionsWord(runId: string, name?: string) {
  const view = await getResultView(runId);
  if (view.source !== "author" || view.kind !== "sections") throw new Error("结果当前不可导出");
  await downloadSectionsWord(view, runId, name);
}

export function AuthorResult({ runId, view, onChange, showExport = true, warnings = [], technicalAccess, packetSummary, attentionId, headerStatus, readOnly = false, exportName }: {
  warnings?: unknown[]; runId: string; view: AuthorResultView; onChange?: (view: AuthorResultView) => void; showExport?: boolean;
  technicalAccess?: boolean; packetSummary?: PacketResultSummary; attentionId?: string;
  headerStatus?: string;
  /** Hide in-place editing without copying the view: a fresh object each render re-runs the view effects. */
  readOnly?: boolean;
  /** Skill name used in the exported file name. */
  exportName?: string;
}) {
  const editable = !readOnly && !!view.editable;
  const sourceRefs = useMemo(() => view.reader_source_labels
    ? Object.fromEntries(Object.entries(view.refs).map(([id, source]) =>
        [id, source && view.reader_source_labels?.[id]
          ? { ...source, reader_label: view.reader_source_labels[id] } : source]))
    : view.refs, [view.refs, view.reader_source_labels]);
  const [citation, setCitation] = useState<{runId: string; ids: string[]} | null>(null);
  const group = citation?.runId === runId ? citation.ids.filter(id => view.refs[id]) : [];
  const selected = group[0] || null;
  const setGroup = (ids: string[]) => setCitation({runId, ids});
  const setSelected = (id: string) => setGroup([id]);
  const [editing, setEditing] = useState<Editing>(null);
  const resultBody = useRef<HTMLDivElement>(null);
  const [hasSourceButtons, setHasSourceButtons] = useState(false);
  useEffect(() => {
    setHasSourceButtons(!!resultBody.current?.querySelector("[data-author-citation]"));
  }, [view, editing]);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [error, setError] = useState("");
  const firstUnverified = useRef<HTMLElement>(null);
  const edited = !!(view.conclusion?.edit || view.fields.some(f => f.edit) || view.sections.some(s => s.edit));

  async function save() {
    if (!editing || busy) return;
    setBusy(true); setError("");
    try {
      const next = await editResultView(runId, { path: editing.path, value: editing.textList ? JSON.stringify(editing.value) : editing.value, reason: editing.reason.trim() || null,
        expected_revision: view.revision, request_id: crypto.randomUUID() });
      setEditing(null);
      onChange?.(next);
    } catch (err) {
      setError(err instanceof ApiRequestError && err.status === 409 ? "结果刚被改过，请刷新后再改。" : "没能保存修改，请稍后重试。");
    } finally { setBusy(false); }
  }

  async function word() {
    setExporting(true);
    setError("");
    try { await exportSectionsWord(runId, exportName); }
    catch { setError("导出失败，请核对权限后重试。"); }
    finally { setExporting(false); }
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
      </div> : editing.textList && Array.isArray(editing.value)
        ? <div className="space-y-2">{editing.value.map((item, index) =>
            <Textarea key={index} aria-label={`修改第 ${index + 1} 项`} value={item} rows={2}
              onChange={event => setEditing({...editing, value: (editing.value as string[]).map(
                (text, i) => i === index ? event.target.value : text)})} />)}
          <Button type="button" size="sm" variant="outline" onClick={() =>
            setEditing({...editing, value: [...editing.value as string[], ""]})}>增加一项</Button>
        </div> : <Textarea aria-label="修改内容" value={String(editing.value)} onChange={e => setEditing({ ...editing, value: e.target.value })} rows={4} />}
      {path === "conclusion" ? <Textarea aria-label="修改理由" placeholder="为什么改（可不填）" rows={2} value={editing.reason}
        onChange={e => setEditing({ ...editing, reason: e.target.value })} /> : null}
      <div className="flex gap-2"><Button size="sm" disabled={busy} onClick={() => void save()}>保存</Button>
        <Button size="sm" variant="outline" disabled={busy} onClick={() => setEditing(null)}>取消</Button></div>
    </div>;
  }

  const attention = resultAttention(view, warnings);
  const writing = !!view.writing_metrics;
  const visibleSections = view.sections.filter(section => section.text.trim() || editing?.path === `sections.${section.key}`);
  const sectionNotes = (title: string) => attention.filter(item =>
    item.text.startsWith(`${title}：`) && (item.sources.includes("unverified") || item.sources.includes("manual")));
  const affectedSection = view.kind === "sections" ? visibleSections.find(section =>
    section.unverified || sectionNotes(section.title).length || !!section.reader_parts?.some(part => part.reason)) : undefined;
  const referenceField = attentionId ? view.fields.find(field => field.unverified) : undefined;
  const referenceSection = attentionId && !referenceField ? visibleSections.find(section => section.unverified) : undefined;
  const hasReferenceTarget = Boolean(referenceField || referenceSection);
  const localNotes = new Set(visibleSections.flatMap(section => sectionNotes(section.title)));
  const runtime = view.result_completion?.runtime_limits;
  const shownStates = [writing ? view.result_completion?.scope_note : null, view.conclusion?.display, view.state_label,
    packetSummary?.heading, packetSummary?.scopeReview];
  const reminders = attention.filter(item => !localNotes.has(item) && !shownStates.includes(item.text));
  const {primary, remaining} = readerAttentionLines(reminders, packetSummary?.referenceReason);
  const groupedTargets = reminders.filter(item => item.targets?.length);
  const writingReasons = writingReviewReasons(view);
  const stateBadge = headerStatus || view.state === "done" ? null
    : <Badge variant={view.state === "not_checked" ? "danger" : "warning"}>{readerManualLabel(view.state_label || PENDING)}</Badge>;
  const packetHeading = packetSummary && [
    !(headerStatus && isPlatformResultState(packetSummary.heading)) && packetSummary.heading,
    packetSummary.authorReferenceReview,
  ]
    .filter(Boolean).join("，");
  const showAuthorConclusion = !!view.conclusion
    && (!headerStatus || view.state === "done" && !isPlatformResultState(view.conclusion.display))
    && (!packetHeading || view.state === "done" && !isPlatformResultState(view.conclusion.display));
  const arrangedConclusion = !view.result_completion && view.state !== "done" && view.conclusion?.value !== PENDING ? view.conclusion?.value : null;
  return <div className="flex flex-wrap items-start gap-4" data-testid="author-result">
    <div ref={resultBody} className={`min-w-0 space-y-5 ${writing ? "flex-[3_1_460px]" : "flex-[3_1_560px]"}`}>
      {packetHeading && <div className="space-y-1"><h2 className="text-lg font-semibold">{packetHeading}</h2>
        {!headerStatus && packetSummary?.detailNote && <p className="text-sm text-muted-foreground">{packetSummary.detailNote}</p>}
        {packetSummary?.scopeReview && <p className="text-sm text-muted-foreground">{packetSummary.scopeReview}</p>}
      </div>}
      {view.conclusion && (showAuthorConclusion || editable || view.conclusion.edit || arrangedConclusion) ? <div className="group space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          {showAuthorConclusion && <><span className="text-sm text-muted-foreground">{view.conclusion.label}</span>
            <span className="rounded-full bg-secondary px-4 py-1 text-lg font-semibold">{readerManualLabel(view.conclusion.display)}</span></>}
          {/* The platform state is what counts; the arranged conclusion stays visible beside it for whoever decides. */}
          {view.conclusion.edit && (!showAuthorConclusion || view.conclusion.value !== view.conclusion.display) ? <span className="text-sm text-muted-foreground">人工修改结论：{readerManualLabel(view.conclusion.value || '')}（检查覆盖情况另列）</span>
            : arrangedConclusion ? <span className="text-sm text-muted-foreground">整理时给的：{arrangedConclusion}</span> : null}
          {editable && editing?.path !== "conclusion" ? <Button size="sm" variant="outline" className="opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
            setEditing({ path: "conclusion", value: view.state === "done" ? view.conclusion!.value || PENDING : PENDING, reason: "" })}>改结论</Button> : null}
        </div>
        {editor("conclusion", [...view.conclusion.options, PENDING])}
      </div> : !packetHeading && stateBadge}
      {(primary.length > 0 || remaining.length > 0 || affectedSection || attentionId && !hasReferenceTarget) && <section id={hasReferenceTarget ? undefined : attentionId}
        tabIndex={attentionId && !hasReferenceTarget ? -1 : undefined}
        aria-label="需人工核实" className="space-y-1 text-sm leading-7">
        {primary.map(item => <p key={item.text} className="text-warning-fg">{item.text}</p>)}
        {affectedSection && !view.evidence_review?.length && <p>
          <button type="button" className="text-primary underline" onClick={() => {
            firstUnverified.current?.scrollIntoView?.({block: "start"});
            firstUnverified.current?.focus();
          }}>查看待核内容</button></p>}
        {(remaining.length > 0 || groupedTargets.length > 0 || writingReasons.length > 0) && <details><summary className="cursor-pointer text-primary">查看说明</summary>
          <ul>{remaining.map(item => <li key={item.text}>{item.text}</li>)}
            {writingReasons.map(([reason, sections]) => <li key={reason}>{reason}（{sections}）</li>)}
          </ul>
          {groupedTargets.length > 0 && <ul aria-label="需人工的检查项" className="list-disc pl-5">
            {[...new Set(groupedTargets.flatMap(item => item.targets || []))].map(target => <li key={target}>{target} · 需人工</li>)}
          </ul>}
        </details>}
        {attentionId && !hasReferenceTarget && !primary.some(item => item.group === "manual")
          && <p>报告中有内容未找到对应的已核实原文，请人工核对。</p>}
      </section>}
      <EvidenceReviewDetails key={runId} view={view} />
      <EditNote mark={view.conclusion?.edit} />
      {writing && view.result_completion?.scope_note ? <p className="text-sm text-muted-foreground">{view.result_completion.scope_note}</p> : null}
      {view.stale_edits.length ? <p role="status" className="text-sm text-warning-fg">原结果已重新生成，之前的 {view.stale_edits.length} 处修改没有带过来。</p> : null}
      {view.table_rows?.length ? <div className="overflow-x-auto">
        <table aria-label="整理结果" className="w-full border-collapse text-left text-sm">
          <thead><tr>{view.fields.map(field => <th className="border-b p-2" key={field.key}>{field.label}</th>)}
            <th className="border-b p-2">出处</th></tr></thead>
          <tbody>{view.table_rows.map(row => {
            const ids = row.sources.filter(id => view.refs[id]);
            return <tr key={row.id} className="border-b align-top">
              {view.fields.map(field => <td className="whitespace-pre-wrap break-words p-2" key={field.key}>
                {row.values[field.key] ?? (row.state === "manual_required" ? "待人工核对" : null)}
              </td>)}
              <td className="p-2">
                {row.coverage_note && <p>{row.coverage_note}</p>}
                {row.citation_notes?.map(note => <p key={note} className="text-muted-foreground">{note}</p>)}
                <SourceChips runId={runId} ids={ids.slice(0, VISIBLE_ROW_SOURCES)} refs={view.refs} selected={selected} onSelect={setSelected} />
                {ids.length > VISIBLE_ROW_SOURCES && <details className="mt-1">
                  <summary className="cursor-pointer text-primary">查看其余 {ids.length - VISIBLE_ROW_SOURCES} 条出处</summary>
                  <SourceChips runId={runId} ids={ids.slice(VISIBLE_ROW_SOURCES)} refs={view.refs} selected={selected} onSelect={setSelected} />
                </details>}
              </td>
            </tr>;
          })}</tbody>
        </table>
      </div> : null}
      {!view.table_rows && view.fields.map(field => {
        const path = `values.${field.key}`;
        const fieldValue = field.label === "问题类型" && !field.edit
          ? packetSummary?.tableIssueTypes ?? field.value : field.value;
        const list = field.type !== "choice" ? resultTextList(fieldValue) : null;
        const value = list ?? (Array.isArray(fieldValue) ? fieldValue : fieldValue ? [fieldValue] : []);
        const body = list ? list.map(item => "- " + item.replace(/\r?\n/g, "\n  ")).join("\n\n") : value[0];
        const hasValue = value.some(v => v.trim());
        if (!hasValue && !field.unverified && editing?.path !== path) return null;
        return <section key={field.key} className="group space-y-1">
          <div className="flex items-center gap-2"><h3 className="text-base font-semibold">{field.label}</h3>
            {field.type === "choice" && <SourceChips runId={runId} ids={field.sources.filter(id => view.refs[id])} refs={view.refs} selected={selected} onSelect={setSelected} />}
            {editable && editing?.path !== path ? <button type="button" className="text-xs text-primary underline opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
              setEditing({ path, value: list ? [...list] : field.multi ? [...value] : value[0] || "", textList: !!list, reason: "" })}>
              {field.type === "choice" ? "修改此项" : "修改此段"}</button> : null}</div>
          {editing?.path === path ? editor(path, field.type === "choice" ? field.options : undefined, field.multi) : hasValue && (field.type === "choice"
            ? <div className="flex flex-wrap gap-1">{value.map(v => <Badge key={v} variant="outline">{v}</Badge>)}</div>
            : <AuthorResultBody runId={runId} text={body} refs={view.refs} fallbackSources={field.sources}
                selected={group.join(",")} onSelect={setGroup} oneSourcePerBlock cleanRecordWrappers={!field.edit} />)}
          {field.unverified ? <p id={field === referenceField ? attentionId : undefined} tabIndex={field === referenceField ? -1 : undefined}
            className="scroll-mt-4 text-xs text-warning-fg">待核</p> : null}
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
            {editable && editing?.path !== path ? <button type="button" className="shrink-0 text-xs text-primary underline opacity-0 group-hover:opacity-100 group-focus-within:opacity-100" onClick={() =>
              setEditing({ path, value: section.text, reason: "" })}>修改此段</button> : null}</div>
          {editing?.path === path ? editor(path) : <div className="prose prose-sm max-w-none break-words text-[15px] leading-8 dark:prose-invert [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto">
            <AuthorResultBody runId={runId} text={sectionBody(section)} refs={sourceRefs} fallbackSources={section.sources} writing={writing}
              floor={!!view.evidence_review && !section.edit}
              selected={group.join(",")} onSelect={setGroup} oneSourcePerBlock={!writing && !section.edit} />
          </div>}
          {notes.map(note => <p key={note.text} id={note === referenceNote ? attentionId : undefined}
            tabIndex={note === referenceNote ? -1 : undefined}
            className="scroll-mt-4 text-xs text-warning-fg">
              {note.sources.includes("unverified") ? "待核" : note.text.slice(section.title.length + 1)}</p>)}
          {section === referenceSection && !referenceNote && <p id={attentionId} tabIndex={-1}
            className="scroll-mt-4 text-xs text-warning-fg">待核</p>}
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
          <li key={i}><AuthorResultBody runId={runId} text={note} refs={sourceRefs} selected={group.join(",")} onSelect={setGroup}
            oneSourcePerBlock reportFactIds /></li>)}</ul>
      </section> : null}
      {view.show === "problems_only" && view.kind === "row" ? <p className="border-t border-faint pt-3 text-xs text-muted-foreground">按作者设定只写有问题的方面。</p> : null}
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
      {edited ? <p className="text-xs text-muted-foreground">有人工修改；导出和计数都用改后的内容。</p> : null}
      {showExport && view.kind === "sections" ? <Button size="sm" variant="outline" disabled={exporting}
        onClick={() => void word()}>导出 Word</Button> : null}
    </div>
    {(hasSourceButtons || group.length > 0) && <aside key={writing ? group.join(",") : undefined}
      className={`sticky top-4 max-h-[calc(100vh-2rem)] min-w-0 self-start overflow-y-auto rounded-md border border-faint p-4 ${writing ? "flex-[1_1_280px]" : "flex-[2_1_420px]"}`} aria-label="出处">
      {group.length > 1 ? <SourceGroupPanel ids={group} refs={sourceRefs} runId={runId} />
        : <SourcePanel id={writing ? group[0] || null : selected} source={sourceRefs[writing ? group[0] : selected || ""]} refs={sourceRefs} runId={runId} />}
    </aside>}
  </div>;
}
