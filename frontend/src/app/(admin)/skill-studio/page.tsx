"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Search, X } from "lucide-react";
import { listSkills, type SkillItem } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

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
];

type StudioSkillFilter = "all" | "workflow" | "flow-ready" | "other";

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

export default function SkillStudioPage() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<StudioSkillFilter>("all");

  useEffect(() => {
    listSkills()
      .then(setSkills)
      .catch(() => setSkills([]))
      .finally(() => setLoading(false));
  }, []);

  const sortedSkills = [...skills].sort((left, right) => {
    const leftTs = left.updated_at ? new Date(left.updated_at).getTime() : 0;
    const rightTs = right.updated_at ? new Date(right.updated_at).getTime() : 0;
    return rightTs - leftTs;
  });
  const workflowCount = skills.filter(isWorkflowSkill).length;
  const flowReadyPromptCount = skills.filter((skill) => isFlowReadySkill(skill) && !isWorkflowSkill(skill)).length;
  const publishedCount = skills.filter((skill) => skill.status === "published").length;
  const filterCounts = {
    all: skills.length,
    workflow: workflowCount,
    "flow-ready": flowReadyPromptCount,
    other: skills.filter((skill) => !isFlowReadySkill(skill)).length,
  };
  const filteredSkills = sortedSkills.filter((skill) => {
    const normalizedQuery = query.trim().toLowerCase();
    const matchesFilter = filter === "all"
      ? true
      : filter === "workflow"
        ? isWorkflowSkill(skill)
        : filter === "flow-ready"
          ? isFlowReadySkill(skill) && !isWorkflowSkill(skill)
          : !isFlowReadySkill(skill);
    if (!matchesFilter) {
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
  });
  const latestWorkflowSkill = sortedSkills.find(isWorkflowSkill) ?? null;
  const latestFlowReadySkill = sortedSkills.find((skill) => isFlowReadySkill(skill) && !isWorkflowSkill(skill)) ?? null;

  return (
    <>
      <Header breadcrumbs={[{ label: "Skill Studio" }]} />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(59,130,246,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Studio Entry</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">Skill Studio</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  从这里进入 Prompt 编辑、AI 对话创建和流程编排入口，快速切换不同的技能创作方式。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">创建模式 {MODE_CARDS.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">技能总数 {skills.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">workflow {workflowCount} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">已发布 {publishedCount} 个</Badge>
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

        <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
          {MODE_CARDS.map((card) => (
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
                  <Link href={card.enabled ? card.href : "#"} className={card.enabled ? "" : "pointer-events-none"}>
                    <Button variant="outline" size="sm">
                      进入{card.title}
                    </Button>
                  </Link>

                  {card.href === "/skill-studio/flow" && latestWorkflowSkill ? (
                    <Link href={`/skill-studio/flow/${latestWorkflowSkill.skill_id}`}>
                      <Button size="sm">继续最近 workflow</Button>
                    </Link>
                  ) : null}
                </div>
              </CardContent>
            </Card>
          ))}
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
                    <Link href={`/skill-studio/flow/${latestWorkflowSkill.skill_id}`} className="mt-3 inline-flex">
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
                    <Link href={`/skill-studio/flow/${latestFlowReadySkill.skill_id}`} className="mt-3 inline-flex">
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
              />
            ) : filteredSkills.length === 0 ? (
              <EmptyState
                title="当前筛选条件下没有技能"
                description="可以清空搜索词，或切换到别的过滤标签继续查看。"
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
                      const isWorkflow = isWorkflowSkill(skill);
                      const canFlow = isFlowReadySkill(skill);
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
                          </div>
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
                          {skill.updated_at ? new Date(skill.updated_at).toLocaleDateString("zh-CN") : "-"}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-1">
                            <Link href={`/skill-studio/prompt/${skill.skill_id}`}>
                              <Button variant="ghost" size="sm" className="h-7 text-xs">Prompt</Button>
                            </Link>
                            {canFlow ? (
                              <Link href={`/skill-studio/flow/${skill.skill_id}`}>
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
