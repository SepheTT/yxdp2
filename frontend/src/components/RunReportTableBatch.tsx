"use client";

import { useState } from "react";
import { FileText } from "lucide-react";

import { DocumentSourcePreviewDialog } from "@/components/review-detail/DocumentSourcePreviewDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";

function isObjectRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asRecord(value: unknown): Record<string, unknown> {
  return isObjectRecord(value) ? value : {};
}

function asRecordArray(value: unknown): Record<string, unknown>[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter(isObjectRecord);
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value
    .map((item) => String(item ?? "").trim())
    .filter(Boolean);
}

function numberValue(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) ? value : 0;
}

function listLabel(items: string[], emptyLabel: string): JSX.Element {
  if (items.length === 0) {
    return <span className="text-sm text-muted-foreground">{emptyLabel}</span>;
  }
  return (
    <div className="flex flex-wrap gap-2">
      {items.map((item) => (
        <Badge key={item} variant="outline">
          {item}
        </Badge>
      ))}
    </div>
  );
}

export function RunReportTableBatch({
  report,
  runId,
}: {
  report: Record<string, unknown>;
  runId: string;
}): JSX.Element | null {
  const [selectedCellSourceId, setSelectedCellSourceId] = useState<string | null>(null);
  if (report.schema_version !== "v2") {
    return null;
  }
  const summary = asRecord(report.summary);
  const rules = asRecord(summary.rules_triggered);
  const parseRates = asRecord(summary.parse_layer_pass_rate);
  const patients = asRecordArray(report.patients);
  const metricRows = [
    ["患者数", numberValue(summary.total_patients)],
    ["处方数", numberValue(summary.total_prescriptions)],
    ["信息不足计数", numberValue(summary.insufficient_info_count)],
    ["重复用药规则命中", numberValue(rules.duplicate_medication)],
    ["用法用量规则命中", numberValue(rules.dose_out_of_range)],
    ["DDI 规则命中", numberValue(rules.ddi_pair_hit)],
  ];

  return (
    <div className="space-y-4 rounded-[12px] border border-border-faint bg-background px-4 py-4">
      <div className="flex flex-col gap-2 lg:flex-row lg:items-start lg:justify-between">
        <div>
          <div className="text-base font-semibold">
            {String(report.report_title || "PPI 表格规则筛查 Pilot 报告")}
          </div>
          <div className="mt-1 text-sm text-muted-foreground">
            {String(report.watermark || "Pilot 阶段，未完成临床签核")}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <Badge variant="info">{String(report.pilot_status || "pilot_unsigned_by_clinician")}</Badge>
          <Badge variant="outline">{String(report.runtime_adapter || "clinical_table_batch")}</Badge>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-3">
        {metricRows.map(([label, value]) => (
          <div key={String(label)} className="rounded-[10px] border border-border-faint bg-secondary px-3 py-3">
            <div className="text-xs text-muted-foreground">{label}</div>
            <div className="mt-1 text-lg font-semibold">{String(value)}</div>
          </div>
        ))}
      </div>

      {Object.keys(parseRates).length > 0 ? (
        <div className="space-y-2">
          <Label>解析层指标</Label>
          <div className="grid gap-2 md:grid-cols-2">
            {Object.entries(parseRates).map(([key, value]) => (
              <div key={key} className="flex items-center justify-between rounded-[10px] border border-border-faint px-3 py-2 text-sm">
                <span className="text-muted-foreground">{key}</span>
                <span className="font-medium">{numberValue(value).toFixed(0)}%</span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      <div className="space-y-3">
        <div className="flex items-center justify-between gap-3">
          <Label>患者分组</Label>
          <span className="text-xs text-muted-foreground">{patients.length} 组</span>
        </div>
        {patients.length === 0 ? (
          <div className="rounded-[10px] border border-border-faint px-3 py-3 text-sm text-muted-foreground">
            暂无患者分组。
          </div>
        ) : (
          patients.map((patient, patientIndex) => {
            const meta = asRecord(patient.patient_meta);
            const prescriptions = asRecordArray(patient.prescriptions);
            const ruleHits = asRecord(patient.rule_hits);
            const factsDisplay = asRecord(patient.facts_display);
            const indicationDim = asRecord(factsDisplay.indication_dim);
            const drugChoiceDim = asRecord(factsDisplay.drug_choice_dim);
            const drugClasses = asRecordArray(drugChoiceDim.drug_classes);
            const hitGroups = [
              ["重复用药", asRecordArray(ruleHits.duplicate_medication)],
              ["用法用量", asRecordArray(ruleHits.dose_out_of_range)],
              ["DDI", asRecordArray(ruleHits.ddi_pair_hit)],
            ] as const;
            const hitCount = hitGroups.reduce((sum, [, hits]) => sum + hits.length, 0);
            const insufficientFacts = asStringArray(patient.insufficient_facts);
            return (
              <details
                key={String(patient.patient_id || patientIndex)}
                className="rounded-[10px] border border-border-faint bg-white px-3 py-3"
              >
                <summary className="cursor-pointer list-none">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0">
                      <div className="font-medium">{String(patient.patient_id || `patient_${patientIndex + 1}`)}</div>
                      <div className="text-xs text-muted-foreground">
                        {String(meta.name_masked || "-")} · {prescriptions.length} 处方 · {hitCount} 规则命中
                      </div>
                    </div>
                    <Badge variant="warning">需药师复核</Badge>
                  </div>
                </summary>
                <div className="mt-4 space-y-4">
                  {prescriptions.length > 0 ? (
                    <div className="space-y-2">
                      <div className="text-xs font-medium text-muted-foreground">处方事实</div>
                      <div className="space-y-2">
                        {prescriptions.map((prescription, index) => {
                          const rawColumns = asRecord(prescription.raw_columns);
                          const normalized = asRecord(prescription.normalized);
                          return (
                            <div
                              key={String(prescription.prescription_id || index)}
                              className="rounded-[10px] border border-border-faint bg-secondary px-3 py-2 text-sm"
                            >
                              <div className="flex flex-wrap items-center gap-2">
                                <Badge variant="outline">row {String(prescription.source_row_idx || "-")}</Badge>
                                <span className="font-medium">{String(rawColumns.raw_name || "-")}</span>
                                {normalized.drug_class_normalized ? (
                                  <Badge variant="secondary">{String(normalized.drug_class_normalized)}</Badge>
                                ) : null}
                              </div>
                              <div className="mt-1 text-xs text-muted-foreground">
                                {String(normalized.frequency_normalized || "-")} · {String(normalized.route_normalized || "-")} · {String(normalized.duration_days || "-")} days
                              </div>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  ) : null}

                  <div className="grid gap-3 md:grid-cols-2">
                    <div className="rounded-[10px] border border-border-faint px-3 py-3">
                      <div className="text-xs font-medium text-muted-foreground">适应证标签</div>
                      <div className="mt-2">{listLabel(asStringArray(indicationDim.indication_tags), "暂无标签")}</div>
                    </div>
                    <div className="rounded-[10px] border border-border-faint px-3 py-3">
                      <div className="text-xs font-medium text-muted-foreground">药物分类</div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {drugClasses.length === 0 ? (
                          <span className="text-sm text-muted-foreground">暂无分类</span>
                        ) : drugClasses.map((item) => (
                          <Badge key={String(item.drug_class)} variant="outline">
                            {String(item.drug_class)} · {String(item.count || 0)}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  </div>

                  {hitGroups.some(([, hits]) => hits.length > 0) ? (
                    <div className="space-y-3">
                      {hitGroups.map(([label, hits]) => hits.length > 0 ? (
                        <div key={label} className="space-y-2">
                          <div className="text-xs font-medium text-muted-foreground">{label}</div>
                          {hits.map((hit, hitIndex) => {
                            const evidence = asRecord(hit.evidence);
                            const cellEvidence = asRecordArray(evidence.table_cell_evidences);
                            const kbEvidence = asRecordArray(evidence.kb_chunk_evidences);
                            return (
                              <div
                                key={String(hit.finding_id || `${label}-${hitIndex}`)}
                                className="rounded-[10px] border border-border-faint bg-secondary px-3 py-3 text-sm"
                              >
                                <div className="font-medium">{String(hit.display_text || hit.rule_id || "规则命中")}</div>
                                <div className="mt-1 text-xs text-muted-foreground">
                                  行号：{Array.isArray(hit.involved_source_rows) ? hit.involved_source_rows.join(", ") || "-" : "-"}
                                </div>
                                <div className="mt-2 flex flex-wrap gap-2">
                                  <Badge variant="outline">表格证据 {cellEvidence.length}</Badge>
                                  <Badge variant="outline">规则来源 {kbEvidence.length}</Badge>
                                  <Badge variant="warning">需药师复核</Badge>
                                </div>
                                {cellEvidence.length > 0 ? (
                                  <div className="mt-2 flex flex-wrap gap-2">
                                    {cellEvidence.map((cell, cellIndex) => {
                                      const sourceId = String(cell.source_id || "").trim();
                                      if (!sourceId) {
                                        return null;
                                      }
                                      const provenance = asRecord(cell.provenance);
                                      const cellLabel = String(provenance.sheet_name || "") && String(provenance.col_letter || "")
                                        ? `${String(provenance.sheet_name)} · ${String(provenance.col_letter)}${String(provenance.row_idx || "")}`
                                        : `单元格 ${cellIndex + 1}`;
                                      return (
                                        <Button
                                          key={sourceId}
                                          type="button"
                                          variant="outline"
                                          size="sm"
                                          onClick={() => setSelectedCellSourceId(sourceId)}
                                        >
                                          <FileText className="mr-2 size-4" />
                                          {cellLabel}
                                        </Button>
                                      );
                                    })}
                                  </div>
                                ) : null}
                              </div>
                            );
                          })}
                        </div>
                      ) : null)}
                    </div>
                  ) : null}

                  {insufficientFacts.length > 0 ? (
                    <div className="space-y-2">
                      <div className="text-xs font-medium text-muted-foreground">信息不足</div>
                      {listLabel(insufficientFacts, "暂无")}
                    </div>
                  ) : null}
                </div>
              </details>
            );
          })
        )}
      </div>
      <DocumentSourcePreviewDialog
        open={selectedCellSourceId !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setSelectedCellSourceId(null);
          }
        }}
        runId={runId}
        sourceKind="table_cell"
        sourceId={selectedCellSourceId}
        docTitle="表格单元格证据"
      />
    </div>
  );
}
