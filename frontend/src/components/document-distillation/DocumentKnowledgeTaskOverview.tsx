"use client";

import type { DocumentKnowledgeTaskTab } from "@/lib/api";
import { DOCUMENT_KNOWLEDGE_TASK_TABS } from "@/lib/document-distillation-workbench";
import { cn } from "@/lib/utils";

/**
 * 任务概览: the queue's three buckets and their real counts.
 *
 * The counts come from the backend's own tab assignment. The page never
 * re-derives a tab from a run's `stage` — that is exactly how a published version
 * with a broken projection ended up filed under 进行中 and polled every five
 * seconds for a job that did not exist.
 */
export function DocumentKnowledgeTaskOverview({
  tab,
  counts,
  onSelectTab,
  onOpenLibrary,
}: {
  tab: DocumentKnowledgeTaskTab;
  counts: Record<DocumentKnowledgeTaskTab, number>;
  onSelectTab: (tab: DocumentKnowledgeTaskTab) => void;
  onOpenLibrary: () => void;
}) {
  return (
    <aside className="task-pane" data-testid="document-task-overview">
      <div className="task-pane-header">
        <div className="task-pane-title">任务概览</div>
      </div>
      <nav className="task-overview-list" role="tablist" aria-label="任务筛选">
        {DOCUMENT_KNOWLEDGE_TASK_TABS.map(([value, label]) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={tab === value}
            data-testid={`document-task-tab-${value}`}
            className={cn("task-overview-item", tab === value && "task-overview-item--active")}
            onClick={() => onSelectTab(value)}
          >
            <span>{label}</span>
            <span className="tabular-nums" data-testid={`document-task-count-${value}`}>
              {counts[value] ?? 0}
            </span>
          </button>
        ))}
      </nav>
      <div className="task-overview-footer">
        <button type="button" className="task-overview-link" data-testid="document-task-library-link" onClick={onOpenLibrary}>
          已完成文档在资料库查看
        </button>
      </div>
    </aside>
  );
}
