"use client";

/**
 * 药师工作台：把药师每天要看的东西收在一页。
 *
 * 数据口径（本仓库实际能力）：
 *   任务进度   → batch_jobs（病案 × 智能体批量任务）
 *   分析报告   → mda_medcase_result（按用户自己的批量任务）
 *   病案       → mda_medcase_info
 *   智能体/组  → 已发布且接收病历输入的技能 + 智能体组
 *   导入失败   → 病案导入服务的当前用户任务
 */
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  ArrowRight, BookOpen, Bot, ClipboardList, FolderOpen, MessageCircle, RefreshCw, Search, UploadCloud,
} from "lucide-react";

import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { listSkills, type SkillItem } from "@/lib/api";
import {
  batchJobStatistics,
  getBatchReportCount,
  getMedcaseImportProfile,
  listAgentGroups,
  listBatchJobs,
  listBatchReports,
  listMedcases,
  type AgentGroup,
  type BatchJob,
  type BatchReportRow,
  type MedcaseRecord,
} from "@/lib/hospital-api";
import { medcaseCode, visitTypeLabel } from "@/components/medcases/medcase-format";
import { useAuth } from "@/lib/auth-context";
import { createMedcaseImportApi, MED_EXT_API } from "@/lib/medcase-import";
import { cn } from "@/lib/utils";

type StatusRow = {
  key: string;
  title: string;
  subtitle: string;
  status: string;
  progress?: number;
  count?: string;
  href: string;
  date?: string | null;
};

const ACTIVE_STATUSES = ["待处理", "运行中", "已暂停"];
const PROBLEM_STATUSES = ["失败", "部分完成"];
const contentCardClass = "rounded-xl border-slate-200 shadow-sm";

function shanghaiDay() {
  const parts = new Intl.DateTimeFormat("en-CA", {
    timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  }).formatToParts(new Date());
  const value = Object.fromEntries(parts.map((part) => [part.type, part.value]));
  return `${value.year}-${value.month}-${value.day}`;
}

function shortTime(value?: string | null) {
  if (!value) return "时间未记录";
  return new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(new Date(value));
}

function timeValue(value?: string | null) {
  return value ? new Date(value).getTime() || 0 : 0;
}

function DataCard({ title, more, loading, failed, retry, empty, children }: {
  title: string;
  more?: { label: string; href: string };
  loading?: boolean;
  failed?: boolean;
  retry?: () => void;
  empty?: boolean;
  children: React.ReactNode;
}) {
  return (
    <Card className={contentCardClass}>
      <CardHeader className="flex flex-row items-center justify-between gap-2 pb-3">
        <CardTitle className="text-base">{title}</CardTitle>
        {more ? (
          <Button asChild variant="ghost" size="sm">
            <Link href={more.href}>
              {more.label}
              <ArrowRight className="ml-1 h-4 w-4" />
            </Link>
          </Button>
        ) : null}
      </CardHeader>
      <CardContent>
        {failed ? (
          <div className="flex items-center justify-between gap-3 text-sm text-rose-700">
            <span>数据加载失败，请稍后重试。</span>
            <Button size="sm" variant="outline" onClick={retry}>重试</Button>
          </div>
        ) : loading ? (
          <div className="py-6 text-sm text-muted-foreground" role="status">正在加载…</div>
        ) : empty ? (
          <div className="py-6 text-sm text-muted-foreground">暂无相关数据</div>
        ) : (
          children
        )}
      </CardContent>
    </Card>
  );
}

function TaskList({ rows }: { rows: StatusRow[] }) {
  return (
    <div className="divide-y divide-slate-100">
      {rows.map((row) => (
        <Link key={row.key} href={row.href}
          className="block w-full py-3 text-left first:pt-0 last:pb-0 hover:text-primary">
          <div className="flex items-start justify-between gap-3">
            <span className="min-w-0 truncate font-medium">{row.title}</span>
            <span className="shrink-0 text-xs text-muted-foreground">{row.status}</span>
          </div>
          <div className="mt-1 flex justify-between gap-2 text-xs text-muted-foreground">
            <span>{row.subtitle}</span>
            <span>{row.date ? shortTime(row.date) : ""}</span>
          </div>
          {row.progress !== undefined ? (
            <div className="mt-2 flex items-center gap-2">
              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-slate-100">
                <div className="h-full rounded-full bg-primary"
                  style={{ width: `${Math.min(100, Math.max(0, row.progress))}%` }} />
              </div>
              <span className="shrink-0 text-xs text-muted-foreground">
                {row.count || `${Math.round(row.progress)}%`}
              </span>
            </div>
          ) : null}
        </Link>
      ))}
    </div>
  );
}

export default function PharmacistWorkbenchPage() {
  const { user } = useAuth();
  const importUser = user?.access_profile === "standard" && ["member", "admin"].includes(user.role)
    ? user.user_id : null;
  const importRequest = useRef<AbortController | null>(null);
  const [importFailures, setImportFailures] = useState<{ userId: string; count: number; rows: StatusRow[] } | null>(null);
  const [importLoading, setImportLoading] = useState(false);
  const [importFailed, setImportFailed] = useState(false);
  const day = shanghaiDay();
  const [batchStats, setBatchStats] = useState<Record<string, number> | null>(null);
  const [batchRows, setBatchRows] = useState<BatchJob[]>([]);
  const [batchLoading, setBatchLoading] = useState(true);
  const [batchFailed, setBatchFailed] = useState(false);
  const [reports, setReports] = useState<BatchReportRow[]>([]);
  const [reportsLoading, setReportsLoading] = useState(true);
  const [reportsFailed, setReportsFailed] = useState(false);
  const [reportCount, setReportCount] = useState<number | null>(null);
  const [cases, setCases] = useState<MedcaseRecord[]>([]);
  const [casesLoading, setCasesLoading] = useState(true);
  const [casesFailed, setCasesFailed] = useState(false);
  const [caseCount, setCaseCount] = useState<number | null>(null);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsFailed, setSkillsFailed] = useState(false);
  const [groups, setGroups] = useState<AgentGroup[]>([]);
  const [groupsFailed, setGroupsFailed] = useState(false);
  const [lastUpdated, setLastUpdated] = useState(0);
  const version = useRef(0);

  const load = useCallback(() => {
    const current = ++version.current;
    setBatchLoading(true); setBatchFailed(false);
    setReportsLoading(true); setReportsFailed(false);
    setCasesLoading(true); setCasesFailed(false);
    setSkillsFailed(false); setGroupsFailed(false);
    importRequest.current?.abort();
    if (importUser && MED_EXT_API) {
      const controller = new AbortController();
      importRequest.current = controller;
      setImportLoading(true);
      setImportFailed(false);
      void getMedcaseImportProfile(controller.signal).then(async ({ med_ext_id }) => {
        if (!med_ext_id?.trim() || controller.signal.aborted) return null;
        const api = createMedcaseImportApi(med_ext_id.trim());
        const [inpatient, discharged] = await Promise.all([
          api.listInpatientTasks(1, 5, controller.signal),
          api.listTasks("4", 1, 5, controller.signal, "mine"),
        ]);
        const rows = [
          ...inpatient.items.filter((item) => item.status === "failed").map((item) => ({
            key: `inpatient-${item.task_id}`, title: item.mc_code, date: item.created_at,
          })),
          ...discharged.tasks.filter((task) => task.status === 4).map((task) => ({
            key: `discharged-${task.id}`, title: task.task_entity_key || "出院病案导入", date: task.created_at,
          })),
        ].sort((a, b) => timeValue(b.date) - timeValue(a.date)).slice(0, 5);
        return { userId: importUser, count: inpatient.summary.failed + discharged.stats.failed, rows: rows.map((row) => ({
          ...row, status: "失败", subtitle: "导入未完成，请查看任务详情", href: "/med-cases/import",
        })) };
      }).then((result) => {
        if (!controller.signal.aborted) setImportFailures(result);
      }).catch(() => {
        if (!controller.signal.aborted) setImportFailed(true);
      }).finally(() => {
        if (!controller.signal.aborted) setImportLoading(false);
      });
    }

    const batch = (async () => {
      const stats = await batchJobStatistics({});
      const statuses = [...ACTIVE_STATUSES, ...PROBLEM_STATUSES].filter((status) => Number(stats[status] || 0) > 0);
      const pages = await Promise.all(statuses.map((status) => listBatchJobs({ status, page: 1, page_size: 5 })));
      return { stats, rows: pages.flatMap((page) => page.items) };
    })().then(({ stats, rows }) => {
      if (current !== version.current) return;
      setBatchStats(stats); setBatchRows(rows);
    }).catch(() => { if (current === version.current) setBatchFailed(true); })
      .finally(() => { if (current === version.current) setBatchLoading(false); });

    const reportList = listBatchReports(5).then((result) => {
      if (current === version.current) setReports(result.items || []);
    }).catch(() => { if (current === version.current) setReportsFailed(true); })
      .finally(() => { if (current === version.current) setReportsLoading(false); });

    const reportTotal = getBatchReportCount(day)
      .then((result) => { if (current === version.current) setReportCount(result.count); })
      .catch(() => { if (current === version.current) setReportCount(null); });

    const caseList = listMedcases({ page: 1, page_size: 5, order_by: "created_at", order_dir: "desc" })
      .then((result) => { if (current === version.current) setCases(result.items || []); })
      .catch(() => { if (current === version.current) setCasesFailed(true); })
      .finally(() => { if (current === version.current) setCasesLoading(false); });

    const caseTotal = listMedcases({ page: 1, page_size: 1, created_from: day, created_to: day })
      .then((result) => { if (current === version.current) setCaseCount(result.total); })
      .catch(() => { if (current === version.current) setCaseCount(null); });

    const skillList = listSkills({ encounter_input: true, active_published: true, sort_by: "updated_at", sort_order: "desc" })
      .then((items) => { if (current === version.current) setSkills(items.slice(0, 4)); })
      .catch(() => { if (current === version.current) setSkillsFailed(true); });

    const groupList = listAgentGroups({ page: 1, page_size: 100, status: 1 })
      .then((result) => {
        if (current !== version.current) return;
        setGroups([...(result.items || [])].slice(0, 4));
      })
      .catch(() => { if (current === version.current) setGroupsFailed(true); });

    void Promise.all([batch, reportList, reportTotal, caseList, caseTotal, skillList, groupList])
      .finally(() => { if (current === version.current) setLastUpdated(Date.now()); });
  }, [day, importUser]);

  useEffect(() => {
    load();
    return () => { version.current += 1; importRequest.current?.abort(); };
  }, [load]);

  const activeRows: StatusRow[] = batchRows
    .filter((job) => ACTIVE_STATUSES.includes(job.status))
    .map((job) => ({
      key: `batch-${job.id}`,
      title: job.job_name,
      subtitle: `病案分析 · ${job.group_name || "单个智能体"}`,
      status: job.status,
      progress: Number(job.progress) || 0,
      count: `${job.success_count + job.failed_count + job.skipped_count}/${job.total_count} 次执行`,
      href: `/med-cases/jobs?job_id=${encodeURIComponent(job.id)}`,
      date: job.created_at,
    }))
    .sort((a, b) => timeValue(b.date) - timeValue(a.date))
    .slice(0, 5);

  const problems: StatusRow[] = batchRows
    .filter((job) => PROBLEM_STATUSES.includes(job.status))
    .map((job) => ({
      key: `batch-${job.id}`,
      title: job.job_name,
      subtitle: `有 ${job.failed_count} 次执行未完成，请查看任务详情`,
      status: job.status,
      href: `/med-cases/jobs?job_id=${encodeURIComponent(job.id)}`,
      date: job.completed_at || job.created_at,
    }))
    .sort((a, b) => timeValue(b.date) - timeValue(a.date))
    .slice(0, 5);

  const ongoing = (batchStats?.["待处理"] || 0) + (batchStats?.["运行中"] || 0);
  const abnormal = (batchStats?.["失败"] || 0) + (batchStats?.["部分完成"] || 0);
  const imports = importFailures?.userId === importUser ? importFailures : null;

  const stats = [
    { label: "进行中任务", value: batchStats ? ongoing : null, note: "病案分析批量任务",
      className: "bg-blue-50/60 border-blue-100", numClass: "text-blue-600", href: "#ongoing-tasks" },
    { label: "异常任务", value: batchStats ? abnormal : null, note: "失败或部分完成",
      className: "bg-red-50/60 border-red-100", numClass: "text-red-600", href: "#attention" },
    { label: "今日生成报告", value: reportCount, note: "智能体病案报告",
      className: "bg-green-50/60 border-green-100", numClass: "text-green-600", href: "/med-cases/reports" },
    { label: "今日新增可见病案", value: caseCount, note: "当前账号可见",
      className: "bg-amber-50/60 border-amber-100", numClass: "text-amber-600", href: "/med-cases" },
  ];

  return (
    <>
      <Main className="max-w-[1600px]">
        <header className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight">药师工作台</h1>
            <p className="mt-1 text-sm text-muted-foreground">{day} · 查看工作进展，继续处理病案与处方</p>
            {lastUpdated > 0 ? (
              <p className="mt-1 text-xs text-muted-foreground">
                最近更新：{new Intl.DateTimeFormat("zh-CN", {
                  timeZone: "Asia/Shanghai", hour: "2-digit", minute: "2-digit", second: "2-digit",
                }).format(lastUpdated)}
              </p>
            ) : null}
          </div>
          <Button variant="outline" size="sm" onClick={load}>
            <RefreshCw className="mr-2 h-4 w-4" />
            刷新数据
          </Button>
        </header>

        <section aria-label="工作概览" className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          {stats.map((item) => (
            <Link key={item.label} href={item.href}
              className={cn("rounded-lg border p-4 text-left shadow-sm transition-all hover:shadow-md", item.className)}>
              <div className={cn("text-2xl font-bold tabular-nums", item.numClass)}>{item.value ?? "—"}</div>
              <div className="mt-1 text-sm font-medium text-slate-700">{item.label}</div>
              <div className="text-xs text-slate-400">{item.value == null ? "加载中或读取失败" : item.note}</div>
            </Link>
          ))}
        </section>

        <section aria-label="快捷操作" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          {[
            ...(importUser ? [{ label: "病案导入", icon: UploadCloud, href: "/med-cases/import" }] : []),
            { label: "上传病历", icon: UploadCloud, href: "/patient-records" },
            { label: "发起病案分析", icon: ClipboardList, href: "/med-cases" },
            { label: "任务中心", icon: BookOpen, href: "/task-center" },
            { label: "能力库", icon: Search, href: "/market" },
          ].map(({ label, icon: Icon, href }) => (
            <Button key={label} asChild variant="outline" className="h-12 justify-start gap-2">
              <Link href={href}>
                <Icon className="h-4 w-4" />
                {label}
              </Link>
            </Button>
          ))}
        </section>

        <div className="grid gap-5 lg:grid-cols-[minmax(0,2fr)_minmax(280px,1fr)]">
          <div id="ongoing-tasks" className="space-y-5">
            <DataCard title="进行中的任务" more={{ label: "全部任务", href: "/med-cases/jobs" }}
              loading={batchLoading} failed={batchFailed} retry={load} empty={!activeRows.length}>
              <TaskList rows={activeRows} />
            </DataCard>

            <DataCard title="最近分析报告" more={{ label: "全部报告", href: "/med-cases/reports" }}
              loading={reportsLoading} failed={reportsFailed} retry={load} empty={!reports.length}>
              <div className="divide-y divide-slate-100">
                {reports.map((row) => (
                  <Link key={row.id}
                    href={`/med-cases/reports?report_id=${encodeURIComponent(row.id)}&report_kind=summary`}
                    className="flex w-full items-center justify-between gap-3 py-3 text-left first:pt-0 last:pb-0 hover:text-primary">
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{row.title || "智能体报告"}</span>
                      <span className="text-xs text-muted-foreground">
                        {row.agent_name || row.job_name || "智能体"} · {row.patient_name || row.patient_code || "病案"}
                      </span>
                    </span>
                    <span className="shrink-0 text-xs text-muted-foreground">{shortTime(row.created_at)}</span>
                  </Link>
                ))}
              </div>
            </DataCard>

            <DataCard title="最近病案" more={{ label: "全部病案", href: "/med-cases" }}
              loading={casesLoading} failed={casesFailed} retry={load} empty={!cases.length}>
              <div className="divide-y divide-slate-100">
                {cases.map((row) => (
                  <Link key={row.id} href="/med-cases"
                    className="flex w-full items-center justify-between gap-3 py-3 text-left first:pt-0 last:pb-0 hover:text-primary">
                    <span className="min-w-0">
                      <span className="block truncate font-medium">{medcaseCode(row) || "病案"}</span>
                      <span className="text-xs text-muted-foreground">
                        {visitTypeLabel(row.visit_type)} · 就诊 {row.visit_date || "日期未记录"}
                      </span>
                    </span>
                    <span className="shrink-0 text-xs text-muted-foreground">{shortTime(row.created_at)}</span>
                  </Link>
                ))}
              </div>
            </DataCard>
          </div>

          <aside className="space-y-5">
            <div id="attention">
              <DataCard title="需要关注" more={{ label: "任务监控", href: "/med-cases/jobs" }}
                loading={batchLoading} failed={batchFailed} retry={load} empty={!problems.length}>
                <TaskList rows={problems} />
              </DataCard>
            </div>
            {importUser && MED_EXT_API && (
              <DataCard title={imports ? `病案导入失败（${imports.count}）` : "病案导入失败"}
                more={{ label: "病案导入", href: "/med-cases/import" }}
                loading={importLoading} failed={importFailed} retry={load} empty={!imports?.rows.length}>
                <TaskList rows={imports?.rows ?? []} />
              </DataCard>
            )}

            <Card className={contentCardClass}>
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base">
                  <Bot className="h-4 w-4" />
                  我的智能体与智能体组
                </CardTitle>
              </CardHeader>
              <CardContent>
                <Tabs defaultValue="agents">
                  <TabsList className="mb-3 w-full">
                    <TabsTrigger value="agents" className="flex-1">智能体</TabsTrigger>
                    <TabsTrigger value="groups" className="flex-1">智能体组</TabsTrigger>
                  </TabsList>
                  <TabsContent value="agents" className="space-y-2">
                    {skillsFailed ? (
                      <Button size="sm" variant="outline" onClick={load}>加载失败，重试</Button>
                    ) : skills.length ? (
                      skills.map((skill) => (
                        <Link key={skill.skill_id} href={`/skills/${encodeURIComponent(skill.skill_id)}`}
                          className="block w-full rounded-lg border p-3 text-left hover:border-primary/50">
                          <span className="block truncate text-sm font-medium">{skill.skill_name}</span>
                          <span className="block truncate text-xs text-muted-foreground">
                            {skill.clinical_intent || "智能体"}
                          </span>
                        </Link>
                      ))
                    ) : (
                      <p className="text-sm text-muted-foreground">暂无接收病历输入的已发布智能体</p>
                    )}
                    <Button asChild variant="link" size="sm">
                      <Link href="/my-skills">管理智能体 <ArrowRight className="ml-1 h-3 w-3" /></Link>
                    </Button>
                  </TabsContent>
                  <TabsContent value="groups" className="space-y-2">
                    {groupsFailed ? (
                      <Button size="sm" variant="outline" onClick={load}>加载失败，重试</Button>
                    ) : groups.length ? (
                      groups.map((group) => (
                        <Link key={group.id} href="/med-cases/agent-groups"
                          className="block w-full rounded-lg border p-3 text-left hover:border-primary/50">
                          <span className="block truncate text-sm font-medium">{group.name}</span>
                          <span className="text-xs text-muted-foreground">
                            {group.member_count} 个智能体 · 选择病案开始分析
                          </span>
                        </Link>
                      ))
                    ) : (
                      <p className="text-sm text-muted-foreground">暂无可用智能体组</p>
                    )}
                    <Button asChild variant="link" size="sm">
                      <Link href="/med-cases/agent-groups">管理智能体组 <ArrowRight className="ml-1 h-3 w-3" /></Link>
                    </Button>
                  </TabsContent>
                </Tabs>
              </CardContent>
            </Card>

            <Card className={contentCardClass}>
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base">
                  <MessageCircle className="h-4 w-4" />
                  AI 助手
                </CardTitle>
              </CardHeader>
              <CardContent className="space-y-3">
                <p className="text-sm text-muted-foreground">用药咨询、指南解读与文献问答</p>
                <Button asChild className="w-full">
                  <Link href="/chat">打开问答 <ArrowRight className="ml-2 h-4 w-4" /></Link>
                </Button>
              </CardContent>
            </Card>

            <Card className={contentCardClass}>
              <CardHeader className="pb-3">
                <CardTitle className="flex items-center gap-2 text-base">
                  <FolderOpen className="h-4 w-4" />
                  知识与工具
                </CardTitle>
              </CardHeader>
              <CardContent className="grid gap-2">
                {[
                  { label: "病历中心", href: "/patient-records" },
                  { label: "病案管理", href: "/med-cases" },
                  { label: "任务中心", href: "/task-center" },
                ].map((item) => (
                  <Button key={item.href} asChild variant="outline" className="justify-between">
                    <Link href={item.href}>
                      {item.label}
                      <ArrowRight className="h-4 w-4" />
                    </Link>
                  </Button>
                ))}
              </CardContent>
            </Card>
          </aside>
        </div>
      </Main>
    </>
  );
}
