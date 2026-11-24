"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { getRunResultStatus } from "@/lib/run-result-status";
import { trialResultAnchor, type TrialReadback } from "./TrialResult";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { archiveAuthoringExample, diagnoseTrial, getTrialConditions, getSavedVersionPreview, listAuthoringExamples, requestSavedVersionPreviewStream, saveAuthoringExample, saveTrialRounds,
  type AuthorShapeValue, type AuthoringAssist, type AuthoringExample, type ReviewEdit, type SavedVersionPreviewDetail,
  type DecisionRules, type TrialDiagnosis, type TrialFeedbackKind, type TrialRound, type TrialRun } from "@/lib/api";
import { serviceInterrupted, interruptionMessage } from "@/lib/run-interruption";
import { sections } from "./form-content";
import { formError } from "./use-authoring-form";
import type { StartedTrial } from "./TrialCompare";

import {DecisionTrialReview, decisionOf} from './DecisionTrialReview';
import {DecisionExamples} from './DecisionExamples';

const FEEDBACK: { key: TrialFeedbackKind; label: string }[] = [
  { key: "not_a_problem", label: "这条问题不成立" }, { key: "missed", label: "漏了问题" },
  { key: "conclusion", label: "结论不对" }, { key: "shape", label: "内容对，样子不合适" }];
const TERMINAL = new Set(["success", "failed", "cancelled", "error", "timeout"]);
const sectionTitle = (key: string) => sections.find(item => item.key === key)?.title.split(" · ")[0] || key;

/** Starts one trial on the saved version with a given input; the stream is drained, the saved run is the record. */
export async function startTrialRun(skillId: string, versionId: string, input: TrialRun["input"], runtimeOptions?: Record<string, unknown>): Promise<string> {
  const response = await requestSavedVersionPreviewStream(skillId, versionId, { inputs: (input.inputs || {}) as Record<string, unknown>,
    input_files: (input.input_files as string[] | undefined) || [], runtime_options:runtimeOptions });
  const runId = response.ok ? response.headers.get("X-Run-Id") : null;
  if (!runId) throw new Error(response.ok ? "trial_run_id_missing" : `trial_http_${response.status}`);
  void response.body?.pipeTo(new WritableStream()).catch(() => undefined);
  return runId;
}
export async function waitTrial(runId: string, signal?: { cancelled: boolean }): Promise<SavedVersionPreviewDetail> {
  for (let n = 0; n < 900; n += 1) {
    try {
      const detail = await getSavedVersionPreview(runId);
      if (TERMINAL.has(detail.status)) return detail;
    } catch { /* the saved run can appear a moment after the stream starts */ }
    if (signal?.cancelled) throw new Error("cancelled");
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
  throw new Error("trial_timeout");
}

/** What one trial concluded, in a line: the conclusion and the first problem written. */
export function trialSummary(detail?: SavedVersionPreviewDetail | null): { conclusion: string | null; text: string } {
  if (!detail) return { conclusion: null, text: "正在读取…" };
  if (!TERMINAL.has(detail.status)) return { conclusion: null, text: "正在试跑…" };
  if (serviceInterrupted(detail.status,detail.error_text)) return {conclusion:null,text:interruptionMessage};
  if (detail.status !== "success") return { conclusion: null, text: "这次没跑成" };
  const view = detail.result_view && detail.result_view.source === "author" ? detail.result_view : null;
  if (view) {
    const first = [...view.fields.map(f => Array.isArray(f.value) ? f.value.join("、") : f.value), ...view.sections.map(s => s.text)].find(v => v && String(v).trim());
    return { conclusion: view.conclusion?.display || null, text: first ? String(first).slice(0, 80) : "没有写出问题" };
  }
  return { conclusion: null, text: (detail.output || "").replace(/\s+/g, " ").slice(0, 80) || "（没有文字结果）" };
}
// The conclusion as shown: a result the platform left for a person reads, and is compared, as 待人工判断
// even when the model had picked an option.
const conclusionOf = (detail?: SavedVersionPreviewDetail | null) =>
  detail?.result_view && detail.result_view.source === "author" ? detail.result_view.conclusion?.display || detail.result_view.conclusion?.value || null : null;

export function TrialRounds({ formDraftId, versionId, skillId, shape, assist, stale, disabled, onAssist, onApplyEdit, onRegenerate, onGoReview, onGoShape, onOpenPicker, register, onRunStarted, decision, revision, rulesHash, onGoRule, shownDetail }: {
  shownDetail?: TrialReadback | null;
  formDraftId: string; versionId: string; skillId: string; shape: AuthorShapeValue | null | undefined; assist: AuthoringAssist;
  stale: boolean; disabled: boolean; decision?: DecisionRules | null; revision?: number; rulesHash?: string | null; onGoRule?: (id:string)=>void;
  onAssist: (next: AuthoringAssist) => void; onApplyEdit: (edit: ReviewEdit) => boolean;
  /** Prepares and generates the current text; resolves with the new version id. */
  onRegenerate: () => Promise<string | null>;
  onGoReview: () => void; onGoShape: () => void; onOpenPicker: () => void;
  /** Hands the page a way to put a newly started trial into the current round. */
  register: (add: (trial: StartedTrial) => void) => void;
  /** A trial this card started itself (a rerun), to be kept as the version's trial. */
  onRunStarted?: (runId: string) => void;
}) {
  const rounds = assist.trial_rounds || [];
  const [exampleRefresh,setExampleRefresh]=useState(0);
  const [roundsSaving,setRoundsSaving]=useState(false);
  const [savedDetails, setDetails] = useState<Record<string, TrialReadback>>({});
  const shownRunId = shownDetail?.run_id;
  const details = useMemo(() => shownDetail ? { ...savedDetails, [shownDetail.run_id]: shownDetail } : savedDetails,
    [savedDetails, shownDetail]);
  const [fixing, setFixing] = useState<string | null>(null);
  const [kind, setKind] = useState<TrialFeedbackKind>("not_a_problem");
  const [text, setText] = useState("");
  const [diagnosis, setDiagnosis] = useState<TrialDiagnosis | null>(null);
  const rerunning=useRef(false);
  const [working, setWorking] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [examples, setExamples] = useState<AuthoringExample[]>([]);
  const [expected, setExpected] = useState<Record<string, string>>({});
  const [exampleResults, setExampleResults] = useState<Record<string, SavedVersionPreviewDetail | "running">>({});
  // While a save is on its way the page's own record is the newest; the server copy catches up after.
  const latest = useRef(rounds);
  const inFlight = useRef(0);
  const saveSeq = useRef(0);
  const saving = useRef<Promise<unknown>>(Promise.resolve());
  if (!inFlight.current) latest.current = rounds;
  const live = useRef({ cancelled: false });
  useEffect(() => () => { live.current.cancelled = true; }, []);

  const current = rounds.length && rounds[rounds.length - 1].version_id === versionId ? rounds[rounds.length - 1] : null;
  const previous = rounds.length ? (current ? rounds[rounds.length - 2] : rounds[rounds.length - 1]) : undefined;
  // What a rerun repeats: this version's round once the description moved on, else the last round before it.
  const baseline = current ? (stale ? current : null) : previous || null;

  /** Saves go out in order and only the newest answer is applied, so an older reply never undoes a newer mark. */
  function persist(next: TrialRound[]) {
    const seq = ++saveSeq.current;
    inFlight.current += 1;setRoundsSaving(true);
    saving.current = saving.current.then(() => saveTrialRounds(formDraftId, next)).then(result => {
      if (seq === saveSeq.current) onAssist(result.assist);
    }).catch(err => setError(formError(err))).finally(() => { inFlight.current -= 1;if(!inFlight.current)setRoundsSaving(false); });
    return saving.current;
  }
  function addRun(trial: StartedTrial, change?: string) {
    const all = latest.current;
    const run: TrialRun = { run_id: trial.runId, label: trial.label || `第 ${(all.at(-1)?.runs.length || 0) + 1} 份`, input: trial.input, verdict: null };
    const last = all.at(-1);
    const next = last && last.version_id === trial.versionId
      ? [...all.slice(0, -1), { ...last, runs: [...last.runs, run] }]
      : [...all, { version_id: trial.versionId, change: change || "", runs: [run] }];
    latest.current = next;
    void persist(next);
  }
  const addRef = useRef(addRun); addRef.current = addRun;
  useEffect(() => { register(trial => addRef.current(trial)); }, [register]);

  // Reads each shown run once it settles; running ones are read again until they finish.
  const shownRuns = [...(previous?.runs || []), ...(current?.runs || [])].map(r => r.run_id);
  useEffect(() => {
    let alive = true;
    const pending = shownRuns.filter(id => !details[id] || !TERMINAL.has(details[id].status));
    if (!pending.length) return;
    const timer = setTimeout(() => void Promise.allSettled(pending.map(id => getSavedVersionPreview(id))).then(results => {
      if (!alive) return;
      setDetails(value => ({ ...value, ...Object.fromEntries(results.flatMap((r, i) => r.status === "fulfilled" ? [[pending[i], r.value]] : [])) }));
    }), Object.keys(details).length ? 2000 : 0);
    return () => { alive = false; clearTimeout(timer); };
  }, [shownRuns.join("|"), details]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    let alive = true;
    if(decision)return;
    void listAuthoringExamples(formDraftId).then(value => { if (alive) setExamples(value.examples); }).catch(() => undefined);
    return () => { alive = false; };
  }, [formDraftId, versionId]);

  function mark(run: TrialRun, verdict: TrialRun["verdict"], feedback?: TrialRun["feedback"], found?: TrialDiagnosis | null) {
    const next = latest.current.map(round => ({ ...round, runs: round.runs.map(r => r.run_id !== run.run_id ? r
      : { ...r, verdict, feedback: feedback === undefined ? r.feedback : feedback,
        diagnosis: found ? { cause: found.cause_label || "", evidence: found.evidence || "" } : found === null ? null : r.diagnosis }) }));
    latest.current = next;
    void persist(next);
  }
  async function askWhy(run: TrialRun) {
    setWorking("diagnose"); setError(null); setDiagnosis(null);
    try {
      const found = await diagnoseTrial(formDraftId, { run_id: run.run_id, kind, text: text.trim() });
      setDiagnosis(found);
      if (found.status === "done") mark(run, "wrong", { kind, text: text.trim() }, found);
      else setError("这次没判断出来，可以重试，也可以直接去 ② 改描述。");
    } catch (err) { setError(formError(err)); }
    finally { setWorking(null); }
  }
  /** Runs the baseline round's materials again on the current version, as a new round to compare. */
  async function rerunRound(change: string, source: TrialRun[] = baseline?.runs || []) {
    if (!source.length || rerunning.current) return;
    rerunning.current=true;
    setWorking("rerun"); setError(null);
    try {
      let version = versionId;
      if (stale) {
        const fresh = await onRegenerate();
        if (!fresh) { return; }
        version = fresh;
      }
      for (const run of source) {
        let runtimeOptions:Record<string,unknown>|undefined;
        if(decision && revision!==undefined){
          const found=await getTrialConditions(formDraftId,{expected_revision:revision,version_id:version,inputs:(run.input.inputs || {}) as Record<string,unknown>,input_files:(run.input.input_files || []) as string[]});
          if(found.matches.some(r=>['queued','running'].includes(r.status))){setError('同条件试跑仍在运行，请等待完成后查看。');return;}
          if(found.matches.length && !window.confirm('已有同条件试跑，可查看或再跑一次核对稳定性。继续再跑一次？'))return;
          runtimeOptions={authoring_trial:{form_draft_id:formDraftId,expected_revision:revision,identity:found.identity}};
        }
        const runId = await startTrialRun(skillId, version, run.input,runtimeOptions);
        // The rerun is this version's trial too: publishing reads it like one started above.
        onRunStarted?.(runId);
        addRef.current({ runId, versionId: version, label: run.label, input: run.input as StartedTrial["input"] }, change);
      }
    } catch (err) { setError(err instanceof Error && err.message.startsWith("trial_") ? "重跑没有开始，请稍后再试。" : formError(err)); }
    finally { setWorking(null); rerunning.current=false; }
  }
  function takeFix(edit: ReviewEdit) {
    if (!onApplyEdit(edit)) { setError("描述已经改过，这条改法对不上了。请去 ② 自己改。"); return; }
    setFixing(null); setDiagnosis(null); setText("");
  }
  async function saveExamples() {
    if (unconfirmedExamples) return;
    setWorking("examples"); setError(null);
    try {
      for (const run of markedRuns) {
        const got = conclusionOf(details[run.run_id]) || "";
        const conclusion = exampleChoices.has(run.run_id) ? expected[run.run_id] : run.verdict === "right" ? got : "";
        // A result without a conclusion (a guide, a letter) is kept by what the author said about it.
        const note = run.verdict === "wrong" ? run.feedback?.text || (conclusion ? "" : "作者认定这次结果不对")
          : conclusion ? "" : `作者认定这次结果是对的：${trialSummary(details[run.run_id]).text}`;
        await saveAuthoringExample(formDraftId, { run_id: run.run_id, label: run.label, input: run.input, conclusion, note });
      }
      setExamples((await listAuthoringExamples(formDraftId)).examples);
    } catch (err) { setError(formError(err)); }
    finally { setWorking(null); }
  }
  async function runExamples() {
    setWorking("examples-run"); setError(null);
    try {
      const started = await Promise.all(examples.map(async example => [example.example_id,
        await startTrialRun(skillId, versionId, example.input as TrialRun["input"])] as const));
      setExampleResults(Object.fromEntries(started.map(([id]) => [id, "running" as const])));
      await Promise.all(started.map(async ([id, runId]) => {
        const detail = await waitTrial(runId, live.current);
        setExampleResults(value => ({ ...value, [id]: detail }));
      }));
    } catch (err) { setError(err instanceof Error && err.message.startsWith("trial_") ? "对照例子没跑起来，请稍后再试。" : formError(err)); }
    finally { setWorking(null); }
  }

  const options = shape?.conclusion?.options || [];
  const markedRuns = (current?.runs || []).filter(r => r.verdict);
  const verdictCount = markedRuns.length;
  const exampleChoices = new Map<string, { value: string; label: string }[]>();
  for (const run of markedRuns) {
    const conclusion = details[run.run_id]?.result_view?.conclusion;
    if (run.verdict === "wrong" && options.length) {
      exampleChoices.set(run.run_id, [...options, "待人工判断"].map(value => ({ value, label: value })));
    } else if (run.verdict === "right" && conclusion?.value && conclusion.display && conclusion.value !== conclusion.display) {
      exampleChoices.set(run.run_id, [
        { value: conclusion.display, label: `平台核验结论：${conclusion.display}` },
        { value: conclusion.value, label: `作者选项：${conclusion.value}` },
      ]);
    }
  }
  const unconfirmedExamples = markedRuns.some(run => !details[run.run_id] || (
    exampleChoices.has(run.run_id) && !exampleChoices.get(run.run_id)?.some(option => option.value === expected[run.run_id])
  ));
  const wrong = (current?.runs || []).filter(r => r.verdict === "wrong");
  const compared = previous && current && current.change !== undefined
    // The latest run of the same material is what the change led to; earlier attempts are superseded.
    ? previous.runs.map(before => ({ before, after: [...current.runs].reverse().find(r => JSON.stringify(r.input) === JSON.stringify(before.input)) })) : [];

  return <Card className="min-w-0" data-testid="trial-rounds"><CardHeader>
    <CardTitle className="text-base">这一轮试跑{rounds.length > 1 ? `（第 ${rounds.length} 轮）` : ""}</CardTitle>
    <p className="text-sm text-muted-foreground">{decision?'对照实际材料核对每一项，有问题时指出原因；核对后可以保存为对照例子。':'挑 2–3 份试跑：一份你认为没问题的，一份有问题的。每份标一下对不对；不对的让助手看看原因。'}</p>
  </CardHeader><CardContent className="min-w-0 space-y-4 text-sm">
    {error && <p role="alert" className="text-danger-fg">{error}</p>}
    {!current?.runs.length && <p className="text-muted-foreground">用上面的面板试跑一份，就会出现在这里。</p>}
    {!decision && compared.length > 0 && <section aria-label="前后对比" className="space-y-2">
      <h3 className="font-medium">改完重跑，前后对比{current?.change ? `：${current.change}` : ""}</h3>
      <div className="overflow-x-auto"><table className="w-full text-xs"><thead><tr className="bg-secondary text-left">
        <th className="px-2 py-1">材料</th><th className="px-2 py-1">上一轮</th><th className="px-2 py-1">这一轮</th><th className="px-2 py-1">变化</th></tr></thead>
        <tbody>{compared.map(({ before, after }) => {
          const a = trialSummary(details[before.run_id]), b = trialSummary(after ? details[after.run_id] : null);
          const change = a.conclusion !== b.conclusion ? "结论变了" : a.text !== b.text ? "摘要内容变了" : "";
          const changed = !!after && !!details[after.run_id] && TERMINAL.has(details[after.run_id].status) && !!change;
          return <tr key={before.run_id} className="border-t border-faint align-top"><td className="px-2 py-1">{before.label}</td>
            <td className="px-2 py-1">{details[before.run_id] ? <RunResultStatusBadge run={details[before.run_id]} /> : "正在读取…"}</td>
            <td className="px-2 py-1">{after ? details[after.run_id] ? <RunResultStatusBadge run={details[after.run_id]} /> : "正在读取…" : "还没重跑"}</td>
            <td className="px-2 py-1">
              {!after ? "—" : changed ? change : TERMINAL.has(details[after.run_id]?.status || "") ? "没变" : "…"}
              {after && <div className="mt-1 space-x-2">
                <a className="text-primary underline" href={`/skill-runs/${encodeURIComponent(before.run_id)}`}>看上次结果</a>
                <a className="text-primary underline" href={shownRunId === after.run_id ? `#${trialResultAnchor(after.run_id)}` : `/skill-runs/${encodeURIComponent(after.run_id)}`}>看这次结果</a>
              </div>}
            </td></tr>;
        })}</tbody></table></div></section>}
    {(current?.runs || []).map(run => {
      const detail=details[run.run_id];
      if(decision && detail?.status === "success" && decisionOf(detail))return <DecisionTrialReview key={run.run_id} formDraftId={formDraftId} revision={revision!} versionId={versionId} run={run} detail={detail}
        disabled={disabled || stale || roundsSaving} onAssist={onAssist} onGoRule={onGoRule!} onExampleSaved={()=>setExampleRefresh(v=>v+1)}/>;
      if(decision)return <article id={`trial-${run.run_id}`} key={run.run_id}><p role="status">{run.label}：{detail && TERMINAL.has(detail.status)?serviceInterrupted(detail.status,detail.error_text)?interruptionMessage:'这次没形成可核对的规则结果，请重新试跑。':'正在读取试跑结果…'}</p>
        {detail && TERMINAL.has(detail.status) && <Button disabled={disabled || stale || !!working} onClick={()=>void rerunRound('原输入重新试跑',[run])}>用原输入重新试跑</Button>}</article>;
      const summary = detail && getRunResultStatus(detail);
      const settled = details[run.run_id] && TERMINAL.has(details[run.run_id].status);
      return <article id={`trial-${run.run_id}`} key={run.run_id} aria-label={`试跑 ${run.label}`} className={`space-y-2 rounded-md border p-3 ${run.verdict === "wrong" ? "border-danger-border" : ""}`}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span className="font-medium">{run.label}</span>
            {shownRunId === run.run_id ? <a href={`#${trialResultAnchor(run.run_id)}`} className="text-primary underline">查看上方结果</a>
              : <>
                {detail && summary ? <><RunResultStatusBadge run={detail} />{summary.detailNote && <span className="text-muted-foreground">{summary.detailNote}</span>}</>
                  : !detail && <span className="text-muted-foreground">正在读取…</span>}
                <a href={`/skill-runs/${encodeURIComponent(run.run_id)}`} className="text-primary underline">查看本次结果</a>
              </>}
          </div>
          <div className="flex items-center gap-2"><span className="text-xs text-muted-foreground">结果对吗？</span>
            <Button size="sm" variant={run.verdict === "right" ? "default" : "outline"} disabled={disabled || !settled}
              onClick={() => mark(run, run.verdict === "right" ? null : "right", null, null)}>对</Button>
            <Button size="sm" variant={run.verdict === "wrong" ? "default" : "outline"} disabled={disabled || !settled}
              onClick={() => { if (run.verdict !== "wrong") mark(run, "wrong"); setFixing(run.run_id); setDiagnosis(null); setKind(run.feedback?.kind || "not_a_problem"); setText(run.feedback?.text || ""); }}>不对</Button></div></div>
        {detail && serviceInterrupted(detail.status,detail.error_text) && <Button disabled={disabled || stale || !!working} onClick={()=>void rerunRound("原输入重新试跑",[run])}>用原输入重新试跑</Button>}
        {run.verdict === "wrong" && run.diagnosis && fixing !== run.run_id && <p className="text-xs text-muted-foreground">助手判断：{run.diagnosis.cause}。{run.diagnosis.evidence}</p>}
        {fixing === run.run_id && <div className="space-y-2 rounded-md bg-secondary p-3">
          <div role="radiogroup" aria-label="哪里不对" className="flex flex-wrap gap-2">
            {FEEDBACK.map(item => <Button key={item.key} size="sm" role="radio" aria-checked={kind === item.key} variant={kind === item.key ? "default" : "outline"}
              onClick={() => setKind(item.key)}>{item.label}</Button>)}</div>
          <label className="block space-y-1 text-xs">正确的应该是<Textarea rows={2} value={text} placeholder="例：疗程只有 4 天，短程用药可以直接停，不算问题。"
            onChange={event => setText(event.target.value)} /></label>
          <div className="flex flex-wrap gap-2">
            <Button size="sm" disabled={disabled || !text.trim() || working === "diagnose"} onClick={() => void askWhy(run)}>{working === "diagnose" ? "助手正在看…" : "让助手看看原因"}</Button>
            <Button size="sm" variant="ghost" onClick={() => { setFixing(null); setDiagnosis(null); }}>收起</Button></div>
          {diagnosis?.status === "done" && <div className="space-y-2 rounded-md border bg-card p-3">
            <p><span className="font-medium">助手判断：{diagnosis.cause_label}</span></p>
            {diagnosis.evidence && <p className="text-xs leading-5">{diagnosis.evidence}</p>}
            {diagnosis.missing && <p className="text-xs text-warning-fg">还缺：{diagnosis.missing}</p>}
            {diagnosis.edit && <div className="space-y-1 rounded-md bg-secondary p-2 text-xs">
              <p className="text-muted-foreground">建议在 ② 的“{sectionTitle(diagnosis.edit.section)}”{diagnosis.edit.op === "append" ? "末尾加一句" : "里改一处"}：</p>
              {diagnosis.edit.op === "replace" && <p><del>{diagnosis.edit.find}</del></p>}
              <p><ins className="no-underline">{diagnosis.edit.text}</ins></p></div>}
            <div className="flex flex-wrap gap-2">
              {diagnosis.edit && <Button size="sm" disabled={disabled} onClick={() => takeFix(diagnosis.edit!)}>照这样改</Button>}
              {diagnosis.cause === "rule_gap" && <Button size="sm" variant="outline" onClick={onGoReview}>我自己改（打开 ②）</Button>}
              {diagnosis.action === "select_basis" && <Button size="sm" variant="outline" onClick={onOpenPicker}>去选依据资料</Button>}
              {diagnosis.action === "edit_shape" && <Button size="sm" variant="outline" onClick={onGoShape}>去改结果样子</Button>}
              {(diagnosis.action === "rerun" || diagnosis.action === "check_material") && <Button size="sm" variant="outline" disabled={!!working} onClick={() => void rerunRound("重跑看看", [run])}>重跑看看</Button>}
              {diagnosis.action === "check_material" && <p className="w-full text-xs">这份材料本身缺内容，或这次没读到相关的页；改描述帮不上。可以重跑看看，或换一份材料。</p>}
              <Button size="sm" variant="ghost" onClick={() => { setDiagnosis(null); }}>不是这个原因</Button></div></div>}
        </div>}
      </article>;
    })}
    {!decision && (baseline?.runs.length || 0) > 0 && <div className="flex flex-wrap items-center gap-3 rounded-md border border-warning-border bg-warning-bg p-3">
      <p className="text-warning-fg">描述改过了，上面的试跑是按改之前跑的。</p>
      <Button size="sm" disabled={disabled || !!working} onClick={() => void rerunRound(wrong.length ? `按试跑改了 ${wrong.length} 处` : "描述改过")}>
        {working === "rerun" ? "正在生成并重跑…" : `用新描述重跑这 ${baseline?.runs.length} 份，前后对比`}</Button></div>}

    {!decision && <section aria-label="对照例子" className="space-y-2 border-t border-faint pt-3">
      <h3 className="font-medium">对照例子</h3>
      <p className="text-xs text-muted-foreground">把你标过对错的试跑存下来，连同你认定的结论。以后改描述或发新版前跑一遍，结论和你认定的不一样就会标出来。</p>
      {!decision && verdictCount > 0 && <div className="space-y-2">
        {markedRuns.filter(run => exampleChoices.has(run.run_id)).map(run => <label key={run.run_id} className="flex flex-wrap items-center gap-2 text-xs">{run.label} 你认定的结论
          <select aria-label={`${run.label} 你认定的结论`} className="h-8 rounded-md border px-2" value={expected[run.run_id] || ""}
            onChange={event => setExpected(value => ({ ...value, [run.run_id]: event.target.value }))}>
            <option value="">请选</option>{exampleChoices.get(run.run_id)?.map(option => <option key={option.value} value={option.value}>{option.label}</option>)}</select></label>)}
        <Button size="sm" variant="outline" disabled={disabled || working === "examples" || unconfirmedExamples}
          onClick={() => void saveExamples()}>{working === "examples" ? "正在保存…" : `存为对照例子（${verdictCount} 份）`}</Button></div>}
      {!decision && examples.length > 0 && <div className="space-y-1">
        {examples.map(example => {
          const result = exampleResults[example.example_id];
          const got = result && result !== "running" ? conclusionOf(result) : null;
          const verdict = !result ? "" : result === "running" ? "正在跑…" : result.status !== "success" ? "没跑成"
            : !example.expected.conclusion || got === null ? "需人工对照" : got === example.expected.conclusion ? "一致" : `不一致（这次是 ${got}）`;
          return <p key={example.example_id} className="flex flex-wrap items-center gap-2 text-xs">
            <span className="font-medium">{example.label}</span><span>你认定：{example.expected.conclusion || example.expected.note}</span>
            {verdict && <span className={verdict.startsWith("不一致") ? "text-danger-fg" : verdict === "一致" ? "text-success-fg" : "text-muted-foreground"}>{verdict}</span>}
            <button type="button" className="underline" disabled={disabled} onClick={() => void archiveAuthoringExample(formDraftId, example.example_id)
              .then(() => setExamples(value => value.filter(e => e.example_id !== example.example_id))).catch(err => setError(formError(err)))}>不要了</button></p>;
        })}
        <Button size="sm" variant="outline" disabled={disabled || stale || working === "examples-run"} onClick={() => void runExamples()}>
          {working === "examples-run" ? "正在跑对照例子…" : `用当前版本跑对照例子（${examples.length} 份）`}</Button></div>}
    </section>}
    {decision && rulesHash && revision!==undefined && <DecisionExamples formDraftId={formDraftId} revision={revision} versionId={versionId} rules={decision} rulesHash={rulesHash}
      refresh={exampleRefresh} disabled={disabled || working!==null} onGoRule={onGoRule!} onRerun={runs=>rerunRound('输入定义有变化，重新读取材料',runs)}/>}
  </CardContent></Card>;
}

/** What the trials say, for the checklist before publishing. */
export function trialChecklist(assist: AuthoringAssist, versionId: string | undefined): string[] {
  const round = (assist.trial_rounds || []).filter(item => item.version_id === versionId).at(-1);
  if (!round?.runs.length) return [];
  const wrong = round.runs.filter(r => r.verdict === "wrong").length;
  return [`${wrong ? "!" : "✓"} 草稿登记了 ${round.runs.length} 次试跑${wrong ? `，${wrong} 份你标了“不对”` : ""}`];
}
