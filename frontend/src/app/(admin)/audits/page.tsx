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
  McpAuditItem,
  GeneralTaskAuditItem,
  RunStatus,
  SkillItem,
  listAudits,
  listMcpAudits,
  listGeneralTaskAudits,
  listSkills,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

// ─── Helpers ──────────────────────────────────────────────────────

const ALL = "__all__";

function fmt(raw: string | null | undefined): string {
  if (!raw) return "-";
  try {
    const d = new Date(raw);
    if (isNaN(d.getTime())) return raw;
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

function StatusBadge({ value }: { value: string }) {
  const cls: Record<string, string> = {
    success: "bg-green-100 text-green-700",
    ok: "bg-green-100 text-green-700",
    running: "bg-blue-100 text-blue-700",
    queued: "",
    blocked: "bg-amber-100 text-amber-700",
    forbidden: "bg-orange-100 text-orange-700",
    auth_failed: "bg-orange-100 text-orange-700",
    error: "",
    failed: "",
  };
  if (value === "failed" || value === "error") {
    return <Badge variant="destructive">{value}</Badge>;
  }
  return (
    <Badge variant="secondary" className={cls[value] ?? ""}>
      {value}
    </Badge>
  );
}

function EvidenceBar({ rate }: { rate: number | null | undefined }) {
  if (rate === null || rate === undefined) return <span className="text-muted-foreground">-</span>;
  const pct = Math.round(rate * 100);
  const color = pct >= 80 ? "bg-green-500" : pct >= 50 ? "bg-amber-500" : "bg-red-500";
  return (
    <div className="flex items-center gap-2">
      <div className="w-16 h-2 bg-zinc-100 rounded-full overflow-hidden">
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
      <span className="text-xs text-muted-foreground">
        共 {total} 条
      </span>
      <div className="flex items-center gap-2">
        <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onChange(page - 1)}>
          上一页
        </Button>
        <span className="text-sm text-muted-foreground">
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
          <label className="text-xs text-muted-foreground mb-1 block">状态</label>
          <Select value={status || ALL} onValueChange={(v) => setStatus(v === ALL ? "" : v)}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              {["queued", "running", "success", "failed", "blocked"].map((s) => (
                <SelectItem key={s} value={s}>{s}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">Skill</label>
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
          <label className="text-xs text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">结束日期</label>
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
                    <TableRow className="cursor-pointer hover:bg-zinc-50" onClick={() => setExpandedId(expandedId === row.run_id ? null : row.run_id)}>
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
                        <Link href={`/reviews/${row.run_id}`} className="text-primary hover:underline text-xs" onClick={(e) => e.stopPropagation()}>
                          查看
                        </Link>
                      </TableCell>
                    </TableRow>
                    <CollapsibleContent asChild>
                      <TableRow className="bg-zinc-50/50">
                        <TableCell colSpan={9}>
                          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 py-2 text-xs">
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
          <label className="text-xs text-muted-foreground mb-1 block">状态</label>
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
          <label className="text-xs text-muted-foreground mb-1 block">工具名</label>
          <Input placeholder="如 create_review" className="w-44" value={toolName} onChange={(e) => setToolName(e.target.value)} />
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">结束日期</label>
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

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-2 items-end">
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">状态</label>
          <Select value={status || ALL} onValueChange={(v) => setStatus(v === ALL ? "" : v)}>
            <SelectTrigger className="w-32"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL}>全部</SelectItem>
              {["queued", "running", "success", "failed"].map((s) => (
                <SelectItem key={s} value={s}>{s}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">开始日期</label>
          <Input type="date" className="w-40" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} />
        </div>
        <div>
          <label className="text-xs text-muted-foreground mb-1 block">结束日期</label>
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
            <Table>
              <TableHeader>
                <TableRow>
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
                  <TableRow><TableCell colSpan={7} className="text-center py-8 text-muted-foreground">暂无通用任务记录</TableCell></TableRow>
                ) : items.map((row) => (
                  <TableRow key={row.run_id}>
                    <TableCell className="font-mono text-xs" title={row.run_id}>{shortId(row.run_id)}</TableCell>
                    <TableCell><StatusBadge value={row.status} /></TableCell>
                    <TableCell className="text-xs">{row.skill_name || shortId(row.skill_id)}</TableCell>
                    <TableCell>
                      <Badge variant="outline" className="text-[10px]">{row.runtime_mode || "default"}</Badge>
                    </TableCell>
                    <TableCell className="text-xs tabular-nums">{row.duration_ms != null ? `${(row.duration_ms / 1000).toFixed(1)}s` : "-"}</TableCell>
                    <TableCell className="text-xs text-red-600 max-w-[180px] truncate" title={row.error_text || ""}>{row.error_text || "-"}</TableCell>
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

// ─── Page ──────────────────────────────────────────────────────────

export default function AuditsPage(): JSX.Element {
  return (
    <>
      <Header breadcrumbs={[{ label: "管理" }, { label: "运行审计" }]} />
      <Main>
        <Card>
          <CardHeader>
            <CardTitle>运行审计</CardTitle>
          </CardHeader>
          <CardContent>
            <Tabs defaultValue="review">
              <TabsList>
                <TabsTrigger value="review">医学审查</TabsTrigger>
                <TabsTrigger value="general">通用任务</TabsTrigger>
                <TabsTrigger value="mcp">MCP 调用</TabsTrigger>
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
            </Tabs>
          </CardContent>
        </Card>
      </Main>
    </>
  );
}
