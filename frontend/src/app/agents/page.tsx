"use client";

import Link from "next/link";
import { FormEvent, useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Bot, Briefcase, ChevronLeft, ChevronRight, Plus, Search, Store } from "lucide-react";

import {
  type AgentCatalogFilter,
  type AgentCatalogItem,
  type AgentCatalogList,
  type AgentProductCategory,
  getFeatureFlagsResult,
  listAgentCatalog,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import {
  agentCategoryLabel,
  agentDistributionLabel,
  agentInputSummary,
  agentOutputSummary,
  agentUseModeLabel,
  hasActiveAgentCatalogFilters,
  isAgentCatalogDisabledError,
} from "@/lib/agent-catalog-presenter";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

const FILTERS: Array<{ value: AgentCatalogFilter; label: string }> = [
  { value: "all", label: "全部" },
  { value: "created", label: "我创建的" },
  { value: "installed", label: "已安装" },
  { value: "system", label: "全院可用" },
];

const CATEGORIES: Array<{ value: AgentProductCategory | "all"; label: string }> = [
  { value: "all", label: "全部分类" },
  { value: "medication_review", label: "用药点评" },
  { value: "clinical_quality", label: "医疗质量" },
  { value: "knowledge_assistance", label: "知识辅助" },
  { value: "content_creation", label: "内容创作" },
  { value: "data_analysis", label: "数据分析" },
  { value: "workflow_automation", label: "流程自动化" },
  { value: "general_productivity", label: "通用效率" },
  { value: "other", label: "其他" },
];

function AgentCard({ item }: { item: AgentCatalogItem }) {
  const profile = item.profile;
  const tags = profile.tags ?? [];
  return (
    <Card className="flex min-h-[280px] flex-col overflow-hidden rounded-md border-border bg-surface shadow-sm transition-colors hover:border-border-loud hover:bg-surface-raised">
      <CardHeader className="space-y-3 pb-3">
        <div className="flex items-start justify-between gap-3">
          <div className="flex size-10 shrink-0 items-center justify-center rounded-md border border-primary/20 bg-primary/10 text-primary">
            <Bot className="size-5" aria-hidden="true" />
          </div>
          <Badge variant="outline">{agentDistributionLabel(item.distribution_scope)}</Badge>
        </div>
        <div className="space-y-1.5">
          <h2 className="line-clamp-2 text-card-title">{profile.display_name}</h2>
          <p className="line-clamp-3 text-caption leading-5 text-muted-foreground">{profile.short_description}</p>
        </div>
      </CardHeader>
      <CardContent className="flex-1 space-y-3 pt-0">
        <div className="flex flex-wrap gap-1.5">
          <Badge variant="secondary">{agentCategoryLabel(profile.product_category)}</Badge>
          <Badge variant="secondary">{agentUseModeLabel(item.launch_contract)}</Badge>
          {tags.slice(0, 3).map((tag) => <Badge key={tag} variant="outline">{tag}</Badge>)}
          {tags.length > 3 ? <Badge variant="outline">+{tags.length - 3}</Badge> : null}
        </div>
        <dl className="grid gap-2 text-caption">
          <div className="grid grid-cols-[44px_minmax(0,1fr)] gap-2">
            <dt className="text-muted-foreground">输入</dt>
            <dd className="text-foreground">{agentInputSummary(item.launch_contract)}</dd>
          </div>
          <div className="grid grid-cols-[44px_minmax(0,1fr)] gap-2">
            <dt className="text-muted-foreground">产出</dt>
            <dd className="text-foreground">{agentOutputSummary(item)}</dd>
          </div>
        </dl>
      </CardContent>
      <CardFooter className="flex gap-2 border-t border-border-faint bg-surface-raised/50 px-4 py-3">
        {item.availability.can_launch ? (
          <Button asChild className="flex-1">
            <Link href={getSkillPrimaryRunHref(item.agent_key, item.launch_contract)}>开始使用</Link>
          </Button>
        ) : (
          <Badge variant="secondary" className="h-9 flex-1 justify-center">只读，可浏览</Badge>
        )}
        <Button asChild variant="outline">
          <Link href={`/agents/${encodeURIComponent(item.agent_key)}`}>查看详情</Link>
        </Button>
      </CardFooter>
    </Card>
  );
}

export default function AgentsPage() {
  const router = useRouter();
  const { user } = useAuth();
  const [catalogEnabled, setCatalogEnabled] = useState<boolean | null>(null);
  const [marketEnabled, setMarketEnabled] = useState(false);
  const [queryInput, setQueryInput] = useState("");
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<AgentCatalogFilter>("all");
  const [category, setCategory] = useState<AgentProductCategory | "all">("all");
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<AgentCatalogList | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((flagsResult) => {
      if (!active) return;
      const enabled = flagsResult.flags.agent_catalog_v1;
      setCatalogEnabled(enabled);
      setMarketEnabled(flagsResult.flags.skill_market);
      if (!enabled) router.replace("/my-skills");
    });
    return () => { active = false; };
  }, [router]);

  const load = useCallback(async () => {
    if (!catalogEnabled) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listAgentCatalog({
        q: query || undefined,
        category: category === "all" ? undefined : category,
        filter,
        page,
        page_size: 24,
      });
      setResult(data);
    } catch (loadError) {
      if (isAgentCatalogDisabledError(loadError)) {
        setCatalogEnabled(null);
        router.replace("/my-skills");
        return;
      }
      setResult(null);
      setError("智能体目录暂时无法加载，请稍后重试。");
    } finally {
      setLoading(false);
    }
  }, [catalogEnabled, category, filter, page, query, router]);

  useEffect(() => { void load(); }, [load, reloadKey]);

  function applySearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPage(1);
    setQuery(queryInput.trim());
  }

  function clearFilters() {
    setQueryInput("");
    setQuery("");
    setCategory("all");
    setFilter("all");
    setPage(1);
  }

  if (catalogEnabled !== true) {
    return <div className="flex min-h-[50vh] items-center justify-center"><Skeleton className="h-8 w-48" /></div>;
  }

  const totalPages = Math.max(1, Math.ceil((result?.total ?? 0) / (result?.page_size ?? 24)));
  const canCreate = user?.role === "member" || user?.role === "admin";
  const hasActiveFilters = hasActiveAgentCatalogFilters({ query, category, filter });

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "首页", href: "/" }, { label: "智能体" }]} />
      <Main>
        <section className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
          <div>
            <h1 className="text-page-title">智能体</h1>
            <p className="mt-1 max-w-2xl text-body text-muted-foreground">选择一个经过产品展示和运行门禁验证的业务能力开始工作。</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {canCreate ? <Button asChild variant="outline"><Link href="/my-skills"><Briefcase className="size-4" />我的能力</Link></Button> : null}
            {marketEnabled && canCreate ? <Button asChild variant="outline"><Link href="/market"><Store className="size-4" />应用广场</Link></Button> : null}
            {canCreate ? <Button asChild><Link href="/skill-studio/ai-create"><Plus className="size-4" />创建智能体</Link></Button> : null}
          </div>
        </section>

        <section aria-label="智能体筛选" className="rounded-md border border-border bg-surface p-3 shadow-sm">
          <form onSubmit={applySearch} className="grid gap-3 lg:grid-cols-[minmax(240px,1fr)_180px_180px_auto]">
            <div className="relative">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
              <Input value={queryInput} onChange={(event) => setQueryInput(event.target.value)} className="pl-9" placeholder="搜索名称、场景或标签" aria-label="搜索智能体" />
            </div>
            <Select value={category} onValueChange={(value) => { setCategory(value as AgentProductCategory | "all"); setPage(1); }}>
              <SelectTrigger aria-label="按分类筛选"><SelectValue /></SelectTrigger>
              <SelectContent>{CATEGORIES.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
            </Select>
            <Select value={filter} onValueChange={(value) => { setFilter(value as AgentCatalogFilter); setPage(1); }}>
              <SelectTrigger aria-label="按关系筛选"><SelectValue /></SelectTrigger>
              <SelectContent>{FILTERS.map((item) => <SelectItem key={item.value} value={item.value}>{item.label}</SelectItem>)}</SelectContent>
            </Select>
            <Button type="submit">搜索</Button>
          </form>
        </section>

        {error ? (
          <Alert variant="destructive">
            <AlertDescription className="flex flex-wrap items-center justify-between gap-3">
              <span>{error}</span><Button size="sm" variant="outline" onClick={() => setReloadKey((value) => value + 1)}>重新加载</Button>
            </AlertDescription>
          </Alert>
        ) : loading ? (
          <section aria-label="正在加载智能体" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
            {Array.from({ length: 6 }).map((_, index) => <Skeleton key={index} className="h-[280px] rounded-md" />)}
          </section>
        ) : result && result.items.length > 0 ? (
          <>
            <div className="flex items-center justify-between text-caption text-muted-foreground"><span>共 {result.total} 个可使用智能体</span><span>第 {result.page} / {totalPages} 页</span></div>
            <section aria-label="可使用智能体" className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
              {result.items.map((item) => <AgentCard key={item.agent_key} item={item} />)}
            </section>
            {totalPages > 1 ? (
              <nav aria-label="智能体目录分页" className="flex items-center justify-center gap-2">
                <Button variant="outline" disabled={page <= 1} onClick={() => setPage((value) => Math.max(1, value - 1))}><ChevronLeft className="size-4" />上一页</Button>
                <Button variant="outline" disabled={page >= totalPages} onClick={() => setPage((value) => Math.min(totalPages, value + 1))}>下一页<ChevronRight className="size-4" /></Button>
              </nav>
            ) : null}
          </>
        ) : (
          <section className="rounded-md border border-border bg-surface">
            {hasActiveFilters ? (
              <EmptyState
                icon={<Search />}
                title="没有符合条件的智能体"
                description="调整搜索词或筛选条件后重试。"
                action={<Button variant="outline" onClick={clearFilters}>清除筛选</Button>}
              />
            ) : (
              <EmptyState icon={<Bot />} title="暂时没有可使用的智能体" description="只有完成产品展示、发布和运行门禁验证的能力才会出现在这里。" action={canCreate ? <Button asChild variant="outline"><Link href="/skill-studio/ai-create">创建智能体能力</Link></Button> : undefined} />
            )}
          </section>
        )}
      </Main>
    </>
  );
}
