"use client";

import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { StructuredResultPreview } from "@/components/shared/StructuredResultPreview";

type ChartQc0603ResultPanelProps = {
  result: Record<string, unknown>;
  compact?: boolean;
};

const STATUS_META: Record<string, { label: string; badge: "success" | "danger" | "secondary" | "warning" | "outline" }> = {
  ok: { label: "全部符合", badge: "success" },
  pass: { label: "符合", badge: "success" },
  issue: { label: "不符合", badge: "danger" },
  na: { label: "不适用", badge: "secondary" },
  review_needed: { label: "需复核", badge: "warning" },
};

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function asRecordArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null && !Array.isArray(item)) : [];
}

function asString(value: unknown): string {
  return typeof value === "string" ? value : value == null ? "" : String(value);
}

function countValue(counts: Record<string, unknown>, key: string): number {
  const value = counts[key];
  return typeof value === "number" ? value : Number(value || 0);
}

function statusBadge(status: string): JSX.Element {
  const meta = STATUS_META[status] || { label: status || "-", badge: "outline" as const };
  return <Badge variant={meta.badge}>{meta.label}</Badge>;
}

export function ChartQc0603ResultPanel({ result, compact = false }: ChartQc0603ResultPanelProps): JSX.Element {
  const counts = asRecord(result.counts);
  const results = asRecordArray(result.results);
  const llmErrors = asRecordArray(result.llm_errors);
  const map = asRecord(result.medical_record_map);
  const mapCounts = asRecord(map.counts);
  const performance = asRecord(result.performance);
  const mapSource = asString(performance.map_source || map.source);
  const summary = asString(result.overall_summary);
  const visibleResults = compact ? results.slice(0, 12) : results;

  return (
    <div className="space-y-5">
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-2">
          <Badge variant="info">病历质控0603</Badge>
          {statusBadge(asString(result.final_outcome))}
        </div>
        {summary ? <p className="text-sm leading-6 text-muted-foreground">{summary}</p> : null}
        {llmErrors.length > 0 ? (
          <Alert variant="destructive">
            <AlertDescription>
              本次有 {llmErrors.length} 批 LLM 调用失败，相关检查点已转为需复核。
            </AlertDescription>
          </Alert>
        ) : null}
      </div>

      <div className="grid gap-3 md:grid-cols-4">
        {[
          ["pass", "符合"],
          ["issue", "不符合"],
          ["na", "不适用"],
          ["review_needed", "需复核"],
        ].map(([key, label]) => (
          <div key={key} className="rounded-[8px] border border-border-faint bg-secondary px-4 py-3">
            <div className="text-xs text-muted-foreground">{label}</div>
            <div className="mt-1 text-2xl font-semibold tabular-nums">{countValue(counts, key)}</div>
          </div>
        ))}
      </div>

      <div className="grid gap-3 md:grid-cols-3">
        <div className="rounded-[8px] border border-border-faint bg-background px-4 py-3 text-sm">
          <div className="text-xs text-muted-foreground">病历地图文书</div>
          <div className="mt-1 font-medium">{countValue(mapCounts, "documents")} 份</div>
        </div>
        <div className="rounded-[8px] border border-border-faint bg-background px-4 py-3 text-sm">
          <div className="text-xs text-muted-foreground">已识别文书类</div>
          <div className="mt-1 font-medium">{countValue(mapCounts, "inventory_present")} 类</div>
        </div>
        <div className="rounded-[8px] border border-border-faint bg-background px-4 py-3 text-sm">
          <div className="text-xs text-muted-foreground">识别不稳</div>
          <div className="mt-1 font-medium">{countValue(mapCounts, "inventory_uncertain")} 类</div>
        </div>
      </div>
      {mapSource || Object.keys(performance).length > 0 ? (
        <div className="rounded-[8px] border border-border-faint bg-background px-4 py-3 text-xs leading-5 text-muted-foreground">
          地图来源：
          {mapSource === "llm"
            ? "LLM-first"
            : mapSource === "llm_candidate_repair"
              ? "LLM 候选修复"
              : mapSource === "llm_candidate_augmented"
                ? "LLM 候选补全"
                : mapSource === "fallback_rule"
                  ? "规则切分 fallback"
                  : mapSource || "-"}
          {performance.map_generation_ms ? `；地图生成 ${performance.map_generation_ms}ms` : ""}
          {performance.map_llm_calls != null ? `；地图 LLM ${performance.map_llm_calls} 次` : ""}
          {performance.fact_extractor_llm_calls != null ? `；事实抽取 LLM ${performance.fact_extractor_llm_calls} 次` : ""}
          {performance.review_llm_calls != null ? `；质控 LLM ${performance.review_llm_calls} 次` : ""}
        </div>
      ) : null}

      {visibleResults.length > 0 ? (
        <div className="space-y-3">
          <div className="text-sm font-medium">质控明细</div>
          <div className="space-y-2">
            {visibleResults.map((item) => {
              const status = asString(item.status);
              const problems = asRecordArray(item.problem_items);
              return (
                <div key={asString(item.code)} className="rounded-[8px] border border-border-faint bg-background px-4 py-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{asString(item.code)}</span>
                        {statusBadge(status)}
                      </div>
                      <div className="mt-2 text-sm leading-6 text-muted-foreground">
                        {asString(item.summary) || asString(item.reasoning)}
                      </div>
                    </div>
                  </div>
                  {problems.length > 0 ? (
                    <ul className="mt-3 list-disc space-y-1 pl-5 text-sm text-muted-foreground">
                      {problems.map((problem, index) => (
                        <li key={`${asString(item.code)}-${index}`}>
                          {asString(problem.label) || asString(problem.detail)}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              );
            })}
          </div>
          {compact && results.length > visibleResults.length ? (
            <p className="text-xs text-muted-foreground">仅预览前 {visibleResults.length} 条，完整结果可在详情页查看。</p>
          ) : null}
        </div>
      ) : (
        <StructuredResultPreview value={result} label="0603 原始结果" />
      )}
    </div>
  );
}
