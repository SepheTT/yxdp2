"use client";

import { useEffect, useState, useCallback } from "react";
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
  SkillItem,
  getGeneralTask,
  listAudits,
  listDocumentAccessAudits,
  listMcpAudits,
  listGeneralTaskAudits,
  listSkills,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import {
  getSkillRunStatusMeta,
  isKnownSkillRunStatus,
  SKILL_RUN_STATUS_OPTIONS,
} from "@/components/skill-run/skillRunStatus";

// ─── Helpers ──────────────────────────────────────────────────────

const ALL = "__all__";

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
      {value}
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

function ReviewAuditTab() {
  const [items, setItems] = useState<AuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("");
  const [skillId, setSkillId] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const pageSize = 30;

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const [auditResult, skillResult] = await Promise.all([
        listAudits({ status: (status as RunStatus) || undefined, skill_id: skillId || undefined, date_from: dateFrom || undefined, date_to: dateTo || undefined, page: p, page_size: pageSize }),
        listSkills(),
      ]);
      // Defensive: handle both paginated {items,total} and legacy array response
      if (Array.isArray(auditResult)) {
        setItems(auditResult);
        setTotal(auditResult.length);
      } else {
        setItems(auditResult.items ?? []);
        setTotal(auditResult.total ?? 0);
        setPage(auditResult.page ?? p);
      }
      setSkills(skillResult);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [status, skillId, dateFrom, dateTo, page]);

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
              {SKILL_RUN_STATUS_OPTIONS.map((statusOption) => (
                <SelectItem key={statusOption.value} value={statusOption.value}>
                  {statusOption.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">Skill</label>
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
                <TableHead className="w-[100px]">运行 ID</TableHead>
                <TableHead className="w-[90px]">状态</TableHead>
                <TableHead className="w-[140px]">模型</TableHead>
                <TableHead className="w-[80px]">发现数</TableHead>
                <TableHead className="w-[140px]">证据链接率</TableHead>
                <TableHead className="w-[80px]">信息不足</TableHead>
                <TableHead className="w-[160px]">开始时间</TableHead>
                <TableHead className="w-[60px]">详情</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {items.length === 0 ? (
                <TableRow><TableCell colSpan={9} className="text-center py-8 text-muted-foreground">暂无审计记录</TableCell></TableRow>
              ) : items.map((row) => (
                <Collapsible key={row.run_id} asChild open={expandedId === row.run_id} onOpenChange={(open) => setExpandedId(open ? row.run_id : null)}>
                  <>
                    <TableRow className="cursor-pointer hover:bg-secondary" onClick={() => setExpandedId(expandedId === row.run_id ? null : row.run_id)}>
                      <TableCell>
                        <CollapsibleTrigger asChild>
                          <ChevronRight className={`h-4 w-4 text-muted-foreground transition-transform ${expandedId === row.run_id ? "rotate-90" : ""}`} />
                        </CollapsibleTrigger>
                      </TableCell>
                      <TableCell className="font-mono text-xs" title={row.run_id}>{shortId(row.run_id)}</TableCell>
                      <TableCell><StatusBadge value={row.status} /></TableCell>
                      <TableCell className="text-xs">{row.model_name || "-"}</TableCell>
                      <TableCell>{row.finding_count ?? "-"}</TableCell>
                      <TableCell><EvidenceBar rate={row.evidence_link_rate} /></TableCell>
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
                        <TableCell colSpan={9}>
                          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 py-2 text-badge">
                            <div><span className="text-muted-foreground">病例 ID：</span><span className="font-mono" title={row.case_id}>{shortId(row.case_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">技能版本：</span>{Array.isArray(row.skill_version) ? row.skill_version.join(", ") : "-"}</div>
                            <div><span className="text-muted-foreground">知识库快照：</span><span className="font-mono">{shortId(row.kb_snapshot_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">提示词哈希：</span><span className="font-mono">{shortId(row.prompt_hash, 16)}</span></div>
                            <div><span className="text-muted-foreground">追踪 ID：</span><span className="font-mono">{shortId(row.retrieval_trace_id, 12)}</span></div>
                            <div><span className="text-muted-foreground">追踪条数：</span>{row.retrieval_trace_count ?? "-"}</div>
                            <div><span className="text-muted-foreground">错误类型：</span>{row.error_type || "-"}</div>
                            <div><span className="text-muted-foreground">结束时间：</span>{fmt(row.ended_at)}</div>
                          </div>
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
                <SelectItem key={s} value={s}>{s}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">工具名</label>
          <Input placeholder="如 create_review" className="w-44" value={toolName} onChange={(e) => setToolName(e.target.value)} />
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
                  <TableHead className="w-[130px]">工具</TableHead>
                  <TableHead className="w-[90px]">状态</TableHead>
                  <TableHead className="w-[100px]">来源技能</TableHead>
                  <TableHead className="w-[90px]">平台</TableHead>
                  <TableHead className="w-[100px]">用户</TableHead>
                  <TableHead className="w-[100px]">错误码</TableHead>
                  <TableHead className="w-[80px]">耗时</TableHead>
                  <TableHead className="w-[160px]">时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow><TableCell colSpan={8} className="text-center py-8 text-muted-foreground">暂无 MCP 审计记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <TableRow key={row.audit_id}>
                    <TableCell className="font-mono text-xs">{row.mcp_tool_name}</TableCell>
                    <TableCell><StatusBadge value={row.result_status} /></TableCell>
                    <TableCell className="text-xs">{row.source_skill || "-"}</TableCell>
                    <TableCell className="text-xs">{row.im_platform}</TableCell>
                    <TableCell className="text-xs font-mono" title={row.im_user_id}>{shortId(row.im_user_id)}</TableCell>
                    <TableCell className="text-xs">{row.error_code || "-"}</TableCell>
                    <TableCell className="text-xs tabular-nums">{row.duration_ms != null ? `${row.duration_ms}ms` : "-"}</TableCell>
                    <TableCell className="text-xs tabular-nums">{fmt(row.created_at)}</TableCell>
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

function GeneralTaskAuditTab() {
  const [items, setItems] = useState<GeneralTaskAuditItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [status, setStatus] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, {
    loaded: boolean;
    loading: boolean;
    error: string | null;
    detail: GeneralTaskDetail | null;
  }>>({});
  const pageSize = 30;

  const load = useCallback(async (p = page) => {
    setLoading(true);
    try {
      const result = await listGeneralTaskAudits({
        status: status || undefined,
        date_from: dateFrom || undefined,
        date_to: dateTo || undefined,
        page: p,
        page_size: pageSize,
      });
      setItems(result.items ?? []);
      setTotal(result.total ?? 0);
      setPage(result.page ?? p);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "加载通用任务审计失败");
    } finally {
      setLoading(false);
    }
  }, [status, dateFrom, dateTo, page]);

  useEffect(() => { void load(1); }, []);

  const onExpandRun = useCallback(async (runId: string) => {
    let shouldFetch = true;
    setDetails((prev) => {
      const cached = prev[runId];
      if (cached?.loaded || cached?.loading) {
        shouldFetch = false;
        return prev;
      }
      return {
        ...prev,
        [runId]: {
          loaded: false,
          loading: true,
          error: null,
          detail: null,
        },
      };
    });

    if (!shouldFetch) return;

    try {
      const result = await getGeneralTask(runId);
      setDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: true,
          loading: false,
          error: null,
          detail: result,
        },
      }));
    } catch (err) {
      setDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: false,
          loading: false,
          error: err instanceof Error ? err.message : "加载运行详情失败",
          detail: null,
        },
      }));
    }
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
        <Button variant="ghost" size="sm" onClick={() => { setStatus(""); setDateFrom(""); setDateTo(""); }}>
          重置
        </Button>
      </div>

      {loading ? (
        <div className="space-y-3">{Array.from({ length: 5 }).map((_, i) => <Skeleton key={i} className="h-10 w-full" />)}</div>
      ) : (
        <>
          <div className="overflow-x-auto">
            <Table className="min-w-[980px]">
              <TableHeader>
                <TableRow>
                  <TableHead className="w-8" />
                  <TableHead className="w-[100px]">运行 ID</TableHead>
                  <TableHead className="w-[90px]">状态</TableHead>
                  <TableHead className="w-[150px]">技能</TableHead>
                  <TableHead className="w-[90px]">运行模式</TableHead>
                  <TableHead className="w-[80px]">耗时</TableHead>
                  <TableHead className="w-[180px]">错误信息</TableHead>
                  <TableHead className="w-[160px]">创建时间</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow><TableCell colSpan={8} className="text-center py-8 text-muted-foreground">暂无通用任务记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <Collapsible
                    key={row.run_id}
                    asChild
                    open={expandedId === row.run_id}
                    onOpenChange={(open) => {
                      setExpandedId(open ? row.run_id : null);
                      if (open) void onExpandRun(row.run_id);
                    }}
                  >
                    <>
                      <TableRow
                        className="cursor-pointer hover:bg-secondary"
                        onClick={() => {
                          const nextOpen = expandedId !== row.run_id;
                          setExpandedId(nextOpen ? row.run_id : null);
                          if (nextOpen) void onExpandRun(row.run_id);
                        }}
                      >
                        <TableCell>
                          <CollapsibleTrigger asChild>
                            <ChevronRight className={`h-4 w-4 text-muted-foreground transition-transform ${expandedId === row.run_id ? "rotate-90" : ""}`} />
                          </CollapsibleTrigger>
                        </TableCell>
                        <TableCell className="font-mono text-xs" title={row.run_id}>{shortId(row.run_id)}</TableCell>
                        <TableCell><StatusBadge value={row.status} /></TableCell>
                        <TableCell className="text-xs">{row.skill_name || shortId(row.skill_id)}</TableCell>
                        <TableCell>
                          <Badge variant="outline" className="text-[10px]">{row.runtime_mode || "default"}</Badge>
                        </TableCell>
                        <TableCell className="text-xs tabular-nums">{row.duration_ms != null ? `${(row.duration_ms / 1000).toFixed(1)}s` : "-"}</TableCell>
                        <TableCell className="text-xs text-danger-fg max-w-[180px] truncate" title={row.error_text || ""}>{row.error_text || "-"}</TableCell>
                        <TableCell className="text-xs tabular-nums">{fmt(row.created_at)}</TableCell>
                      </TableRow>
                      <CollapsibleContent asChild>
                        <TableRow className="bg-secondary">
                          <TableCell colSpan={8}>
                            <GeneralTaskAuditDetail detailState={details[row.run_id]} runId={row.run_id} />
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

function GeneralTaskAuditDetail({
  runId,
  detailState,
}: {
  runId: string;
  detailState?: {
    loaded: boolean;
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

  return (
    <div className="space-y-4 py-3">
      <div className="flex flex-wrap items-center gap-2 text-badge text-muted-foreground">
        <Badge variant="outline">Run ID {runId}</Badge>
        {detail.runtime_mode === "workflow" ? <Badge variant="info">Workflow</Badge> : null}
        {detail.runtime_mode === "deep_agent" ? <Badge variant="outline">Deep Agent</Badge> : null}
        {detail.error_stage ? <Badge variant="warning">错误阶段 {detail.error_stage}</Badge> : null}
        <span>开始于 {fmt(detail.started_at || detail.created_at)}</span>
        {detail.ended_at ? <span>结束于 {fmt(detail.ended_at)}</span> : null}
      </div>

      {detail.output ? (
        <div>
          <div className="text-badge text-muted-foreground">输出</div>
          <pre className="mt-2 max-h-[260px] overflow-auto whitespace-pre-wrap rounded-xl bg-background px-4 py-4 text-xs leading-6 text-foreground">
            {detail.output}
          </pre>
        </div>
      ) : null}

      {detail.error ? (
        <div className="rounded-xl border border-danger-border/70 bg-danger-bg/50 px-4 py-4 text-sm text-danger-fg">
          <div className="text-xs font-medium">错误信息</div>
          <pre className="mt-2 whitespace-pre-wrap text-xs leading-6">{detail.error}</pre>
        </div>
      ) : null}

      {detail.workflow_trace && detail.workflow_trace.length > 0 ? (
        <WorkflowTracePanel trace={detail.workflow_trace} mode="detail" defaultOpen />
      ) : null}

      {detail.artifacts.length > 0 ? (
        <div>
          <div className="text-badge text-muted-foreground">产出文件</div>
          <div className="mt-2 flex flex-wrap gap-2">
            {detail.artifacts.map((artifact) => (
              <Badge key={`${artifact.name}-${artifact.path}`} variant="secondary">
                {artifact.name}
              </Badge>
            ))}
          </div>
        </div>
      ) : null}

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
              <SelectItem value="kb">KB</SelectItem>
              <SelectItem value="case">Case</SelectItem>
              <SelectItem value="table_cell">Table Cell</SelectItem>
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
          <label className="text-badge text-muted-foreground mb-1 block">Run ID</label>
          <Input
            data-testid="document-access-run-id-input"
            placeholder="run-..."
            className="w-40"
            value={runId}
            onChange={(e) => setRunId(e.target.value)}
          />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">用户 ID</label>
          <Input placeholder="user-..." className="w-40" value={userId} onChange={(e) => setUserId(e.target.value)} />
        </div>
        <div>
          <label className="text-badge text-muted-foreground mb-1 block">原文 ID</label>
          <Input placeholder="doc/file id" className="w-40" value={sourceId} onChange={(e) => setSourceId(e.target.value)} />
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
                  <TableHead className="w-[150px]">来源</TableHead>
                  <TableHead className="w-[260px]">原文</TableHead>
                  <TableHead className="w-[150px]">运行</TableHead>
                  <TableHead className="w-[160px]">用户</TableHead>
                  <TableHead className="w-[150px]">定位</TableHead>
                  <TableHead className="w-[200px]">客户端</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {items.length === 0 ? (
                  <TableRow><TableCell colSpan={8} className="text-center py-8 text-muted-foreground">暂无原文访问记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <TableRow key={row.access_id}>
                    <TableCell className="text-xs tabular-nums">{fmt(row.created_at)}</TableCell>
                    <TableCell>
                      <Badge variant={accessBadgeVariant[row.access_type]}>
                        {accessLabel[row.access_type]}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <Badge variant={row.source_kind === "kb" ? "info" : row.source_kind === "table_cell" ? "success" : "secondary"}>
                          {row.source_kind === "kb" ? "KB 文档" : row.source_kind === "table_cell" ? "表格单元格" : "Case 文档"}
                        </Badge>
                        <div className="font-mono text-[11px] text-muted-foreground" title={row.evidence_id || ""}>
                          evidence {shortId(row.evidence_id, 12)}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <div className="text-sm font-medium text-foreground">{row.source_name || "-"}</div>
                        <div className="font-mono text-[11px] text-muted-foreground" title={row.source_id}>
                          {row.source_id}
                        </div>
                        <div className="text-[11px] text-muted-foreground">
                          大小 {fmtBytes(row.source_file_size_bytes)}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <Link href={`/skill-runs/${row.run_id}`} className="font-mono text-xs text-primary hover:underline" title={row.run_id}>
                          {shortId(row.run_id, 12)}
                        </Link>
                        {row.run_status ? <StatusBadge value={row.run_status} /> : null}
                        <div className="text-[11px] text-muted-foreground" title={row.case_id || ""}>
                          case {shortId(row.case_id, 12)}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <div className="text-sm text-foreground">{row.user_display_name || "-"}</div>
                        <div className="font-mono text-[11px] text-muted-foreground" title={row.user_id}>
                          {row.user_id}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1 text-xs text-muted-foreground">
                        <div>
                          {row.requested_page_no != null
                            ? `页码 ${row.requested_page_no}`
                            : row.access_type === "kb_chunk"
                              ? "片段预览"
                              : "无固定页码"}
                        </div>
                        <div className="font-mono" title={row.source_chunk_id || ""}>
                          chunk {shortId(row.source_chunk_id, 12)}
                        </div>
                      </div>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1 text-xs text-muted-foreground">
                        <div>{row.client_ip || "-"}</div>
                        <div className="max-w-[190px] truncate" title={row.user_agent || ""}>
                          {row.user_agent || "-"}
                        </div>
                      </div>
                    </TableCell>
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

export default function AuditsPage(): JSX.Element {
  return (
    <>
      <Header breadcrumbs={[{ label: "管理" }, { label: "运行审计" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Audit Center</Badge>
              <div className="space-y-2">
                <h1 className="text-section-heading text-foreground">运行审计</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  集中查看技能分析、通用任务、MCP 调用和原文访问记录。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">技能分析 / 通用任务 / MCP / 原文访问四类日志统一查看</Badge>
                <Badge variant="secondary" className="bg-background/80">支持日期、状态、技能、工具名与原文来源筛选</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge tracking-wide text-muted-foreground">技能分析</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">Evidence Audit</div>
                <div className="mt-1 text-badge text-muted-foreground">支持证据链接率、发现数和展开元数据。</div>
              </div>
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge tracking-wide text-muted-foreground">通用任务</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">Task Trace</div>
                <div className="mt-1 text-badge text-muted-foreground">查看运行模式、耗时和错误摘要。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-badge tracking-wide text-muted-foreground">MCP 调用</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">Tool Access</div>
                <div className="mt-1 text-badge text-muted-foreground">观察工具调用状态、来源技能和平台信息。</div>
              </div>
              <div className="rounded-2xl border border-info-border/60 bg-info-bg/60 px-4 py-4 shadow-sm">
                <div className="text-badge tracking-wide text-muted-foreground">原文访问</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">Document Access</div>
                <div className="mt-1 text-badge text-muted-foreground">追踪谁在什么时间查看了哪份 KB 或 case 原文。</div>
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="审计视图"
          description="按运行类型切换不同审计表格，并查看各类任务与原文访问的详细记录。"
        >
          <div className="px-6 py-5">
            <Tabs defaultValue="review">
              <TabsList>
                <TabsTrigger value="review">技能分析</TabsTrigger>
                <TabsTrigger value="general">通用任务</TabsTrigger>
                <TabsTrigger value="mcp">MCP 调用</TabsTrigger>
                <TabsTrigger data-testid="document-access-tab-trigger" value="document-access">原文访问</TabsTrigger>
              </TabsList>
              <TabsContent value="review" className="mt-4">
                <ReviewAuditTab />
              </TabsContent>
              <TabsContent value="general" className="mt-4">
                <GeneralTaskAuditTab />
              </TabsContent>
              <TabsContent value="mcp" className="mt-4">
                <McpAuditTab />
              </TabsContent>
              <TabsContent value="document-access" className="mt-4">
                <DocumentAccessAuditTab />
              </TabsContent>
            </Tabs>
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
