import React from "react";
import Link from "next/link";
import type { PatientRecordVisitField, PatientRecordVisitSummary } from "@/lib/api";

const visitFields = [
  ["admission_date", "入院日期"], ["discharge_date", "出院日期"],
  ["department", "科室"], ["diagnosis", "诊断"], ["surgery", "手术"],
] as const;

export function safeVisitTitle(record: { identifier_summary?: { identifier_type: string; raw_value: string }[] }) {
  const item = record.identifier_summary?.find(v => v.identifier_type === "medical_record_no")
    || record.identifier_summary?.find(v => ["inpatient_no", "outpatient_no"].includes(v.identifier_type));
  return item ? (item.identifier_type === "medical_record_no" ? "病案号 " : "就诊号 ") + item.raw_value : "病历记录";
}

export function RecordVisitSummary({ summary, evidenceHref }: {
  summary?: PatientRecordVisitSummary; evidenceHref?: (field: PatientRecordVisitField) => string | undefined;
}) {
  const fields = visitFields.flatMap(([key, label]) => {
    const field = summary?.[key];
    if (!field?.value.trim() || field.value.trim() === "未记录") return [];
    return [{ key, label: field.label || label, value: field.value, href: evidenceHref?.(field) }];
  });
  const evidence = fields.filter(field => field.href);
  return <div className="space-y-1 text-xs text-muted-foreground" aria-label="就诊概要">
    <div className="flex flex-wrap gap-x-3 gap-y-1">
      {fields.length ? fields.map(field => <span key={field.key}>{field.label}：{field.value}</span>) : "—"}
    </div>
    {evidence.length ? <details>
      <summary className="cursor-pointer text-primary">就诊概要出处</summary>
      <ul className="mt-1 space-y-1">
        {evidence.map(field => <li key={field.key}>
          <span>{field.label}原文：</span>
          <Link className="text-primary hover:underline" href={field.href!} prefetch={false}>{field.value}</Link>
        </li>)}
      </ul>
    </details> : null}
  </div>;
}

export function visitEvidenceHref(encounterId: string, versionId: string, field: PatientRecordVisitField) {
  const query = new URLSearchParams({ version: versionId });
  if (field.detail_id) {
    query.set("detail", field.detail_id);
    if (field.start !== undefined) query.set("start", String(field.start));
    if (field.end !== undefined) query.set("end", String(field.end));
  }
  if (field.page) query.set("page", String(field.page));
  if (field.unit_id) query.set("unit", field.unit_id);
  return field.detail_id || field.page ? "/patient-records/" + encodeURIComponent(encounterId) + "?" + query : undefined;
}
