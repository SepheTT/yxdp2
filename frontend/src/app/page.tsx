"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  Activity,
  BookOpen,
  ChevronRight,
  ClipboardList,
  FileText,
  FlaskConical,
  Loader2,
  Rocket,
  Settings,
} from "lucide-react";
import { type ReviewListItem, listReviews } from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAuth } from "@/lib/auth-context";

type AppRole = "viewer" | "member" | "admin";

type DashboardLink = {
  title: string;
  desc: string;
  href: string;
  icon: React.ReactNode;
  minRole: AppRole;
};

const ROLE_LEVELS: Record<AppRole, number> = {
  viewer: 0,
  member: 1,
  admin: 2,
};

const ROLE_LABEL: Record<AppRole, string> = {
  viewer: "访客",
  member: "成员",
  admin: "管理员",
};

const STATUS_META: Record<string, { badge: "secondary" | "info" | "success" | "danger" | "warning"; label: string }> = {
  queued: { badge: "secondary", label: "排队中" },
  running: { badge: "info", label: "运行中" },
  success: { badge: "success", label: "成功" },
  failed: { badge: "danger", label: "失败" },
  blocked: { badge: "warning", label: "阻断" },
};

const QUICK_LINKS: DashboardLink[] = [
  {
    title: "开始任务",
    desc: "上传医疗文档，运行智能分析",
    href: "/reviews/new",
    icon: <ClipboardList className="size-5 text-primary" />,
    minRole: "member",
  },
  {
    title: "任务看板",
    desc: "查看历史任务结果与报告",
    href: "/reviews",
    icon: <FileText className="size-5 text-muted-foreground" />,
    minRole: "viewer",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理分析技能",
    href: "/skills",
    icon: <Settings className="size-5 text-muted-foreground" />,
    minRole: "admin",
  },
  {
    title: "知识库",
    desc: "上传知识文档与参考文献",
    href: "/kb",
    icon: <BookOpen className="size-5 text-muted-foreground" />,
    minRole: "admin",
  },
];

const ADMIN_SHORTCUTS = [
  { label: "沙箱测试", href: "/sandbox", icon: FlaskConical },
  { label: "发布中心", href: "/releases", icon: Rocket },
  { label: "运行审计", href: "/audits", icon: Activity },
];

function formatDateTime(value: string): string {
  try {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) {
      return value;
    }
    return date.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

export default function HomePage() {
  const { user } = useAuth();
  const role = (user?.role ?? "member") as AppRole;
  const visibleQuickLinks = QUICK_LINKS.filter(
    (item) => ROLE_LEVELS[role] >= ROLE_LEVELS[item.minRole],
  );
  const [recentItems, setRecentItems] = useState<ReviewListItem[]>([]);
  const [loadingRecent, setLoadingRecent] = useState(true);
  const [recentError, setRecentError] = useState("");

  useEffect(() => {
    let active = true;

    async function loadRecentTasks(): Promise<void> {
      setLoadingRecent(true);
      setRecentError("");
      try {
        const result = await listReviews({ page: 1, page_size: 5 });
        if (!active) {
          return;
        }
        setRecentItems(result.items);
      } catch (error) {
        if (!active) {
          return;
        }
        setRecentError(error instanceof Error ? error.message : "加载最近任务失败");
      } finally {
        if (active) {
          setLoadingRecent(false);
        }
      }
    }

    void loadRecentTasks();
    return () => {
      active = false;
    };
  }, []);

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }]} />
      <Main>
        <div className="mx-auto flex max-w-[1400px] flex-col gap-6">
          <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1.15fr)_420px]">
            <section className="relative overflow-hidden rounded-[10px] border border-border bg-card">
              <div className="absolute inset-0 bg-[radial-gradient(circle_at_top_left,rgba(15,118,110,0.16),transparent_42%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))]" />
              <div className="absolute right-[-60px] top-[-40px] size-[220px] rounded-full border border-primary/15 bg-primary/5 blur-2xl" />
              <div className="relative flex h-full flex-col justify-between gap-8 px-6 py-8 sm:px-8 lg:px-10">
                <div className="space-y-4">
                  <div className="inline-flex items-center gap-2 rounded-full border border-border bg-background/80 px-3 py-1 text-xs font-medium text-muted-foreground backdrop-blur">
                    <Activity className="size-3.5 text-primary" />
                    MedAI OS 工作台
                  </div>
                  <div className="space-y-3">
                    <h1 className="text-3xl font-semibold tracking-tight text-foreground sm:text-4xl">
                      {user?.display_name ? `${user.display_name}，` : ""}
                      继续推进今天的药学点评工作
                    </h1>
                    <p className="max-w-[58ch] text-sm leading-relaxed text-muted-foreground sm:text-base">
                      上传病历文档，运行循证分析，查看结构化 findings 与报告，并快速回到最近的关键入口。
                    </p>
                  </div>
                </div>

                <div className="flex flex-col gap-4">
                  <div className="flex flex-wrap gap-3">
                    {ROLE_LEVELS[role] >= ROLE_LEVELS.member ? (
                      <Button size="lg" asChild>
                        <Link href="/reviews/new">
                          <ClipboardList className="size-4" />
                          开始新任务
                        </Link>
                      </Button>
                    ) : null}
                    <Button variant="outline" size="lg" asChild>
                      <Link href="/reviews">查看任务看板</Link>
                    </Button>
                    <Button variant="outline" size="lg" asChild>
                      <Link href="/chat">打开 AI 对话</Link>
                    </Button>
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <Badge variant="secondary">当前角色: {ROLE_LABEL[role]}</Badge>
                    <Badge variant="secondary">可用入口: {visibleQuickLinks.length}</Badge>
                    {role === "admin" ? (
                      <Badge variant="info">管理员模式已启用</Badge>
                    ) : null}
                  </div>
                </div>
              </div>
            </section>

            <PageSectionCard
              title="最近任务"
              description="基于现有任务列表接口读取最近 5 条，方便快速回到工作流。"
              action={
                <Button variant="ghost" size="sm" asChild>
                  <Link href="/reviews">查看全部</Link>
                </Button>
              }
            >
              {loadingRecent ? (
                <SectionSkeleton variant="table" rows={4} />
              ) : recentError ? (
                <div className="px-6 py-6">
                  <EmptyState
                    title="最近任务加载失败"
                    description={recentError}
                    action={
                      <Button variant="outline" size="sm" asChild>
                        <Link href="/reviews">去任务看板</Link>
                      </Button>
                    }
                  />
                </div>
              ) : recentItems.length === 0 ? (
                <div className="px-6 py-6">
                  <EmptyState
                    title="还没有最近任务"
                    description="创建首个任务后，这里会展示最近的运行记录。"
                    action={
                      ROLE_LEVELS[role] >= ROLE_LEVELS.member ? (
                        <Button variant="accent" size="sm" asChild>
                          <Link href="/reviews/new">开始新任务</Link>
                        </Button>
                      ) : null
                    }
                  />
                </div>
              ) : (
                <div className="divide-y divide-border/80">
                  {recentItems.map((item) => (
                    <Link
                      key={item.run_id}
                      href={`/reviews/${item.run_id}`}
                      className="flex items-start gap-3 px-6 py-4 transition-colors hover:bg-muted/20"
                    >
                      <div className="min-w-0 flex-1 space-y-1.5">
                        <div className="line-clamp-1 text-sm font-medium text-foreground">
                          {item.case_name}
                        </div>
                        <div className="line-clamp-1 text-xs text-muted-foreground">
                          {item.patient_id_masked} · {formatDateTime(item.created_at)}
                        </div>
                      </div>
                      <Badge variant={STATUS_META[item.status]?.badge ?? "secondary"}>
                        {STATUS_META[item.status]?.label ?? item.status}
                      </Badge>
                    </Link>
                  ))}
                </div>
              )}
            </PageSectionCard>
          </div>

          <PageSectionCard
            title="常用入口"
            description="按当前角色展示可访问模块，先覆盖高频路径。"
            contentClassName="px-6 py-6"
          >
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
              {visibleQuickLinks.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="group flex min-h-[132px] flex-col justify-between rounded-[8px] border border-border bg-muted/20 p-4 transition-all hover:border-primary/30 hover:bg-card hover:shadow-sm"
                >
                  <div className="space-y-3">
                    <div className="inline-flex size-10 items-center justify-center rounded-[8px] border border-border bg-background">
                      {item.icon}
                    </div>
                    <div className="space-y-1">
                      <div className="text-sm font-medium text-foreground">{item.title}</div>
                      <p className="text-sm leading-relaxed text-muted-foreground">{item.desc}</p>
                    </div>
                  </div>
                  <div className="mt-4 inline-flex items-center gap-1 text-sm text-primary">
                    进入模块
                    <ChevronRight className="size-4 transition-transform group-hover:translate-x-0.5" />
                  </div>
                </Link>
              ))}
            </div>
          </PageSectionCard>

          {role === "admin" ? (
            <PageSectionCard
              title="管理工具"
              description="集中展示当前角色可用的管理入口。"
              contentClassName="px-6 py-6"
            >
              <div className="flex flex-wrap gap-2">
                {ADMIN_SHORTCUTS.map((item) => (
                  <Button key={item.href} variant="outline" size="sm" asChild>
                    <Link href={item.href}>
                      <item.icon className="size-4" />
                      {item.label}
                    </Link>
                  </Button>
                ))}
              </div>
            </PageSectionCard>
          ) : null}
        </div>
      </Main>
    </>
  );
}
