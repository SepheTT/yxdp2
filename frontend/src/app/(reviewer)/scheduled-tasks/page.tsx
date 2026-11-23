"use client";

import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  CalendarClock,
  CheckCircle2,
  Loader2,
  MoreHorizontal,
  PauseCircle,
  PlayCircle,
  Plus,
  RefreshCcw,
  Search,
  ShieldAlert,
  TimerReset,
  XCircle,
} from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import {
  getFeatureFlags,
  listScheduledTasks,
  pauseScheduledTask,
  resumeScheduledTask,
  triggerScheduledTask,
  deleteScheduledTask,
  type ScheduledTask,
  type ScheduledTaskListResponse,
  type SelectableScheduledSkill,
} from "@/lib/api";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { useSelectableScheduledSkills } from "@/components/scheduled-tasks/selectable";
import { scheduleConfigError, scheduleLabel, scheduleTimezone } from "@/components/scheduled-tasks/presentation";
import { TaskDialog } from "@/components/scheduled-tasks/TaskDialog";
import { oneShotEndLabel, shanghaiDateTime } from '@/components/scheduled-tasks/one-shot';
import { toast } from "sonner";

type TaskDisplayStatus = "active" | "paused" | "executing" | "error" | "completed";

function deriveDisplayStatus(task: ScheduledTask): TaskDisplayStatus {
  if (task.completed_at) return 'completed';
  if (!task.is_active) return "paused";
  if (task.current_run_id) return "executing";
  if (task.config_error_reason) return "error";
  return "active";
}

const STATUS_META: Record<
  TaskDisplayStatus,
  {
    variant: "success" | "secondary" | "info" | "danger";
    label: string;
    description: string;
  }
> = {
  active: { variant: "success", label: "已启用", description: "会按计划持续调度" },
  paused: { variant: "secondary", label: "已暂停", description: "任务被手动停用" },
  executing: { variant: "info", label: "本次执行中", description: "当前有一次任务实例正在运行" },
  error: { variant: "danger", label: "配置异常", description: "能力版本或运行条件异常" },
  completed: { variant: 'secondary', label: '已完成', description: '一次性计划已结束，不会再次调度' },
};

const RUN_BADGE: Record<string, "success" | "danger" | "info"> = {
  success: "success",
  failed: "danger",
  running: "info",
};

const RUN_LABEL: Record<string, string> = {
  success: "成功",
  failed: "失败",
  running: "执行中",
};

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
  const days = Math.floor(hours / 24);
  return `${days} 天${suffix}`;
}

function formatDateTime(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("zh-CN", { hour12: false });
}

function ToolbarField({
  label,
  className,
  children,
}: {
  label: string;
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={`space-y-1.5 ${className ?? ""}`}>
      <div className="text-badge text-muted-foreground">{label}</div>
      {children}
    </div>
  );
}

function SummaryCard({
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
        "rounded-xl border px-3 py-3 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : tone === "danger"
            ? "border-danger-border bg-danger-bg"
            : "border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-badge tracking-wide text-muted-foreground">{label}</div>
          {hint ? (
            <div className="mt-1 text-[11px] leading-5 text-muted-foreground">{hint}</div>
          ) : null}
        </div>
        <div className="shrink-0 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      </div>
    </div>
  );
}

export default function ScheduledTasksPage() {
  const { user } = useAuth();
  const router = useRouter();
  const searchParams = useSearchParams();
  // 「创建定时任务」 on the publish success page hands over an exact published
  // version. The dialog opens pre-selected on it and submits it, so the schedule
  // is bound to that version rather than to "whatever is published later".
  const presetSkillId = searchParams.get("skill_id");
  const presetSkillVersionId = searchParams.get("skill_version_id");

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
  const latestListRequest = useRef(0);

  // Filters
  const [statusFilter, setStatusFilter] = useState("current");
  const [showHistory, setShowHistory] = useState(false);
  const [skillFilter, setSkillFilter] = useState<string>("all");
  const [keyword, setKeyword] = useState("");
  const [page, setPage] = useState(0);
  const [pageSize, setPageSize] = useState(10);

  // Dialog
  const [dialogOpen, setDialogOpen] = useState(false);
  const [editingTask, setEditingTask] = useState<ScheduledTask | null>(null);
  const actorId = user?.user_id;
  const canLoad = featureOk === true && user?.role !== "viewer";
  const catalog = useSelectableScheduledSkills(actorId, canLoad);
  const handoffKey = presetSkillId && presetSkillVersionId
    ? JSON.stringify([presetSkillId, presetSkillVersionId]) : undefined;
  const consumed = useRef<string>();
  const handoffPending = Boolean(handoffKey && consumed.current !== handoffKey);
  const handoffLookup = useSelectableScheduledSkills(
    actorId, canLoad && handoffPending,
    presetSkillId ?? undefined, presetSkillVersionId ?? undefined,
  );
  const [activeHandoff, setActiveHandoff] = useState<SelectableScheduledSkill | null>(null);
  const [handoffUnavailable, setHandoffUnavailable] = useState(false);

  useEffect(() => {
    setDialogOpen(false);
    setEditingTask(null);
    setActiveHandoff(null);
    setHandoffUnavailable(false);
  }, [actorId]);

  const consumeHandoff = useCallback(() => {
    if (!handoffKey || consumed.current === handoffKey) return false;
    consumed.current = handoffKey;
    const params = new URLSearchParams(searchParams.toString());
    params.delete("skill_id");
    params.delete("skill_version_id");
    const query = params.toString();
    router.replace(query ? `/scheduled-tasks?${query}` : "/scheduled-tasks", { scroll: false });
    return true;
  }, [handoffKey, router, searchParams]);

  useEffect(() => {
    if (!handoffKey) {
      consumed.current = undefined;
      return;
    }
    if (!actorId || !canLoad || catalog.status !== "ready"
        || handoffLookup.status !== "ready" || !consumeHandoff()) return;
    const item = handoffLookup.items[0];
    if (item) {
      setActiveHandoff(item);
      setEditingTask(null);
      setDialogOpen(true);
    } else {
      setHandoffUnavailable(true);
    }
  }, [actorId, canLoad, catalog.status, consumeHandoff, handoffKey, handoffLookup.items, handoffLookup.status]);

  function openTaskDialog(task: ScheduledTask | null) {
    consumeHandoff();
    setActiveHandoff(null);
    setHandoffUnavailable(false);
    setEditingTask(task);
    setDialogOpen(true);
  }

  function closeDialog(open: boolean) {
    setDialogOpen(open);
    if (!open) setActiveHandoff(null);
  }

  const availableCount = catalog.items.length + Number(
    Boolean(activeHandoff && !catalog.items.some((skill) => skill.skill_id === activeHandoff.skill_id)),
  );

  // Delete confirmation
  const [deleteTarget, setDeleteTarget] = useState<ScheduledTask | null>(null);

  const listQuery = useMemo(() => ({
    status: showHistory ? "history" as const : statusFilter,
    skill_id: skillFilter === "all" ? undefined : skillFilter,
    keyword: keyword || undefined,
    limit: pageSize,
    offset: page * pageSize,
  }), [showHistory, statusFilter, skillFilter, keyword, page, pageSize]);
  const latestListQuery = useRef(listQuery);
  useLayoutEffect(() => {
    latestListQuery.current = listQuery;
  }, [listQuery]);

  const fetchData = useCallback(async () => {
    const request = ++latestListRequest.current;
    setLoading(true);
    setError("");
    try {
      const res = await listScheduledTasks(latestListQuery.current);
      if (request === latestListRequest.current) setData(res);
    } catch {
      if (request === latestListRequest.current) setError("加载失败，请稍后重试");
    } finally {
      if (request === latestListRequest.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (canLoad && actorId) void fetchData();
    return () => { latestListRequest.current++; };
  }, [actorId, canLoad, fetchData, listQuery]);

  const items = data?.items ?? [];
  const total = data?.total ?? 0;
  const distinctSkills = data?.distinct_skills ?? [];
  const activeFilterCount = Number(!showHistory && statusFilter !== "current")
    + Number(skillFilter !== "all")
    + Number(keyword.trim().length > 0);
  const pageStats = useMemo(() => {
    return items.reduce(
      (acc, task) => {
        const status = deriveDisplayStatus(task);
        acc[status] += 1;
        return acc;
      },
      { active: 0, paused: 0, executing: 0, error: 0, completed: 0 } as Record<TaskDisplayStatus, number>,
    );
  }, [items]);

  if (featureOk === null) {
    return (
      <>
        <Header breadcrumbs={[{ label: "工作台" }, { label: "定时任务" }]} />
        <Main className="space-y-6">
          <section className="rounded-2xl border border-faint px-5 py-4 shadow-sm">
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(720px,auto)] xl:items-center">
              <div className="space-y-3">
                <div className="h-8 w-44 rounded bg-muted" />
                <div className="flex flex-wrap gap-2">
                  <div className="h-6 w-28 rounded-full bg-muted" />
                  <div className="h-6 w-28 rounded-full bg-muted" />
                  <div className="h-6 w-28 rounded-full bg-muted" />
                </div>
              </div>
              <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                {Array.from({ length: 4 }).map((_, index) => (
                  <div key={index} className="h-20 rounded-xl border border-faint bg-background/80" />
                ))}
              </div>
            </div>
          </section>
          <PageSectionCard title="定时任务列表">
            <SectionSkeleton rows={6} variant="table" />
          </PageSectionCard>
        </Main>
      </>
    );
  }
  if (featureOk === false) {
    router.replace("/");
    return null;
  }

  const handleToggleActive = async (task: ScheduledTask) => {
    try {
      if (task.is_active) {
        await pauseScheduledTask(task.task_id);
        toast.success("定时任务已暂停");
      } else {
        await resumeScheduledTask(task.task_id);
        toast.success("定时任务已恢复");
      }
      await fetchData();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换定时任务状态失败");
    }
  };

  const handleTrigger = async (task: ScheduledTask) => {
    try {
      const res = await triggerScheduledTask(task.task_id);
      if (res.status === "skipped") {
        toast.info(res.reason || "定时任务本次执行已跳过");
      } else {
        toast.success("已触发一次手动执行");
      }
      await fetchData();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "手动触发失败");
    }
  };

  const handleDelete = async () => {
    if (!deleteTarget) return;
    try {
      await deleteScheduledTask(deleteTarget.task_id);
      setDeleteTarget(null);
      toast.success("定时任务已删除");
      await fetchData();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "删除定时任务失败");
    }
  };

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }, { label: "定时任务" }]}>
        {catalog.status === "ready" && availableCount > 0 && (
          <Button size="sm" onClick={() => openTaskDialog(null)}>
            <Plus className="h-4 w-4 mr-1" /> 新建定时任务
          </Button>
        )}
      </Header>
      <Main className="space-y-6">
        <section className="rounded-2xl border border-faint px-5 py-4 shadow-sm">
          <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(720px,auto)] xl:items-center">
            <div className="space-y-3">
              <h1 className="text-section-heading text-foreground">
                定时任务
              </h1>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">
                  筛选结果 {total} 条
                </Badge>
                <Badge variant="secondary" className="bg-background/80">
                  本页运行中 {pageStats.active + pageStats.executing} 条
                </Badge>
                {catalog.status === "ready" && <Badge variant="secondary" className="bg-background/80">
                  可选能力 {availableCount} 项
                </Badge>}
                {catalog.status === "loading" && <span role="status">正在加载可选能力…</span>}
                {activeFilterCount > 0 ? (
                  <Badge variant="warning" className="bg-background/80">
                    已启用 {activeFilterCount} 个筛选条件
                  </Badge>
                ) : null}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <SummaryCard
                label="运行中"
                value={String(pageStats.active)}
                hint=""
                tone="success"
              />
              <SummaryCard
                label="执行中"
                value={String(pageStats.executing)}
                hint=""
              />
              <SummaryCard
                label="已暂停"
                value={String(pageStats.paused)}
                hint=""
              />
              <SummaryCard
                label="异常"
                value={String(pageStats.error)}
                hint=""
                tone="danger"
              />
            </div>
          </div>
        </section>

        {catalog.status === "error" && <Alert variant="destructive">
          <AlertTitle>暂时无法加载可选能力</AlertTitle>
          <AlertDescription><Button variant="outline" size="sm" onClick={catalog.retry}>重试加载能力</Button></AlertDescription>
        </Alert>}
        {catalog.status === "ready" && availableCount === 0 && <Alert>
          <AlertTitle>当前没有可以定时运行的能力</AlertTitle>
          <AlertDescription>
            定时任务只能发送文字。需要手动选择病历、表格或上传文件的能力，请在能力页面运行。
            请联系平台管理员，为你开通支持定时运行的能力。
          </AlertDescription>
        </Alert>}
        {handoffUnavailable && <Alert>
          <AlertTitle>这个版本目前无法定时运行</AlertTitle>
          <AlertDescription>请在能力页面运行，或另选支持定时的能力。</AlertDescription>
        </Alert>}
        {handoffPending && handoffLookup.status === "error" && <Alert variant="destructive">
          <AlertTitle>暂时无法确认指定版本</AlertTitle>
          <AlertDescription><Button variant="outline" size="sm" onClick={handoffLookup.retry}>重试确认版本</Button></AlertDescription>
        </Alert>}
        <PageSectionCard
          title={showHistory ? "已下线任务历史" : "定时任务列表"}
          action={(
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => { setShowHistory(!showHistory); setPage(0); }}>
                {showHistory ? "返回当前任务" : "查看已下线任务历史"}
              </Button>
              <Button variant="outline" size="sm" onClick={() => { void fetchData(); catalog.retry(); }} disabled={loading}>
                {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCcw className="mr-2 h-4 w-4" />}
                刷新
              </Button>
            </div>
          )}
        >
          <ListToolbar
            actions={(
              <>
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setStatusFilter("current");
                    setSkillFilter("all");
                    setKeyword("");
                    setPage(0);
                  }}
                >
                  <TimerReset className="mr-2 h-4 w-4" />
                  重置筛选
                </Button>

              </>
            )}
          >
            <ToolbarField label="任务名或关键词" className="min-w-[220px] flex-1">
              <div className="relative">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
                <Input
                  placeholder="搜索任务名..."
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  className="h-10 pl-9"
                  onKeyDown={(e) => e.key === "Enter" && void fetchData()}
                />
              </div>
            </ToolbarField>

            {!showHistory && <ToolbarField label="状态">
              <Select value={statusFilter} onValueChange={(v) => { if (v) { setStatusFilter(v); setPage(0); } }}>
                <SelectTrigger className="h-10 w-[150px]">
                  <SelectValue placeholder="状态" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="current">当前任务</SelectItem>
                  <SelectItem value="active">已启用</SelectItem>
                  <SelectItem value="executing">本次执行中</SelectItem>
                  <SelectItem value="paused">已暂停</SelectItem>
                  <SelectItem value="completed">已结束（一次性）</SelectItem>
                  <SelectItem value="error">配置异常</SelectItem>
                </SelectContent>
              </Select>
            </ToolbarField>}

            <ToolbarField label="能力">
              <Select value={skillFilter} onValueChange={(v) => { setSkillFilter(v); setPage(0); }}>
                <SelectTrigger className="h-10 w-[180px]">
                  <SelectValue placeholder="能力" />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">全部能力</SelectItem>
                  {distinctSkills.map((skill) => (
                    <SelectItem key={skill.skill_id} value={skill.skill_id}>
                      {skill.skill_name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </ToolbarField>
          </ListToolbar>

          {error ? (
            <div className="px-6 pt-4">
              <Alert variant="destructive">
                <ShieldAlert className="h-4 w-4" />
                <AlertTitle>定时任务列表加载失败</AlertTitle>
                <AlertDescription className="flex flex-wrap items-center gap-3">
                  <span>{error}</span>
                  <Button variant="outline" size="sm" onClick={() => void fetchData()}>
                    重新加载
                  </Button>
                </AlertDescription>
              </Alert>
            </div>
          ) : null}

          {loading && !data ? (
            <SectionSkeleton rows={6} variant="table" />
          ) : items.length === 0 ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<CalendarClock className="h-10 w-10" />}
                title={activeFilterCount ? "没有符合筛选条件的任务" : showHistory ? "还没有已下线任务" : "还没有定时任务"}
                description={activeFilterCount ? "请调整筛选条件。" : !showHistory && availableCount > 0 ? "新建任务后，可以在这里查看执行记录。" : ""}
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-[220px]">定时任务</TableHead>
                      <TableHead className="w-[130px]">状态</TableHead>
                      <TableHead className="w-[180px]">能力</TableHead>
                      <TableHead className="w-[220px]">调度规则</TableHead>
                      <TableHead className="w-[190px]">下次执行</TableHead>
                      <TableHead className="w-[220px]">最近一次</TableHead>
                      <TableHead className="w-[90px] text-center">启停</TableHead>
                      <TableHead className="w-[80px] text-right">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {items.map((task) => {
                      const displayStatus = deriveDisplayStatus(task);
                      const statusMeta = STATUS_META[displayStatus];
                      return (
                        <TableRow key={task.task_id} className="align-top">
                          <TableCell>
                            <div className="space-y-2">
                              <button
                                className="flex items-center gap-1.5 text-left text-caption font-medium text-foreground transition-colors hover:text-primary"
                                onClick={() => router.push(`/scheduled-tasks/${task.task_id}`)}
                              >
                                {displayStatus === "error" ? (
                                  <AlertTriangle className="h-3.5 w-3.5 text-danger-fg" />
                                ) : null}
                                <span>{task.task_name}</span>
                              </button>
                              <div className="text-badge text-muted-foreground">
                                累计执行 {task.total_runs} 次，失败 {task.total_failures} 次
                              </div>
                            </div>
                          </TableCell>
                          <TableCell>
                            <div className="space-y-2">
                              <Badge variant={statusMeta.variant}>
                                {oneShotEndLabel(task) || (task.config_error_reason ? scheduleConfigError(task.config_error_reason).badge : statusMeta.label)}
                              </Badge>
                              <p className="text-badge leading-relaxed text-muted-foreground">
                                {task.completed_at ? statusMeta.description : task.config_error_reason ? scheduleConfigError(task.config_error_reason).alert : task.trigger_type === 'run_at' && displayStatus === 'active' ? '将在指定时间执行一次' : statusMeta.description}
                              </p>
                            </div>
                          </TableCell>
                          <TableCell>
                            <div className="space-y-2">
                              <div className={task.skill_name ? "text-caption font-medium text-foreground" : "text-caption font-medium text-danger-fg"}>
                                {task.skill_name || "能力已下线"}
                              </div>
                              <div className="text-badge text-muted-foreground">
                                {scheduleTimezone(task.timezone)}
                              </div>
                            </div>
                          </TableCell>
                          <TableCell>
                            <div className="text-caption font-medium text-foreground">{scheduleLabel(task)}</div>
                          </TableCell>
                          <TableCell>
                            <div className="space-y-2">
                              <div className="text-caption font-medium text-foreground">
                                {task.completed_at ? '不再执行' : displayStatus === "paused" || displayStatus === "error"
                                  ? "暂停或等待修复"
                                  : relativeTime(task.next_run_at)}
                              </div>
                              <div className="text-badge text-muted-foreground">
                                {task.completed_at ? shanghaiDateTime(task.completed_at) : displayStatus === "paused" || displayStatus === "error"
                                  ? "恢复或修复后重新计算时间"
                                  : formatDateTime(task.next_run_at)}
                              </div>
                            </div>
                          </TableCell>
                          <TableCell>
                            <div className="space-y-2">
                              {task.last_run_status ? (
                                <Badge variant={RUN_BADGE[task.last_run_status] || "secondary"}>
                                  {task.last_run_status === "success"
                                    ? <CheckCircle2 className="h-3 w-3" />
                                    : <XCircle className="h-3 w-3" />}
                                  {RUN_LABEL[task.last_run_status] || getSkillRunStatusMeta(task.last_run_status).label}
                                </Badge>
                              ) : (
                                <span className="text-caption-light text-muted-foreground">暂无执行记录</span>
                              )}
                              <div className="text-badge text-muted-foreground">
                                {task.last_run_at ? `${relativeTime(task.last_run_at)} · ${formatDateTime(task.last_run_at)}` : "等待首次执行"}
                              </div>
                            </div>
                          </TableCell>
                          <TableCell className="text-center">
                            <div className="flex justify-center pt-1">
                              <Switch
                                checked={task.is_active}
                                disabled={Boolean(task.completed_at)}
                                onCheckedChange={() => void handleToggleActive(task)}
                              />
                            </div>
                          </TableCell>
                          <TableCell className="text-right">
                            <DropdownMenu>
                              <DropdownMenuTrigger asChild>
                                <Button variant="ghost" size="icon" className="h-8 w-8">
                                  <MoreHorizontal className="h-4 w-4" />
                                </Button>
                              </DropdownMenuTrigger>
                              <DropdownMenuContent align="end">
                                <DropdownMenuItem
                                  disabled={displayStatus === 'completed' || displayStatus === "executing" || displayStatus === "paused" || displayStatus === "error"}
                                  onClick={() => void handleTrigger(task)}
                                >
                                  手动触发
                                </DropdownMenuItem>
                                <DropdownMenuItem disabled={Boolean(task.completed_at) || (task.trigger_type === 'run_at' && Boolean(task.current_run_id))} onClick={() => openTaskDialog(task)}>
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
                    })}
                  </TableBody>
                </Table>
              </div>

              {total > 0 ? (
                <div className="border-t border-faint px-6 py-4">
                  <DataTablePagination
                    page={page + 1}
                    pageSize={pageSize}
                    total={total}
                    onPageChange={(nextPage) => setPage(nextPage - 1)}
                    onPageSizeChange={(size) => {
                      setPageSize(size);
                      setPage(0);
                    }}
                  />
                </div>
              ) : null}
            </>
          )}
        </PageSectionCard>
      </Main>

      <TaskDialog
        open={dialogOpen}
        onOpenChange={closeDialog}
        task={editingTask}
        catalog={catalog}
        handoff={activeHandoff}
        onSuccess={() => { closeDialog(false); void fetchData(); }}
      />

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
