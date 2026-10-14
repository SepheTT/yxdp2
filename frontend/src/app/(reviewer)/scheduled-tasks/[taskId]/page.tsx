"use client";
import Link from "next/link";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

import { useCallback, useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle,
  CalendarClock,
  ChevronDown,
  Loader2,
  PauseCircle,
  PlayCircle,
  RefreshCcw,
  ShieldAlert,
  Trash2,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import {
  getFeatureFlags,
  getScheduledTask,
  getGeneralTask,
  pauseScheduledTask,
  resumeScheduledTask,
  triggerScheduledTask,
  deleteScheduledTask,
  type ScheduledTaskDetail,
  type WorkflowTraceStep,
} from "@/lib/api";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { toast } from "sonner";

const CONFIG_ERROR_COPY: Record<string, { badge: string; alert: string }> = {
  skill_missing: { badge: "技能不存在", alert: "关联技能不存在或已被删除，任务无法继续执行。请编辑任务更换技能或删除任务。" },
  skill_archived: { badge: "技能已下线", alert: "关联技能已被管理员下线，任务已自动暂停。恢复上线后可重新启用任务。" },
  version_unavailable: { badge: "无可用版本", alert: "技能无已发布版本，任务无法执行。请联系技能发布者。" },
  runtime_not_ready: { badge: "运行时未就绪", alert: "技能运行时未就绪（deep_agent 模式）。请等待 preflight 完成或联系管理员。" },
};

const SKIP_REASON_COPY: Record<string, { title: string; alert: string }> = {
  maintenance_window: {
    title: "维护窗口内已跳过一次执行",
    alert: "该任务在技能运行入口维护期被安全跳过，系统已自动释放 lease，不会记为失败。",
  },
};

type RunDetailCache = Record<string, {
  loaded: boolean;
  loading: boolean;
  runtimeMode: "default" | "deep_agent" | "workflow" | null;
  workflowTrace: WorkflowTraceStep[] | null;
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

function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}

function formatSchedule(task: ScheduledTaskDetail): string {
  if (task.trigger_type === "cron") {
    return task.cron_expression || "—";
  }
  const intervalSeconds = task.interval_seconds || 0;
  if (intervalSeconds >= 3600 && intervalSeconds % 3600 === 0) {
    return `每 ${intervalSeconds / 3600} 小时执行一次`;
  }
  if (intervalSeconds >= 60 && intervalSeconds % 60 === 0) {
    return `每 ${intervalSeconds / 60} 分钟执行一次`;
  }
  return `每 ${intervalSeconds} 秒执行一次`;
}

function StatCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success" | "danger";
}) {
  return (
    <div
      className={[
        "rounded-2xl border px-4 py-4 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : tone === "danger"
            ? "border-danger-border bg-danger-bg"
            : "border-border bg-background/80",
      ].join(" ")}
    >
      <div className="text-xs font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-xs leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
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
    try {
      if (task.is_active) {
        await pauseScheduledTask(task.task_id);
        toast.success("任务已暂停");
      } else {
        await resumeScheduledTask(task.task_id);
        toast.success("任务已恢复");
      }
      await fetchTask();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换任务状态失败");
    }
  };

  const handleTrigger = async () => {
    if (!task) return;
    try {
      const res = await triggerScheduledTask(task.task_id);
      if (res.status === "skipped") {
        toast.info(res.reason || "任务本次执行已跳过");
      } else {
        toast.success("已触发一次手动执行");
      }
      await fetchTask();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "手动触发失败");
    }
  };

  const handleDelete = async () => {
    if (!task) return;
    try {
      await deleteScheduledTask(task.task_id);
      toast.success("任务已删除");
      router.push("/scheduled-tasks");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "删除任务失败");
    }
  };

  const onExpandRun = async (runId: string) => {
    const cached = runDetails[runId];
    if (cached?.loaded || cached?.loading) return;
    setRunDetails((prev) => ({
      ...prev,
      [runId]: {
        loaded: false,
        loading: true,
        runtimeMode: null,
        workflowTrace: null,
        output: null,
        error: null,
        errorStage: null,
      },
    }));
    try {
      const run = await getGeneralTask(runId);
      setRunDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: true,
          loading: false,
          runtimeMode: run.runtime_mode,
          workflowTrace: run.workflow_trace || null,
          output: run.output || null,
          error: run.error || null,
          errorStage: run.error_stage || null,
        },
      }));
    } catch {
      setRunDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: false,
          loading: false,
          runtimeMode: null,
          workflowTrace: null,
          output: null,
          error: "加载失败",
          errorStage: null,
        },
      }));
    }
  };

  const configErr = task?.config_error_reason ? CONFIG_ERROR_COPY[task.config_error_reason] : null;
  const skipInfo = task?.last_skip_reason ? SKIP_REASON_COPY[task.last_skip_reason] : null;

  if (loading) {
    return (
      <>
        <Header breadcrumbs={[
          { label: "工作台" },
          { label: "定时任务", href: "/scheduled-tasks" },
          { label: "任务详情" },
        ]} />
        <Main className="space-y-6">
          <section className="rounded-lg border border-faint px-6 py-6 shadow-sm">
            <div className="h-6 w-28 rounded bg-muted" />
            <div className="mt-4 h-12 w-full max-w-xl rounded bg-muted" />
            <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {Array.from({ length: 4 }).map((_, index) => (
                <div key={index} className="h-24 rounded-2xl border border-border bg-background/80" />
              ))}
            </div>
          </section>
          <div className="grid gap-6 xl:grid-cols-[minmax(0,1.35fr)_360px]">
            <PageSectionCard title="最近执行" description="最近 20 次运行记录与输出详情。">
              <SectionSkeleton rows={4} variant="list" />
            </PageSectionCard>
            <div className="space-y-6">
              <PageSectionCard title="任务配置" description="调度、运行时和通知配置。">
                <SectionSkeleton rows={5} variant="list" />
              </PageSectionCard>
            </div>
          </div>
        </Main>
      </>
    );
  }

  if (error || !task) {
    return (
      <>
        <Header breadcrumbs={[
          { label: "工作台" },
          { label: "定时任务", href: "/scheduled-tasks" },
          { label: "任务详情" },
        ]} />
        <Main>
          <PageSectionCard
            title="任务详情"
            description="如果任务已被删除或当前无权限查看，会在这里提示。"
          >
            <div className="px-6 py-6">
              <EmptyState
                icon={<CalendarClock className="h-10 w-10" />}
                title="任务详情暂时不可用"
                description={error || "任务不存在，或者已经被删除。"}
                action={(
                  <Button variant="outline" onClick={() => void fetchTask()}>
                    <RefreshCcw className="mr-2 h-4 w-4" />
                    重新加载
                  </Button>
                )}
              />
            </div>
          </PageSectionCard>
        </Main>
      </>
    );
  }

  const successRate = task.total_runs > 0
    ? `${Math.max(0, Math.round(((task.total_runs - task.total_failures) / task.total_runs) * 100))}%`
    : "—";
  const currentRunLabel = task.current_run_id ? "本次执行中" : task.is_active ? "已启用" : "已暂停";

  return (
    <>
      <Header breadcrumbs={[
        { label: "工作台" },
        { label: "定时任务", href: "/scheduled-tasks" },
        { label: task.task_name },
      ]} />
      <Main className="space-y-6">
        <section className="rounded-lg border border-faint px-6 py-6 shadow-sm">
          <div className="flex flex-col gap-5">
            <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
              <div className="space-y-3">
                <div className="flex flex-wrap gap-2">
                  <Badge variant="outline" className="bg-background/70">Scheduler Detail</Badge>
                  <Badge variant={statusBadgeVariant(task.current_run_id ? "running" : task.is_active ? "active" : "paused")}>
                    {currentRunLabel}
                  </Badge>
                  {configErr ? (
                    <Badge variant="danger">{configErr.badge}</Badge>
                  ) : null}
                </div>
                <div className="space-y-2">
                  <h1 className="text-3xl font-semibold tracking-tight text-foreground">{task.task_name}</h1>
                  <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                    这里收拢了任务的调度配置、运行健康和最近 20 次执行输出，方便快速排查任务运行情况。
                  </p>
                </div>
                <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                  <Badge variant="secondary" className="bg-background/80">
                    技能 {task.skill_name || "已下线"}
                  </Badge>
                  <Badge variant="secondary" className="bg-background/80">
                    调度 {formatSchedule(task)}
                  </Badge>
                  <Badge variant="secondary" className="bg-background/80">
                    最近创建于 {formatDateTime(task.created_at)}
                  </Badge>
                </div>
              </div>

              <div className="flex flex-wrap gap-2">
                <Button variant="outline" size="sm" onClick={() => setDialogOpen(true)}>
                  编辑任务
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => void handleTrigger()}
                  disabled={!!task.current_run_id || !task.is_active || !!task.config_error_reason}
                >
                  <PlayCircle className="mr-2 h-4 w-4" />
                  手动执行
                </Button>
                <Button variant="outline" size="sm" onClick={() => void handleToggle()}>
                  {task.is_active ? (
                    <PauseCircle className="mr-2 h-4 w-4" />
                  ) : (
                    <RefreshCcw className="mr-2 h-4 w-4" />
                  )}
                  {task.is_active ? "暂停任务" : "恢复任务"}
                </Button>
                <Button variant="destructive" size="sm" onClick={() => setDeleteOpen(true)}>
                  <Trash2 className="mr-2 h-4 w-4" />
                  删除
                </Button>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <StatCard
                label="下次执行"
                value={task.next_run_at ? relativeTime(task.next_run_at) : "待定"}
                hint={task.next_run_at ? formatDateTime(task.next_run_at) : "暂停或等待修复后重新计算"}
              />
              <StatCard
                label="成功率"
                value={successRate}
                hint={`总计 ${task.total_runs} 次执行，失败 ${task.total_failures} 次`}
                tone={task.total_failures > 0 ? "default" : "success"}
              />
              <StatCard
                label="当前状态"
                value={currentRunLabel}
                hint={task.current_run_id ? "已有实例在执行，详情见下方最近执行列表" : "当前没有运行中的实例"}
              />
              <StatCard
                label="联网与通知"
                value={task.network_enabled ? "联网开启" : "离线模式"}
                hint={task.notify_on === "always" ? "每次执行都通知" : task.notify_on === "failure" ? "仅失败时通知" : "当前不通知"}
                tone={configErr ? "danger" : "default"}
              />
            </div>
          </div>
        </section>

        {configErr ? (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertTitle>{configErr.badge}</AlertTitle>
            <AlertDescription>{configErr.alert}</AlertDescription>
          </Alert>
        ) : null}

        {skipInfo && task.last_skip_at ? (
          <Alert>
            <ShieldAlert className="h-4 w-4" />
            <AlertTitle>{skipInfo.title}</AlertTitle>
            <AlertDescription>
              {skipInfo.alert} 本次未创建运行。最近一次跳过时间：{formatDateTime(task.last_skip_at)}。
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="grid gap-6 xl:grid-cols-[minmax(0,1.35fr)_360px]">
          <PageSectionCard
            title="最近执行"
            description="点击运行详情查看完整结果，也可展开记录查看输出或错误阶段。"
          >
            <div className="space-y-4 px-6 py-5">
              {task.recent_runs.length === 0 ? (
                <EmptyState
                  icon={<CalendarClock className="h-10 w-10" />}
                  title="暂无执行记录"
                  description="任务还没有产生运行历史，首次执行后这里会显示最近 20 条结果。"
                />
              ) : (
                task.recent_runs.map((run) => {
                  const detail = runDetails[run.run_id];
                  return (
                    <Collapsible key={run.run_id} className="rounded-2xl border border-border bg-secondary">
                      <div className="flex flex-col gap-4 px-4 py-4 md:flex-row md:items-start md:justify-between">
                        <div className="space-y-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={getSkillRunStatusMeta(run.status).badge}>
                              {getSkillRunStatusMeta(run.status).label}
                            </Badge>
                            {run.runtime_mode === "workflow" ? (
                              <Badge variant="info" className="bg-background/80">
                                Workflow
                              </Badge>
                            ) : null}
                            {run.runtime_mode === "deep_agent" ? (
                              <Badge variant="outline" className="bg-background/80">
                                Deep Agent
                              </Badge>
                            ) : null}
                            <span className="text-xs text-muted-foreground">
                              {run.started_at ? `${relativeTime(run.started_at)} · ${formatDateTime(run.started_at)}` : "尚未开始"}
                            </span>
                          </div>
                          <p className="text-sm font-medium text-foreground">
                            {run.output_preview || run.error || "暂无输出预览"}
                          </p>
                          <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                            {run.run_id ? <Link className="text-primary underline" href={skillRunDetailHref(run.run_id, `/scheduled-tasks/${encodeURIComponent(task.task_id)}`)}>查看运行详情</Link> : <span>{run.error || "本次未创建运行。"}</span>}
                            <Badge variant="secondary" className="bg-background/80">
                              耗时 {formatDuration(run.duration_ms)}
                            </Badge>
                            <Badge variant="secondary" className="bg-background/80">
                              重试 {run.retry_attempt || 0} 次
                            </Badge>
                            {detail?.errorStage ? (
                              <Badge variant="warning" className="bg-background/80">
                                失败阶段 {detail.errorStage}
                              </Badge>
                            ) : null}
                          </div>
                        </div>
                        <CollapsibleTrigger asChild>
                          <Button
                            variant="outline"
                            size="sm"
                            className="shrink-0"
                            disabled={!run.run_id}
                            onClick={() => void onExpandRun(run.run_id)}
                          >
                            展开详情
                            <ChevronDown className="ml-2 h-4 w-4" />
                          </Button>
                        </CollapsibleTrigger>
                      </div>
                      <CollapsibleContent>
                        <div className="border-t border-border px-4 py-4">
                          {detail?.loading ? (
                            <div className="flex items-center gap-2 text-sm text-muted-foreground">
                              <Loader2 className="h-4 w-4 animate-spin" />
                              正在加载该次运行输出...
                            </div>
                          ) : (
                            <div className="space-y-4">
                              {detail?.loaded ? (
                                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                                  <Badge variant="outline" className="bg-background/80">
                                    Run ID {run.run_id}
                                  </Badge>
                                  {detail.runtimeMode === "workflow" ? <Badge variant="info">Workflow</Badge> : null}
                                  {detail.runtimeMode === "deep_agent" ? <Badge variant="outline">Deep Agent</Badge> : null}
                                </div>
                              ) : (
                                <div className="text-sm text-muted-foreground">点击展开后会按需加载该次运行的完整输出。</div>
                              )}

                              {detail?.output ? (
                                <pre className="max-h-[320px] overflow-y-auto whitespace-pre-wrap rounded-xl bg-background px-4 py-4 text-xs leading-6 text-foreground">
                                  {detail.output}
                                </pre>
                              ) : null}

                              {detail?.error ? (
                                <div className="rounded-xl border border-danger-border bg-danger-bg px-4 py-4 text-sm text-danger-fg">
                                  <p>{detail.error}</p>
                                  {detail.errorStage ? (
                                    <p className="mt-2 text-xs text-muted-foreground">失败阶段: {detail.errorStage}</p>
                                  ) : null}
                                </div>
                              ) : null}

                              {detail?.workflowTrace && detail.workflowTrace.length > 0 ? (
                                <WorkflowTracePanel trace={detail.workflowTrace} mode="detail" defaultOpen />
                              ) : null}

                              {detail?.loaded && !detail.output && !detail.error && (!detail.workflowTrace || detail.workflowTrace.length === 0) ? (
                                <div className="text-sm text-muted-foreground">该次运行没有可展示的输出或工作流轨迹。</div>
                              ) : null}
                            </div>
                          )}
                        </div>
                      </CollapsibleContent>
                    </Collapsible>
                  );
                })
              )}
            </div>
          </PageSectionCard>

          <div className="space-y-6">
            <PageSectionCard
              title="任务配置"
              description="查看调度、超时、重叠控制和通知等配置字段。"
            >
              <div className="space-y-4 px-6 py-5 text-sm">
                <div className="space-y-1">
                  <div className="text-xs font-medium text-muted-foreground">技能与版本</div>
                  <div className="font-medium text-foreground">
                    {task.skill_name || "技能已下线"}
                    {task.current_skill_version_name ? ` (${task.current_skill_version_name})` : ""}
                  </div>
                </div>
                <div className="space-y-1">
                  <div className="text-xs font-medium text-muted-foreground">调度规则</div>
                  <div className="font-medium text-foreground">{formatSchedule(task)}</div>
                  <div className="text-xs text-muted-foreground">时区 {task.timezone || "UTC"}</div>
                </div>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1">
                    <div className="text-xs font-medium text-muted-foreground">失败重试</div>
                    <div className="font-medium text-foreground">{task.max_retries} 次</div>
                    <div className="text-xs text-muted-foreground">重试间隔 {task.retry_delay_seconds} 秒</div>
                  </div>
                  <div className="space-y-1">
                    <div className="text-xs font-medium text-muted-foreground">执行超时</div>
                    <div className="font-medium text-foreground">{task.timeout_seconds} 秒</div>
                    <div className="text-xs text-muted-foreground">
                      {task.network_enabled ? "允许联网执行" : "保持离线执行"}
                    </div>
                  </div>
                </div>
                <div className="space-y-1">
                  <div className="text-xs font-medium text-muted-foreground">通知策略</div>
                  <div className="font-medium text-foreground">
                    {task.notify_on === "always" ? "每次执行都通知" : task.notify_on === "failure" ? "仅失败时通知" : "不发送通知"}
                  </div>
                </div>
                <div className="space-y-2">
                  <div className="text-xs font-medium text-muted-foreground">输入内容</div>
                  <div className="rounded-xl border border-border bg-secondary px-4 py-3 text-sm leading-6 text-foreground">
                    {task.input_text?.trim() || "当前没有附加输入内容。"}
                  </div>
                </div>
              </div>
            </PageSectionCard>

            <PageSectionCard
              title="运行健康"
              description="帮助快速判断这个任务是稳定执行、暂时暂停，还是需要配置修复。"
            >
              <div className="space-y-4 px-6 py-5 text-sm">
                <div className="rounded-2xl border border-border bg-secondary px-4 py-4">
                  <div className="text-xs font-medium text-muted-foreground">最近一次执行</div>
                  <div className="mt-2 font-medium text-foreground">
                    {task.last_run_at ? `${relativeTime(task.last_run_at)} · ${formatDateTime(task.last_run_at)}` : "尚未执行"}
                  </div>
                  {task.last_run_status ? (
                    <Badge variant={getSkillRunStatusMeta(task.last_run_status).badge} className="mt-2">
                      {getSkillRunStatusMeta(task.last_run_status).label}
                    </Badge>
                  ) : null}
                </div>
                <div className="rounded-2xl border border-border bg-secondary px-4 py-4">
                  <div className="text-xs font-medium text-muted-foreground">运行可见性</div>
                  <div className="mt-2 font-medium text-foreground">
                    {task.is_active ? "任务已启用" : "任务当前暂停"}
                  </div>
                  <div className="mt-1 text-xs leading-relaxed text-muted-foreground">
                    {task.current_run_id
                      ? "有实例正在运行，新的手动触发会被暂时禁用。"
                      : task.is_active
                        ? "调度器会按既定规则自动触发。"
                        : "恢复任务后才会重新参与调度。"}
                  </div>
                </div>
                <div className="rounded-2xl border border-border bg-secondary px-4 py-4">
                  <div className="text-xs font-medium text-muted-foreground">最近一次维护期跳过</div>
                  <div className="mt-2 font-medium text-foreground">
                    {task.last_skip_at ? `${relativeTime(task.last_skip_at)} · ${formatDateTime(task.last_skip_at)}` : "暂无记录"}
                  </div>
                  {skipInfo ? (
                    <p className="mt-2 text-xs leading-6 text-muted-foreground">{skipInfo.alert}</p>
                  ) : null}
                </div>
                {configErr ? (
                  <div className="rounded-2xl border border-danger-border bg-danger-bg px-4 py-4">
                    <div className="flex items-center gap-2 font-medium text-danger-fg">
                      <ShieldAlert className="h-4 w-4" />
                      {configErr.badge}
                    </div>
                    <p className="mt-2 text-xs leading-6 text-muted-foreground">{configErr.alert}</p>
                  </div>
                ) : null}
              </div>
            </PageSectionCard>
          </div>
        </div>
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
