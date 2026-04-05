"use client";

import { Scale, FileText } from "lucide-react";
import type { ChartAuthoringVersion } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

type Props = {
  version: ChartAuthoringVersion;
  ruleCount: number;
};

export function ClinicalLogicPanel({ version, ruleCount }: Props) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">临床逻辑</CardTitle>
          <Badge variant={ruleCount > 0 ? "default" : "secondary"}>
            {ruleCount} 条规则
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="flex items-start gap-2 text-sm">
          <Scale className="h-4 w-4 shrink-0 text-muted-foreground mt-0.5" />
          <div>
            <div className="font-medium">规则引擎</div>
            <p className="text-xs text-muted-foreground">
              {ruleCount > 0
                ? `已编译 ${ruleCount} 条规则（${version.validation_result || "未校验"}）`
                : "尚未编译规则，请先在 Prompt 编辑器中编写规则并编译"
              }
            </p>
          </div>
        </div>

        {version.validation_messages.length > 0 && (
          <div className="space-y-1">
            <div className="text-xs font-medium text-muted-foreground">
              校验消息
            </div>
            {version.validation_messages.slice(0, 5).map((msg, idx) => (
              <div
                key={idx}
                className="text-xs text-muted-foreground rounded bg-muted px-2 py-1"
              >
                {typeof msg === "string" ? msg : JSON.stringify(msg)}
              </div>
            ))}
            {version.validation_messages.length > 5 && (
              <div className="text-xs text-muted-foreground">
                ...还有 {version.validation_messages.length - 5} 条
              </div>
            )}
          </div>
        )}

        <div className="text-xs text-muted-foreground pt-1 border-t">
          <FileText className="inline h-3 w-3 mr-1" />
          规则编辑请使用 Prompt 编辑器，工作台显示编译结果摘要。
        </div>
      </CardContent>
    </Card>
  );
}
