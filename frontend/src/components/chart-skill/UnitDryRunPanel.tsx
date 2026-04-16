"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { Badge } from "@/components/ui/badge";
import { Loader2, Play } from "lucide-react";
import { toast } from "sonner";
import { chartStudioDryRunUnit, listSkillRuns, type DryRunUnitResult } from "@/lib/api";
import { CheckpointOutcomesPanel } from "@/components/observation/CheckpointOutcomesPanel";

type ReasoningUnit = {
  unit_id: string;
  unit_name: string;
  unit_type: string;
  checkpoints: Array<{ id?: string; check?: string }>;
};

type Props = {
  skillId: string;
  versionId?: string | null;
  units: ReasoningUnit[];
};

type CaseOption = { case_id: string; case_name: string; created_at: string };

export function UnitDryRunPanel({ skillId, versionId, units }: Props) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const [selectedUnitId, setSelectedUnitId] = useState("");
  const [caseId, setCaseId] = useState("");
  const [recentCases, setRecentCases] = useState<CaseOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<DryRunUnitResult | null>(null);

  // Load recent cases when sheet opens (deduplicated by case_id)
  const loadRecentCases = useCallback(async () => {
    try {
      const data = await listSkillRuns({ page_size: 20 });
      const seen = new Set<string>();
      const cases: CaseOption[] = [];
      for (const r of data.items ?? []) {
        const id = r.case_id;
        if (!id || seen.has(id)) continue;
        seen.add(id);
        cases.push({ case_id: id, case_name: r.case_name || id, created_at: r.created_at || "" });
        if (cases.length >= 10) break;
      }
      setRecentCases(cases);
      if (cases.length > 0 && !caseId) setCaseId(cases[0].case_id);
    } catch { /* non-critical */ }
  }, [caseId]);

  useEffect(() => { if (sheetOpen) void loadRecentCases(); }, [sheetOpen, loadRecentCases]);

  if (!units.length || !versionId) return null;

  const handleDryRun = async () => {
    if (!selectedUnitId || !caseId || !versionId) return;
    setLoading(true);
    setResult(null);
    try {
      const data = await chartStudioDryRunUnit(skillId, {
        version_id: versionId,
        unit_id: selectedUnitId,
        case_id: caseId,
      });
      setResult(data);
      toast.success(`试跑完成：${data.unit_name}（${data.duration_ms}ms）`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "试跑失败");
    } finally {
      setLoading(false);
    }
  };

  const openDryRun = (unitId: string) => {
    setSelectedUnitId(unitId);
    setResult(null);
    setSheetOpen(true);
  };

  return (
    <>
      {/* Per-unit dry-run buttons */}
      <div className="flex flex-wrap gap-2 pt-2">
        {units.map((u) => (
          <Button
            key={u.unit_id}
            variant="outline"
            size="sm"
            className="text-xs gap-1"
            onClick={() => openDryRun(u.unit_id)}
          >
            <Play className="h-3 w-3" />
            试跑 {u.unit_name}
          </Button>
        ))}
      </div>

      {/* Dry-run Sheet */}
      <Sheet open={sheetOpen} onOpenChange={setSheetOpen}>
        <SheetContent className="w-[520px] sm:w-[600px] overflow-y-auto">
          <SheetHeader>
            <SheetTitle className="text-base">
              单元试跑
              {selectedUnitId && (
                <Badge variant="outline" className="ml-2 text-xs">
                  {units.find((u) => u.unit_id === selectedUnitId)?.unit_name || selectedUnitId}
                </Badge>
              )}
            </SheetTitle>
          </SheetHeader>

          <div className="space-y-4 pt-4">
            {/* Case selector */}
            <div className="space-y-1.5">
              <Label className="text-xs">选择病例</Label>
              {recentCases.length > 0 && (
                <Select value={caseId} onValueChange={setCaseId}>
                  <SelectTrigger className="h-8 text-xs">
                    <SelectValue placeholder="选择最近的病例..." />
                  </SelectTrigger>
                  <SelectContent>
                    {recentCases.map((c) => (
                      <SelectItem key={c.case_id} value={c.case_id} className="text-xs">
                        {c.case_name} ({c.created_at.slice(0, 10)})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              )}
              <Input
                className="h-8 text-xs font-mono"
                placeholder="或手动输入 case_id..."
                value={caseId}
                onChange={(e) => setCaseId(e.target.value.trim())}
              />
            </div>

            {/* Execute button */}
            <Button
              size="sm"
              onClick={handleDryRun}
              disabled={loading || !selectedUnitId || !caseId}
            >
              {loading ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <Play className="mr-1 h-3 w-3" />}
              {loading ? "正在执行..." : "执行试跑"}
            </Button>

            {/* Results */}
            {result && (
              <div className="space-y-3 pt-2 border-t">
                <div className="flex items-center gap-2 text-xs text-muted-foreground">
                  <Badge variant="outline">{result.unit_name}</Badge>
                  <span>{result.duration_ms}ms</span>
                </div>
                <CheckpointOutcomesPanel
                  outcomes={result.checkpoint_outcomes}
                  llmEvents={result.llm_events}
                />
              </div>
            )}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
