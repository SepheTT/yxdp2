"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { Play, Search, X } from "lucide-react";
import { listSkills, type SkillItem } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { buildStudioReturnView } from "@/lib/skill-studio-navigation";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

const MODE_CARDS = [
  {
    title: "Prompt 编辑器",
    description: "从零开始创建技能，手动编写 Prompt 模板和输入字段",
    href: "/skill-studio/prompt",
    badge: "推荐",
    badgeVariant: "default" as const,
    enabled: true,
    icon: "Prompt",
  },
  {
    title: "AI 对话创建",
    description: "通过和 AI 对话，自动生成技能配置并创建",
    href: "/skill-studio/ai-create",
    badge: null,
    badgeVariant: "secondary" as const,
    enabled: true,
    icon: "AI",
  },
  {
    title: "流程编辑器",
    description: "Beta：先支持线性编排已有 Skill，并保存成 workflow 版本",
    href: "/skill-studio/flow",
    badge: "Beta",
    badgeVariant: "success" as const,
    enabled: true,
    icon: "Flow",
  },
  {
    title: "病历工作台",
    description: "创建和管理病历类技能（质控、用药点评等），配置文书方案与审核规则",
    href: "/skill-studio/chart",
    badge: "New",
    badgeVariant: "success" as const,
    enabled: true,
    icon: "Chart",
  },
];

type StudioArchetype = "prompt" | "package" | "workflow" | "clinical";

const ARCHETYPE_CARDS: Array<{
  key: StudioArchetype;
  title: string;
  description: string;
  badge: string;
}> = [
  {
    key: "prompt",
    title: "Prompt Skill",
    description: "单个 Prompt / Tool-facing 技能，适合问答、查询、审阅类能力。",
    badge: "Prompt Studio",
  },
  {
    key: "package",
    title: "Package Skill",
    description: "先导入 Package，再进入 Package Studio 决定是否 materialize。",
    badge: "Package Studio",
  },
  {
    key: "workflow",
    title: "Workflow Skill",
    description: "编排多个已存在 Skill，形成可运行的流程入口。",
    badge: "Flow Studio",
  },
  {
    key: "clinical",
    title: "Clinical Method Skill",
    description: "面向病例/病历场景的技能工作台与临床模板化入口。",
    badge: "Clinical Studio",
  },
];

const SOURCE_CHOOSER: Record<
  StudioArchetype,
  Array<{
    title: string;
    description: string;
    href: string;
    tone?: "default" | "outline" | "secondary";
  }>
> = {
  prompt: [
    { title: "空白创建", description: "直接进入 Prompt Studio，从零编写 Prompt 与输入字段。", href: "/skill-studio/prompt", tone: "default" },
    { title: "AI 对话创建", description: "通过对话采集需求，再自动生成技能草稿。", href: "/skill-studio/ai-create", tone: "secondary" },
    { title: "URL 导入", description: "从公开 SKILL.md 地址导入后继续编辑。", href: "/skills#import-url", tone: "outline" },
    { title: "本地上传", description: "上传本地文件 / ZIP / 目录，先进入 package substrate。", href: "/skills#import-local", tone: "outline" },
  ],
  package: [
    { title: "GitHub 导入", description: "从仓库扫描 skill bundle，并在 Package Studio 中查看兼容性。", href: "/skills#import-repo", tone: "default" },
    { title: "URL 导入", description: "通过 URL 快速生成 package 与 materialized skill。", href: "/skills#import-url", tone: "outline" },
    { title: "本地上传", description: "单文件 / ZIP / 目录上传进入统一 package pipeline。", href: "/skills#import-local", tone: "secondary" },
    { title: "浏览 Package Studio", description: "查看已导入 package，继续 materialize 或回看 provenance。", href: "/skill-packages", tone: "outline" },
  ],
  workflow: [
    { title: "空白创建", description: "创建新的 workflow skill，再逐步添加节点与分支。", href: "/skill-studio/flow?scope=user", tone: "default" },
    { title: "继续最近 workflow", description: "先进入 Flow Studio，基于已有 prompt/package 继续编排。", href: "/skill-studio/flow?scope=user", tone: "secondary" },
    { title: "导入基础 Skill", description: "先把 prompt/package 导入系统，再回到 Flow Studio 作为节点素材。", href: "/skills#import-repo", tone: "outline" },
  ],
  clinical: [
    { title: "模板创建", description: "进入病历工作台，基于 chart/workbench 预设创建病例技能。", href: "/skill-studio/chart", tone: "default" },
    { title: "本地上传", description: "上传临床方法 bundle 或样板 package，再进入 Package Studio。", href: "/skills#import-local", tone: "secondary" },
    { title: "GitHub 导入", description: "从远程仓库导入 clinical package，再决定是否 materialize。", href: "/skills#import-repo", tone: "outline" },
  ],
};

type StudioSkillFilter = "all" | "workflow" | "flow-ready" | "other";
type StudioSortMode = "recent" | "workflow-first" | "name";
type StudioStatusFilter = "all" | "draft" | "published" | "archived";
type StudioVisibilityFilter = "all" | "personal" | "shared" | "system";
type StudioRunFilter = "all" | "runnable" | "blocked";

const STUDIO_SKILL_FILTERS: StudioSkillFilter[] = ["all", "workflow", "flow-ready", "other"];
const STUDIO_SORT_MODES: StudioSortMode[] = ["recent", "workflow-first", "name"];
const STUDIO_STATUS_FILTERS: StudioStatusFilter[] = ["all", "draft", "published", "archived"];
const STUDIO_VISIBILITY_FILTERS: StudioVisibilityFilter[] = ["all", "personal", "shared", "system"];
const STUDIO_RUN_FILTERS: StudioRunFilter[] = ["all", "runnable", "blocked"];

function isWorkflowSkill(skill: SkillItem): boolean {
  return skill.skill_category === "workflow";
}

function isFlowReadySkill(skill: SkillItem): boolean {
  return skill.execution_profile === "general_flexible";
}

function getSkillTypeLabel(skill: SkillItem): { label: string; variant: "info" | "secondary" | "destructive" } {
  if (isWorkflowSkill(skill)) {
    return { label: "workflow", variant: "info" };
  }
  if (skill.execution_profile === "medical_strict") {
    return { label: "医学", variant: "destructive" };
  }
  return { label: "通用", variant: "secondary" };
}

function formatUpdatedAt(value: string | undefined): { primary: string; secondary: string } {
  if (!value) {
    return { primary: "-", secondary: "" };
  }

  const date = new Date(value);
  const now = Date.now();
  const diffMs = now - date.getTime();
  const diffDays = Math.floor(diffMs / (24 * 60 * 60 * 1000));

  return {
    primary: date.toLocaleDateString("zh-CN"),
    secondary: diffDays <= 0 ? "今天更新" : diffDays === 1 ? "昨天更新" : `${diffDays} 天前更新`,
  };
}

function parseFilterValue<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value && allowed.includes(value as T) ? (value as T) : fallback;
}

function getSkillVisibilityScope(skill: SkillItem): string {
  return skill.visibility_scope ?? "user";
}

const RUN_BLOCK_REASON_LABELS: Record<string, string> = {
  install_required: "请先安装后再运行",
  no_published_version: "没有已发布版本",
  not_published: "技能尚未发布",
  runtime_not_ready: "运行时未就绪",
  no_bound_files: "缺少绑定文件",
};

function getRunStateMeta(skill: SkillItem): {
  label: string;
  variant: "success" | "warning" | "outline";
  detail?: string;
} | null {
  if (typeof skill.can_run !== "boolean") {
    return null;
  }
  if (skill.can_run) {
    return {
      label: "可直接运行",
      variant: "success",
      detail: skill.effective_install_source === "system"
        ? "系统可用"
        : skill.effective_install_source === "owner"
          ? "作者可用"
          : skill.effective_install_source === "user"
            ? "已安装"
            : undefined,
    };
  }
  return {
    label: "运行受阻",
    variant: "warning",
    detail: skill.run_block_reason ? (RUN_BLOCK_REASON_LABELS[skill.run_block_reason] ?? skill.run_block_reason) : undefined,
  };
}

export default function SkillStudioPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState(() => searchParams.get("q") ?? "");
  const [selectedArchetype, setSelectedArchetype] = useState<StudioArchetype>("prompt");
  const [filter, setFilter] = useState<StudioSkillFilter>(() => parseFilterValue(searchParams.get("type"), STUDIO_SKILL_FILTERS, "all"));
  const [sortMode, setSortMode] = useState<StudioSortMode>(() => parseFilterValue(searchParams.get("sort"), STUDIO_SORT_MODES, "recent"));
  const [statusFilter, setStatusFilter] = useState<StudioStatusFilter>(() => parseFilterValue(searchParams.get("status"), STUDIO_STATUS_FILTERS, "all"));
  const [visibilityFilter, setVisibilityFilter] = useState<StudioVisibilityFilter>(() => parseFilterValue(searchParams.get("visibility"), STUDIO_VISIBILITY_FILTERS, "all"));
  const [runFilter, setRunFilter] = useState<StudioRunFilter>(() => parseFilterValue(searchParams.get("run"), STUDIO_RUN_FILTERS, "all"));

  useEffect(() => {
    listSkills({ include_run_summary: true })
      .then(setSkills)
      .catch(() => setSkills([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    const nextQuery = searchParams.get("q") ?? "";
    const nextFilter = parseFilterValue(searchParams.get("type"), STUDIO_SKILL_FILTERS, "all");
    const nextSortMode = parseFilterValue(searchParams.get("sort"), STUDIO_SORT_MODES, "recent");
    const nextStatusFilter = parseFilterValue(searchParams.get("status"), STUDIO_STATUS_FILTERS, "all");
    const nextVisibilityFilter = parseFilterValue(searchParams.get("visibility"), STUDIO_VISIBILITY_FILTERS, "all");
    const nextRunFilter = parseFilterValue(searchParams.get("run"), STUDIO_RUN_FILTERS, "all");

    if (query !== nextQuery) setQuery(nextQuery);
    if (filter !== nextFilter) setFilter(nextFilter);
    if (sortMode !== nextSortMode) setSortMode(nextSortMode);
    if (statusFilter !== nextStatusFilter) setStatusFilter(nextStatusFilter);
    if (visibilityFilter !== nextVisibilityFilter) setVisibilityFilter(nextVisibilityFilter);
    if (runFilter !== nextRunFilter) setRunFilter(nextRunFilter);
  }, [filter, query, runFilter, searchParams, sortMode, statusFilter, visibilityFilter]);

  useEffect(() => {
    const nextParams = new URLSearchParams(searchParams.toString());
    nextParams.delete("q");
    nextParams.delete("type");
    nextParams.delete("sort");
    nextParams.delete("status");
    nextParams.delete("visibility");
    nextParams.delete("run");
    const normalizedQuery = query.trim();
    if (normalizedQuery) nextParams.set("q", normalizedQuery);
    if (filter !== "all") nextParams.set("type", filter);
    if (sortMode !== "recent") nextParams.set("sort", sortMode);
    if (statusFilter !== "all") nextParams.set("status", statusFilter);
    if (visibilityFilter !== "all") nextParams.set("visibility", visibilityFilter);
    if (runFilter !== "all") nextParams.set("run", runFilter);

    const nextQueryString = nextParams.toString();
    const currentQueryString = searchParams.toString();
    if (nextQueryString === currentQueryString) {
      return;
    }
    router.replace(nextQueryString ? `${pathname}?${nextQueryString}` : pathname, { scroll: false });
  }, [filter, pathname, query, router, runFilter, searchParams, sortMode, statusFilter, visibilityFilter]);

  const sortedSkills = [...skills].sort((left, right) => {
    const leftTs = left.updated_at ? new Date(left.updated_at).getTime() : 0;
    const rightTs = right.updated_at ? new Date(right.updated_at).getTime() : 0;
    return rightTs - leftTs;
  });
  const workflowCount = skills.filter(isWorkflowSkill).length;
  const flowReadyPromptCount = skills.filter((skill) => isFlowReadySkill(skill) && !isWorkflowSkill(skill)).length;
  const publishedCount = skills.filter((skill) => skill.status === "published").length;
  const draftCount = skills.filter((skill) => skill.status === "draft").length;
  const archivedCount = skills.filter((skill) => skill.status === "archived").length;
  const runnableCount = skills.filter((skill) => skill.can_run).length;
  const blockedRunCount = skills.filter((skill) => typeof skill.can_run === "boolean" && !skill.can_run).length;
  const personalCount = skills.filter((skill) => getSkillVisibilityScope(skill) === "user").length;
  const sharedCount = skills.filter((skill) => skill.visibility_scope === "shared").length;
  const systemCount = skills.filter((skill) => skill.visibility_scope === "system").length;
  const workflowDraftCount = skills.filter((skill) => isWorkflowSkill(skill) && skill.status === "draft").length;
  const systemWorkflowCount = skills.filter((skill) => isWorkflowSkill(skill) && skill.visibility_scope === "system").length;
  const filterCounts = {
    all: skills.length,
    workflow: workflowCount,
    "flow-ready": flowReadyPromptCount,
    other: skills.filter((skill) => !isFlowReadySkill(skill)).length,
  };
  const statusCounts = {
    all: skills.length,
    draft: draftCount,
    published: publishedCount,
    archived: archivedCount,
  };
  const visibilityCounts = {
    all: skills.length,
    personal: personalCount,
    shared: sharedCount,
    system: systemCount,
  };
  const runCounts = {
    all: skills.length,
    runnable: runnableCount,
    blocked: blockedRunCount,
  };
  const normalizedQuery = query.trim().toLowerCase();
  const filteredSkills = sortedSkills.filter((skill) => {
    const matchesFilter = filter === "all"
      ? true
      : filter === "workflow"
        ? isWorkflowSkill(skill)
        : filter === "flow-ready"
          ? isFlowReadySkill(skill) && !isWorkflowSkill(skill)
          : !isFlowReadySkill(skill);
    const matchesStatus = statusFilter === "all" ? true : skill.status === statusFilter;
    const visibilityScope = getSkillVisibilityScope(skill);
    const matchesVisibility = visibilityFilter === "all"
      ? true
      : visibilityFilter === "personal"
        ? visibilityScope === "user"
        : visibilityScope === visibilityFilter;
    const matchesRun = runFilter === "all"
      ? true
      : runFilter === "runnable"
        ? skill.can_run === true
        : skill.can_run === false;
    if (!matchesFilter || !matchesStatus || !matchesVisibility || !matchesRun) {
      return false;
    }
    if (!normalizedQuery) {
      return true;
    }
    return (
      skill.skill_name.toLowerCase().includes(normalizedQuery)
      || skill.skill_code.toLowerCase().includes(normalizedQuery)
      || (skill.clinical_intent ?? "").toLowerCase().includes(normalizedQuery)
    );
  }).sort((left, right) => {
    if (sortMode === "name") {
      return left.skill_name.localeCompare(right.skill_name, "zh-CN");
    }
    if (sortMode === "workflow-first") {
      const workflowDelta = Number(isWorkflowSkill(right)) - Number(isWorkflowSkill(left));
      if (workflowDelta !== 0) {
        return workflowDelta;
      }
      const flowReadyDelta = Number(isFlowReadySkill(right)) - Number(isFlowReadySkill(left));
      if (flowReadyDelta !== 0) {
        return flowReadyDelta;
      }
    }
    const leftTs = left.updated_at ? new Date(left.updated_at).getTime() : 0;
    const rightTs = right.updated_at ? new Date(right.updated_at).getTime() : 0;
    return rightTs - leftTs;
  });
  const latestWorkflowSkill = sortedSkills.find(isWorkflowSkill) ?? null;
  const latestFlowReadySkill = sortedSkills.find((skill) => isFlowReadySkill(skill) && !isWorkflowSkill(skill)) ?? null;
  const currentStudioView = buildStudioReturnView(pathname, searchParams);
  const hasActiveListControls = Boolean(
    query
    || filter !== "all"
    || sortMode !== "recent"
    || statusFilter !== "all"
    || visibilityFilter !== "all"
    || runFilter !== "all"
  );

  function resetListControls() {
    setQuery("");
    setFilter("all");
    setSortMode("recent");
    setStatusFilter("all");
    setVisibilityFilter("all");
    setRunFilter("all");
  }

  async function copyCurrentView() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      toast.success("已复制当前筛选视图链接");
    } catch {
      toast.error("复制失败，请稍后重试");
    }
  }

  function withReturnTo(href: string, source: string): string {
    const [base, rawQuery = ""] = href.split("?");
    const nextParams = new URLSearchParams(rawQuery);
    nextParams.set("from", source);
    nextParams.set("returnTo", currentStudioView);
    const nextQuery = nextParams.toString();
    return nextQuery ? `${base}?${nextQuery}` : base;
  }

  function resolveChooserHref(href: string): string {
    if (href.startsWith("/skill-studio/")) {
      return withReturnTo(href, "studio-chooser");
    }
    return href;
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "创作中心" }]} />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Studio Entry</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">创作中心</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  从这里进入 Prompt 编辑、AI 对话创建和流程编排入口，快速切换不同的技能创作方式。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">创建模式 {MODE_CARDS.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">技能总数 {skills.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">workflow {workflowCount} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">已发布 {publishedCount} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">可直接运行 {runnableCount} 个</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">Prompt 编辑</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">手工精调</div>
                <div className="mt-1 text-xs text-muted-foreground">适合明确控制模板与字段结构。</div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">AI 创建</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">对话起稿</div>
                <div className="mt-1 text-xs text-muted-foreground">适合快速生成技能草稿与配置。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">Flow 资产</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{workflowCount}</div>
                <div className="mt-1 text-xs text-muted-foreground">
                  另有 {flowReadyPromptCount} 个通用技能可直接进入 Flow 模式继续编排。
                </div>
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="两步开始"
          description="先选 Skill archetype，再选来源。Phase 3 之后，Skill Studio 首页默认按这两个维度组织入口。"
        >
          <div className="grid gap-6 px-6 py-6">
            <div className="space-y-3">
              <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Step 1 · 选择 Archetype</div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                {ARCHETYPE_CARDS.map((card) => (
                  <button
                    key={card.key}
                    type="button"
                    onClick={() => setSelectedArchetype(card.key)}
                    className={`rounded-2xl border px-4 py-4 text-left transition-colors ${
                      selectedArchetype === card.key
                        ? "border-primary bg-primary/5 shadow-sm"
                        : "border-border/70 bg-muted/10 hover:bg-muted/20"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <div className="text-sm font-semibold text-foreground">{card.title}</div>
                      <Badge variant={selectedArchetype === card.key ? "default" : "outline"} className="text-[10px]">
                        {card.badge}
                      </Badge>
                    </div>
                    <p className="mt-3 text-xs leading-5 text-muted-foreground">{card.description}</p>
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-3">
              <div className="flex items-center justify-between gap-3">
                <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">Step 2 · 选择来源</div>
                <Badge variant="secondary">{selectedArchetype}</Badge>
              </div>
              <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
                {SOURCE_CHOOSER[selectedArchetype].map((source) => (
                  <Card key={`${selectedArchetype}-${source.title}`} className="border-border/70 shadow-sm">
                    <CardHeader className="pb-2">
                      <CardTitle className="text-base">{source.title}</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-3">
                      <p className="text-sm leading-6 text-muted-foreground">{source.description}</p>
                      <Link href={resolveChooserHref(source.href)}>
                        <Button
                          size="sm"
                          variant={source.tone ?? "outline"}
                          className="w-full"
                        >
                          进入
                        </Button>
                      </Link>
                    </CardContent>
                  </Card>
                ))}
              </div>
            </div>
          </div>
        </PageSectionCard>

        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {MODE_CARDS.map((card) => {
            const primaryHref = card.href === "/skill-studio/flow"
              ? withReturnTo("/skill-studio/flow?scope=user", "studio")
              : card.href === "/skill-studio/prompt"
                ? withReturnTo("/skill-studio/prompt", "studio")
                : card.href === "/skill-studio/ai-create"
                  ? withReturnTo("/skill-studio/ai-create", "studio")
                : card.href;

            return (
              <Card
                key={card.title}
                className={`gap-0 overflow-hidden border-border/70 shadow-sm ${card.enabled ? "transition-shadow hover:shadow-md" : "opacity-70"}`}
              >
                <CardHeader className="border-b border-border/70 bg-muted/20">
                  <div className="flex items-center justify-between">
                    <div className="text-sm font-medium text-muted-foreground">{card.icon}</div>
                    {card.badge ? <Badge variant={card.badgeVariant} className="text-xs">{card.badge}</Badge> : null}
                  </div>
                  <CardTitle className="mt-3 text-base">{card.title}</CardTitle>
                </CardHeader>
                <CardContent className="space-y-4 pt-4">
                  <p className="text-sm text-muted-foreground">{card.description}</p>

                  {card.href === "/skill-studio/flow" ? (
                    <div className="rounded-2xl border border-border/70 bg-muted/10 px-3 py-3 text-xs text-muted-foreground">
                      {latestWorkflowSkill
                        ? `最近更新的 workflow：${latestWorkflowSkill.skill_name}`
                        : latestFlowReadySkill
                          ? `最近可转 Flow 的技能：${latestFlowReadySkill.skill_name}`
                          : "现在就创建第一条 workflow，后续这里会显示最近入口。"}
                    </div>
                  ) : null}

                  <div className="flex flex-wrap gap-2">
                    <Link href={card.enabled ? primaryHref : "#"} className={card.enabled ? "" : "pointer-events-none"}>
                      <Button variant="outline" size="sm">
                        进入{card.title}
                      </Button>
                    </Link>

                    {card.href === "/skill-studio/flow" && latestWorkflowSkill ? (
                      <Link href={withReturnTo(`/skill-studio/flow/${latestWorkflowSkill.skill_id}`, "studio")}>
                        <Button size="sm">继续最近 workflow</Button>
                      </Link>
                    ) : null}

                    {card.href === "/skill-studio/flow" && !latestWorkflowSkill ? (
                      <Link href={withReturnTo("/skill-studio/flow?scope=user", "studio")}>
                        <Button size="sm">新建个人 workflow</Button>
                      </Link>
                    ) : null}

                    {card.href === "/skill-studio/flow" && isAdmin ? (
                      <Link href={withReturnTo("/skill-studio/flow?scope=system", "studio")}>
                        <Button variant="secondary" size="sm">新建系统 workflow</Button>
                      </Link>
                    ) : null}
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>

        <PageSectionCard
          title="我的技能"
          description="现在可以先筛出 workflow、可转 flow 的通用技能，再决定继续编辑哪一条。"
        >
          <div className="px-6 py-5">
            <div className="mb-4 grid gap-4 xl:grid-cols-[1.1fr_0.9fr]">
              <div className="space-y-3">
                <div className="relative">
                  <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                  <Input
                    className="pl-9"
                    value={query}
                    onChange={(event) => setQuery(event.target.value)}
                    placeholder="搜索技能名称、code 或用途"
                  />
                  {query ? (
                    <Button
                      variant="ghost"
                      size="icon"
                      className="absolute right-1 top-1/2 h-7 w-7 -translate-y-1/2"
                      onClick={() => setQuery("")}
                    >
                      <X className="h-3.5 w-3.5" />
                    </Button>
                  ) : null}
                </div>

                <div className="flex flex-wrap gap-2">
                  {([
                    ["all", `全部 ${filterCounts.all}`],
                    ["workflow", `workflow ${filterCounts.workflow}`],
                    ["flow-ready", `可转 Flow ${filterCounts["flow-ready"]}`],
                    ["other", `其他 ${filterCounts.other}`],
                  ] as const).map(([value, label]) => (
                    <Button
                      key={value}
                      type="button"
                      variant={filter === value ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setFilter(value)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div className="flex flex-wrap gap-2">
                  {([
                    ["all", `全部状态 ${statusCounts.all}`],
                    ["draft", `草稿 ${statusCounts.draft}`],
                    ["published", `已发布 ${statusCounts.published}`],
                    ["archived", `已归档 ${statusCounts.archived}`],
                  ] as const).map(([value, label]) => (
                    <Button
                      key={value}
                      type="button"
                      variant={statusFilter === value ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setStatusFilter(value)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div className="flex flex-wrap gap-2">
                  {([
                    ["all", `全部可见性 ${visibilityCounts.all}`],
                    ["personal", `个人 ${visibilityCounts.personal}`],
                    ["shared", `共享 ${visibilityCounts.shared}`],
                    ["system", `系统 ${visibilityCounts.system}`],
                  ] as const).map(([value, label]) => (
                    <Button
                      key={value}
                      type="button"
                      variant={visibilityFilter === value ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setVisibilityFilter(value)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div className="flex flex-wrap gap-2">
                  {([
                    ["all", `全部运行态 ${runCounts.all}`],
                    ["runnable", `可运行 ${runCounts.runnable}`],
                    ["blocked", `运行受阻 ${runCounts.blocked}`],
                  ] as const).map(([value, label]) => (
                    <Button
                      key={value}
                      type="button"
                      variant={runFilter === value ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setRunFilter(value)}
                    >
                      {label}
                    </Button>
                  ))}
                </div>

                <div className="flex flex-wrap gap-2">
                  {([
                    ["recent", "最近更新"],
                    ["workflow-first", "workflow 优先"],
                    ["name", "按名称"],
                  ] as const).map(([value, label]) => (
                    <Button
                      key={value}
                      type="button"
                      variant={sortMode === value ? "secondary" : "outline"}
                      size="sm"
                      onClick={() => setSortMode(value)}
                    >
                      {label}
                    </Button>
                  ))}
                  {hasActiveListControls ? (
                    <Button type="button" variant="ghost" size="sm" onClick={resetListControls}>
                      重置列表
                    </Button>
                  ) : null}
                  <Button type="button" variant="ghost" size="sm" onClick={() => void copyCurrentView()}>
                    复制当前视图
                  </Button>
                </div>

                <div className="space-y-2 rounded-2xl border border-border/70 bg-muted/10 px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>当前显示 {filteredSkills.length} / {skills.length} 条</span>
                    <span>·</span>
                    <span>{sortMode === "recent" ? "最近更新排序" : sortMode === "workflow-first" ? "workflow 优先排序" : "按名称排序"}</span>
                    {normalizedQuery ? (
                      <>
                        <span>·</span>
                        <span>搜索词 “{query.trim()}”</span>
                      </>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {workflowDraftCount > 0 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setFilter("workflow");
                          setStatusFilter("draft");
                        }}
                      >
                        workflow 草稿 {workflowDraftCount}
                      </Button>
                    ) : null}
                    {systemWorkflowCount > 0 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => {
                          setFilter("workflow");
                          setVisibilityFilter("system");
                        }}
                      >
                        系统 workflow {systemWorkflowCount}
                      </Button>
                    ) : null}
                    {runnableCount > 0 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setRunFilter("runnable")}
                      >
                        可运行技能 {runnableCount}
                      </Button>
                    ) : null}
                    {blockedRunCount > 0 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setRunFilter("blocked")}
                      >
                        运行受阻 {blockedRunCount}
                      </Button>
                    ) : null}
                    {sharedCount > 0 ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setVisibilityFilter("shared")}
                      >
                        共享技能 {sharedCount}
                      </Button>
                    ) : null}
                  </div>
                </div>
              </div>

              <div className="grid gap-3 md:grid-cols-2">
                <div className="rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
                  <div className="text-xs font-medium tracking-wide text-muted-foreground">最近更新的 workflow</div>
                  <div className="mt-2 text-sm font-semibold text-foreground">
                    {latestWorkflowSkill?.skill_name || "暂无"}
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    {latestWorkflowSkill
                      ? `${new Date(latestWorkflowSkill.updated_at).toLocaleDateString("zh-CN")} · 继续走 Flow 编辑`
                      : "创建第一条 workflow 后，这里会出现快捷入口。"}
                  </div>
                  {latestWorkflowSkill ? (
                    <Link href={withReturnTo(`/skill-studio/flow/${latestWorkflowSkill.skill_id}`, "studio")} className="mt-3 inline-flex">
                      <Button variant="outline" size="sm">继续编辑</Button>
                    </Link>
                  ) : null}
                </div>

                <div className="rounded-2xl border border-border/70 bg-muted/10 px-4 py-4">
                  <div className="text-xs font-medium tracking-wide text-muted-foreground">最近可转 Flow 的技能</div>
                  <div className="mt-2 text-sm font-semibold text-foreground">
                    {latestFlowReadySkill?.skill_name || "暂无"}
                  </div>
                  <div className="mt-1 text-xs text-muted-foreground">
                    {latestFlowReadySkill
                      ? "直接进 Flow 模式，为这条通用技能起一个 workflow 版本。"
                      : "当前没有新的通用技能可转成 Flow。"}
                  </div>
                  {latestFlowReadySkill ? (
                    <Link href={withReturnTo(`/skill-studio/flow/${latestFlowReadySkill.skill_id}`, "studio")} className="mt-3 inline-flex">
                      <Button variant="outline" size="sm">创建 Flow 版本</Button>
                    </Link>
                  ) : null}
                </div>
              </div>
            </div>

            {loading ? (
              <p className="text-sm text-muted-foreground">加载中...</p>
            ) : skills.length === 0 ? (
              <EmptyState
                title="暂无技能"
                description="点击上方任一创建模式，就可以开始建立第一个技能。"
                action={(
                  <div className="flex flex-wrap justify-center gap-2">
                    <Link href={withReturnTo("/skill-studio/prompt", "studio-empty")}>
                      <Button size="sm">创建 Prompt 技能</Button>
                    </Link>
                    <Link href={withReturnTo("/skill-studio/flow?scope=user", "studio-empty")}>
                      <Button variant="outline" size="sm">创建 Workflow</Button>
                    </Link>
                    {isAdmin ? (
                      <Link href={withReturnTo("/skill-studio/flow?scope=system", "studio-empty")}>
                        <Button variant="secondary" size="sm">创建系统 Workflow</Button>
                      </Link>
                    ) : null}
                  </div>
                )}
              />
            ) : filteredSkills.length === 0 ? (
              <EmptyState
                title="当前筛选条件下没有技能"
                description="可以清空搜索词，或切换到别的过滤标签继续查看。"
                action={(
                  <div className="flex flex-wrap justify-center gap-2">
                    <Button size="sm" onClick={resetListControls}>重置列表</Button>
                    <Link href={withReturnTo("/skill-studio/flow?scope=user", "studio-empty")}>
                      <Button variant="outline" size="sm">新建 Workflow</Button>
                    </Link>
                  </div>
                )}
              />
            ) : (
              <div className="overflow-x-auto rounded-2xl border border-border/70">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-muted/20 text-left text-muted-foreground">
                      <th className="px-4 py-2.5 font-medium">名称</th>
                      <th className="px-4 py-2.5 font-medium">类型</th>
                      <th className="px-4 py-2.5 font-medium">状态</th>
                      <th className="px-4 py-2.5 font-medium">可见性</th>
                      <th className="px-4 py-2.5 font-medium">更新时间</th>
                      <th className="px-4 py-2.5 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredSkills.map((skill) => {
                      const skillType = getSkillTypeLabel(skill);
                      const runState = getRunStateMeta(skill);
                      const isWorkflow = isWorkflowSkill(skill);
                      const canFlow = isFlowReadySkill(skill);
                      const updatedAt = formatUpdatedAt(skill.updated_at);
                      return (
                      <tr key={skill.skill_id} className="border-t border-border/70 hover:bg-muted/20">
                        <td className="px-4 py-2.5">
                          <div className="space-y-1">
                            <div className="font-medium text-foreground">{skill.skill_name}</div>
                            <div className="text-xs text-muted-foreground">
                              {skill.skill_code}
                              {skill.current_version ? ` · current ${skill.current_version}` : ""}
                              {skill.published_version ? ` · published ${skill.published_version}` : ""}
                            </div>
                            {skill.clinical_intent ? (
                              <div className="line-clamp-2 text-xs leading-5 text-muted-foreground">
                                {skill.clinical_intent}
                              </div>
                            ) : null}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex flex-wrap gap-1">
                            <Badge variant={skillType.variant} className="text-xs">
                              {skillType.label}
                            </Badge>
                            {canFlow && !isWorkflow ? <Badge variant="outline" className="text-xs">可转 Flow</Badge> : null}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex flex-wrap gap-1">
                            <Badge variant={skill.status === "published" ? "success" : "outline"} className="text-xs">
                              {skill.status}
                            </Badge>
                            {runState ? (
                              <Badge variant={runState.variant} className="text-xs">
                                {runState.label}
                              </Badge>
                            ) : null}
                          </div>
                          {runState?.detail ? (
                            <div className="mt-1 text-xs text-muted-foreground">{runState.detail}</div>
                          ) : null}
                        </td>
                        <td className="px-4 py-2.5">
                          <Badge
                            variant={skill.visibility_scope === "system" ? "info" : skill.visibility_scope === "shared" ? "warning" : "secondary"}
                            className="text-xs"
                          >
                            {skill.visibility_scope === "system" ? "系统" : skill.visibility_scope === "shared" ? "共享" : "个人"}
                          </Badge>
                        </td>
                        <td className="px-4 py-2.5 text-muted-foreground">
                          <div className="space-y-1">
                            <div>{updatedAt.primary}</div>
                            {updatedAt.secondary ? (
                              <div className="text-xs">{updatedAt.secondary}</div>
                            ) : null}
                          </div>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-1">
                            {skill.can_run ? (
                              <Link href={getSkillPrimaryRunHref(skill.skill_id, skill.launch_contract)}>
                                <Button variant="ghost" size="sm" className="h-7 text-xs">
                                  <Play className="mr-1 h-3.5 w-3.5" />
                                  运行
                                </Button>
                              </Link>
                            ) : null}
                            <Link href={withReturnTo(`/skill-studio/prompt/${skill.skill_id}`, "studio")}>
                              <Button variant="ghost" size="sm" className="h-7 text-xs">Prompt</Button>
                            </Link>
                            {canFlow ? (
                              <Link href={withReturnTo(`/skill-studio/flow/${skill.skill_id}`, "studio")}>
                                <Button variant="ghost" size="sm" className="h-7 text-xs">
                                  {isWorkflow ? "继续 Flow" : "创建 Flow 版本"}
                                </Button>
                              </Link>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    )})}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
