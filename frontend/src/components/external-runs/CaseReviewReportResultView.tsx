"use client";

import { useState } from "react";
import { AlertCircle, FileText } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import type { CaseReviewReportV1 } from "@/lib/api";
import {
  caseReviewActionableFindings,
  caseReviewCountEntries,
  displayText,
  evidenceItems,
  evidenceLocationText,
  evidenceQuoteText,
  evidenceSourceLabel,
  evidenceSourceTitle,
  externalResultDebugString,
} from "./result-utils";

type Props = {
  result: CaseReviewReportV1;
};

function findingTitle(finding: Record<string, unknown>, index: number): string {
  return displayText(finding.title ?? finding.checkpoint_name ?? finding.check_name ?? `Finding ${index + 1}`);
}

export function CaseReviewReportResultView({ result }: Props): JSX.Element {
  const [showJson, setShowJson] = useState(false);
  const findings = caseReviewActionableFindings(result);
  const counts = caseReviewCountEntries(result);

  return (
    <div className="space-y-4">
      <div className="rounded-md border border-border-faint bg-card p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{displayText(result.final_outcome)}</Badge>
          {result.overall_risk_level ? <Badge variant="secondary">{displayText(result.overall_risk_level)}</Badge> : null}
        </div>
        {result.overall_summary ? (
          <p className="mt-2 text-sm text-foreground">{displayText(result.overall_summary)}</p>
        ) : null}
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
      </div>

      <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
        以下为外部调用方所见 result，含病历摘录，仅供审计。
      </div>

      {findings.length ? (
        <div className="space-y-3">
          {findings.map((finding, index) => {
            const evidence = evidenceItems(finding);
            const displayedEvidence = evidence.slice(0, 3);
            const hiddenEvidenceCount = evidence.length - displayedEvidence.length;
            return (
              <div key={`${findingTitle(finding, index)}:${index}`} className="rounded-md border border-border-faint bg-background p-3">
                <div className="flex items-start gap-2">
                  <AlertCircle className="mt-0.5 size-4 shrink-0 text-warning-fg" />
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-foreground">{findingTitle(finding, index)}</div>
                    <div className="mt-1 flex flex-wrap gap-2 text-xs text-muted-foreground">
                      {finding.risk_level ? <span>risk: {displayText(finding.risk_level)}</span> : null}
                      {finding.status ? <span>status: {displayText(finding.status)}</span> : null}
                      {finding.recommendation ? <span>recommendation: {displayText(finding.recommendation)}</span> : null}
                    </div>
                    {finding.reasoning ? (
                      <p className="mt-2 text-sm text-muted-foreground">{displayText(finding.reasoning)}</p>
                    ) : null}
                    {evidence.length ? (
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
                                  {sourceTitle ? <span className="font-medium text-foreground">{sourceTitle}</span> : null}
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
                    ) : null}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div className="rounded-md border border-border-faint bg-muted p-4 text-sm text-muted-foreground">
          没有 actionable findings。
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
