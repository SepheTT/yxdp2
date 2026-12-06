"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import type { WorkspaceBasis, WorkspaceComparisonRow, WorkspaceMarkFacts, WorkspaceReviewChoice, WorkspaceReviewItem,
  WorkspaceReviewLoop, WorkspaceReviewState } from "@/lib/api";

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
const verdictLabels: Record<string, string> = {
  fixed: "已改好", unfixed: "仍未修好", regression: "证实退步", kept: "保持",
  changed: "有变化待核", insufficient: "证据不足", undelivered: "未交付、证据不足",
};
const stateLabels: Record<string, string> = {
  awaiting_trial: "已改待试", awaiting_material: "待补资料再试", manual: "需人工",
  saved: "暂存待你再看", fixed: "已改好", awaiting_write: "待写入要求",
};

function BasisList({ basis, empty = "无法核对逐字出处。" }: { basis: WorkspaceBasis[]; empty?: string }) {
  const originals = basis.filter(source => source.quote);
  return originals.length ? <ul className="space-y-1">{originals.map((source, index) =>
    <li key={source.key + index} className="whitespace-pre-wrap break-words">
      {(source.name || source.page) && <span className="text-muted-foreground">{source.name} {source.page ? `第 ${source.page} 页 ` : ""}</span>}
      {source.material_ref && <span className="text-muted-foreground">{source.material_ref} · </span>}
      {source.quote}
    </li>)}</ul> : <p>{empty}</p>;
}

function Facts({ facts, item }: { facts?: WorkspaceMarkFacts; item?: WorkspaceReviewItem }) {
  const delivery = item?.delivery;
  const display = delivery && delivery.entries.length > 0 && deliveryLabels[delivery.kind];
  return <div className="grid gap-3 rounded-md border bg-muted/30 p-3 text-sm md:grid-cols-3">
    <div className="space-y-1">
      <h4 className="font-medium">当时写的要求</h4>
      {facts?.requirements.length ? facts.requirements.map((rule, index) => <p className="whitespace-pre-wrap break-words" key={index}>
        <span className="text-muted-foreground">{rule.status === "exact" ? "对应原句" : "可能相关"} · </span>{rule.text}
      </p>) : <p>没有可定位到本项的要求。</p>}
    </div>
    <div className="space-y-1">
      <h4 className="font-medium">这次提供的资料</h4>
      {display ? <details>
        <summary>{display} · {delivery.entries.length} 处</summary>
        <ul className="max-h-44 overflow-auto">{delivery.entries.map((entry, index) => <li className="break-words" key={index}>
          {entry.phase && (entry.phase === "first" ? "首次 · " : "补核 · ")}
          {entry.shared && "共同 · "}{entry.label && `${entry.label} · `}
          {entry.page ? `第 ${entry.page} 页` : `第 ${index + 1} 处原文`}
          {entry.ranges?.length ? ` · ${entry.ranges.map(range => range.join("–")).join("、")}` : ""}
        </li>)}</ul>
      </details> : <p>无法核对。</p>}
    </div>
    <div className="space-y-1">
      <h4 className="font-medium">结果引用的原文</h4>
      <BasisList basis={item?.basis || []} empty={item ? "这一项没有引用原文" : undefined} />
    </div>
  </div>;
}

function lines(text: string) {
  return text.split("\n").map(line => line.trim()).filter(Boolean);
}

export function useReviewDraft<T>(id: string | undefined, original: T) {
  const [value, setValue] = useState(original);
  const key = id && `authoring-review:${id}`;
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
  return [value, update] as const;
}

export function ReviewChoice({ facts, saved, disabled, missing, draftId, onSelect }: {
  facts?: WorkspaceMarkFacts; saved?: Omit<WorkspaceReviewChoice, "mark_id">; disabled: boolean;
  missing: boolean; draftId?: string;
  onSelect: (choice: Omit<WorkspaceReviewChoice, "mark_id">, onSaved: () => void) => void;
}) {
  const [draft, setDraft] = useReviewDraft(draftId, {
    itemKey: saved?.item_key ?? "", contains: saved?.expectation?.contains?.join("\n") ?? "",
    excludes: saved?.expectation?.excludes?.join("\n") ?? "", sources: saved?.expectation?.allowed_sources?.join("\n") ?? "",
    match: saved?.expectation?.match?.join("\n") ?? "", coverage: saved?.expectation?.coverage_reviewed ?? false,
    page: String(saved?.expectation?.source_location?.page ?? ""),
    version: saved?.expectation?.source_location?.version_id ?? "",
    section: saved?.expectation?.source_location?.section ?? "",
  });
  const [material, setMaterial] = useReviewDraft(draftId && `${draftId}:materials`, saved?.material_note);
  const { itemKey, contains, excludes, sources, match, coverage, page = "", version = "", section = "" } = draft;
  const item = facts?.items.find(candidate => candidate.key === itemKey) ??
    (!missing && facts?.items.length === 1 ? facts.items[0] : undefined);
  const selectable = !disabled && (!page || (Number.isSafeInteger(Number(page)) && Number(page) > 0)) && (missing || (facts?.items?.length ?? 0) < 2 || Boolean(item));
  function save(route: WorkspaceReviewChoice["route"]) {
    onSelect({ route, item_key: item?.key,
      expectation: { contains: lines(contains), excludes: lines(excludes), allowed_sources: lines(sources),
        match: lines(match), coverage_reviewed: coverage,
        ...(page || version.trim() || section.trim() ? {source_location: {
          page: page ? Number(page) : undefined, version_id: version.trim() || undefined,
          section: section.trim() || undefined,
        }} : {}),
      },
      material_note: route === "materials" && material?.text.trim() ? material : undefined,
    }, () => {
      setDraft(draft, true);
      if (route === "materials") setMaterial(material, true);
    });
  }
  return <div className="space-y-3">
    {Boolean(facts?.items?.length && (missing || facts.items.length > 1)) && <label className="block text-sm">这次核对哪一项
      <select className="ml-2 rounded border bg-background p-1" disabled={disabled} value={itemKey} onChange={event => setDraft({ ...draft, itemKey: event.target.value })}>
        <option value="">{missing ? "整份报告或暂不指定" : "请选择"}</option>
        {facts?.items.map(entry => <option key={entry.key} value={entry.key}>{entry.label}</option>)}
      </select>
    </label>}
    <Facts facts={facts} item={item} />
    <div className="space-y-2">
      <h4 className="font-medium">你希望这条怎么写？</h4>
      <Textarea aria-label="希望结果写出" value={contains} onChange={event => setDraft({ ...draft, contains: event.target.value })}
        disabled={disabled} placeholder="可留空。例：原文没有明示剂型时，写「未标注」。只填要核对的原话，每行一条。" />
      <details className="text-sm">
        <summary>补充核对条件</summary>
        <div className="mt-2 grid gap-2 md:grid-cols-2">
          <label>结果不应出现的原话<Textarea value={excludes} disabled={disabled}
            onChange={event => setDraft({ ...draft, excludes: event.target.value })} /></label>
          <label>结果应引用的原文<Textarea value={sources} disabled={disabled}
            onChange={event => setDraft({ ...draft, sources: event.target.value })} /></label>
          <label>出处页码<input type="number" min={1} step={1} value={page} disabled={disabled}
            className="ml-2 w-20 rounded border px-2" onChange={event => setDraft({ ...draft, page: event.target.value })} /></label>
          <label>出处版本<Textarea value={version} disabled={disabled} maxLength={100}
            onChange={event => setDraft({ ...draft, version: event.target.value })} /></label>
          <label>出处章节<Textarea value={section} disabled={disabled} maxLength={200}
            onChange={event => setDraft({ ...draft, section: event.target.value })} /></label>
          <label>只核对含这些字的句子<Textarea value={match} disabled={disabled}
            onChange={event => setDraft({ ...draft, match: event.target.value })} /></label>
          <label className="flex items-center gap-2"><input type="checkbox" checked={coverage} disabled={disabled}
            onChange={event => setDraft({ ...draft, coverage: event.target.checked })} />我已查阅整份材料，确认这处未明示</label>
        </div>
      </details>
    </div>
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

export function ManualReviewList({ items, citationDowngrades = [], beforeVersion }: {
  items: WorkspaceReviewState[]; citationDowngrades?: WorkspaceComparisonRow[]; beforeVersion?: number | null;
}) {
  return items.length ? <div className="space-y-1">
    <h3 className="font-medium">待人工核对</h3>
    <ul className="list-disc space-y-1 pl-5">{items.map(item => {
      const row = citationDowngrades.find(row => row.key === item.key);
      return <li key={item.key}>{row ? <ComparisonItem row={row} beforeVersion={beforeVersion} /> : <>
        {item.label} · 需人工 · {item.reason}{item.source_version && `（第 ${item.source_version} 版${item.trial_number ? ` · 第 ${item.trial_number} 次试用` : "试用"}${item.trial_purpose === "secondary" ? " · 第二份材料" : ""}）`}
      </>}</li>;
    })}</ul>
  </div> : null;
}

export function ChangedReviewList({ items, beforeVersion, title = "待你核对" }: {
  items: WorkspaceComparisonRow[]; beforeVersion?: number | null; title?: string;
}) {
  return items.length ? <section className="space-y-2" aria-label={title}>
    <h3 className="font-medium">{title}</h3>
    {items.map(row => <ComparisonItem key={row.key} row={row} beforeVersion={beforeVersion} />)}
  </section> : null;
}

export function ReviewSummary({ loop, reviewSent, reviewMessage }: {
  loop: WorkspaceReviewLoop; reviewSent: boolean; reviewMessage?: string;
}) {
  const rows = loop.recheck_rows ?? (loop.comparable ? loop.rows : []);
  const targets = rows.filter(row => row.target);
  const otherRows = rows.filter(row => !row.target);
  const beforeVersion = loop.comparable ? loop.before_version_number : loop.version_number;
  return <Card className="space-y-3 p-5">
    <h2 className="text-lg font-semibold">这一版的情况</h2>
    <p role="status">{reviewSent ? "已交给管理员核对。" : reviewMessage || loop.next_step}</p>
    {loop.version_number && <p className="text-sm text-muted-foreground">工作说明第 {loop.version_number} 版</p>}
    {loop.states.filter(item => item.status !== "manual").map(item => <p key={item.key} className="text-sm">
      {item.label} · {stateLabels[item.status]} · {item.reason}{item.source_version && `（第 ${item.source_version} 版试用）`}
    </p>)}
    <ManualReviewList items={loop.manual_items} citationDowngrades={loop.rows.filter(row => row.citation_downgrade)}
      beforeVersion={loop.before_version_number} />
    <ChangedReviewList items={loop.changed_items || []} beforeVersion={loop.before_version_number} />
    {(loop.comparable || loop.has_feedback) && <div className="space-y-2 border-t pt-2">
      <p>同一材料复核{loop.comparable && ` · ${loop.run_count} / 2 次`}</p>
      <div role="region" aria-label="两次结果对照" className="divide-y rounded border">
        <div className="space-y-2 p-3">
          <h3 className="font-medium">你反馈的这一项</h3>
          {targets.length ? targets.map(row => <ComparisonItem key={row.key} row={row}
            beforeVersion={row.before_version_number ?? beforeVersion}
            sameVersion={row.before_version_number !== undefined && row.before_version_number === loop.version_number} />)
            : <p>改完后用同一份材料再试，这里会显示这一项前后对比</p>}
        </div>
        {otherRows.length > 0 && <div className="space-y-2 p-3">
          <h3 className="font-medium">其他项目有什么变化</h3>
          {otherRows.map(row => <ComparisonItem key={row.key} row={row} beforeVersion={beforeVersion} />)}
        </div>}
      </div>
    </div>}
    {!loop.comparable && loop.run_count > 0 && <p className="text-sm">这次缺少同材料的可核对版本。</p>}
    {loop.limits.map(limit => <p key={limit} className="text-sm text-muted-foreground">{limit}</p>)}
  </Card>;
}

function ComparisonItem({ row, beforeVersion, sameVersion }: {
  row: WorkspaceComparisonRow; beforeVersion?: number | null; sameVersion?: boolean;
}) {
  const pendingTrial = row.before_version_number !== undefined && row.runs.length === 0;
  return <details className="rounded border p-2 text-sm" open={pendingTrial || undefined}>
    <summary>{row.label} · {verdictLabels[row.verdict]}{row.manual && " · 需人工"}{row.missing_runs?.length ? " · 有未交付内容" : ""}</summary>
    <p>{row.reason}</p>
    {Boolean(row.lost_sentences?.length) && <div className="mt-2">
      <h4 className="font-medium">两次都没写出的原句</h4>
      <ul className="list-disc pl-5">{row.lost_sentences?.map(sentence => <li key={sentence}>{sentence}</li>)}</ul>
    </div>}
    <div className="mt-2 grid gap-3 md:grid-cols-3">
      <div><h4 className="font-medium">{beforeVersion ? `第 ${beforeVersion} 版试用` : "上一次"}</h4>
        <p className="whitespace-pre-wrap break-words">{row.before?.value}</p><BasisList basis={row.before?.basis || []} /></div>
      {!pendingTrial && Array.from({length: Math.max(2, row.runs.length)}, (_, index) => <div key={index}>
        <h4 className="font-medium">{index === 0 && !sameVersion ? "新版试用" : "同材料再试"}</h4>
        <p className="whitespace-pre-wrap break-words">{index >= row.runs.length ? "待试" : row.missing_runs?.includes(index + 1)
          ? "未交付、证据不足" : row.runs[index]?.value}</p>
        {index < row.runs.length && <BasisList basis={row.runs[index]?.basis || []} />}
      </div>)}
    </div>
  </details>;
}
