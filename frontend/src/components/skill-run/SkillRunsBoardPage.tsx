"use client";

import Link from "next/link";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  ArrowUpDown,
  ClipboardList,
  Download,
  FileSearch,
  FileText,
  Loader2,
  MoreHorizontal,
  RefreshCcw,
  RotateCcw,
  Search,
  Undo2,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { useAuth, canExecuteOwnedRun } from "@/lib/auth-context";
import {
  type ReviewListItem,
  type ReviewQuery,
  type ReviewType,
  type RunStatus,
  REVIEW_TYPE_OPTIONS,
  cancelSkillRun,
  downloadReviewReport,
  listSkillRuns,
  retryReview,
  reviewTypeLabel,
  getFeatureFlagsResult,
} from "@/lib/api";
import { canAccessProductCapability, matchProductCapability, type ProductRole } from "@/lib/product-capabilities";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PilotStatusBanner, isTableBatchPilotSchema } from "@/components/PilotStatusBanner";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { cn } from "@/lib/utils";
import { getSkillRunDisplaySubtitle, getSkillRunDisplayTitle } from "@/lib/skill-run-display";
import {
  getCancelSkillRunToastMessage,
  getSkillRunStatusMeta,
  isCancellableSkillRunStatus,
  SKILL_RUN_STATUS_META,
} from "./skillRunStatus";

const OUTCOME_META: Record<
  string,
  { badge: "success" | "warning" | "secondary"; label: string }
> = {
  normal: { badge: "success", label: "正常输出" },
  insufficient_info: { badge: "warning", label: "信息不足" },
  blocked: { badge: "warning", label: "阻断" },
  issue: { badge: "warning", label: "不符合" },
  review_needed: { badge: "warning", label: "需复核" },
  ok: { badge: "success", label: "全部符合" },
  na: { badge: "secondary", label: "不适用" },
};

const ALL_VALUE = "__all__";

type SortKey = "case_name" | "status" | "created_at";
type SortDirection = "asc" | "desc";

function formatDateTime(value: string): string {
  try {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    return date.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

function getActiveFilterCount(query: ReviewQuery): number {
  return [
    query.status,
    query.review_type,
    query.keyword,
    query.date_from,
    query.date_to,
  ].filter(Boolean).length;
}

function sortItems(
  items: ReviewListItem[],
  sortKey: SortKey | null,
  sortDirection: SortDirection,
): ReviewListItem[] {
  if (!sortKey) {
    return items;
  }

  const factor = sortDirection === "asc" ? 1 : -1;
  return [...items].sort((left, right) => {
    if (sortKey === "case_name") {
      return factor * getSkillRunDisplayTitle(left).localeCompare(getSkillRunDisplayTitle(right), "zh-CN");
    }
    if (sortKey === "status") {
      return factor * (
        getSkillRunStatusMeta(left.status).order - getSkillRunStatusMeta(right.status).order
      );
    }
    const leftTime = new Date(left.created_at).getTime();
    const rightTime = new Date(right.created_at).getTime();
    return factor * (leftTime - rightTime);
  });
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
    <div className={cn("space-y-1.5", className)}>
      <div className="text-badge text-muted-foreground">{label}</div>
      {children}
    </div>
  );
}

function SortHeaderButton({
  label,
  active,
  direction,
  onClick,
}: {
  label: string;
  active: boolean;
  direction: SortDirection;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 text-caption font-medium text-muted-foreground transition-colors hover:text-foreground",
        active && "text-foreground",
      )}
    >
      <span>{label}</span>
      <ArrowUpDown className={cn("size-3.5", active ? "text-foreground" : "text-muted-foreground")} />
      {active ? <span className="text-[10px]">{direction === "asc" ? "↑" : "↓"}</span> : null}
    </button>
  );
}

function ReviewTypeBadges({
  record,
  isCaseRun,
  isTableBatchPilot,
}: {
  record: ReviewListItem;
  isCaseRun: boolean;
  isTableBatchPilot: boolean;
}) {
  return (
    <div className="flex flex-wrap gap-1">
      {record.review_types.length > 0 ? (
        record.review_types.map((type) => (
          <Badge key={type} variant="outline">
            {reviewTypeLabel(type)}
          </Badge>
        ))
      ) : (
        <Badge variant="outline">{isCaseRun ? "未标注类型" : "通用运行"}</Badge>
      )}
      {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
    </div>
  );
}

function RunActionsMenu({
  record,
  isCaseRun,
  canRetry,
  canCancel,
  onView,
  onDownload,
  onRetry,
  onCancel,
}: {
  record: ReviewListItem;
  isCaseRun: boolean;
  canRetry: boolean;
  canCancel: boolean;
  onView: () => void;
  onDownload: (runId: string, format: "markdown" | "pdf" | "doctor_markdown") => void;
  onRetry: (runId: string) => void;
  onCancel: (runId: string) => void;
}) {
  const cancelRequested = record.status === "cancel_requested";
  if (!isCaseRun && !canRetry && !canCancel) return null;

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="ghost"
          size="icon"
          className="size-8 text-muted-foreground transition-colors hover:bg-surface-subtle hover:text-foreground"
          aria-label="更多操作"
        >
          <MoreHorizontal className="size-4" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem onSelect={onView}>
          <Search className="size-4" />
          查看详情
        </DropdownMenuItem>
        {isCaseRun ? <DropdownMenuSeparator /> : null}
        {isCaseRun ? (
          <DropdownMenuItem onSelect={() => onDownload(record.run_id, "markdown")}>
            <Download className="size-4" />
            导出摘要 MD
          </DropdownMenuItem>
        ) : null}
        {isCaseRun ? (
          <DropdownMenuItem onSelect={() => onDownload(record.run_id, "doctor_markdown")}>
            <FileText className="size-4" />
            导出完整报告
          </DropdownMenuItem>
        ) : null}
        {canRetry ? (
          <DropdownMenuItem onSelect={() => onRetry(record.run_id)}>
            <RotateCcw className="size-4" />
            重跑
          </DropdownMenuItem>
        ) : null}
        {canCancel ? (
          <DropdownMenuItem
            disabled={cancelRequested}
            onSelect={() => {
              if (!cancelRequested) {
                onCancel(record.run_id);
              }
            }}
          >
            <XCircle className="size-4" />
            {cancelRequested ? "取消中" : "取消运行"}
          </DropdownMenuItem>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function SkillRunsBoardPage(): JSX.Element {
  const router = useRouter();
  const { user: authUser } = useAuth();
  const [items, setItems] = useState<ReviewListItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState<ReviewQuery>({ page: 1, page_size: 10 });
  const [keywordInput, setKeywordInput] = useState("");
  const [statusInput, setStatusInput] = useState<string>(ALL_VALUE);
  const [reviewTypeInput, setReviewTypeInput] = useState<string>(ALL_VALUE);
  const [dateFromInput, setDateFromInput] = useState("");
  const [dateToInput, setDateToInput] = useState("");
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [total, setTotal] = useState(0);
  const [schedulerEnabled, setSchedulerEnabled] = useState(false);

  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((result) => {
      if (active) setSchedulerEnabled(!result.statusUnknown && result.flags.scheduler);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    void load();
  }, [query]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const result = await listSkillRuns(query);
      setItems(result.items);
      setTotal(result.total);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载分析列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function onRetry(runId: string): Promise<void> {
    try {
      const result = await retryReview(runId);
      if (result.run_id) {
        toast.success("重跑已创建", {
          action: {
            label: "查看新运行",
            onClick: () => router.push(skillRunDetailHref(result.run_id, window.location.pathname + window.location.search)),
          },
        });
      } else {
        toast.success("重跑已创建");
      }
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onCancel(runId: string): Promise<void> {
    try {
      const result = await cancelSkillRun(runId);
      toast.success(getCancelSkillRunToastMessage(result.status));
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "取消失败");
    }
  }

  async function onDownload(
    runId: string,
    format: "markdown" | "pdf" | "doctor_markdown",
  ): Promise<void> {
    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      if (format === "pdf") {
        anchor.download = `${runId}.pdf`;
      } else if (format === "doctor_markdown") {
        anchor.download = `${runId}.doctor.md`;
      } else {
        anchor.download = `${runId}.md`;
      }
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  function applyFilters(): void {
    setQuery((prev) => ({
      ...prev,
      status: (statusInput === ALL_VALUE ? "" : statusInput) as RunStatus | "",
      review_type: (reviewTypeInput === ALL_VALUE
        ? ""
        : reviewTypeInput) as ReviewType | "",
      keyword: keywordInput.trim(),
      date_from: dateFromInput || undefined,
      date_to: dateToInput || undefined,
      page: 1,
    }));
  }

  function resetFilters(): void {
    setKeywordInput("");
    setStatusInput(ALL_VALUE);
    setReviewTypeInput(ALL_VALUE);
    setDateFromInput("");
    setDateToInput("");
    setQuery((prev) => ({
      ...prev,
      status: "",
      review_type: "",
      keyword: "",
      date_from: undefined,
      date_to: undefined,
      page: 1,
    }));
  }

  function toggleSort(nextKey: SortKey): void {
    if (sortKey === nextKey) {
      setSortDirection((prev) => (prev === "asc" ? "desc" : "asc"));
      return;
    }
    setSortKey(nextKey);
    setSortDirection(nextKey === "created_at" ? "desc" : "asc");
  }

  const activeFilterCount = getActiveFilterCount(query);
  const visibleItems = sortItems(items, sortKey, sortDirection);

  return (
    <>
      <Header breadcrumbs={[{ label: "任务看板" }]}>
        <div className="ml-auto flex items-center gap-2">
          <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
            {loading ? <Loader2 className="size-4 animate-spin" /> : <RefreshCcw className="size-4" />}
            刷新
          </Button>
          <Button size="sm" asChild>
            <Link href="/my-skills">
              <ClipboardList className="size-4" />
              浏览能力
            </Link>
          </Button>
        </div>
      </Header>
      <Main>
        <div className="mx-auto flex max-w-[1400px] flex-col gap-6">
          <nav aria-label="任务分类" className="flex flex-wrap items-center gap-2 rounded-md border border-faint bg-card p-2">
            <Button size="sm" aria-current="page">运行记录</Button>
            {schedulerEnabled && authUser && canAccessProductCapability(matchProductCapability("/scheduled-tasks")!, { role: authUser.role as ProductRole, accessProfile: authUser.access_profile, featureFlags: { scheduler: schedulerEnabled } }) ? <Button variant="ghost" size="sm" asChild><Link href="/scheduled-tasks">定时任务</Link></Button> : null}
            <span className="ml-auto px-2 text-caption-light text-muted-foreground">运行记录展示每次执行的结果；定时任务可设置执行时间并管理调度。</span>
          </nav>
          {authUser?.role !== "admin" ? <p className="text-sm text-muted-foreground">{authUser?.role === "viewer" ? "当前账号只能查看和下载运行结果，不能取消、重跑或创建定时任务。" : "只能取消或重跑自己的运行；其他运行可查看和下载。"}</p> : null}
          <PageSectionCard
            title="运行记录"
            description="按状态、类型与时间范围筛选实际运行，并快速回到结果或导出报告。"
            action={
              <div className="flex flex-wrap items-center justify-end gap-2">
                <Badge variant="secondary">共 {total} 条</Badge>
                <Badge variant={activeFilterCount > 0 ? "info" : "secondary"}>
                  已应用筛选 {activeFilterCount}
                </Badge>
                <Badge variant="secondary">每页 {query.page_size ?? 10} 条</Badge>
              </div>
            }
          >
            <ListToolbar
              actions={
                <>
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    <Undo2 className="size-4" />
                    重置
                  </Button>
                  <Button size="sm" onClick={applyFilters}>
                    <Search className="size-4" />
                    查询
                  </Button>
                </>
              }
            >
              <ToolbarField label="状态">
                <Select value={statusInput} onValueChange={setStatusInput}>
                  <SelectTrigger className="w-[160px]">
                    <SelectValue placeholder="全部状态" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部状态</SelectItem>
                    {Object.entries(SKILL_RUN_STATUS_META).map(([value, meta]) => (
                      <SelectItem key={value} value={value}>
                        {meta.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="分析类型">
                <Select value={reviewTypeInput} onValueChange={setReviewTypeInput}>
                  <SelectTrigger className="w-[220px]">
                    <SelectValue placeholder="全部分析类型" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部分析类型</SelectItem>
                    {REVIEW_TYPE_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="关键词" className="min-w-[240px] flex-1">
                <Input
                  placeholder="任务名称 / 病例标识 / 能力名称"
                  value={keywordInput}
                  onChange={(event) => setKeywordInput(event.target.value)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter") {
                      applyFilters();
                    }
                  }}
                />
              </ToolbarField>

              <ToolbarField label="开始日期">
                <Input
                  type="date"
                  className="w-[170px]"
                  value={dateFromInput}
                  onChange={(event) => setDateFromInput(event.target.value)}
                />
              </ToolbarField>

              <ToolbarField label="结束日期">
                <Input
                  type="date"
                  className="w-[170px]"
                  value={dateToInput}
                  onChange={(event) => setDateToInput(event.target.value)}
                />
              </ToolbarField>
            </ListToolbar>

            {loading && items.length === 0 ? (
              <SectionSkeleton variant="table" />
            ) : visibleItems.length === 0 ? (
              <div className="px-[20px] py-[24px]">
                <EmptyState
                  icon={<FileSearch className="size-12" />}
                  title={activeFilterCount > 0 ? "没有匹配的分析任务" : "尚无分析任务"}
                  description={
                    activeFilterCount > 0
                      ? "换一个筛选条件，或清空条件后重新查看全部任务。"
                      : "上传文档并运行分析后，任务会出现在这里。"
                  }
                  action={
                    activeFilterCount > 0 ? (
                      <Button variant="outline" size="sm" onClick={resetFilters}>
                        清空筛选
                      </Button>
                    ) : (
                      <Button variant="accent" size="sm" asChild>
                        <Link href="/my-skills">浏览能力</Link>
                      </Button>
                    )
                  }
                />
              </div>
            ) : (
              <>
                <div className="border-b border-faint px-[20px] py-[12px]">
                  <div className="flex flex-wrap items-center gap-2 text-caption-light text-muted-foreground">
                    <span>当前页 {visibleItems.length} 条</span>
                    {sortKey ? (
                      <Badge variant="outline">
                        排序: {sortKey === "case_name" ? "任务 / 运行" : sortKey === "status" ? "状态" : "创建时间"}
                        {sortDirection === "asc" ? " ↑" : " ↓"}
                      </Badge>
                    ) : null}
                    {loading ? (
                      <span className="inline-flex items-center gap-1.5">
                        <Loader2 className="size-3.5 animate-spin" />
                        正在刷新
                      </span>
                    ) : null}
                  </div>
                </div>

                <div className="grid gap-3 px-[16px] py-[12px] md:hidden">
                  {visibleItems.map((record) => {
                    const isCaseRun = record.runner_scope !== "general";
                    const displayTitle = getSkillRunDisplayTitle(record);
                    const displaySubtitle = getSkillRunDisplaySubtitle(record);
                    const canRetry =
                      isCaseRun && canExecuteOwnedRun(authUser, record.operator);
                    const canCancel =
                      canExecuteOwnedRun(authUser, record.operator) &&
                      isCancellableSkillRunStatus(record.status);
                    const outcomeMeta = OUTCOME_META[record.final_outcome] ?? null;
                    const isTableBatchPilot = isTableBatchPilotSchema(record.result_schema_version);

                    return (
                      <article
                        key={record.run_id}
                        className="rounded-md border border-border bg-surface px-4 py-4 shadow-sm"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1 space-y-2">
                            <Link
                              href={skillRunDetailHref(record.run_id, window.location.pathname + window.location.search)}
                              className="line-clamp-2 text-sm font-semibold leading-5 text-foreground hover:text-primary"
                            >
                              {displayTitle}
                            </Link>
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge variant={getSkillRunStatusMeta(record.status).badge}>
                                {getSkillRunStatusMeta(record.status).label}
                              </Badge>
                              {outcomeMeta ? (
                                <Badge variant={outcomeMeta.badge}>{outcomeMeta.label}</Badge>
                              ) : null}
                            </div>
                          </div>
                          <RunActionsMenu
                            record={record}
                            isCaseRun={isCaseRun}
                            canRetry={canRetry}
                            canCancel={canCancel}
                            onView={() => router.push(skillRunDetailHref(record.run_id, window.location.pathname + window.location.search))}
                            onDownload={(runId, format) => void onDownload(runId, format)}
                            onRetry={(runId) => void onRetry(runId)}
                            onCancel={(runId) => void onCancel(runId)}
                          />
                        </div>

                        <div className="mt-3 space-y-2">
                          <ReviewTypeBadges
                            record={record}
                            isCaseRun={isCaseRun}
                            isTableBatchPilot={isTableBatchPilot}
                          />
                          <div className="grid grid-cols-1 gap-2 text-xs text-muted-foreground">
                            <div>
                              <span className="font-medium text-foreground">对象：</span>
                              {displaySubtitle}
                            </div>
                            <div>
                              <span className="font-medium text-foreground">创建时间：</span>
                              {formatDateTime(record.created_at)}
                              {record.duration_ms ? ` · 耗时 ${(record.duration_ms / 1000).toFixed(1)}s` : ""}
                            </div>
                          </div>
                        </div>

                        <div className="mt-4 flex gap-2">
                          <Button size="sm" className="flex-1" asChild>
                            <Link href={skillRunDetailHref(record.run_id, window.location.pathname + window.location.search)}>查看详情</Link>
                          </Button>
                          {isCaseRun ? (
                            <Button
                              variant="outline"
                              size="sm"
                              onClick={() => void onDownload(record.run_id, "markdown")}
                            >
                              导出
                            </Button>
                          ) : null}
                        </div>
                      </article>
                    );
                  })}
                </div>

                <div className="hidden overflow-x-auto md:block">
                  <Table className="min-w-[960px]">
                    <TableHeader>
                      <TableRow className="hover:bg-transparent">
                        <TableHead className="w-[280px]">
                          <SortHeaderButton
                            label="任务 / 运行"
                            active={sortKey === "case_name"}
                            direction={sortDirection}
                            onClick={() => toggleSort("case_name")}
                          />
                        </TableHead>
                        <TableHead className="w-[170px]">对象</TableHead>
                        <TableHead className="w-[240px]">分析类型</TableHead>
                        <TableHead className="w-[120px]">
                          <SortHeaderButton
                            label="状态"
                            active={sortKey === "status"}
                            direction={sortDirection}
                            onClick={() => toggleSort("status")}
                          />
                        </TableHead>
                        <TableHead className="w-[140px]">结果</TableHead>
                        <TableHead className="w-[220px]">
                          <SortHeaderButton
                            label="创建时间"
                            active={sortKey === "created_at"}
                            direction={sortDirection}
                            onClick={() => toggleSort("created_at")}
                          />
                        </TableHead>
                        <TableHead className="w-[110px] text-right">操作</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {visibleItems.map((record) => {
                        const isCaseRun = record.runner_scope !== "general";
                        const displayTitle = getSkillRunDisplayTitle(record);
                        const displaySubtitle = getSkillRunDisplaySubtitle(record);
                        const canRetry =
                          isCaseRun && canExecuteOwnedRun(authUser, record.operator);
                        const canCancel =
                          canExecuteOwnedRun(authUser, record.operator) &&
                          isCancellableSkillRunStatus(record.status);
                        const outcomeMeta = OUTCOME_META[record.final_outcome] ?? null;
                        const isTableBatchPilot = isTableBatchPilotSchema(record.result_schema_version);

                        return (
                          <TableRow key={record.run_id} className="group">
                            <TableCell className="align-top">
                              <div className="space-y-1.5">
                                <Link
                                  href={skillRunDetailHref(record.run_id, window.location.pathname + window.location.search)}
                                  className="line-clamp-2 text-caption font-medium text-foreground transition-colors hover:text-primary"
                                >
                                  {displayTitle}
                                </Link>
                                <div className="text-badge text-muted-foreground">
                                  {isCaseRun ? "点击案例名称查看详情与报告" : "点击名称查看运行详情"}
                                </div>
                              </div>
                            </TableCell>
                            <TableCell className="align-top text-caption-light text-muted-foreground">
                              {displaySubtitle}
                            </TableCell>
                            <TableCell className="align-top">
                              <ReviewTypeBadges
                                record={record}
                                isCaseRun={isCaseRun}
                                isTableBatchPilot={isTableBatchPilot}
                              />
                            </TableCell>
                            <TableCell className="align-top">
                              <Badge variant={getSkillRunStatusMeta(record.status).badge}>
                                {getSkillRunStatusMeta(record.status).label}
                              </Badge>
                            </TableCell>
                            <TableCell className="align-top">
                              {outcomeMeta ? (
                                <Badge variant={outcomeMeta.badge}>{outcomeMeta.label}</Badge>
                              ) : (
                                <span className="text-caption-light text-muted-foreground">-</span>
                              )}
                            </TableCell>
                            <TableCell className="align-top">
                              <div className="space-y-1">
                                <div className="tabular-nums text-caption-light text-foreground">
                                  {formatDateTime(record.created_at)}
                                </div>
                                {record.duration_ms ? (
                                  <div className="text-badge text-muted-foreground">
                                    耗时 {(record.duration_ms / 1000).toFixed(1)}s
                                  </div>
                                ) : null}
                              </div>
                            </TableCell>
                            <TableCell className="align-top">
                              <div className="flex items-center justify-end gap-2">
                                <Button variant="ghost" size="sm" asChild className="hidden sm:inline-flex">
                                  <Link href={skillRunDetailHref(record.run_id, window.location.pathname + window.location.search)}>查看</Link>
                                </Button>
                                <RunActionsMenu
                                  record={record}
                                  isCaseRun={isCaseRun}
                                  canRetry={canRetry}
                                  canCancel={canCancel}
                                  onView={() => router.push(skillRunDetailHref(record.run_id, window.location.pathname + window.location.search))}
                                  onDownload={(runId, format) => void onDownload(runId, format)}
                                  onRetry={(runId) => void onRetry(runId)}
                                  onCancel={(runId) => void onCancel(runId)}
                                />
                              </div>
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </div>

                <div className="border-t border-faint px-[12px]">
                  <DataTablePagination
                    page={query.page ?? 1}
                    pageSize={query.page_size ?? 10}
                    total={total}
                    onPageChange={(page) => setQuery((prev) => ({ ...prev, page }))}
                    onPageSizeChange={(size) =>
                      setQuery((prev) => ({ ...prev, page_size: size, page: 1 }))
                    }
                  />
                </div>
              </>
            )}
          </PageSectionCard>
        </div>
      </Main>
    </>
  );
}

export default SkillRunsBoardPage;
