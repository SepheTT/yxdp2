"use client";

import { FileOutput, Layout, AlertCircle, CheckCircle2 } from "lucide-react";
import type { ChartAuthoringBundle } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  authoring: ChartAuthoringBundle;
  resolvedSources: Record<string, string>;
};

type ReportSection = {
  key?: string;
  title?: string;
  kind?: string;
};

type ReportTemplate = {
  template_id?: string;
  template_name?: string;
  format?: string;
  sections?: ReportSection[];
  severity_order?: string[];
  footer_note?: string;
  metrics?: Array<{ key?: string; label?: string }>;
};

function sourceLabel(source: string): string {
  switch (source) {
    case "stored": return "已保存";
    case "preset": return "预设";
    case "missing": return "缺失";
    default: return source;
  }
}

function sourceBadgeVariant(source: string): "default" | "secondary" | "destructive" | "outline" {
  switch (source) {
    case "stored": return "default";
    case "preset": return "secondary";
    case "missing": return "destructive";
    default: return "outline";
  }
}

function kindLabel(kind: string): string {
  const labels: Record<string, string> = {
    metrics_table: "指标表",
    missing_required_table: "缺失文书表",
    grouped_issue_tables: "问题明细表",
    warnings_list: "警告列表",
    sections_table: "文书清单表",
  };
  return labels[kind] || kind;
}

export function ReportDesignPanel({ authoring, resolvedSources }: Props) {
  const template = authoring.report_template as ReportTemplate | null;
  const source = resolvedSources.report_template || "missing";

  if (!template) {
    return (
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">报告模板</CardTitle>
            <Badge variant="destructive">缺失</Badge>
          </div>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground py-2 text-center">
            未配置报告模板，可通过草稿生成器自动创建
          </p>
        </CardContent>
      </Card>
    );
  }

  const sections = template.sections || [];
  const severityOrder = template.severity_order || [];
  const metrics = template.metrics || [];

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">报告模板</CardTitle>
          <Badge variant={sourceBadgeVariant(source)}>
            {sourceLabel(source)}
          </Badge>
        </div>
        {template.template_name && (
          <p className="text-xs text-muted-foreground">
            {template.template_name}
            {template.format && (
              <span className="ml-1 opacity-60">({template.format})</span>
            )}
          </p>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Report sections */}
        {sections.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              报告章节 ({sections.length})
            </div>
            <div className="grid gap-1.5">
              {sections.map((section, idx) => (
                <div
                  key={section.key || idx}
                  className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                >
                  <Layout className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="flex-1 truncate">
                    {section.title || section.key || `章节 ${idx + 1}`}
                  </span>
                  {section.kind && (
                    <span className="text-[10px] text-muted-foreground rounded bg-muted px-1">
                      {kindLabel(section.kind)}
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Severity levels */}
        {severityOrder.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              严重程度等级
            </div>
            <div className="flex gap-1.5">
              {severityOrder.map((level) => (
                <Badge key={level} variant="outline" className="text-xs">
                  {level}
                </Badge>
              ))}
            </div>
          </div>
        )}

        {/* Metrics */}
        {metrics.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              统计指标 ({metrics.length})
            </div>
            <div className="flex flex-wrap gap-1">
              {metrics.map((m, idx) => (
                <span key={idx} className="text-xs rounded bg-muted px-2 py-0.5">
                  {m.label || m.key}
                </span>
              ))}
            </div>
          </div>
        )}

        {/* Footer note */}
        {template.footer_note && (
          <div className="text-xs text-muted-foreground border-t pt-2 italic">
            {template.footer_note}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
