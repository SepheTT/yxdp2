"use client";

import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import { Textarea } from "@/components/ui/textarea";
import { confirmAssistUnderstanding, reviewAuthoringRequirement, setAssistChoice,
  type AbilityAuthoringFormInput, type AssistChoice, type AuthoringAssist, type AuthoringFormDraft, type AuthoringFormPrepared,
  type AuthoringFormSectionKey, type LibraryFile, type PrepareAuthoringFormRequest, type ReferenceDataTool, type ReviewEdit, type ReviewIssue, type ReviewQuestion } from "@/lib/api";
import { processingOptions, sections } from "./form-content";
import { formError } from "./use-authoring-form";

/** Kinds that make a result wrong or impossible; they come first and are marked as such. */
const BLOCKING = new Set(["前后矛盾", "复制残留", "引用了没给出的内容", "平台做不到", "需要病历以外的数据"]);
const REFERENCE_TOOLS: [ReferenceDataTool, string][] = [["check_drug_interactions", "相互作用库"], ["read_drug_label", "说明书库"]];
const title = (key: AuthoringFormSectionKey) => sections.find(item => item.key === key)?.title.split(" · ")[0] || key;

export type ReviewItem = { key: string; no: number; kind: "blocking" | "advice" | "question"; tag: string; text: string; why?: string;
  quote?: string; quote2?: string; edit?: ReviewEdit | null; skip: string; section?: AuthoringFormSectionKey; suggestion?: string; missingSource?: boolean };

/** One ordered list of what the author has to decide: what breaks the result first, then what to add, then advice. */
export function reviewItems(issues: ReviewIssue[] = [], questions: ReviewQuestion[] = []): ReviewItem[] {
  const blocking = issues.filter(i => BLOCKING.has(i.kind)), advice = issues.filter(i => !BLOCKING.has(i.kind) && i.kind !== "应由程序计算");
  const asIssue = (i: ReviewIssue, kind: "blocking" | "advice"): Omit<ReviewItem, "no"> => ({ key: i.key, kind, tag: kind === "blocking" ? "会让结果出错" : "建议",
    text: i.problem, missingSource: i.kind === "引用了没给出的内容", why: i.suggestion, quote: i.quote, quote2: i.quote2, edit: i.edit, skip: i.skip_effect || "" });
  const asQuestion = (q: ReviewQuestion): Omit<ReviewItem, "no"> => ({ key: q.key, kind: "question", tag: "要你补一句", text: q.question, why: q.why,
    edit: q.edit, skip: q.skip_effect || "", section: q.section, suggestion: q.suggestion });
  return [...blocking.map(i => asIssue(i, "blocking")), ...questions.map(asQuestion), ...advice.map(i => asIssue(i, "advice"))]
    .map((item, index) => ({ ...item, no: index + 1 }));
}

/** The section text after taking an edit, or null when it no longer fits the text as it is now. */
export function applyEdit(current: string, edit: ReviewEdit): string | null {
  if (edit.op === "append") return current.trim() ? `${current.replace(/\s+$/, "")}\n${edit.text}` : edit.text;
  const at = current.indexOf(edit.find);
  return at < 0 || current.indexOf(edit.find, at + 1) >= 0 ? null : current.slice(0, at) + edit.text + current.slice(at + edit.find.length);
}
function Marked({ text, marks }: { text: string; marks: { quote: string; no: number; done: boolean }[] }) {
  const found = marks.map(m => ({ ...m, at: m.quote ? text.indexOf(m.quote) : -1 })).filter(m => m.at >= 0).sort((a, b) => a.at - b.at);
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  for (const m of found) {
    if (m.at < cursor) continue;
    parts.push(text.slice(cursor, m.at));
    parts.push(<Fragment key={`${m.no}-${m.at}`}><mark className={m.done ? "bg-secondary" : "bg-warning-bg"}>{m.quote}</mark>
      <sup aria-label={`第 ${m.no} 条建议`} className="ml-0.5 rounded-full bg-warning-fg px-1 text-[10px] text-background">{m.no}</sup></Fragment>);
    cursor = m.at + m.quote.length;
  }
  parts.push(text.slice(cursor));
  return <p className="whitespace-pre-wrap break-words leading-7">{parts}</p>;
}

/** Keep the explanation, without internal reason codes or an older recovery instruction. */
function checksErrorMessage(value?: string | null) {
  return value?.split("原文已保留")[0].replace(/[（(]\s*[A-Za-z][A-Za-z0-9_]*\s*[）)]/g, "").trim()
    || "这次没能整理出完整的检查项，请重新整理；仍失败请把检查要点逐条写明。";
}

export function ReviewStep({ draft, form, prepared, assist, dirty, busy, disabled, basisFiles, suggestionFor, onAssist, onAdopt, onChange, onPrepare, onOpenPicker, onSelectBasis, onBack, onNext, hasRules = false, retryChecksOnOpen = false }: {
  hasRules?: boolean;
  retryChecksOnOpen?: boolean;
  draft: AuthoringFormDraft | null; form: AbilityAuthoringFormInput; prepared: AuthoringFormPrepared | null; assist: AuthoringAssist;
  dirty: boolean; busy: boolean; disabled: boolean; basisFiles: Record<string, LibraryFile>;
  suggestionFor?: (key: AuthoringFormSectionKey) => ReactNode;
  onAdopt: (key: string, choice: "apply" | null, reviewAt: string, text?: string) => Promise<AuthoringAssist | undefined>;
  onAssist: (next: AuthoringAssist) => void; onChange: (next: Partial<AbilityAuthoringFormInput>) => void;
  onPrepare: (options?: Omit<PrepareAuthoringFormRequest, "expected_revision">) => Promise<unknown>; onOpenPicker: () => void; onSelectBasis: (ids: string[]) => void;
  onBack: () => void; onNext: () => void;
}) {
  const [looking, setLooking] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState<AuthoringFormSectionKey | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  // Only the author's own typing makes the look out of date; taking a suggested change does not.
  const [handEdited, setHandEdited] = useState(false);
  const prepareAsked = useRef<number | null>(null);
  const autoLooked = useRef<string | null>(null);
  const editor = useRef<HTMLTextAreaElement>(null);
  const review = assist.review?.result;
  const reviewAt = assist.review?.at || "";
  const revision = draft?.revision ?? 0;
  const items = review?.status === "done" ? reviewItems(review.issues, review.questions) : [];
  const choices = assist.choices || {};
  const chosen = (key: string) => choices[key]?.choice as AssistChoice | undefined;
  const open = items.filter(item => !chosen(item.key)).length;
  const preparedNow = !!prepared && prepared.source_revision === revision && !dirty;
  const checksFailed = prepared?.source_revision === revision && prepared.checks_status === "failed";
  const tableChecksFailed = form.processing === "table" && checksFailed;
  const understood = !tableChecksFailed && !!assist.understanding?.hash && !!prepared?.checks_review_hash && assist.understanding.hash === prepared.checks_review_hash;
  const lookedAtOlder = handEdited && !!assist.review && assist.review.revision !== revision;

  async function look() {
    if (!draft || dirty || looking) return;
    setLooking(true); setError(null);
    try {
      const result = await reviewAuthoringRequirement(draft.form_draft_id, draft.revision);
      if (result.assist) { onAssist(result.assist); setHandEdited(false); }
    } catch (err) { setError(formError(err)); }
    finally { setLooking(false); }
  }
  // The first look starts by itself once the description is saved; later looks are on request.
  useEffect(() => {
    if (!draft || dirty || assist.review || autoLooked.current === draft.form_draft_id) return;
    autoLooked.current = draft.form_draft_id;
    void look();
  }); // eslint-disable-line react-hooks/exhaustive-deps
  // What the platform made of the checks comes from preparing the saved text; once per revision.
  useEffect(() => {
    if (!draft || dirty || busy || (preparedNow && !retryChecksOnOpen) || prepareAsked.current === revision) return;
    prepareAsked.current = revision;
    void onPrepare(retryChecksOnOpen ? { retry_checks: true } : undefined);
  }); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (editing) editor.current?.focus(); }, [editing]);

  async function choose(item: ReviewItem, choice: AssistChoice | null) {
    if (!draft || !reviewAt || dirty || busy) return;
    try { onAssist((await setAssistChoice(draft.form_draft_id, item.key, choice, reviewAt, draft.revision)).assist); }
    catch (err) { setError(formError(err)); }
  }
  async function take(item: ReviewItem) {
    const text = item.kind === "question" ? (answers[item.key] || "").trim() : undefined;
    if (item.kind === "question" ? !text : !item.edit) return;
    const next = await onAdopt(item.key, "apply", reviewAt, text);
    if (next) onAssist(next);
  }
  async function untake(item: ReviewItem) {
    const next = await onAdopt(item.key, null, reviewAt);
    if (next) onAssist(next);
  }
  function writeMyself(item: ReviewItem) {
    const key = item.section || item.edit?.section || sections.find(s => item.quote && (form[s.key] || "").includes(item.quote))?.key || "notes";
    setEditing(key);
    void choose(item, "self");
  }
  async function understand() {
    if (!draft || !preparedNow) return;
    try { onAssist((await confirmAssistUnderstanding(draft.form_draft_id, draft.revision)).assist); }
    catch (err) { setError(formError(err)); }
  }
  async function retryChecks() {
    if (disabled || busy || dirty || !draft) return;
    // An unsuccessful manual retry must not start an extra automatic preparation.
    prepareAsked.current = revision;
    await onPrepare({ retry_checks: true });
  }

  const marksFor = (key: AuthoringFormSectionKey) => items.flatMap(item => [item.quote, item.quote2].filter(Boolean)
    .filter(q => (form[key] || "").includes(q!)).map(q => ({ quote: q!, no: item.no, done: !!chosen(item.key) })));
  const processing = processingOptions.find(item => item.key === (form.processing || "material"));
  const conclusion = review?.written?.["结论选项"];
  const checks = preparedNow && prepared?.checks_status === "organized" ? prepared.checks : null;
  const documents = review?.documents || [];
  const selectedFiles = form.basis_file_ids.map(id => basisFiles[id]).filter(file => file?.lifecycle_status === "active");
  const missingRequired = sections.filter(s => ["purpose", "input", "output"].includes(s.key) && !form[s.key].trim());
  const ready = !missingRequired.length && !tableChecksFailed && (review?.status === "failed" ? understood : !!review && open === 0 && understood);

  return <div className="space-y-4" data-testid="review-step">
    {!!missingRequired.length && <div role="alert" className="rounded-md border p-3 text-sm text-danger-fg">
      <p>请先补全：{missingRequired.map(s => s.title.split(" · ")[0]).join("、")}。已在其他段落写过的内容可直接移到对应栏。</p>
      {missingRequired.map(s => <Button key={s.key} variant="link" disabled={disabled} onClick={() => setEditing(s.key)}>补充{s.title.split(" · ")[0]}</Button>)}
    </div>}
    {error && <p role="alert" className="rounded-md border p-3 text-sm text-danger-fg">{error}</p>}
    <Card><CardHeader className="flex flex-row flex-wrap items-center justify-between gap-2 space-y-0">
      <CardTitle className="text-base">先看平台是不是这样理解的</CardTitle>
      <div className="flex flex-wrap items-center gap-2">
        {understood && <span role="status" className="rounded-full bg-secondary px-3 py-1 text-xs text-primary">你确认过了</span>}
        <Button size="sm" variant={understood ? "outline" : "default"} disabled={disabled || busy || !preparedNow || understood || tableChecksFailed} onClick={() => void understand()}>理解对了</Button>
        <Button size="sm" variant="outline" disabled={disabled} onClick={onBack}>处理对象不对，回 ① 改</Button>
      </div></CardHeader>
      <CardContent className="grid gap-x-8 gap-y-2 text-sm md:grid-cols-2">
        <p><span className="text-muted-foreground">处理什么　</span>{processing?.title}</p>
        <p><span className="text-muted-foreground">结论有几种　</span>{form.decision ? `规则包已定义：${form.decision.conclusion.options.map(o => o.label).join("、")}` : conclusion?.quote ? `“${conclusion.quote}”` : review ? "描述里没写结论有哪几种" : "助手看完后显示"}</p>
        {form.decision && <p className="md:col-span-2" aria-label="规则包审阅上下文">助手审阅时会一并读取规则包的结论选项、章节与条目、使用者填写项；这些已定义的内容无需重复补写。{assist.review && <span>如仍显示旧审阅建议，可点“让助手再看一遍”更新。</span>}</p>}
        <div className="md:col-span-2"><span className="text-muted-foreground">查哪几方面　</span>
          {!form.checks.trim() ? "描述里没写检查项" : checks ? `已整理 ${checks.length} 项`
            : checksFailed ? <span className="text-warning-fg">检查项还没整理好</span> : "正在整理检查项…"}
          {checksFailed && <div role="alert" className="mt-2 space-y-2 rounded-md border p-3 text-sm">
            <p>{checksErrorMessage(prepared?.checks_error)}</p>
            <p>{form.processing === "table" ? "原文已保留。表格检查项整理成功并确认后，才能试跑。" : "原文已保留。可以重新整理，也可以核对原文后继续。"}</p>
            <Button size="sm" variant="outline" disabled={disabled || busy || dirty || !draft} onClick={() => void retryChecks()}>重新整理检查项</Button>
          </div>}
          {checks && <details className="mt-2">
            <summary className="cursor-pointer text-primary">查看完整检查要求</summary>
            <ul className="mt-2 list-disc space-y-2 pl-5">
              {checks.map(check => <li key={check.check_id}>
                <p className="font-medium">{check.label}</p>
                {check.instruction !== check.label && <p className="whitespace-pre-wrap break-words">{check.instruction}</p>}
              </li>)}
            </ul>
            <details className="mt-2">
              <summary className="cursor-pointer text-muted-foreground">查看填写原文</summary>
              <p className="mt-1 whitespace-pre-wrap break-words">{form.checks}</p>
            </details>
          </details>}
          {checks && form.processing === "table" && <details className="mt-2 text-xs">
            <summary className="cursor-pointer">对“未见问题”的要求（可选，逐项设）</summary>
            <p className="mt-1 text-muted-foreground">勾上后，这一项判“未见问题”时也必须有依据，平台会核对；改了要再点一次“理解对了”。</p>
            <ul className="mt-2 space-y-2">{checks.map(check => <li key={check.check_id} className="space-y-1">
              <p className="font-medium">{check.label}</p>
              <label className="flex items-center gap-2"><Checkbox aria-label={`${check.label}未见问题须引资料`} disabled={disabled || busy}
                checked={check.no_concern_basis_roles?.includes("reference_original") || false}
                onCheckedChange={value => void onPrepare({ no_concern_reference_check_ids: checks.filter(item => item.check_id === check.check_id
                  ? value === true : item.no_concern_basis_roles?.includes("reference_original")).map(item => item.check_id) })} />也须引用依据资料</label>
              {REFERENCE_TOOLS.map(([tool, label]) => <label key={tool} className="flex items-center gap-2">
                <Checkbox aria-label={`${check.label}未见问题需先查过${label}`} disabled={disabled || busy}
                  checked={check.no_concern_requires_tools?.includes(tool) || false}
                  onCheckedChange={value => { const tools = check.no_concern_requires_tools || [];
                    void onPrepare({ no_concern_requires_tools: { [check.check_id]: value === true ? [...tools, tool] : tools.filter(name => name !== tool) } }); }} />
                须先查过{label}</label>)}
            </li>)}</ul></details>}</div>
        {documents.some(d => !d.candidates.some(c => form.basis_file_ids.includes(c.file_id))) && <div className="md:col-span-2"><span className="text-muted-foreground">你提到的资料　</span>
          {documents.filter(d => !d.candidates.some(c => form.basis_file_ids.includes(c.file_id))).map(doc => <span key={doc.name} className="ml-2">
            ·《{doc.name.replace(/[《》]/g, "")}》{doc.status === "missing" ? <><span className="text-warning-fg">资料库里没有</span>
              <a className="ml-1 underline" href="/library" target="_blank" rel="noreferrer">去上传</a></>
              : doc.status === "not_ready" ? <span className="text-warning-fg">还没处理好</span>
              : doc.candidates.length === 1 ? <button type="button" className="ml-1 underline" disabled={disabled || busy} onClick={() => onSelectBasis([doc.candidates[0].file_id])}>选上</button>
              : <button type="button" className="ml-1 underline" disabled={disabled || busy} onClick={onOpenPicker}>有几份相近的，去选</button>}</span>)}</div>}
        {review?.split?.needed && <p className="text-warning-fg md:col-span-2">像是几件不同时间或不同用途的事，建议拆成：{review.split.parts.join("；")}</p>}
      </CardContent></Card>

    <div className="grid min-w-0 items-start gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <Card className="min-w-0"><CardHeader><CardTitle className="text-base">你的描述（原话，可以直接改）</CardTitle>
        <p className="text-xs text-muted-foreground">黄色是助手提到的地方，数字对应右边的建议。点一段就能改，改完自动保存。</p></CardHeader>
        <CardContent className="space-y-4 text-sm" aria-label="你的描述">
          {sections.map(section => {
            const text = form[section.key] || "";
            const label = section.title.split(" · ")[0];
            const suggestion = suggestionFor?.(section.key);
            if (editing === section.key) return <div key={section.key} className="space-y-2">
              <label htmlFor={`doc-${section.key}`} className="text-xs text-muted-foreground">{label}</label>
              <Textarea id={`doc-${section.key}`} ref={editor} rows={Math.min(16, Math.max(4, text.split("\n").length + 1))} value={text}
                disabled={disabled} onChange={event => { setHandEdited(true); onChange({ [section.key]: event.target.value }); }} />
              <Button size="sm" variant="outline" onClick={() => setEditing(null)}>改好了</Button>{suggestion}</div>;
            if (!text.trim() && !suggestion) return null;
            return <section key={section.key} className="group space-y-1">
              <div className="flex items-center justify-between gap-2"><h3 className="text-xs text-muted-foreground">{label}</h3>
                <button type="button" className="text-xs underline opacity-70 group-hover:opacity-100" disabled={disabled}
                  onClick={() => setEditing(section.key)}>改这一段</button></div>
              {text.trim() && <Marked text={text} marks={marksFor(section.key)} />}{suggestion}</section>;
          })}
          {sections.some(s => !(form[s.key] || "").trim()) && <p className="text-xs text-muted-foreground">还没写的：
            {sections.filter(s => !(form[s.key] || "").trim()).map(s => <button key={s.key} type="button" className="ml-2 underline"
              onClick={() => setEditing(s.key)}>{s.title.split(" · ")[0]}</button>)}</p>}
        </CardContent></Card>

      <section aria-label="助手的建议" className="min-w-0 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-medium">助手的建议：每条选一下</h2>
          {review?.status === "done" && <span className="rounded-full bg-secondary px-3 py-1 text-xs">已选 {items.length - open} / {items.length}</span>}</div>
        {looking && <p role="status" className="text-sm">助手正在看你的描述，大约一分钟…</p>}
        {!looking && !review && <p role="status" className="text-sm text-muted-foreground">{dirty ? "描述保存后，助手会整段看一遍。" : "还没看过。"}</p>}
        {review?.status === "failed" && <p role="alert" className="text-sm">这次没看成。可以再看一遍，也可以先往下走。</p>}
        {review?.status === "done" && !items.length && !missingRequired.length && <p className="text-sm text-muted-foreground">没有要你决定的。</p>}
        {lookedAtOlder && <p role="status" className="rounded-md border p-3 text-sm">你自己改过描述，下面的建议是改之前看的；想按新内容再看，点下面“让助手再看一遍”。</p>}
        {items.map(item => {
          const choice = chosen(item.key);
          const edit = item.kind === "question" ? null : item.edit;
          return <article key={item.key} aria-label={`第 ${item.no} 条建议`} className={`space-y-2 rounded-md border p-3 text-sm ${choice ? "border-faint" : item.kind === "blocking" ? "border-danger-border" : ""}`}>
            <div className="flex flex-wrap items-center gap-2"><span className="rounded-full bg-warning-fg px-2 text-xs text-background">{item.no}</span>
              <span className={`rounded-full px-2 text-xs ${item.kind === "blocking" ? "bg-danger-bg text-danger-fg" : item.kind === "question" ? "bg-warning-bg text-warning-fg" : "bg-secondary"}`}>{item.tag}</span>
              {choice && <span className="text-xs text-muted-foreground">{choice === "apply" ? "已照着改" : choice === "self" ? "你自己改" : "先不管"}</span>}</div>
            <p className="leading-6">{item.text}</p>
            {item.missingSource && selectedFiles.length > 0 && <ul className="rounded-md bg-secondary p-2 text-xs leading-5">
              {selectedFiles.map(file => <li key={file.file_id}>{file.original_name}：已选，{file.is_searchable ? "可检索" : "还不能检索"}，本次助手未读正文。</li>)}
            </ul>}
            {item.kind === "question" && item.why && <p className="text-xs text-muted-foreground">{item.why}</p>}
            {edit && <div className="space-y-1 rounded-md bg-secondary p-2 text-xs leading-5">
              <p className="text-muted-foreground">改“{title(edit.section)}”：</p>
              {edit.op === "replace" ? <p><span className="text-muted-foreground">改前　</span><del>{edit.find}</del></p> : null}
              <p><span className="text-muted-foreground">{edit.op === "replace" ? "改后　" : "加一句　"}</span><ins className="no-underline">{edit.text}</ins></p></div>}
            {!edit && item.kind !== "question" && item.why && <p className="text-xs text-muted-foreground">{item.why}</p>}
            {item.kind === "question" && !choice && <label className="block space-y-1 text-xs text-muted-foreground">你的回答会加在“{title(item.section!)}”末尾
              <Textarea rows={2} value={answers[item.key] ?? ""} placeholder="用你的话写一句规则"
                onChange={event => setAnswers(value => ({ ...value, [item.key]: event.target.value }))} /></label>}
            {item.kind === "question" && !choice && item.suggestion && <div className="space-y-1">
              <p>可参考：{item.suggestion}</p>
              <Button size="sm" variant="outline" disabled={disabled || busy}
                onClick={() => setAnswers(value => ({ ...value, [item.key]: item.suggestion! }))}>采用这句</Button>
            </div>}
            {item.skip && <p className="text-xs text-warning-fg">不管会怎样：{item.skip}</p>}
            <div className="flex flex-wrap gap-2">
              {choice === "apply" ? <Button size="sm" variant="outline" disabled={disabled || busy || dirty} onClick={() => void untake(item)}>撤回这条改动</Button>
                : choice ? <Button size="sm" variant="outline" disabled={disabled} onClick={() => void choose(item, null)}>重新选</Button>
                : <>
                  {(edit || item.kind === "question") && <Button size="sm" disabled={disabled || busy || dirty || (item.kind === "question" && !answers[item.key]?.trim())}
                    onClick={() => void take(item)}>{item.kind === "question" ? `写进“${title(item.section!)}”` : "照这样改"}</Button>}
                  {item.kind !== "question" && <Button size="sm" variant="outline" disabled={disabled} onClick={() => writeMyself(item)}>我自己改</Button>}
                  <Button size="sm" variant="ghost" disabled={disabled} onClick={() => void choose(item, "skip")}>先不管</Button></>}
            </div>
          </article>;
        })}
        <Button size="sm" variant="outline" disabled={disabled || looking || !draft || dirty} onClick={() => void look()}>{review ? "让助手再看一遍" : "让助手看一遍"}</Button>
      </section>
    </div>

    <div className="sticky bottom-0 z-10 flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-4 shadow-sm">
      <Button variant="ghost" onClick={onBack}>← 回到 ① 说需求</Button>
      <div className="flex flex-wrap items-center gap-3">
        <p role="status" className="text-xs text-muted-foreground">{dirty ? "正在保存…" : tableChecksFailed ? "先重新整理检查项，成功后再确认" : !understood ? "先确认上面“平台是这样理解的”" : open ? `还有 ${open} 条没选（选“先不管”也算）` : review?.status === "failed" ? "助手这次没看成，可以先往下走" : "都选过了；“先不管”的会在发布前再提醒一次"}</p>
        <Button disabled={!ready || dirty || busy} onClick={onNext}>{hasRules?'处理完了，下一步：确认规则和结果样子':'处理完了，下一步：确认结果样子'}</Button>
      </div>
    </div>
  </div>;
}
