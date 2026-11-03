"use client";

import { ChevronLeft, ChevronRight, ChevronsLeft, ChevronsRight, RefreshCw } from "lucide-react";

import type { DocumentKnowledgeTask, DocumentKnowledgeTaskTab } from "@/lib/api";
import {
  DOCUMENT_KNOWLEDGE_TASK_PAGE_SIZES,
  documentKnowledgeQueueReasonLabel,
  documentKnowledgeTaskActionLabel,
  documentKnowledgeTaskKey,
  documentKnowledgeTaskPageCount,
  formatDocumentDistillationTimeCompact,
} from "@/lib/document-distillation-workbench";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

/**
 * The 文档知识任务 table: 文档名 / 当前阶段 / 进度 / 时间 / 操作.
 *
 * Columns are deliberately the queue's, not the library's — there is no
 * filename search, source filter or 问答 entry here, because a document that can
 * answer questions is not a task. Every row is one unfinished piece of work, so
 * a document with two unfinished targets appears twice, by design.
 *
 * Paging is real: the backend returns every unfinished task in one response and
 * this table pages *within the visible tab*. A `1/1` control that can never move
 * would be a decoration; the buttons here are disabled exactly when there is no
 * such page.
 */
function progressCell(task: DocumentKnowledgeTask) {
  const percent = Number(task.progress_percent || 0);
  if (!(percent > 0)) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex items-center gap-2">
      <span className="task-progress-track">
        <span className="task-progress-fill" style={{ width: `${Math.min(100, percent)}%` }} />
      </span>
      <span className="tabular-nums text-xs text-muted-foreground">{percent}%</span>
    </span>
  );
}

export function DocumentKnowledgeTaskList({
  tab,
  tasks,
  page,
  pageSize,
  selectedKey,
  refreshing,
  onSelect,
  onOpen,
  onPageChange,
  onPageSizeChange,
  onRefresh,
  hideHeader = false,
}: {
  tab: DocumentKnowledgeTaskTab;
  /** All tasks of the visible tab, already ordered. */
  tasks: DocumentKnowledgeTask[];
  page: number;
  pageSize: number;
  selectedKey: string | null;
  refreshing?: boolean;
  hideHeader?: boolean;
  onSelect: (task: DocumentKnowledgeTask) => void;
  onOpen: (task: DocumentKnowledgeTask) => void;
  onPageChange: (page: number) => void;
  onPageSizeChange: (pageSize: number) => void;
  onRefresh: () => void;
}) {
  const total = tasks.length;
  const pageCount = documentKnowledgeTaskPageCount(total, pageSize);
  const start = (page - 1) * pageSize;
  const visible = tasks.slice(start, start + pageSize);
  const emptyCopy = {
    running: "当前没有进行中的任务。",
    review: "当前没有等待审核的任务。",
    attention: "当前没有需要处理的任务。",
  }[tab];

  return (
    <section className="task-pane task-pane--main" data-testid="document-task-main">
      {!hideHeader ? <div className="task-pane-header">
        <div>
          <div className="task-pane-title">任务列表</div>
          <p className="task-pane-description">仅显示未完成任务</p>
        </div>
        <Button variant="outline" size="sm" onClick={onRefresh} data-testid="document-task-refresh">
          <RefreshCw className={cn("mr-2 size-3.5", refreshing && "animate-spin")} />
          刷新
        </Button>
      </div> : null}

      {total === 0 ? (
        <div className="task-empty" data-testid="document-task-empty">
          {emptyCopy}已完成的文档在
          <a className="mx-1 underline" href="/library?document_knowledge=available">资料库</a>
          中查看和使用。
        </div>
      ) : (
        <div className="task-table-scroll">
          <table className="task-table" data-testid="document-task-table">
            <thead>
              <tr>
                <th className="w-[38%]">文档名</th>
                <th className="w-[18%]">当前阶段</th>
                <th className="w-[18%]">进度</th>
                <th className="w-[16%]">时间</th>
                <th className="w-[10%]">操作</th>
              </tr>
            </thead>
            <tbody>
              {visible.map((task) => {
                const key = documentKnowledgeTaskKey(task);
                const selected = selectedKey === key;
                return (
                  <tr
                    key={key}
                    data-testid={`document-task-row-${task.document_id}`}
                    data-task-key={key}
                    data-task-kind={task.task_kind}
                    data-queue-tab={task.queue_tab}
                    aria-selected={selected}
                    className={cn("task-row", selected && "task-row--selected")}
                    onClick={() => onSelect(task)}
                  >
                    <td className="max-w-0">
                      <span className="block truncate font-medium" title={task.document_title || task.document_id}>
                        {task.document_title || task.document_id}
                      </span>
                      {task.objective_text ? (
                        <span className="block truncate text-xs text-muted-foreground">{task.objective_text}</span>
                      ) : null}
                    </td>
                    <td>{documentKnowledgeQueueReasonLabel(task.queue_reason)}</td>
                    <td>{progressCell(task)}</td>
                    <td className="text-muted-foreground">{formatDocumentDistillationTimeCompact(task.updated_at)}</td>
                    <td>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7 px-2 text-primary"
                        data-testid={`document-task-open-${task.document_id}`}
                        onClick={(event) => {
                          event.stopPropagation();
                          onOpen(task);
                        }}
                      >
                        {documentKnowledgeTaskActionLabel(task.queue_tab)}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <div className="task-pager" data-testid="document-task-pager">
        <span className="text-sm text-muted-foreground">共 {total} 条</span>
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">每页</span>
          <Select value={String(pageSize)} onValueChange={(value) => onPageSizeChange(Number(value))}>
            <SelectTrigger className="h-8 w-[76px]" data-testid="document-task-page-size">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {DOCUMENT_KNOWLEDGE_TASK_PAGE_SIZES.map((size) => (
                <SelectItem key={size} value={String(size)}>{size}</SelectItem>
              ))}
            </SelectContent>
          </Select>
          <Button
            variant="outline" size="icon" className="size-8"
            data-testid="document-task-page-first"
            disabled={page <= 1}
            aria-label="第一页"
            onClick={() => onPageChange(1)}
          >
            <ChevronsLeft className="size-4" />
          </Button>
          <Button
            variant="outline" size="icon" className="size-8"
            data-testid="document-task-page-prev"
            disabled={page <= 1}
            aria-label="上一页"
            onClick={() => onPageChange(page - 1)}
          >
            <ChevronLeft className="size-4" />
          </Button>
          <span className="min-w-[52px] text-center text-sm tabular-nums" data-testid="document-task-page-indicator">
            {page}/{pageCount}
          </span>
          <Button
            variant="outline" size="icon" className="size-8"
            data-testid="document-task-page-next"
            disabled={page >= pageCount}
            aria-label="下一页"
            onClick={() => onPageChange(page + 1)}
          >
            <ChevronRight className="size-4" />
          </Button>
          <Button
            variant="outline" size="icon" className="size-8"
            data-testid="document-task-page-last"
            disabled={page >= pageCount}
            aria-label="最后一页"
            onClick={() => onPageChange(pageCount)}
          >
            <ChevronsRight className="size-4" />
          </Button>
        </div>
      </div>
    </section>
  );
}
