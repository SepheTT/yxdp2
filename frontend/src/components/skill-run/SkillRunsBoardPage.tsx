"use client";

import Link from "next/link";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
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
  ApiRequestError,
  type ReviewListItem,
  setSkillRunArchived,
  type ReviewListResponse,
  type ReviewQuery,
  type RunStatus,
  cancelSkillRun,
  downloadSkillRunsExport,
  listSkillRuns,
  getFeatureFlagsResult,
} from "@/lib/api";
import { downloadBlob } from "@/lib/artifact-export";
import { executionDuration } from "@/lib/execution-duration";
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
import { Checkbox } from "@/components/ui/checkbox";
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
const CONCLUSION_LABELS: Record<string, string> = {
  'category:issue': '有问题', 'category:manual': '需人工', 'category:clear': '未见问题',
  'category:incomplete': '未完成', 'category:batch': '批量', 'category:other': '其他结论',
};
const COMPLETION_OPTIONS = [['complete','已完成'],['incomplete','未完成'],
  ['coverage_unknown','完成情况未确认'],['processing','处理中'],['success_incomplete','已结束但有未完成项']];
const LIMIT_OPTIONS = [['input_cap','一次能处理的资料量'],['cumulative_input_cap','累计处理的资料量'],
  ['output_cap','结果篇幅'],['model_attempt_cap','处理尝试次数'],['max_steps','可执行步骤数'],['max_rounds','可处理轮数'],
  ['time_cap','整次运行时间'],['node_time_cap','单份资料或单步用时'],['read_window_cap','一次能读取的资料量'],['read_total_cap','累计读取的资料量'],
  ['object_count_cap','可检查的份数'],['tool_result_cap','单步返回的资料量'],['retry_cap','可重试次数']];

function readRunBoardQuery(search: string): ReviewQuery {
  const params = new URLSearchParams(search);
  const page = Number(params.get("page") ?? 1);
  const pageSize = Number(params.get("page_size") ?? 10);
  const result: ReviewQuery = { page: Number.isSafeInteger(page) && page > 0 ? page : 1,
    page_size: [10, 20, 50].includes(pageSize) ? pageSize : 10 };
  for (const key of ["keyword", "skill_id", "conclusion"] as const) {
    const value = params.get(key)?.trim();
    if (value) result[key] = value;
  }
  const status = params.get("status");
  if (status && Object.prototype.hasOwnProperty.call(SKILL_RUN_STATUS_META, status)) result.status = status as RunStatus;
  for (const [key, options] of [["completion", COMPLETION_OPTIONS], ["limit_code", LIMIT_OPTIONS]] as const) {
    const value = params.get(key);
    if (value && options.some(([option]) => option === value)) result[key] = value;
  }
  if (params.get("edited") === "true") result.edited = true;
  if (params.get("archived") === "true") result.archived = true;
  for (const key of ["date_from", "date_to"] as const) {
    const value = params.get(key);
    if (value && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
      const date = new Date(value);
      if (!Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value) result[key] = value;
    }
  }
  return result;
}

function runBoardHref(pathname: string, search: string, query: ReviewQuery): string {
  const params = new URLSearchParams(search);
  for (const key of ["keyword", "skill_id", "status", "completion", "limit_code", "conclusion", "edited", "archived", "date_from", "date_to", "page", "page_size"] as const) {
    const value = query[key];
    if (!value || (key === "page" && value === 1) || (key === "page_size" && value === 10)) params.delete(key);
    else params.set(key, String(value));
  }
  return params.size ? `${pathname}?${params}` : pathname;
}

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
    query.completion,
    query.limit_code,
    query.archived,
    query.status,
    query.skill_id,
    query.conclusion,
    query.edited,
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

function displayedStatus(record: ReviewListItem) {
  const status = getSkillRunStatusMeta(record.status);
  const completion = record.result_completion;
  if (record.status !== 'success') return status;
  if (completion?.state === 'incomplete') return { ...status, badge: 'warning' as const, label: '未完成' };
  if (completion?.state === 'coverage_unknown' && completion.label !== '未知') {
    return { ...status, badge: 'warning' as const, label: '待核对' };
  }
  return status;
}

function RunConclusion({ record, className }: { record: ReviewListItem; className?: string }) {
  const outcomeMeta = OUTCOME_META[record.final_outcome] ?? null;
  return (
    <div className={cn("flex flex-col items-start gap-1", className)}>
      {record.result_completion ? (
        <Badge variant="outline">{record.result_completion.state === 'coverage_unknown' && record.status === 'success'
          ? record.result_completion.label === '未知' ? '已有结果，完成情况未记录' : '已有结果，检查范围待核对'
          : record.result_completion.label}</Badge>
      ) : outcomeMeta ? (
        <Badge variant={outcomeMeta.badge}>{outcomeMeta.label}</Badge>
      ) : record.final_outcome ? (
        <Badge variant="outline">{record.final_outcome}</Badge>
      ) : (
        <span className="text-caption-light text-muted-foreground">—</span>
      )}
      {record.edited ? <span className="text-xs text-warning-fg">已修改</span> : null}
    </div>
  );
}

function RunActionsMenu({
  record,
  canCancel,
  onArchive,
  onView,
  onCancel,
}: {
  record: ReviewListItem;
  canCancel: boolean;
  onArchive?: () => void;
  onView: () => void;
  onCancel: (runId: string) => void;
}) {
  const cancelRequested = record.status === "cancel_requested";
  if (!canCancel && !onArchive) return null;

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
        {onArchive && <DropdownMenuItem onSelect={onArchive}>{record.archived_at ? "恢复到运行记录" : "归档运行"}</DropdownMenuItem>}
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
  const pathname = usePathname();
  const search = useSearchParams().toString();
  const { user: authUser } = useAuth();
  const isAdmin = authUser?.role === "admin";
  const query = useMemo(() => {
    const next = readRunBoardQuery(search);
    if (!isAdmin) {
      delete next.limit_code;
      delete next.archived;
    }
    return next;
  }, [search, isAdmin]);
  const returnHref = runBoardHref(pathname, search, query);
  const [items, setItems] = useState<ReviewListItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const loadController = useRef<AbortController | null>(null);
  const [keywordInput, setKeywordInput] = useState(query.keyword ?? "");
  const [statusInput, setStatusInput] = useState<string>(query.status || ALL_VALUE);
  const [completionInput, setCompletionInput] = useState<string>(query.completion || ALL_VALUE);
  const [archiveInput, setArchiveInput] = useState(query.archived === true);
  const [limitInput, setLimitInput] = useState<string>(query.limit_code || ALL_VALUE);
  const [skillInput, setSkillInput] = useState<string>(query.skill_id || ALL_VALUE);
  const [conclusionInput, setConclusionInput] = useState<string>(query.conclusion || ALL_VALUE);
  const [editedInput, setEditedInput] = useState(query.edited ?? false);
  const [skillOptions, setSkillOptions] = useState<NonNullable<ReviewListResponse["skills"]>>([]);
  const [conclusionOptions, setConclusionOptions] = useState<string[]>([]);
  const [exporting, setExporting] = useState(false);
  const [dateFromInput, setDateFromInput] = useState(query.date_from ?? "");
  const [dateToInput, setDateToInput] = useState(query.date_to ?? "");
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [loadedCount, setLoadedCount] = useState<{ query: ReviewQuery; total: number } | null>(null);
  const [schedulerEnabled, setSchedulerEnabled] = useState(false);

  useEffect(() => {
    setKeywordInput(query.keyword ?? "");
    setStatusInput(query.status || ALL_VALUE);
    setCompletionInput(query.completion || ALL_VALUE);
    setLimitInput(query.limit_code || ALL_VALUE);
    setArchiveInput(query.archived === true);
    setSkillInput(query.skill_id || ALL_VALUE);
    setConclusionInput(query.conclusion || ALL_VALUE);
    setEditedInput(query.edited ?? false);
    setDateFromInput(query.date_from ?? "");
    setDateToInput(query.date_to ?? "");
  }, [query]);

  function setQuery(next: (previous: ReviewQuery) => ReviewQuery): void {
    const href = runBoardHref(pathname, search, next(query));
    if (href === `${pathname}${search ? `?${search}` : ""}`) void load();
    else router.replace(href, { scroll: false });
  }

  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((result) => {
      if (active) setSchedulerEnabled(!result.statusUnknown && result.flags.scheduler);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    void load();
    return () => { loadController.current?.abort(); };
  }, [query]);

  async function load(): Promise<void> {
    loadController.current?.abort();
    const controller = new AbortController();
    loadController.current = controller;
    let timedOut = false;
    const timeout = setTimeout(() => { timedOut = true; controller.abort(); }, 30_000);
    setLoading(true);
    setLoadError("");
    try {
      const result = await listSkillRuns(query, controller.signal);
      if (loadController.current !== controller || controller.signal.aborted) return;
      setItems(result.items);
      setLoadedCount({ query, total: result.total });
      setSkillOptions(result.skills ?? []);
      setConclusionOptions(result.conclusions ?? []);
    } catch (error) {
      if (loadController.current !== controller || (controller.signal.aborted && !timedOut)) return;
      const message = timedOut ? "筛选请求超时，请重试。" :
        `筛选请求失败：${error instanceof Error ? error.message : "服务暂时不可用"}`;
      setLoadError(message);
      toast.error(message);
    } finally {
      clearTimeout(timeout);
      if (loadController.current === controller) setLoading(false);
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

  function applyFilters(): void {
    setQuery((prev) => ({
      ...prev,
      status: (statusInput === ALL_VALUE ? "" : statusInput) as RunStatus | "",
      completion: completionInput === ALL_VALUE ? undefined : completionInput,
      limit_code: !isAdmin || limitInput === ALL_VALUE ? undefined : limitInput,
      archived: isAdmin && archiveInput || undefined,
      skill_id: skillInput === ALL_VALUE ? undefined : skillInput,
      conclusion: conclusionInput === ALL_VALUE ? undefined : conclusionInput,
      edited: editedInput || undefined,
      keyword: keywordInput.trim(),
      date_from: dateFromInput || undefined,
      date_to: dateToInput || undefined,
      page: 1,
    }));
  }

  function resetFilters(): void {
    setKeywordInput("");
    setStatusInput(ALL_VALUE);
    setCompletionInput(ALL_VALUE);
    setLimitInput(ALL_VALUE);
    setArchiveInput(false);
    setSkillInput(ALL_VALUE);
    setConclusionInput(ALL_VALUE);
    setEditedInput(false);
    setDateFromInput("");
    setDateToInput("");
    setQuery((prev) => ({
      ...prev,
      status: "",
      completion: undefined,
      limit_code: undefined,
      archived: undefined,
      skill_id: undefined,
      conclusion: undefined,
      edited: undefined,
      keyword: "",
      date_from: undefined,
      date_to: undefined,
      page: 1,
    }));
  }

  async function onArchive(record: ReviewListItem) {
    try {
      await setSkillRunArchived(record.run_id, !record.archived_at);
      toast.success(record.archived_at ? "已恢复到运行记录" : "运行已归档，可在已归档记录中恢复");
      if (items.length === 1 && (query.page ?? 1) > 1) setQuery(previous => ({...previous, page: (previous.page ?? 1) - 1}));
      else await load();
    } catch {
      toast.error("暂时无法更新这条运行的归档状态");
    }
  }

  async function exportSkillResults(): Promise<void> {
    if (!query.skill_id) return;
    setExporting(true);
    try {
      const blob = await downloadSkillRunsExport({
        skill_id: query.skill_id,
        date_from: query.date_from,
        date_to: query.date_to,
      });
      downloadBlob(blob, blob.downloadFilename || "运行记录结果.xlsx");
    } catch (error) {
      const failure = error instanceof ApiRequestError ? error : null;
      if (failure?.error_code === "no_author_results_to_export") {
        toast.error("这个能力的结果暂不支持按能力汇总导出，请在每次运行的结果页导出 Excel");
      } else {
        toast.error(failure?.status === 404 ? "这个能力在所选时间内没有可导出的结果" : "导出失败，请稍后重试");
      }
    } finally {
      setExporting(false);
    }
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
  // Keep a chosen conclusion selectable even when the latest list no longer offers it.
  const conclusionChoices =
    conclusionInput !== ALL_VALUE && !conclusionOptions.includes(conclusionInput)
      ? [...conclusionOptions, conclusionInput]
      : conclusionOptions;
  const visibleItems = sortItems(items, sortKey, sortDirection);
  const confirmedTotal = !loading && !loadError && loadedCount?.query === query ? loadedCount.total : null;

  return (
    <>
      <Header breadcrumbs={[{ label: "运行记录" }]}>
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
            description="按能力、结论、状态与时间范围筛选实际运行；选定能力并查询后，可把这段时间的结果导出成 Excel。"
            action={
              <div className="flex flex-wrap items-center justify-end gap-2">
                {confirmedTotal !== null ? <Badge variant="secondary">共 {confirmedTotal} 条</Badge> : null}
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
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => void exportSkillResults()}
                    disabled={!query.skill_id || exporting || query.archived}
                    title={query.skill_id ? undefined : "先在“能力”里选一个能力并点查询"}
                  >
                    {exporting ? <Loader2 className="size-4 animate-spin" /> : <Download className="size-4" />}
                    导出这个能力的结果（Excel）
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

              <ToolbarField label="完成情况">
                <Select value={completionInput} onValueChange={setCompletionInput}>
                  <SelectTrigger className="w-[180px]"><SelectValue /></SelectTrigger>
                  <SelectContent>{[[ALL_VALUE,'全部完成情况'],...COMPLETION_OPTIONS].map(([value,label]) =>
                    <SelectItem key={value} value={value}>{label}</SelectItem>)}</SelectContent>
                </Select>
              </ToolbarField>
              {isAdmin && <ToolbarField label="运行中遇到的限制">
                <Select value={limitInput} onValueChange={setLimitInput}>
                  <SelectTrigger className="w-[180px]" aria-label="运行中遇到的限制"><SelectValue /></SelectTrigger>
                  <SelectContent>{[[ALL_VALUE,'全部限制'],...LIMIT_OPTIONS].map(([value,label]) =>
                    <SelectItem key={value} value={value}>{label}</SelectItem>)}</SelectContent>
                </Select>
              </ToolbarField>}
              {isAdmin && <ToolbarField label="归档状态">
                <Select value={archiveInput ? "archived" : "current"} onValueChange={v => setArchiveInput(v === "archived")}>
                  <SelectTrigger className="w-[145px]" aria-label="归档状态"><SelectValue /></SelectTrigger>
                  <SelectContent><SelectItem value="current">当前记录</SelectItem><SelectItem value="archived">已归档</SelectItem></SelectContent>
                </Select>
              </ToolbarField>}
              <ToolbarField label="能力">
                <Select
                  value={skillInput}
                  onValueChange={(value) => {
                    if (value !== skillInput) setConclusionInput(ALL_VALUE);
                    setSkillInput(value);
                  }}
                >
                  <SelectTrigger className="w-[220px]" aria-label="能力">
                    <SelectValue placeholder="全部能力" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部能力</SelectItem>
                    {skillOptions.map((skill) => (
                      <SelectItem key={skill.skill_id} value={skill.skill_id}>
                        {skill.skill_name || skill.skill_id}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="结论">
                <Select value={conclusionInput} onValueChange={setConclusionInput}>
                  <SelectTrigger className="w-[180px]" aria-label="结论">
                    <SelectValue placeholder="全部结论" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部结论</SelectItem>
                    {conclusionChoices.map((conclusion) => (
                      <SelectItem key={conclusion} value={conclusion}>
                        {CONCLUSION_LABELS[conclusion] || conclusion}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <div className="flex items-end">
                <label className="flex h-9 cursor-pointer items-center gap-2 text-sm text-foreground">
                  <Checkbox
                    checked={editedInput}
                    onCheckedChange={(checked) => setEditedInput(checked === true)}
                  />
                  只看改过的
                </label>
              </div>

              <ToolbarField label="关键词" className="min-w-[240px] flex-1">
                <Input
                  placeholder="上传文件名 / 病案号、住院号等编号 / 能力名称"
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

            {loadError ? (
              <div role="alert" className="mb-4 rounded-md border p-4 text-sm">
                <p>{loadError} 已保留筛选条件。{items.length > 0 ? "下方为上次成功加载的结果。" : "尚未加载到结果。"}</p>
                <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>重试筛选</Button>
              </div>
            ) : null}
            {loading && items.length === 0 ? (
              <SectionSkeleton variant="table" />
            ) : visibleItems.length === 0 && loadError ? null : visibleItems.length === 0 ? (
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
                    const displayTitle = getSkillRunDisplayTitle(record);
                    const displaySubtitle = getSkillRunDisplaySubtitle(record);
                    const duration = executionDuration(record.duration_ms);
                    const canCancel =
                      canExecuteOwnedRun(authUser, record.operator) &&
                      isCancellableSkillRunStatus(record.status);
                    const isTableBatchPilot = isTableBatchPilotSchema(record.result_schema_version);

                    return (
                      <article
                        key={record.run_id}
                        className="rounded-md border border-border bg-surface px-4 py-4 shadow-sm"
                      >
                        <div className="flex items-start justify-between gap-3">
                          <div className="min-w-0 flex-1 space-y-2">
                            <Link
                              href={skillRunDetailHref(record.run_id, returnHref)}
                              className="line-clamp-2 text-sm font-semibold leading-5 text-foreground hover:text-primary"
                            >
                              {displayTitle}
                            </Link>
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge variant={displayedStatus(record).badge}>
                                {displayedStatus(record).label}
                              </Badge>
                              {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
                            </div>
                          </div>
                          <RunActionsMenu
                            record={record}
                            canCancel={canCancel}
                            onArchive={isAdmin && record.can_archive && ["success", "failed", "cancelled", "partial_failed"].includes(record.status) ? () => void onArchive(record) : undefined}
                            onView={() => router.push(skillRunDetailHref(record.run_id, returnHref))}
                            onCancel={(runId) => void onCancel(runId)}
                          />
                        </div>

                        <div className="mt-3 space-y-2">
                          <div className="flex items-center gap-2 text-xs">
                            <span className="font-medium text-foreground">结果：</span>
                            <RunConclusion record={record} className="flex-row flex-wrap items-center gap-2" />
                          </div>
                          <div className="grid grid-cols-1 gap-2 text-xs text-muted-foreground">
                            <div>
                              <span className="font-medium text-foreground">对象：</span>
                              {displaySubtitle}
                            </div>
                            <div>
                              <span className="font-medium text-foreground">创建时间：</span>
                              {formatDateTime(record.created_at)}
                              {duration ? ` · 耗时 ${duration}` : ""}
                            </div>
                          </div>
                        </div>

                        <div className="mt-4 flex gap-2">
                          <Button size="sm" className="flex-1" asChild>
                            <Link href={skillRunDetailHref(record.run_id, returnHref)}>查看详情</Link>
                          </Button>
                          {null}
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
                        <TableHead className="w-[120px]">
                          <SortHeaderButton
                            label="状态"
                            active={sortKey === "status"}
                            direction={sortDirection}
                            onClick={() => toggleSort("status")}
                          />
                        </TableHead>
                        <TableHead className="w-[160px]">结果</TableHead>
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
                        const displayTitle = getSkillRunDisplayTitle(record);
                        const displaySubtitle = getSkillRunDisplaySubtitle(record);
                        const duration = executionDuration(record.duration_ms);
                        const canCancel =
                          canExecuteOwnedRun(authUser, record.operator) &&
                          isCancellableSkillRunStatus(record.status);
                        const isTableBatchPilot = isTableBatchPilotSchema(record.result_schema_version);

                        return (
                          <TableRow key={record.run_id} className="group">
                            <TableCell className="align-top">
                              <div className="space-y-1.5">
                                <Link
                                  href={skillRunDetailHref(record.run_id, returnHref)}
                                  className="line-clamp-2 text-caption font-medium text-foreground transition-colors hover:text-primary"
                                >
                                  {displayTitle}
                                </Link>
                                {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
                              </div>
                            </TableCell>
                            <TableCell className="align-top text-caption-light text-muted-foreground">
                              {displaySubtitle}
                            </TableCell>
                            <TableCell className="align-top">
                              <Badge variant={displayedStatus(record).badge}>
                                {displayedStatus(record).label}
                              </Badge>
                            </TableCell>
                            <TableCell className="align-top">
                              <RunConclusion record={record} />
                            </TableCell>
                            <TableCell className="align-top">
                              <div className="space-y-1">
                                <div className="tabular-nums text-caption-light text-foreground">
                                  {formatDateTime(record.created_at)}
                                </div>
                                {duration ? (
                                  <div className="text-badge text-muted-foreground">
                                    耗时 {duration}
                                  </div>
                                ) : null}
                              </div>
                            </TableCell>
                            <TableCell className="align-top">
                              <div className="flex items-center justify-end gap-2">
                                <Button variant="ghost" size="sm" asChild className="hidden sm:inline-flex">
                                  <Link href={skillRunDetailHref(record.run_id, returnHref)}>查看</Link>
                                </Button>
                                <RunActionsMenu
                                  record={record}
                                  canCancel={canCancel}
                            onArchive={isAdmin && record.can_archive && ["success", "failed", "cancelled", "partial_failed"].includes(record.status) ? () => void onArchive(record) : undefined}
                                  onView={() => router.push(skillRunDetailHref(record.run_id, returnHref))}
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
                    total={loadedCount?.total ?? 0}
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
