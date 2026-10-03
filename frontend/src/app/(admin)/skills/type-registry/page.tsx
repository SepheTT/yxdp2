"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, RefreshCw, Search, ShieldCheck } from "lucide-react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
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
import { listSkillNormalizerMethodTypes } from "@/lib/api/skill_normalizer";
import type { SkillNormalizerMethodTypeRegistryEntry } from "../nl-author/types";

type SupportFilter = "all" | SkillNormalizerMethodTypeRegistryEntry["support_status"];
type PublishGateFilter = "all" | SkillNormalizerMethodTypeRegistryEntry["publish_gate"];

const SUPPORT_STATUS_COPY: Record<string, { label: string; variant: "success" | "info" | "warning" | "secondary" }> = {
  existing_supported: { label: "既有稳定路径", variant: "success" },
  v2_mvp_supported: { label: "当前已支持", variant: "info" },
  draft_only: { label: "仅草稿", variant: "secondary" },
  planned: { label: "已规划", variant: "warning" },
  planned_hybrid: { label: "复合方法已规划", variant: "warning" },
  candidate: { label: "候选类型", variant: "warning" },
};

const PUBLISH_GATE_COPY: Record<string, { label: string; variant: "success" | "warning" | "secondary" }> = {
  existing_gate: { label: "既有门禁", variant: "success" },
  after_dryrun: { label: "试跑后发布", variant: "warning" },
  never: { label: "不开放发布", variant: "secondary" },
};

const BLOCK_REASON_COPY: Record<string, string> = {
  awaiting_dryrun: "等待试跑判定",
  method_type_not_confirmed: "方法类型待确认",
  type_not_publishable: "当前类型不可发布",
  assertion_failed: "试跑判定未通过",
};

function supportBadge(entry: SkillNormalizerMethodTypeRegistryEntry) {
  const copy = SUPPORT_STATUS_COPY[entry.support_status] ?? { label: entry.support_status, variant: "secondary" as const };
  return <Badge variant={copy.variant}>{copy.label}</Badge>;
}

function gateBadge(entry: SkillNormalizerMethodTypeRegistryEntry) {
  const copy = PUBLISH_GATE_COPY[entry.publish_gate] ?? { label: entry.publish_gate, variant: "secondary" as const };
  return <Badge variant={copy.variant}>{copy.label}</Badge>;
}

function boolBadge(value: boolean | undefined, label: string) {
  return value ? <Badge variant="success">{label}</Badge> : <Badge variant="secondary">未启用</Badge>;
}

function rawValue(value: string | null | undefined): string {
  return value && value.trim() ? value : "-";
}

function matchesQuery(entry: SkillNormalizerMethodTypeRegistryEntry, query: string): boolean {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return true;
  return [
    entry.review_type,
    entry.label,
    entry.method_type,
    entry.method_type_label,
    entry.domain_variant,
    entry.domain_variant_label,
    entry.capability_type,
    entry.facts_contract_id,
    entry.phase,
  ].some((item) => String(item ?? "").toLowerCase().includes(normalized));
}

export default function TypeRegistryGovernancePage() {
  const [entries, setEntries] = useState<SkillNormalizerMethodTypeRegistryEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [supportFilter, setSupportFilter] = useState<SupportFilter>("all");
  const [publishGateFilter, setPublishGateFilter] = useState<PublishGateFilter>("all");
  const [persistOnly, setPersistOnly] = useState(false);
  const [assertionOnly, setAssertionOnly] = useState(false);

  async function load() {
    setLoading(true);
    try {
      setEntries(await listSkillNormalizerMethodTypes());
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载类型注册表失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const filteredEntries = useMemo(() => {
    return entries.filter((entry) => {
      if (!matchesQuery(entry, query)) return false;
      if (supportFilter !== "all" && entry.support_status !== supportFilter) return false;
      if (publishGateFilter !== "all" && entry.publish_gate !== publishGateFilter) return false;
      if (persistOnly && !entry.nl_authoring_persist_supported) return false;
      if (assertionOnly && !entry.method_run_assertion_required) return false;
      return true;
    });
  }, [assertionOnly, entries, persistOnly, publishGateFilter, query, supportFilter]);

  const summary = useMemo(() => {
    const publishable = entries.filter((entry) => entry.publish_gate !== "never").length;
    const persistable = entries.filter((entry) => entry.nl_authoring_persist_supported).length;
    const assertion = entries.filter((entry) => entry.method_run_assertion_required).length;
    const knowledge = entries.filter((entry) => entry.knowledge_evidence_required).length;
    return { publishable, persistable, assertion, knowledge };
  }, [entries]);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "类型治理" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <PageSectionCard
            title="历史能力 · 临床类型注册表"
            description="历史能力，仅供兼容与审计查阅；当前平台能力请查看统一能力清单。"
            action={(
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href="/skills/capability-catalog">
                    能力目录
                    <ArrowRight className="size-4" />
                  </Link>
                </Button>
                <Button type="button" variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
                  <RefreshCw className={loading ? "size-4 animate-spin" : "size-4"} />
                  刷新
                </Button>
              </div>
            )}
          >
            <div className="grid gap-3 px-6 py-5 sm:grid-cols-2 xl:grid-cols-4">
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">可进入创作草稿</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.persistable}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">可走发布门禁</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.publishable}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">需要试跑判定</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.assertion}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">需要知识证据</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.knowledge}</div>
              </div>
            </div>
          </PageSectionCard>

          <PageSectionCard
            title="历史能力 · 临床门禁矩阵"
            description="按方法类型审计当前注册表状态；普通作者界面不会显示这些原始字段。"
          >
            <div className="flex flex-col gap-3 border-b border-[rgba(226,232,240,0.5)] px-6 py-4 xl:flex-row xl:items-end">
              <div className="min-w-[240px] flex-1 space-y-1.5">
                <div className="text-badge text-muted-foreground">搜索</div>
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    className="pl-9"
                    placeholder="类型、领域、契约或 Phase"
                  />
                </div>
              </div>
              <div className="w-full space-y-1.5 sm:w-[220px]">
                <div className="text-badge text-muted-foreground">支持状态</div>
                <Select value={supportFilter} onValueChange={(value) => setSupportFilter(value as SupportFilter)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部</SelectItem>
                    {Object.entries(SUPPORT_STATUS_COPY).map(([value, copy]) => (
                      <SelectItem key={value} value={value}>{copy.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="w-full space-y-1.5 sm:w-[220px]">
                <div className="text-badge text-muted-foreground">发布门禁</div>
                <Select value={publishGateFilter} onValueChange={(value) => setPublishGateFilter(value as PublishGateFilter)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部</SelectItem>
                    {Object.entries(PUBLISH_GATE_COPY).map(([value, copy]) => (
                      <SelectItem key={value} value={value}>{copy.label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <label className="flex min-h-10 items-center gap-2 rounded-md border border-border px-3 text-sm">
                <Checkbox checked={persistOnly} onCheckedChange={(value) => setPersistOnly(value === true)} />
                可创作草稿
              </label>
              <label className="flex min-h-10 items-center gap-2 rounded-md border border-border px-3 text-sm">
                <Checkbox checked={assertionOnly} onCheckedChange={(value) => setAssertionOnly(value === true)} />
                需试跑判定
              </label>
            </div>

            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="min-w-[260px]">方法类型</TableHead>
                    <TableHead className="min-w-[180px]">支持状态</TableHead>
                    <TableHead className="min-w-[210px]">发布门禁</TableHead>
                    <TableHead className="min-w-[230px]">试跑与证据</TableHead>
                    <TableHead className="min-w-[260px]">契约与能力</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredEntries.map((entry) => (
                    <TableRow key={entry.review_type}>
                      <TableCell className="align-top">
                        <div className="space-y-1">
                          <div className="font-medium text-foreground">{entry.label}</div>
                          <div className="font-mono text-xs text-muted-foreground">{entry.review_type}</div>
                          <div className="text-xs text-muted-foreground">
                            法心：<span className="font-mono">{rawValue(entry.method_type)}</span>
                          </div>
                          {entry.domain_variant ? (
                            <Badge variant="outline">{entry.domain_variant_label ?? entry.domain_variant}</Badge>
                          ) : null}
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="space-y-2">
                          {supportBadge(entry)}
                          <div className="text-xs text-muted-foreground">{entry.phase}</div>
                          <div className="text-xs text-muted-foreground">
                            作者提示：{entry.authoring_hint_allowed ? "允许" : "关闭"}
                          </div>
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="space-y-2">
                          {gateBadge(entry)}
                          <div className="text-xs text-muted-foreground">
                            {entry.publish_blocked_reason
                              ? BLOCK_REASON_COPY[entry.publish_blocked_reason] ?? entry.publish_blocked_reason
                              : "无阻断原因"}
                          </div>
                          <div className="text-xs text-muted-foreground">{entry.next_action.label}</div>
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="flex flex-wrap gap-2">
                          {boolBadge(entry.nl_authoring_persist_supported, "可创作草稿")}
                          {boolBadge(entry.method_run_assertion_required, "试跑判定")}
                          {boolBadge(entry.knowledge_evidence_required, "知识证据")}
                          {entry.hybrid_contract ? <Badge variant="warning">复合契约</Badge> : null}
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="space-y-1 text-xs text-muted-foreground">
                          <div>能力：<span className="font-mono">{entry.capability_type}</span></div>
                          <div>事实契约：<span className="font-mono">{rawValue(entry.facts_contract_id)}</span></div>
                          {entry.hybrid_gate_readiness ? (
                            <div className="flex items-center gap-1 text-warning-fg">
                              <ShieldCheck className="size-3.5" />
                              {entry.hybrid_gate_readiness.status_label}
                            </div>
                          ) : null}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                  {filteredEntries.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={5} className="h-28 text-center text-sm text-muted-foreground">
                        当前筛选条件下没有类型
                      </TableCell>
                    </TableRow>
                  ) : null}
                </TableBody>
              </Table>
            </div>
          </PageSectionCard>
        </div>
      </Main>
    </>
  );
}
