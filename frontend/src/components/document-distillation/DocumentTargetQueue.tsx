"use client";

import { Loader2 } from "lucide-react";
import type { ReactNode } from "react";

import type { DocumentWorkspaceRun } from "@/lib/api";
import {
  formatDocumentReviewProgress,
  type DocumentReviewTarget,
} from "@/lib/document-review-workbench-view-model";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

/**
 * The review page's left column: every target that is waiting for a person.
 *
 * Selecting a card only changes which target the URL identifies — it never
 * starts, retries or re-runs background work. The single serial execution slot
 * is a footer note, not a card, so a running target can never push a reviewable
 * one out of view.
 */
export function DocumentTargetQueue({
  targets,
  selectedRunId,
  onSelectTarget,
  executionNote,
  createTrigger,
  createBlockReason,
  onDiscardStaleTarget,
  discarding = false,
}: {
  targets: Array<DocumentReviewTarget<DocumentWorkspaceRun>>;
  selectedRunId: string;
  onSelectTarget: (runId: string) => void;
  executionNote?: string;
  /** The existing `TargetedDerivationDialog` trigger, owned by the page. */
  createTrigger?: ReactNode;
  createBlockReason?: string;
  onDiscardStaleTarget?: (run: DocumentWorkspaceRun) => void;
  discarding?: boolean;
}) {
  return (
    <aside
      className="border-b border-faint px-4 py-4 2xl:h-full 2xl:border-b-0 2xl:border-r"
      data-testid="document-review-target-queue"
      aria-label="整理目标队列"
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-sm font-semibold">整理目标</h3>
        {createTrigger}
      </div>
      {createBlockReason ? (
        <p className="mt-2 text-xs text-muted-foreground" data-testid="target-queue-create-blocked">
          {createBlockReason}
        </p>
      ) : null}

      <ul className="mt-3 space-y-2" role="list">
        {targets.map((target) => {
          const selected = target.runId === selectedRunId;
          return (
            <li key={target.runId}>
              <button
                type="button"
                aria-current={selected ? "true" : undefined}
                aria-label={`选择整理目标：${target.objectiveText}`}
                data-testid={`target-queue-card-${target.runId}`}
                onClick={() => onSelectTarget(target.runId)}
                className={`w-full rounded-md border px-3 py-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring ${
                  selected ? "border-foreground bg-surface-subtle" : "border-faint hover:bg-surface-hover"
                }`}
              >
                <span className="block truncate text-sm font-medium">{target.objectiveText}</span>
                <span className="mt-1 flex flex-wrap items-center gap-1.5">
                  {/* Status is a word, never a colour on its own. */}
                  <Badge
                    variant={
                      target.status === "stale" || target.status === "failed"
                        ? "warning"
                        : target.status === "saved"
                          ? "success"
                          : target.reviewReady
                            ? "success"
                            : "secondary"
                    }
                    data-testid={`target-queue-status-${target.runId}`}
                  >
                    {target.statusLabel}
                  </Badge>
                  {/* Re-saved after the merge that used it: the current 整理结果
                      still holds the older revision. */}
                  {target.hasUpdateForMerge ? (
                    <Badge variant="outline" data-testid={`target-queue-pending-merge-${target.runId}`}>
                      有更新待合并
                    </Badge>
                  ) : null}
                  {selected ? <Badge variant="outline">当前审核</Badge> : null}
                </span>
                <span className="mt-1 block text-xs text-muted-foreground">
                  {formatDocumentReviewProgress(target)}
                </span>
              </button>
              {target.stale ? (
                <div className="mt-1 rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
                  <p data-testid={`target-queue-stale-${target.runId}`}>
                    这份原文已经有了新版本，这个目标基于旧原文，不能继续审核、保存或合并。
                  </p>
                  {onDiscardStaleTarget ? (
                    <Button
                      className="mt-2"
                      size="sm"
                      variant="outline"
                      disabled={discarding}
                      data-testid={`target-queue-discard-${target.runId}`}
                      onClick={() => onDiscardStaleTarget(target.run)}
                    >
                      放弃并重新整理
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </li>
          );
        })}
      </ul>
      {targets.length === 0 ? (
        <p className="mt-3 text-xs text-muted-foreground">当前没有待审核目标。</p>
      ) : null}

      {executionNote ? (
        <p
          className="mt-4 flex items-start gap-1.5 border-t border-faint pt-3 text-xs text-muted-foreground"
          data-testid="target-queue-execution-note"
        >
          <Loader2 className="mt-0.5 size-3 shrink-0" aria-hidden />
          <span>{executionNote}</span>
        </p>
      ) : null}
    </aside>
  );
}
