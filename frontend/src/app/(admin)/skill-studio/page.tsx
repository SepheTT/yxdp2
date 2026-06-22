"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { FileInput, Library, Play, Search, Sparkles, Workflow, Wrench, X } from "lucide-react";
import { listSkills, type SkillItem } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  buildStudioReturnView,
  getSkillStudioEditorHref,
  getSkillStudioEditorLabel,
  isChartStudioSkill,
} from "@/lib/skill-studio-navigation";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";

const STUDIO_SHORTCUTS = [
  { title: "创建 Skill", href: "/skill-studio/ai-create" },
  { title: "导入 Skill", href: "/skills#import-repo" },
  { title: "管理已有", href: "#my-skills" },
] as const;

const CLINICAL_QUICK_CREATE_HREF = "/skill-studio/ai-create?product_id=medication_analysis_case_review";

const IMPORT_ACTIONS = [
  { title: "GitHub 导入", href: "/skills#import-repo" },
  { title: "网址导入", href: "/skills#import-url" },
  { title: "本地上传", href: "/skills#import-local" },
  { title: "查看已导入内容", href: "/skill-packages" },
] as const;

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
const RECENT_WORK_WINDOW_DAYS = 30;
const RECENT_WORK_WINDOW_MS = RECENT_WORK_WINDOW_DAYS * 24 * 60 * 60 * 1000;
const STUDIO_SKILLS_PAGE_SIZE_OPTIONS = [10, 20, 50] as const;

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

function isWithinRecentWorkWindow(value: string | undefined): boolean {
  if (!value) {
    return false;
  }
  return Date.now() - new Date(value).getTime() <= RECENT_WORK_WINDOW_MS;
}

function parseFilterValue<T extends string>(value: string | null, allowed: readonly T[], fallback: T): T {
  return value && allowed.includes(value as T) ? (value as T) : fallback;
}

function buildStudioListSearchParams(input: {
  query: string;
  filter: StudioSkillFilter;
  sortMode: StudioSortMode;
  statusFilter: StudioStatusFilter;
  visibilityFilter: StudioVisibilityFilter;
  runFilter: StudioRunFilter;
}): URLSearchParams {
  const params = new URLSearchParams();
  const normalizedQuery = input.query.trim();
  if (normalizedQuery) params.set("q", normalizedQuery);
  if (input.filter !== "all") params.set("type", input.filter);
  if (input.sortMode !== "recent") params.set("sort", input.sortMode);
  if (input.statusFilter !== "all") params.set("status", input.statusFilter);
  if (input.visibilityFilter !== "all") params.set("visibility", input.visibilityFilter);
  if (input.runFilter !== "all") params.set("run", input.runFilter);
  return params;
}

function getSkillVisibilityScope(skill: SkillItem): string {
  return skill.visibility_scope ?? "user";
}

function getSkillEditorPath(skill: SkillItem): string {
  return getSkillStudioEditorHref(skill);
}

function getSkillWorkspaceLabel(skill: SkillItem): string {
  const label = getSkillStudioEditorLabel(skill);
  if (label === "流程") return "流程编辑器";
  if (label === "工作台") return "病历工作台";
  return "提示词编辑器";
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
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState(() => searchParams.get("q") ?? "");
  const [filter, setFilter] = useState<StudioSkillFilter>(() => parseFilterValue(searchParams.get("type"), STUDIO_SKILL_FILTERS, "all"));
  const [sortMode, setSortMode] = useState<StudioSortMode>(() => parseFilterValue(searchParams.get("sort"), STUDIO_SORT_MODES, "recent"));
  const [statusFilter, setStatusFilter] = useState<StudioStatusFilter>(() => parseFilterValue(searchParams.get("status"), STUDIO_STATUS_FILTERS, "all"));
  const [visibilityFilter, setVisibilityFilter] = useState<StudioVisibilityFilter>(() => parseFilterValue(searchParams.get("visibility"), STUDIO_VISIBILITY_FILTERS, "all"));
  const [runFilter, setRunFilter] = useState<StudioRunFilter>(() => parseFilterValue(searchParams.get("run"), STUDIO_RUN_FILTERS, "all"));
  const [currentPage, setCurrentPage] = useState(1);
  const [pageSize, setPageSize] = useState<number>(10);
  const mySkillsSectionRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    listSkills({ include_run_summary: true })
      .then(setSkills)
      .catch(() => setSkills([]))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    setCurrentPage(1);
  }, [query, filter, sortMode, statusFilter, visibilityFilter, runFilter]);

  const currentStudioSearchParams = buildStudioListSearchParams({
    query,
    filter,
    sortMode,
    statusFilter,
    visibilityFilter,
    runFilter,
  });
  const currentStudioView = buildStudioReturnView(pathname, currentStudioSearchParams);

  useEffect(() => {
    if (typeof window === "undefined") {
      return;
    }
    const currentLocation = `${window.location.pathname}${window.location.search}`;
    if (currentLocation === currentStudioView) {
      return;
    }
    window.history.replaceState(window.history.state, "", currentStudioView);
  }, [currentStudioView]);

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
  const totalSkillPages = Math.max(1, Math.ceil(filteredSkills.length / pageSize));
  const pagedSkills = filteredSkills.slice(
    (currentPage - 1) * pageSize,
    currentPage * pageSize,
  );
  const recentSkills = sortedSkills.filter((skill) => isWithinRecentWorkWindow(skill.updated_at));
  const recentWorkflowSkill = recentSkills.find(isWorkflowSkill) ?? null;
  const recentSingleSkill = recentSkills.find((skill) => (
    !isWorkflowSkill(skill)
    && skill.skill_id !== recentWorkflowSkill?.skill_id
  )) ?? null;
  const recentFlowReadySkill = recentSkills.find((skill) => (
    isFlowReadySkill(skill)
    && !isWorkflowSkill(skill)
    && skill.skill_id !== recentWorkflowSkill?.skill_id
    && skill.skill_id !== recentSingleSkill?.skill_id
  )) ?? null;
  const hasActiveListControls = Boolean(
    query
    || filter !== "all"
    || sortMode !== "recent"
    || statusFilter !== "all"
    || visibilityFilter !== "all"
    || runFilter !== "all"
  );

  useEffect(() => {
    if (currentPage > totalSkillPages) {
      setCurrentPage(totalSkillPages);
    }
  }, [currentPage, totalSkillPages]);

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

  function resolveStudioHref(href: string, source: string): string {
    if (href.startsWith("/skill-studio/")) {
      return withReturnTo(href, source);
    }
    return href;
  }

  const recentWorkCards = [
    isAdmin && recentWorkflowSkill ? {
      id: `workflow-${recentWorkflowSkill.skill_id}`,
      title: "最近 workflow",
      badge: "流程",
      skill: recentWorkflowSkill,
      subtitle: "继续最近更新的一条流程。",
      actionLabel: "继续流程",
      href: withReturnTo(`/skill-studio/flow/${recentWorkflowSkill.skill_id}`, "studio-recent"),
    } : null,
    isAdmin && recentSingleSkill ? {
      id: `single-${recentSingleSkill.skill_id}`,
      title: "最近单技能",
      badge: isChartStudioSkill(recentSingleSkill) ? "病历" : "单技能",
      skill: recentSingleSkill,
      subtitle: `继续在${getSkillWorkspaceLabel(recentSingleSkill)}里编辑这条技能。`,
      actionLabel: "继续编辑",
      href: withReturnTo(getSkillEditorPath(recentSingleSkill), "studio-recent"),
    } : null,
    isAdmin && recentFlowReadySkill ? {
      id: `flow-ready-${recentFlowReadySkill.skill_id}`,
      title: "最近可转 Flow 技能",
      badge: "可转 Flow",
      skill: recentFlowReadySkill,
      subtitle: "把这条通用技能继续编排成可运行流程。",
      actionLabel: "创建 Flow 版本",
      href: withReturnTo(`/skill-studio/flow/${recentFlowReadySkill.skill_id}`, "studio-recent"),
    } : null,
  ].filter((item): item is NonNullable<typeof item> => Boolean(item));
  const recentWorkOverflowCount = Math.max(
    0,
    recentSkills.length - new Set(recentWorkCards.map((card) => card.skill.skill_id)).size,
  );

  function openAllRecentWork() {
    resetListControls();
    setCurrentPage(1);
    requestAnimationFrame(() => {
      mySkillsSectionRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
  }

  return (
    <div className="flex h-full min-h-0 flex-col overflow-y-auto">
      <Header breadcrumbs={[{ label: "创作中心" }]} />
      <Main className="flex-none space-y-6 overflow-visible">
        <section className="overflow-hidden rounded-2xl border border-border-faint shadow-sm">
          <div className="bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <h1 className="text-[23px] font-semibold tracking-tight text-foreground">创作中心</h1>
                <Badge variant="outline" className="bg-background/80">技能创作</Badge>
              </div>

              <div className="flex flex-wrap gap-1.5">
                {STUDIO_SHORTCUTS.map((shortcut) => (
                  <Link key={shortcut.title} href={resolveStudioHref(shortcut.href, "studio-shortcut")}>
                    <Button variant="ghost" size="sm" className="h-8 rounded-md px-3 text-xs">
                      {shortcut.title}
                    </Button>
                  </Link>
                ))}
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="开始新工作"
          description="创建、导入、管理已有 Skill；平台治理入口只对管理员显示。"
        >
          <div className="space-y-4 px-6 py-6">
            <div className="grid gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)_minmax(0,1fr)]">
              <Card className="h-full border-border shadow-sm">
                <CardContent className="flex h-full flex-col gap-4 p-5">
                  <div className="space-y-2">
                    <Badge variant="outline" className="text-[10px]">唯一创建入口</Badge>
                    <div className="space-y-1">
                      <div className="text-base font-semibold text-foreground">创建新 Skill</div>
                      <p className="text-sm leading-6 text-muted-foreground">
                        从统一创建向导开始，按业务目标选择通用任务、用药点评、病历方法或简单提示词。
                      </p>
                    </div>
                  </div>

                  <div className="mt-auto flex flex-wrap gap-2">
                    <Button asChild size="sm">
                      <Link href={resolveStudioHref("/skill-studio/ai-create", "studio-start")}>
                        <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                        创建 Skill
                      </Link>
                    </Button>
                    {isAdmin ? (
                      <Button asChild size="sm" variant="outline">
                        <Link href={resolveStudioHref(CLINICAL_QUICK_CREATE_HREF, "studio-start")}>
                          用药点评结构化创建
                        </Link>
                      </Button>
                    ) : null}
                  </div>
                </CardContent>
              </Card>

              <Card className="h-full border-border shadow-sm">
                <CardContent className="flex h-full flex-col gap-4 p-5">
                  <div className="space-y-2">
                    <Badge variant="outline" className="text-[10px]">导入</Badge>
                    <div className="space-y-1">
                      <div className="text-base font-semibold text-foreground">导入 Skill</div>
                      <p className="text-sm leading-6 text-muted-foreground">
                        已经有 GitHub 仓库、网址或本地包时，从这里安装到当前系统。
                      </p>
                    </div>
                  </div>

                  <div className="mt-auto flex flex-wrap gap-2">
                    {IMPORT_ACTIONS.map((action) => (
                      <Button key={action.title} asChild size="sm" variant="outline">
                        <Link href={action.href}>
                          <FileInput className="mr-1.5 h-3.5 w-3.5" />
                          {action.title}
                        </Link>
                      </Button>
                    ))}
                  </div>
                </CardContent>
              </Card>

              <Card className="h-full border-border shadow-sm">
                <CardContent className="flex h-full flex-col gap-4 p-5">
                  <div className="space-y-2">
                    <Badge variant="outline" className="text-[10px]">管理</Badge>
                    <div className="space-y-1">
                      <div className="text-base font-semibold text-foreground">管理已有 Skill</div>
                      <p className="text-sm leading-6 text-muted-foreground">
                        {isAdmin
                          ? "搜索、运行、编辑已有 Skill；临床方法工作台也归在维护入口下。"
                          : "搜索并运行已有 Skill。结构化编辑和临床方法维护由管理员处理。"}
                      </p>
                    </div>
                  </div>

                  <div className="mt-auto flex flex-wrap gap-2">
                    <Button asChild size="sm" variant="outline">
                      <Link href="#my-skills">
                        <Library className="mr-1.5 h-3.5 w-3.5" />
                        我的 Skill
                      </Link>
                    </Button>
                    {isAdmin ? (
                      <Button asChild size="sm" variant="outline">
                        <Link href={resolveStudioHref("/skill-studio/chart", "studio-start")}>
                          临床方法工作台
                        </Link>
                      </Button>
                    ) : null}
                  </div>
                </CardContent>
              </Card>
            </div>

            {isAdmin ? (
              <div className="rounded-2xl border border-border bg-secondary/40 px-4 py-4">
              <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
                <div className="space-y-1">
                  <div className="flex items-center gap-2">
                    <Badge variant="outline" className="text-[10px]">进阶</Badge>
                    <div className="text-base font-semibold text-foreground">流程编排</div>
                  </div>
                  <p className="text-sm leading-6 text-muted-foreground">
                    把多个已有 Skill 组织成可运行流程；适合已经明确步骤的多阶段任务。
                  </p>
                </div>

                <Button asChild size="sm" variant="outline">
                  <Link href={resolveStudioHref("/skill-studio/flow?scope=user", "studio-start")}>
                    <Workflow className="mr-1.5 h-3.5 w-3.5" />
                    新建流程
                  </Link>
                </Button>
              </div>
              </div>
            ) : null}

            {isAdmin ? (
              <div className="rounded-2xl border border-dashed border-border bg-background px-4 py-4">
                <div className="flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <Badge variant="outline" className="text-[10px]">仅管理员</Badge>
                      <div className="text-base font-semibold text-foreground">高级维护与遗留入口</div>
                    </div>
                    <p className="text-sm leading-6 text-muted-foreground">
                      这些入口用于诊断、治理和系统流程维护，不作为普通创建路径。
                    </p>
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <Button asChild size="sm" variant="ghost">
                      <Link href="/skills/nl-author">
                        <Wrench className="mr-1.5 h-3.5 w-3.5" />
                        遗留临床创建/诊断
                      </Link>
                    </Button>
                    <Button asChild size="sm" variant="ghost">
                      <Link href="/skills/type-registry">类型治理</Link>
                    </Button>
                    <Button asChild size="sm" variant="ghost">
                      <Link href="/skills/capability-catalog">能力治理</Link>
                    </Button>
                    <Button asChild size="sm" variant="ghost">
                      <Link href={resolveStudioHref("/skill-studio/flow?scope=system", "studio-start")}>
                        系统流程
                      </Link>
                    </Button>
                  </div>
                </div>
              </div>
            ) : null}
          </div>
        </PageSectionCard>

        {recentWorkCards.length > 0 ? (
          <PageSectionCard
            title="继续最近工作"
            description={`继续最近 ${RECENT_WORK_WINDOW_DAYS} 天内更新的工作项。`}
            action={(
              <div className="flex items-center gap-3">
                {recentWorkOverflowCount > 0 ? (
                  <span className="text-xs text-muted-foreground">
                    另外还有 {recentWorkOverflowCount} 条
                  </span>
                ) : null}
                <Button type="button" variant="ghost" size="sm" className="h-8 px-3 text-xs" onClick={openAllRecentWork}>
                  查看全部最近工作
                </Button>
              </div>
            )}
          >
            <div className="grid gap-4 px-6 py-6 md:grid-cols-2 xl:grid-cols-3">
              {recentWorkCards.map((card) => {
                const updatedAt = formatUpdatedAt(card.skill.updated_at);
                return (
                  <Card key={card.id} className="h-full border-border shadow-sm">
                    <CardContent className="flex h-full flex-col gap-4 p-5">
                      <div className="space-y-2">
                        <div className="flex items-center justify-between gap-3">
                          <Badge variant="outline" className="text-[10px]">{card.badge}</Badge>
                          <span className="text-xs text-muted-foreground">{updatedAt.primary}</span>
                        </div>
                        <div className="space-y-1">
                          <div className="text-sm font-medium text-muted-foreground">{card.title}</div>
                          <div className="text-base font-semibold text-foreground">{card.skill.skill_name}</div>
                          <p className="text-sm leading-6 text-muted-foreground">{card.subtitle}</p>
                        </div>
                      </div>

                      <div className="mt-auto flex items-center justify-between gap-3">
                        <div className="text-xs text-muted-foreground">{updatedAt.secondary || "最近更新"}</div>
                        <Button asChild size="sm" variant="outline">
                          <Link href={card.href}>{card.actionLabel}</Link>
                        </Button>
                      </div>
                    </CardContent>
                  </Card>
                );
              })}
            </div>
          </PageSectionCard>
        ) : null}

        <PageSectionCard
          title="我的技能"
          description="搜索、筛选并继续编辑已有技能。"
        >
          <div id="my-skills" ref={mySkillsSectionRef} className="px-6 py-5">
            <div className="mb-4 space-y-3">
                <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-[minmax(260px,1.6fr)_repeat(5,minmax(0,1fr))]">
                  <div className="space-y-1.5 md:col-span-2 xl:col-span-1">
                    <div className="text-[11px] font-medium text-muted-foreground">搜索</div>
                    <div className="relative">
                      <Search className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-muted-foreground" />
                      <Input
                        className="h-9 pl-9"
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
                  </div>

                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium text-muted-foreground">类型</div>
                    <Select value={filter} onValueChange={(value) => setFilter(value as StudioSkillFilter)}>
                      <SelectTrigger className="h-9 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部类型 ({filterCounts.all})</SelectItem>
                        <SelectItem value="workflow">workflow ({filterCounts.workflow})</SelectItem>
                        <SelectItem value="flow-ready">可转 Flow ({filterCounts["flow-ready"]})</SelectItem>
                        <SelectItem value="other">其他 ({filterCounts.other})</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium text-muted-foreground">状态</div>
                    <Select value={statusFilter} onValueChange={(value) => setStatusFilter(value as StudioStatusFilter)}>
                      <SelectTrigger className="h-9 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部状态 ({statusCounts.all})</SelectItem>
                        <SelectItem value="draft">草稿 ({statusCounts.draft})</SelectItem>
                        <SelectItem value="published">已发布 ({statusCounts.published})</SelectItem>
                        <SelectItem value="archived">已归档 ({statusCounts.archived})</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium text-muted-foreground">可见性</div>
                    <Select value={visibilityFilter} onValueChange={(value) => setVisibilityFilter(value as StudioVisibilityFilter)}>
                      <SelectTrigger className="h-9 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部可见性 ({visibilityCounts.all})</SelectItem>
                        <SelectItem value="personal">个人 ({visibilityCounts.personal})</SelectItem>
                        <SelectItem value="shared">共享 ({visibilityCounts.shared})</SelectItem>
                        <SelectItem value="system">系统 ({visibilityCounts.system})</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium text-muted-foreground">运行态</div>
                    <Select value={runFilter} onValueChange={(value) => setRunFilter(value as StudioRunFilter)}>
                      <SelectTrigger className="h-9 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="all">全部运行态 ({runCounts.all})</SelectItem>
                        <SelectItem value="runnable">可运行 ({runCounts.runnable})</SelectItem>
                        <SelectItem value="blocked">运行受阻 ({runCounts.blocked})</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div className="space-y-1.5">
                    <div className="text-[11px] font-medium text-muted-foreground">排序</div>
                    <Select value={sortMode} onValueChange={(value) => setSortMode(value as StudioSortMode)}>
                      <SelectTrigger className="h-9 text-sm">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="recent">最近更新</SelectItem>
                        <SelectItem value="workflow-first">workflow 优先</SelectItem>
                        <SelectItem value="name">按名称</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                </div>

                <div className="flex flex-wrap gap-2">
                  {hasActiveListControls ? (
                    <Button type="button" variant="ghost" size="sm" onClick={resetListControls}>
                      重置列表
                    </Button>
                  ) : null}
                  <Button type="button" variant="ghost" size="sm" onClick={() => void copyCurrentView()}>
                    复制当前视图
                  </Button>
                </div>

                <div className="space-y-2 rounded-2xl border border-border bg-secondary px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                    <span>当前筛选 {filteredSkills.length} / {skills.length} 条</span>
                    <span>·</span>
                    <span>本页 {pagedSkills.length} 条</span>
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

            {loading ? (
              <p className="text-sm text-muted-foreground">加载中...</p>
            ) : skills.length === 0 ? (
              <EmptyState
                title="暂无技能"
                description="可以从上方的开始新工作入口进入对应工作台。"
                action={(
                  <div className="flex flex-wrap justify-center gap-2">
                    <Link href={resolveStudioHref("/skill-studio/ai-create", "studio-empty")}>
                      <Button size="sm">
                        <Sparkles className="mr-1.5 h-3.5 w-3.5" />
                        创建 Skill
                      </Button>
                    </Link>
                    <Link href="/skills#import-repo">
                      <Button variant="outline" size="sm">
                        <FileInput className="mr-1.5 h-3.5 w-3.5" />
                        导入 Skill
                      </Button>
                    </Link>
                    {isAdmin ? (
                      <Link href={resolveStudioHref("/skill-studio/flow?scope=user", "studio-empty")}>
                        <Button variant="outline" size="sm">
                          <Workflow className="mr-1.5 h-3.5 w-3.5" />
                          新建流程
                        </Button>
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
                    {isAdmin ? (
                      <Link href={withReturnTo("/skill-studio/flow?scope=user", "studio-empty")}>
                        <Button variant="outline" size="sm">新建 Workflow</Button>
                      </Link>
                    ) : null}
                  </div>
                )}
              />
            ) : (
              <>
                <div className="overflow-x-auto rounded-2xl border border-border">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="bg-secondary text-left text-muted-foreground">
                        <th className="px-4 py-2.5 font-medium">名称</th>
                        <th className="px-4 py-2.5 font-medium">类型</th>
                        <th className="px-4 py-2.5 font-medium">状态</th>
                        <th className="px-4 py-2.5 font-medium">可见性</th>
                        <th className="px-4 py-2.5 font-medium">更新时间</th>
                        <th className="px-4 py-2.5 font-medium">操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {pagedSkills.map((skill) => {
                        const skillType = getSkillTypeLabel(skill);
                        const runState = getRunStateMeta(skill);
                        const isWorkflow = isWorkflowSkill(skill);
                        const canFlow = isFlowReadySkill(skill);
                        const canCreateFlow = isAdmin && canFlow && !isWorkflow;
                        const updatedAt = formatUpdatedAt(skill.updated_at);
                        const editHref = withReturnTo(getSkillEditorPath(skill), "studio");
                        return (
                        <tr key={skill.skill_id} className="border-t border-border hover:bg-secondary">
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
                              {canCreateFlow ? <Badge variant="outline" className="text-xs">可转 Flow</Badge> : null}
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
                                <Link
                                  href={getSkillPrimaryRunHref(
                                    skill.skill_id,
                                    skill.preferred_entry_shell ?? null,
                                    skill.launch_contract,
                                  )}
                                >
                                  <Button variant="ghost" size="sm" className="h-7 text-xs">
                                    <Play className="mr-1 h-3.5 w-3.5" />
                                    运行
                                  </Button>
                                </Link>
                              ) : null}
                              {isAdmin ? (
                                <Link href={editHref}>
                                  <Button variant="ghost" size="sm" className="h-7 text-xs">
                                    {getSkillStudioEditorLabel(skill)}
                                  </Button>
                                </Link>
                              ) : null}
                              {canCreateFlow ? (
                                <Link href={withReturnTo(`/skill-studio/flow/${skill.skill_id}`, "studio")}>
                                  <Button variant="ghost" size="sm" className="h-7 text-xs">
                                    创建 Flow 版本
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
                <div className="mt-3 rounded-2xl border border-border bg-background">
                  <DataTablePagination
                    page={currentPage}
                    pageSize={pageSize}
                    total={filteredSkills.length}
                    onPageChange={setCurrentPage}
                    onPageSizeChange={(size) => {
                      setPageSize(size);
                      setCurrentPage(1);
                    }}
                    pageSizeOptions={[...STUDIO_SKILLS_PAGE_SIZE_OPTIONS]}
                  />
                </div>
              </>
            )}
          </div>
        </PageSectionCard>
      </Main>
    </div>
  );
}
