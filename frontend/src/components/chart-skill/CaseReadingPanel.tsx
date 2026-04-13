"use client";

import { useState, useCallback } from "react";
import {
  FileText,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Plus,
  Trash2,
  X,
} from "lucide-react";
import type { ChartAuthoringBundle } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";

/** Matches the normalized section_schema.sections[*] from backend */
type SectionDef = {
  section_type: string;
  is_required: boolean;
  is_multi_instance: boolean;
  keywords: string[];
  semantic_roles: string[];
  checklist_category: string | null;
};

type Props = {
  authoring: ChartAuthoringBundle;
  resolvedSources: Record<string, string>;
  onSectionSchemaChange: (schema: Record<string, unknown>) => void;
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

const ROLE_LABELS: Record<string, string> = {
  cover_sheet: "病案首页",
  administrative_summary: "管理摘要",
  admission_record: "入院记录",
  history_and_physical: "病史与体检",
  initial_progress_note: "首次病程",
  daily_progress_note: "日常病程",
  attending_round_note: "查房记录",
  discharge_summary: "出院摘要",
  procedure_note: "手术/操作",
  consent_form: "知情同意",
  diagnostic_report: "检查检验",
  identity_confirmation: "身份确认",
  nursing_note: "护理记录",
  orders: "医嘱",
  // Legacy roles from old schema
  history_source: "病史来源",
  timeline_source: "时间线来源",
  diagnosis_source: "诊断来源",
  medication_source: "用药来源",
  lab_source: "检验来源",
  imaging_source: "影像来源",
  pathology_source: "病理来源",
  endoscopy_source: "内镜来源",
  procedure_source: "操作来源",
  discharge_source: "出院来源",
  consent_source: "同意书来源",
  form_source: "表单来源",
};

export function CaseReadingPanel({ authoring, resolvedSources, onSectionSchemaChange }: Props) {
  const schema = authoring.section_schema as Record<string, unknown> | null;
  const source = resolvedSources.section_schema || "missing";
  const sections: SectionDef[] = ((schema?.sections || []) as SectionDef[]);
  const [expandedIdx, setExpandedIdx] = useState<number | null>(null);
  const [newKeyword, setNewKeyword] = useState("");
  const [addingSectionName, setAddingSectionName] = useState("");
  const [showAddSection, setShowAddSection] = useState(false);

  const updateSections = useCallback((updatedSections: SectionDef[]) => {
    onSectionSchemaChange({
      ...schema,
      sections: updatedSections,
    });
  }, [schema, onSectionSchemaChange]);

  const toggleRequired = useCallback((idx: number) => {
    const updated = [...sections];
    updated[idx] = { ...updated[idx], is_required: !updated[idx].is_required };
    updateSections(updated);
  }, [sections, updateSections]);

  const toggleMultiInstance = useCallback((idx: number) => {
    const updated = [...sections];
    updated[idx] = { ...updated[idx], is_multi_instance: !updated[idx].is_multi_instance };
    updateSections(updated);
  }, [sections, updateSections]);

  const removeKeyword = useCallback((sectionIdx: number, kwIdx: number) => {
    const kw = sections[sectionIdx]?.keywords?.[kwIdx] ?? "";
    if (!window.confirm(`确定删除关键词「${kw}」吗？`)) return;
    const updated = [...sections];
    const sec = { ...updated[sectionIdx] };
    sec.keywords = (sec.keywords ?? []).filter((_, i) => i !== kwIdx);
    updated[sectionIdx] = sec;
    updateSections(updated);
  }, [sections, updateSections]);

  const addKeyword = useCallback((sectionIdx: number, keyword: string) => {
    if (!keyword.trim()) return;
    const updated = [...sections];
    const sec = { ...updated[sectionIdx] };
    sec.keywords = [...(sec.keywords ?? []), keyword.trim()];
    updated[sectionIdx] = sec;
    updateSections(updated);
    setNewKeyword("");
  }, [sections, updateSections]);

  const removeSection = useCallback((idx: number) => {
    const name = sections[idx]?.section_type ?? "此文书";
    if (!window.confirm(`确定移除「${name}」吗？移除后该文书类型将不再被识别和检查。`)) return;
    updateSections(sections.filter((_, i) => i !== idx));
    if (expandedIdx === idx) setExpandedIdx(null);
  }, [sections, updateSections, expandedIdx]);

  const addSection = useCallback(() => {
    if (!addingSectionName.trim()) return;
    const newSec: SectionDef = {
      section_type: addingSectionName.trim(),
      is_required: false,
      is_multi_instance: false,
      keywords: [addingSectionName.trim()],
      semantic_roles: [],
      checklist_category: null,
    };
    updateSections([...sections, newSec]);
    setAddingSectionName("");
    setShowAddSection(false);
    setExpandedIdx(sections.length);
  }, [addingSectionName, sections, updateSections]);

  if (!schema) {
    return (
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">病例读取配置</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground py-4 text-center">
            尚未配置文书切分方案
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">病例读取配置</CardTitle>
          <Badge variant={sourceBadgeVariant(source)}>
            {sourceLabel(source)}
          </Badge>
        </div>
        <p className="text-xs text-muted-foreground">
          配置要识别哪些文书类型、哪些是必需的、用什么关键词匹配
        </p>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="text-xs text-muted-foreground mb-1">
          共 {sections.length} 种文书类型
        </div>

        {sections.map((section, idx) => {
          const isExpanded = expandedIdx === idx;
          const keywords = section.keywords ?? [];
          return (
            <div key={idx} className="rounded-md border">
              {/* Section header - always visible */}
              <div
                className="flex items-center gap-2 px-3 py-2 text-sm cursor-pointer hover:bg-secondary"
                onClick={() => setExpandedIdx(isExpanded ? null : idx)}
              >
                {isExpanded ? (
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                )}
                <FileText className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="flex-1 font-medium">{section.section_type}</span>
                {section.is_required ? (
                  <Badge variant="default" className="text-[10px] h-5">必需</Badge>
                ) : (
                  <Badge variant="outline" className="text-[10px] h-5">可选</Badge>
                )}
                {section.is_multi_instance && (
                  <Badge variant="secondary" className="text-[10px] h-5">多实例</Badge>
                )}
                <span className="text-[10px] text-muted-foreground">
                  {keywords.length} 关键词
                </span>
              </div>

              {/* Expanded detail */}
              {isExpanded && (
                <div className="border-t px-3 py-3 space-y-3 bg-secondary">
                  {/* Required / Multi-instance toggles */}
                  <div className="flex gap-6">
                    <label className="flex items-center gap-2 text-xs">
                      <Switch
                        checked={section.is_required}
                        onCheckedChange={() => toggleRequired(idx)}
                      />
                      必需文书
                    </label>
                    <label className="flex items-center gap-2 text-xs">
                      <Switch
                        checked={section.is_multi_instance}
                        onCheckedChange={() => toggleMultiInstance(idx)}
                      />
                      允许多份
                    </label>
                  </div>

                  {/* Keywords - visible and editable */}
                  <div>
                    <div className="text-xs font-medium text-muted-foreground mb-1.5">
                      识别关键词（系统用这些词在病历中定位此类文书）
                    </div>
                    <div className="flex flex-wrap gap-1.5 mb-2">
                      {keywords.map((kw, kwIdx) => (
                        <span
                          key={kwIdx}
                          className="inline-flex items-center gap-1 rounded-full bg-background border px-2.5 py-1 text-xs"
                        >
                          {kw}
                          <button
                            onClick={(e) => { e.stopPropagation(); removeKeyword(idx, kwIdx); }}
                            className="text-muted-foreground hover:text-destructive ml-0.5"
                          >
                            <X className="h-3 w-3" />
                          </button>
                        </span>
                      ))}
                      {keywords.length === 0 && (
                        <span className="text-xs text-muted-foreground italic">暂无关键词</span>
                      )}
                    </div>
                    <div className="flex gap-1.5">
                      <Input
                        className="h-7 text-xs flex-1"
                        placeholder="输入新关键词，按回车添加..."
                        value={expandedIdx === idx ? newKeyword : ""}
                        onChange={(e) => setNewKeyword(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            addKeyword(idx, newKeyword);
                          }
                        }}
                      />
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7 text-xs"
                        onClick={() => addKeyword(idx, newKeyword)}
                      >
                        添加
                      </Button>
                    </div>
                  </div>

                  {/* Semantic roles */}
                  {(section.semantic_roles ?? []).length > 0 && (
                    <div>
                      <div className="text-xs font-medium text-muted-foreground mb-1.5">
                        文书角色（标识这类文书在质控中承担的作用）
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        {(section.semantic_roles ?? []).map((role) => (
                          <Badge key={role} variant="outline" className="text-[11px]">
                            {ROLE_LABELS[role] || role}
                          </Badge>
                        ))}
                      </div>
                    </div>
                  )}

                  {/* Checklist category */}
                  {section.checklist_category && (
                    <div className="text-xs text-muted-foreground">
                      <CheckCircle2 className="inline h-3 w-3 text-green-500 mr-1" />
                      关联检查表：{section.checklist_category}
                    </div>
                  )}
                  {!section.checklist_category && (
                    <div className="text-xs text-muted-foreground italic">
                      此文书类型无关联检查表（仅识别和分段，不做逐项检查）
                    </div>
                  )}

                  {/* Remove button */}
                  <div className="flex justify-end">
                    <Button
                      size="sm"
                      variant="ghost"
                      className="h-7 text-xs text-destructive hover:text-destructive"
                      onClick={(e) => { e.stopPropagation(); removeSection(idx); }}
                    >
                      <Trash2 className="h-3 w-3 mr-1" />
                      移除此文书
                    </Button>
                  </div>
                </div>
              )}
            </div>
          );
        })}

        {/* Add section */}
        {showAddSection ? (
          <div className="flex gap-1.5 items-center">
            <Input
              className="h-8 text-sm flex-1"
              placeholder="输入文书类型名称，如「手术记录」「护理记录」..."
              value={addingSectionName}
              onChange={(e) => setAddingSectionName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); addSection(); }
                if (e.key === "Escape") setShowAddSection(false);
              }}
              autoFocus
            />
            <Button size="sm" className="h-8" onClick={addSection}>添加</Button>
            <Button size="sm" variant="ghost" className="h-8" onClick={() => setShowAddSection(false)}>取消</Button>
          </div>
        ) : (
          <Button
            size="sm"
            variant="outline"
            className="w-full mt-2"
            onClick={() => setShowAddSection(true)}
          >
            <Plus className="h-3.5 w-3.5 mr-1" />
            添加文书类型
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
