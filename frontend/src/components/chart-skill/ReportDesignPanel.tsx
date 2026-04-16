"use client";

import React, { useState, useCallback } from "react";
import {
  FileOutput,
  Layout,
  ChevronDown,
  ChevronRight,
  ChevronUp,
  Plus,
  Trash2,
  GripVertical,
  X,
} from "lucide-react";
import type { ChartAuthoringBundle } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";

type Props = {
  authoring: ChartAuthoringBundle;
  resolvedSources: Record<string, string>;
  onReportTemplateChange: (template: Record<string, unknown>) => void;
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

const KIND_OPTIONS = [
  { value: "metrics_table", label: "指标汇总表" },
  { value: "medication_summary", label: "用药摘要" },
  { value: "stroke_summary", label: "诊断摘要" },
  { value: "missing_required_table", label: "缺失文书表" },
  { value: "grouped_issue_tables", label: "问题明细表" },
  { value: "recommendations", label: "建议" },
  { value: "warnings_list", label: "警告列表" },
  { value: "sections_table", label: "文书清单表" },
];

function kindLabel(kind: string): string {
  return KIND_OPTIONS.find((o) => o.value === kind)?.label || kind;
}

export function ReportDesignPanel({ authoring, resolvedSources, onReportTemplateChange }: Props) {
  const template = (authoring.report_template || {}) as ReportTemplate;
  const source = resolvedSources.report_template || "missing";
  const [expandedSection, setExpandedSection] = useState<number | null>(null);
  const [addingSeverity, setAddingSeverity] = useState("");
  const [showAddSection, setShowAddSection] = useState(false);
  const [newSectionTitle, setNewSectionTitle] = useState("");

  const sections = template.sections || [];
  const severityOrder = template.severity_order || [];
  const footerNote = template.footer_note || "";

  const updateTemplate = useCallback((updates: Partial<ReportTemplate>) => {
    onReportTemplateChange({ ...template, ...updates });
  }, [template, onReportTemplateChange]);

  // ── Section operations ──
  const updateSection = useCallback((idx: number, updates: Partial<ReportSection>) => {
    const next = [...sections];
    next[idx] = { ...next[idx], ...updates };
    updateTemplate({ sections: next });
  }, [sections, updateTemplate]);

  const removeSection = useCallback((idx: number) => {
    const name = sections[idx]?.title || `第 ${idx + 1} 章`;
    if (!window.confirm(`确定删除报告章节「${name}」吗？`)) return;
    updateTemplate({ sections: sections.filter((_, i) => i !== idx) });
    setExpandedSection(null);
  }, [sections, updateTemplate]);

  const moveSection = useCallback((idx: number, direction: -1 | 1) => {
    const targetIdx = idx + direction;
    if (targetIdx < 0 || targetIdx >= sections.length) return;
    const next = [...sections];
    [next[idx], next[targetIdx]] = [next[targetIdx], next[idx]];
    updateTemplate({ sections: next });
    setExpandedSection(targetIdx);
  }, [sections, updateTemplate]);

  const addSection = useCallback(() => {
    if (!newSectionTitle.trim()) return;
    const key = `custom_${Date.now()}`;
    updateTemplate({
      sections: [...sections, { key, title: newSectionTitle.trim(), kind: "grouped_issue_tables" }],
    });
    setNewSectionTitle("");
    setShowAddSection(false);
    setExpandedSection(sections.length);
  }, [newSectionTitle, sections, updateTemplate]);

  // ── Severity operations ──
  const removeSeverity = useCallback((idx: number) => {
    const level = severityOrder[idx];
    if (!window.confirm(`确定删除严重程度等级「${level}」吗？`)) return;
    updateTemplate({ severity_order: severityOrder.filter((_, i) => i !== idx) });
  }, [severityOrder, updateTemplate]);

  const addSeverity = useCallback(() => {
    if (!addingSeverity.trim()) return;
    updateTemplate({ severity_order: [...severityOrder, addingSeverity.trim()] });
    setAddingSeverity("");
  }, [addingSeverity, severityOrder, updateTemplate]);

  if (!authoring.report_template) {
    return (
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">报告模板</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground py-2 text-center">
            未配置报告模板，可通过草稿生成器自动创建
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">报告模板</CardTitle>
          <Badge variant={sourceBadgeVariant(source)}>{sourceLabel(source)}</Badge>
        </div>
        <p className="text-xs text-muted-foreground">
          配置生成报告的章节结构、严重程度分级和页脚说明
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {/* Report sections */}
        <div>
          <div className="text-xs font-medium text-muted-foreground mb-2">
            报告章节 ({sections.length})
          </div>
          <div className="space-y-1.5">
            {sections.map((section, idx) => {
              const isExpanded = expandedSection === idx;
              return (
                <div key={section.key || idx} className="rounded-md border">
                  <div
                    className="flex items-center gap-2 px-3 py-2 text-sm cursor-pointer hover:bg-secondary"
                    onClick={() => setExpandedSection(isExpanded ? null : idx)}
                  >
                    {isExpanded ? (
                      <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    ) : (
                      <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    )}
                    <Layout className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                    <span className="flex-1 font-medium">
                      {section.title || section.key || `章节 ${idx + 1}`}
                    </span>
                    {section.kind && (
                      <Badge variant="outline" className="text-[10px]">{kindLabel(section.kind)}</Badge>
                    )}
                  </div>

                  {isExpanded && (
                    <div className="border-t px-3 py-3 space-y-3 bg-secondary">
                      <div className="grid grid-cols-2 gap-2">
                        <div>
                          <label className="text-[10px] text-muted-foreground">章节标题</label>
                          <Input className="h-7 text-xs" value={section.title || ""}
                            onChange={(e) => updateSection(idx, { title: e.target.value })} />
                        </div>
                        <div>
                          <label className="text-[10px] text-muted-foreground">内容类型</label>
                          <select
                            className="h-7 w-full rounded-md border bg-background px-2 text-xs"
                            value={section.kind || ""}
                            onChange={(e) => updateSection(idx, { kind: e.target.value })}
                          >
                            <option value="">未指定</option>
                            {KIND_OPTIONS.map((opt) => (
                              <option key={opt.value} value={opt.value}>{opt.label}</option>
                            ))}
                          </select>
                        </div>
                      </div>
                      <div className="flex gap-1.5 justify-between">
                        <div className="flex gap-1">
                          <Button size="sm" variant="ghost" className="h-6 text-xs"
                            disabled={idx === 0}
                            onClick={(e) => { e.stopPropagation(); moveSection(idx, -1); }}>
                            <ChevronUp className="h-3 w-3" /> 上移
                          </Button>
                          <Button size="sm" variant="ghost" className="h-6 text-xs"
                            disabled={idx === sections.length - 1}
                            onClick={(e) => { e.stopPropagation(); moveSection(idx, 1); }}>
                            <ChevronDown className="h-3 w-3" /> 下移
                          </Button>
                        </div>
                        <Button size="sm" variant="ghost" className="h-6 text-xs text-destructive"
                          onClick={(e) => { e.stopPropagation(); removeSection(idx); }}>
                          <Trash2 className="h-3 w-3 mr-1" />删除
                        </Button>
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>

          {showAddSection ? (
            <div className="flex gap-1.5 items-center mt-2">
              <Input className="h-8 text-sm flex-1" placeholder="输入章节标题，如「六、用药经济性分析」..."
                value={newSectionTitle} onChange={(e) => setNewSectionTitle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") { e.preventDefault(); addSection(); }
                  if (e.key === "Escape") setShowAddSection(false);
                }}
                autoFocus />
              <Button size="sm" className="h-8" onClick={addSection}>添加</Button>
              <Button size="sm" variant="ghost" className="h-8" onClick={() => setShowAddSection(false)}>取消</Button>
            </div>
          ) : (
            <Button size="sm" variant="outline" className="w-full mt-2" onClick={() => setShowAddSection(true)}>
              <Plus className="h-3.5 w-3.5 mr-1" />添加章节
            </Button>
          )}
        </div>

        {/* Severity levels */}
        <div>
          <div className="text-xs font-medium text-muted-foreground mb-2">
            严重程度等级（按严重度从高到低排列）
          </div>
          <div className="flex flex-wrap gap-1.5 mb-2">
            {severityOrder.map((level, idx) => (
              <span key={idx}
                className="inline-flex items-center gap-1 rounded-full bg-background border px-2.5 py-1 text-xs">
                {level}
                <button onClick={() => removeSeverity(idx)}
                  className="text-muted-foreground hover:text-destructive ml-0.5">
                  <X className="h-3 w-3" />
                </button>
              </span>
            ))}
          </div>
          <div className="flex gap-1.5">
            <Input className="h-7 text-xs flex-1" placeholder="输入等级名称，如「严重不合理」..."
              value={addingSeverity} onChange={(e) => setAddingSeverity(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); addSeverity(); }
              }} />
            <Button size="sm" variant="outline" className="h-7 text-xs" onClick={addSeverity}>添加</Button>
          </div>
        </div>

        {/* Footer note */}
        <div>
          <div className="text-xs font-medium text-muted-foreground mb-1.5">报告页脚说明</div>
          <Textarea className="text-xs min-h-[40px] resize-y" rows={2}
            placeholder="如：本报告由系统自动生成，仅供参考..."
            value={footerNote}
            onChange={(e) => updateTemplate({ footer_note: e.target.value })} />
        </div>
      </CardContent>
    </Card>
  );
}
