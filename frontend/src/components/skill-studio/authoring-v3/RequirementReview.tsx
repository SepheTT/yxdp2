"use client";

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { reviewAuthoringRequirement, type AuthoringFormSectionKey, type RequirementReview as Review } from "@/lib/api";
import { sections } from "./form-content";
import { formError } from "./use-authoring-form";

type Choice = { kind: "accepted"; section: AuthoringFormSectionKey; text: string } | { kind: "skipped" };

const sectionTitle = (key: AuthoringFormSectionKey) => sections.find(item => item.key === key)?.title || key;

/** Step ②: one look at the whole requirement. Every item can be taken, written by hand, or left. */
export function RequirementReview({ formDraftId, revision, dirty, disabled, autoStart, sectionText, onAppend, onRevert,
  onFocusSection, onSelectBasis, onOpenPicker, onSkipped, onLooked }: {
  formDraftId: string | null; revision: number; dirty: boolean; disabled: boolean; autoStart: boolean;
  sectionText: (key: AuthoringFormSectionKey) => string;
  onAppend: (key: AuthoringFormSectionKey, text: string) => void; onRevert: (key: AuthoringFormSectionKey, text: string) => void;
  onFocusSection: (key: AuthoringFormSectionKey, quote?: string) => void; onSelectBasis: (fileIds: string[]) => void;
  onOpenPicker: () => void; onSkipped?: (labels: string[]) => void;
  /** Step ② counts as done once a look has finished; later edits only mark the look as older. */
  onLooked?: (looked: boolean) => void;
}) {
  const [review, setReview] = useState<Review | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice>>({});
  const started = useRef<string | null>(null);
  const stale = !!review && (dirty || review.revision !== revision);

  async function run() {
    if (!formDraftId || busy) return;
    setBusy(true); setError(null);
    try { const value = await reviewAuthoringRequirement(formDraftId, revision); setReview(value); setChoices({}); }
    catch (err) { setError(formError(err)); }
    finally { setBusy(false); }
  }
  // The first look starts by itself once the described text is saved; later looks are on request.
  useEffect(() => {
    if (!autoStart || !formDraftId || dirty || started.current === formDraftId) return;
    started.current = formDraftId;
    void run();
  }); // eslint-disable-line react-hooks/exhaustive-deps

  const skippedLabels = review?.questions?.filter(q => choices[q.id]?.kind === "skipped").map(q => q.gap) || [];
  const skippedKey = skippedLabels.join("|");
  useEffect(() => { onSkipped?.(skippedLabels); }, [skippedKey]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { onLooked?.(review?.status === "done"); }, [review?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  function choose(id: string, choice: Choice | null) {
    setChoices(value => { const next = { ...value }; if (choice) next[id] = choice; else delete next[id]; return next; });
  }
  const open = review?.questions?.filter(q => !choices[q.id]).length || 0;
  return <Card className="min-w-0" data-testid="requirement-review"><CardHeader><CardTitle className="text-base">助手看了一遍</CardTitle>
    <p className="text-sm leading-6 text-muted-foreground">只问你没写的，只提会让结果出错或做不出来的事。每条都可以先不管，不会卡住你。</p></CardHeader>
    <CardContent className="min-w-0 space-y-4 text-sm">
      {!formDraftId || dirty ? <p role="status">保存描述后，助手会整段看一遍。</p> : null}
      {busy ? <p role="status">助手正在看你的描述…</p> : null}
      {error ? <p role="alert">{error}</p> : null}
      {review?.status === "failed" ? <div role="alert" className="space-y-2"><p>这次没检查成。你可以重试，也可以直接继续下一步。</p></div> : null}
      {stale ? <p role="status" className="text-warning-fg">描述改过了，下面是改之前的意见；可以再看一遍。</p> : null}
      {review?.status === "done" ? <>
        <section className="space-y-1"><h3 className="font-medium">我理解的是</h3>
          <p>每次处理<span className="font-medium">{review.job?.object}</span>：{review.job?.what}</p>
          {review.split?.needed ? <p className="text-warning-fg">像是几件不同时间或不同用途的事，建议拆成：{review.split.parts.join("；")}</p> : null}
          <p className="text-xs text-muted-foreground">理解得不对，直接改左边的描述，再看一遍。</p>
        </section>
        <section className="space-y-2" aria-label="需要你定的"><h3 className="font-medium">需要你定的{open ? ` · ${open} 条没处理` : ""}</h3>
          {!review.questions?.length ? <p className="text-muted-foreground">没有要问你的。</p> : null}
          {review.questions?.map(q => {
            const choice = choices[q.id];
            return <article key={q.id} className="space-y-2 rounded-md border border-faint p-3">
              <p className="text-xs text-muted-foreground">{q.gap} · 写进“{sectionTitle(q.section)}”</p>
              <p>{q.question}</p>
              <p className="text-xs text-muted-foreground">{q.why}</p>
              {q.suggestion ? <p className="rounded-md bg-secondary px-2 py-1">建议写成：{q.suggestion}</p> : null}
              {choice?.kind === "accepted" ? <p className="text-success-fg">已写进描述 <button type="button" className="ml-2 underline" disabled={disabled}
                onClick={() => { onRevert(choice.section, choice.text); choose(q.id, null); }}>撤回</button></p>
                : choice?.kind === "skipped" ? <p className="text-muted-foreground">先不管：运行时由模型自己把握，结果可能不稳 <button type="button" className="ml-2 underline" onClick={() => choose(q.id, null)}>撤回</button></p>
                : <div className="flex flex-wrap gap-2">
                  {q.suggestion ? <Button size="sm" disabled={disabled} onClick={() => { onAppend(q.section, q.suggestion); choose(q.id, { kind: "accepted", section: q.section, text: q.suggestion }); }}>用这句</Button> : null}
                  <Button size="sm" variant="outline" disabled={disabled} onClick={() => onFocusSection(q.section)}>自己写</Button>
                  <Button size="sm" variant="ghost" onClick={() => choose(q.id, { kind: "skipped" })}>先不管</Button>
                </div>}
            </article>;
          })}
        </section>
        {review.issues?.length ? <section className="space-y-2" aria-label="提醒"><h3 className="font-medium">提醒</h3>
          {review.issues.map(issue => choices[issue.id] ? null : <article key={issue.id} className="space-y-1 rounded-md border border-warning-border bg-warning-bg p-3">
            <p className="text-xs text-warning-fg">{issue.kind}</p>
            <p>{issue.problem}</p>
            <p className="text-xs">原文：“{issue.quote}”{issue.quote2 ? ` 与 “${issue.quote2}”` : ""}</p>
            <p className="text-xs text-muted-foreground">{issue.suggestion}</p>
            <div className="flex gap-2"><Button size="sm" variant="outline" onClick={() => {
              const key = sections.find(item => sectionText(item.key).includes(issue.quote))?.key;
              if (key) onFocusSection(key, issue.quote);
            }}>定位原文</Button><Button size="sm" variant="ghost" onClick={() => choose(issue.id, { kind: "skipped" })}>先不管</Button></div>
          </article>)}
        </section> : null}
        {review.documents?.length ? <section className="space-y-2" aria-label="依据资料"><h3 className="font-medium">依据资料</h3>
          {review.documents.map(doc => {
            const only = doc.candidates.length === 1 ? doc.candidates[0] : null;
            return <article key={doc.name} className="space-y-1 rounded-md border border-faint p-3">
              <p className="font-medium">{doc.name}</p>
              {doc.status === "matched" && only ? (only.selected ? <p className="text-success-fg">资料库里有，已选上</p>
                : <div className="flex flex-wrap items-center gap-2"><span>资料库里有：{only.name}</span>
                  <Button size="sm" disabled={disabled} onClick={() => onSelectBasis([only.file_id])}>选上</Button></div>) : null}
              {doc.status === "not_ready" ? <p className="text-warning-fg">资料库里有，但还没处理好，处理完才能引用。</p> : null}
              {doc.status === "ambiguous" ? <div className="space-y-1"><p>资料库里有几份相近的，请选一份：</p>
                {doc.candidates.map(c => <div key={c.file_id} className="flex flex-wrap items-center gap-2"><span className="break-all">{c.name}</span>
                  {c.selected ? <span className="text-success-fg">已选上</span> : <Button size="sm" variant="outline" disabled={disabled} onClick={() => onSelectBasis([c.file_id])}>选这一份</Button>}</div>)}</div> : null}
              {doc.status === "missing" ? <div className="space-y-1"><p className="text-warning-fg">资料库里没找到。不上传的话，运行时引不到这份资料。</p>
                <div className="flex gap-2"><Button size="sm" variant="outline" disabled={disabled} onClick={onOpenPicker}>从资料库里选</Button>
                  <Button size="sm" variant="outline" asChild><a href="/library" target="_blank" rel="noreferrer">去资料库上传</a></Button></div></div> : null}
            </article>;
          })}
        </section> : null}
      </> : null}
      <Button variant="outline" disabled={disabled || busy || !formDraftId || dirty} onClick={() => void run()}>{review ? "再看一遍" : "让助手看一遍"}</Button>
    </CardContent></Card>;
}
