"use client";

import { Eye } from "lucide-react";

import type { DocumentKnowledgeTask } from "@/lib/api";
import {
  documentKnowledgeQueueReasonLabel,
  documentKnowledgeTaskActionLabel,
  documentKnowledgeTaskStages,
  formatDocumentDistillationTimeCompact,
} from "@/lib/document-distillation-workbench";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const TAB_BADGE = {
  running: { label: "进行中", variant: "info" as const },
  review: { label: "等待审核", variant: "warning" as const },
  attention: { label: "需要处理", variant: "danger" as const },
};

/**
 * 任务详情: what this one task is, and the only action it offers.
 *
 * Three facts here are deliberately *not* invented:
 *
 * * 创建时间 is the run manifest's own `created_at`, or the document row when the
 *   manifest has none. `updated_at` is never substituted.
 * * 任务 ID is the real `run_id`; a 原文 task with no run shows its `document_id`
 *   instead of a fabricated numeric id.
 * * the stage line follows `task_kind`. 原文 and 按目标整理 are two independent
 *   kinds of work, so they get two stage models rather than one invented
 *   pipeline that runs through both.
 *
 * There is no 取消任务 button: no backend contract can currently stop a running
 * ARQ job, and shipping a button that silently does nothing is worse than not
 * shipping it.
 */
export function DocumentKnowledgeTaskDetail({
  task,
  onOpen,
}: {
  task: DocumentKnowledgeTask | null;
  onOpen: (task: DocumentKnowledgeTask) => void;
}) {
  return (
    <aside className="task-pane" data-testid="document-task-detail">
      <div className="task-pane-header">
        <div>
          <div className="task-pane-title">任务详情</div>
          <p className="task-pane-description">查看当前任务的详细信息与处理进度。</p>
        </div>
      </div>
      {!task ? (
        <div className="task-empty" data-testid="document-task-detail-empty">
          从中间列表选择一条任务后，这里会显示它的处理阶段。
        </div>
      ) : (
        <div className="task-detail-body">
          <div className="task-detail-headline">
            <span className="font-medium" data-testid="document-task-detail-kind">
              {task.task_kind === "source" ? "构建文档知识" : "按目标整理"}
            </span>
            <Badge
              variant={TAB_BADGE[task.queue_tab]?.variant ?? "secondary"}
              className="text-badge px-1.5 py-0 h-5"
              data-testid="document-task-detail-status"
            >
              {TAB_BADGE[task.queue_tab]?.label ?? task.queue_tab}
            </Badge>
          </div>

          <dl className="task-detail-facts">
            <dt>文档名</dt>
            <dd className="truncate" title={task.document_title || task.document_id}>
              {task.document_title || task.document_id}
            </dd>
            <dt>创建时间</dt>
            <dd data-testid="document-task-detail-created-at">
              {task.created_at ? formatDocumentDistillationTimeCompact(task.created_at) : "时间未知"}
              {task.created_at && task.created_at_source === "document_fallback" ? (
                <span className="ml-1 text-[11px] text-muted-foreground">（文档创建时间）</span>
              ) : null}
            </dd>
            <dt>任务 ID</dt>
            <dd className="break-all font-mono text-[11px]" data-testid="document-task-detail-id">
              {task.run_id || task.document_id}
            </dd>
            <dt>当前状态</dt>
            <dd>{documentKnowledgeQueueReasonLabel(task.queue_reason)}</dd>
          </dl>

          <div className="task-detail-stages">
            <div className="task-pane-subtitle">处理阶段</div>
            <ol data-testid="document-task-stages">
              {documentKnowledgeTaskStages(task).map((stage) => (
                <li
                  key={stage.key}
                  data-testid={`document-task-stage-${stage.key}`}
                  data-stage-state={stage.state}
                  className={cn("task-stage", `task-stage--${stage.state}`)}
                >
                  <span className="task-stage-dot" aria-hidden="true" />
                  <span className="task-stage-label">{stage.label}</span>
                  <span className="task-stage-meta">
                    {stage.state === "done" && stage.timestamp
                      ? formatDocumentDistillationTimeCompact(stage.timestamp)
                      : stage.state === "current"
                        ? stage.timestamp
                          ? formatDocumentDistillationTimeCompact(stage.timestamp)
                          : task.queue_tab === "attention"
                            ? "需要处理"
                            : "进行中"
                        : stage.state === "waiting"
                          ? "等待中"
                          : ""}
                  </span>
                </li>
              ))}
            </ol>
          </div>

          <Button
            variant="outline"
            className="w-full"
            data-testid="document-task-detail-open"
            onClick={() => onOpen(task)}
          >
            <Eye className="mr-2 size-4" />
            {documentKnowledgeTaskActionLabel(task.queue_tab)}
          </Button>

          <p className="text-xs leading-5 text-muted-foreground">
            已完成的文档请在资料库筛选“具备文档知识”后继续使用。
          </p>
        </div>
      )}
    </aside>
  );
}
