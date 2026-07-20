"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, Bot, Briefcase, CheckCircle2, FileInput, FileOutput, History, Settings2, ShieldCheck } from "lucide-react";

import { type AgentCatalogItem, getAgentCatalogDetail, getFeatureFlagsResult } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { safeCapabilityReturnTo } from "@/lib/capability-route-compat";
import {
  agentCategoryLabel,
  agentDistributionLabel,
  agentInputSummary,
  agentOutputSummary,
  agentUseModeLabel,
  isAgentCatalogDisabledError,
} from "@/lib/agent-catalog-presenter";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

function DetailLoading() {
  return <Main><Skeleton className="h-8 w-56" /><div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(320px,1fr)]"><Skeleton className="h-[520px]" /><Skeleton className="h-[360px]" /></div></Main>;
}

export default function AgentDetailPage() {
  const { skillId } = useParams<{ skillId: string }>();
  const router = useRouter();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const [item, setItem] = useState<AgentCatalogItem | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      let routedToFallback = false;
      const flags = await getFeatureFlagsResult();
      if (!active) return;
      if (!flags.flags.agent_catalog_v1) {
        router.replace("/my-skills?presentation=agent");
        return;
      }
      try {
        const detail = await getAgentCatalogDetail(skillId);
        if (active) setItem(detail);
      } catch (loadError) {
        if (isAgentCatalogDisabledError(loadError)) {
          routedToFallback = true;
          router.replace("/my-skills?presentation=agent");
          return;
        }
        if (active) setError("该智能体当前不可用，可能已下线或不再向你开放。");
      } finally {
        if (active && !routedToFallback) setLoading(false);
      }
    }
    void load();
    return () => { active = false; };
  }, [router, skillId]);

  const returnTo = safeCapabilityReturnTo(searchParams.get("returnTo"));

  if (loading) return <DetailLoading />;
  if (!item || error) {
    return (
      <>
        <Header fixed breadcrumbs={[{ label: "智能体", href: returnTo }, { label: "详情" }]} />
        <Main>
          <Alert variant="destructive"><AlertTitle>无法打开智能体</AlertTitle><AlertDescription>{error || "该智能体当前不可用或你没有浏览权限。"}</AlertDescription></Alert>
          <Button asChild variant="outline"><Link href={returnTo}><ArrowLeft className="size-4" />返回能力中心</Link></Button>
        </Main>
      </>
    );
  }

  const profile = item.profile;
  const contract = item.launch_contract;
  const exportFormats = contract.export_formats ?? [];
  const isAdmin = user?.role === "admin";
  const canManageAbilities = user?.role === "member" || isAdmin;

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "智能体", href: returnTo }, { label: profile.display_name || "详情" }]} />
      <Main>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button asChild variant="ghost" size="sm"><Link href={returnTo}><ArrowLeft className="size-4" />返回能力中心</Link></Button>
          {canManageAbilities ? <Button asChild variant="outline" size="sm"><Link href="/my-skills"><Briefcase className="size-4" />我的能力</Link></Button> : null}
        </div>
        <section className="flex flex-col gap-4 md:flex-row md:items-start md:justify-between">
          <div className="flex min-w-0 gap-4">
            <div className="flex size-12 shrink-0 items-center justify-center rounded-md border border-primary/20 bg-primary/10 text-primary"><Bot className="size-6" /></div>
            <div className="min-w-0">
              <h1 className="text-page-title">{profile.display_name}</h1>
              <p className="mt-2 max-w-3xl text-body leading-6 text-muted-foreground">{profile.short_description}</p>
              <div className="mt-3 flex flex-wrap gap-1.5">
                <Badge variant="secondary">{agentCategoryLabel(profile.product_category)}</Badge>
                <Badge variant="secondary">{agentUseModeLabel(contract)}</Badge>
                {(profile.tags ?? []).map((tag) => <Badge key={tag} variant="outline">{tag}</Badge>)}
              </div>
            </div>
          </div>
        </section>

        <div className="grid items-start gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(320px,1fr)]">
          <div className="space-y-6">
            <Card>
              <CardHeader><h2 className="text-card-title">适用场景</h2></CardHeader>
              <CardContent><ul className="space-y-2 text-body">{(profile.use_cases ?? []).map((useCase) => <li key={useCase} className="flex gap-2"><CheckCircle2 className="mt-0.5 size-4 shrink-0 text-success-fg" /><span>{useCase}</span></li>)}</ul></CardContent>
            </Card>

            <div className="grid gap-4 md:grid-cols-2">
              <Card>
                <CardHeader><h2 className="flex items-center gap-2 text-card-title"><FileInput className="size-4" />输入要求</h2></CardHeader>
                <CardContent className="space-y-2 text-body">
                  <p>{agentInputSummary(contract)}</p>
                  {contract.max_files_per_run ? <p className="text-caption text-muted-foreground">每次最多 {contract.max_files_per_run} 个文件{contract.max_file_size_mb ? `，单个不超过 ${contract.max_file_size_mb} MB` : ""}</p> : null}
                </CardContent>
              </Card>
              <Card>
                <CardHeader><h2 className="flex items-center gap-2 text-card-title"><FileOutput className="size-4" />主要产出</h2></CardHeader>
                <CardContent className="space-y-2 text-body"><p>{agentOutputSummary(item)}</p>{exportFormats.length > 0 ? <p className="text-caption text-muted-foreground">支持导出：{exportFormats.map((format) => format.toUpperCase()).join("、")}</p> : null}</CardContent>
              </Card>
            </div>

            <Card>
              <CardHeader><h2 className="flex items-center gap-2 text-card-title"><ShieldCheck className="size-4" />结果与证据</h2></CardHeader>
              <CardContent className="space-y-3 text-body leading-6">
                <p>结果由当前已发布能力按其运行配置生成；请在结果页复核问题定位、证据和最终产物。</p>
                <div className="flex flex-wrap gap-2">
                  {contract.needs_kb_docs ? <Badge variant="outline">使用知识资料</Badge> : null}
                  {contract.needs_rule_assets ? <Badge variant="outline">使用规则资产</Badge> : null}
                  <Badge variant="outline">{contract.history_mode === "session" ? "保留会话记录" : "保留任务记录"}</Badge>
                </div>
              </CardContent>
            </Card>
          </div>

          <aside className="space-y-4 lg:sticky lg:top-[84px]">
            <Card>
              <CardHeader><h2 className="text-card-title">开始使用</h2></CardHeader>
              <CardContent className="space-y-4">
                <dl className="space-y-3 text-caption">
                  <div className="flex items-center justify-between gap-3"><dt className="text-muted-foreground">可用范围</dt><dd>{agentDistributionLabel(item.distribution_scope)}</dd></div>
                  <div className="flex items-center justify-between gap-3"><dt className="text-muted-foreground">使用方式</dt><dd>{agentUseModeLabel(contract)}</dd></div>
                  <div className="flex items-center justify-between gap-3"><dt className="text-muted-foreground">当前状态</dt><dd><Badge variant={item.availability.can_launch ? "success" : "secondary"}>{item.availability.can_launch ? "可使用" : "只读"}</Badge></dd></div>
                </dl>
                {item.availability.can_launch ? <Button asChild className="w-full"><Link href={getSkillPrimaryRunHref(item.agent_key, contract)}>开始使用</Link></Button> : <Alert><AlertDescription>你可以查看该智能体，但当前账号不能启动任务。</AlertDescription></Alert>}
                <Button asChild variant="outline" className="w-full"><Link href="/skill-runs"><History className="size-4" />查看任务记录</Link></Button>
              </CardContent>
            </Card>

            {isAdmin ? (
              <Card>
                <CardHeader><h2 className="text-card-title">管理信息</h2></CardHeader>
                <CardContent className="space-y-3 text-caption">
                  <p className="break-all text-muted-foreground">解析版本：{item.operations?.resolved_version_id || "未返回"}</p>
                  <Button asChild variant="outline" className="w-full"><Link href={`/skills/${encodeURIComponent(item.agent_key)}/edit?returnTo=${encodeURIComponent(`/agents/${item.agent_key}?returnTo=${encodeURIComponent(returnTo)}`)}`}><Settings2 className="size-4" />管理底层 Skill</Link></Button>
                  <Button asChild variant="outline" className="w-full"><Link href={`/skills/agent-exposure?keyword=${encodeURIComponent(item.agent_key)}`}>查看曝光诊断</Link></Button>
                </CardContent>
              </Card>
            ) : null}
          </aside>
        </div>
      </Main>
    </>
  );
}
