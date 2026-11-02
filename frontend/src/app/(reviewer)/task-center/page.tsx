"use client";

/**
 * 任务中心：新建任务 / 我的任务（按状态展示）/ 我发起的。
 *
 * 状态流转：待接收 → 进行中 → 待确认 → 已完成；执行人可多次提交产物，
 * 创建人可验收通过或驳回。状态码与文案见 lib/api.ts（TASK_STATUS_LABELS）。
 */
import { Suspense, useCallback, useEffect, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { AlertCircle, ClipboardList, Inbox, Plus, Search } from "lucide-react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { TaskCreateDialog } from "@/components/task-center/TaskCreateDialog";
import { TaskDetailDialog } from "@/components/task-center/TaskDetailDialog";
import { TaskProgressBar, TaskStatusBadge } from "@/components/task-center/TaskStatusBadge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { Input } from "@/components/ui/input";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  fetchTaskStats, formatTaskDueDate, listOrgTasks, TASK_STATUS_TABS, type TaskRow, type TaskScope, type TaskStats,
} from "@/lib/api";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 10;

const STAT_CARDS: { key: keyof Pick<TaskStats, "pending" | "in_progress" | "submitted" | "completed" | "overdue">;
  label: string; sub: string; cardClass: string; numClass: string }[] = [
  { key: "pending", label: "待接收", sub: "等待启动", cardClass: "bg-amber-50/60 border-amber-100", numClass: "text-amber-600" },
  { key: "in_progress", label: "进行中", sub: "正在推进", cardClass: "bg-blue-50/60 border-blue-100", numClass: "text-blue-600" },
  { key: "submitted", label: "待确认", sub: "等待验收", cardClass: "bg-purple-50/60 border-purple-100", numClass: "text-purple-600" },
  { key: "completed", label: "已完成", sub: "顺利收尾", cardClass: "bg-green-50/60 border-green-100", numClass: "text-green-600" },
  { key: "overdue", label: "已逾期", sub: "需要关注", cardClass: "bg-red-50/60 border-red-100", numClass: "text-red-600" },
];

export default function TaskCenterPage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return (
    <Suspense fallback={null}>
      <TaskCenterContent />
    </Suspense>
  );
}

function TaskCenterContent() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const scope: TaskScope = searchParams.get("tab") === "created" ? "created" : "assigned";
  const [status, setStatus] = useState<string | null>(null);
  const [keyword, setKeyword] = useState("");
  const [keywordInput, setKeywordInput] = useState("");
  const [page, setPage] = useState(1);
  const [createOpen, setCreateOpen] = useState(false);
  const [activeTaskId, setActiveTaskId] = useState<string | null>(null);
  const [stats, setStats] = useState<TaskStats | null>(null);
  const [tasks, setTasks] = useState<TaskRow[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const listVersion = useRef(0);
  const statsVersion = useRef(0);

  const loadStats = useCallback(() => {
    const version = ++statsVersion.current;
    fetchTaskStats(scope)
      .then((next) => { if (version === statsVersion.current) setStats(next); })
      .catch(() => { if (version === statsVersion.current) setStats(null); });
  }, [scope]);

  const loadList = useCallback(() => {
    const version = ++listVersion.current;
    setLoading(true);
    setFailed(false);
    listOrgTasks({ scope, status, keyword: keyword.trim() || undefined, page, page_size: PAGE_SIZE })
      .then((next) => {
        if (version !== listVersion.current) return;
        setTasks(next.items || []);
        setTotal(next.total || 0);
      })
      .catch(() => { if (version === listVersion.current) { setTasks([]); setTotal(0); setFailed(true); } })
      .finally(() => { if (version === listVersion.current) setLoading(false); });
  }, [scope, status, keyword, page]);

  useEffect(() => { loadStats(); }, [loadStats]);
  useEffect(() => { loadList(); }, [loadList]);

  const refresh = useCallback(() => { loadStats(); loadList(); }, [loadStats, loadList]);

  const switchScope = (value: TaskScope) => {
    router.replace(value === "created" ? "/task-center?tab=created" : "/task-center");
    setStatus(null);
    setPage(1);
  };

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台", href: "/workbench" }, { label: "任务中心" }]} />
      <Main className="max-w-6xl">
        <div className="flex items-center justify-between gap-3">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-semibold text-slate-800">
              <ClipboardList className="h-5 w-5 text-primary" />
              任务中心
            </h1>
            <p className="mt-1 text-sm text-slate-400">
              指派任务给平台成员，执行人提交产物推进流转，创建人负责验收
            </p>
          </div>
          <Button onClick={() => setCreateOpen(true)}>
            <Plus className="mr-1 h-4 w-4" />
            新建任务
          </Button>
        </div>

        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {STAT_CARDS.map((card) => (
            <Card key={card.key} className={cn("p-4", card.cardClass)}>
              <p className={cn("text-2xl font-bold tabular-nums", card.numClass)}>
                {stats ? stats[card.key] : "—"}
              </p>
              <p className="mt-1 text-sm font-medium text-slate-700">
                {card.label}
                {card.key === "submitted" && (stats?.pending_review ?? 0) > 0 ? (
                  <span className="ml-1.5 inline-flex items-center gap-0.5 text-xs text-purple-600">
                    <AlertCircle className="h-3.5 w-3.5" />
                    {stats?.pending_review} 待验收
                  </span>
                ) : null}
              </p>
              <p className="text-xs text-slate-400">{card.sub}</p>
            </Card>
          ))}
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <Tabs value={scope} onValueChange={(value) => switchScope(value as TaskScope)}>
              <TabsList>
                <TabsTrigger value="assigned">我的任务</TabsTrigger>
                <TabsTrigger value="created">我发起的</TabsTrigger>
              </TabsList>
            </Tabs>
            <div className="relative ml-auto w-full sm:w-56">
              <Search className="absolute left-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" />
              <Input value={keywordInput} className="pl-8" placeholder="搜索标题 / 内容"
                onChange={(event) => {
                  setKeywordInput(event.target.value);
                  setKeyword(event.target.value);
                  setPage(1);
                }} />
            </div>
          </div>

          <div className="flex flex-wrap gap-1.5">
            {TASK_STATUS_TABS.map((tab) => (
              <button key={tab.label} type="button"
                onClick={() => { setStatus(tab.value); setPage(1); }}
                className={cn("rounded-full border px-3 py-1 text-sm transition-colors",
                  status === tab.value
                    ? "border-primary bg-primary text-white"
                    : "border-slate-200 bg-white text-slate-600 hover:border-slate-300")}>
                {tab.label}
                {stats && tab.value && scope === "assigned" ? (
                  <span className="ml-1 opacity-70">{stats[tab.value as keyof TaskStats]}</span>
                ) : null}
              </button>
            ))}
            {scope === "created" ? (
              <button type="button"
                onClick={() => { setStatus("cancelled"); setPage(1); }}
                className={cn("rounded-full border px-3 py-1 text-sm transition-colors",
                  status === "cancelled"
                    ? "border-primary bg-primary text-white"
                    : "border-slate-200 bg-white text-slate-600 hover:border-slate-300")}>
                已取消
              </button>
            ) : null}
          </div>
        </div>

        {loading ? (
          <p className="py-10 text-center text-sm text-slate-400">任务加载中…</p>
        ) : failed ? (
          <Card className="px-6 py-10 text-center">
            <p className="text-sm text-slate-500">任务加载失败</p>
            <Button className="mt-3" variant="outline" size="sm" onClick={refresh}>重试</Button>
          </Card>
        ) : tasks.length === 0 ? (
          <Card className="px-6 py-14 text-center">
            <Inbox className="mx-auto h-10 w-10 text-slate-300" />
            <p className="mt-3 text-sm text-slate-500">
              {keyword ? "没有符合条件的任务" : scope === "assigned" ? "暂无指派给你的任务" : "还没有发起过任务"}
            </p>
            <p className="mt-1 text-xs text-slate-400">
              {scope === "assigned"
                ? "同事创建任务并选择你作为执行人后，会出现在这里"
                : "点击右上角「新建任务」，选择执行人并填写任务内容"}
            </p>
          </Card>
        ) : (
          <div className="space-y-3">
            {tasks.map((task) => (
              <button key={task.id} type="button" onClick={() => setActiveTaskId(task.id)}
                className="w-full rounded-xl border border-slate-200 bg-white p-4 text-left transition-all hover:border-slate-300 hover:shadow-md">
                <div className="flex items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="truncate text-[15px] font-medium text-slate-800">{task.title}</h3>
                      <TaskStatusBadge status={scope === "assigned" ? task.my_status : task.status}
                        assignee={scope === "assigned"} />
                      {task.is_overdue ? <span className="text-xs font-medium text-red-500">已逾期</span> : null}
                      {scope === "created" && task.pending_review_count > 0 ? (
                        <span className="text-xs font-medium text-purple-600">
                          {task.pending_review_count} 人待验收
                        </span>
                      ) : null}
                    </div>
                    {task.content ? (
                      <p className="mt-1 line-clamp-2 text-sm text-slate-500">{task.content}</p>
                    ) : null}
                    <div className="mt-2 flex flex-wrap items-center gap-3 text-xs text-slate-400">
                      <span>发起 {task.creator_name || "未知"}</span>
                      <span>截止 {formatTaskDueDate(task.due_at)}</span>
                      {scope === "assigned" && task.my_submission_count > 0 ? (
                        <span>已提交 {task.my_submission_count} 版</span>
                      ) : null}
                      <span className="ml-auto">进度 {task.assignee_done}/{task.assignee_total}</span>
                    </div>
                    <TaskProgressBar done={task.assignee_done} total={task.assignee_total} className="mt-2" />
                  </div>
                </div>
              </button>
            ))}
          </div>
        )}

        {total > PAGE_SIZE ? (
          <DataTablePagination page={page} pageSize={PAGE_SIZE} total={total}
            onPageChange={setPage} pageSizeOptions={[PAGE_SIZE]} />
        ) : null}

        <TaskCreateDialog open={createOpen} onOpenChange={setCreateOpen} onCreated={refresh} />
        <TaskDetailDialog open={activeTaskId !== null}
          onOpenChange={(next) => { if (!next) setActiveTaskId(null); }}
          taskId={activeTaskId} onChanged={refresh} />
      </Main>
    </>
  );
}
