"use client";

import React, { useCallback, useState } from "react";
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
  onApplySuggestions: (draft: ChartDraftResponse, selectedCategories: Set<string>) => void;
};

export function DraftGeneratorCard({ skillId, clinicalIntent, onApplySuggestions }: Props) {
  const [generating, setGenerating] = useState(false);
  const [draft, setDraft] = useState<ChartDraftResponse | null>(null);
  const [categories, setCategories] = useState<ChecklistCategory[]>([]);
  const [selectedCategories, setSelectedCategories] = useState<Set<string>>(new Set());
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
      });
      setDraft(result);

      // Extract categories from suggested_facts_contract
      const contract = result.suggested_facts_contract as Record<string, unknown> | undefined;
      const outputs = (contract?.outputs || []) as Array<Record<string, unknown>>;
      const cats: ChecklistCategory[] = outputs.map((o) => ({
        category_name: String(o.checklist_category || ""),
        description: String((o.checklist as Record<string, unknown>)?.description || ""),
        items: ((o.checklist as Record<string, unknown>)?.items || []) as ChecklistItem[],
      }));
      setCategories(cats);

      // Default: all selected
      setSelectedCategories(new Set(cats.map((c) => c.category_name)));
      setExpandedCategory(cats[0]?.category_name || null);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "生成失败");
    } finally {
      setGenerating(false);
    }
  }, [skillId, clinicalIntent]);

  const toggleCategory = useCallback((name: string) => {
    setSelectedCategories((prev) => {
      const next = new Set(prev);
      if (next.has(name)) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next;
    });
  }, []);

  const selectedItemCount = categories
    .filter((c) => selectedCategories.has(c.category_name))
    .reduce((sum, c) => sum + c.items.length, 0);

  const totalItemCount = categories.reduce((sum, c) => sum + c.items.length, 0);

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
          根据临床意图自动生成检查项初稿。生成后可逐类预览、选择性采纳。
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

            {/* Category list with expandable items */}
            {categories.map((cat) => {
              const isSelected = selectedCategories.has(cat.category_name);
              const isExpanded = expandedCategory === cat.category_name;

              return (
                <div key={cat.category_name} className="rounded-md border">
                  {/* Category header */}
                  <div className="flex items-center gap-2 px-3 py-2">
                    <Checkbox
                      checked={isSelected}
                      onCheckedChange={() => toggleCategory(cat.category_name)}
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
                      <span className="text-xs text-muted-foreground">{cat.items.length} 项</span>
                    </div>
                  </div>

                  {/* Expanded items */}
                  {isExpanded && (
                    <div className="border-t bg-muted/20 px-3 py-2">
                      {cat.description && (
                        <p className="text-xs text-muted-foreground mb-2">{cat.description}</p>
                      )}
                      <div className="space-y-1">
                        {cat.items.map((item) => (
                          <div key={item.id} className="flex items-start gap-2 text-xs py-1">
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
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}

            {/* Action bar */}
            <div className="flex items-center justify-between pt-2">
              <div className="flex gap-2">
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-xs h-7"
                  onClick={() => setSelectedCategories(new Set(categories.map((c) => c.category_name)))}
                >
                  全选
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  className="text-xs h-7"
                  onClick={() => setSelectedCategories(new Set())}
                >
                  全不选
                </Button>
              </div>
              <Button
                size="sm"
                disabled={selectedCategories.size === 0}
                onClick={() => {
                  if (draft) onApplySuggestions(draft, selectedCategories);
                }}
              >
                <CheckCircle2 className="mr-1 h-3 w-3" />
                采纳选中 ({selectedItemCount} 项)
              </Button>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}
