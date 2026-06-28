"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  Activity,
  ArchiveRestore,
  BookOpen,
  ClipboardList,
  FileText,
  FlaskConical,
  MessageSquare,
  Rocket,
  Settings,
} from "lucide-react";
import { type ReviewListItem, listSkillRuns } from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAuth } from "@/lib/auth-context";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { getSkillRunDisplaySubtitle, getSkillRunDisplayTitle } from "@/lib/skill-run-display";

type AppRole = "viewer" | "member" | "admin";

type DashboardLink = {
  title: string;
  desc: string;
  href: string;
  icon: typeof ClipboardList;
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

const QUICK_LINKS: DashboardLink[] = [
  {
    title: "直接说需求",
    desc: "从一句话开始，上传文件后让 AI 助手规划下一步",
    href: "/chat",
    icon: MessageSquare,
    minRole: "member",
  },
  {
    title: "查看任务",
    desc: "回到历史结果、报告、失败原因和产出文件",
    href: "/skill-runs",
    icon: FileText,
    minRole: "viewer",
  },
  {
    title: "浏览能力",
    desc: "了解每个能力适合做什么、需要什么输入",
    href: "/my-skills",
    icon: ClipboardList,
    minRole: "member",
  },
  {
    title: "配置系统",
    desc: "管理模型、互联网检索和平台开关",
    href: "/admin-settings",
    icon: Settings,
    minRole: "admin",
  },
  {
    title: "知识库",
    desc: "上传领域文档，构建知识库",
    href: "/kb",
    icon: BookOpen,
    minRole: "admin",
  },
];

const ADMIN_SHORTCUTS = [
  { label: "沙箱测试", href: "/sandbox", icon: FlaskConical },
  { label: "发布中心", href: "/releases", icon: Rocket },
  { label: "能力资产", href: "/skill-assets", icon: ArchiveRestore },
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
        const result = await listSkillRuns({ page: 1, page_size: 5 });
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
      <Main className="mx-auto flex max-w-[1400px] flex-col gap-[20px]">
        {/* Welcome line */}
        <div className="flex flex-col gap-4 rounded-md border border-border bg-surface px-[20px] py-[18px] shadow-sm sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-page-title text-foreground">
              欢迎回来{user?.display_name ? `，${user.display_name}` : ""}
            </h1>
            <p className="text-caption-light text-muted-foreground mt-1">
              {new Date().toLocaleDateString("zh-CN", { weekday: "long", year: "numeric", month: "long", day: "numeric" })}
            </p>
          </div>
          <div className="flex flex-wrap gap-[8px]">
            {ROLE_LEVELS[role] >= ROLE_LEVELS.member ? (
              <Button size="sm" asChild>
                <Link href="/chat">
                  <MessageSquare className="size-4" />
                  直接说需求
                </Link>
              </Button>
            ) : null}
            <Button variant="outline" size="sm" asChild>
              <Link href="/my-skills">浏览能力</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link href="/skill-runs">查看任务</Link>
            </Button>
          </div>
        </div>

        {/* Quick links */}
        <div className="grid grid-cols-1 gap-[14px] sm:grid-cols-2 xl:grid-cols-5">
          {visibleQuickLinks.map((item) => (
            <Link key={item.href} href={item.href}>
              <div className="group flex min-h-[118px] flex-col justify-between rounded-md border border-border bg-surface p-[16px] shadow-sm transition-colors hover:border-border-loud hover:bg-surface-raised">
                <div className="flex size-[38px] items-center justify-center rounded-sm border border-border-faint bg-surface-subtle text-muted-foreground transition-colors group-hover:text-[#0B8798]">
                  <item.icon className="size-5" />
                </div>
                <div className="mt-[12px]">
                  <div className="text-card-title text-foreground">{item.title}</div>
                  <div className="mt-[3px] text-caption-light text-muted-foreground">{item.desc}</div>
                </div>
              </div>
            </Link>
          ))}
        </div>

        {/* Recent tasks */}
        <PageSectionCard
          title="最近任务"
          description="最近 5 条任务记录，方便快速回到工作流。"
          action={
            <Button variant="ghost" size="sm" asChild>
              <Link href="/skill-runs">查看全部</Link>
            </Button>
          }
        >
          {loadingRecent ? (
            <SectionSkeleton variant="table" rows={4} />
          ) : recentError ? (
            <div className="px-[20px] py-[20px]">
              <EmptyState
                title="最近任务加载失败"
                description={recentError}
                action={
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/skill-runs">去任务看板</Link>
                  </Button>
                }
              />
            </div>
          ) : recentItems.length === 0 ? (
            <div className="px-[20px] py-[20px]">
              <EmptyState
                title="还没有最近任务"
                description="创建首个任务后，这里会展示最近的运行记录。"
                action={
                  ROLE_LEVELS[role] >= ROLE_LEVELS.member ? (
                      <Button variant="accent" size="sm" asChild>
                      <Link href="/chat">直接说需求</Link>
                    </Button>
                  ) : null
                }
              />
            </div>
          ) : (
            <div className="divide-y divide-border-faint">
              {recentItems.map((item) => {
                const statusMeta = getSkillRunStatusMeta(item.status);
                const displayTitle = getSkillRunDisplayTitle(item);
                const displaySubtitle = getSkillRunDisplaySubtitle(item);
                return (
                <Link
                  key={item.run_id}
                  href={`/skill-runs/${item.run_id}`}
                  className="flex items-center gap-[12px] px-[20px] py-[13px] transition-colors hover:bg-surface-hover"
                >
                  <div className="flex-1 min-w-0">
                    <div className="text-[13px] font-medium text-foreground truncate">
                      {displayTitle}
                    </div>
                  <div className="text-caption-light text-muted-foreground mt-[2px]">
                      {displaySubtitle} · {formatDateTime(item.created_at)}
                    </div>
                  </div>
                  <Badge variant={statusMeta.badge}>
                    {statusMeta.label}
                  </Badge>
                </Link>
                );
              })}
            </div>
          )}
        </PageSectionCard>

        {/* Admin tools */}
        {role === "admin" ? (
          <PageSectionCard
            title="管理工具"
            description="集中展示当前角色可用的管理入口。"
            contentClassName="px-[20px] py-[16px]"
          >
            <div className="flex flex-wrap gap-[8px]">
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
      </Main>
    </>
  );
}
