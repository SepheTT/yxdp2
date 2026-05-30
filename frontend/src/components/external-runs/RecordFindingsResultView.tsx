"use client";

import { useState } from "react";
import { AlertCircle, FileText } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { RecordFindingsReportV1 } from "@/lib/api";
import {
  displayText,
  evidenceItems,
  evidenceLocationText,
  evidenceQuoteText,
  evidenceSourceLabel,
  evidenceSourceTitle,
  externalResultDebugString,
  recordFindingsForRecord,
  recordFindingsRecords,
} from "./result-utils";

type Props = {
  result: RecordFindingsReportV1;
};

function countEntries(result: RecordFindingsReportV1): Array<[string, unknown]> {
  const entries: Array<[string, unknown]> = [
    ["处方", result.record_count],
    ["完成", result.completed_count],
    ["失败", result.failed_count],
    ["问题", result.finding_count],
  ];
  return entries.filter(([, value]) => value !== undefined && value !== null);
}

function recordTitle(record: Record<string, unknown>, index: number): string {
  return displayText(record.prescription_no ?? record.record_id ?? `Record ${index + 1}`);
}

function findingTitle(finding: Record<string, unknown>, index: number): string {
  return displayText(finding.title ?? finding.dimension ?? finding.rule_id ?? `Finding ${index + 1}`);
}

function EvidenceDetails({ finding }: { finding: Record<string, unknown> }): JSX.Element | null {
  const evidence = evidenceItems(finding);
  if (!evidence.length) return null;

  const displayedEvidence = evidence.slice(0, 3);
  const hiddenEvidenceCount = evidence.length - displayedEvidence.length;

  return (
    <details className="mt-3">
      <summary className="cursor-pointer text-xs font-medium text-foreground">查看原文依据 ({evidence.length})</summary>
      <div className="mt-2 space-y-2">
        {displayedEvidence.map((item, evidenceIndex) => {
          const sourceLabel = evidenceSourceLabel(item);
          const sourceTitle = evidenceSourceTitle(item);
          const locationText = evidenceLocationText(item);
          const quoteText = evidenceQuoteText(item);
          return (
            <div key={evidenceIndex} className="rounded border border-border-faint bg-muted p-2 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">{sourceLabel}</Badge>
                {sourceTitle ? <span className="min-w-0 break-words font-medium text-foreground">{sourceTitle}</span> : null}
              </div>
              {locationText ? <div className="mt-1 text-muted-foreground">{locationText}</div> : null}
              {quoteText ? <div className="mt-2 whitespace-pre-wrap text-foreground">{quoteText}</div> : null}
            </div>
          );
        })}
        {hiddenEvidenceCount > 0 ? (
          <div className="text-xs text-muted-foreground">仅显示前 3 条，另有 {hiddenEvidenceCount} 条可在 JSON 中查看。</div>
        ) : null}
      </div>
    </details>
  );
}

export function RecordFindingsResultView({ result }: Props): JSX.Element {
  const [showJson, setShowJson] = useState(false);
  const records = recordFindingsRecords(result);
  const counts = countEntries(result);

  return (
    <div className="space-y-4">
      <div className="rounded-md border border-border-faint bg-card p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{displayText(result.result_schema_version)}</Badge>
          {result.status ? <Badge variant="secondary">{displayText(result.status)}</Badge> : null}
        </div>
        {counts.length ? (
          <div className="mt-3 flex flex-wrap gap-2">
            {counts.map(([key, value]) => (
              <div key={key} className="rounded border border-border-faint bg-background px-2 py-1 text-xs">
                <span className="text-muted-foreground">{key}</span>
                <span className="ml-2 font-semibold text-foreground">{displayText(value)}</span>
              </div>
            ))}
          </div>
        ) : null}
        {result.error_message ? <p className="mt-2 text-sm text-warning-fg">{displayText(result.error_message)}</p> : null}
      </div>

      <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
        以下为 PPI-Single record_findings_v1 外部调用方所见 result，含处方字段与证据摘录，仅供审计。
      </div>

      {records.length ? (
        <div className="space-y-3">
          {records.map((record, recordIndex) => {
            const findings = recordFindingsForRecord(record);
            return (
              <div key={`${recordTitle(record, recordIndex)}:${recordIndex}`} className="rounded-md border border-border-faint bg-background p-3">
                <div className="flex flex-wrap items-center gap-2">
                  <div className="font-medium text-foreground">{recordTitle(record, recordIndex)}</div>
                  {record.status ? <Badge variant="secondary">{displayText(record.status)}</Badge> : null}
                </div>
                <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                  {record.record_id ? <span>record: {displayText(record.record_id)}</span> : null}
                  {record.patient_id ? <span>patient: {displayText(record.patient_id)}</span> : null}
                  {record.row_index ? <span>row: {displayText(record.row_index)}</span> : null}
                  {record.error_code ? <span>error: {displayText(record.error_code)}</span> : null}
                </div>
                {record.error_message ? <p className="mt-2 text-sm text-warning-fg">{displayText(record.error_message)}</p> : null}

                {findings.length ? (
                  <div className="mt-3 space-y-2">
                    {findings.map((finding, findingIndex) => (
                      <div key={`${findingTitle(finding, findingIndex)}:${findingIndex}`} className="rounded border border-border-faint bg-card p-3">
                        <div className="flex items-start gap-2">
                          <AlertCircle className="mt-0.5 size-4 shrink-0 text-warning-fg" />
                          <div className="min-w-0 flex-1">
                            <div className="font-medium text-foreground">{findingTitle(finding, findingIndex)}</div>
                            <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                              {finding.dimension ? <span>dimension: {displayText(finding.dimension)}</span> : null}
                              {finding.severity ? <span>severity: {displayText(finding.severity)}</span> : null}
                              {finding.finding_status ? <span>status: {displayText(finding.finding_status)}</span> : null}
                              {finding.rule_id ? <span>rule: {displayText(finding.rule_id)}</span> : null}
                            </div>
                            {finding.conclusion || finding.summary ? (
                              <p className="mt-2 text-sm text-foreground">{displayText(finding.conclusion ?? finding.summary)}</p>
                            ) : null}
                            {finding.trigger_reason ? (
                              <p className="mt-1 text-xs text-muted-foreground">触发原因：{displayText(finding.trigger_reason)}</p>
                            ) : null}
                            {finding.action_recommendation ? (
                              <p className="mt-1 text-xs text-muted-foreground">建议动作：{displayText(finding.action_recommendation)}</p>
                            ) : null}
                            <EvidenceDetails finding={finding} />
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <div className="mt-3 rounded border border-border-faint bg-muted p-3 text-xs text-muted-foreground">该处方未返回问题。</div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-md border border-border-faint bg-muted p-4 text-sm text-muted-foreground">
          没有 records。
        </div>
      )}

      <Button type="button" variant="outline" size="sm" onClick={() => setShowJson((value) => !value)}>
        <FileText className="size-4" />
        {showJson ? "隐藏 JSON" : "查看 JSON"}
      </Button>
      {showJson ? (
        <pre className="max-h-[360px] overflow-auto rounded-md bg-muted p-3 text-xs">{externalResultDebugString(result)}</pre>
      ) : null}
    </div>
  );
}
