"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Check, Loader2, Merge } from "lucide-react";

import {
  previewDocumentTargetMerge,
  publishDocumentTargetMerge,
  type DocumentTargetMergePreview,
  type DocumentTargetMergeSelection,
} from "@/lib/api";
import type { DocumentWorkspaceRun } from "@/lib/api";
import type { DocumentReviewTarget } from "@/lib/document-review-workbench-view-model";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
  SheetTrigger,
} from "@/components/ui/sheet";

/**
 * 合并发布: a right drawer on the three-column workbench, not a second page.
 *
 * State lives here and this component sits *outside* the polled workspace list,
 * so a silent detail refresh cannot unmount it or reset a selection. Selections
 * are held by the preview's stable ids (`target_result_id`, `conflict_group_id`,
 * `candidate_id`), never by array position.
 *
 * There is deliberately no saved draft in this phase: closing the drawer
 * discards unpublished choices, and the secondary action says 取消 rather than
 * promising persistence that does not exist.
 */
export function DocumentTargetMergeDrawer({
  documentId,
  mergeableTargets,
  canMerge,
  mergeBlockReason,
  onPublished,
}: {
  documentId: string;
  mergeableTargets: Array<DocumentReviewTarget<DocumentWorkspaceRun>>;
  canMerge: boolean;
  mergeBlockReason: string;
  onPublished: (message: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [selectedResultIds, setSelectedResultIds] = useState<string[]>([]);
  const [conflictChoices, setConflictChoices] = useState<Record<string, string[]>>({});
  const [allowRegression, setAllowRegression] = useState(false);
  const [preview, setPreview] = useState<DocumentTargetMergePreview | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [needsRefresh, setNeedsRefresh] = useState(false);

  const availableResultIds = useMemo(
    () => mergeableTargets.map((target) => target.targetResult?.target_result_id || "").filter(Boolean),
    [mergeableTargets],
  );

  // A target that just went stale drops out of the selection; nothing else does.
  useEffect(() => {
    setSelectedResultIds((current) => current.filter((id) => availableResultIds.includes(id)));
  }, [availableResultIds]);

  const selections: DocumentTargetMergeSelection[] = useMemo(
    () => Object.entries(conflictChoices)
      .filter(([, ids]) => ids.length > 0)
      .map(([conflict_group_id, selected_candidate_ids]) => ({ conflict_group_id, selected_candidate_ids })),
    [conflictChoices],
  );

  const loadPreview = useCallback(async () => {
    if (!selectedResultIds.length) {
      setPreview(null);
      return;
    }
    setBusy("preview");
    setError("");
    try {
      const result = await previewDocumentTargetMerge(documentId, {
        target_result_ids: selectedResultIds,
        conflict_selections: selections,
        allow_coverage_regression: allowRegression,
      });
      setPreview(result);
      setNeedsRefresh(false);
      // Drop choices for groups this input set no longer produces.
      setConflictChoices((current) => {
        const groups = new Set(result.conflict_groups.map((group) => group.conflict_group_id));
        const next = Object.fromEntries(Object.entries(current).filter(([key]) => groups.has(key)));
        return Object.keys(next).length === Object.keys(current).length ? current : next;
      });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : String(cause));
    } finally {
      setBusy("");
    }
  }, [allowRegression, documentId, selectedResultIds, selections]);

  useEffect(() => {
    if (!open) return;
    void loadPreview();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, selectedResultIds.join("|"), JSON.stringify(selections), allowRegression]);

  function toggleResult(resultId: string, checked: boolean) {
    setSelectedResultIds((current) =>
      checked ? [...new Set([...current, resultId])] : current.filter((id) => id !== resultId),
    );
  }

  function toggleCandidate(groupId: string, candidateId: string, checked: boolean) {
    setConflictChoices((current) => {
      const existing = current[groupId] || [];
      const next = checked
        ? [...new Set([...existing, candidateId])]
        : existing.filter((id) => id !== candidateId);
      return { ...current, [groupId]: next };
    });
  }

  async function publish() {
    if (!preview || !preview.publishable) return;
    setBusy("publish");
    setError("");
    try {
      const result = await publishDocumentTargetMerge(documentId, {
        target_result_ids: selectedResultIds,
        conflict_selections: selections,
        allow_coverage_regression: allowRegression,
        expected_current_version_id: preview.expected_current_version_id,
        expected_merge_hash: preview.merge_hash,
      });
      setOpen(false);
      setSelectedResultIds([]);
      setConflictChoices({});
      setAllowRegression(false);
      setPreview(null);
      await onPublished(`已合并发布 ${result.merged_item_count} 条内容为当前整理结果 v${result.version_number}。`);
    } catch (cause) {
      // Keep the drawer and the selection: the honest recovery is an explicit
      // preview refresh, never a silent republish or a false success.
      setError(cause instanceof Error ? cause.message : String(cause));
      setNeedsRefresh(true);
    } finally {
      setBusy("");
    }
  }

  return (
    <Sheet open={open} onOpenChange={(next) => { if (!busy) setOpen(next); }}>
      <SheetTrigger asChild>
        <Button
          variant="outline"
          disabled={!canMerge}
          title={canMerge ? undefined : mergeBlockReason}
          data-testid="target-merge-trigger"
        >
          <Merge className="size-4" />合并发布
        </Button>
      </SheetTrigger>
      <SheetContent
        side="right"
        aria-describedby={undefined}
        className="!w-full !max-w-2xl overflow-y-auto"
        data-testid="target-merge-drawer"
      >
        <SheetHeader>
          <SheetTitle>合并发布</SheetTitle>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {!canMerge ? (
            <p className="text-sm text-muted-foreground" data-testid="target-merge-empty">{mergeBlockReason}</p>
          ) : null}

          <section className="space-y-2">
            <h3 className="text-sm font-semibold">选择已保存目标</h3>
            <div className="rounded-md border" data-testid="target-merge-input-list">
              {mergeableTargets.map((target) => {
                const resultId = target.targetResult?.target_result_id || "";
                return (
                  <label
                    key={resultId || target.runId}
                    className="flex cursor-pointer items-start gap-2 border-b px-3 py-2.5 text-sm last:border-b-0"
                  >
                    <Checkbox
                      checked={selectedResultIds.includes(resultId)}
                      data-testid={`target-merge-input-${resultId}`}
                      onCheckedChange={(value) => toggleResult(resultId, value === true)}
                    />
                    <span className="min-w-0">
                      <span className="block font-medium">{target.objectiveText}</span>
                      <span className="mt-0.5 block text-xs text-muted-foreground">
                        已保存 {target.targetResult?.accepted_item_count || 0} 条 · 修订 {target.targetResult?.revision}
                      </span>
                      {target.hasUpdateForMerge ? (
                        <Badge className="mt-1" variant="outline">有更新待合并</Badge>
                      ) : null}
                    </span>
                  </label>
                );
              })}
              {mergeableTargets.length === 0 ? (
                <div className="px-3 py-6 text-center text-sm text-muted-foreground">没有可合并的已保存目标。</div>
              ) : null}
            </div>
          </section>

          {busy === "preview" ? (
            <p className="flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" />正在计算合并结果…</p>
          ) : null}

          {preview ? (
            <section className="space-y-3 border-t pt-4" data-testid="target-merge-preview">
              <div className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-3">
                <div><div className="text-xs text-muted-foreground">合并后条数</div><strong data-testid="target-merge-count">{preview.merged_item_count}</strong></div>
                <div><div className="text-xs text-muted-foreground">自动去重</div><strong data-testid="target-merge-duplicates">{preview.exact_duplicate_count}</strong></div>
                <div><div className="text-xs text-muted-foreground">需选择的冲突</div><strong data-testid="target-merge-conflict-count">{preview.conflict_groups.length}</strong></div>
              </div>

              {preview.invalid_inputs.length ? (
                <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg" data-testid="target-merge-invalid-inputs">
                  有 {preview.invalid_inputs.length} 个目标已失效（原文已变化或不属于本文档），请取消勾选后重新预览。
                </div>
              ) : null}

              {preview.conflict_groups.map((group) => (
                <div key={group.conflict_group_id} className="rounded-md border p-3" data-testid={`target-merge-conflict-${group.conflict_group_id}`}>
                  <div className="text-xs text-muted-foreground">同一主题存在不同内容，请选择要保留的条目</div>
                  {(group.candidates || []).map((candidate) => (
                    <label key={candidate.candidate_id} className="mt-2 flex cursor-pointer items-start gap-2 text-sm">
                      <Checkbox
                        checked={(conflictChoices[group.conflict_group_id] || []).includes(candidate.candidate_id)}
                        data-testid={`target-merge-candidate-${candidate.candidate_id}`}
                        onCheckedChange={(value) => toggleCandidate(group.conflict_group_id, candidate.candidate_id, value === true)}
                      />
                      <span className="min-w-0">
                        <span className="block">{candidate.statement_text}</span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">
                          来自「{candidate.objective_text}」{candidate.page_numbers.length ? ` · 第 ${candidate.page_numbers.join(", ")} 页` : ""}
                        </span>
                      </span>
                    </label>
                  ))}
                  {(conflictChoices[group.conflict_group_id] || []).length === 0 ? (
                    <p className="mt-2 text-xs text-warning-fg" data-testid={`target-merge-conflict-unresolved-${group.conflict_group_id}`}>
                      尚未选择保留项。
                    </p>
                  ) : null}
                </div>
              ))}

              {preview.coverage_comparison.regression ? (
                <label className="flex items-start gap-2 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  <Checkbox
                    checked={allowRegression}
                    data-testid="target-merge-allow-regression"
                    onCheckedChange={(value) => setAllowRegression(value === true)}
                  />
                  <span>
                    合并结果覆盖小于当前整理结果（{(preview.coverage_comparison.reasons || []).join("、")}）。
                    确认后才能发布。
                  </span>
                </label>
              ) : null}
            </section>
          ) : null}

          {error ? <p className="text-sm text-danger-fg" data-testid="target-merge-error">{error}</p> : null}
          {needsRefresh ? (
            <Button variant="outline" size="sm" data-testid="target-merge-refresh" onClick={() => void loadPreview()}>
              刷新合并预览
            </Button>
          ) : null}

          <div className="flex justify-end gap-2 border-t pt-4">
            {/* 一期不做持久草稿：关闭即丢弃未发布的选择，所以这里只能是取消。 */}
            <Button variant="ghost" disabled={Boolean(busy)} onClick={() => setOpen(false)}>取消</Button>
            <Button
              data-testid="target-merge-publish"
              disabled={!preview?.publishable || Boolean(busy) || needsRefresh}
              onClick={() => void publish()}
            >
              {busy === "publish" ? <Loader2 className="size-4 animate-spin" /> : <Check className="size-4" />}
              合并并发布为当前整理结果
            </Button>
          </div>
        </div>
      </SheetContent>
    </Sheet>
  );
}
