"use client";

import React, { useCallback, useMemo, useState } from "react";
import { toast } from "sonner";
import {
  Loader2,
  Sparkles,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Package,
} from "lucide-react";
import {
  chartStudioGenerateDraft,
  type ChartDraftResponse,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";

type ChecklistItem = {
  id: string;
  group?: string;
  field?: string;
  check?: string;
  severity?: string;
};

type ChecklistCategory = {
  category_name: string;
  description?: string;
  items: ChecklistItem[];
};

type Props = {
  skillId: string;
  clinicalIntent: string;
  skillDescription?: string;
  onApplySuggestions: (draft: ChartDraftResponse, selectedItems: Map<string, Set<string>>) => void;
};

export function DraftGeneratorCard({ skillId, clinicalIntent, skillDescription, onApplySuggestions }: Props) {
  const [generating, setGenerating] = useState(false);
  const [draft, setDraft] = useState<ChartDraftResponse | null>(null);
  const [categories, setCategories] = useState<ChecklistCategory[]>([]);
  // Map<category_name, Set<item_id>> — tracks which items are selected
  const [selectedItems, setSelectedItems] = useState<Map<string, Set<string>>>(new Map());
  const [expandedCategory, setExpandedCategory] = useState<string | null>(null);

  const handleGenerate = useCallback(async () => {
    if (!clinicalIntent.trim()) {
      toast.error("请先填写临床意图");
      return;
    }
    setGenerating(true);
    try {
      const result = await chartStudioGenerateDraft(skillId, {
        clinical_intent: clinicalIntent,
        skill_description: skillDescription || "",
      });
      setDraft(result);

      // Parse reasoning_units (new format) or fall back to facts_contract
      const suggestedUnits = (result.suggested_reasoning_units || []) as Array<Record<string, unknown>>;
      let cats: ChecklistCategory[];

      if (suggestedUnits.length > 0) {
        // reasoning_units format
        cats = suggestedUnits.map((u) => ({
          category_name: String(u.unit_name || ""),
          description: String(u.task_template || ""),
          items: ((u.checkpoints || []) as ChecklistItem[]),
        }));
      } else {
        // Legacy facts_contract format
        const contract = result.suggested_facts_contract as Record<string, unknown> | undefined;
        const outputs = (contract?.outputs || []) as Array<Record<string, unknown>>;
        cats = outputs.map((o) => ({
          category_name: String(o.checklist_category || ""),
          description: String((o.checklist as Record<string, unknown>)?.description || ""),
          items: ((o.checklist as Record<string, unknown>)?.items || []) as ChecklistItem[],
        }));
      }
      setCategories(cats);

      // Default: all items selected
      const allSelected = new Map<string, Set<string>>();
      for (const cat of cats) {
        allSelected.set(cat.category_name, new Set(cat.items.map((it) => it.id)));
      }
      setSelectedItems(allSelected);
      setExpandedCategory(cats[0]?.category_name || null);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "生成失败");
    } finally {
      setGenerating(false);
    }
  }, [skillId, clinicalIntent]);

  // ── Item-level selection ──
  const toggleItem = useCallback((catName: string, itemId: string) => {
    setSelectedItems((prev) => {
      const next = new Map(prev);
      const catSet = new Set(next.get(catName) || []);
      if (catSet.has(itemId)) {
        catSet.delete(itemId);
      } else {
        catSet.add(itemId);
      }
      next.set(catName, catSet);
      return next;
    });
  }, []);

  // ── Category-level selection ──
  const toggleCategory = useCallback((catName: string, items: ChecklistItem[]) => {
    setSelectedItems((prev) => {
      const next = new Map(prev);
      const catSet = prev.get(catName) || new Set();
      const allSelected = items.every((it) => catSet.has(it.id));
      if (allSelected) {
        // Deselect all
        next.set(catName, new Set());
      } else {
        // Select all
        next.set(catName, new Set(items.map((it) => it.id)));
      }
      return next;
    });
  }, []);

  const selectAll = useCallback(() => {
    const allSelected = new Map<string, Set<string>>();
    for (const cat of categories) {
      allSelected.set(cat.category_name, new Set(cat.items.map((it) => it.id)));
    }
    setSelectedItems(allSelected);
  }, [categories]);

  const selectNone = useCallback(() => {
    setSelectedItems(new Map());
  }, []);

  // ── Counts ──
  const totalItemCount = categories.reduce((sum, c) => sum + c.items.length, 0);
  const selectedItemCount = useMemo(() => {
    let count = 0;
    for (const itemSet of selectedItems.values()) {
      count += itemSet.size;
    }
    return count;
  }, [selectedItems]);

  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="text-base">草稿生成器</CardTitle>
          <Button
            size="sm"
            variant="outline"
            disabled={generating || !clinicalIntent.trim()}
            onClick={handleGenerate}
          >
            {generating ? (
              <Loader2 className="mr-1 h-3 w-3 animate-spin" />
            ) : (
              <Sparkles className="mr-1 h-3 w-3" />
            )}
            {draft ? "重新生成" : "生成检查项"}
          </Button>
        </div>
        <p className="text-xs text-muted-foreground">
          根据临床意图自动生成检查项初稿。生成后可逐项预览，选择性采纳。
        </p>
      </CardHeader>
      <CardContent>
        {!draft ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            填写临床意图后，点击「生成检查项」开始
          </p>
        ) : categories.length === 0 ? (
          <p className="text-sm text-muted-foreground py-4 text-center">
            未生成有效检查项，请补充更具体的临床意图后重试
          </p>
        ) : (
          <div className="space-y-2">
            {/* Source badge */}
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Badge variant={draft.draft_source === "llm" ? "default" : "secondary"} className="text-[10px]">
                {draft.draft_source === "llm" ? "AI 生成" : "规则生成"}
              </Badge>
              <span>共 {totalItemCount} 个检查项</span>
            </div>

            {/* Category list */}
            {categories.map((cat) => {
              const catSet = selectedItems.get(cat.category_name) || new Set();
              const allChecked = cat.items.length > 0 && cat.items.every((it) => catSet.has(it.id));
              const someChecked = cat.items.some((it) => catSet.has(it.id));
              const isExpanded = expandedCategory === cat.category_name;
              const selectedInCat = cat.items.filter((it) => catSet.has(it.id)).length;

              return (
                <div key={cat.category_name} className="rounded-md border">
                  {/* Category header */}
                  <div className="flex items-center gap-2 px-3 py-2">
                    <Checkbox
                      checked={allChecked ? true : someChecked ? "indeterminate" : false}
                      onCheckedChange={() => toggleCategory(cat.category_name, cat.items)}
                    />
                    <div
                      className="flex items-center gap-2 flex-1 cursor-pointer"
                      onClick={() => setExpandedCategory(isExpanded ? null : cat.category_name)}
                    >
                      {isExpanded ? (
                        <ChevronDown className="h-3.5 w-3.5 text-muted-foreground" />
                      ) : (
                        <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" />
                      )}
                      <Package className="h-3.5 w-3.5 text-muted-foreground" />
                      <span className="text-sm font-medium flex-1">{cat.category_name}</span>
                      <span className="text-xs text-muted-foreground">
                        {selectedInCat}/{cat.items.length} 项
                      </span>
                    </div>
                  </div>

                  {/* Expanded items with individual checkboxes */}
                  {isExpanded && (
                    <div className="border-t bg-secondary px-3 py-2">
                      {cat.description && (
                        <p className="text-xs text-muted-foreground mb-2">{cat.description}</p>
                      )}
                      <div className="space-y-0.5">
                        {cat.items.map((item) => {
                          const isItemSelected = catSet.has(item.id);
                          return (
                            <div
                              key={item.id}
                              className={`flex items-start gap-2 text-xs py-1.5 px-1 rounded ${
                                isItemSelected ? "" : "opacity-50"
                              }`}
                            >
                              <Checkbox
                                className="mt-0.5"
                                checked={isItemSelected}
                                onCheckedChange={() => toggleItem(cat.category_name, item.id)}
                              />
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
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}

            {/* Action bar */}
            <div className="flex items-center justify-between pt-2">
              <div className="flex gap-2">
                <Button size="sm" variant="ghost" className="text-xs h-7" onClick={selectAll}>
                  全选
                </Button>
                <Button size="sm" variant="ghost" className="text-xs h-7" onClick={selectNone}>
                  全不选
                </Button>
              </div>
              <Button
                size="sm"
                disabled={selectedItemCount === 0}
                onClick={() => { if (draft) onApplySuggestions(draft, selectedItems); }}
              >
                <CheckCircle2 className="mr-1 h-3 w-3" />
                采纳选中（{selectedItemCount} 项）
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
