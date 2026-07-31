"use client";

import type { DocumentKnowledgeTask } from "@/lib/api";
import { formatDocumentDistillationTime } from "@/lib/document-distillation-workbench";
import { Button } from "@/components/ui/button";

/**
 * The 文档知识任务 table: 文档名 / 当前阶段 / 进度 / 时间 / 操作.
 *
 * Columns are deliberately the queue's, not the library's — there is no
 * filename search, source filter or 问答 entry here, because a document that can
 * answer questions is not a task. Every row is one unfinished piece of work, so
 * a document with two unfinished targets appears twice, by design.
 */
const QUEUE_REASON_LABELS: Record<string, string> = {
  source_building: "原文构建中",
  source_index_failed: "原文构建失败",
  running: "整理中",
  prepared: "待开始",
  review_pending: "等待审核",
  failed: "需要处理",
  // The queue carries the chat resolver's own refusal reason so a row can say
  // what is actually wrong. These are its vocabulary, translated once here
  // rather than being flattened into a generic "构建中" upstream.
  source_run_not_ready: "原文尚未解析成功",
  document_source_index_unavailable: "原文索引建立中",
  distilled_document_projection_unavailable: "整理结果索引不可用",
  distilled_version_no_consumable_items: "整理结果无可用条目",
  distilled_version_collection_unavailable: "整理结果内容缺失",
  distilled_version_content_hash_drift: "整理结果内容已变化",
  distilled_version_coverage_blocked: "覆盖检查未通过",
  probe_failed: "状态检查失败",
};

function reasonLabel(task: DocumentKnowledgeTask): string {
  return QUEUE_REASON_LABELS[task.queue_reason] || task.queue_reason || "进行中";
}

function progressLabel(task: DocumentKnowledgeTask): string {
  const percent = Number(task.progress_percent || 0);
  return percent > 0 ? `${percent}%` : "—";
}

export function DocumentKnowledgeTaskList({
  tasks,
  selectedRunId,
  onSelect,
  onOpen,
}: {
  tasks: DocumentKnowledgeTask[];
  selectedRunId?: string | null;
  onSelect?: (runId: string | null) => void;
  onOpen?: (task: DocumentKnowledgeTask) => void;
}) {
  if (!tasks.length) {
    return (
      <div className="px-5 py-12 text-center text-sm text-muted-foreground" data-testid="document-task-empty">
        没有未完成的任务。已完成的文档在
        <a className="mx-1 underline" href="/library?document_knowledge=available">资料库</a>
        中查看和使用。
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm" data-testid="document-task-table">
        <thead className="border-b text-left text-xs text-muted-foreground border-faint">
          <tr>
            <th className="px-5 py-2 font-medium">文档</th>
            <th className="px-5 py-2 font-medium">当前阶段</th>
            <th className="px-5 py-2 font-medium">进度</th>
            <th className="px-5 py-2 font-medium">更新时间</th>
            <th className="px-5 py-2 font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          {tasks.map((task) => {
            const key = `${task.task_kind}:${task.run_id || task.document_id}`;
            const selected = Boolean(task.run_id && selectedRunId === task.run_id);
            return (
              <tr
                key={key}
                data-testid={`document-task-row-${task.document_id}`}
                data-task-kind={task.task_kind}
                data-queue-tab={task.queue_tab}
                aria-selected={selected}
                className={`border-b border-faint ${selected ? "bg-muted/40" : ""}`}
                onClick={() => onSelect?.(task.run_id ?? null)}
              >
                <td className="max-w-[22rem] truncate px-5 py-3">
                  <span className="font-medium">{task.document_title || task.document_id}</span>
                  {task.objective_text ? (
                    <span className="ml-2 text-xs text-muted-foreground">{task.objective_text}</span>
                  ) : null}
                </td>
                <td className="px-5 py-3">{reasonLabel(task)}</td>
                <td className="px-5 py-3 tabular-nums">{progressLabel(task)}</td>
                <td className="px-5 py-3 text-muted-foreground">{formatDocumentDistillationTime(task.updated_at)}</td>
                <td className="px-5 py-3">
                  <Button
                    size="sm"
                    variant="ghost"
                    data-testid={`document-task-open-${task.document_id}`}
                    onClick={(event) => {
                      event.stopPropagation();
                      onOpen?.(task);
                    }}
                  >
                    {task.queue_tab === "review" ? "打开审核" : "查看进度"}
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
