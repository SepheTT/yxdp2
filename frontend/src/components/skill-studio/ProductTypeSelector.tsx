"use client";

import { useMemo, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";

export type ProductTypeOption = {
  artifactKind: string;
  archetype?: "linear_artifact" | "decision_tree" | "weighted_scoring";
  templateId?: string;
  title: string;
  description: string;
  enabled?: boolean;
  templateParameters?: {
    specialty_focus?: string;
    attention_points?: string[];
    allow_section_toggle?: boolean;
  };
};

export const PHASE1_INPATIENT_PRODUCT_OPTION: ProductTypeOption = {
  artifactKind: "inpatient_medication_record",
  archetype: "linear_artifact",
  title: "住院药历",
  description: "从病历生成结构化住院药历初稿。",
  enabled: true,
};

const OPTIONS: ProductTypeOption[] = [
  PHASE1_INPATIENT_PRODUCT_OPTION,
  {
    artifactKind: "clinical_decision_tree_report",
    archetype: "decision_tree",
    templateId: "ppi_sup_decision_tree_v1",
    title: "PPI/SUP 决策树",
    description: "按 SUP 高危因素判断是否建议 PPI 预防，并输出复评动作。",
    enabled: true,
  },
  {
    artifactKind: "drug_procurement_evaluation_report",
    archetype: "weighted_scoring",
    templateId: "centralized_procurement_weighted_scoring_v1",
    title: "集采药品综合评分",
    description: "按临床价值、安全性、供应与经济性计算药品综合评分。",
    enabled: true,
  },
  {
    artifactKind: "medication_review_report",
    title: "用药点评审查报告",
    description: "生成问题、依据和建议清单。Phase 1 后续开放。",
    enabled: false,
  },
  {
    artifactKind: "treatment_plan_assessment",
    title: "治疗方案综合评估",
    description: "评估疗效、安全性和优化方向。Phase 1 后续开放。",
    enabled: false,
  },
  {
    artifactKind: "medication_reconciliation",
    title: "用药重整",
    description: "比对入院前、住院中和出院用药差异。Phase 1 后续开放。",
    enabled: false,
  },
];

const SPECIALTY_OPTIONS = [
  { value: "general_inpatient_pharmacy", label: "住院药学（通用）" },
  { value: "neurology", label: "神经内科/卒中" },
  { value: "cardiology", label: "心血管" },
  { value: "gastroenterology", label: "消化/肝胆" },
  { value: "icu", label: "重症医学" },
];

export default function ProductTypeSelector({
  creating,
  draftText,
  onCreateFromDraft,
  onSelect,
}: {
  creating?: boolean;
  draftText?: string;
  onCreateFromDraft?: (option: ProductTypeOption) => void;
  onSelect: (option: ProductTypeOption) => void;
}) {
  const [specialtyFocus, setSpecialtyFocus] = useState("general_inpatient_pharmacy");
  const [attentionText, setAttentionText] = useState("用药时间轴, 治疗目标与疗效");
  const templateParameters = useMemo(() => {
    const attention_points = attentionText
      .split(/[,，]/)
      .map((item) => item.trim())
      .filter(Boolean);
    return {
      specialty_focus: specialtyFocus.trim() || "general_inpatient_pharmacy",
      attention_points,
      allow_section_toggle: false,
    };
  }, [attentionText, specialtyFocus]);
  const hasDraftText = Boolean(draftText?.trim());

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-semibold text-foreground">选择产物类型</h2>
          <p className="text-xs text-muted-foreground">快速创建 artifact-first 临床方法，先支持住院药历与 PPI/SUP 决策树。</p>
        </div>
        <Badge variant="secondary">Phase 3a</Badge>
      </div>
      <div className="grid gap-3 rounded-md border border-border-faint bg-secondary/40 p-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="artifact-specialty-focus" className="text-xs">专科/场景侧重</Label>
          <Select value={specialtyFocus} onValueChange={setSpecialtyFocus}>
            <SelectTrigger id="artifact-specialty-focus" className="h-8 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {SPECIALTY_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="artifact-attention-points" className="text-xs">生成关注点</Label>
          <Input
            id="artifact-attention-points"
            value={attentionText}
            onChange={(event) => setAttentionText(event.target.value)}
            className="h-8 text-xs"
            placeholder="用逗号分隔，例如 用药时间轴, 肝肾功能"
          />
        </div>
        <p className="text-[11px] leading-5 text-muted-foreground sm:col-span-2">
          模板参数会作为各章节生成提示，不会改变固定章节结构。
        </p>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        {OPTIONS.map((option) => (
          <Card key={option.artifactKind} className="gap-0">
            <CardHeader className="pb-2">
              <CardTitle className="text-sm">{option.title}</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <p className="min-h-[40px] text-xs leading-5 text-muted-foreground">{option.description}</p>
              {option.archetype === "decision_tree" ? (
                <div className="rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
                  条件：机械通气、凝血异常、出血史、休克/ICU、激素；输出：命中明细、风险聚合、建议动作。
                </div>
              ) : null}
              {option.archetype === "weighted_scoring" ? (
                <div className="rounded-md border border-border-faint bg-secondary/40 px-2.5 py-2 text-[11px] leading-5 text-muted-foreground">
                  指标：一致性评价、指南推荐、安全性、供应稳定性、降价幅度；输出：总分、等级、明细依据。
                </div>
              ) : null}
              <Button
                type="button"
                size="sm"
                className="w-full"
                disabled={creating || option.enabled === false}
                onClick={() => onSelect({ ...option, templateParameters })}
              >
                {creating ? "创建中..." : option.enabled === false ? "实测中" : "创建这个 skill"}
              </Button>
              {option.enabled !== false && option.archetype === "linear_artifact" && onCreateFromDraft ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="w-full"
                  disabled={creating || !hasDraftText}
                  onClick={() => onCreateFromDraft({ ...option, templateParameters })}
                >
                  根据当前描述固化
                </Button>
              ) : null}
            </CardContent>
          </Card>
        ))}
      </div>
    </div>
  );
}
