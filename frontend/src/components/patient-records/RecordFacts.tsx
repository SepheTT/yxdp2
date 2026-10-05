"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  getPatientRecordFactsSummary, getPatientRecordProgress, listPatientRecordFacts,
  type PatientRecordDimension, type PatientRecordFact, type PatientRecordFactSource,
  type PatientRecordFactsSummary, type PatientRecordDocumentStructure,
} from "@/lib/api";
import { patientRecordError } from "@/lib/patient-records";

const DIMENSIONS: { key: PatientRecordDimension; label: string }[] = [
  { key: "basic_info", label: "基本信息" },
  { key: "diagnosis", label: "诊断" },
  { key: "medication_order", label: "医嘱／用药" },
  { key: "lab_result", label: "检验" },
  { key: "exam_report", label: "检查报告" },
  { key: "vital_sign", label: "生命体征" },
  { key: "procedure", label: "手术／操作" },
  { key: "billing", label: "费用" },
];

const COLUMNS: Record<Exclude<PatientRecordDimension, "lab_result">, { key: string; label: string }[]> = {
  basic_info: [{ key: "date", label: "时间" }, { key: "name", label: "项目" }, { key: "value", label: "原值" }],
  diagnosis: [
    { key: "name", label: "诊断原文" }, { key: "code", label: "编码" },
    { key: "category", label: "类别" }, { key: "assertion", label: "原文属性" },
  ],
  medication_order: [
    { key: "start_time", label: "开始时间" }, { key: "stop_time", label: "结束时间" },
    { key: "name", label: "原文名称" }, { key: "dose", label: "剂量" },
    { key: "unit", label: "单位" }, { key: "route", label: "途径" },
    { key: "frequency", label: "频次" }, { key: "order_type", label: "长期／临时" },
  ],
  exam_report: [
    { key: "time", label: "时间" }, { key: "name", label: "检查" },
    { key: "findings", label: "所见原文" }, { key: "conclusion", label: "结论原文" },
  ],
  vital_sign: [
    { key: "time", label: "时间" }, { key: "name", label: "项目" },
    { key: "value", label: "原值" }, { key: "unit", label: "单位" },
  ],
  procedure: [
    { key: "date", label: "时间" }, { key: "name", label: "手术／操作" },
    { key: "details", label: "记录原文" },
  ],
  billing: [
    { key: "date", label: "时间" }, { key: "name", label: "项目" },
    { key: "code", label: "编码" }, { key: "quantity", label: "数量" },
    { key: "unit_price", label: "单价" }, { key: "amount", label: "金额" },
  ],
};

function SourceLinks({ sources, onLocate }: {
  sources: PatientRecordFactSource[];
  onLocate: (source: PatientRecordFactSource) => void;
}) {
  const first = sources[0];
  if (!first) return <span className="text-muted-foreground">出处暂不可用</span>;
  const link = (source: PatientRecordFactSource, index: number) => (
    <button key={source.source_id || `${source.page_no}-${index}`} type="button"
      onClick={() => onLocate(source)}
      className="rounded text-left text-primary underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
      第 {source.page_no} 页{!source.can_highlight ? " · 只能定位到页" : ""}
    </button>
  );
  return (
    <div className="space-y-1 text-sm">
      {sources.some((source) => source.scan_origin) ? (
        <p className="text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</p>
      ) : null}
      {sources.some((source) => source.page_handwriting_signal) ? (
        <p className="text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</p>
      ) : null}
      {link(first, 0)}
      {sources.length > 1 ? (
        <details>
          <summary className="cursor-pointer text-muted-foreground">查看全部 {sources.length} 处来源</summary>
          <ul className="space-y-1 pt-1">
            {sources.map((source, index) => <li key={source.source_id || index}>{link(source, index)}</li>)}
          </ul>
        </details>
      ) : null}
    </div>
  );
}

function ReviewNote({ fact }: { fact: PatientRecordFact }) {
  return fact.quality === "needs_review"
    ? <span className="ml-2 text-xs text-amber-700 dark:text-amber-300">待核对</span>
    : null;
}

function FactTable({ dimension, items, onLocate }: {
  dimension: Exclude<PatientRecordDimension, "lab_result">;
  items: PatientRecordFact[]; onLocate: (source: PatientRecordFactSource) => void;
}) {
  const columns = COLUMNS[dimension];
  return (
    <div role="region" aria-label={`${DIMENSIONS.find((item) => item.key === dimension)!.label}表格`}
      tabIndex={0} className="overflow-x-auto rounded-lg border border-border focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
      <table className="w-full min-w-[760px] text-left text-sm">
        <thead className="bg-muted text-muted-foreground">
          <tr>{columns.map((column) => <th key={column.key} scope="col" className="px-3 py-2 font-medium">{column.label}</th>)}
            <th scope="col" className="px-3 py-2 font-medium">出处</th></tr>
        </thead>
        <tbody className="divide-y divide-border">
          {items.map((fact, index) => (
            <tr key={`${fact.fact_id}-${index}`} className="align-top">
              {columns.map((column) => <td key={column.key} className="max-w-[22rem] break-words px-3 py-3">
                {fact.fields[column.key] || <span className="text-muted-foreground">—</span>}
                {column.key === "name" ? <><ReviewNote fact={fact} />
                  {dimension === "medication_order" && fact.combination_unclear ? (
                    <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
                      ⚠ 组合关系不明确，请查看医嘱原件。
                    </p>
                  ) : null}</> : null}
              </td>)}
              <td className="whitespace-nowrap px-3 py-3"><SourceLinks sources={fact.sources} onLocate={onLocate} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function LabTable({ items, onLocate }: {
  items: PatientRecordFact[]; onLocate: (source: PatientRecordFactSource) => void;
}) {
  const timeKey = (item: PatientRecordFact) => item.timeline?.unknown_time
    ? "unknown" : item.timeline?.time || item.fields.sampling_time || item.fields.report_time || "unknown";
  const timeGroups = new Map<string, Set<string>>();
  for (const item of items) {
    const key = timeKey(item);
    const labels = timeGroups.get(key) || new Set<string>();
    labels.add(key === "unknown" ? "时间不明" : item.fields.sampling_time || item.fields.report_time || "时间不明");
    timeGroups.set(key, labels);
  }
  const times = [...timeGroups.entries()].sort(([left], [right]) =>
    left === "unknown" ? 1 : right === "unknown" ? -1 : left.localeCompare(right),
  );
  const groups = new Map<string, { name: string; unit: string | null; items: PatientRecordFact[] }>();
  for (const [index, item] of items.entries()) {
    const name = item.fields.name || "未命名项目";
    const unit = item.fields.unit || null;
    const key = unit ? JSON.stringify([name, unit]) : JSON.stringify([name, null, index]);
    const group = groups.get(key) || { name, unit, items: [] };
    group.items.push(item);
    groups.set(key, group);
  }
  return (
    <div role="region" aria-label="检验时间表格" tabIndex={0}
      className="overflow-x-auto rounded-lg border border-border focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
      <table className="w-full min-w-[600px] text-left text-sm">
        <thead className="bg-muted text-muted-foreground"><tr>
          <th scope="col" className="sticky left-0 min-w-44 bg-muted px-3 py-2 font-medium">项目 · 单位</th>
          {times.map(([key, labels]) => <th key={key} scope="col" className="min-w-48 px-3 py-2 font-medium">
            {[...labels].join(" / ")}
          </th>)}
        </tr></thead>
        <tbody className="divide-y divide-border">
          {[...groups.entries()].map(([groupKey, group]) => <tr key={groupKey} className="align-top">
            <th scope="row" className="sticky left-0 bg-background px-3 py-3 text-left font-medium">
              {group.name}{group.unit ? ` · ${group.unit}` : ""}
            </th>
            {times.map(([time]) => <td key={time} className="px-3 py-3">
              <div className="space-y-3">{group.items.filter((item) =>
                timeKey(item) === time,
              ).map((item, index) => <div key={`${item.fact_id}-${index}`} className="space-y-1">
                <div>{item.fields.result}{item.fields.unit ? ` ${item.fields.unit}` : ""}
                  {item.fields.abnormal_flag ? ` ${item.fields.abnormal_flag}` : ""}
                  {time === "unknown" && (item.fields.sampling_time || item.fields.report_time) ? (
                    <span className="block text-xs text-muted-foreground">
                      原文时间：{item.fields.sampling_time || item.fields.report_time}
                    </span>
                  ) : null}
                  {item.fields.reference_range ? <span className="block text-xs text-muted-foreground">
                    参考范围：{item.fields.reference_range}</span> : null}
                  <ReviewNote fact={item} />
                </div>
                <SourceLinks sources={item.sources} onLocate={onLocate} />
              </div>)}</div>
            </td>)}
          </tr>)}
        </tbody>
      </table>
    </div>
  );
}

export function RecordFacts({ versionId, onLocate, onPage }: {
  versionId: string;
  onLocate: (source: PatientRecordFactSource) => void;
  onPage: (page: number) => void;
}) {
  const [dimension, setDimension] = useState<PatientRecordDimension>("basic_info");
  const [summary, setSummary] = useState<PatientRecordFactsSummary | null>(null);
  const [structureStatus, setStructureStatus] = useState<PatientRecordDocumentStructure['status'] | null>(null);
  const [items, setItems] = useState<PatientRecordFact[] | null>(null);
  const [nameFilter, setNameFilter] = useState("");
  const [reviewOnly, setReviewOnly] = useState(false);
  const [error, setError] = useState("");
  const [listError, setListError] = useState("");
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    let active = true;
    void getPatientRecordFactsSummary(versionId)
      .then((value) => { if (active) { setSummary(value); setError(""); } })
      .catch((reason) => { if (active) setError(patientRecordError(reason)); });
    void getPatientRecordProgress(versionId)
      .then((value) => { if (active) setStructureStatus(value.document_structure?.status ?? null); })
      .catch(() => { if (active) setStructureStatus(null); });
    return () => { active = false; };
  }, [versionId, refresh]);
  useEffect(() => {
    if (!summary || summary.has_published || summary.facts.status === "failed" || structureStatus === "failed") return;
    const timer = window.setInterval(() => setRefresh((value) => value + 1), 2500);
    return () => window.clearInterval(timer);
  }, [summary, structureStatus]);
  useEffect(() => {
    if (!summary?.has_published) { setItems(null); return; }
    let active = true;
    setItems(null);
    setListError("");
    async function loadAll() {
      const result: PatientRecordFact[] = [];
      for (let page = 1; ; page++) {
        const batch = await listPatientRecordFacts(versionId, dimension, page);
        result.push(...batch.items);
        if (result.length >= batch.total || batch.items.length === 0) return result;
      }
    }
    void loadAll()
      .then((value) => { if (active) setItems(value); })
      .catch((reason) => { if (active) setListError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, dimension, summary?.has_published, refresh]);

  const label = DIMENSIONS.find((item) => item.key === dimension)!.label;
  const shown = (items || []).filter((item) =>
    (dimension !== "lab_result" || !reviewOnly || item.quality === "needs_review") &&
    (dimension !== "lab_result" || item.fields.name?.toLocaleLowerCase().includes(nameFilter.toLocaleLowerCase())),
  );
  const stage = summary?.facts;
  const failures = summary?.failures || [];
  return (
    <section aria-label="分类信息" className="min-w-0 space-y-4">
      <div>
        <h2 className="text-lg font-semibold">分类信息</h2>
        <p className="text-sm text-muted-foreground">按原文整理。待核对的内容请回到原页确认。</p>
      </div>
      {!summary && !error ? <p role="status" className="text-sm">正在读取分类信息…</p> : null}
      {error ? <p role="alert" className="text-sm text-destructive">分类信息暂时无法读取：{error}
        <Button size="sm" variant="outline" onClick={() => setRefresh((value) => value + 1)}>重试</Button>
      </p> : null}
      {summary?.has_published && failures.length ? (
        <details className="rounded-lg border border-border p-3 text-sm">
          <summary className="cursor-pointer">以下 {failures.length} 处内容未能整理，展开查看原页</summary>
          <ul className="mt-2 space-y-2">{failures.map((failure, index) => <li key={index}>
            {failure.page_no ? <button type="button" onClick={() => onPage(failure.page_no!)}
              className="text-primary underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
              第 {failure.page_no} 页
            </button> : "无法确定页码"} · {failure.message}
          </li>)}</ul>
        </details>
      ) : null}
      {(!summary?.has_published || stage?.error_code === "provider_quota_exhausted") && stage ? (
        <div className="rounded-lg border border-border p-4 text-sm" role="status">
          {stage.status === "not_started" ? (structureStatus === "failed"
            ? "文书目录整理失败，分类信息无法生成。原文仍然可以查阅。"
            : "文书目录整理完成后会自动开始。") :
            stage.error_code === "provider_quota_exhausted" ? "模型账号额度不足，已暂停，充值后可继续" :
            stage.status === "failed" || stage.failed > 0 ? (
              <>分类信息整理未完成：{failures[0]?.message || "部分内容处理失败"}。原文仍然可以查阅。</>
            ) : <>正在整理分类信息：已完成 {stage.completed} / {stage.total} 项。</>}
        </div>
      ) : null}
      <nav aria-label="分类维度" className="flex flex-wrap gap-2">
        {DIMENSIONS.map((item) => {
          const counts = summary?.dimensions[item.key];
          return <Button key={item.key} type="button" size="sm" variant={dimension === item.key ? "default" : "outline"}
            aria-current={dimension === item.key ? "true" : undefined} onClick={() => {
              setDimension(item.key);
              setNameFilter("");
              setReviewOnly(false);
            }}>
            {item.label} {summary?.has_published ? counts?.count ?? 0 : "—"}
            {summary?.has_published && counts?.needs_review ? (
              <span className="ml-1 text-xs">· {counts.needs_review} 待核对</span>
            ) : null}
          </Button>;
        })}
      </nav>
      {dimension === "lab_result" && summary?.has_published ? <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">按项目名筛选
          <Input value={nameFilter} onChange={(event) => setNameFilter(event.target.value)} className="mt-1 w-56" />
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input type="checkbox" checked={reviewOnly} onChange={(event) => setReviewOnly(event.target.checked)} />只看待核对
        </label>
      </div> : null}
      {listError ? <p role="alert" className="text-sm text-destructive">{label}暂时无法读取：{listError}
        <Button size="sm" variant="outline" onClick={() => setRefresh((value) => value + 1)}>重试</Button>
      </p> : null}
      {summary?.has_published && !listError ? items === null ? <p role="status">正在读取{label}…</p> : shown.length ? (
        <div className="space-y-1">
          <p className="text-xs text-muted-foreground sm:hidden">表格可左右滑动查看全部列。</p>
          {dimension === "lab_result" ? <LabTable items={shown} onLocate={onLocate} />
            : <FactTable dimension={dimension} items={shown} onLocate={onLocate} />}
        </div>
      ) : <p className="rounded-lg border border-border p-4 text-sm text-muted-foreground">
        {nameFilter || reviewOnly ? "没有符合筛选条件的记录。" : `这份病历中暂未整理到${label}记录。`}
      </p> : null}
    </section>
  );
}
