"use client";

import { Badge } from "@/components/ui/badge";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import type { SnapshotDiff } from "@/lib/api";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  diff: SnapshotDiff | null;
};

export function SnapshotDiffSheet({ open, onOpenChange, diff }: Props) {
  if (!diff) return null;

  const rsDiff = diff.reasoning_schema_diff;
  const hasFileChanges = diff.added_files.length > 0 || diff.removed_files.length > 0 || diff.changed_files.length > 0;
  const hasRsDiff = rsDiff && (rsDiff.units_added.length > 0 || rsDiff.units_removed.length > 0 || rsDiff.units_changed.length > 0);

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent className="w-[520px] sm:w-[600px] overflow-y-auto">
        <SheetHeader>
          <SheetTitle className="text-base">版本对比</SheetTitle>
        </SheetHeader>

        <div className="space-y-4 pt-4 text-xs">
          {/* Version info */}
          <div className="flex items-center gap-3 text-muted-foreground">
            <div>
              <span className="font-mono">{diff.digest_a?.slice(0, 16)}</span>
            </div>
            <span>→</span>
            <div>
              <span className="font-mono">{diff.digest_b?.slice(0, 16)}</span>
            </div>
          </div>

          {/* Reasoning schema diff */}
          {hasRsDiff && rsDiff && (
            <div className="space-y-2">
              <div className="font-medium text-foreground">reasoning_schema 结构变化</div>

              {rsDiff.units_added.length > 0 && (
                <div className="space-y-1">
                  {rsDiff.units_added.map((uid) => (
                    <div key={uid} className="flex items-center gap-2">
                      <Badge variant="default" className="text-[10px] px-1 py-0 bg-green-600">+ unit</Badge>
                      <span className="font-mono">{uid}</span>
                    </div>
                  ))}
                </div>
              )}

              {rsDiff.units_removed.length > 0 && (
                <div className="space-y-1">
                  {rsDiff.units_removed.map((uid) => (
                    <div key={uid} className="flex items-center gap-2">
                      <Badge variant="destructive" className="text-[10px] px-1 py-0">- unit</Badge>
                      <span className="font-mono">{uid}</span>
                    </div>
                  ))}
                </div>
              )}

              {rsDiff.units_changed.length > 0 && (
                <div className="space-y-2">
                  {rsDiff.units_changed.map((uc) => (
                    <div key={uc.unit_id} className="space-y-1">
                      <div className="flex items-center gap-2">
                        <Badge variant="outline" className="text-[10px] px-1 py-0">~ unit</Badge>
                        <span className="font-mono">{uc.unit_id}</span>
                      </div>
                      <ul className="pl-6 space-y-0.5 text-muted-foreground">
                        {uc.changes.map((c, i) => (
                          <li key={i}>• {c}</li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {!hasRsDiff && (
            <div className="text-muted-foreground">reasoning_schema: 无结构变化</div>
          )}

          {/* File-level changes */}
          {hasFileChanges && (
            <div className="space-y-2">
              <div className="font-medium text-foreground">文件变化</div>
              {diff.added_files.map((f) => (
                <div key={f} className="flex items-center gap-2">
                  <Badge variant="default" className="text-[10px] px-1 py-0 bg-green-600">+</Badge>
                  <span className="font-mono">{f}</span>
                </div>
              ))}
              {diff.removed_files.map((f) => (
                <div key={f} className="flex items-center gap-2">
                  <Badge variant="destructive" className="text-[10px] px-1 py-0">-</Badge>
                  <span className="font-mono">{f}</span>
                </div>
              ))}
              {diff.changed_files.map((f) => (
                <div key={f.name} className="flex items-center gap-2">
                  <Badge variant="outline" className="text-[10px] px-1 py-0">~</Badge>
                  <span className="font-mono">{f.name}</span>
                  <span className="text-muted-foreground">{f.diff_summary}</span>
                </div>
              ))}
            </div>
          )}

          {!hasFileChanges && !hasRsDiff && (
            <div className="text-muted-foreground">两个版本内容完全相同</div>
          )}
        </div>
      </SheetContent>
    </Sheet>
  );
}
