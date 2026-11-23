"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  getPatientRecordFactsSummary, getPatientRecordProgress, listPatientRecordFacts, organizePatientRecordNarrative,
  type PatientRecordDimension, type PatientRecordFact, type PatientRecordFactSource,
  type PatientRecordFactsSummary, type PatientRecordDocumentStructure, type PatientRecordHisMedication,
} from "@/lib/api";
import { patientRecordError, PATIENT_RECORD_FACTS_PAUSED_STATUS } from "@/lib/patient-records";
import { HIS_FIELD_LABELS } from "@/lib/record-field-labels";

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
function gapLabel(issue: string): string {
  const [code, field] = issue.split(":");
  const labels: Record<string,string> = { FIELD_MISSING: "字段缺失", FIELD_SOURCE_UNSUPPORTED: "字段无法唯一定位到原文", FIELD_BODY_CONFLICT: "字段与原文冲突",
    FIELD_JSON_INVALID: "结构化字段无法解码", TEMPLATE_UNSUPPORTED: "来源模板尚不支持", catalog_gap: "药名未收录", ambiguous: "多条基础医嘱可匹配",
    orphan: "未找到原医嘱", unsupported: "展开关联待核对", deferred: "叙述内容尚未整理", empty: "原文为空" };
  return (labels[code] || "来源待核对") + (field ? `：${HIS_FIELD_LABELS[field] || "字段"}` : "");
}

const MEDICATION_USAGE_COLUMNS = [
  { key: "dose", label: "剂量" }, { key: "unit", label: "单位" },
  { key: "route", label: "途径" }, { key: "frequency", label: "频次" },
] as const;

const COLUMNS: Record<Exclude<PatientRecordDimension, "lab_result">, { key: string; label: string }[]> = {
  basic_info: [{ key: "date", label: "时间" }, { key: "name", label: "项目" }, { key: "value", label: "原值" }],
  diagnosis: [
    { key: "name", label: "诊断原文" }, { key: "code", label: "编码" },
    { key: "category", label: "类别" }, { key: "assertion", label: "原文属性" },
  ],
  medication_order: [
    { key: "start_time", label: "开始时间" }, { key: "stop_time", label: "结束时间" },
    { key: "name", label: "原文名称" }, ...MEDICATION_USAGE_COLUMNS,
    { key: "order_type", label: "长期／临时" },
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

function SourceLinks({ sources, onLocate, narrativeOnly = false, canReadRaw = false, medication }: {
  canReadRaw?: boolean;
  sources: PatientRecordFactSource[];
  onLocate: (source: PatientRecordFactSource) => void;
  narrativeOnly?: boolean;
  medication?: PatientRecordHisMedication;
}) {
  const first = sources[0];
  if (!first) return <span className="text-muted-foreground">出处暂不可用</span>;
  const link = (source: PatientRecordFactSource, index: number) => {
    if (source.raw_only && !source.locator && !source.page_no && !canReadRaw) {
      const label = medication?.source_role === "order" ? "医嘱明细" : "病案明细";
      const identifier = source.detail_id ? `${label} ${source.detail_id}` : label;
      const values = medication ? MEDICATION_USAGE_COLUMNS.flatMap(({ key, label }) =>
        medication[key] ? [`${label}：${medication[key]}`] : []) : [];
      return <p key={source.source_id || index} className="break-words text-muted-foreground">
        {[identifier, ...values].join(" · ")}
      </p>;
    }
    return (
    <button key={source.source_id || `${source.page_no}-${index}`} type="button"
      onClick={() => onLocate(source)}
      className="rounded text-left text-primary underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
      {source.locator ? `${source.document_type ?? "来源文书"} · 明细${source.detail_no ?? ""} · 第 ${source.locator.segment_index + 1} 段` : source.page_no ? `第 ${source.page_no} 页${!source.can_highlight ? " · 只能定位到页" : ""}` : "原始 JSON 待核对"}
      {source.date_raw ? ` · ${source.date_raw}` : ""}
    </button>
    );
  };
  return (
    <div className="space-y-1 text-sm">
      {first.locator ? <p className="text-muted-foreground">{narrativeOnly ? "原文片段" : first.extraction_method === "narrative_model" || first.source_role === "narrative_mention" ? "文书提取" : "结构化字段"}</p> : null}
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

const MISSING_LABELS: Record<string,string> = { value: "原值", unit: "单位", date: "日期", time: "时间", dose: "剂量", route: "途径", frequency: "频次", start_time: "开始日期", stop_time: "结束日期", start_time_clock: "给药时分", stop_time_clock: "结束时分", incision_class: "切口类别", healing_grade: "愈合等级", anesthesia: "麻醉方式", allergen: "过敏药物", result: "结果", name: "名称", code: "编码", reference_range: "参考范围", abnormal_flag: "异常标记", report_time: "报告时间", sampling_time: "采样时间", report_id: "报告编号" };
function MissingNote({ fact }: { fact: PatientRecordFact }) {
  const missing = Object.keys(fact.missing_fields || {});
  return missing.length ? <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">{missing.map(key => `${MISSING_LABELS[key] || key}：${fact.missing_fields?.[key] === "source_conflict" ? "待核对（与正文冲突）" : fact.missing_fields?.[key] === "source_unbound" ? "待核对（原始字段有值）" : "缺"}`).join("；")}</p> : null;
}

function UnboundNote({ fact }: { fact: PatientRecordFact }) {
  const values = fact.his_metadata?.unbound_fields;
  return values && typeof values === "object" ? <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">原始字段（待核对）：{Object.entries(values).map(([key,value]) => `${MISSING_LABELS[key] || key} ${String(value)}`).join("；")}</p> : null;
}

function ReviewNote({ fact }: { fact: PatientRecordFact }) {
  return fact.quality === "needs_review"
    ? <span className="ml-2 text-xs text-amber-700 dark:text-amber-300">待核对</span>
    : null;
}

function FactTable({ dimension, items, onLocate, canReadRaw }: {
  canReadRaw: boolean;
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
                {fact.fields[column.key] || <span className="text-muted-foreground">{fact.his_mapping === "mda-structured-facts/v2" ? "缺" : "—"}</span>}
                {dimension === "basic_info" && column.key === "value" && typeof fact.his_metadata?.allergen === "string" ? <p className="mt-1 text-sm">过敏药物：{fact.his_metadata.allergen}</p> : null}
                {column.key === "name" ? <><ReviewNote fact={fact} /><MissingNote fact={fact} /><UnboundNote fact={fact} />
                  {dimension === "medication_order" && fact.combination_unclear ? (
                    <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">
                      ⚠ 组合关系不明确，请查看医嘱原件。
                    </p>
                  ) : null}</> : null}
              </td>)}
              <td className="whitespace-nowrap px-3 py-3"><SourceLinks sources={fact.sources} onLocate={onLocate} canReadRaw={canReadRaw} narrativeOnly={fact.his_metadata?.narrative_only === true} /></td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function LabTable({ items, onLocate, canReadRaw }: {
  canReadRaw: boolean;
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
                  {typeof item.his_metadata?.test_time === "string" ? <span className="block text-xs text-muted-foreground">检验时间：{item.his_metadata.test_time}</span> : null}
                  <ReviewNote fact={item} /><MissingNote fact={item} /><UnboundNote fact={item} />
                </div>
                <SourceLinks sources={item.sources} onLocate={onLocate} canReadRaw={canReadRaw} />
              </div>)}</div>
            </td>)}
          </tr>)}
        </tbody>
      </table>
    </div>
  );
}

export function RecordFacts({ versionId, onLocate, onPage, canReadRaw = false }: {
  canReadRaw?: boolean;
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
  const [organizing, setOrganizing] = useState(false);

  useEffect(() => { setSummary(null); setItems(null); }, [versionId]);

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
    const waitingNarrative = summary?.source_kind === "mda_medcase" && ["not_started", "running"].includes(summary.narrative_status || "");
    if (!summary || (summary.has_published && !["pending", "running"].includes(summary.facts.status) && !waitingNarrative) || summary.facts.status === "failed" || summary.facts.status === "paused" || structureStatus === "failed") return;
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
        if (batch.total === null || result.length >= batch.total || batch.items.length === 0) return result;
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
        <p className="text-sm text-muted-foreground">按原文整理。待核对的内容请回到{summary?.source_kind === "mda_medcase" ? "原始明细" : "原页"}确认。</p>
        {summary?.source_kind === "mda_medcase" ? <p className="text-sm">仅整理本次读入的资料；不表示医院资料已齐。叙述内容：{summary.narrative_status === "running" ? "后台补充中，已整理事实可继续使用" : summary.narrative_status === "complete" ? "已整理" : summary.narrative_status === "partial" ? "部分未能整理，原文仍可查阅" : "等待后台补充，已整理事实可继续使用"}。</p> : null}
      </div>
      {summary?.can_organize_narrative ? <Button disabled={organizing} onClick={() => {
        setOrganizing(true); setError("");
        void organizePatientRecordNarrative(versionId).then(() => setRefresh(value => value + 1))
          .catch(reason => setError(patientRecordError(reason))).finally(() => setOrganizing(false));
      }}>{organizing ? "正在提交…" : summary.narrative_status === "partial" ? "重试整理叙述内容" : "整理叙述内容"}</Button> : null}
      {summary?.source_kind === "mda_medcase" && summary?.coverage?.missing_sections ? <p className="text-sm text-amber-700 dark:text-amber-300">{Object.keys(summary.coverage.missing_sections).map(key => `${({ diagnosis: "诊断", allergy: "过敏", procedure: "手术／操作", weight: "体重", lab_result: "检验" } as Record<string,string>)[key] || key}：缺`).join("；")}</p> : null}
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
            </button> : summary?.source_kind === "mda_medcase" ? "来源明细待核对" : "无法确定页码"} · {failure.message}
          </li>)}</ul>
        </details>
      ) : null}
      {(!summary?.has_published || stage?.error_code === "provider_quota_exhausted") && stage ? (
        <div className="rounded-lg border border-border p-4 text-sm" role="status">
          {stage.notice || (stage.status === "paused" ? PATIENT_RECORD_FACTS_PAUSED_STATUS : stage.status === "not_started" ? (structureStatus === "failed"
            ? "文书目录整理失败，分类信息无法生成。原文仍然可以查阅。"
            : "文书目录整理完成后会自动开始。") :
            stage.error_code === "provider_quota_exhausted" ? "模型账号额度不足，已暂停，充值后可继续" :
            stage.status === "failed" || stage.failed > 0 ? (
              <>分类信息整理未完成：{failures[0]?.message || "部分内容处理失败"}。原文仍然可以查阅。</>
            ) : <>正在整理分类信息：已完成 {stage.completed} / {stage.total} 项。</>)}
          {stage.notice && stage.error_code === "provider_quota_exhausted" ? <p>模型账号额度不足，已暂停，充值后可继续</p> : null}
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
      {summary?.medications ? <details className="rounded-lg border p-3 text-sm">
        <summary>完整用药来源与缺口 · {summary.medications.coverage.base_medication_count} 个源医嘱对象 · {summary.medications.coverage.daily_medication_count} 条每日展开</summary>
        <p>覆盖 {summary.medications.coverage.expected_detail_count} 条快照明细；每日展开不证明实际给药。未提供出院带药资料。</p>
        {(["items", "unresolved_items", "excluded_items"] as const).map(bucket => <div key={bucket}>
          <h3>{bucket === "items" ? "已整理" : bucket === "unresolved_items" ? "待核对" : "非药物治疗"} {summary.medications![bucket].length}</h3>
          <ul>{summary.medications![bucket].map(item => <li key={item.item_id} className="border-t py-2">
            <span>{item.name || item.name_raw || "名称缺失"} · {item.source_role === "order" ? "医嘱" : item.source_role === "narrative_mention" ? "叙述提及，仅供参考" : "治疗医嘱／计划"}</span>
            {item.issues.length ? <p>待核对：{item.issues.map(gapLabel).join("、")}</p> : null}
            {item.catalog_gap_note ? <p>{item.catalog_gap_note}</p> : null}
            <SourceLinks sources={item.sources} onLocate={onLocate} canReadRaw={canReadRaw} medication={item} />
            <details><summary>各字段来源与每日展开 {item.daily_expansions.length}</summary>
              {Object.entries(item.field_sources).map(([key,sources]) => <div key={key}>{HIS_FIELD_LABELS[key] || "来源字段"}<SourceLinks sources={sources} onLocate={onLocate} canReadRaw={canReadRaw} /></div>)}
              {item.daily_expansions.map(daily => <div key={daily.detail_id}>每日展开（不证明给药）<SourceLinks sources={daily.sources || []} onLocate={onLocate} canReadRaw={canReadRaw} /></div>)}
            </details>
          </li>)}</ul>
        </div>)}
        <ul>{summary.medications.detail_decisions.filter(d => ["ambiguous", "orphan", "unsupported", "deferred", "empty"].includes(d.status)).map(d =>
          <li key={d.detail_id}>{d.role === "daily_expansion" ? "每日展开关联" : "明细整理"}：{gapLabel(d.status)}</li>)}</ul>
      </details> : null}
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
          {dimension === "lab_result" ? <LabTable items={shown} onLocate={onLocate} canReadRaw={canReadRaw} />
            : <FactTable dimension={dimension} items={shown} onLocate={onLocate} canReadRaw={canReadRaw} />}
        </div>
      ) : <p className="rounded-lg border border-border p-4 text-sm text-muted-foreground">
        {nameFilter || reviewOnly ? "没有符合筛选条件的记录。" : `这份病历中暂未整理到${label}记录。`}
      </p> : null}
    </section>
  );
}
