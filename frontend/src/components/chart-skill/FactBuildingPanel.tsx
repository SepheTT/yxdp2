"use client";

import { Blocks, Check } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Switch } from "@/components/ui/switch";
import { Label } from "@/components/ui/label";

const KNOWN_EXTENSIONS: Record<string, { name: string; description: string }> = {
  document_structure_facts_v1: {
    name: "文书结构事实",
    description: "从文书分段结果中提取结构化的文书覆盖信息",
  },
  medication_context_facts_v1: {
    name: "用药上下文事实",
    description: "从用药相关文书中聚合用药上下文信息",
  },
  gastro_facts_v1: {
    name: "消化领域事实",
    description: "从内镜报告和消化相关文书中提取事实（PPI 方向）",
  },
  neurology_facts_v1: {
    name: "神经领域事实",
    description: "从病程记录和检查报告中提取神经科相关事实（卒中方向）",
  },
};

const ALL_EXTENSION_IDS = Object.keys(KNOWN_EXTENSIONS);

type Props = {
  enabledExtensions: string[];
  onToggle: (extensionId: string, enabled: boolean) => void;
};

export function FactBuildingPanel({ enabledExtensions, onToggle }: Props) {
  const enabledSet = new Set(enabledExtensions);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">事实构建</CardTitle>
          <Badge variant="secondary">
            {enabledExtensions.length} / {ALL_EXTENSION_IDS.length} 已启用
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          选择需要启用的扩展事实包。扩展事实从文书分段中提取领域相关信息。
        </p>
        {ALL_EXTENSION_IDS.map((extId) => {
          const ext = KNOWN_EXTENSIONS[extId];
          const enabled = enabledSet.has(extId);
          return (
            <div
              key={extId}
              className="flex items-start gap-3 rounded-md border p-3"
            >
              <Switch
                id={`ext-${extId}`}
                checked={enabled}
                onCheckedChange={(checked) => onToggle(extId, checked)}
              />
              <div className="flex-1">
                <Label
                  htmlFor={`ext-${extId}`}
                  className="text-sm font-medium cursor-pointer"
                >
                  {ext.name}
                </Label>
                <p className="text-xs text-muted-foreground mt-0.5">
                  {ext.description}
                </p>
              </div>
              {enabled && (
                <Check className="h-4 w-4 text-green-500 mt-0.5 shrink-0" />
              )}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}
