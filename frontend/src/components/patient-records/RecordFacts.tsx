"use client";

import { useEffect, useState } from "react";
import { SnapshotText } from "@/components/result-view/RecordExcerpt";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  getPatientRecordFactsSummary, listPatientRecordFacts, organizePatientRecordNarrative,
  type PatientRecordDimension, type PatientRecordFact, type PatientRecordFactSource,
  type PatientRecordFactsSummary, type PatientRecordProgress, type PatientRecordHisMedication, type SnapshotLocator,
} from "@/lib/api";
import { patientRecordError, patientRecordFactsPausedNotice } from "@/lib/patient-records";
import { HIS_FIELD_LABELS, recordFactName, recordFieldValue } from "@/lib/record-field-labels";

const DIMENSIONS: { key: PatientRecordDimension; label: string }[] = [
  { key: "basic_info", label: "基本信息" },
  { key: "diagnosis", label: "诊断" },
  { key: "medication_order", label: "用药" },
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
  basic_info: [{ key: "date", label: "时间" }, { key: "name", label: "项目" }, { key: "value", label: "内容" }],
  diagnosis: [
    { key: "name", label: "诊断原文" }, { key: "code", label: "编码" },
    { key: "category", label: "类别" }, { key: "assertion", label: "原文属性" },
  ],
  medication_order: [
    { key: "name", label: "名称" }, { key: "dose", label: "剂量（含单位）" },
    { key: "route", label: "途径" }, { key: "start_time", label: "开始" }, { key: "stop_time", label: "结束" },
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

function sourceTitle(source: PatientRecordFactSource) {
  const label = source.document_type || "来源文书";
  const location = source.page_no ? `第 ${source.page_no} 页`
    : source.date_raw || (source.locator ? `第 ${source.locator.segment_index + 1} 段` : "");
  return [label, location].filter(Boolean).join(" · ");
}

function SourceLinks({ sources, onLocate, canReadRaw = false, medication }: {
  canReadRaw?: boolean;
  sources: PatientRecordFactSource[];
  onLocate: (source: PatientRecordFactSource) => void;
  medication?: PatientRecordHisMedication;
}) {
  if (!sources.length) return <span className="text-muted-foreground">出处暂不可用</span>;
  const link = (source: PatientRecordFactSource, index: number) => {
    const key = source.source_id || index;
    if (source.raw_only && !source.locator && !source.page_no && !canReadRaw) {
      const values = medication ? MEDICATION_USAGE_COLUMNS.flatMap(({ key, label }) => {
        const value = recordFieldValue(medication[key]);
        return value && (key !== "frequency" || !isOrderType(value)) ? [`${label}：${value}`] : [];
      }) : [];
      return <p key={key} className="break-words text-muted-foreground">
        {["这条明细没有可定位的原文", ...values].join(" · ")}
      </p>;
    }
    return (
      <button key={key} type="button" onClick={() => onLocate(source)}
        className="rounded text-left text-primary hover:underline focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
        {sourceTitle(source)}{source.page_no && !source.can_highlight ? " · 只能定位到页" : ""}
      </button>
    );
  };
  return <div className="space-y-1 text-sm">
    {sources.some(source => source.scan_origin) ? <p className="text-amber-700 dark:text-amber-300">扫描识别，关键内容请看原件</p> : null}
    {sources.some(source => source.page_handwriting_signal) ? <p className="text-amber-700 dark:text-amber-300">本页疑似手写，关键内容请看原件</p> : null}
    {link(sources[0], 0)}
    {sources.length > 1 ? <details>
      <summary className="cursor-pointer text-muted-foreground">其他出处</summary>
      <ul className="space-y-1 pt-1">
        {sources.slice(1).map((source, index) => <li key={source.source_id || index}>{link(source, index)}</li>)}
      </ul>
    </details> : null}
  </div>;
}

function isOrderType(value: string) {
  return /^(?:长期|临时)(?:医嘱)?$/.test(value);
}

const MISSING_LABELS: Record<string,string> = { value: "原值", unit: "单位", date: "日期", time: "时间", dose: "剂量", route: "途径", frequency: "频次", start_time: "开始日期", stop_time: "结束日期", start_time_clock: "给药时分", stop_time_clock: "结束时分", incision_class: "切口类别", healing_grade: "愈合等级", anesthesia: "麻醉方式", allergen: "过敏药物", result: "结果", name: "名称", code: "编码", reference_range: "参考范围", abnormal_flag: "异常标记", report_time: "报告时间", sampling_time: "采样时间", report_id: "报告编号" };
const KEY_REVIEW_FIELDS = new Set([
  "result", "name", "value", "dose", "route", "allergen", "unit", "sampling_time",
  "incision_class", "healing_grade", "anesthesia",
]);

function hasUnconfirmedDoseUnit(fact: PatientRecordFact) {
  const reason = fact.missing_fields?.unit;
  return !recordFieldValue(fact.fields.unit) && reason !== "source_conflict" && reason !== "source_unbound"
    && (Boolean(reason) || /^[-+]?\d+(?:\.\d+)?$/.test(recordFieldValue(fact.fields.dose)));
}

function ReviewDetails({ fact, compact = false, reviewCovered = false, unitMarked = false }: {
  fact: PatientRecordFact; compact?: boolean; reviewCovered?: boolean; unitMarked?: boolean;
}) {
  const missingFields = Object.entries(fact.missing_fields || {});
  const conflicts = missingFields.flatMap(([key, reason]) => {
    if (unitMarked && key === "unit") return [];
    const label = MISSING_LABELS[key] || HIS_FIELD_LABELS[key] || "部分资料";
    if (reason === "source_conflict") return [`${label}与正文冲突，请对照原文。`];
    if (reason === "source_unbound") {
      const fields = fact.his_metadata?.unbound_fields;
      const value = fields && typeof fields === "object" && (fields as Record<string, unknown>)[key];
      return [`${label}在原始字段有记录${typeof value === "string" && value ? `（${value}）` : ""}，请核对正文。`];
    }
    return KEY_REVIEW_FIELDS.has(key) ? [`原文未能确认${label}。`] : [];
  });
  return <>
    {compact && !reviewCovered && fact.quality === "needs_review"
      && !(unitMarked && missingFields.every(([key]) => key === "unit")) && <span className="text-xs text-amber-700 dark:text-amber-300">待核对</span>}
    {conflicts.length ? <ul className="text-xs text-amber-700 dark:text-amber-300">
      {[...new Set(conflicts)].map(reason => <li key={reason}>{reason}</li>)}
    </ul> : !compact && fact.quality === "needs_review" &&
      <p className="text-xs text-amber-700 dark:text-amber-300">请对照原文核对。</p>}
  </>;
}

function factValue(fact: PatientRecordFact, key: string) {
  const value = recordFieldValue(fact.fields[key]);
  if (key === "name") return recordFactName(value, fact.sources[0]?.document_type, fact.his_metadata?.narrative_only === true);
  if (key === "dose" && value) {
    const unit = recordFieldValue(fact.fields.unit);
    if (unit) return value.endsWith(unit) ? value : `${value} ${unit}`;
    return value;
  }
  return value;
}

type FieldSource = { locator: SnapshotLocator };
type FactSourceWithFields = PatientRecordFactSource & { field_sources?: Record<string, FieldSource | FieldSource[]> };

function FactDetails({ fact, onLocate, canReadRaw }: {
  fact: PatientRecordFact; onLocate: (source: PatientRecordFactSource) => void; canReadRaw: boolean;
}) {
  const bindings = Object.entries(HIS_FIELD_LABELS).flatMap(([key, label]) => {
    const sources = (fact.sources as FactSourceWithFields[]).flatMap(source => {
      const refs = source.field_sources?.[key];
      if (!refs) return [];
      return (Array.isArray(refs) ? refs : [refs]).flatMap(ref =>
        ref.locator ? [{ ...source, source_id: undefined, locator: ref.locator }] : []);
    });
    return sources.length ? [{ key, label, sources }] : [];
  });
  const byDocument = new Map<string, {source: PatientRecordFactSource; fields: Map<string, {label: string; source: PatientRecordFactSource}>}>();
  for (const {label, sources} of bindings) {
    for (const source of sources) {
      const loc = source.locator;
      if (!loc) continue;
      const key = JSON.stringify([loc.version_id, loc.parse_run_id, loc.record_document_id || loc.detail_id]);
      const doc = byDocument.get(key) ?? {source, fields: new Map()};
      const position = JSON.stringify([label, loc.detail_id, loc.unit_id, loc.start, loc.end, source.json_pointer]);
      doc.fields.set(position, {label, source});
      byDocument.set(key, doc);
    }
  }
  const type = recordFieldValue(fact.fields.order_type);
  const frequency = recordFieldValue(fact.fields.frequency);
  const realFrequency = isOrderType(frequency) ? "" : frequency;
  if (!type && !realFrequency && !bindings.length) return null;
  return <details className="text-sm">
    <summary className="cursor-pointer text-primary">明细与核对</summary>
    <div className="mt-1 space-y-1">
      {type ? <p>医嘱类型：{type}</p> : null}
      {realFrequency ? <p>频次：{realFrequency}</p> : null}
      {[...byDocument].map(([key, {source, fields}]) => <details key={key}>
        <summary className="cursor-pointer text-primary">{sourceTitle(source)}</summary>
        <ul className="pl-4">{[...fields].map(([position, {label, source: fieldSource}]) => <li key={position}>
          <button type="button" className="text-primary underline" onClick={() => onLocate(fieldSource)}>{label}</button>
        </li>)}</ul>
      </details>)}
    </div>
  </details>;
}

function FactTable({ dimension, items, onLocate, canReadRaw, reviewCovered }: {
  reviewCovered: boolean;
  canReadRaw: boolean;
  dimension: Exclude<PatientRecordDimension, "lab_result">;
  items: PatientRecordFact[]; onLocate: (source: PatientRecordFactSource) => void;
}) {
  const columns = COLUMNS[dimension].filter(column =>
    dimension !== "basic_info" || column.key !== "date" || items.some(fact => factValue(fact, "date")));
  return (
    <div role="region" aria-label={`${DIMENSIONS.find(item => item.key === dimension)!.label}表格`}
      tabIndex={0} className="overflow-x-auto rounded-lg border border-border focus-visible:outline focus-visible:outline-2 focus-visible:outline-ring">
      <table className="w-full min-w-[720px] text-left text-sm">
        <thead className="bg-muted text-muted-foreground">
          <tr>{columns.map(column => <th key={column.key} scope="col" className="px-3 py-2 font-medium">{column.label}</th>)}
            <th scope="col" className="px-3 py-2 font-medium">出处</th></tr>
        </thead>
        <tbody className="divide-y divide-border">
          {items.map((fact, index) => {
            const source = fact.sources[0];
            const unitMarked = dimension === "medication_order" && hasUnconfirmedDoseUnit(fact);
            const canOpen = source && (source.locator || source.page_no || (canReadRaw && source.raw_only));
            return <tr key={`${fact.fact_id}-${index}`} className={canOpen ? "cursor-pointer align-top hover:bg-muted/50" : "align-top"}
              onClick={canOpen ? event => {
                if (!(event.target as HTMLElement).closest("a, button, input, details")) onLocate(source);
              } : undefined}>
              {columns.map(column => {
                const value = factValue(fact, column.key);
                return <td key={column.key} className="max-w-[22rem] break-words px-3 py-2">
                  {value && dimension === "basic_info" && column.key === "value"
                    ? <div className="[&_h5]:font-semibold"><SnapshotText text={value} /></div>
                    : value && ["value", "findings", "conclusion", "details"].includes(column.key)
                      ? <p className="whitespace-pre-wrap break-words">{value}</p> : value || <span className="text-muted-foreground">—</span>}
                  {unitMarked && column.key === "dose" && <span className="ml-1 text-xs text-amber-700 dark:text-amber-300">单位待核</span>}
                  {dimension === "basic_info" && column.key === "value" && typeof fact.his_metadata?.allergen === "string" ? <p className="mt-1 text-sm">过敏药物：{fact.his_metadata.allergen}</p> : null}
                  {column.key === "name" && fact.combination_unclear ? (
                    <p className="mt-1 text-xs text-amber-700 dark:text-amber-300">组合关系不明确，请查看医嘱原件。</p>
                  ) : null}
                  {column.key === "name" ? <ReviewDetails fact={fact} compact={dimension === "medication_order"} reviewCovered={reviewCovered} unitMarked={unitMarked} /> : null}
                </td>;
              })}
              <td className="px-3 py-2">
                <SourceLinks sources={fact.sources} onLocate={onLocate} canReadRaw={canReadRaw} />
                <FactDetails fact={fact} onLocate={onLocate} canReadRaw={canReadRaw} />
              </td>
            </tr>;
          })}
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
    const name = recordFieldValue(item.fields.name) || "项目待核对";
    const unit = recordFieldValue(item.fields.unit) || null;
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
                <div>{recordFieldValue(item.fields.result) || "—"}{recordFieldValue(item.fields.unit) ? ` ${item.fields.unit}` : ""}
                  {item.fields.abnormal_flag ? ` ${item.fields.abnormal_flag}` : ""}
                  {time === "unknown" && (item.fields.sampling_time || item.fields.report_time) ? (
                    <span className="block text-xs text-muted-foreground">
                      原文时间：{item.fields.sampling_time || item.fields.report_time}
                    </span>
                  ) : null}
                  {item.fields.reference_range ? <span className="block text-xs text-muted-foreground">
                    参考范围：{item.fields.reference_range}</span> : null}
                  {typeof item.his_metadata?.test_time === "string" ? <span className="block text-xs text-muted-foreground">检验时间：{item.his_metadata.test_time}</span> : null}
                  <ReviewDetails fact={item} />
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

const MEDICATION_PAGE_SIZE = 20;

type RecordFactsProps = {
  canReadRaw?: boolean;
  hasPublished?: boolean;
  progress?: PatientRecordProgress | null;
  onOrganized?: () => void;
  versionId: string;
  onLocate: (source: PatientRecordFactSource) => void;
  onPage: (page: number) => void;
};

export function RecordFacts(props: RecordFactsProps) {
  return <RecordFactsContent key={props.versionId} {...props} />;
}

function RecordFactsContent({ versionId, onLocate, onPage, canReadRaw = false, hasPublished = false, progress, onOrganized }: RecordFactsProps) {
  const [dimension, setDimension] = useState<PatientRecordDimension>("medication_order");
  const [summaryRefresh, setSummaryRefresh] = useState(0);
  const [summary, setSummary] = useState<PatientRecordFactsSummary | null>(null);
  const [expanded, setExpanded] = useState(false);
  const [items, setItems] = useState<PatientRecordFact[] | null>(null);
  const [page, setPage] = useState(1);
  const [medicationCounts, setMedicationCounts] = useState<{ total: number | null; needsReview?: number } | null>(null);
  const total = medicationCounts?.total ?? null;
  const [factsUnavailable, setFactsUnavailable] = useState(false);
  const [nameFilter, setNameFilter] = useState("");
  const [reviewOnly, setReviewOnly] = useState(false);
  const [error, setError] = useState("");
  const [listError, setListError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [organizing, setOrganizing] = useState(false);
  const currentProgress = progress?.version_id === versionId ? progress : null;
  const progressStage = currentProgress?.facts;
  const currentSummary = summary?.version_id === versionId ? summary : null;
  const stage = progressStage ?? currentSummary?.facts;
  const published = stage?.reason !== "stale_structure" &&
    (hasPublished || stage?.status === "published" || currentSummary?.has_published === true);
  const publicationStamp = progressStage?.status === "published" ? currentProgress?.updated_at : undefined;

  useEffect(() => { setPage(1); }, [publicationStamp, versionId]);

  useEffect(() => {
    if (!expanded) return;
    let active = true;
    setError("");
    void getPatientRecordFactsSummary(versionId)
      .then(value => { if (active && value.version_id === versionId) setSummary(value); })
      .catch(reason => { if (active) setError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [expanded, versionId, summaryRefresh, progressStage?.status, publicationStamp]);

  useEffect(() => {
    if (!expanded || currentSummary?.narrative_status !== "running") return;
    const timer = window.setInterval(() => setSummaryRefresh(value => value + 1), 2500);
    return () => window.clearInterval(timer);
  }, [expanded, currentSummary?.narrative_status]);

  useEffect(() => {
    setItems(null);
    setMedicationCounts(null);
    setListError("");
    setFactsUnavailable(false);
    if (!published) return;
    let active = true;
    async function load() {
      if (dimension === "medication_order") {
        const batch = await listPatientRecordFacts(versionId, dimension, page, MEDICATION_PAGE_SIZE);
        if (active && batch.version_id === versionId) {
          setItems(batch.items);
          setMedicationCounts({ total: batch.total, needsReview: batch.needs_review_total });
          setFactsUnavailable(batch.total === null && !batch.items.length);
        }
        return;
      }
      const result: PatientRecordFact[] = [];
      for (let next = 1; active; next++) {
        const batch = await listPatientRecordFacts(versionId, dimension, next);
        if (!active || batch.version_id !== versionId) return;
        result.push(...batch.items);
        if (batch.total === null || result.length >= batch.total || batch.items.length === 0) {
          setItems(result);
          setFactsUnavailable(batch.total === null && !result.length);
          return;
        }
      }
    }
    void load().catch(reason => { if (active) setListError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, dimension, published, page, publicationStamp, refresh]);

  const label = DIMENSIONS.find(item => item.key === dimension)!.label;
  const shown = (items || []).filter(item =>
    (dimension !== "lab_result" || !reviewOnly || item.quality === "needs_review") &&
    (dimension !== "lab_result" || !nameFilter || item.fields.name?.toLocaleLowerCase().includes(nameFilter.toLocaleLowerCase())),
  );
  const allMedicationsNeedReview = dimension === "medication_order" && shown.length > 0
    && shown.every(fact => fact.quality === "needs_review")
    && (shown.length === total || medicationCounts?.needsReview === total);

  const missingSections = Object.keys(currentSummary?.coverage?.missing_sections ?? {});
  const medications = currentSummary?.medications;
  const failures = currentSummary?.failures ?? [];
  const counts = currentSummary?.has_published ? DIMENSIONS.flatMap(({ key, label: name }) => {
    const count = currentSummary.dimensions[key];
    return count?.count ? [`${name} ${count.count} 项${count.needs_review ? `（${count.needs_review} 项待核对）` : ""}`] : [];
  }) : [];
  return (
    <section aria-label="分类信息" className="min-w-0 space-y-2 rounded-lg border border-border bg-card p-3">
      <details onToggle={event => setExpanded(event.currentTarget.open)} className="text-sm">
        <summary className="cursor-pointer text-primary">整理详情</summary>
        {expanded ? <div className="mt-2 space-y-2">
          {!currentSummary && !error ? <p role="status">正在读取整理详情…</p> : null}
          {error ? <p role="alert">整理详情暂时无法读取：{error} <Button size="sm" variant="outline" onClick={() => setSummaryRefresh(value => value + 1)}>重试</Button></p> : null}
          {currentSummary?.narrative_status === "running" ? <p>正文正在整理，已整理的内容和原文仍可查看。</p>
            : currentSummary?.narrative_status === "partial" ? <p>部分正文未能整理，可查看原文核对。</p> : null}
          {counts.length ? <p>{counts.join(" · ")}</p> : null}
          {missingSections.length ? <p className="text-amber-700 dark:text-amber-300">
            本次资料未找到：{[...new Set(missingSections.map(key =>
              ({ diagnosis: "诊断", allergy: "过敏", procedure: "手术／操作", weight: "体重", lab_result: "检验" } as Record<string, string>)[key] || "其他资料"))].join("、")}。
          </p> : null}
          {currentSummary?.can_organize_narrative ? <Button size="sm" disabled={organizing} onClick={() => {
            setOrganizing(true);
            setError("");
            void organizePatientRecordNarrative(versionId).then(() => {
              setSummaryRefresh(value => value + 1);
              onOrganized?.();
            })
              .catch(reason => setError(patientRecordError(reason))).finally(() => setOrganizing(false));
          }}>{organizing ? "正在提交…" : currentSummary.narrative_status === "partial" ? "重试整理叙述内容" : "整理叙述内容"}</Button> : null}
          {failures.length ? <ul className="space-y-1">{failures.map((failure, index) => <li key={index}>
            {failure.page_no ? <button type="button" onClick={() => onPage(failure.page_no!)} className="text-primary hover:underline">查看第 {failure.page_no} 页</button>
              : "来源暂不能定位"} · {failure.message || "这处内容未能整理。"}
          </li>)}</ul> : null}
      {medications ? <details className="rounded-lg border p-3 text-sm">
        <summary>用药来源与缺口 · {medications.coverage.base_medication_count} 个源医嘱对象 · {medications.coverage.daily_medication_count} 条每日展开</summary>
        <p>覆盖 {medications.coverage.expected_detail_count} 条读入明细。实际给药请以给药记录为准。本次未提供出院带药资料。</p>
        {(["items", "unresolved_items", "excluded_items"] as const).map(bucket => <div key={bucket}>
          <h3>{bucket === "items" ? "已整理" : bucket === "unresolved_items" ? "待核对" : "非药物治疗"} {medications[bucket].length}</h3>
          <ul>{medications[bucket].map(item => <li key={item.item_id} className="border-t py-2">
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
        <ul>{medications.detail_decisions.filter(d => ["ambiguous", "orphan", "unsupported", "deferred", "empty"].includes(d.status)).map(d =>
          <li key={d.detail_id}>{d.role === "daily_expansion" ? "每日展开关联" : "明细整理"}：{gapLabel(d.status)}</li>)}</ul>
      </details> : null}
        </div> : null}
      </details>
      <h2 className="font-semibold">{dimension === "medication_order" ? "本次病历用药一览" : label}</h2>
      {dimension === "medication_order" ? <p className="text-xs text-muted-foreground">实际给药请以给药记录为准。{allMedicationsNeedReview ? "这份病历的医嘱均需核对，请点出处对照原文。"
        : shown.some(fact => fact.quality === "needs_review") && "有标记的医嘱，请点出处核对。"}
        {shown.some(hasUnconfirmedDoseUnit) && "带“单位待核”的剂量在原文中未能确认单位。"}</p> : null}
      <nav aria-label="分类维度" className="flex flex-wrap gap-2">
        {DIMENSIONS.map(item => <Button key={item.key} type="button" size="sm" variant={item.key === dimension ? "default" : "outline"}
          aria-current={item.key === dimension ? "true" : undefined} onClick={() => {
            setDimension(item.key);
            setPage(1);
            setNameFilter("");
            setReviewOnly(false);
          }}>{item.label}</Button>)}
      </nav>
      {!published ? <p role="status" className="text-sm text-muted-foreground">{stage?.status === "paused" ? patientRecordFactsPausedNotice(stage.notice)
        : stage?.notice || (stage?.status === "failed" || currentProgress?.document_structure?.status === "failed" ? "资料整理未完成，可查看原文。"
        : stage?.status === "running" || stage?.status === "pending" ? "正在整理资料，可先查看原文。"
        : "该版本尚无已整理的资料，可先查看原文。")}</p> : null}
      {dimension === "lab_result" && items ? <div className="flex flex-wrap items-end gap-3">
        <label className="text-sm">按项目名筛选
          <Input value={nameFilter} onChange={event => setNameFilter(event.target.value)} className="mt-1 w-56" />
        </label>
        <label className="flex items-center gap-2 pb-2 text-sm">
          <input type="checkbox" checked={reviewOnly} onChange={event => setReviewOnly(event.target.checked)} />只看待核对
        </label>
      </div> : null}
      {listError ? <p role="alert" className="text-sm text-destructive">{label}暂时无法读取：{listError}
        <Button size="sm" variant="outline" onClick={() => setRefresh(value => value + 1)}>重试</Button>
      </p> : null}
      {published && !listError ? factsUnavailable ? <p role="status" className="text-sm text-muted-foreground">
        这份病历的整理结果暂不可读取，可先查看原文。
      </p> : items === null ? <p role="status" className="text-sm">正在读取{label}…</p> : shown.length ? (
        dimension === "lab_result" ? <LabTable items={shown} onLocate={onLocate} canReadRaw={canReadRaw} />
          : <FactTable dimension={dimension} items={shown} onLocate={onLocate} canReadRaw={canReadRaw} reviewCovered={allMedicationsNeedReview} />
      ) : <p className="text-sm text-muted-foreground">
        {nameFilter || reviewOnly ? "没有符合筛选条件的记录。" : `这份病历中暂未整理到${label}记录。`}
      </p> : null}
      {dimension === "medication_order" && (page > 1 || (total ?? 0) > MEDICATION_PAGE_SIZE) ? <div className="flex items-center gap-2 text-sm">
        <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(value => value - 1)}>上一页</Button>
        <span>第 {page} 页{total !== null ? ` · 共 ${total} 条` : ""}</span>
        <Button size="sm" variant="outline" disabled={total === null || page * MEDICATION_PAGE_SIZE >= total} onClick={() => setPage(value => value + 1)}>下一页</Button>
      </div> : null}
    </section>
  );
}
