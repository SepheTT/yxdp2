"use client";

import React from "react";
import { Label } from "@/components/ui/label";
import { Checkbox } from "@/components/ui/checkbox";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { ReasoningUnit, SectionSelector, FactSelector } from "./types";

type Props = {
  unit: ReasoningUnit;
  onChange: (updates: Partial<ReasoningUnit>) => void;
};

/** Business-friendly labels for semantic roles */
const SECTION_ROLE_OPTIONS = [
  { value: "admission_record", label: "入院记录" },
  { value: "orders", label: "医嘱单" },
  { value: "discharge_summary", label: "出院记录" },
  { value: "diagnostic_report", label: "检查检验报告" },
  { value: "daily_progress_note", label: "日常病程记录" },
  { value: "initial_progress_note", label: "首次病程记录" },
  { value: "attending_round_note", label: "查房记录" },
  { value: "cover_sheet", label: "病案首页" },
  { value: "consent_form", label: "知情同意书" },
  { value: "procedure_note", label: "手术记录" },
  { value: "nursing_note", label: "护理记录" },
  { value: "consultation_note", label: "会诊记录" },
];

const FACT_OPTIONS = [
  { path: "patient_facts.medications", label: "用药列表", alias: "medications" },
  { path: "patient_facts.diagnoses", label: "诊断", alias: "diagnoses" },
  { path: "patient_facts.lab_results", label: "检验结果", alias: "lab_results" },
  { path: "patient_facts.vitals", label: "生命体征", alias: "vitals" },
  { path: "patient_facts.allergies", label: "过敏史", alias: "allergies" },
  { path: "patient_facts.procedures", label: "手术/操作", alias: "procedures" },
  { path: "clinical_typing.stroke_type", label: "卒中分型", alias: "stroke_type" },
  { path: "clinical_typing.af_present", label: "房颤状态", alias: "af_present" },
  { path: "clinical_typing.primary_problem_tags", label: "主要问题标签", alias: "problem_tags" },
  { path: "clinical_typing.acute_flags", label: "急性标志", alias: "acute_flags" },
];

export function ReasoningDataTab({ unit, onChange }: Props) {
  // Current selected roles
  const selectedRoles = new Set(
    unit.section_selectors
      .filter((s) => s.by === "semantic_role")
      .flatMap((s) => s.values),
  );

  // Current selected facts
  const selectedFacts = new Set(unit.fact_selectors.map((f) => f.path));

  const toggleRole = (role: string) => {
    const next = new Set(selectedRoles);
    if (next.has(role)) next.delete(role);
    else next.add(role);
    const newSelectors: SectionSelector[] = next.size > 0
      ? [{ by: "semantic_role", values: Array.from(next), required: true }]
      : [];
    onChange({ section_selectors: newSelectors });
  };

  const toggleFact = (path: string) => {
    const option = FACT_OPTIONS.find((f) => f.path === path);
    if (!option) return;
    let newFacts: FactSelector[];
    if (selectedFacts.has(path)) {
      newFacts = unit.fact_selectors.filter((f) => f.path !== path);
    } else {
      newFacts = [...unit.fact_selectors, { path, required: true, alias: option.alias }];
    }
    onChange({ fact_selectors: newFacts });
  };

  return (
    <div className="space-y-4 p-3">
      {/* Section selectors */}
      <Card>
        <CardHeader className="py-2 px-3">
          <CardTitle className="text-xs">文书依赖</CardTitle>
          <p className="text-[10px] text-muted-foreground">选择这个单元需要查看哪些文书</p>
        </CardHeader>
        <CardContent className="px-3 pb-3">
          <div className="grid grid-cols-2 gap-2">
            {SECTION_ROLE_OPTIONS.map((opt) => (
              <label key={opt.value} className="flex items-center gap-2 text-xs cursor-pointer">
                <Checkbox
                  checked={selectedRoles.has(opt.value)}
                  onCheckedChange={() => toggleRole(opt.value)}
                />
                {opt.label}
              </label>
            ))}
          </div>
        </CardContent>
      </Card>

      {/* Fact selectors */}
      <Card>
        <CardHeader className="py-2 px-3">
          <CardTitle className="text-xs">事实依赖</CardTitle>
          <p className="text-[10px] text-muted-foreground">选择这个单元需要哪些已提取的患者信息</p>
        </CardHeader>
        <CardContent className="px-3 pb-3">
          <div className="grid grid-cols-2 gap-2">
            {FACT_OPTIONS.map((opt) => (
              <label key={opt.path} className="flex items-center gap-2 text-xs cursor-pointer">
                <Checkbox
                  checked={selectedFacts.has(opt.path)}
                  onCheckedChange={() => toggleFact(opt.path)}
                />
                {opt.label}
              </label>
            ))}
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
