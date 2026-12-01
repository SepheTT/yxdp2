"use client";

/**
 * 智能体任务监控：本人批量任务的状态统计、筛选、列表与详情（?job_id=）。
 * 页面逻辑照 chocwell-yaozhiyun-platform 的 BatchJobs.tsx；单项结果是一次 skill 运行，
 * 链接到运行记录详情；患者综合报告在本页预览与下载 Markdown。
 */
import { Suspense, useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { ChevronDown, ChevronUp, FileText, Loader2, RefreshCw, RotateCcw, Search } from "lucide-react";
import { toast } from "sonner";

import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { Main } from "@/components/layout/main";
import { beijingISO, formatBeijing } from "@/components/medcases/my-skills";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { TableFrame } from "@/components/ui/table-frame";
import {
  BATCH_JOB_STATUSES,
  batchJobStatistics,
  controlBatchJob,
  getBatchJob,
  getBatchJobPatientReport,
  isActiveBatchJob,
  listBatchJobItems,
  listBatchJobPatients,
  listBatchJobs,
  type BatchJob,
  type BatchJobItem,
  type BatchJobPatient,
} from "@/lib/hospital-api";
import { cn } from "@/lib/utils";

const POLL_MS = 3000;
const PAGE_SIZE_OPTIONS = [10, 20, 50, 100];
const PIN_ACTIONS = "sticky right-0 z-10 w-20 border-l";
const PIN_BODY = "bg-card group-hover:bg-surface-hover";
const STATUS_STYLE: Record<string, string> = {
  待处理: "bg-slate-100 text-slate-700", 运行中: "bg-sky-50 text-sky-700", 已暂停: "bg-amber-50 text-amber-700",
  已停止: "bg-zinc-100 text-zinc-600", 已完成: "bg-emerald-50 text-emerald-700", 部分完成: "bg-orange-50 text-orange-700",
  失败: "bg-red-50 text-red-700", 已跳过: "bg-zinc-100 text-zinc-500", 未运行: "bg-zinc-100 text-zinc-600",
};
const errorMessage = (error: unknown, fallback: string) => (error instanceof Error && error.message) || fallback;

function StatusBadge({ status }: { status: string }) {
  return <Badge variant="secondary" className={cn("font-normal", STATUS_STYLE[status])}>{status}</Badge>;
}

/** Poll while `active`; reload whenever deps change. */
function usePolling<T>(loader: () => Promise<T>, active: (value: T | null) => boolean, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const version = useRef(0);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const load = useCallback(async () => {
    const current = ++version.current;
    try {
      const value = await loader();
      if (current !== version.current) return;
      setData(value);
      setError("");
    } catch (e) {
      if (current === version.current) setError(errorMessage(e, "加载失败"));
    } finally {
      if (current === version.current) setLoading(false);
    }
  }, deps);
  useEffect(() => {
    setLoading(true);
    void load();
    return () => { version.current += 1; };
  }, [load]);
  const polling = active(data);
  useEffect(() => {
    if (!polling) return;
    const timer = setInterval(() => void load(), POLL_MS);
    return () => clearInterval(timer);
  }, [polling, load]);
  return { data, error, loading, reload: load };
}

function JobProgress({ job }: { job: BatchJob }) {
  const summarized = job.summary_done + job.summary_failed + job.summary_skipped;
  return (
    <div className="min-w-40 space-y-1">
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div className="h-full bg-primary transition-all" style={{ width: `${job.progress}%` }} />
      </div>
      <p className="text-xs">
        单项 {job.progress}% · 成功 {job.success_count} / 失败 {job.failed_count} / 跳过 {job.skipped_count}
      </p>
      <p className="text-xs text-muted-foreground">
        汇总 {summarized}/{job.summary_total} · 失败 {job.summary_failed}
        {job.progress === 100 && job.status === "运行中" ? " · 正在汇总" : ""}
      </p>
    </div>
  );
}

function downloadMarkdown(content: string, title: string) {
  const url = URL.createObjectURL(new Blob([content], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${title || "综合报告"}.md`;
  link.click();
  URL.revokeObjectURL(url);
}

function ReportDialog({ jobId, patient, close }: { jobId: string; patient: BatchJobPatient; close: () => void }) {
  const [report, setReport] = useState<{ title: string; content: string } | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    getBatchJobPatientReport(jobId, patient.id).then(setReport).catch((e) => setError(errorMessage(e, "加载报告失败")));
  }, [jobId, patient.id]);
  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent className="flex max-h-[90vh] flex-col sm:max-w-3xl">
        <DialogHeader className="shrink-0 text-left">
          <DialogTitle className="break-words pr-6">{report?.title || "综合报告"}</DialogTitle>
          <DialogDescription>{patient.patient_name || patient.patient_code || patient.patient_id}</DialogDescription>
        </DialogHeader>
        <div className="min-h-0 overflow-auto">
          {error ? <p role="alert" className="py-6 text-center text-sm text-destructive">{error}</p>
            : !report ? <Loader2 className="mx-auto my-10 h-5 w-5 animate-spin text-muted-foreground" />
              : <MarkdownRenderer content={report.content} className="prose prose-sm max-w-none rounded-md border bg-muted/40 p-4" />}
        </div>
        <DialogFooter className="shrink-0">
          <Button variant="outline" disabled={!report?.content} onClick={() => report && downloadMarkdown(report.content, report.title)}>
            <FileText className="h-4 w-4" />
            下载 Markdown
          </Button>
          <Button variant="outline" onClick={close}>关闭</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function JobDetail({ id, close, onChanged }: { id: string; close: () => void; onChanged: () => void }) {
  const [itemPage, setItemPage] = useState(1);
  const [patientPage, setPatientPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [confirmStop, setConfirmStop] = useState(false);
  const [report, setReport] = useState<BatchJobPatient | null>(null);
  const detail = usePolling(() => getBatchJob(id), (job) => !!job && isActiveBatchJob(job.status), [id]);
  const active = !!detail.data && isActiveBatchJob(detail.data.status);
  const items = usePolling(() => listBatchJobItems(id, itemPage), () => active, [id, itemPage, detail.data?.status]);
  const patients = usePolling(() => listBatchJobPatients(id, patientPage), () => active, [id, patientPage, detail.data?.status]);
  const job = detail.data;

  const act = async (action: "pause" | "continue" | "stop") => {
    setBusy(true);
    try {
      await controlBatchJob(id, action);
      setConfirmStop(false);
      await Promise.all([detail.reload(), items.reload(), patients.reload()]);
      onChanged();
    } catch (e) {
      toast.error(errorMessage(e, "操作失败"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => !open && close()}>
      <DialogContent className="flex max-h-[90vh] flex-col gap-0 overflow-hidden p-0 sm:max-w-6xl">
        <DialogHeader className="shrink-0 border-b p-5 pr-12 text-left">
          <DialogTitle className="break-all">{job?.job_name || "任务详情"}</DialogTitle>
          <DialogDescription>查看任务进度、执行明细与患者综合报告。</DialogDescription>
        </DialogHeader>
        <div className="min-h-0 space-y-4 overflow-y-auto p-5">
          {detail.loading && !job && <Loader2 className="mx-auto h-5 w-5 animate-spin text-muted-foreground" />}
          {detail.error && <p role="alert" className="text-sm text-destructive">{detail.error}</p>}
          {job && (
            <>
              <div className="flex flex-wrap items-center gap-3">
                <StatusBadge status={job.status} />
                <span className="min-w-0 break-all text-sm text-muted-foreground">
                  {job.group_name} · 并发 {job.concurrency} · 耗时 {job.duration} 秒
                </span>
                <div className="ml-auto flex gap-2">
                  {job.status === "运行中" && <Button size="sm" disabled={busy} onClick={() => act("pause")}>暂停</Button>}
                  {job.status === "已暂停" && <Button size="sm" disabled={busy} onClick={() => act("continue")}>继续</Button>}
                  {active && <Button size="sm" variant="destructive" disabled={busy} onClick={() => setConfirmStop(true)}>停止</Button>}
                </div>
              </div>
              {confirmStop && (
                <div className="space-y-2 rounded-md border border-destructive p-3 text-sm">
                  <p>停止后不再派发新的明细和汇总；已经提交的智能体运行仍会跑完，结果可在运行记录中查看。</p>
                  <div className="flex gap-2">
                    <Button size="sm" variant="destructive" disabled={busy} onClick={() => act("stop")}>确认停止</Button>
                    <Button size="sm" variant="ghost" onClick={() => setConfirmStop(false)}>取消</Button>
                  </div>
                </div>
              )}
              <div className="rounded-md border bg-muted/20 p-4"><JobProgress job={job} /></div>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                {([["总任务数", job.total_count], ["成功", job.success_count], ["失败", job.failed_count],
                  ["跳过", job.skipped_count]] as const).map(([label, value]) => (
                  <div key={label} className="rounded-md border p-3">
                    <p className="text-xs text-muted-foreground">{label}</p>
                    <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
                  </div>
                ))}
              </div>
              <p className="text-xs text-muted-foreground">
                创建：{formatBeijing(job.created_at)} · 定时：{formatBeijing(job.scheduled_at)} · 开始：
                {formatBeijing(job.started_at)} · 完成：{formatBeijing(job.completed_at)}
              </p>
              {job.error_msg && <p className="text-sm text-destructive">{job.error_msg}</p>}
            </>
          )}

          <h2 className="text-sm font-medium">执行明细</h2>
          {items.error && <p role="alert" className="text-sm text-destructive">{items.error}</p>}
          <TableFrame>
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                {["病案", "智能体", "状态", "耗时", "结果 / 错误"].map((label) => (
                  <TableHead key={label} className="bg-muted/40 px-3 py-2 text-xs">{label}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {!items.data?.items.length ? (
                <TableRow>
                  <TableCell colSpan={5} className="h-20 text-center text-sm text-muted-foreground">
                    {items.loading ? "加载中…" : "暂无执行明细"}
                  </TableCell>
                </TableRow>
              ) : items.data.items.map((item: BatchJobItem) => (
                <TableRow key={item.id}>
                  <TableCell className="px-3 py-2 text-sm">
                    {item.patient_name || "-"}
                    <div className="font-mono text-xs text-muted-foreground">{item.patient_code || item.patient_id}</div>
                  </TableCell>
                  <TableCell className="px-3 py-2 text-sm">{item.agent_name}</TableCell>
                  <TableCell className="px-3 py-2"><StatusBadge status={item.status} /></TableCell>
                  <TableCell className="px-3 py-2 text-xs">{item.duration ?? "-"} 秒</TableCell>
                  <TableCell className="max-w-md break-words px-3 py-2 text-xs">
                    <div className="flex items-center justify-between gap-3">
                      {item.result_id && item.status !== "失败" ? (
                        <Link href={`/skill-runs/${encodeURIComponent(item.result_id)}`} className="text-primary underline" target="_blank">
                          {item.status === "已完成" ? "查看运行结果" : "查看运行"}
                        </Link>
                      ) : (
                        <span className={item.error_msg ? "text-destructive" : undefined}>{item.error_msg || "-"}</span>
                      )}
                      {item.status === "已完成" && item.result_id ? (
                        <Button asChild size="sm" variant="ghost" className="text-primary">
                          <Link href={`/med-cases/reports?id=${encodeURIComponent(item.result_id)}&report_kind=item`} target="_blank" rel="noopener noreferrer">
                            查看报告
                          </Link>
                        </Button>
                      ) : (
                        <Button type="button" size="sm" variant="ghost" className="text-primary" disabled>查看报告</Button>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </TableFrame>
          <DataTablePagination page={itemPage} pageSize={20} total={items.data?.total || 0}
            onPageChange={setItemPage} onPageSizeChange={() => undefined} pageSizeOptions={[20]} />

          <h2 className="text-sm font-medium">患者综合报告</h2>
          {patients.error && <p role="alert" className="text-sm text-destructive">{patients.error}</p>}
          <TableFrame>
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                {["病案", "汇总状态", "报告 / 原因"].map((label) => (
                  <TableHead key={label} className="bg-muted/40 px-3 py-2 text-xs">{label}</TableHead>
                ))}
              </TableRow>
            </TableHeader>
            <TableBody>
              {!patients.data?.items.length ? (
                <TableRow>
                  <TableCell colSpan={3} className="h-20 text-center text-sm text-muted-foreground">
                    {patients.loading ? "加载中…" : "暂无患者汇总"}
                  </TableCell>
                </TableRow>
              ) : patients.data.items.map((patient: BatchJobPatient) => (
                <TableRow key={patient.id}>
                  <TableCell className="px-3 py-2 text-sm">{patient.patient_name || patient.patient_code || patient.patient_id}</TableCell>
                  <TableCell className="px-3 py-2"><StatusBadge status={patient.status} /></TableCell>
                  <TableCell className="px-3 py-2 text-xs">
                    {patient.status === "已完成" ? (
                      <button type="button" className="text-primary underline" onClick={() => setReport(patient)}>查看报告</button>
                    ) : patient.error_msg || "-"}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          </TableFrame>
          <DataTablePagination page={patientPage} pageSize={20} total={patients.data?.total || 0}
            onPageChange={setPatientPage} onPageSizeChange={() => undefined} pageSizeOptions={[20]} />
        </div>
        <DialogFooter className="shrink-0 border-t p-4">
          <Button variant="outline" onClick={close}>关闭</Button>
        </DialogFooter>
      </DialogContent>
      {report && <ReportDialog jobId={id} patient={report} close={() => setReport(null)} />}
    </Dialog>
  );
}

const TIME_FIELDS = [["started", "开始"], ["completed", "完成"], ["created", "创建"], ["scheduled", "定时"]] as const;

function JobsMonitor() {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const jobId = searchParams.get("job_id");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [expanded, setExpanded] = useState(false);
  const [draft, setDraft] = useState<Record<string, string>>({});
  const [filters, setFilters] = useState<Record<string, string>>({});
  const jobs = usePolling(() => listBatchJobs({ ...filters, page, page_size: pageSize }),
    (value) => !!value?.items.some((j) => isActiveBatchJob(j.status)), [filters, page, pageSize]);
  const active = !!jobs.data?.items.some((j) => isActiveBatchJob(j.status));
  const stats = usePolling(() => batchJobStatistics(filters), () => active, [filters]);

  const select = (id: string) => router.replace(id ? `${pathname}?job_id=${encodeURIComponent(id)}` : pathname);
  const apply = () => {
    const next: Record<string, string> = {};
    for (const [key, value] of Object.entries(draft)) {
      if (value) next[key] = /_(from|to)$/.test(key) ? beijingISO(value) || "" : value;
    }
    setFilters(next);
    setPage(1);
  };
  const setField = (key: string, value: string) => setDraft((prev) => ({ ...prev, [key]: value }));
  const timeRange = (key: string, label: string) => (
    <FilterField key={key} label={`${label}时间`}>
      <div className="flex items-center gap-1">
        <Input type="datetime-local" className="h-8 text-xs" aria-label={`${label}时间起`} value={draft[`${key}_from`] || ""}
          onChange={(e) => setField(`${key}_from`, e.target.value)} />
        <span className="text-xs text-muted-foreground">至</span>
        <Input type="datetime-local" className="h-8 text-xs" aria-label={`${label}时间止`} value={draft[`${key}_to`] || ""}
          onChange={(e) => setField(`${key}_to`, e.target.value)} />
      </div>
    </FilterField>
  );
  const refresh = () => { void jobs.reload(); void stats.reload(); };

  return (
    <>
      <Main fixed className="max-w-none gap-4">
        <div className="grid shrink-0 grid-cols-2 gap-3 md:grid-cols-4 xl:grid-cols-7">
          {BATCH_JOB_STATUSES.map((status) => (
            <div key={status} className="rounded-md border bg-card p-4 shadow-sm">
              <StatusBadge status={status} />
              <p className="mt-3 text-2xl font-semibold tabular-nums">{stats.loading ? "—" : (stats.data?.[status] ?? 0)}</p>
            </div>
          ))}
        </div>

        <div className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden rounded-md border bg-card shadow-sm">
          <form className="shrink-0 border-b px-4 py-3" onSubmit={(e) => { e.preventDefault(); apply(); }}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <FilterField label="任务名称">
                <Input className="h-8 text-xs" placeholder="搜索任务名称" value={draft.job_name || ""}
                  onChange={(e) => setField("job_name", e.target.value)} />
              </FilterField>
              <FilterField label="任务状态">
                <Select value={draft.status || "all"} onValueChange={(v) => setField("status", v === "all" ? "" : v)}>
                  <SelectTrigger className="h-8 text-xs" aria-label="任务状态"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部状态</SelectItem>
                    {BATCH_JOB_STATUSES.map((status) => <SelectItem key={status} value={status}>{status}</SelectItem>)}
                  </SelectContent>
                </Select>
              </FilterField>
              <FilterField label="组名称">
                <Input className="h-8 text-xs" placeholder="搜索组名称" value={draft.group_name || ""}
                  onChange={(e) => setField("group_name", e.target.value)} />
              </FilterField>
              <FilterField label="执行方式">
                <Select value={draft.is_scheduled || "all"} onValueChange={(v) => setField("is_scheduled", v === "all" ? "" : v)}>
                  <SelectTrigger className="h-8 text-xs" aria-label="执行方式"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部执行方式</SelectItem>
                    <SelectItem value="true">定时执行</SelectItem>
                    <SelectItem value="false">立即执行</SelectItem>
                  </SelectContent>
                </Select>
              </FilterField>
            </div>
            <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-2">
              {TIME_FIELDS.slice(0, expanded ? 4 : 2).map(([key, label]) => timeRange(key, label))}
            </div>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              <Button type="submit" size="sm" className="h-8"><Search className="h-3.5 w-3.5" />查询</Button>
              <Button type="button" size="sm" variant="outline" className="h-8"
                onClick={() => { setDraft({}); setFilters({}); setPage(1); }}>
                <RotateCcw className="h-3.5 w-3.5" />重置
              </Button>
              <button type="button" className="inline-flex items-center gap-1 text-sm text-primary" onClick={() => setExpanded(!expanded)}>
                {expanded ? "收起" : "展开"}
                {expanded ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </button>
            </div>
          </form>

          <div className="flex shrink-0 flex-wrap items-center gap-2 border-b px-4 py-2.5">
            <Link href="/med-cases" className="text-sm text-primary hover:underline">从病历管理提交任务</Link>
            <Button size="sm" variant="outline" className="ml-auto h-8" onClick={refresh} disabled={jobs.loading}>
              {jobs.loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
              刷新
            </Button>
          </div>
          {(jobs.error || stats.error) && <p role="alert" className="px-4 py-2 text-sm text-destructive">{jobs.error || stats.error}</p>}

          <TableFrame fill contentClassName="min-h-0 min-w-0">
            <Table className="min-w-[84rem] border-separate border-spacing-0">
              <TableHeader className="sticky top-0 z-10 bg-card">
                <TableRow className="hover:bg-transparent">
                  {["任务名称", "状态", "进度", "组名", "开始时间", "完成时间", "创建时间", "执行方式", "定时时间", "并发数",
                    "错误信息", "操作"].map((label) => (
                    <TableHead
                      key={label}
                      className={cn(
                        "whitespace-nowrap bg-card px-3 py-2 text-xs",
                        label === "操作" && cn(PIN_ACTIONS, "z-20"),
                      )}
                    >
                      {label}
                    </TableHead>
                  ))}
                </TableRow>
              </TableHeader>
              <TableBody>
                {!jobs.data?.items.length ? (
                  <TableRow>
                    <TableCell colSpan={12} className="h-40 text-center text-sm text-muted-foreground">
                      {jobs.loading ? <Loader2 className="mx-auto h-5 w-5 animate-spin" /> : "暂无任务"}
                    </TableCell>
                  </TableRow>
                ) : jobs.data.items.map((job) => (
                  <TableRow key={job.id} className="group">
                    <TableCell className="max-w-[240px] truncate px-3 py-2 text-sm font-medium" title={job.job_name}>{job.job_name}</TableCell>
                    <TableCell className="px-3 py-2"><StatusBadge status={job.status} /></TableCell>
                    <TableCell className="px-3 py-2"><JobProgress job={job} /></TableCell>
                    <TableCell className="max-w-[200px] truncate px-3 py-2 text-xs" title={job.group_name}>{job.group_name}</TableCell>
                    <TableCell className="whitespace-nowrap px-3 py-2 text-xs">{formatBeijing(job.started_at)}</TableCell>
                    <TableCell className="whitespace-nowrap px-3 py-2 text-xs">{formatBeijing(job.completed_at)}</TableCell>
                    <TableCell className="whitespace-nowrap px-3 py-2 text-xs">{formatBeijing(job.created_at)}</TableCell>
                    <TableCell className="whitespace-nowrap px-3 py-2 text-xs">{job.is_scheduled ? "定时执行" : "立即执行"}</TableCell>
                    <TableCell className="whitespace-nowrap px-3 py-2 text-xs">{formatBeijing(job.scheduled_at)}</TableCell>
                    <TableCell className="px-3 py-2 text-xs">{job.concurrency}</TableCell>
                    <TableCell className="max-w-[200px] truncate px-3 py-2 text-xs text-destructive" title={job.error_msg || ""}>
                      {job.error_msg || "-"}
                    </TableCell>
                    <TableCell className={cn("px-3 py-2", PIN_ACTIONS, PIN_BODY)}>
                      <Button size="sm" variant="ghost" className="h-7 px-2 text-primary" onClick={() => select(job.id)}>详情</Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableFrame>
          <div className="shrink-0 border-t px-4">
            <DataTablePagination page={page} pageSize={pageSize} total={jobs.data?.total || 0} onPageChange={setPage}
              onPageSizeChange={(size) => { setPageSize(size); setPage(1); }} pageSizeOptions={PAGE_SIZE_OPTIONS} />
          </div>
        </div>
      </Main>
      {jobId && <JobDetail key={jobId} id={jobId} close={() => select("")} onChanged={refresh} />}
    </>
  );
}

function FilterField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <Label className="w-[4.5rem] shrink-0 whitespace-nowrap text-right text-xs text-muted-foreground">{label}</Label>
      <div className="min-w-0 flex-1">{children}</div>
    </div>
  );
}

export default function BatchJobsPage() {
  return (
    <Suspense fallback={null}>
      <JobsMonitor />
    </Suspense>
  );
}
