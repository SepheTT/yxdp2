"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, FileInput, Loader2, Sparkles, Workflow } from "lucide-react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { listCapabilityLibrary, type CapabilityLibraryItem } from "@/lib/api";

const START_ENTRIES = [
  {
    title: "创建能力",
    description: "描述一个可以独立运行、复用和持续迭代的工作能力。",
    hint: "适合问答、审查、分析和内容生成",
    href: "/skill-studio/create?returnTo=%2Fskill-studio",
    Icon: Sparkles,
  },
  {
    title: "创建流程",
    description: "描述一个完整工作目标，让流程独立接收输入并产出结果。",
    hint: "既可组合能力，也可直接使用基础步骤",
    href: "/skill-studio/create?mode=workflow&returnTo=%2Fskill-studio",
    Icon: Workflow,
  },
  {
    title: "导入能力",
    description: "从本地文件、网址或仓库检测并创建个人草稿。",
    hint: "确认前只检测，不创建也不发布",
    href: "/skill-studio/import",
    Icon: FileInput,
  },
] as const;

function formatUpdatedAt(value?: string | null): string {
  if (!value) return "更新时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toLocaleDateString("zh-CN")} ${date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}`;
}

function lifecycleLabel(item: CapabilityLibraryItem): string {
  if (item.lifecycle.has_published_version && item.lifecycle.has_unpublished_changes) return "已发布 · 有未发布更改";
  if (item.lifecycle.status === "archived") return "已归档";
  if (item.lifecycle.has_published_version) return "已发布";
  return "个人草稿";
}

export default function SkillStudioPage(): JSX.Element {
  const [recent, setRecent] = useState<CapabilityLibraryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);

  useEffect(() => {
    let active = true;
    void listCapabilityLibrary({ relation: "created", sort: "updated_at", page: 1, page_size: 6 })
      .then((result) => {
        if (active) setRecent(result.items.slice(0, 6));
      })
      .catch(() => {
        if (active) setLoadFailed(true);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, []);

  return (
    <>
      <Header fixed breadcrumbs={[{ label: "能力", href: "/my-skills" }, { label: "创作中心" }]} />
      <Main className="max-w-[1180px] space-y-8">
        <section className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h1 className="text-page-title">创作中心</h1>
            <p className="mt-2 text-body text-muted-foreground">创建或导入能力与流程，所有新内容先保存为你的个人草稿。</p>
          </div>
          <Button asChild variant="outline" className="self-start sm:self-auto">
            <Link href="/my-skills">返回我的能力<ArrowRight className="size-4" /></Link>
          </Button>
        </section>

        <section aria-labelledby="start-new-work" className="space-y-4">
          <div>
            <h2 id="start-new-work" className="text-lg font-semibold text-foreground">开始新工作</h2>
            <p className="mt-1 text-sm text-muted-foreground">选择一种入口，系统会引导你形成可继续编辑的草稿。</p>
          </div>
          <div className="grid gap-4 md:grid-cols-3">
            {START_ENTRIES.map(({ title, description, hint, href, Icon }) => (
              <Link key={title} href={href} className="group block rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2">
                <Card className="h-full min-h-[196px] gap-0 rounded-md border-border bg-surface p-5 shadow-sm transition-colors group-hover:border-primary group-hover:bg-surface-raised">
                  <span className="flex size-10 items-center justify-center rounded-md border border-border bg-accent text-primary">
                    <Icon className="size-5" aria-hidden="true" />
                  </span>
                  <h3 className="mt-5 text-card-title text-foreground">{title}</h3>
                  <p className="mt-2 text-sm leading-6 text-muted-foreground">{description}</p>
                  <div className="mt-auto flex items-center justify-between gap-3 pt-5 text-xs text-text-tertiary">
                    <span>{hint}</span>
                    <ArrowRight className="size-4 shrink-0 text-primary transition-transform group-hover:translate-x-0.5" />
                  </div>
                </Card>
              </Link>
            ))}
          </div>
          <Button asChild variant="ghost"><Link href="/skill-studio/ai-create?kind=skill&returnTo=%2Fskill-studio">专业模式</Link></Button>
        </section>

        <section aria-labelledby="recent-work" className="space-y-4">
          <div className="flex items-end justify-between gap-3">
            <div>
              <h2 id="recent-work" className="text-lg font-semibold text-foreground">继续最近工作</h2>
              <p className="mt-1 text-sm text-muted-foreground">只显示你最近创建或修改的内容，最多 6 条。</p>
            </div>
            <Button variant="ghost" size="sm" asChild><Link href="/my-skills?relation=created">查看全部</Link></Button>
          </div>

          {loading ? (
            <div className="flex min-h-28 items-center justify-center rounded-md border border-border bg-surface text-sm text-muted-foreground">
              <Loader2 className="mr-2 size-4 animate-spin" />正在加载最近工作
            </div>
          ) : loadFailed ? (
            <div className="rounded-md border border-danger-border bg-danger-bg px-4 py-5 text-sm text-danger-fg">最近工作暂时加载失败，不影响上方创建与导入入口。</div>
          ) : recent.length === 0 ? (
            <div className="rounded-md border border-dashed border-border bg-surface-subtle px-5 py-8 text-center text-sm text-muted-foreground">还没有个人草稿。从上方任一入口开始创建。</div>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
              {recent.map((item) => (
                <Card key={item.skill_id} className="gap-0 rounded-md border-border bg-surface p-4 shadow-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">{item.ability_kind === "workflow" ? "流程" : "能力"}</Badge>
                    <Badge variant={item.lifecycle.has_published_version ? "success" : "secondary"}>{lifecycleLabel(item)}</Badge>
                  </div>
                  <h3 className="mt-3 line-clamp-1 text-card-title text-foreground">{item.display.name}</h3>
                  <p className="mt-1 text-xs text-muted-foreground">{formatUpdatedAt(item.updated_at)}</p>
                  <div className="mt-4">
                    {item.authoring.editor_url ? (
                      <Button asChild size="sm" variant="outline" className="w-full">
                        <Link href={item.authoring.editor_url}>继续编辑<ArrowRight className="size-4" /></Link>
                      </Button>
                    ) : (
                      <div className="rounded-sm bg-surface-subtle px-3 py-2 text-center text-xs text-muted-foreground">
                        {item.authoring.blocked_reason === "admin_editor_only" ? "该类型需管理员编辑" : "当前没有可编辑草稿"}
                      </div>
                    )}
                  </div>
                </Card>
              ))}
            </div>
          )}
        </section>
      </Main>
    </>
  );
}
