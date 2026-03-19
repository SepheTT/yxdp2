"use client";

import { useEffect, useState, useCallback } from "react";
import { useParams, useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import {
  getFeatureFlags,
  getScheduledTask,
  getGeneralTask,
  pauseScheduledTask,
  resumeScheduledTask,
  triggerScheduledTask,
  deleteScheduledTask,
  type ScheduledTaskDetail,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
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
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Loader2, AlertTriangle, ChevronDown } from "lucide-react";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";

const CONFIG_ERROR_COPY: Record<string, { badge: string; alert: string }> = {
  skill_missing: { badge: "技能已下线", alert: "关联技能已下线，任务无法继续执行。请编辑任务更换技能或删除任务。" },
  version_unavailable: { badge: "无可用版本", alert: "技能无已发布版本，任务无法执行。请联系技能发布者。" },
  runtime_not_ready: { badge: "运行时未就绪", alert: "技能运行时未就绪（deep_agent 模式）。请等待 preflight 完成或联系管理员。" },
};

const RUN_BADGE: Record<string, string> = {
  success: "bg-green-100 text-green-700",
  failed: "bg-red-100 text-red-700",
  running: "bg-blue-100 text-blue-700",
  queued: "bg-zinc-100 text-zinc-700",
};

type RunDetailCache = Record<string, {
  loading: boolean;
  output: string | null;
  error: string | null;
  errorStage: string | null;
}>;

function formatDuration(ms: number | null): string {
  if (!ms) return "—";
  if (ms < 1000) return `${ms}ms`;
  const s = Math.floor(ms / 1000);
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m${s % 60}s`;
}

function relativeTime(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const now = new Date();
  const diff = now.getTime() - d.getTime();
  const absMins = Math.floor(Math.abs(diff) / 60000);
  const isFuture = diff < 0;
  const suffix = isFuture ? "后" : "前";
  if (absMins < 1) return isFuture ? "即将" : "刚刚";
  if (absMins < 60) return `${absMins} 分钟${suffix}`;
  const hours = Math.floor(absMins / 60);
  if (hours < 24) return `${hours} 小时${suffix}`;
  return `${Math.floor(hours / 24)} 天${suffix}`;
}

export default function ScheduledTaskDetailPage() {
  const { taskId } = useParams<{ taskId: string }>();
  const { user } = useAuth();
  const router = useRouter();

  const [task, setTask] = useState<ScheduledTaskDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [dialogOpen, setDialogOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [runDetails, setRunDetails] = useState<RunDetailCache>({});

  // Feature + role gate
  useEffect(() => {
    if (user && user.role === "viewer") { router.replace("/"); return; }
    getFeatureFlags().then((f) => { if (!f.scheduler) router.replace("/"); });
  }, [user, router]);

  const fetchTask = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const t = await getScheduledTask(taskId);
      setTask(t);
    } catch {
      setError("加载失败");
    } finally {
      setLoading(false);
    }
  }, [taskId]);

  useEffect(() => { fetchTask(); }, [fetchTask]);

  const handleToggle = async () => {
    if (!task) return;
    task.is_active ? await pauseScheduledTask(task.task_id) : await resumeScheduledTask(task.task_id);
    fetchTask();
  };

  const handleTrigger = async () => {
    if (!task) return;
    const res = await triggerScheduledTask(task.task_id);
    if (res.status === "skipped") alert(res.reason || "已跳过");
    fetchTask();
  };

  const handleDelete = async () => {
    if (!task) return;
    await deleteScheduledTask(task.task_id);
    router.push("/scheduled-tasks");
  };

  const onExpandRun = async (runId: string) => {
    const cached = runDetails[runId];
    if (cached && !cached.error) return;
    setRunDetails((prev) => ({ ...prev, [runId]: { loading: true, output: null, error: null, errorStage: null } }));
    try {
      const run = await getGeneralTask(runId);
      setRunDetails((prev) => ({
        ...prev,
        [runId]: {
          loading: false,
          output: run.output || null,
          error: run.error || null,
          errorStage: run.error_stage || null,
        },
      }));
    } catch {
      setRunDetails((prev) => ({ ...prev, [runId]: { loading: false, output: null, error: "加载失败", errorStage: null } }));
    }
  };

  if (loading) return (
    <Main><div className="flex justify-center py-20"><Loader2 className="h-8 w-8 animate-spin" /></div></Main>
  );

  if (error || !task) return (
    <Main><div className="text-center py-20 text-muted-foreground">{error || "任务不存在"}</div></Main>
  );

  const configErr = task.config_error_reason ? CONFIG_ERROR_COPY[task.config_error_reason] : null;

  return (
    <>
      <Header breadcrumbs={[
        { label: "工作台" },
        { label: "定时任务", href: "/scheduled-tasks" },
        { label: task.task_name },
      ]} />
      <Main>
        {/* Config Error Alert */}
        {configErr && (
          <Alert variant="destructive" className="mb-4">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>{configErr.alert}</AlertDescription>
          </Alert>
        )}

        {/* Task Info Card */}
        <Card className="mb-6">
          <CardHeader>
            <CardTitle className="text-lg">{task.task_name}</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-2 md:grid-cols-3 gap-y-3 gap-x-6 text-sm">
              <div><span className="text-muted-foreground">技能:</span> {task.skill_name || "(已下线)"} {task.current_skill_version_name && `(${task.current_skill_version_name})`}</div>
              <div><span className="text-muted-foreground">调度:</span> {task.trigger_type === "cron" ? task.cron_expression : `每 ${(task.interval_seconds || 0) / 60} 分钟`}</div>
              <div><span className="text-muted-foreground">下次执行:</span> {task.next_run_at ? new Date(task.next_run_at).toLocaleString("zh-CN") : "—"}</div>
              <div><span className="text-muted-foreground">重试:</span> {task.max_retries} 次</div>
              <div><span className="text-muted-foreground">超时:</span> {task.timeout_seconds}s</div>
              <div><span className="text-muted-foreground">联网:</span> {task.network_enabled ? "✅" : "❌"}</div>
              <div><span className="text-muted-foreground">通知:</span> {task.notify_on === "always" ? "每次" : task.notify_on === "failure" ? "仅失败" : "不通知"}</div>
              <div><span className="text-muted-foreground">统计:</span> 共 {task.total_runs} 次，失败 {task.total_failures} 次</div>
            </div>

            <div className="flex gap-2 mt-4">
              <Button variant="outline" size="sm" onClick={() => setDialogOpen(true)}>编辑</Button>
              <Button variant="outline" size="sm" onClick={handleTrigger} disabled={!!task.current_run_id || !task.is_active || !!task.config_error_reason}>手动执行</Button>
              <Button variant="outline" size="sm" onClick={handleToggle}>{task.is_active ? "暂停" : "恢复"}</Button>
              <Button variant="destructive" size="sm" onClick={() => setDeleteOpen(true)}>删除</Button>
            </div>
          </CardContent>
        </Card>

        {/* Execution History */}
        <Card>
          <CardHeader>
            <CardTitle className="text-base">执行历史（最近 20 条）</CardTitle>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[80px]">状态</TableHead>
                  <TableHead className="w-[120px]">开始时间</TableHead>
                  <TableHead className="w-[80px]">耗时</TableHead>
                  <TableHead className="w-[60px]">重试</TableHead>
                  <TableHead>输出预览</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {task.recent_runs.length === 0 ? (
                  <TableRow>
                    <TableCell colSpan={5} className="text-center py-8 text-muted-foreground">暂无执行记录</TableCell>
                  </TableRow>
                ) : (
                  task.recent_runs.map((run) => {
                    const detail = runDetails[run.run_id];
                    return (
                      <Collapsible key={run.run_id} asChild>
                        <>
                          <TableRow>
                            <TableCell>
                              <Badge className={RUN_BADGE[run.status] || ""}>{run.status === "success" ? "✅" : run.status === "failed" ? "❌" : "⏳"}</Badge>
                            </TableCell>
                            <TableCell className="text-sm">{relativeTime(run.started_at)}</TableCell>
                            <TableCell className="text-sm">{formatDuration(run.duration_ms)}</TableCell>
                            <TableCell className="text-sm">{run.retry_attempt || 0}</TableCell>
                            <TableCell>
                              <CollapsibleTrigger asChild>
                                <button className="text-sm text-left hover:underline flex items-center gap-1" onClick={() => onExpandRun(run.run_id)}>
                                  {run.output_preview || run.error || "—"}
                                  <ChevronDown className="h-3 w-3" />
                                </button>
                              </CollapsibleTrigger>
                            </TableCell>
                          </TableRow>
                          <CollapsibleContent asChild>
                            <TableRow>
                              <TableCell colSpan={5} className="bg-muted/50 p-4">
                                {detail?.loading ? (
                                  <Loader2 className="h-4 w-4 animate-spin" />
                                ) : detail?.output ? (
                                  <pre className="whitespace-pre-wrap text-xs max-h-[300px] overflow-y-auto">{detail.output}</pre>
                                ) : detail?.error ? (
                                  <div className="text-sm text-destructive">
                                    <p>{detail.error}</p>
                                    {detail.errorStage && <p className="text-xs text-muted-foreground mt-1">阶段: {detail.errorStage}</p>}
                                  </div>
                                ) : (
                                  <span className="text-muted-foreground text-sm">点击展开加载...</span>
                                )}
                              </TableCell>
                            </TableRow>
                          </CollapsibleContent>
                        </>
                      </Collapsible>
                    );
                  })
                )}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      </Main>

      <TaskDialog open={dialogOpen} onOpenChange={setDialogOpen} task={task} onSuccess={() => { setDialogOpen(false); fetchTask(); }} />

      <AlertDialog open={deleteOpen} onOpenChange={setDeleteOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认删除</AlertDialogTitle>
            <AlertDialogDescription>
              删除后不可恢复。{task.current_run_id ? "正在执行的任务会继续完成。" : ""}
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
