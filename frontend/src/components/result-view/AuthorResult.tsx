"use client";

import { useState } from "react";
import { resultAttention, attentionGroups } from "./resultAttention";
import { ApiRequestError, editResultView, type AuthorResultView, type ResultEditMark, type ResultSource } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { downloadBlob, wrapWordHtml } from "@/lib/artifact-export";

const PENDING = "待人工判断";

function when(at: string) {
  const date = new Date(at);
  return Number.isNaN(date.getTime()) ? at : date.toLocaleString("zh-CN", { hour12: false });
}

function sourceLabel(source: ResultSource | undefined, id: string) {
  if (!source) return id;
  if (source.source_kind === "record" || source.source_kind === "record_fact") return `${source.document_name || "病历原文"}${source.page_no ? ` 第${source.page_no}页` : ""}`;
  if (source.source_kind === "table_object") return source.row ? `原表第${source.row}行` : "原表";
  if (source.source_kind === "receipt") return source.document_name ? `${source.document_name}${source.page_no ? ` 第${source.page_no}页` : ""}` : "资料出处";
  const page = source.page_no ? ` 第${source.page_no}页` : "";
  return `${source.document_name || "资料"}${page}`;
}

function SourceChips({ ids, refs, selected, onSelect }: { ids: string[]; refs: Record<string, ResultSource>; selected: string | null; onSelect: (id: string) => void }) {
  if (!ids.length) return null;
  return <span className="ml-1 inline-flex flex-wrap gap-1 align-baseline">
    {ids.map(id => <button key={id} type="button" onClick={() => onSelect(id)} aria-pressed={selected === id}
      className={`rounded px-1.5 text-xs ${selected === id ? "bg-primary text-primary-foreground" : "bg-secondary text-primary hover:underline"}`}>
      {sourceLabel(refs[id], id)}</button>)}
  </span>;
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

/** A written result as a Word document: what is shown, edits included, sources listed under each section. */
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

  if (view.conclusion) parts.push(`<p><b>${escapeHtml(view.conclusion.label)}：</b>${escapeHtml(view.conclusion.display)}</p>`);
  if (view.conclusion?.edit && view.conclusion.value !== view.conclusion.display) {
    parts.push(`<p>人工修改结论：${escapeHtml(view.conclusion.value || '')}（检查覆盖情况另列）</p>`);
  }
  for (const section of view.sections) {
    parts.push(`<h2>${escapeHtml(section.title)}${section.unverified ? " · 待人工判断" : ""}</h2>`,
      `<p>${escapeHtml(section.text || "—").replace(/\n/g, "<br>")}</p>`);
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

  if (attention.length) parts.push(`<h2>需人工核实</h2>${attentionGroups(attention).map(g => `<h3>${escapeHtml(g.title)}</h3><ul>${g.items.map(item => `<li>${escapeHtml(item.text)}</li>`).join("")}</ul>`).join("")}`);
  return parts.join("\n");
}

export function SourcePanel({ id, source, refs }: { id: string | null; source?: ResultSource; refs: Record<string, ResultSource> }) {
  if (!id || !source) {
    return <p className="text-sm text-muted-foreground">点结果里任何一个蓝色出处，这里显示那段原文。</p>;
  }
  const linked = (source.refs || []).map(ref => refs[ref]).filter(Boolean) as ResultSource[];
  return <div className="space-y-3">
    <h3 className="text-sm font-semibold">出处 · {sourceLabel(source, id)}</h3>
    {source.source_kind === "record_fact" ? <p className="text-sm">病历事实：{source.quote}</p> : null}
    {(linked.length ? linked : [source]).map((item, index) =>
      <blockquote key={index} className="whitespace-pre-wrap break-words rounded-md border border-faint bg-secondary px-3 py-2 text-sm leading-7">
        <mark className="bg-warning-bg text-foreground">{item.quote || "（这条出处没有保存原文片段）"}</mark>
      </blockquote>)}
    {source.column_name ? <p className="text-xs text-muted-foreground">列：{source.column_name}</p> : null}
  </div>;
}

export function AuthorResult({ runId, view, onChange, showExport = true, warnings = [] }: { warnings?: unknown[]; runId: string; view: AuthorResultView; onChange?: (view: AuthorResultView) => void; showExport?: boolean }) {
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState<Editing>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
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
  const stateBadge = view.state === "done" ? null
    : <Badge variant={view.state === "not_checked" ? "danger" : "warning"}>{view.state_label || PENDING}</Badge>;
  const attentionPanel = attention.length ? <section aria-label={view.kind === "sections" ? "需人工核实" : "需要你看一下的"} className="rounded-lg border border-warning-border bg-warning-bg px-4 py-3 text-sm leading-7">
        <h2 className="font-semibold">{view.kind === "sections" ? "需人工核实" : "需要你看一下的"}</h2>
        {attentionGroups(attention).map(group => <div key={group.title} className="mt-2">
          <h3 className="font-medium">{group.title}</h3><ul className="list-disc pl-5">{group.items.map((item, i) => <li key={i} data-sources={item.sources.join(',')}>{item.text}</li>)}</ul>
        </div>)}
        {view.attention_technical?.length ? <details className="mt-3 border-t border-warning-border pt-2 text-xs"><summary className="cursor-pointer">技术详情</summary><pre className="whitespace-pre-wrap break-all">{view.attention_technical.join('\n')}</pre></details> : null}
      </section> : null;
  return <div className="flex flex-wrap items-start gap-4" data-testid="author-result">
    <div className="min-w-0 flex-[999_1_560px] space-y-5">

      {view.stale_edits.length ? <p role="status" className="text-sm text-warning-fg">原结果已重新生成，之前的 {view.stale_edits.length} 处修改没有带过来。</p> : null}
      {view.conclusion ? <div className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-sm text-muted-foreground">{view.conclusion.label}</span>
          <span className="rounded-full bg-secondary px-4 py-1 text-lg font-semibold">{view.conclusion.display}</span>
          {/* The platform state is what counts; the arranged conclusion stays visible beside it for whoever decides. */}
          {view.conclusion.edit && view.conclusion.value !== view.conclusion.display ? <span className="text-sm text-muted-foreground">人工修改结论：{view.conclusion.value}（检查覆盖情况另列）</span>
            : !view.result_completion && view.state !== "done" && view.conclusion.value ? <span className="text-sm text-muted-foreground">整理时给的：{view.conclusion.value}</span> : null}
          {view.editable && editing?.path !== "conclusion" ? <Button size="sm" variant="outline" onClick={() =>
            setEditing({ path: "conclusion", value: view.state === "done" ? view.conclusion!.value || PENDING : PENDING, reason: "" })}>改结论</Button> : null}
        </div>
        {editor("conclusion", [...view.conclusion.options, PENDING])}
        <EditNote mark={view.conclusion.edit} />
      </div> : stateBadge}
      {view.kind === "row" ? attentionPanel : null}
      {view.fields.map(field => {
        const path = `values.${field.key}`;
        const value = Array.isArray(field.value) ? field.value : field.value ? [field.value] : [];
        return <section key={field.key} className="space-y-1">
          <div className="flex items-center gap-2"><h3 className="text-base font-semibold">{field.label}</h3><SourceChips ids={field.sources} refs={view.refs} selected={selected} onSelect={setSelected} />
            {view.editable && editing?.path !== path ? <button type="button" className="text-xs text-primary underline" onClick={() =>
              setEditing({ path, value: field.type === "choice" ? (field.multi ? [...value] : value[0] || "") : String(field.value || ""), reason: "" })}>改这一格</button> : null}</div>
          {editing?.path === path ? editor(path, field.type === "choice" ? field.options : undefined, field.multi) : field.type === "choice"
            ? <div className="flex flex-wrap gap-1">{value.length ? value.map(v => <Badge key={v} variant="outline">{v}</Badge>) : <span className="text-sm text-muted-foreground">—</span>}</div>
            : <p className="whitespace-pre-wrap break-words text-[15px] leading-8">{value[0] || <span className="text-muted-foreground">—</span>}
</p>}
          {field.unverified ? <p className="text-xs text-warning-fg">这一格的出处没有对上本次已核对的依据</p> : null}
          <EditNote mark={field.edit} />
        </section>;
      })}
      {view.sections.map(section => {
        const path = `sections.${section.key}`;
        return <section key={section.key} className="space-y-1">
          <div className="flex items-center gap-2"><h3 className="text-base font-semibold">{section.title}</h3>{section.unverified ? <Badge variant="warning">待人工判断</Badge> : null}<SourceChips ids={section.sources} refs={view.refs} selected={selected} onSelect={setSelected} />
            {view.editable && editing?.path !== path ? <button type="button" className="text-xs text-primary underline" onClick={() =>
              setEditing({ path, value: section.text, reason: "" })}>改这一段</button> : null}</div>
          {editing?.path === path ? editor(path) : <p className="whitespace-pre-wrap break-words text-[15px] leading-8">{section.text || <span className="text-muted-foreground">—</span>}
</p>}
          <EditNote mark={section.edit} />
        </section>;
      })}
      {view.kind === "sections" ? attentionPanel : null}
      {view.show === "problems_only" && view.kind === "row" ? <p className="border-t border-faint pt-3 text-xs text-muted-foreground">按作者设定只写有问题的方面。</p> : null}
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
      {edited ? <p className="text-xs text-muted-foreground">有人工修改；导出和计数都用改后的内容。</p> : null}
      {showExport && view.kind === "sections" ? <Button size="sm" variant="outline" onClick={() => downloadBlob(
        new Blob(["\ufeff" + wrapWordHtml(sectionsWordHtml(view))], { type: "application/msword" }), "结果.doc")}>导出 Word</Button> : null}
    </div>
    <aside className="min-w-0 flex-[1_1_320px] rounded-md border border-faint p-4" aria-label="出处">
      <SourcePanel id={selected} source={selected ? view.refs[selected] : undefined} refs={view.refs} />
    </aside>
  </div>;
}
