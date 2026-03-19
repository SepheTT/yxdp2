"use client";

import { useEffect, useState, useCallback } from "react";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import {
  getFeatureFlags,
  listScheduledTasks,
  pauseScheduledTask,
  resumeScheduledTask,
  triggerScheduledTask,
  deleteScheduledTask,
  type ScheduledTask,
  type ScheduledTaskListResponse,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Switch } from "@/components/ui/switch";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Loader2, MoreHorizontal, Plus, AlertTriangle } from "lucide-react";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";

type TaskDisplayStatus = "active" | "paused" | "executing" | "error";

function deriveDisplayStatus(task: ScheduledTask): TaskDisplayStatus {
  if (!task.is_active) return "paused";
  if (task.current_run_id) return "executing";
  if (task.config_error_reason) return "error";
  return "active";
}

const STATUS_BADGE: Record<TaskDisplayStatus, { className: string; label: string }> = {
  active: { className: "bg-green-100 text-green-700", label: "运行中" },
  paused: { className: "bg-zinc-100 text-zinc-700", label: "已暂停" },
  executing: { className: "bg-blue-100 text-blue-700", label: "执行中" },
  error: { className: "bg-red-100 text-red-700", label: "配置异常" },
};

const RUN_BADGE: Record<string, string> = {
  success: "bg-green-100 text-green-700",
  failed: "bg-red-100 text-red-700",
  running: "bg-blue-100 text-blue-700",
};

function cronToHuman(task: ScheduledTask): string {
  if (task.trigger_type === "interval" && task.interval_seconds) {
    const mins = task.interval_seconds / 60;
    if (mins >= 60) return `每 ${Math.round(mins / 60)} 小时`;
    return `每 ${mins} 分钟`;
  }
  return task.cron_expression || "—";
}

function relativeTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const now = new Date();
  const diff = now.getTime() - d.getTime();
  const mins = Math.floor(diff / 60000);
  if (mins < 1) return "刚刚";
  if (mins < 60) return `${mins} 分钟前`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  return `${days} 天前`;
}

export default function ScheduledTasksPage() {
  const { user } = useAuth();
  const router = useRouter();

  // Feature + role gate
  const [featureOk, setFeatureOk] = useState<boolean | null>(null);
  useEffect(() => {
    if (user && user.role === "viewer") {
      router.replace("/");
      return;
    }
    getFeatureFlags().then((f) => setFeatureOk(!!f.scheduler)).catch(() => setFeatureOk(false));
  }, [user, router]);

  // Data
  const [data, setData] = useState<ScheduledTaskListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // Filters
  const [statusFilter, setStatusFilter] = useState<string>("all");
  const [skillFilter, setSkillFilter] = useState<string>("all");
  const [keyword, setKeyword] = useState("");
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(10);

  // Dialog
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingTask, setEditingTask] = useState<ScheduledTask | null>(null);

  // Delete confirmation
  const [deleteTarget, setDeleteTarget] = useState<ScheduledTask | null>(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const res = await listScheduledTasks({
        status: statusFilter === "all" ? undefined : statusFilter,
        skill_id: skillFilter === "all" ? undefined : skillFilter,
        keyword: keyword || undefined,
        limit: pageSize,
        offset: page * pageSize,
      });
      setData(res);
    } catch {
      setError("加载失败，请稍后重试");
    } finally {
      setLoading(false);
    }
  }, [statusFilter, skillFilter, keyword, page, pageSize]);

  useEffect(() => {
    if (featureOk) fetchData();
  }, [featureOk, fetchData]);

  if (featureOk === null) return null;
  if (featureOk === false) {
    router.replace("/");
    return null;
  }

  const handleToggleActive = async (task: ScheduledTask) => {
    try {
      if (task.is_active) {
        await pauseScheduledTask(task.task_id);
      } else {
        await resumeScheduledTask(task.task_id);
      }
      fetchData();
    } catch { /* ignore */ }
  };

  const handleTrigger = async (task: ScheduledTask) => {
    try {
      const res = await triggerScheduledTask(task.task_id);
      if (res.status === "skipped") {
        alert(res.reason || "已跳过");
      }
      fetchData();
    } catch { /* ignore */ }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    try {
      await deleteScheduledTask(deleteTarget.task_id);
      setDeleteTarget(null);
      fetchData();
    } catch { /* ignore */ }
  };

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const distinctSkills = data?.distinct_skills ?? [];

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }, { label: "定时任务" }]}>
        <Button size="sm" onClick={() => { setEditingTask(null); setDialogOpen(true); }}>
          <Plus className="h-4 w-4 mr-1" /> 新建任务
        </Button>
      </Header>
      <Main>
        <Card>
          <CardContent className="pt-6">
            {/* Filters */}
            <div className="flex flex-wrap gap-3 mb-4">
              <Select value={statusFilter} onValueChange={(v) => { setStatusFilter(v); setPage(0); }}>
                <SelectTrigger className="w-[120px] h-9">
                  <SelectValue placeholder="状态" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部</SelectItem>
                  <SelectItem value="active">运行中</SelectItem>
                  <SelectItem value="executing">执行中</SelectItem>
                  <SelectItem value="paused">已暂停</SelectItem>
                  <SelectItem value="error">配置异常</SelectItem>
                </SelectContent>
              </Select>

              <Select value={skillFilter} onValueChange={(v) => { setSkillFilter(v); setPage(0); }}>
                <SelectTrigger className="w-[140px] h-9">
                  <SelectValue placeholder="技能" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部技能</SelectItem>
                  {distinctSkills.map((s) => (
                    <SelectItem key={s.skill_id} value={s.skill_id}>{s.skill_name}</SelectItem>
                  ))}
                </SelectContent>
              </Select>

              <Input
                placeholder="搜索任务名..."
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                className="w-[200px] h-9"
                onKeyDown={(e) => e.key === "Enter" && fetchData()}
              />

              <Button variant="outline" size="sm" onClick={() => { setStatusFilter("all"); setSkillFilter("all"); setKeyword(""); setPage(0); }}>
                重置
              </Button>
            </div>

            {/* Error */}
            {error && (
              <div className="text-center py-8 text-sm text-destructive">
                {error}
                <Button variant="link" size="sm" onClick={fetchData}>重试</Button>
              </div>
            )}

            {/* Table */}
            {!error && (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="w-[48px]">启停</TableHead>
                    <TableHead>任务名称</TableHead>
                    <TableHead className="w-[120px]">技能</TableHead>
                    <TableHead className="w-[140px]">调度规则</TableHead>
                    <TableHead className="w-[100px]">下次执行</TableHead>
                    <TableHead className="w-[120px]">上次执行</TableHead>
                    <TableHead className="w-[80px]">操作</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading ? (
                    <TableRow>
                      <TableCell colSpan={7} className="text-center py-8">
                        <Loader2 className="h-6 w-6 animate-spin mx-auto" />
                      </TableCell>
                    </TableRow>
                  ) : items.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={7} className="text-center py-8 text-muted-foreground">
                        还没有定时任务
                        <Button variant="link" size="sm" onClick={() => { setEditingTask(null); setDialogOpen(true); }}>
                          创建一个试试
                        </Button>
                      </TableCell>
                    </TableRow>
                  ) : (
                    items.map((task) => {
                      const ds = deriveDisplayStatus(task);
                      const badge = STATUS_BADGE[ds];
                      return (
                        <TableRow key={task.task_id}>
                          <TableCell>
                            <Switch
                              checked={task.is_active}
                              onCheckedChange={() => handleToggleActive(task)}
                            />
                          </TableCell>
                          <TableCell>
                            <button
                              className="text-left hover:underline font-medium"
                              onClick={() => router.push(`/scheduled-tasks/${task.task_id}`)}
                            >
                              {ds === "error" && <AlertTriangle className="h-3.5 w-3.5 inline mr-1 text-red-500" />}
                              {task.task_name}
                            </button>
                          </TableCell>
                          <TableCell>
                            <span className={task.skill_name ? "" : "text-red-500"}>
                              {task.skill_name || "(已下线)"}
                            </span>
                          </TableCell>
                          <TableCell className="text-sm text-muted-foreground">
                            {cronToHuman(task)}
                          </TableCell>
                          <TableCell className="text-sm">
                            {ds === "paused" || ds === "error" ? "—" : relativeTime(task.next_run_at)}
                          </TableCell>
                          <TableCell>
                            {task.last_run_status ? (
                              <Badge className={RUN_BADGE[task.last_run_status] || ""}>
                                {task.last_run_status === "success" ? "✅" : "❌"}
                              </Badge>
                            ) : "—"}
                            {task.last_run_at && (
                              <span className="text-xs text-muted-foreground ml-1">
                                {relativeTime(task.last_run_at)}
                              </span>
                            )}
                          </TableCell>
                          <TableCell>
                            <DropdownMenu>
                              <DropdownMenuTrigger asChild>
                                <Button variant="ghost" size="icon" className="h-8 w-8">
                                  <MoreHorizontal className="h-4 w-4" />
                                </Button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="end">
                                <DropdownMenuItem
                                  disabled={ds === "executing" || ds === "paused" || ds === "error"}
                                  onClick={() => handleTrigger(task)}
                                >
                                  手动触发
                                </DropdownMenuItem>
                                <DropdownMenuItem onClick={() => { setEditingTask(task); setDialogOpen(true); }}>
                                  编辑
                                </DropdownMenuItem>
                                <DropdownMenuItem
                                  className="text-destructive"
                                  onClick={() => setDeleteTarget(task)}
                                >
                                  删除
                                </DropdownMenuItem>
                              </DropdownMenuContent>
                            </DropdownMenu>
                          </TableCell>
                        </TableRow>
                      );
                    })
                  )}
                </TableBody>
              </Table>
            )}

            {/* Pagination */}
            {total > 0 && (
              <div className="mt-4">
                <DataTablePagination
                  table={{
                    getState: () => ({ pagination: { pageIndex: page, pageSize } }),
                    getPageCount: () => Math.ceil(total / pageSize),
                    setPageIndex: setPage,
                    setPageSize: (size: number) => { setPageSize(size); setPage(0); },
                    getCanPreviousPage: () => page > 0,
                    getCanNextPage: () => (page + 1) * pageSize < total,
                    previousPage: () => setPage((p) => Math.max(0, p - 1)),
                    nextPage: () => setPage((p) => p + 1),
                    getFilteredRowModel: () => ({ rows: items }),
                  } as any}
                />
              </div>
            )}
          </CardContent>
        </Card>
      </Main>

      {/* Create/Edit Dialog */}
      <TaskDialog
        open={dialogOpen}
        onOpenChange={setDialogOpen}
        task={editingTask}
        onSuccess={() => { setDialogOpen(false); fetchData(); }}
      />

      {/* Delete Confirmation */}
      <AlertDialog open={!!deleteTarget} onOpenChange={() => setDeleteTarget(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认删除</AlertDialogTitle>
            <AlertDialogDescription>
              删除后不可恢复。{deleteTarget?.current_run_id ? "正在执行的任务会继续完成。" : ""}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>取消</AlertDialogCancel>
            <AlertDialogAction onClick={handleDelete}>删除</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
