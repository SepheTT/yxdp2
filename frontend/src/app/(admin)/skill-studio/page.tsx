"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { listSkills, type SkillItem } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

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

export default function SkillStudioPage() {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    listSkills()
      .then(setSkills)
      .catch(() => setSkills([]))
      .finally(() => setLoading(false));
  }, []);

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
                <div className="text-xs font-medium tracking-wide text-muted-foreground">我的技能</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{skills.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">入口下方会继续显示现有技能清单。</div>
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
              <Link href={card.enabled ? card.href : "#"} className={card.enabled ? "" : "pointer-events-none"}>
                <CardHeader className="border-b border-border/70 bg-muted/20">
                  <div className="flex items-center justify-between">
                    <div className="text-sm font-medium text-muted-foreground">{card.icon}</div>
                    {card.badge ? <Badge variant={card.badgeVariant} className="text-xs">{card.badge}</Badge> : null}
                  </div>
                  <CardTitle className="mt-3 text-base">{card.title}</CardTitle>
                </CardHeader>
                <CardContent className="pt-4">
                  <p className="text-sm text-muted-foreground">{card.description}</p>
                </CardContent>
              </Link>
            </Card>
          ))}
        </div>

        <PageSectionCard
          title="我的技能"
          description="沿用现有 skill 列表接口，方便直接跳入编辑器。"
        >
          <div className="px-6 py-5">
            {loading ? (
              <p className="text-sm text-muted-foreground">加载中...</p>
            ) : skills.length === 0 ? (
              <EmptyState
                title="暂无技能"
                description="点击上方任一创建模式，就可以开始建立第一个技能。"
              />
            ) : (
              <div className="overflow-x-auto rounded-2xl border border-border/70">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="bg-muted/20 text-left text-muted-foreground">
                      <th className="px-4 py-2.5 font-medium">名称</th>
                      <th className="px-4 py-2.5 font-medium">类型</th>
                      <th className="px-4 py-2.5 font-medium">状态</th>
                      <th className="px-4 py-2.5 font-medium">更新时间</th>
                      <th className="px-4 py-2.5 font-medium">操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {skills.map((skill) => (
                      <tr key={skill.skill_id} className="border-t border-border/70 hover:bg-muted/20">
                        <td className="px-4 py-2.5 font-medium text-foreground">{skill.skill_name}</td>
                        <td className="px-4 py-2.5">
                          <Badge
                            variant={skill.execution_profile === "medical_strict" ? "destructive" : "secondary"}
                            className="text-xs"
                          >
                            {skill.execution_profile === "medical_strict" ? "医学" : "通用"}
                          </Badge>
                        </td>
                        <td className="px-4 py-2.5">
                          <Badge variant={skill.status === "published" ? "success" : "outline"} className="text-xs">
                            {skill.status}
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
                            {skill.execution_profile === "general_flexible" ? (
                              <Link href={`/skill-studio/flow/${skill.skill_id}`}>
                                <Button variant="ghost" size="sm" className="h-7 text-xs">Flow</Button>
                              </Link>
                            ) : null}
                          </div>
                        </td>
                      </tr>
                    ))}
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
