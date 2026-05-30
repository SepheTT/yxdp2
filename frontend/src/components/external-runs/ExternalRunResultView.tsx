"use client";

import { FileWarning } from "lucide-react";
import type { CaseReviewReportV1, ExternalRunResult, RecordFindingsReportV1 } from "@/lib/api";
import { CaseReviewReportResultView } from "./CaseReviewReportResultView";
import { RecordFindingsResultView } from "./RecordFindingsResultView";
import { externalResultDebugString, isRecordFindingsResult } from "./result-utils";

type Props = {
  result: ExternalRunResult | null | undefined;
};

function isRawUnavailable(result: ExternalRunResult): result is { schema_version: "unknown"; raw_unavailable: true } {
  return result.schema_version === "unknown" && "raw_unavailable" in result && result.raw_unavailable === true;
}

export function ExternalRunResultView({ result }: Props): JSX.Element {
  if (!result) {
    return (
      <div className="rounded-md border border-border-faint bg-muted p-4 text-sm text-muted-foreground">
        暂无 result。运行未完成或已失败时可能没有可展示结果。
      </div>
    );
  }

  if (isRawUnavailable(result)) {
    return (
      <div className="flex items-start gap-2 rounded-md border border-border-faint bg-muted p-4 text-sm text-muted-foreground">
        <FileWarning className="mt-0.5 size-4 shrink-0" />
        <div>result 数据不可用（schema 异常或 legacy 脏数据）。</div>
      </div>
    );
  }

  if (result.schema_version === "case_review_report/v1") {
    return <CaseReviewReportResultView result={result as CaseReviewReportV1} />;
  }

  if (isRecordFindingsResult(result)) {
    return <RecordFindingsResultView result={result as RecordFindingsReportV1} />;
  }

  return (
    <div className="space-y-2">
      <div className="rounded-md border border-border-faint bg-card px-3 py-2 text-xs text-muted-foreground">
        未知 schema，已安全降级展示。
      </div>
      <pre className="max-h-[420px] overflow-auto rounded-md bg-muted p-3 text-xs">{externalResultDebugString(result)}</pre>
    </div>
  );
}
