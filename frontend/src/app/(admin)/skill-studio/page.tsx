"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowRight, Loader2, Sparkles } from "lucide-react";

import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { getCapabilityCardEdit } from "@/lib/capability-editor";
import { listCapabilityLibrary, type CapabilityLibraryItem } from "@/lib/api";

const START_ENTRIES = [{title: "写病历报告", description: "写下工作说明，选一份病历，试着生成一份报告。",
  hint: "可先保存工作说明", href: "/skill-studio/create?entry=record-writing&returnTo=%2Fskill-studio", Icon: Sparkles}, {title: "新建能力", description: "像交代同事一样写下工作要求，随时保存，回来继续。",
  hint: "先说需求，再核对做法、试用和发布", href: "/skill-studio/create?returnTo=%2Fskill-studio", Icon: Sparkles}] as const;

function formatUpdatedAt(value?: string | null): string {
  if (!value) return "更新时间未知";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return `${date.toLocaleDateString("zh-CN")} ${date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })}`;
}

function lifecycleLabel(item: CapabilityLibraryItem, hasEditableDraft: boolean): string {
  if (item.lifecycle.status === "archived") return "已归档";
  if (item.lifecycle.has_published_version) return hasEditableDraft ? "已发布 · 有草稿" : "已发布";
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
            <p className="mt-2 text-body text-muted-foreground">创建或导入能力，所有新内容先保存为你的个人草稿。</p>
          </div>
          <Button asChild variant="outline" className="self-start sm:self-auto">
            <Link href="/my-skills">返回能力<ArrowRight className="size-4" /></Link>
          </Button>
        </section>

        <section aria-labelledby="start-new-work" className="space-y-4">
          <div>
            <h2 id="start-new-work" className="text-lg font-semibold text-foreground">开始新工作</h2>
            <p className="mt-1 text-sm text-muted-foreground">先写下你想完成的工作，后面再逐步核对。</p>
          </div>
          <div className="grid max-w-4xl gap-4 md:grid-cols-2">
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
          <Link className="inline-block text-sm text-primary underline" href="/skill-studio/import">导入已有能力</Link>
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
            <div className="rounded-md border border-dashed border-border bg-surface-subtle px-5 py-8 text-center text-sm text-muted-foreground">还没有最近工作。从上方“新建能力”开始。</div>
          ) : (
            <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
              {recent.map((item) => {
                const edit = getCapabilityCardEdit(item);
                const view = item.authoring.view_url || `/skills/${encodeURIComponent(item.skill_id)}?returnTo=%2Fskill-studio`;
                return (
                  <Card key={item.skill_id} className="gap-0 rounded-md border-border bg-surface p-4 shadow-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      {item.ability_kind === "workflow" && <Badge variant="outline">流程</Badge>}
                      <Badge variant={item.lifecycle.has_published_version && item.lifecycle.status !== "archived" ? "success" : "secondary"}>{lifecycleLabel(item, edit.hasEditableDraft)}</Badge>
                    </div>
                    <h3 className="mt-3 line-clamp-1 text-card-title text-foreground">{item.display.name}</h3>
                    <p className="mt-1 text-xs text-muted-foreground">{formatUpdatedAt(item.updated_at)}</p>
                    <div className="mt-4">
                      <Button asChild size="sm" variant="outline" className="w-full">
                        <Link href={edit.href || view}>{edit.href ? edit.label : "查看详情"}<ArrowRight className="size-4" /></Link>
                      </Button>
                    </div>
                  </Card>
                );
              })}
            </div>
          )}
        </section>
      </Main>
    </>
  );
}
