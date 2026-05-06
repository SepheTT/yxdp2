"use client";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";

export type ProductTypeOption = {
  artifactKind: string;
  title: string;
  description: string;
  enabled?: boolean;
};

const OPTIONS: ProductTypeOption[] = [
  {
    artifactKind: "inpatient_medication_record",
    title: "住院药历",
    description: "从病历生成结构化住院药历初稿。",
    enabled: true,
  },
  {
    artifactKind: "medication_review_report",
    title: "用药点评审查报告",
    description: "生成问题、依据和建议清单。",
    enabled: true,
  },
  {
    artifactKind: "treatment_plan_assessment",
    title: "治疗方案综合评估",
    description: "评估疗效、安全性和优化方向。",
    enabled: true,
  },
  {
    artifactKind: "medication_reconciliation",
    title: "用药重整",
    description: "比对入院前、住院中和出院用药差异。",
    enabled: true,
  },
];

export default function ProductTypeSelector({
  creating,
  onSelect,
}: {
  creating?: boolean;
  onSelect: (option: ProductTypeOption) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-foreground">选择产物类型</h2>
          <p className="text-xs text-muted-foreground">快速创建 artifact-first 临床方法，后续可继续编辑 skill。</p>
        </div>
        <Badge variant="secondary">v0</Badge>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {OPTIONS.map((option) => (
          <Card key={option.artifactKind} className="gap-0">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">{option.title}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="min-h-[40px] text-xs leading-5 text-muted-foreground">{option.description}</p>
              <Button
                type="button"
                size="sm"
                className="w-full"
                disabled={creating || option.enabled === false}
                onClick={() => onSelect(option)}
              >
                {creating ? "创建中..." : "创建这个 skill"}
              </Button>
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
