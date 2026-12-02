"use client";

import { Fragment, useEffect, useState, useCallback } from "react";
import { useAuth } from "@/lib/auth-context";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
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
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "sonner";
import { ChevronRight, Loader2 } from "lucide-react";
import {
  AuditItem,
  DocumentAccessAuditItem,
  McpAuditItem,
  GeneralTaskAuditItem,
  GeneralTaskDetail,
  RunStatus,
  type AuditSkill,
  getGeneralTask,
  listAudits,
  listDocumentAccessAudits,
  listMcpAudits,
  listGeneralTaskAudits,
  listAuditSkills,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { RunResultStatusBadge } from "@/components/shared/RunResultStatusBadge";
import { getRunResultStatus, getRunResultStatusKey, isRunResultStatusKey, runResultStatusOptions, type RunStatusLabels,
  type RunResultStatusInput, type RunResultStatusKey } from "@/lib/run-result-status";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import {
  getSkillRunStatusMeta,
  isKnownSkillRunStatus,
  SKILL_RUN_STATUS_OPTIONS,
} from "@/components/skill-run/skillRunStatus";

// ─── Helpers ──────────────────────────────────────────────────────

const ALL = "__all__";
const TOOL_STATUS_LABELS: Record<string, string> = {
  ok: "调用成功", forbidden: "权限不足", auth_failed: "身份验证失败", error: "调用失败",
};

function fmt(raw: string | null | undefined): string {
  if (!raw) return "-";
  try {
    const d = new Date(raw);
    if (Number.isNaN(d.getTime())) return raw;
    const p = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  } catch {
    return raw;
  }
}

function shortId(id: string | null | undefined, len = 8): string {
  if (!id) return "-";
  return id.length > len ? id.slice(0, len) + "..." : id;
}

function fmtBytes(raw: number | null | undefined): string {
  if (raw == null || Number.isNaN(raw)) return "-";
  if (raw < 1024) return `${raw} B`;
  if (raw < 1024 * 1024) return `${(raw / 1024).toFixed(1)} KB`;
  return `${(raw / (1024 * 1024)).toFixed(1)} MB`;
}

function StatusBadge({ value }: { value: string }) {
  if (isKnownSkillRunStatus(value)) {
    const meta = getSkillRunStatusMeta(value);
    return <Badge variant={meta.badge}>{meta.label}</Badge>;
  }
  const variantMap: Record<string, "success" | "info" | "secondary" | "warning" | "danger" | "destructive"> = {
    success: "success",
    ok: "success",
    running: "info",
    queued: "secondary",
    blocked: "warning",
    forbidden: "danger",
    auth_failed: "danger",
    error: "destructive",
    failed: "destructive",
  };
  return (
    <Badge variant={variantMap[value] ?? "secondary"}>
      {TOOL_STATUS_LABELS[value] || "状态待核对"}
    </Badge>
  );
}

function EvidenceBar({ rate }: { rate: number | null | undefined }) {
  if (rate === null || rate === undefined) return <span className="text-muted-foreground">-</span>;
  const pct = Math.round(rate * 100);
  const color = pct >= 80 ? "bg-success" : pct >= 50 ? "bg-warning" : "bg-danger";
  return (
    <div className="flex items-center gap-2">
      <div className="w-16 h-2 bg-secondary rounded-full overflow-hidden">
        <div className={`h-full rounded-full ${color}`} style={{ width: `${Math.min(pct, 100)}%` }} />
      </div>
      <span className="text-xs tabular-nums">{pct}%</span>
    </div>
  );
}

function Pagination({
  page,
  total,
  pageSize,
  onChange,
}: {
  page: number;
  total: number;
  pageSize: number;
  onChange: (p: number) => void;
}) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));
  if (totalPages <= 1) return null;
  return (
    <div className="flex items-center justify-between mt-4">
      <span className="text-badge text-muted-foreground">
        共 {total} 条
      </span>
      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onChange(page - 1)}>
          上一页
        </Button>
        <span className="text-caption-light text-muted-foreground">
          {page} / {totalPages}
        </span>
        <Button variant="outline" size="sm" disabled={page >= totalPages} onClick={() => onChange(page + 1)}>
          下一页
        </Button>
      </div>
    </div>
  );
}

// ─── Review Audit Tab ──────────────────────────────────────────────

const AUDIT_RECORD_PAGE_PATH = /\/api\/v1\/patient-records\/versions\/[a-zA-Z0-9_-]+\/pages\/([1-9]\d*)\.png(?![\w/])/g;
const AUDIT_CLINICAL_LINE = /^[ \t]*临床状态[：:][ \t]*待药师审核[ \t]*(?:\r?\n|$)/gm;

type AuditMarkdownNode = { type?: string; value?: string; children?: AuditMarkdownNode[] };

function remarkAuditReport() {
  function visit(node: AuditMarkdownNode) {
    if (node.type === "text" && typeof node.value === "string") {
      node.value = node.value.replace(AUDIT_CLINICAL_LINE, "")
        .replace(AUDIT_RECORD_PAGE_PATH, "病历第 $1 页");
    }
    node.children?.forEach(visit);
  }
  return visit;
}

function RunAuditStatusNote({ run }: { run: RunResultStatusInput }) {
  const detailNote = getRunResultStatus(run)?.detailNote;
  return detailNote ? <p className="text-sm">{detailNote}</p> : null;
}

function ReviewAuditTab() {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [skills, setSkills] = useState<AuditSkill[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("");
  const [skillId, setSkillId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const pageSize = 30;
  const hasOperator = items.some(row => row.operator_display_name);
  const hasObject = items.some(row => row.object_display_name);
  const columnCount = 8 + Number(hasOperator) + Number(hasObject);

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const auditResult = await listAudits({ status: (status as RunStatus) || undefined, skill_id: skillId || undefined, date_from: dateFrom || undefined, date_to: dateTo || undefined, page: p, page_size: pageSize });
      // Defensive: handle both paginated {items,total} and legacy array response
      if (Array.isArray(auditResult)) {
        setItems(auditResult);
        setTotal(auditResult.length);
      } else {
        setItems(auditResult.items ?? []);
        setTotal(auditResult.total ?? 0);
        setPage(auditResult.page ?? p);
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [status, skillId, dateFrom, dateTo, page]);

  useEffect(() => {
    void load(1);
    let active = true;
    void listAuditSkills("review").then(result => { if (active) setSkills(result); })
      .catch(() => { if (active) toast.error("暂时无法读取历史审计的能力选项。"); });
    return () => { active = false; };
  }, []);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 items-end">
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">状态</label>
          <Select value={status || ALL} onValueChange={(v) => setStatus(v === ALL ? "" : v)}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              {SKILL_RUN_STATUS_OPTIONS.map((statusOption) => (
                <SelectItem key={statusOption.value} value={statusOption.value}>
                  {statusOption.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">能力</label>
          <Select value={skillId || ALL} onValueChange={(v) => setSkillId(v === ALL ? "" : v)}>
            <SelectTrigger className="w-64"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              {skills.map((s) => (
                <SelectItem key={s.skill_id} value={s.skill_id}>{s.skill_name}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">结束日期</label>
          <Input type="date" className="w-40" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        </div>
        <Button size="sm" disabled={loading} onClick={() => void load(1)}>
          {loading && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}查询
        </Button>
        <Button variant="ghost" size="sm" onClick={() => { setStatus(""); setSkillId(""); setDateFrom(""); setDateTo(""); }}>
          重置
        </Button>
      </div>

      {loading ? (
        <div className="space-y-3">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
      ) : (
        <>
        <div className="overflow-x-auto">
          <Table className="min-w-[900px]">
            <TableHeader>
              <TableRow>
                <TableHead className="w-8" />
                <TableHead className="w-[100px]">记录</TableHead>
                {hasOperator && <TableHead>运行人</TableHead>}
                {hasObject && <TableHead>对象</TableHead>}
                <TableHead className="w-[90px]">状态</TableHead>
                <TableHead className="w-[80px]">发现数</TableHead>
                <TableHead className="w-[140px]" title="至少有一个出处链接的发现数 ÷ 发现总数；仅表示链接覆盖，不代表原文已核验">有出处的发现占比</TableHead>
                <TableHead className="w-[80px]">信息不足</TableHead>
                <TableHead className="w-[160px]">开始时间</TableHead>
                <TableHead className="w-[60px]">详情</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.length === 0 ? (
                <TableRow><TableCell colSpan={columnCount} className="text-center py-8 text-muted-foreground">暂无审计记录</TableCell></TableRow>
              ) : items.map((row) => (
                <Collapsible key={row.run_id} asChild open={expandedId === row.run_id} onOpenChange={(open) => setExpandedId(open ? row.run_id : null)}>
                  <>
                    <TableRow className="cursor-pointer hover:bg-secondary" onClick={() => setExpandedId(expandedId === row.run_id ? null : row.run_id)}>
                      <TableCell>
                        <CollapsibleTrigger asChild>
                          <ChevronRight className={`h-4 w-4 text-muted-foreground transition-transform ${expandedId === row.run_id ? "rotate-90" : ""}`} />
                        </CollapsibleTrigger>
                      </TableCell>
                      <TableCell className="text-xs">历史审查</TableCell>
                      {hasOperator && <TableCell>{row.operator_display_name || "—"}</TableCell>}
                      {hasObject && <TableCell>{row.object_display_name || "—"}</TableCell>}
                      <TableCell><RunResultStatusBadge run={row} /></TableCell>
                      <TableCell>{row.finding_count ?? "-"}</TableCell>
                      <TableCell title={`${row.linked_finding_count ?? 0} / ${row.finding_count ?? 0} 条发现有出处`}><EvidenceBar rate={row.evidence_link_rate} /></TableCell>
                      <TableCell>{row.insufficient_judgement_count ?? "-"}</TableCell>
                      <TableCell className="text-xs tabular-nums">{fmt(row.started_at)}</TableCell>
                      <TableCell>
                        <Link href={`/skill-runs/${row.run_id}`} className="text-primary hover:underline text-xs" onClick={(e) => e.stopPropagation()}>
                          查看
                        </Link>
                      </TableCell>
                    </TableRow>
                    <CollapsibleContent asChild>
                      <TableRow className="bg-secondary">
                        <TableCell colSpan={columnCount}>
                          <RunAuditStatusNote run={row} />
                          <AdminTechnicalDetails>
                          {() => <div className="grid grid-cols-2 md:grid-cols-4 gap-3 py-2 text-badge">
                            <div>运行编号 {row.run_id}</div>
                            <div>模型 {row.model_name || "未记录"}</div>
                            <div><span className="text-muted-foreground">病例 ID：</span><span className="font-mono" title={row.case_id}>{shortId(row.case_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">能力版本：</span>{Array.isArray(row.skill_version) ? row.skill_version.join(", ") : "-"}</div>
                            <div><span className="text-muted-foreground">知识库快照：</span><span className="font-mono">{shortId(row.kb_snapshot_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">提示词哈希：</span><span className="font-mono">{shortId(row.prompt_hash, 16)}</span></div>
                            <div><span className="text-muted-foreground">追踪 ID：</span><span className="font-mono">{shortId(row.retrieval_trace_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">追踪条数：</span>{row.retrieval_trace_count ?? "-"}</div>
                            <div><span className="text-muted-foreground">错误类型：</span>{row.error_type || "-"}</div>
                            <div><span className="text-muted-foreground">结束时间：</span>{fmt(row.ended_at)}</div>
                          </div>}
                          </AdminTechnicalDetails>
                        </TableCell>
                      </TableRow>
                    </CollapsibleContent>
                  </>
                </Collapsible>
              ))}
            </TableBody>
          </Table>
        </div>
        <Pagination page={page} total={total} pageSize={pageSize} onChange={(p) => void load(p)} />
        </>
      )}
    </div>
  );
}

// ─── MCP Audit Tab ─────────────────────────────────────────────────

function McpAuditTab() {
  const [items, setItems] = useState<McpAuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("");
  const [toolName, setToolName] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const pageSize = 30;

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const result = await listMcpAudits({
        status: status || undefined,
        tool_name: toolName || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        page: p,
        page_size: pageSize,
      });
      setItems(result.items ?? []);
      setTotal(result.total ?? 0);
      setPage(result.page ?? p);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载 MCP 审计失败");
    } finally {
      setLoading(false);
    }
  }, [status, toolName, dateFrom, dateTo, page]);

  useEffect(() => { void load(1); }, []);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 items-end">
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">状态</label>
          <Select value={status || ALL} onValueChange={(v) => setStatus(v === ALL ? "" : v)}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              {["ok", "forbidden", "auth_failed", "error"].map((s) => (
                <SelectItem key={s} value={s}>{TOOL_STATUS_LABELS[s]}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <AdminTechnicalDetails title="按工具名查找">
          {() => <Input aria-label="工具名" className="w-44" value={toolName} onChange={(e) => setToolName(e.target.value)} />}
        </AdminTechnicalDetails>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">结束日期</label>
          <Input type="date" className="w-40" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        </div>
        <Button size="sm" disabled={loading} onClick={() => void load(1)}>
          {loading && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}查询
        </Button>
        <Button variant="ghost" size="sm" onClick={() => { setStatus(""); setToolName(""); setDateFrom(""); setDateTo(""); }}>
          重置
        </Button>
      </div>

      {loading ? (
        <div className="space-y-3">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>渠道</TableHead>
                  <TableHead>调用结果</TableHead>
                  <TableHead>时间</TableHead>
                  <TableHead>详情</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow><TableCell colSpan={4} className="text-center py-8 text-muted-foreground">暂无工具调用记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <TableRow key={row.audit_id}>
                    <TableCell className="text-sm">{({ web: "网页", feishu: "飞书", dingtalk: "钉钉", wecom: "企业微信" } as Record<string, string>)[row.im_platform] || "外部渠道"}</TableCell>
                    <TableCell>
                      <StatusBadge value={row.result_status} />
                      {!["ok", "success"].includes(row.result_status) && <p className="mt-1 text-xs text-muted-foreground">
                        {row.result_status === "forbidden" ? "请核对调用权限。" : row.result_status === "auth_failed" ? "请核对调用账号。" : "请稍后重试或联系管理员。"}
                      </p>}
                    </TableCell>
                    <TableCell className="text-xs tabular-nums">{fmt(row.created_at)}</TableCell>
                    <TableCell><AdminTechnicalDetails>{() => <p className="break-all">
                      {[row.mcp_tool_name, row.im_platform, row.im_user_id, row.source_skill, row.error_code, row.duration_ms != null ? row.duration_ms + " ms" : null].filter(Boolean).join(" · ")}
                    </p>}</AdminTechnicalDetails></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination page={page} total={total} pageSize={pageSize} onChange={(p) => void load(p)} />
        </>
      )}
    </div>
  );
}

// ─── General Task Audit Tab ─────────────────────────────────────────

type AuditFilters = { skillId: string; resultStatus: RunResultStatusKey | ""; dateFrom: string; dateTo: string };
const EMPTY_AUDIT_FILTERS: AuditFilters = { skillId: "", resultStatus: "", dateFrom: "", dateTo: "" };

function auditQuery(filters: AuditFilters, page: number) {
  const query = new URLSearchParams({ view: "general" });
  if (filters.skillId) query.set("skill_id", filters.skillId);
  if (filters.resultStatus) query.set("result_status", filters.resultStatus);
  if (filters.dateFrom) query.set("date_from", filters.dateFrom);
  if (filters.dateTo) query.set("date_to", filters.dateTo);
  if (page > 1) query.set("page", String(page));
  return query;
}

function GeneralTaskAuditTab() {
  const [items, setItems] = useState<GeneralTaskAuditItem[]>([]);
  const [statusLabels, setStatusLabels] = useState<RunStatusLabels>();
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [skills, setSkills] = useState<AuditSkill[]>([]);
  const [skillsUnavailable, setSkillsUnavailable] = useState(false);
  const [draft, setDraft] = useState(EMPTY_AUDIT_FILTERS);
  const [applied, setApplied] = useState<{ filters: AuditFilters; page: number } | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, {
    loading: boolean; error: string | null; detail: GeneralTaskDetail | null;
  }>>({});
  const pageSize = 30;

  useEffect(() => {
    const query = new URLSearchParams(window.location.search);
    const resultStatus = query.get("result_status");
    const filters: AuditFilters = {
      resultStatus: isRunResultStatusKey(resultStatus) ? resultStatus : getRunResultStatusKey({ status: query.get("status") }) ?? "",
      skillId: query.get("skill_id") || "",
      dateFrom: query.get("date_from") || "",
      dateTo: query.get("date_to") || "",
    };
    const page = Number(query.get("page"));
    setDraft(filters);
    setApplied({ filters, page: Number.isSafeInteger(page) && page > 0 ? page : 1 });
  }, []);

  const loadSkills = useCallback(async () => {
    try {
      setSkills(await listAuditSkills("general"));
      setSkillsUnavailable(false);
    } catch {
      setSkillsUnavailable(true);
    }
  }, []);

  useEffect(() => {
    if (!applied) return;
    const { filters, page } = applied;
    let live = true;
    setLoading(true);
    setLoadFailed(false);
    void listGeneralTaskAudits({
      result_status: filters.resultStatus || undefined,
      skill_id: filters.skillId || undefined,
      date_from: filters.dateFrom || undefined,
      date_to: filters.dateTo || undefined,
      page, page_size: pageSize,
    }).then((result) => {
      if (!live) return;
      setItems(result.items ?? []);
      setStatusLabels(result.result_status_labels);
      setTotal(result.total ?? 0);
    }).catch(() => {
      if (live) setLoadFailed(true);
    }).finally(() => {
      if (live) setLoading(false);
    });
    return () => { live = false; };
  }, [applied]);
  const filtersReady = applied !== null;
  useEffect(() => { if (filtersReady) void loadSkills(); }, [filtersReady, loadSkills]);

  function apply(filters: AuditFilters, page = 1) {
    setExpandedId(null);
    setApplied({ filters, page });
    window.history.replaceState(window.history.state, "", "/audits?" + auditQuery(filters, page));
  }

  async function openRun(runId: string) {
    if (expandedId === runId) {
      setExpandedId(null);
      return;
    }
    setExpandedId(runId);
    if (details[runId]?.detail || details[runId]?.loading) return;
    setDetails((old) => ({ ...old, [runId]: { loading: true, error: null, detail: null } }));
    try {
      const detail = await getGeneralTask(runId);
      setDetails((old) => ({ ...old, [runId]: { loading: false, error: null, detail } }));
    } catch {
      setDetails((old) => ({ ...old, [runId]: { loading: false, error: "暂时无法读取运行详情，请重试。", detail: null } }));
    }
  }

  return (
    <div className="space-y-4">
      <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => { event.preventDefault(); apply(draft); }}>
        <div>
          <label className="mb-1 block text-xs">能力</label>
          <Select value={draft.skillId || ALL} onValueChange={(value) => setDraft({ ...draft, skillId: value === ALL ? "" : value })}>
            <SelectTrigger aria-label="能力" className="w-44"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部能力</SelectItem>
              {draft.skillId && !skills.some((skill) => skill.skill_id === draft.skillId) && (
                <SelectItem value={draft.skillId}>所选能力</SelectItem>
              )}
              {skills.map((skill) => <SelectItem key={skill.skill_id} value={skill.skill_id}>{skill.skill_name}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="mb-1 block text-xs">结果状态</label>
          <Select value={draft.resultStatus || ALL} onValueChange={(value) =>
            setDraft({ ...draft, resultStatus: isRunResultStatusKey(value) ? value : "" })}>
            <SelectTrigger aria-label="结果状态" className="w-36"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部状态</SelectItem>
              {runResultStatusOptions(statusLabels).map(({ value, label }) => <SelectItem key={value} value={value}>{label}</SelectItem>)}
            </SelectContent>
          </Select>
        </div>
        <label className="text-xs">开始日期<Input type="date" value={draft.dateFrom} onChange={(e) => setDraft({ ...draft, dateFrom: e.target.value })} /></label>
        <label className="text-xs">结束日期<Input type="date" value={draft.dateTo} onChange={(e) => setDraft({ ...draft, dateTo: e.target.value })} /></label>
        <Button type="submit" disabled={loading}>查询</Button>
        <Button type="button" variant="ghost" onClick={() => { setDraft(EMPTY_AUDIT_FILTERS); apply(EMPTY_AUDIT_FILTERS); }}>重置</Button>
      </form>
      {skillsUnavailable && <p className="text-sm text-muted-foreground">暂时无法读取能力选项。 <Button size="sm" variant="outline" onClick={() => void loadSkills()}>重试</Button></p>}
      {loading ? (
        <Skeleton className="h-24 w-full" />
      ) : loadFailed ? (
        <p role="alert" className="text-sm">暂时无法读取运行审计。 <Button size="sm" variant="outline" onClick={() => apply(applied?.filters ?? draft, applied?.page)}>重试</Button></p>
      ) : !items.length ? (
        <p className="py-8 text-center text-sm text-muted-foreground">暂无符合条件的能力运行。</p>
      ) : (
        <>
          <Table>
            <TableHeader><TableRow>
              <TableHead>能力</TableHead><TableHead>运行人</TableHead><TableHead>对象</TableHead><TableHead>运行状态</TableHead><TableHead>时间</TableHead><TableHead>操作</TableHead>
            </TableRow></TableHeader>
            <TableBody>
              {items.map((row) => {
                const returnTo = "/audits?" + auditQuery(applied?.filters ?? draft, applied?.page ?? 1);
                const diagnosticsHref = "/platform-config/runtime-diagnostics?" + new URLSearchParams({ run_id: row.run_id, returnTo });
                return <Fragment key={row.run_id}>
                    <TableRow>
                      <TableCell>{row.skill_name || "能力名未记录"}</TableCell>
                      <TableCell>{row.operator_display_name || "—"}</TableCell>
                      <TableCell className="max-w-60 break-words">{row.object_display_name || "—"}</TableCell>
                      <TableCell>
                        <RunResultStatusBadge run={row} />
                        {row.error_text && <p className="mt-1 text-xs text-muted-foreground">这次运行遇到问题，可查看运行诊断。</p>}
                      </TableCell>
                      <TableCell>{fmt(row.created_at)}</TableCell>
                      <TableCell className="space-x-3">
                        <Button variant="ghost" size="sm" aria-expanded={expandedId === row.run_id} onClick={() => void openRun(row.run_id)}>
                          {expandedId === row.run_id ? "收起详情" : "查看详情"}
                        </Button>
                        <Link href={diagnosticsHref} className="text-sm text-primary">查看运行诊断</Link>
                      </TableCell>
                    </TableRow>
                    {expandedId === row.run_id && <TableRow className="bg-secondary"><TableCell colSpan={6}>
                      <GeneralTaskAuditDetail detailState={details[row.run_id]} row={row} />
                    </TableCell></TableRow>}
                </Fragment>;
              })}
            </TableBody>
          </Table>
          <Pagination page={applied?.page ?? 1} total={total} pageSize={pageSize} onChange={(page) => apply(applied?.filters ?? draft, page)} />
        </>
      )}
    </div>
  );
}

function GeneralTaskAuditDetail({
  row,
  detailState,
}: {
  row: GeneralTaskAuditItem;
  detailState?: {
    loading: boolean;
    error: string | null;
    detail: GeneralTaskDetail | null;
  };
}) {
  if (!detailState || detailState.loading) {
    return (
      <div className="flex items-center gap-2 py-3 text-sm text-muted-foreground">
        <Loader2 className="h-4 w-4 animate-spin" />
        正在加载运行详情...
      </div>
    );
  }

  if (detailState.error) {
    return (
      <div className="py-3 text-sm text-danger-fg">
        {detailState.error}
      </div>
    );
  }

  const detail = detailState.detail;
  if (!detail) {
    return (
      <div className="py-3 text-sm text-muted-foreground">
        当前没有可展示的运行详情。
      </div>
    );
  }

  const recordPagePaths = [...new Set(Array.from((detail.output ?? "").matchAll(AUDIT_RECORD_PAGE_PATH), match => match[0]))];

  return (
    <div className="space-y-4 py-3">
      <p className="text-sm">开始于 {fmt(detail.started_at || detail.created_at)}{detail.ended_at && " · 结束于 " + fmt(detail.ended_at)}</p>
      <RunAuditStatusNote run={row} />
      {detail.output && <MarkdownRenderer content={detail.output} remarkPlugins={[remarkAuditReport]} />}
      {detail.error && <p className="text-sm text-danger-fg">这次运行遇到问题，请查看运行诊断。</p>}
      {detail.artifacts.length > 0 && <p className="text-sm">产出文件 {detail.artifacts.length} 份</p>}
      <AdminTechnicalDetails>{() => <div className="space-y-2">
        <p>运行编号 {row.run_id} · 账号编号 {row.user_id}</p>
        <p>运行方式 {detail.runtime_mode} · 错误阶段 {detail.error_stage}</p>
        {recordPagePaths.length > 0 && <ul className="break-all">{recordPagePaths.map(path => <li key={path}>{path}</li>)}</ul>}
        {detail.error && <pre className="whitespace-pre-wrap">{detail.error}</pre>}
        {detail.workflow_trace && detail.workflow_trace.length > 0 && <WorkflowTracePanel trace={detail.workflow_trace} mode="detail" defaultOpen />}
      </div>}</AdminTechnicalDetails>
      {!detail.output && !detail.error && (!detail.workflow_trace || detail.workflow_trace.length === 0) && detail.artifacts.length === 0 ? (
        <div className="text-sm text-muted-foreground">
          当前没有可展示的输出、轨迹或产物。
        </div>
      ) : null}
    </div>
  );
}

// ─── Document Access Audit Tab ──────────────────────────────────────

function DocumentAccessAuditTab() {
  const [items, setItems] = useState<DocumentAccessAuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [sourceKind, setSourceKind] = useState("");
  const [accessType, setAccessType] = useState("");
  const [runId, setRunId] = useState("");
  const [userId, setUserId] = useState("");
  const [sourceId, setSourceId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const pageSize = 30;

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const result = await listDocumentAccessAudits({
        run_id: runId || undefined,
        user_id: userId || undefined,
        source_kind: sourceKind || undefined,
        source_id: sourceId || undefined,
        access_type: (accessType as DocumentAccessAuditItem["access_type"]) || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        page: p,
        page_size: pageSize,
      });
      setItems(result.items ?? []);
      setTotal(result.total ?? 0);
      setPage(result.page ?? p);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载原文访问日志失败");
    } finally {
      setLoading(false);
    }
  }, [accessType, dateFrom, dateTo, page, runId, sourceId, sourceKind, userId]);

  useEffect(() => { void load(1); }, []);

  const accessBadgeVariant: Record<DocumentAccessAuditItem["access_type"], "secondary" | "info" | "outline"> = {
    kb_chunk: "info",
    table_cell_preview: "info",
    meta: "secondary",
    download: "outline",
    case_processing_summary: "secondary",
    page_text: "info",
    page_text_compare: "info",
    section_inspect: "info",
    structured_facts_full: "info",
    case_chunk_inspect: "info",
    audit_trace_download: "outline",
    finding_evidence_anchor: "info",
    finding_span_view: "info",
    finding_cache_hit: "secondary",
  };

  const accessLabel: Record<DocumentAccessAuditItem["access_type"], string> = {
    kb_chunk: "片段预览",
    table_cell_preview: "单元格预览",
    meta: "元信息",
    download: "原文下载/预览",
    case_processing_summary: "病历拆解概览",
    page_text: "页面文本",
    page_text_compare: "页面文本对比",
    section_inspect: "段落检查",
    structured_facts_full: "结构化事实",
    case_chunk_inspect: "病历片段检查",
    audit_trace_download: "审计轨迹下载",
    finding_evidence_anchor: "证据锚点",
    finding_span_view: "证据原文定位",
    finding_cache_hit: "证据缓存命中",
  };

  return (
    <div className="space-y-4" data-testid="document-access-audit-tab">
      <div className="flex flex-wrap gap-2 items-end">
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">来源</label>
          <Select value={sourceKind || ALL} onValueChange={(v) => setSourceKind(v === ALL ? "" : v)}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              <SelectItem value="kb">知识文档</SelectItem>
              <SelectItem value="case">病历原件</SelectItem>
              <SelectItem value="table_cell">表格单元格</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">访问类型</label>
          <Select value={accessType || ALL} onValueChange={(v) => setAccessType(v === ALL ? "" : v)}>
            <SelectTrigger className="w-36"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              <SelectItem value="kb_chunk">片段预览</SelectItem>
              <SelectItem value="table_cell_preview">单元格预览</SelectItem>
              <SelectItem value="meta">元信息</SelectItem>
              <SelectItem value="download">原文下载/预览</SelectItem>
              <SelectItem value="case_processing_summary">病历拆解概览</SelectItem>
              <SelectItem value="page_text">页面文本</SelectItem>
              <SelectItem value="page_text_compare">页面文本对比</SelectItem>
              <SelectItem value="section_inspect">段落检查</SelectItem>
              <SelectItem value="structured_facts_full">结构化事实</SelectItem>
              <SelectItem value="case_chunk_inspect">病历片段检查</SelectItem>
              <SelectItem value="audit_trace_download">审计轨迹下载</SelectItem>
              <SelectItem value="finding_evidence_anchor">证据锚点</SelectItem>
              <SelectItem value="finding_span_view">证据原文定位</SelectItem>
              <SelectItem value="finding_cache_hit">证据缓存命中</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">运行编号</label>
          <Input
            data-testid="document-access-run-id-input"
            placeholder="输入运行编号"
            className="w-40"
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
          />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">用户编号</label>
          <Input placeholder="输入用户编号" className="w-40" value={userId} onChange={(e) => setUserId(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">原文编号</label>
          <Input placeholder="输入原文编号" className="w-40" value={sourceId} onChange={(e) => setSourceId(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">结束日期</label>
          <Input type="date" className="w-40" value={dateTo} onChange={(e) => setDateTo(e.target.value)} />
        </div>
        <Button data-testid="document-access-query-button" size="sm" disabled={loading} onClick={() => void load(1)}>
          {loading && <Loader2 className="mr-1.5 h-3.5 w-3.5 animate-spin" />}查询
        </Button>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => {
            setSourceKind("");
            setAccessType("");
            setRunId("");
            setUserId("");
            setSourceId("");
            setDateFrom("");
            setDateTo("");
          }}
        >
          重置
        </Button>
      </div>

      {loading ? (
        <div className="space-y-3">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table data-testid="document-access-audit-table" className="min-w-[1200px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-[160px]">时间</TableHead>
                  <TableHead className="w-[140px]">访问类型</TableHead>
                  <TableHead className="w-[150px]">原文来源</TableHead>
                  <TableHead className="w-[150px]">运行</TableHead>
                  <TableHead className="w-[160px]">用户</TableHead>
                  <TableHead className="w-[150px]">定位</TableHead>
                  <TableHead className="w-[200px]">详情</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow><TableCell colSpan={7} className="text-center py-8 text-muted-foreground">暂无原文访问记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <TableRow key={row.access_id}>
                    <TableCell className="text-xs tabular-nums">{fmt(row.created_at)}</TableCell>
                    <TableCell>
                      <Badge variant={accessBadgeVariant[row.access_type]}>
                        {accessLabel[row.access_type]}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Badge variant="secondary">
                        {row.source_kind === "kb" ? "知识文档" : row.source_kind === "table_cell" ? "表格单元格" : row.source_kind === "case" ? "病历原件" : "来源未记录"}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <Link href={"/skill-runs/" + encodeURIComponent(row.run_id)} className="text-sm text-primary">查看运行</Link>
                      {row.run_status && <RunResultStatusBadge run={{ status: row.run_status }} />}
                    </TableCell>
                    <TableCell>{row.user_display_name || "未记录"}</TableCell>
                    <TableCell>
                      {row.requested_page_no != null ? "第 " + row.requested_page_no + " 页" : row.access_type === "kb_chunk" ? "片段预览" : "无固定页码"}
                    </TableCell>
                    <TableCell><AdminTechnicalDetails>{() => <p className="break-all">
                      {[row.run_id, row.user_id, row.source_id, row.evidence_id, row.source_chunk_id, row.client_ip, row.user_agent, fmtBytes(row.source_file_size_bytes)].filter(Boolean).join(" · ")}
                    </p>}</AdminTechnicalDetails></TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination page={page} total={total} pageSize={pageSize} onChange={(p) => void load(p)} />
        </>
      )}
    </div>
  );
}

// ─── Page ──────────────────────────────────────────────────────────

export default function AuditsPage(): JSX.Element | null {
  const { user } = useAuth();
  const [tab, setTab] = useState<string | null>(null);
  useEffect(() => {
    const view = new URLSearchParams(window.location.search).get("view");
    setTab(view === "review" || view === "mcp" || view === "document-access" ? view : "general");
  }, []);
  if (user?.role !== "admin") return null;

  return (
    <>
      <Header />
      <Main className="space-y-6">
        <PageHeader title="运行审计" breadcrumbs={[{ label: "管理中心", href: "/platform-config" }]} />
        {tab && <Tabs value={tab} onValueChange={(view) => {
          setTab(view);
          window.history.replaceState(window.history.state, "", "/audits?" + new URLSearchParams({ view }));
        }} className="rounded-lg border border-faint bg-card p-5">
          <TabsList>
            <TabsTrigger value="general">能力运行</TabsTrigger>
            <TabsTrigger data-testid="document-access-tab-trigger" value="document-access">原文访问</TabsTrigger>
            <TabsTrigger value="mcp">工具调用</TabsTrigger>
            <TabsTrigger value="review">历史审查</TabsTrigger>
          </TabsList>
          <TabsContent value="general" className="mt-4"><GeneralTaskAuditTab /></TabsContent>
          <TabsContent value="document-access" className="mt-4"><DocumentAccessAuditTab /></TabsContent>
          <TabsContent value="mcp" className="mt-4"><McpAuditTab /></TabsContent>
          <TabsContent value="review" className="mt-4"><ReviewAuditTab /></TabsContent>
        </Tabs>}
      </Main>
    </>
  );
}
