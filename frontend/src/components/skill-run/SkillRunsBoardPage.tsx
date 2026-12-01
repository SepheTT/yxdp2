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
  Loader2,
  MoreHorizontal,
  RefreshCcw,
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
} from "@/lib/api";
import { downloadBlob } from "@/lib/artifact-export";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageHeader } from "@/components/shared/PageHeader";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PilotStatusBanner, isTableBatchPilotSchema } from "@/components/PilotStatusBanner";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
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
  isCancellableSkillRunStatus,
  SKILL_RUN_STATUS_META,
} from "./skillRunStatus";
import { getRunResultStatusKey, getRunResultSummary, isRunResultStatusKey, runResultStatusOptions, runStatusLabel, type RunResultStatusFilter, type RunResultStatusKey, type RunStatusLabels } from "@/lib/run-result-status";
import { executionDuration } from "@/lib/execution-duration";

const ALL_VALUE = "__all__";
const BATCH_CONCLUSION = "category:batch";
const CONCLUSION_ORDER: RunResultStatusKey[] = ["running", "issue", "unfinished", "manual", "clear", "completed"];
const CONCLUSION_STATUS: Record<string, RunResultStatusKey> = {
  'category:issue': 'issue', 'category:manual': 'manual', 'category:clear': 'clear', 'category:incomplete': 'unfinished',
};
const COMPLETION_OPTIONS = [['complete','已完成'],['incomplete',runStatusLabel('unfinished')],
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
  const resultStatus = params.get("result_status");
  if (resultStatus === "attention" || isRunResultStatusKey(resultStatus)) result.result_status = resultStatus;
  if (params.get("only_mine") === "true") result.only_mine = true;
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
  for (const key of ["keyword", "skill_id", "status", "result_status", "only_mine", "completion", "limit_code", "conclusion", "edited", "archived", "date_from", "date_to", "page", "page_size"] as const) {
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

function listDuration(ms?: number | null): string | undefined {
  if (ms == null || !Number.isFinite(ms) || ms < 0) return undefined;
  if (ms < 1000) return "不到 1 秒";
  return ms < 60_000 ? `${Math.round(ms / 1000)} 秒` : executionDuration(ms);
}

function getAdvancedFilterCount(query: ReviewQuery): number {
  return [query.completion, query.limit_code, query.archived, query.status, query.only_mine,
    query.edited, query.keyword, query.conclusion === BATCH_CONCLUSION].filter(Boolean).length;
}

function conclusionRank(record: ReviewListItem): number {
  const status = getRunResultStatusKey(record);
  const rank = status ? CONCLUSION_ORDER.indexOf(status) : -1;
  return rank === -1 ? CONCLUSION_ORDER.length : rank;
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
      const leftRank = conclusionRank(left);
      const rightRank = conclusionRank(right);
      if (leftRank === CONCLUSION_ORDER.length || rightRank === CONCLUSION_ORDER.length) {
        return leftRank - rightRank;
      }
      return factor * (leftRank - rightRank);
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

function RunActionsMenu({
  record,
  canCancel,
  onArchive,
  onCancel,
}: {
  record: ReviewListItem;
  canCancel: boolean;
  onArchive?: () => void;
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
  const [resultStatusInput, setResultStatusInput] = useState<string>(query.result_status || ALL_VALUE);
  const [onlyMineInput, setOnlyMineInput] = useState(query.only_mine === true);
  const [completionInput, setCompletionInput] = useState<string>(query.completion || ALL_VALUE);
  const [archiveInput, setArchiveInput] = useState(query.archived === true);
  const [limitInput, setLimitInput] = useState<string>(query.limit_code || ALL_VALUE);
  const [skillInput, setSkillInput] = useState<string>(query.skill_id || ALL_VALUE);
  const [conclusionInput, setConclusionInput] = useState<string>(query.conclusion || ALL_VALUE);
  const [editedInput, setEditedInput] = useState(query.edited ?? false);
  const [skillOptions, setSkillOptions] = useState<NonNullable<ReviewListResponse["skills"]>>([]);
  const [conclusionOptions, setConclusionOptions] = useState<string[]>([]);
  const [statusLabels, setStatusLabels] = useState<RunStatusLabels>();
  const [exporting, setExporting] = useState(false);
  const [dateFromInput, setDateFromInput] = useState(query.date_from ?? "");
  const [dateToInput, setDateToInput] = useState(query.date_to ?? "");
  const [sortKey, setSortKey] = useState<SortKey | null>(null);
  const [sortDirection, setSortDirection] = useState<SortDirection>("desc");
  const [loadedCount, setLoadedCount] = useState<{ query: ReviewQuery; total: number } | null>(null);
  const [moreFilters, setMoreFilters] = useState(() => getAdvancedFilterCount(query) > 0);

  useEffect(() => {
    setKeywordInput(query.keyword ?? "");
    setStatusInput(query.status || ALL_VALUE);
    setResultStatusInput(query.result_status || ALL_VALUE);
    setOnlyMineInput(query.only_mine === true);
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
      setStatusLabels(result.result_status_labels);
    } catch {
      if (loadController.current !== controller || (controller.signal.aborted && !timedOut)) return;
      const message = timedOut ? "筛选请求超时，请重试。" :
        "暂时无法读取运行记录，请重试。";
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
      result_status: resultStatusInput === ALL_VALUE ? undefined : resultStatusInput as RunResultStatusFilter,
      only_mine: onlyMineInput || undefined,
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
    setResultStatusInput(ALL_VALUE);
    setOnlyMineInput(false);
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
      result_status: undefined,
      only_mine: undefined,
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
      } else if (failure?.error_code === "export_runs_not_readable") {
        toast.error("这些运行引用的技能已不可用，结果暂不能导出；请重新运行后再导出");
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

  const advancedCount = getAdvancedFilterCount(query);
  const hasFilters = Boolean(advancedCount || query.result_status || query.skill_id || query.conclusion || query.date_from || query.date_to);
  const regularConclusion = conclusionInput === BATCH_CONCLUSION ? ALL_VALUE : conclusionInput;
  const conclusionChoices = [...new Set([...conclusionOptions, regularConclusion])]
    .filter(value => value !== BATCH_CONCLUSION && value !== ALL_VALUE);
  const visibleItems = sortItems(items, sortKey, sortDirection);

  return (
    <>
      <Header />
      <Main>
        <div className="mx-auto flex max-w-[1400px] flex-col gap-5">
          <div className="flex items-start justify-between gap-4">
            <PageHeader title="运行记录" description="查看每次运行的结论。可按能力和日期导出结果。" />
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
          </div>
          {authUser?.role === "viewer" ? <p className="text-sm text-muted-foreground">当前账号可查看和下载运行结果。</p> : null}
          <section className="overflow-hidden rounded-lg border border-faint bg-card">
            <ListToolbar
              actions={
                <>
                  <Button variant="ghost" size="sm" onClick={resetFilters}>
                    <Undo2 className="size-4" />
                    清空筛选
                  </Button>
                  <Button variant="outline" size="sm" aria-expanded={moreFilters} aria-controls="run-more-filters" onClick={() => setMoreFilters(open => !open)}>
                    更多筛选{advancedCount ? ` · ${advancedCount}` : ""}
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
                    导出能力结果
                  </Button>
                </>
              }
            >
              <ToolbarField label="能力">
                <Select
                  value={skillInput}
                  onValueChange={(value) => {
                    if (value !== skillInput) setConclusionInput(ALL_VALUE);
                    setSkillInput(value);
                  }}
                >
                  <SelectTrigger className="w-[190px]" aria-label="能力">
                    <SelectValue placeholder="全部能力" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部能力</SelectItem>
                    {skillOptions.map((skill) => {
                      const name = skill.skill_name?.trim();
                      const displayName = name && name !== skill.skill_id && !/^[a-z0-9]+(?:[_-][a-z0-9]+){2,}$/i.test(name)
                        ? name : "未命名能力";
                      return <SelectItem key={skill.skill_id} value={skill.skill_id}>{displayName}</SelectItem>;
                    })}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="结果状态">
                <Select value={resultStatusInput} onValueChange={setResultStatusInput}>
                  <SelectTrigger className="w-[135px]" aria-label="结果状态"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部结果状态</SelectItem>
                    <SelectItem value="attention">待处理</SelectItem>
                    {runResultStatusOptions(statusLabels).map(({ value, label }) => <SelectItem key={value} value={value}>{label}</SelectItem>)}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="结论">
                <Select value={regularConclusion} onValueChange={setConclusionInput}>
                  <SelectTrigger className="w-[145px]" aria-label="结论">
                    <SelectValue placeholder="全部结论" />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value={ALL_VALUE}>全部结论</SelectItem>
                    {conclusionChoices.map((conclusion) => (
                      <SelectItem key={conclusion} value={conclusion}>
                        {CONCLUSION_STATUS[conclusion] ? runStatusLabel(CONCLUSION_STATUS[conclusion], statusLabels)
                          : conclusion === "category:other" ? "其他结论" : "当前结论筛选"}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </ToolbarField>

              <ToolbarField label="日期">
                <div className="flex items-center gap-2">
                  <Input
                    type="date"
                    aria-label="开始日期"
                    className="w-[130px]"
                    value={dateFromInput}
                    onChange={(event) => setDateFromInput(event.target.value)}
                  />
                  <span className="text-xs text-muted-foreground">至</span>
                  <Input
                    type="date"
                    aria-label="结束日期"
                    className="w-[130px]"
                    value={dateToInput}
                    onChange={(event) => setDateToInput(event.target.value)}
                  />
                </div>
              </ToolbarField>
            </ListToolbar>
            <div id="run-more-filters" hidden={!moreFilters}>
              {moreFilters && <ListToolbar>
                <ToolbarField label="执行状态">
                  <Select value={statusInput} onValueChange={setStatusInput}>
                    <SelectTrigger className="w-[160px]" aria-label="执行状态">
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
                    <SelectTrigger className="w-[180px]" aria-label="完成情况"><SelectValue /></SelectTrigger>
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
                <div className="flex items-end">
                  <label className="flex h-9 cursor-pointer items-center gap-2 text-sm text-foreground">
                    <Checkbox
                      checked={editedInput}
                      onCheckedChange={(checked) => setEditedInput(checked === true)}
                    />
                    只看改过的
                  </label>
                </div>

                <label className="flex h-9 items-center gap-2 self-end text-sm">
                  <Checkbox checked={onlyMineInput} onCheckedChange={checked => setOnlyMineInput(checked === true)} />
                  只看我发起的
                </label>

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

                <label className="flex h-9 items-center gap-2 self-end text-sm">
                  <Checkbox
                    checked={conclusionInput === BATCH_CONCLUSION}
                    onCheckedChange={checked => setConclusionInput(checked ? BATCH_CONCLUSION : ALL_VALUE)}
                  />
                  只看批量
                </label>
              </ListToolbar>}
            </div>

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
                  title={hasFilters ? "没有匹配的运行记录" : "还没有运行记录"}
                  description={
                    hasFilters
                      ? "换一个筛选条件，或清空条件后查看全部记录。"
                      : "运行一次能力后，结果会出现在这里。"
                  }
                />
              </div>
            ) : (
              <>
                {loading && <p role="status" className="px-5 py-2 text-caption-light text-muted-foreground">正在刷新</p>}
                <div className="overflow-x-auto">
                  <Table className="min-w-[960px]">
                    <TableHeader>
                      <TableRow className="hover:bg-transparent">
                        <TableHead className="w-[280px]">
                          <SortHeaderButton
                            label="能力"
                            active={sortKey === "case_name"}
                            direction={sortDirection}
                            onClick={() => toggleSort("case_name")}
                          />
                        </TableHead>
                        <TableHead className="w-[170px]">材料</TableHead>
                        <TableHead className="w-[120px]">
                          <SortHeaderButton
                            label="结论"
                            active={sortKey === "status"}
                            direction={sortDirection}
                            onClick={() => toggleSort("status")}
                          />
                        </TableHead>
                        <TableHead className="w-[160px]">问题摘要</TableHead>
                        <TableHead className="w-[220px]">
                          <SortHeaderButton
                            label="运行时间"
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
                        const duration = listDuration(record.duration_ms);
                        const detailHref = skillRunDetailHref(record.run_id, returnHref);
                        const summary = getRunResultSummary(record);
                        const canCancel =
                          canExecuteOwnedRun(authUser, record.operator) &&
                          isCancellableSkillRunStatus(record.status);
                        const isTableBatchPilot = isTableBatchPilotSchema(record.result_schema_version);

                        return (
                          <TableRow key={record.run_id} className="group">
                            <TableCell className="align-top">
                              <div className="space-y-1.5">
                                <Link
                                  href={detailHref}
                                  className="line-clamp-2 text-caption font-medium text-foreground transition-colors hover:text-primary"
                                >
                                  {displayTitle}
                                </Link>
                                {isTableBatchPilot ? <PilotStatusBanner compact /> : null}
                              </div>
                            </TableCell>
                            <TableCell className="align-top text-caption-light text-muted-foreground">
                              {record.display_subtitle === "文本输入" || !record.display_subtitle && record.runner_scope !== "case" ? "—" : displaySubtitle}
                            </TableCell>
                            <TableCell className="align-top">
                              <RunResultStatusBadge run={record} />
                            </TableCell>
                            <TableCell className="align-top text-caption-light">
                              {summary && <Link href={detailHref} className="text-primary hover:underline">{summary}</Link>}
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
                                <Button variant="ghost" size="sm" asChild>
                                  <Link href={detailHref}>查看</Link>
                                </Button>
                                <RunActionsMenu
                                  record={record}
                                  canCancel={canCancel}
                                  onArchive={isAdmin && record.can_archive && ["success", "failed", "cancelled", "partial_failed"].includes(record.status) ? () => void onArchive(record) : undefined}
                                  onCancel={(runId) => void onCancel(runId)}
                                />
                                {record.edited && <span className="text-xs text-warning-fg">已修改</span>}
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
          </section>
        </div>
      </Main>
    </>
  );
}

export default SkillRunsBoardPage;
