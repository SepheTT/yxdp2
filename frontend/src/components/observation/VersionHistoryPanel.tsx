"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Loader2, GitCompare, Eye } from "lucide-react";
import { toast } from "sonner";
import {
  chartStudioListSnapshots,
  chartStudioDiffSnapshots,
  chartStudioGetSnapshot,
  type SnapshotListItem,
  type SnapshotDiff,
  type SnapshotDetail,
} from "@/lib/api";
import { SnapshotDiffSheet } from "./SnapshotDiffSheet";
import { SnapshotDetailSheet } from "./SnapshotDetailSheet";

type Props = {
  skillId: string;
};

export function VersionHistoryPanel({ skillId }: Props) {
  const [snapshots, setSnapshots] = useState<SnapshotListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedA, setSelectedA] = useState<string | null>(null);
  const [selectedB, setSelectedB] = useState<string | null>(null);
  const [diffResult, setDiffResult] = useState<SnapshotDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  const [detailResult, setDetailResult] = useState<SnapshotDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState<string | null>(null);
  const [detailSheetOpen, setDetailSheetOpen] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await chartStudioListSnapshots(skillId);
      setSnapshots(data.items || []);
    } catch {
      // non-critical
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => { void load(); }, [load]);

  const handleViewDetail = async (versionId: string) => {
    setDetailLoading(versionId);
    try {
      const result = await chartStudioGetSnapshot(skillId, versionId);
      setDetailResult(result);
      setDetailSheetOpen(true);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "加载快照详情失败");
    } finally {
      setDetailLoading(null);
    }
  };

  const handleDiff = async () => {
    if (!selectedA || !selectedB || selectedA === selectedB) return;
    setDiffLoading(true);
    try {
      const result = await chartStudioDiffSnapshots(skillId, selectedA, selectedB);
      setDiffResult(result);
      setSheetOpen(true);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "对比失败");
    } finally {
      setDiffLoading(false);
    }
  };

  if (loading) {
    return <div className="flex items-center gap-2 text-xs text-muted-foreground py-2"><Loader2 className="h-3 w-3 animate-spin" /> 加载版本历史...</div>;
  }
  if (snapshots.length === 0) {
    return <div className="text-xs text-muted-foreground py-2">暂无已发布的版本快照</div>;
  }

  return (
    <div className="space-y-3">
      <div className="text-xs font-medium text-muted-foreground">版本快照历史</div>

      <div className="space-y-1.5">
        {snapshots.map((s) => {
          const isA = selectedA === s.version_id;
          const isB = selectedB === s.version_id;
          return (
            <div
              key={s.version_id}
              className={`flex items-center gap-2 rounded px-2 py-1.5 text-xs ${isA || isB ? "bg-muted" : "hover:bg-muted/50"}`}
            >
              <button
                className={`h-4 w-4 rounded-sm border text-[10px] flex items-center justify-center ${isA ? "bg-blue-500 text-white border-blue-500" : "border-muted-foreground/30"}`}
                onClick={() => setSelectedA(isA ? null : s.version_id)}
                title="选为对比基准 (A)"
              >
                {isA ? "A" : ""}
              </button>
              <button
                className={`h-4 w-4 rounded-sm border text-[10px] flex items-center justify-center ${isB ? "bg-green-500 text-white border-green-500" : "border-muted-foreground/30"}`}
                onClick={() => setSelectedB(isB ? null : s.version_id)}
                title="选为对比目标 (B)"
              >
                {isB ? "B" : ""}
              </button>
              <span className="font-mono font-medium">{s.version_label}</span>
              {s.is_published && <Badge variant="default" className="text-[10px] px-1 py-0">published</Badge>}
              <span className="text-muted-foreground font-mono text-[10px]">{s.content_digest.slice(0, 16)}</span>
              <button
                className="ml-auto text-muted-foreground hover:text-foreground transition-colors"
                onClick={() => handleViewDetail(s.version_id)}
                title="查看快照详情"
              >
                {detailLoading === s.version_id ? <Loader2 className="h-3 w-3 animate-spin" /> : <Eye className="h-3 w-3" />}
              </button>
              <span className="text-muted-foreground">{s.published_at?.slice(0, 10)}</span>
            </div>
          );
        })}
      </div>

      {selectedA && selectedB && selectedA !== selectedB && (
        <Button size="sm" variant="outline" onClick={handleDiff} disabled={diffLoading} className="gap-1 text-xs">
          {diffLoading ? <Loader2 className="h-3 w-3 animate-spin" /> : <GitCompare className="h-3 w-3" />}
          对比 {snapshots.find((s) => s.version_id === selectedA)?.version_label} → {snapshots.find((s) => s.version_id === selectedB)?.version_label}
        </Button>
      )}

      <SnapshotDiffSheet open={sheetOpen} onOpenChange={setSheetOpen} diff={diffResult} />
      <SnapshotDetailSheet open={detailSheetOpen} onOpenChange={setDetailSheetOpen} detail={detailResult} />
    </div>
  );
}
