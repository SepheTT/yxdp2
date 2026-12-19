"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { plainText } from "./workspace-text";
import type { WorkspaceBasis, WorkspaceComparisonRow, WorkspaceMarkFacts, WorkspaceRecheckChoice,
  WorkspaceReviewChoice, WorkspaceReviewColumn, WorkspaceReviewItem, WorkspaceReviewLoop } from "@/lib/api";

const routeLabels = {
  requirements: "我要补充或修改要求",
  execution: "要求已写清，这次没做到",
  materials: "我想核对或补充资料",
  saved: "暂时说不准，先保存",
} as const;
const materialLabels = {
  change: "要换哪份资料",
  missing: "缺哪份原件",
  scope: "还要让它看哪些部分",
} as const;
const deliveryLabels: Record<string, string> = {
  packet_v1: "这一项收到的资料",
  packet_v2: "这次作答收到的资料",
  one_shot: "本组共同收到的资料和本项资料",
  checker: "本组共同收到的资料",
  ledger: "这条记录和对应章节",
  object: "这个对象收到的资料",
  whole_run: "这次试用共同收到的资料",
  writing: "写这段内容时收到的资料",
  document: "这次收到的原文范围",
  workflow_step: "这一步收到的资料",
};
// A cited original can be a whole record document; longer ones start folded so the same document
// is not spread across the page once per sentence.
const INLINE_QUOTE_CHARS = 120;
function BasisList({ basis, empty }: { basis: WorkspaceBasis[]; empty?: string }) {
  const originals = basis.filter(source => source.quote);
  if (!originals.length) return empty ? <p>{empty}</p> : null;
  return <ul className="space-y-1">{originals.map((source, index) => {
    const label = [source.name, source.page ? `第 ${source.page} 页` : "", source.material_ref].filter(Boolean).join(" ");
    return <li key={source.key + index} className="whitespace-pre-wrap break-words">
      {source.quote.length <= INLINE_QUOTE_CHARS ? <>
        {label && <span className="text-muted-foreground">{label} · </span>}{source.quote}
      </> : <details>
        <summary className="cursor-pointer text-primary">查看原文{label ? `（${label}）` : ""}</summary>
        <div className="max-h-60 overflow-auto">{source.quote}</div>
      </details>}
    </li>;
  })}</ul>;
}

function Facts({ facts, item }: { facts?: WorkspaceMarkFacts; item?: WorkspaceReviewItem }) {
  const rules = facts?.requirements || [];
  const name = item?.item_name || item?.label;
  const primary = rules.filter(rule => name ? rule.text.includes(name) : rule.status === "exact");
  const rest = rules.filter(rule => !primary.includes(rule));
  const delivery = item?.delivery;
  const excerpts = delivery?.entries.filter(entry => entry.excerpt?.trim()) || [];
  return <div className="grid gap-3 rounded-md border bg-muted/30 p-3 text-sm md:grid-cols-3">
    <div className="space-y-1">
      <h4 className="font-medium">当时写的要求</h4>
      {primary.map(rule => <p className="whitespace-pre-wrap break-words" key={rule.text}>{plainText(rule.text)}</p>)}
      {rest.length > 0 && <details>
        <summary>其余要求（{rest.length} 句）</summary>
        {rest.map(rule => <p className="whitespace-pre-wrap break-words" key={rule.text}>{plainText(rule.text)}</p>)}
      </details>}
      {rules.length === 0 && <p>没有可定位的要求。</p>}
    </div>
    <div className="space-y-1">
      <h4 className="font-medium">这次提供的资料</h4>
      {excerpts.length ? <details open>
        <summary>{deliveryLabels[delivery?.kind || ""] || "收到的原文片段"}</summary>
        <ul className="max-h-44 space-y-1 overflow-auto">{excerpts.map((entry, index) => <li className="break-words" key={index}>
          {(entry.label || entry.page) && <span className="text-muted-foreground">
            {entry.label}{entry.page ? ` 第 ${entry.page} 页` : ""} · </span>}
          {entry.excerpt}
        </li>)}</ul>
      </details> : <p>可点结果里的出处查看原文。</p>}
    </div>
    <div className="space-y-1">
      <h4 className="font-medium">结果引用的原文</h4>
      {item?.basis_scope === "row" && <p className="text-muted-foreground">本行引用，未逐项对应</p>}
      <BasisList basis={item?.basis || []} empty={item ? "这一项没有标出处。" : undefined} />
    </div>
  </div>;
}

export function useReviewDraft<T>(id: string | undefined, original: T) {
  const [value, setValue] = useState(original);
  const key = id && `authoring-review:${id}`;
  const current = useRef(key);
  current.current = key;
  useEffect(() => {
    try {
      const stored = key && window.sessionStorage.getItem(key);
      setValue(stored ? JSON.parse(stored) as T : original);
    } catch {
      setValue(original);
    }
    // Only switch drafts when the owning result or mark changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  function update(next: T, committed = false) {
    setValue(next);
    if (!key) return;
    try {
      if (committed) window.sessionStorage.removeItem(key);
      else window.sessionStorage.setItem(key, JSON.stringify(next));
    } catch {
      // Text stays open if browser storage is disabled.
    }
  }
  // Clear a submitted draft by its own id; the page keeps whatever draft is open now.
  function discard(submitted: string | undefined, cleared: T) {
    const target = submitted && `authoring-review:${submitted}`;
    if (!target) return;
    try { window.sessionStorage.removeItem(target); } catch { /* storage disabled */ }
    if (current.current === target) setValue(cleared);
  }
  return [value, update, discard] as const;
}

// Feedback written as "项目名：……" names its item; preselect it only when exactly one item has that name.
export function itemFromFeedback(text: string | undefined, items: WorkspaceReviewItem[] = []) {
  const name = text?.match(/^\s*([^：:\n]+?)\s*[：:]/)?.[1];
  const matches = name ? items.filter(item => (item.item_name || item.label) === name) : [];
  return matches.length === 1 ? matches[0].key ?? "" : "";
}

export function ReviewChoice({ facts, saved, disabled, missing, draftId, feedbackText, onSelect, onItem }: {
  facts?: WorkspaceMarkFacts; saved?: Omit<WorkspaceReviewChoice, "mark_id">; disabled: boolean;
  missing: boolean; draftId?: string; feedbackText?: string;
  onSelect: (choice: Omit<WorkspaceReviewChoice, "mark_id">, onSaved: () => void) => void;
  onItem?: (label?: string) => void;
}) {
  const [itemKey, setItemKey] = useReviewDraft(draftId, saved ? saved.item_key ?? "" : itemFromFeedback(feedbackText, facts?.items));
  const [material, setMaterial] = useReviewDraft(draftId && `${draftId}:materials`, saved?.material_note);
  const item = facts?.items.find(candidate => candidate.key === itemKey) ??
    (!missing && facts?.items.length === 1 ? facts.items[0] : undefined);
  const itemName = item?.item_name || item?.label;
  useEffect(() => { onItem?.(itemName); }, [itemName, onItem]);
  const selectable = !disabled && (missing || (facts?.items?.length ?? 0) < 2 || Boolean(item));
  function save(route: WorkspaceReviewChoice["route"]) {
    onSelect({ route, item_key: item?.key,
      material_note: route === "materials" && material?.text.trim() ? material : undefined,
    }, () => {
      setItemKey(itemKey, true);
      if (route === "materials") setMaterial(material, true);
    });
  }
  return <div className="space-y-3">
    {Boolean(facts?.items?.length && (missing || facts.items.length > 1)) && <label className="block text-sm">这次核对哪一项
      <select className="ml-2 rounded border bg-background p-1" disabled={disabled} value={itemKey} onChange={event => setItemKey(event.target.value)}>
        <option value="">{missing ? "整份报告或暂不指定" : "请选择"}</option>
        {facts?.items.map(entry => <option key={entry.key} value={entry.key}>{entry.label}</option>)}
      </select>
    </label>}
    <Facts facts={facts} item={item} />
    <div className="flex flex-wrap gap-2">
      {Object.entries(routeLabels).map(([route, label]) => <Button key={route} type="button"
        variant={route === saved?.route ? "default" : "outline"}
        disabled={!selectable} onClick={() => save(route as WorkspaceReviewChoice["route"])}>{label}</Button>)}
    </div>
    {saved?.route === "materials" && <div className="space-y-2 rounded-md border p-3">
      <div className="flex flex-wrap gap-2">
        {(Object.keys(materialLabels) as (keyof typeof materialLabels)[]).map(action =>
          <Button key={action} type="button" variant="outline" size="sm" disabled={disabled}
            aria-pressed={material?.action === action}
            onClick={() => setMaterial({action, text: material?.text ?? ""})}>{materialLabels[action]}</Button>)}
      </div>
      {material && <>
        <Textarea aria-label={materialLabels[material.action]} disabled={disabled} maxLength={2000} value={material.text}
          onChange={event => setMaterial({...material, text: event.target.value})} />
        <Button variant="outline" disabled={!selectable || !material.text.trim()} onClick={() => save("materials")}>保存资料核对事项</Button>
      </>}
    </div>}
  </div>;
}

const choiceLabels = {
  fixed: "改好了",
  unfixed: "没改好",
  undecided: "先不定",
} as const;

// What the administrator reads about the author's own check of a fed-back item.
const authorChoiceText = {
  fixed: "作者看过：改好了",
  unfixed: "作者看过：没改好",
  undecided: "作者还没判断",
} as const;

const reasonLabels = {
  execution: routeLabels.execution,
} as const;

const resetLabels = {
  result: "复跑后这一项的结果变了，之前的选择已清空，请重新看一下。",
  feedback: "这一项有新的反馈，之前的选择已清空，请重新看一下。",
} as const;

// Trials are numbered across the whole draft; a draft version number would read like the published version.
function trialLabel(trial: {trial_number?: number | null}) {
  return trial.trial_number ? `第 ${trial.trial_number} 次试跑` : "试跑";
}

function changeText(row: WorkspaceComparisonRow) {
  const text = comparisonText(row);
  return row.paired_by_order ? `${text} · 按行顺序对应` : text;
}

function comparisonText(row: WorkspaceComparisonRow) {
  if (!row.runs.length && listGap(row)) return "名单有项目要核对";
  if (!row.runs.length) return row.no_complete_result ? "新版在这份材料上没有完整结果" : "等待再跑一次";
  if (row.pairing_changed && !row.before?.result) return "改前结果没有可对应的项";
  const missing = row.pairing_changed || [...row.runs, ...row.other_runs].some(run => !run.result);
  const differences = [
    row.result_changed && "结果变了",
    row.source_changed && (row.row_source_changed ? "本行出处变了" : "出处变了"),
    missing && "这一项在新版里找不到对应",
  ].filter(Boolean);
  if (row.row_sources_unbound && !row.source_changed && !missing) {
    const result = row.result_changed ? "结果变了" : "结果没变";
    return row.row_source_changed ? `${result}；本次未逐项对应` : `${result}，本行出处没变；本次未逐项对应`;
  }
  if (differences.length) return differences.join(" · ");
  return row.row_source_changed ? "结果没变" : "结果和出处都没变";
}

function ComparisonColumn({ trial, title, includeRowSources, feedbackUnits = [] }: {
  trial: WorkspaceReviewColumn; title: string; includeRowSources: boolean; feedbackUnits?: string[];
}) {
  const result = trial.result;
  return <div className="min-w-0 space-y-2 rounded-md bg-muted/30 p-3" data-run-id={trial.run_id}>
    <div>
      <h4 className="font-medium">{title}</h4>
      <p className="text-muted-foreground">{trialLabel(trial)}</p>
    </div>
    {trial.section_fallback && <p className="text-muted-foreground">下面是新版这一节的内容。</p>}
    {!result ? <p>{title === "改前" ? "没有可对应的结果。" : "这一项在新版里找不到对应。"}</p>
      : result.claims?.length ? <ul className="divide-y">
        {result.claims.map((claim, index) => {
          const anchored = claim.unit_id && (claim.unit_id === trial.matched_unit_id || feedbackUnits.includes(claim.unit_id));
          return <li key={index} title={anchored ? title === "改前" ? "反馈对应的原段" : "与原段对应的位置" : undefined}
            className={anchored ? "space-y-1 border-l-2 border-primary/40 px-2 py-2" : "space-y-1 py-2"}>
            <p className="whitespace-pre-wrap break-words">{claim.text}</p>
            <div className="border-l pl-2 text-muted-foreground"><BasisList basis={claim.basis} /></div>
          </li>;
        })}
      </ul> : <>
        <p className="whitespace-pre-wrap break-words">{result.value || "结果为空。"}</p>
        <div className="space-y-1 border-t pt-2 text-muted-foreground">
          <p className="font-medium">{result.basis_scope === "row" ? "本行引用，未逐项对应" : "引用原文"}</p>
          <BasisList basis={result.basis} empty="这一项没有标出处。" />
        </div>
        {includeRowSources && result.basis_scope !== "row" && result.row_basis && <div className="space-y-1 border-t pt-2 text-muted-foreground">
          <p className="font-medium">本行全部引用</p>
          <BasisList basis={result.row_basis} />
        </div>}
      </>}
  </div>;
}

function ComparisonItem({ row, onChoose, disabled }: {
  row: WorkspaceComparisonRow; onChoose?: (value: WorkspaceRecheckChoice) => void; disabled?: boolean;
}) {
  const hasFeedback = row.feedback.length > 0;
  const choosing = Boolean(onChoose && row.runs.length > 0);
  const includeRowSources = row.source_changed && row.row_source_changed;
  const choice = row.choice === "seen" || !row.choice ? "undecided" : row.choice;
  const showExecutionReason = row.review_reasons.includes("execution") && !row.feedback.some(entry => entry.route === "execution");
  const save = (choice: WorkspaceRecheckChoice["choice"]) =>
    onChoose?.({key: row.key, evidence_digest: row.evidence_digest, choice});
  return <article className="space-y-3 rounded-md border p-3 text-sm" aria-label={row.label}>
    <header className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <h3 className="font-medium">{row.label}</h3>
      <p className="text-muted-foreground">{changeText(row)}</p>
    </header>
    {showExecutionReason && <p>{reasonLabels.execution}</p>}
    {row.name_list_gaps?.map(gap => <div key={gap.trial_number} role="note" className="space-y-1">
      {gap.uncovered.length > 0 && <p>{`${trialLabel(gap)}：名单里的${gap.uncovered.join("、")}在病历中查到了，`
        + `但「${gap.section_title}」里未能按编号确认逐项评价，请人工核对这一节是否写到。`}</p>}
      {gap.undelivered.length > 0 && <p>{`${trialLabel(gap)}：名单里的${gap.undelivered.join("、")}在病历中查到了，`
        + `但相关原文没有送到「${gap.section_title}」的写作材料里，请人工核对。`}</p>}
    </div>)}
    {onChoose && row.choice_reset && <p role="note">{resetLabels[row.choice_reset]}</p>}
    {hasFeedback && !choosing && <p className="font-medium">{authorChoiceText[choice]}</p>}
    {hasFeedback && <ul className="space-y-2">
      {row.feedback.map(entry => <li key={entry.mark_id}>
        <p className="text-muted-foreground">{trialLabel(entry)}的反馈{entry.route && ` · ${routeLabels[entry.route]}`}</p>
        <p className="whitespace-pre-wrap break-words">{entry.text}</p>
        {entry.material_note && <p className="whitespace-pre-wrap break-words">
          <span className="text-muted-foreground">{materialLabels[entry.material_note.action]} </span>{entry.material_note.text}
        </p>}
        {entry.result && (row.feedback.length > 1 || !row.before) && <details className="space-y-1">
          <summary>反馈对应的原段与出处</summary>
          {entry.result.claims?.length ? entry.result.claims.map((claim, index) => <div key={index}>
            <p className="whitespace-pre-wrap break-words">{claim.text}</p>
            <BasisList basis={claim.basis} />
          </div>) : <><p className="whitespace-pre-wrap break-words">{entry.result.value}</p><BasisList basis={entry.result.basis} /></>}
        </details>}
      </li>)}
    </ul>}
    <div className={row.runs.length > 1 ? "grid grid-cols-3 gap-3" : "grid grid-cols-2 gap-3"}>
      {row.before && <ComparisonColumn trial={row.before} title={!row.runs.length && listGap(row) ? "这次试跑" : "改前"}
        includeRowSources={includeRowSources}
        feedbackUnits={row.feedback.flatMap(entry => entry.unit_id && entry.run_id === row.before?.run_id ? [entry.unit_id] : [])} />}
      {row.runs.map((run, index) => <ComparisonColumn key={run.run_id} trial={run}
        includeRowSources={includeRowSources} title={run.trial_purpose === "repeat" || index > 0 ? "同份复跑" : "新版本次"} />)}
    </div>
    {row.other_runs.length > 0 && <details className="space-y-2">
      <summary>其他有变化的复跑（{row.other_runs.length} 次）</summary>
      <div className="grid grid-cols-2 gap-3">{row.other_runs.map(run =>
        <ComparisonColumn key={run.run_id} trial={run} title="同份复跑" includeRowSources={includeRowSources} />)}</div>
    </details>}
    {choosing && (hasFeedback
      ? <div role="group" aria-label={`核对 ${row.label}`} className="flex flex-wrap gap-2">
        {(Object.keys(choiceLabels) as (keyof typeof choiceLabels)[]).map(option => {
          const selected = choice === option;
          return <Button key={option} type="button" variant={selected ? "default" : "outline"} size="sm"
            aria-pressed={selected} disabled={disabled} onClick={() => { if (!selected) save(option); }}>
            {option === "unfixed" ? "没改好，交给管理员看" : choiceLabels[option]}</Button>;
        })}
      </div>
      : <Button type="button" variant="outline" size="sm" disabled={disabled} aria-pressed={row.choice === "seen"}
        onClick={() => save(row.choice === "seen" ? "undecided" : "seen")}>
        {row.choice === "seen" ? "撤回看过" : "看过，没问题"}
      </Button>)}
  </article>;
}

// Name-list gaps stay in view: they are what the administrator must check, not mere changes.
function listGap(row: WorkspaceComparisonRow) {
  return row.feedback.length === 0 && row.review_reasons.includes("name_list");
}

export function ReviewChecklist({ items, title = "交给管理员时要看的地方" }: { items: WorkspaceComparisonRow[]; title?: string }) {
  const feedback = items.filter(row => row.feedback.length > 0);
  const listGaps = items.filter(listGap);
  const other = items.filter(row => row.feedback.length === 0 && !listGap(row));
  return <section className="space-y-3" aria-label={title}>
    <h3 className="font-medium">{title}</h3>
    {feedback.length > 0 && <section className="space-y-2" aria-label="作者要核对或先不定">
      {feedback.map(row => <ComparisonItem key={row.key} row={row} />)}
    </section>}
    {listGaps.length > 0 && <section className="space-y-2" aria-label="名单逐项评价要核对">
      {listGaps.map(row => <ComparisonItem key={row.key} row={row} />)}
    </section>}
    {other.length > 0 && <details className="space-y-2">
      <summary>其他有变化的项目（{other.length} 项）</summary>
      {other.map(row => <ComparisonItem key={row.key} row={row} />)}
    </details>}
    {items.length === 0 && <p className="text-sm text-muted-foreground">没有需要管理员额外核对的项目。</p>}
  </section>;
}

export function ReviewSummary({ loop, message, checklist, onChoose, onRepeat, submit, disabled, repeatDisabled }: {
  loop: WorkspaceReviewLoop; message?: string; checklist?: {title: string; items: WorkspaceComparisonRow[]};
  submit?: ReactNode; disabled?: boolean; repeatDisabled?: boolean;
  onChoose?: (value: WorkspaceRecheckChoice) => void; onRepeat?: () => void;
}) {
  const targets = loop.recheck_rows.filter(row => row.feedback.length > 0);
  const listGaps = loop.recheck_rows.filter(listGap);
  const other = loop.recheck_rows.filter(row => row.feedback.length === 0 && !listGap(row));
  return <Card className="space-y-3 p-5">
    <h2 className="text-lg font-semibold">这一版的情况</h2>
    <p role="status">{message || loop.next_step}</p>
    {loop.legacy_notice && <p className="text-sm text-muted-foreground">{loop.legacy_notice}</p>}
    {loop.limits.map(limit => <p key={limit} className="text-sm text-muted-foreground">{limit}</p>)}
    {checklist ? <ReviewChecklist {...checklist} /> : <>
      {targets.length > 0 && <section className="space-y-2" aria-label="你反馈的项目">
        <h3 className="font-medium">你反馈的项目</h3>
        {targets.map(row => <ComparisonItem key={row.key} row={row} onChoose={onChoose} disabled={disabled} />)}
        {submit}
      </section>}
      {listGaps.length > 0 && <section className="space-y-2" aria-label="名单逐项评价要核对">
        {listGaps.map(row => <ComparisonItem key={row.key} row={row} onChoose={onChoose} disabled={disabled} />)}
      </section>}
      {other.length > 0 && <details className="space-y-2">
        <summary>其他有变化的项目（{other.length} 项）</summary>
        {other.map(row => <ComparisonItem key={row.key} row={row} onChoose={onChoose} disabled={disabled} />)}
      </details>}
    </>}
    {onRepeat && <Button type="button" variant="outline" disabled={repeatDisabled} onClick={onRepeat}>同一份再跑一次</Button>}
  </Card>;
}
