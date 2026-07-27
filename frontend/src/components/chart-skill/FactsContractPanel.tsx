"use client";

import { useState, useCallback } from "react";
import {
  Package,
  ChevronDown,
  ChevronRight,
  Plus,
  Trash2,
  X,
  Pencil,
  Save,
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
  onFactsContractChange: (contract: Record<string, unknown>) => void;
  severityOptions?: string[];
};

type ChecklistItem = {
  id: string;
  group?: string;
  field?: string;
  check?: string;
  rule_ref?: string;
  severity?: string;
};

type ChecklistOutput = {
  section_type?: string;
  checklist_category?: string;
  result_file_key?: string;
  checklist?: {
    section_type?: string;
    description?: string;
    items?: ChecklistItem[];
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

export function FactsContractPanel({ authoring, resolvedSources, onFactsContractChange, severityOptions = [] }: Props) {
  const contract = authoring.facts_contract as Record<string, unknown> | null;
  const source = resolvedSources.facts_contract || "missing";
  const [expandedCategory, setExpandedCategory] = useState<string | null>(null);
  const [editingItem, setEditingItem] = useState<string | null>(null); // "catIdx-itemIdx"
  const [addingToCategory, setAddingToCategory] = useState<number | null>(null);
  const [addingCategory, setAddingCategory] = useState(false);
  const [newCategoryName, setNewCategoryName] = useState("");

  const outputs = ((contract?.outputs || []) as ChecklistOutput[]);
  // enabledExtensions and requiredFacts are now edited in dedicated panels (FactBuildingPanel / sidebar)

  const updateOutputs = useCallback((newOutputs: ChecklistOutput[]) => {
    onFactsContractChange({
      ...contract,
      outputs: newOutputs,
    });
  }, [contract, onFactsContractChange]);

  // ── Item editing ──
  const updateItem = useCallback((catIdx: number, itemIdx: number, updates: Partial<ChecklistItem>) => {
    const newOutputs = [...outputs];
    const cat = { ...newOutputs[catIdx] };
    const checklist = { ...(cat.checklist || {}) };
    const items = [...(checklist.items || [])];
    items[itemIdx] = { ...items[itemIdx], ...updates };
    checklist.items = items;
    cat.checklist = checklist;
    newOutputs[catIdx] = cat;
    updateOutputs(newOutputs);
  }, [outputs, updateOutputs]);

  const removeItem = useCallback((catIdx: number, itemIdx: number) => {
    const item = outputs[catIdx]?.checklist?.items?.[itemIdx];
    const label = item?.id || `第 ${itemIdx + 1} 项`;
    if (!window.confirm(`确定删除检查项「${label}」吗？`)) return;
    const newOutputs = [...outputs];
    const cat = { ...newOutputs[catIdx] };
    const checklist = { ...(cat.checklist || {}) };
    checklist.items = (checklist.items || []).filter((_, i) => i !== itemIdx);
    cat.checklist = checklist;
    newOutputs[catIdx] = cat;
    updateOutputs(newOutputs);
    setEditingItem(null);
  }, [outputs, updateOutputs]);

  const addItem = useCallback((catIdx: number) => {
    const items = outputs[catIdx]?.checklist?.items || [];
    // Generate next ID based on existing pattern
    const prefix = items[0]?.id?.replace(/\d+$/, "") || "CK-";
    const maxNum = items.reduce((max, it) => {
      const m = it.id?.match(/(\d+)$/);
      return m ? Math.max(max, parseInt(m[1])) : max;
    }, 0);
    const newId = `${prefix}${String(maxNum + 1).padStart(2, "0")}`;

    const newOutputs = [...outputs];
    const cat = { ...newOutputs[catIdx] };
    const checklist = { ...(cat.checklist || {}) };
    checklist.items = [...(checklist.items || []), {
      id: newId,
      group: "",
      field: "",
      check: "",
      rule_ref: "",
    }];
    cat.checklist = checklist;
    newOutputs[catIdx] = cat;
    updateOutputs(newOutputs);
    setEditingItem(`${catIdx}-${(checklist.items?.length ?? 1) - 1}`);
    setAddingToCategory(null);
  }, [outputs, updateOutputs]);

  // ── Category operations ──
  const removeCategory = useCallback((catIdx: number) => {
    const name = outputs[catIdx]?.checklist_category || `第 ${catIdx + 1} 类`;
    if (!window.confirm(`确定删除整个检查类别「${name}」及其所有检查项吗？`)) return;
    updateOutputs(outputs.filter((_, i) => i !== catIdx));
    setExpandedCategory(null);
  }, [outputs, updateOutputs]);

  const addCategory = useCallback(() => {
    if (!newCategoryName.trim()) return;
    const name = newCategoryName.trim();
    const newOutput: ChecklistOutput = {
      checklist_category: name,
      section_type: name,
      result_file_key: `result_custom_${Date.now()}`,
      checklist: {
        section_type: name,
        description: "",
        items: [],
      },
    };
    updateOutputs([...outputs, newOutput]);
    setNewCategoryName("");
    setAddingCategory(false);
    setExpandedCategory(name);
  }, [newCategoryName, outputs, updateOutputs]);

  // Count total items
  const totalItems = outputs.reduce((sum, o) => sum + (o.checklist?.items?.length ?? 0), 0);

  if (!contract) {
    return (
      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-base">检查项目</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground py-2 text-center">未配置检查项目</p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">检查项目</CardTitle>
          <Badge variant={sourceBadgeVariant(source)}>{sourceLabel(source)}</Badge>
        </div>
        <p className="text-xs text-muted-foreground">
          共 {outputs.length} 类检查表，{totalItems} 个检查项。点击展开可查看和编辑每项内容。
        </p>
      </CardHeader>
      <CardContent className="space-y-2">
        {outputs.map((output, catIdx) => {
          const categoryKey = output.checklist_category || output.section_type || `output-${catIdx}`;
          const items = output.checklist?.items ?? [];
          const isExpanded = expandedCategory === categoryKey;

          // Group items
          const groups = new Map<string, { item: ChecklistItem; globalIdx: number }[]>();
          items.forEach((item, idx) => {
            const group = item.group || "未分组";
            if (!groups.has(group)) groups.set(group, []);
            groups.get(group)!.push({ item, globalIdx: idx });
          });

          return (
            <div key={catIdx} className="rounded-md border">
              {/* Category header */}
              <div
                className="flex items-center gap-2 px-3 py-2 text-sm cursor-pointer hover:bg-secondary"
                onClick={() => setExpandedCategory(isExpanded ? null : categoryKey)}
              >
                {isExpanded ? (
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                )}
                <Package className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                <span className="flex-1 font-medium">
                  {output.checklist_category || output.section_type || `检查表 ${catIdx + 1}`}
                </span>
                <span className="text-xs text-muted-foreground">{items.length} 项</span>
              </div>

              {/* Expanded items */}
              {isExpanded && (
                <div className="border-t bg-secondary">
                  {/* Description */}
                  {output.checklist?.description && (
                    <div className="px-3 py-1.5 text-xs text-muted-foreground border-b">
                      {output.checklist.description}
                    </div>
                  )}

                  {items.length === 0 ? (
                    <div className="px-3 py-4 text-xs text-muted-foreground text-center">
                      暂无检查项，点击下方按钮添加
                    </div>
                  ) : (
                    <div className="divide-y divide-faint">
                      {Array.from(groups.entries()).map(([groupName, groupItems]) => (
                        <div key={groupName}>
                          <div className="px-3 py-1.5 text-[11px] font-medium text-muted-foreground bg-secondary">
                            {groupName}
                          </div>
                          {groupItems.map(({ item, globalIdx }) => {
                            const isEditing = editingItem === `${catIdx}-${globalIdx}`;
                            return (
                              <div
                                key={item.id}
                                className="px-3 py-1.5 hover:bg-secondary group"
                              >
                                {isEditing ? (
                                  /* ── Edit mode ── */
                                  <div className="space-y-2 py-1">
                                    <div className="grid grid-cols-3 gap-2">
                                      <div>
                                        <label className="text-[10px] text-muted-foreground">编号</label>
                                        <Input className="h-7 text-xs" value={item.id}
                                          onChange={(e) => updateItem(catIdx, globalIdx, { id: e.target.value })} />
                                      </div>
                                      <div>
                                        <label className="text-[10px] text-muted-foreground">分组</label>
                                        <Input className="h-7 text-xs" value={item.group || ""}
                                          onChange={(e) => updateItem(catIdx, globalIdx, { group: e.target.value })} />
                                      </div>
                                      <div>
                                        <label className="text-[10px] text-muted-foreground">参考标注（可选）</label>
                                        <Input className="h-7 text-xs" value={item.rule_ref || ""} placeholder="辅助标注，如：指南名称。留空则由系统自动检索"
                                          onChange={(e) => updateItem(catIdx, globalIdx, { rule_ref: e.target.value })} />
                                      </div>
                                    </div>
                                    <div className="grid grid-cols-2 gap-2">
                                    <div>
                                      <label className="text-[10px] text-muted-foreground">不合格时的严重程度</label>
                                      {severityOptions.length > 0 ? (
                                        <select
                                          className="h-7 w-full rounded-md border bg-background px-2 text-xs"
                                          value={item.severity || ""}
                                          onChange={(e) => updateItem(catIdx, globalIdx, { severity: e.target.value })}
                                        >
                                          <option value="">未指定</option>
                                          {severityOptions.map((level) => (
                                            <option key={level} value={level}>{level}</option>
                                          ))}
                                        </select>
                                      ) : (
                                        <p className="text-[10px] text-muted-foreground mt-1">请先在报告模板中定义严重程度等级</p>
                                      )}
                                    </div>
                                    <div>
                                      <label className="text-[10px] text-muted-foreground">检查字段</label>
                                      <Input className="h-7 text-xs" value={item.field || ""} placeholder="如：溶栓时间窗"
                                        onChange={(e) => updateItem(catIdx, globalIdx, { field: e.target.value })} />
                                    </div>
                                    </div>
                                    <div>
                                      <label className="text-[10px] text-muted-foreground">检查内容</label>
                                      <Textarea className="text-xs min-h-[50px]" value={item.check || ""} placeholder="具体检查什么..."
                                        onChange={(e) => updateItem(catIdx, globalIdx, { check: e.target.value })} />
                                    </div>
                                    <div className="flex gap-1.5 justify-end">
                                      <Button size="sm" variant="ghost" className="h-6 text-xs text-destructive"
                                        onClick={() => removeItem(catIdx, globalIdx)}>
                                        <Trash2 className="h-3 w-3 mr-1" />删除
                                      </Button>
                                      <Button size="sm" variant="outline" className="h-6 text-xs"
                                        onClick={() => setEditingItem(null)}>
                                        <Save className="h-3 w-3 mr-1" />完成
                                      </Button>
                                    </div>
                                  </div>
                                ) : (
                                  /* ── Read mode ── */
                                  <div
                                    className="flex items-start gap-2 text-xs cursor-pointer"
                                    onClick={() => setEditingItem(`${catIdx}-${globalIdx}`)}
                                  >
                                    <span className="text-muted-foreground font-mono shrink-0 w-12">{item.id}</span>
                                    <span className="flex-1">
                                      <span className="font-medium">{item.field || "—"}</span>
                                      {item.check && (
                                        <span className="text-muted-foreground ml-1">— {item.check}</span>
                                      )}
                                    </span>
                                    {item.severity && (
                                      <Badge variant="outline" className="text-[10px] h-4 shrink-0">{item.severity}</Badge>
                                    )}
                                    {item.rule_ref && (
                                      <span className="text-[10px] text-muted-foreground shrink-0 italic">{item.rule_ref}</span>
                                    )}
                                    <Pencil className="h-3 w-3 text-muted-foreground opacity-0 group-hover:opacity-100 shrink-0" />
                                  </div>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      ))}
                    </div>
                  )}

                  {/* Add item + remove category */}
                  <div className="px-3 py-2 flex gap-2 border-t">
                    <Button size="sm" variant="outline" className="h-7 text-xs flex-1"
                      onClick={() => addItem(catIdx)}>
                      <Plus className="h-3 w-3 mr-1" />添加检查项
                    </Button>
                    <Button size="sm" variant="ghost" className="h-7 text-xs text-destructive"
                      onClick={() => removeCategory(catIdx)}>
                      <Trash2 className="h-3 w-3 mr-1" />删除此类别
                    </Button>
                  </div>
                </div>
              )}
            </div>
          );
        })}

        {/* Add category */}
        {addingCategory ? (
          <div className="flex gap-1.5 items-center">
            <Input className="h-8 text-sm flex-1" placeholder="输入检查类别名称，如「特殊人群用药评估」..."
              value={newCategoryName} onChange={(e) => setNewCategoryName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") { e.preventDefault(); addCategory(); }
                if (e.key === "Escape") setAddingCategory(false);
              }}
              autoFocus />
            <Button size="sm" className="h-8" onClick={addCategory}>添加</Button>
            <Button size="sm" variant="ghost" className="h-8" onClick={() => setAddingCategory(false)}>取消</Button>
          </div>
        ) : (
          <Button size="sm" variant="outline" className="w-full mt-2" onClick={() => setAddingCategory(true)}>
            <Plus className="h-3.5 w-3.5 mr-1" />添加检查类别
          </Button>
        )}

        {/* "必需信息"在右侧栏"系统准备工作"中配置，"扩展事实包"在"事实构建"面板中配置 */}
      </CardContent>
    </Card>
  );
}
