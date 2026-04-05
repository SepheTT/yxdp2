"use client";

import { CheckCircle2, AlertCircle, Package } from "lucide-react";
import type { ChartAuthoringBundle } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  authoring: ChartAuthoringBundle;
  resolvedSources: Record<string, string>;
};

type ChecklistOutput = {
  section_type?: string;
  checklist_category?: string;
  checklist?: {
    items?: Array<Record<string, unknown>>;
    [key: string]: unknown;
  };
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

export function FactsContractPanel({ authoring, resolvedSources }: Props) {
  const contract = authoring.facts_contract as Record<string, unknown> | null;
  const source = resolvedSources.facts_contract || "missing";

  if (!contract) {
    return (
      <Card>
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base">事实契约</CardTitle>
            <Badge variant="destructive">缺失</Badge>
          </div>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground py-2 text-center">
            未配置事实契约
          </p>
        </CardContent>
      </Card>
    );
  }

  const outputs = (contract.outputs || []) as ChecklistOutput[];
  const enabledExtensions = (contract.enabled_extensions || []) as string[];
  const requiredFacts = (contract.required_facts || []) as string[];
  const contractId = String(contract.contract_id || "");

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">事实契约</CardTitle>
          <Badge variant={sourceBadgeVariant(source)}>
            {sourceLabel(source)}
          </Badge>
        </div>
        {contractId && (
          <p className="text-xs text-muted-foreground">{contractId}</p>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Checklist outputs */}
        {outputs.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              检查表 ({outputs.length} 类)
            </div>
            <div className="grid gap-1.5">
              {outputs.map((output, idx) => {
                const itemCount = output.checklist?.items?.length ?? 0;
                return (
                  <div
                    key={idx}
                    className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
                  >
                    <Package className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="flex-1 truncate">
                      {output.checklist_category || output.section_type || `输出 ${idx + 1}`}
                    </span>
                    <span className="text-xs text-muted-foreground">
                      {itemCount} 检查项
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Enabled extensions */}
        {enabledExtensions.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              扩展事实包
            </div>
            <div className="flex flex-wrap gap-1.5">
              {enabledExtensions.map((ext) => (
                <Badge key={ext} variant="outline" className="text-xs">
                  {ext}
                </Badge>
              ))}
            </div>
          </div>
        )}

        {/* Required facts */}
        {requiredFacts.length > 0 && (
          <div>
            <div className="text-xs font-medium text-muted-foreground mb-2">
              必需事实 ({requiredFacts.length})
            </div>
            <div className="flex flex-wrap gap-1">
              {requiredFacts.map((fact, idx) => (
                <span
                  key={idx}
                  className="inline-flex items-center gap-1 rounded bg-muted px-2 py-0.5 text-xs"
                >
                  <CheckCircle2 className="h-3 w-3 text-green-500" />
                  {fact}
                </span>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
