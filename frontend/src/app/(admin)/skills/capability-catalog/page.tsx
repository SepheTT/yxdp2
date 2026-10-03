"use client";

import Link from "next/link";
import { RuntimeCapabilityCatalogSection } from "@/components/skill-studio/RuntimeCapabilityCatalogSection";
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
import { listSkillNormalizerCapabilities } from "@/lib/api/skill_normalizer";
import type { SkillNormalizerCapabilityCatalogEntry } from "../nl-author/types";

type MethodFilter = "all" | string;

const METHOD_LABELS: Record<string, string> = {
  chart_qc_case_review: "病历质控",
  medication_analysis_case_review: "用药点评",
  stroke_medication_review: "脑卒中用药点评",
  followup_plan: "随访计划",
  insurance_appeal: "医保申诉",
};

const VALIDATION_STATUS_COPY: Record<string, { label: string; variant: "success" | "warning" | "secondary" }> = {
  ready: { label: "已登记", variant: "success" },
  warning: { label: "需关注", variant: "warning" },
};

function validationBadge(entry: SkillNormalizerCapabilityCatalogEntry) {
  const status = entry.validation_status ?? "ready";
  const copy = VALIDATION_STATUS_COPY[status] ?? { label: status, variant: "secondary" as const };
  return <Badge variant={copy.variant}>{copy.label}</Badge>;
}

function formatList(values: string[]): string {
  return values.length ? values.join(", ") : "-";
}

function methodLabel(methodType: string): string {
  return METHOD_LABELS[methodType] ?? methodType;
}

function matchesQuery(entry: SkillNormalizerCapabilityCatalogEntry, query: string): boolean {
  const normalized = query.trim().toLowerCase();
  if (!normalized) return true;
  return [
    entry.capability_id,
    entry.display_name,
    entry.runtime_step,
    entry.evidence_behavior,
    entry.weak_model_notes,
    ...entry.inputs,
    ...entry.outputs,
    ...entry.applicable_method_types,
  ].some((item) => String(item ?? "").toLowerCase().includes(normalized));
}

export default function CapabilityCatalogGovernancePage() {
  const [capabilities, setCapabilities] = useState<SkillNormalizerCapabilityCatalogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [methodFilter, setMethodFilter] = useState<MethodFilter>("all");
  const [llmOnly, setLlmOnly] = useState(false);
  const [issuesOnly, setIssuesOnly] = useState(false);

  async function load() {
    setLoading(true);
    try {
      setCapabilities(await listSkillNormalizerCapabilities());
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载能力目录失败");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  const methodTypes = useMemo(() => {
    return Array.from(new Set(capabilities.flatMap((entry) => entry.applicable_method_types))).sort();
  }, [capabilities]);

  const filteredCapabilities = useMemo(() => {
    return capabilities.filter((entry) => {
      if (!matchesQuery(entry, query)) return false;
      if (methodFilter !== "all" && !entry.applicable_method_types.includes(methodFilter)) return false;
      if (llmOnly && !entry.uses_llm) return false;
      if (issuesOnly && !(entry.validation_issues?.length)) return false;
      return true;
    });
  }, [capabilities, issuesOnly, llmOnly, methodFilter, query]);

  const summary = useMemo(() => {
    const usesLlm = capabilities.filter((entry) => entry.uses_llm).length;
    const chartOnly = capabilities.filter((entry) => entry.applicable_method_types.length === 1 && entry.applicable_method_types[0] === "chart_qc_case_review").length;
    const hybridOnly = capabilities.filter((entry) => entry.applicable_method_types.length === 1 && entry.applicable_method_types[0] === "insurance_appeal").length;
    const validationIssues = capabilities.reduce((total, entry) => total + (entry.validation_issues?.length ?? 0), 0);
    return { usesLlm, chartOnly, hybridOnly, validationIssues };
  }, [capabilities]);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "能力目录治理" }]} />
      <Main>
        <div className="flex flex-col gap-6">
          <RuntimeCapabilityCatalogSection />
          <PageSectionCard
            title="历史能力 · 临床方法能力链"
            description="历史能力，仅供兼容与审计查阅；当前平台能力以本页上方统一清单为准。"
            action={(
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="outline" size="sm">
                  <Link href="/skills/type-registry">
                    类型注册表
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
                <div className="text-badge text-muted-foreground">已登记能力</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{capabilities.length}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">使用模型</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.usesLlm}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">病历质控专属</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.chartOnly}</div>
              </div>
              <div className="rounded-md border border-border bg-secondary/40 px-4 py-3">
                <div className="text-badge text-muted-foreground">目录校验问题</div>
                <div className="mt-1 text-2xl font-semibold text-foreground">{summary.validationIssues}</div>
              </div>
            </div>
            <div className="border-t border-border px-6 py-3 text-sm text-muted-foreground">
              复合方法专属能力：{summary.hybridOnly}
            </div>
          </PageSectionCard>

          <PageSectionCard
            title="能力矩阵"
            description="按能力审计 runtime step、适用方法类型、证据行为和弱模型风险说明；普通作者界面仍只看到方法就绪度。"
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
                    placeholder="能力、runtime step、输入输出或方法类型"
                  />
                </div>
              </div>
              <div className="w-full space-y-1.5 sm:w-[240px]">
                <div className="text-badge text-muted-foreground">适用方法</div>
                <Select value={methodFilter} onValueChange={(value) => setMethodFilter(value)}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部</SelectItem>
                    {methodTypes.map((methodType) => (
                      <SelectItem key={methodType} value={methodType}>{methodLabel(methodType)}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <label className="flex min-h-10 items-center gap-2 rounded-md border border-border px-3 text-sm">
                <Checkbox checked={llmOnly} onCheckedChange={(value) => setLlmOnly(value === true)} />
                使用模型
              </label>
              <label className="flex min-h-10 items-center gap-2 rounded-md border border-border px-3 text-sm">
                <Checkbox checked={issuesOnly} onCheckedChange={(value) => setIssuesOnly(value === true)} />
                仅看校验问题
              </label>
            </div>

            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="min-w-[260px]">能力</TableHead>
                    <TableHead className="min-w-[190px]">运行步骤</TableHead>
                    <TableHead className="min-w-[250px]">适用方法</TableHead>
                    <TableHead className="min-w-[260px]">输入输出</TableHead>
                    <TableHead className="min-w-[280px]">证据与校验</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {filteredCapabilities.map((entry) => (
                    <TableRow key={entry.capability_id}>
                      <TableCell className="align-top">
                        <div className="space-y-1">
                          <div className="font-medium text-foreground">{entry.display_name}</div>
                          <div className="font-mono text-xs text-muted-foreground">{entry.capability_id}</div>
                          <div className="flex flex-wrap gap-2 pt-1">
                            {entry.uses_llm ? <Badge variant="warning">使用模型</Badge> : <Badge variant="secondary">规则步骤</Badge>}
                            {validationBadge(entry)}
                          </div>
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="font-mono text-xs text-muted-foreground">{entry.runtime_step}</div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="flex flex-wrap gap-2">
                          {entry.applicable_method_types.map((methodType) => (
                            <Badge key={methodType} variant="outline" className="gap-1.5">
                              {methodLabel(methodType)}
                              <span className="font-mono text-[10px] opacity-70">{methodType}</span>
                            </Badge>
                          ))}
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="space-y-1 text-xs text-muted-foreground">
                          <div>输入：<span className="font-mono">{formatList(entry.inputs)}</span></div>
                          <div>输出：<span className="font-mono">{formatList(entry.outputs)}</span></div>
                        </div>
                      </TableCell>
                      <TableCell className="align-top">
                        <div className="space-y-2 text-xs text-muted-foreground">
                          <div>证据行为：<span className="font-mono">{entry.evidence_behavior}</span></div>
                          <div>{entry.weak_model_notes}</div>
                          {entry.validation_issues?.length ? (
                            <div className="rounded-md border border-warning-border bg-warning-bg px-2 py-1 text-warning-fg">
                              {entry.validation_issues.join("；")}
                            </div>
                          ) : (
                            <div className="flex items-center gap-1 text-success-fg">
                              <ShieldCheck className="size-3.5" />
                              目录校验通过
                            </div>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  ))}
                  {filteredCapabilities.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={5} className="h-28 text-center text-sm text-muted-foreground">
                        当前筛选条件下没有能力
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
