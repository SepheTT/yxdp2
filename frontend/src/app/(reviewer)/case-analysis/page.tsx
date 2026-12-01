"use client";

/**
 * 病案分析工作台（/case-analysis?group=xxx），独立于「病历管理」页面。
 * 左侧筛选并勾选病案，右侧展示传入智能体组的成员；点击智能体即对已选病案
 * 提交一个单项智能体任务，并在下方内嵌显示进度与逐条结果。
 * 组内成员顺序沿用「设置智能体组」里的顺序；任务真源仍是批量任务表。
 */
import { Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import {
  Bot, CheckCircle2, ChevronRight, FileText, Loader2, Play, RotateCcw, Search, Users,
} from "lucide-react";
import { toast } from "sonner";

import { Main } from "@/components/layout/main";
import { hasUsableMedcaseVersion, medcaseCode, visitTypeLabel } from "@/components/medcases/medcase-format";
import { loadEnabledGroups } from "@/components/medcases/my-skills";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import {
  createBatchJob,
  getAgentGroup,
  getBatchJob,
  isActiveBatchJob,
  listBatchJobItems,
  listMedcases,
  type AgentGroup,
  type BatchJob,
  type BatchJobItem,
  type MedcaseRecord,
} from "@/lib/hospital-api";
import { cn } from "@/lib/utils";

const OUTPATIENT = 1;
const INPATIENT = 2;
const ENABLED = 1;
const PAGE_SIZE = 20;
const POLL_MS = 3000;
const STATUS_STYLE: Record<string, string> = {
  待处理: "bg-slate-100 text-slate-700", 运行中: "bg-sky-50 text-sky-700", 已暂停: "bg-amber-50 text-amber-700",
  已停止: "bg-zinc-100 text-zinc-600", 已完成: "bg-emerald-50 text-emerald-700", 部分完成: "bg-orange-50 text-orange-700",
  失败: "bg-red-50 text-red-700", 已跳过: "bg-zinc-100 text-zinc-500", 未运行: "bg-zinc-100 text-zinc-600",
};

const EMPTY_FILTERS = {
  mc_code: "", patient_name: "", visit_type: "", visit_number: "", visit_from: "", visit_to: "",
};
type Filters = typeof EMPTY_FILTERS;
type GroupMember = { agent_id: string; name: string | null; idx: number };
type ActiveRun = { job_id: string; agent_id: string; agent_name: string; group_name: string; case_count: number };

const formatTime = (value: string | null, withTime = true) => {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  const day = `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  return withTime ? `${day} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}` : day;
};
const errorMessage = (error: unknown, fallback: string) => (error instanceof Error && error.message) || fallback;
const newRequestId = () => (globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(16).slice(2)}`);
const memberName = (member: GroupMember) => member.name || "智能体已删除";
const sortedMembers = (group: AgentGroup | null) =>
  [...(group?.members || [])].sort((a, b) => a.idx - b.idx) as GroupMember[];

export default function MedcaseAnalysisPage() {
  // useSearchParams 在静态预渲染时需要 Suspense 边界。
  return (
    <Suspense fallback={null}>
      <AnalysisWorkspace />
    </Suspense>
  );
}

function AnalysisWorkspace() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const groupParam = searchParams.get("group") || "";

  const [groupOptions, setGroupOptions] = useState<AgentGroup[]>([]);
  const [group, setGroup] = useState<AgentGroup | null>(null);
  const [groupError, setGroupError] = useState("");
  const [groupLoading, setGroupLoading] = useState(true);
  const groupTicket = useRef(0);

  const loadGroup = useCallback(async (groupId: string) => {
    const ticket = ++groupTicket.current;
    if (!groupId) { setGroup(null); setGroupLoading(false); return; }
    setGroupLoading(true);
    setGroupError("");
    try {
      const detail = await getAgentGroup(groupId);
      if (ticket === groupTicket.current) setGroup(detail);
    } catch (error) {
      if (ticket === groupTicket.current) {
        setGroup(null);
        setGroupError(errorMessage(error, "智能体组加载失败"));
      }
    } finally {
      if (ticket === groupTicket.current) setGroupLoading(false);
    }
  }, []);

  useEffect(() => {
    let live = true;
    setGroupLoading(true);
    loadEnabledGroups()
      .then((groups) => {
        if (!live) return;
        setGroupOptions(groups);
        const target = groupParam || groups[0]?.id || "";
        if (!target) { setGroup(null); setGroupError(""); setGroupLoading(false); return; }
        void loadGroup(target);
      })
      .catch((error) => {
        if (!live) return;
        setGroupOptions([]);
        setGroupError(errorMessage(error, "智能体组加载失败"));
        setGroupLoading(false);
      });
    return () => { live = false; };
  }, [groupParam, loadGroup]);

  const switchGroup = (groupId: string) => {
    router.replace(`/case-analysis?group=${encodeURIComponent(groupId)}`);
    void loadGroup(groupId);
  };

  // ── 病案筛选与勾选 ────────────────────────────────────────────────
  const [draftFilters, setDraftFilters] = useState<Filters>(EMPTY_FILTERS);
  const [appliedFilters, setAppliedFilters] = useState<Filters>(EMPTY_FILTERS);
  const [page, setPage] = useState(1);
  const [rows, setRows] = useState<MedcaseRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState("");
  const [selected, setSelected] = useState<Map<string, MedcaseRecord>>(new Map());
  const selectedUnread = [...selected.values()].filter((row) => !hasUsableMedcaseVersion(row)).length;
  const listTicket = useRef(0);

  const loadCases = useCallback(async () => {
    const ticket = ++listTicket.current;
    setListLoading(true);
    setListError("");
    try {
      const res = await listMedcases({
        ...appliedFilters, page, page_size: PAGE_SIZE, order_by: "created_at", order_dir: "desc",
      });
      if (ticket !== listTicket.current) return;
      setRows(res.items || []);
      setSelected((previous) => {
        const next = new Map(previous);
        (res.items || []).forEach((row) => { if (next.has(row.id)) next.set(row.id, row); });
        return next;
      });
      setTotal(Number(res.total || 0));
    } catch (error) {
      if (ticket !== listTicket.current) return;
      setRows([]);
      setTotal(0);
      setListError(errorMessage(error, "病案加载失败"));
    } finally {
      if (ticket === listTicket.current) setListLoading(false);
    }
  }, [appliedFilters, page]);

  useEffect(() => {
    void loadCases();
    return () => { listTicket.current += 1; };
  }, [loadCases]);

  const applySearch = () => {
    setPage(1);
    setAppliedFilters({ ...draftFilters });
  };
  const resetSearch = () => {
    setDraftFilters(EMPTY_FILTERS);
    setAppliedFilters(EMPTY_FILTERS);
    setPage(1);
  };
  const setDraft = (key: keyof Filters, value: string) => setDraftFilters((prev) => ({ ...prev, [key]: value }));

  const allVisibleSelected = rows.length > 0 && rows.every((row) => selected.has(row.id));
  const toggleSelectAll = (checked: boolean) => setSelected((prev) => {
    const next = new Map(prev);
    rows.forEach((row) => (checked ? next.set(row.id, row) : next.delete(row.id)));
    return next;
  });
  const toggleSelect = (row: MedcaseRecord, checked: boolean) => setSelected((prev) => {
    const next = new Map(prev);
    if (checked) next.set(row.id, row); else next.delete(row.id);
    return next;
  });

  // ── 分析执行与结果 ────────────────────────────────────────────────
  const [submittingId, setSubmittingId] = useState("");
  const [run, setRun] = useState<ActiveRun | null>(null);
  const [job, setJob] = useState<BatchJob | null>(null);
  const [items, setItems] = useState<BatchJobItem[]>([]);
  const [itemsTotal, setItemsTotal] = useState(0);
  const [runError, setRunError] = useState("");

  const jobId = run?.job_id || "";
  useEffect(() => {
    if (!jobId) { setJob(null); setItems([]); setItemsTotal(0); setRunError(""); return; }
    let live = true;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = async () => {
      try {
        const [nextJob, nextItems] = await Promise.all([getBatchJob(jobId), listBatchJobItems(jobId, 1)]);
        if (!live) return;
        setJob(nextJob);
        setItems(nextItems.items || []);
        setItemsTotal(Number(nextItems.total || 0));
        setRunError("");
        if (isActiveBatchJob(nextJob.status)) timer = setTimeout(() => void load(), POLL_MS);
      } catch (error) {
        if (!live) return;
        setRunError(errorMessage(error, "分析状态加载失败"));
        timer = setTimeout(() => void load(), POLL_MS * 2);
      }
    };
    void load();
    return () => { live = false; if (timer) clearTimeout(timer); };
  }, [jobId]);

  const startAnalysis = async (member: GroupMember) => {
    if (!group) return;
    if (group.status !== ENABLED) {
      toast.warning("该智能体组已禁用，无法提交分析");
      return;
    }
    if (!member.name) {
      toast.warning("该智能体已删除，请先更新智能体组");
      return;
    }
    const records = [...selected.values()];
    if (!records.length) {
      toast.warning("请先在左侧勾选病案");
      return;
    }
    if (records.some((row) => !hasUsableMedcaseVersion(row))) {
      toast.warning("所选病案尚未全部完成读入，请先到病历管理读入后再分析");
      return;
    }
    if (submittingId) return;
    setSubmittingId(member.agent_id);
    try {
      const created = await createBatchJob({
        job_name: `${group.name} · ${memberName(member)} · ${records.length} 个病案分析`,
        medcase_ids: records.map((row) => row.id),
        agent_id: member.agent_id,
        concurrency: Math.min(3, records.length),
        scheduled_at: null,
        request_id: newRequestId(),
      });
      setRun({
        job_id: created.id,
        agent_id: member.agent_id,
        agent_name: memberName(member),
        group_name: group.name,
        case_count: records.length,
      });
      toast.success("分析任务已提交");
    } catch (error) {
      toast.error(errorMessage(error, "分析任务提交失败"));
    } finally {
      setSubmittingId("");
    }
  };

  const members = sortedMembers(group);
  const groupDisabled = !!group && group.status !== ENABLED;
  const canPickGroup = groupOptions.length > 0 || !!group;
  const currentOption = group && !groupOptions.some((option) => option.id === group.id)
    ? [...groupOptions, group] : groupOptions;

  return (
    <>
      <Main className="flex min-h-0 max-w-none grow flex-col">
        <div className="grid flex-1 gap-3 overflow-visible lg:min-h-0 lg:grid-cols-[minmax(340px,420px)_minmax(0,1fr)] lg:overflow-hidden">
          {/* 左：病案筛选 */}
          <section className="flex min-h-0 flex-col overflow-hidden rounded-md border bg-card">
            <form
              className="shrink-0 space-y-3 border-b px-4 py-3"
              onSubmit={(event) => { event.preventDefault(); applySearch(); }}
            >
              <h2 className="text-sm font-semibold">病案筛选</h2>
              <FilterField label="病案编码">
                <Input value={draftFilters.mc_code} onChange={(event) => setDraft("mc_code", event.target.value)}
                  placeholder="病案编码" className="h-8 text-xs" />
              </FilterField>
              <FilterField label="患者姓名">
                <Input value={draftFilters.patient_name} onChange={(event) => setDraft("patient_name", event.target.value)}
                  placeholder="患者姓名" className="h-8 text-xs" />
              </FilterField>
              <FilterField label="就诊号">
                <Input value={draftFilters.visit_number} onChange={(event) => setDraft("visit_number", event.target.value)}
                  placeholder="门诊号或住院号" className="h-8 text-xs" />
              </FilterField>
              <FilterField label="就诊类型">
                <Select value={draftFilters.visit_type || "all"}
                  onValueChange={(value) => setDraft("visit_type", value === "all" ? "" : value)}>
                  <SelectTrigger className="h-8 text-xs"><SelectValue placeholder="全部" /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部</SelectItem>
                    <SelectItem value={String(OUTPATIENT)}>门诊</SelectItem>
                    <SelectItem value={String(INPATIENT)}>住院</SelectItem>
                  </SelectContent>
                </Select>
              </FilterField>
              <FilterField label="就诊日期">
                <div className="flex items-center gap-1">
                  <Input type="date" aria-label="就诊日期起" value={draftFilters.visit_from}
                    onChange={(event) => setDraft("visit_from", event.target.value)} className="h-8 text-xs" />
                  <span className="text-xs text-muted-foreground">至</span>
                  <Input type="date" aria-label="就诊日期止" value={draftFilters.visit_to}
                    onChange={(event) => setDraft("visit_to", event.target.value)} className="h-8 text-xs" />
                </div>
              </FilterField>
              <div className="flex items-center gap-2">
                <Button type="submit" size="sm" className="h-8">
                  <Search className="h-3.5 w-3.5" />
                  查询
                </Button>
                <Button type="button" size="sm" variant="outline" className="h-8" onClick={resetSearch}>
                  <RotateCcw className="h-3.5 w-3.5" />
                  重置
                </Button>
              </div>
            </form>

            <div className="flex shrink-0 items-center gap-2 border-b px-4 py-2">
              <Checkbox aria-label="全选当前页病案" checked={allVisibleSelected}
                onCheckedChange={(checked) => toggleSelectAll(checked === true)} />
              <span className="text-xs text-muted-foreground">全选本页</span>
              <span className="ml-auto text-xs">
                已选 <strong className="tabular-nums text-foreground">{selected.size}</strong> 份
                {selected.size > 0 && (
                  <button type="button" className="ml-2 text-primary" onClick={() => setSelected(new Map())}>清空</button>
                )}
              </span>
            </div>

            {selectedUnread > 0 ? <p role="status" className="border-b px-4 py-2 text-xs text-muted-foreground">所选 {selectedUnread} 份病案尚未完成读入，请先到 <Link href="/med-cases" className="text-primary underline">病历管理</Link> 读入后再分析。</p> : null}
            <div className="min-h-[18rem] flex-1 overflow-y-auto lg:min-h-0" aria-busy={listLoading}>
              {listError ? (
                <div role="alert" className="flex h-32 flex-col items-center justify-center gap-2 px-4 text-center text-sm text-destructive">
                  {listError}
                  <Button size="sm" variant="outline" className="h-7" onClick={() => void loadCases()}>重试</Button>
                </div>
              ) : listLoading && !rows.length ? (
                <div className="flex h-32 items-center justify-center">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : !rows.length ? (
                <div className="flex h-32 flex-col items-center justify-center gap-1 px-4 text-center text-sm text-muted-foreground">
                  <FileText className="h-5 w-5" />
                  没有符合条件的病案
                </div>
              ) : (
                <ul className="divide-y">
                  {rows.map((row) => (
                    <li key={row.id}>
                      <label className={cn("flex cursor-pointer items-start gap-2.5 px-4 py-2.5 hover:bg-muted/40",
                        selected.has(row.id) && "bg-primary/5")}>
                        <Checkbox aria-label={`选择病案 ${medcaseCode(row) || row.id}`} checked={selected.has(row.id)}
                          onCheckedChange={(checked) => toggleSelect(row, checked === true)} className="mt-0.5" />
                        <span className="min-w-0 flex-1 space-y-0.5">
                          <span className="flex items-center gap-2">
                            <strong className="truncate text-sm font-medium">{row.patient_name || "未记录姓名"}</strong>
                            <Badge variant="secondary" className={cn("shrink-0 font-normal",
                              row.visit_type === INPATIENT ? "bg-sky-50 text-sky-700" : "bg-emerald-50 text-emerald-700")}>
                              {visitTypeLabel(row.visit_type)}
                            </Badge>
                          </span>
                          <span className="flex flex-wrap items-center gap-x-2 break-all font-mono text-[11px] text-muted-foreground">
                            <span>{medcaseCode(row) || "无病案编码"}</span>
                            <span>就诊号 {row.visit_number || "-"}</span>
                            <span>{formatTime(row.visit_date, false)}</span>
                          </span>
                          <span className="block text-[11px] text-muted-foreground">{hasUsableMedcaseVersion(row) ? "已读入" : "尚未完成读入"}</span>
                        </span>
                      </label>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            <div className="shrink-0 border-t px-3">
              <DataTablePagination
                page={page}
                pageSize={PAGE_SIZE}
                total={total}
                onPageChange={setPage}
              />
            </div>
          </section>

          {/* 右：智能体 + 分析结果 */}
          <section className="flex min-h-0 flex-col gap-3">
            <div className="shrink-0 rounded-md border bg-card">
              <div className="flex flex-wrap items-center gap-3 border-b px-4 py-3">
                <Users className="h-4 w-4 shrink-0 text-muted-foreground" />
                <div className="min-w-0 flex-1">
                  <h2 className="truncate text-sm font-semibold">{group?.name || "智能体组"}</h2>
                  <p className="truncate text-xs text-muted-foreground">
                    {group?.description || (group ? `组内 ${members.length} 个智能体，按顺序执行` : "等待选择智能体组")}
                  </p>
                </div>
                {groupDisabled && <Badge variant="secondary" className="font-normal bg-muted text-muted-foreground">已禁用</Badge>}
                {canPickGroup && (
                  <Select value={group?.id || ""} onValueChange={switchGroup}>
                    <SelectTrigger className="h-8 w-48 text-xs" aria-label="切换智能体组">
                      <SelectValue placeholder="选择智能体组" />
                    </SelectTrigger>
                    <SelectContent>
                      {currentOption.map((option) => (
                        <SelectItem key={option.id} value={option.id}>{option.name}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>

              {groupLoading ? (
                <div className="flex h-24 items-center justify-center">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : groupError ? (
                <div role="alert" className="flex flex-col items-center gap-2 px-4 py-6 text-center text-sm text-destructive">
                  {groupError}
                  <div className="flex gap-2">
                    {groupParam && (
                      <Button size="sm" variant="outline" className="h-7" onClick={() => void loadGroup(groupParam)}>重试</Button>
                    )}
                    <Button size="sm" variant="outline" className="h-7" asChild>
                      <Link href="/med-cases/agent-groups">去设置智能体组</Link>
                    </Button>
                  </div>
                </div>
              ) : !group ? (
                <div className="px-4 py-6 text-center text-sm text-muted-foreground">
                  暂无可用智能体组，请先
                  <Link href="/med-cases/agent-groups" className="mx-1 text-primary">设置智能体组</Link>
                  。
                </div>
              ) : !members.length ? (
                <div className="px-4 py-6 text-center text-sm text-muted-foreground">
                  该组还没有智能体，请先在
                  <Link href="/med-cases/agent-groups" className="mx-1 text-primary">设置智能体组</Link>
                  中添加。
                </div>
              ) : (
                <div className="grid max-h-56 grid-cols-1 gap-2 overflow-y-auto p-3 sm:grid-cols-2 2xl:grid-cols-3">
                  {members.map((member, index) => {
                    const busy = submittingId === member.agent_id;
                    const active = run?.agent_id === member.agent_id && !submittingId;
                    return (
                      <button
                        key={`${member.agent_id}-${index}`}
                        type="button"
                        disabled={groupDisabled || !member.name || !!submittingId || selectedUnread > 0}
                        aria-label={`使用 ${memberName(member)} 分析已选病案`}
                        onClick={() => void startAnalysis(member)}
                        className={cn("group flex min-w-0 items-start gap-2.5 rounded-md border p-3 text-left transition-colors",
                          "hover:border-primary hover:bg-primary/5 disabled:cursor-not-allowed disabled:opacity-60",
                          active && "border-primary bg-primary/5")}
                      >
                        <span className="mt-0.5 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-muted text-[11px] font-medium tabular-nums text-muted-foreground">
                          {index + 1}
                        </span>
                        <span className="min-w-0 flex-1 space-y-1">
                          <span className="line-clamp-2 break-all text-sm font-medium">{memberName(member)}</span>
                          <span className="flex items-center gap-1 text-xs text-muted-foreground">
                            {busy ? <Loader2 className="h-3 w-3 animate-spin" /> : <Play className="h-3 w-3" />}
                            {busy ? "提交中…" : "点击分析"}
                          </span>
                        </span>
                      </button>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="flex min-h-[22rem] flex-1 flex-col overflow-hidden rounded-md border bg-card lg:min-h-0">
              <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
                <Bot className="h-4 w-4 text-muted-foreground" />
                <h2 className="text-sm font-semibold">分析结果</h2>
                <span className="text-xs text-muted-foreground">
                  {run ? `${run.agent_name} · ${run.case_count} 份病案` : "勾选病案后点击智能体开始分析"}
                </span>
                {run && (
                  <Button size="sm" variant="outline" className="ml-auto h-7" asChild>
                    <Link href={`/med-cases/jobs?job_id=${encodeURIComponent(run.job_id)}`}>
                      任务详情
                      <ChevronRight className="h-3.5 w-3.5" />
                    </Link>
                  </Button>
                )}
              </div>

              <div className="min-h-0 flex-1 overflow-y-auto p-4">
                {!run ? (
                  <div className="flex h-full min-h-40 flex-col items-center justify-center gap-2 text-center text-sm text-muted-foreground">
                    <CheckCircle2 className="h-6 w-6" />
                    <p>在左侧勾选病案，再点击上方任一智能体，分析会在这里显示进度和逐条结果。</p>
                  </div>
                ) : (
                  <div className="space-y-4">
                    <div className="flex flex-wrap items-center gap-3">
                      <StatusBadge status={job?.status || "待处理"} />
                      <span className="text-xs text-muted-foreground">{run.group_name}</span>
                      <span className="text-xs text-muted-foreground">
                        创建 {formatTime(job?.created_at || null)}
                      </span>
                      {(job?.status === "运行中" || !job) && <Loader2 className="h-3.5 w-3.5 animate-spin text-primary" />}
                    </div>

                    {runError && <p role="alert" className="text-sm text-destructive">{runError}</p>}

                    {job && (
                      <>
                        <div className="space-y-1">
                          <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                            <div className="h-full bg-primary transition-all" style={{ width: `${job.progress}%` }} />
                          </div>
                          <p className="text-xs text-muted-foreground">
                            进度 {job.progress}% · 成功 {job.success_count} / 失败 {job.failed_count} / 跳过 {job.skipped_count}
                            {job.duration ? ` · 耗时 ${job.duration} 秒` : ""}
                          </p>
                        </div>
                        {job.error_msg && <p className="text-sm text-destructive">{job.error_msg}</p>}
                      </>
                    )}

                    <TableFrame>
                    <Table>
                      <TableHeader>
                        <TableRow className="hover:bg-transparent">
                          {["病案", "状态", "耗时", "结果 / 错误"].map((label) => (
                            <TableHead key={label} className="px-3 py-2 text-xs">{label}</TableHead>
                          ))}
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {!items.length ? (
                          <TableRow>
                            <TableCell colSpan={4} className="h-20 text-center text-sm text-muted-foreground">
                              {job ? "暂无执行明细" : "正在载入执行明细…"}
                            </TableCell>
                          </TableRow>
                        ) : items.map((item) => (
                          <TableRow key={item.id}>
                            <TableCell className="px-3 py-2 text-sm">
                              {item.patient_name || "-"}
                              <div className="font-mono text-[11px] text-muted-foreground">{item.patient_code || item.patient_id}</div>
                            </TableCell>
                            <TableCell className="px-3 py-2"><StatusBadge status={item.status} /></TableCell>
                            <TableCell className="px-3 py-2 text-xs">{item.duration ?? "-"} 秒</TableCell>
                            <TableCell className="max-w-md break-words px-3 py-2 text-xs">
                              {item.result_id && item.status !== "失败" ? (
                                <Link href={`/skill-runs/${encodeURIComponent(item.result_id)}`} target="_blank"
                                  className="text-primary underline">
                                  {item.status === "已完成" ? "查看分析结果" : "查看运行"}
                                </Link>
                              ) : (
                                <span className={item.error_msg ? "text-destructive" : undefined}>{item.error_msg || "-"}</span>
                              )}
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                    </TableFrame>

                    {itemsTotal > items.length && (
                      <p className="text-xs text-muted-foreground">
                        已显示前 {items.length} 条，共 {itemsTotal} 条。全部明细请看
                        <Link href={`/med-cases/jobs?job_id=${encodeURIComponent(run.job_id)}`} className="ml-1 text-primary">任务详情</Link>
                        。
                      </p>
                    )}
                  </div>
                )}
              </div>
            </div>
          </section>
        </div>
      </Main>
    </>
  );
}

function StatusBadge({ status }: { status: string }) {
  return <Badge variant="secondary" className={cn("font-normal", STATUS_STYLE[status])}>{status}</Badge>;
}

function FilterField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <Label className="w-[4.5rem] shrink-0 whitespace-nowrap text-right text-xs text-muted-foreground">{label}</Label>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}
