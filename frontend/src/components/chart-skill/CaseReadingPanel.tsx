"use client";

import { FileText, CheckCircle2, AlertCircle } from "lucide-react";
import type { ChartAuthoringSectionSummary } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  sectionSummary: ChartAuthoringSectionSummary;
  resolvedSources: Record<string, string>;
};

function sourceLabel(source: string): string {
  switch (source) {
    case "stored":
      return "已保存";
    case "preset":
      return "预设";
    case "missing":
      return "缺失";
    default:
      return source;
  }
}

function sourceBadgeVariant(
  source: string,
): "default" | "secondary" | "destructive" | "outline" {
  switch (source) {
    case "stored":
      return "default";
    case "preset":
      return "secondary";
    case "missing":
      return "destructive";
    default:
      return "outline";
  }
}

export function CaseReadingPanel({ sectionSummary, resolvedSources }: Props) {
  const sections = sectionSummary.sections || [];
  const sectionSchemaSource = resolvedSources.section_schema || "missing";

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">病例读取配置</CardTitle>
          <Badge variant={sourceBadgeVariant(sectionSchemaSource)}>
            {sourceLabel(sectionSchemaSource)}
          </Badge>
        </div>
        {sectionSummary.schema_name && (
          <p className="text-xs text-muted-foreground">
            {sectionSummary.schema_name}
            {sectionSummary.schema_id && (
              <span className="ml-1 opacity-60">({sectionSummary.schema_id})</span>
            )}
          </p>
        )}
      </CardHeader>
      <CardContent>
        {sections.length === 0 ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            尚未配置文书切分方案
          </p>
        ) : (
          <div className="space-y-1">
            <div className="text-xs text-muted-foreground mb-2">
              共 {sections.length} 种文书类型
            </div>
            <div className="grid gap-1.5">
              {sections.map((section) => (
                <div
                  key={section.section_type}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                >
                  <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">{section.section_type}</span>
                  {section.is_required ? (
                    <CheckCircle2 className="h-3.5 w-3.5 text-green-500" />
                  ) : (
                    <span className="text-xs text-muted-foreground">可选</span>
                  )}
                  {section.is_multi_instance && (
                    <span className="text-[10px] text-muted-foreground rounded bg-muted px-1">
                      多实例
                    </span>
                  )}
                  {section.keyword_count > 0 && (
                    <span className="text-[10px] text-muted-foreground">
                      {section.keyword_count} 关键词
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Other sources summary */}
        <div className="mt-4 flex gap-2 flex-wrap">
          {(["facts_contract", "report_template"] as const).map((key) => {
            const source = resolvedSources[key] || "missing";
            const label =
              key === "facts_contract" ? "事实契约" : "报告模板";
            return (
              <div
                key={key}
                className="flex items-center gap-1.5 text-xs text-muted-foreground"
              >
                {source === "missing" ? (
                  <AlertCircle className="h-3 w-3 text-amber-500" />
                ) : (
                  <CheckCircle2 className="h-3 w-3 text-green-500" />
                )}
                {label}: {sourceLabel(source)}
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}
