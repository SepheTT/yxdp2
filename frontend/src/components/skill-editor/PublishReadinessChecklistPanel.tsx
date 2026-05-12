"use client";

import { AlertTriangle, Info, Wrench, X } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { PublishGateReadiness } from "@/lib/api";
import { cn } from "@/lib/utils";

type PublishReadinessChecklistPanelProps = {
  readiness: PublishGateReadiness;
  className?: string;
  onDismiss?: () => void;
};

function severityCopy(severity: string): { label: string; className: string } {
  if (severity === "warning") {
    return {
      label: "需处理",
      className: "border-warning-border bg-warning-bg text-warning-fg",
    };
  }
  if (severity === "info") {
    return {
      label: "提示",
      className: "border-info-border bg-info-bg text-info-fg",
    };
  }
  return {
    label: "发布阻塞",
    className: "border-danger-border bg-danger-bg text-danger-fg",
  };
}

export function PublishReadinessChecklistPanel({
  readiness,
  className,
  onDismiss,
}: PublishReadinessChecklistPanelProps) {
  const severity = severityCopy(readiness.severity);
  const params = Object.entries(readiness.params || {}).filter(([, value]) => value !== undefined && value !== null && String(value).trim() !== "");

  return (
    <Card className={cn("gap-0 border-danger-border/70 bg-danger-bg/40 shadow-sm", className)}>
      <CardHeader className="py-3">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-2">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger-fg" />
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <CardTitle className="text-sm">发布检查未通过</CardTitle>
                <Badge variant="outline" className={cn("text-[10px]", severity.className)}>
                  {severity.label}
                </Badge>
                <Badge variant="outline" className="max-w-full truncate font-mono text-[10px]">
                  {readiness.code}
                </Badge>
              </div>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                下面是 publish gate 返回的结构化修复项。
              </p>
            </div>
          </div>
          {onDismiss ? (
            <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={onDismiss}>
              <X className="h-3.5 w-3.5" />
            </Button>
          ) : null}
        </div>
      </CardHeader>
      <CardContent className="grid gap-3 py-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <div className="rounded-md border border-danger-border/50 bg-background/80 px-3 py-3">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <Info className="h-3.5 w-3.5 text-danger-fg" />
            缺什么
          </div>
          <p className="mt-2 text-sm leading-6 text-foreground">{readiness.message_zh}</p>
        </div>
        <div className="rounded-md border border-warning-border/60 bg-background/80 px-3 py-3">
          <div className="flex items-center gap-2 text-xs font-medium text-foreground">
            <Wrench className="h-3.5 w-3.5 text-warning-fg" />
            怎么修
          </div>
          <p className="mt-2 text-sm leading-6 text-foreground">{readiness.fix_hint_zh || "请联系管理员处理此发布阻塞。"}</p>
        </div>
        {params.length > 0 ? (
          <div className="md:col-span-2 rounded-md border border-border-faint bg-background/80 px-3 py-2">
            <div className="mb-1 text-xs font-medium text-muted-foreground">参数</div>
            <div className="flex flex-wrap gap-1.5">
              {params.map(([key, value]) => (
                <Badge key={key} variant="secondary" className="font-mono text-[10px]">
                  {key}={String(value)}
                </Badge>
              ))}
            </div>
          </div>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default PublishReadinessChecklistPanel;
