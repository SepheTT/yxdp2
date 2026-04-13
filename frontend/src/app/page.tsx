"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  Activity,
  BookOpen,
  ClipboardList,
  FileText,
  FlaskConical,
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
    desc: "上传文档，运行 AI 技能分析",
    href: "/reviews/new",
    icon: ClipboardList,
    minRole: "member",
  },
  {
    title: "任务看板",
    desc: "查看历史任务结果与报告",
    href: "/reviews",
    icon: FileText,
    minRole: "viewer",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理分析技能",
    href: "/skills",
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
      <Main className="mx-auto max-w-[1400px] flex flex-col gap-[20px]">
        {/* Welcome line */}
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-section-heading text-foreground">
              欢迎回来{user?.display_name ? `，${user.display_name}` : ""}
            </h1>
            <p className="text-caption-light text-muted-foreground mt-1">
              {new Date().toLocaleDateString("zh-CN", { weekday: "long", year: "numeric", month: "long", day: "numeric" })}
            </p>
          </div>
          <div className="flex flex-wrap gap-[8px]">
            {ROLE_LEVELS[role] >= ROLE_LEVELS.member ? (
              <Button size="sm" asChild>
                <Link href="/reviews/new">
                  <ClipboardList className="size-4" />
                  开始新任务
                </Link>
              </Button>
            ) : null}
            <Button variant="outline" size="sm" asChild>
              <Link href="/reviews">查看任务看板</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link href="/chat">打开 AI 对话</Link>
            </Button>
          </div>
        </div>

        {/* Quick links */}
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-[16px]">
          {visibleQuickLinks.map((item) => (
            <Link key={item.href} href={item.href}>
              <div className="group rounded-[12px] border border-border bg-white p-[16px] shadow-sm hover:shadow-lg hover:-translate-y-0.5 transition-all min-h-[120px] flex flex-col justify-between">
                <div className="flex size-[40px] items-center justify-center rounded-md bg-secondary text-muted-foreground">
                  <item.icon className="size-5" />
                </div>
                <div className="mt-[12px]">
                  <div className="text-caption font-semibold text-foreground">{item.title}</div>
                  <div className="text-badge text-muted-foreground mt-[2px]">{item.desc}</div>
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
              <Link href="/reviews">查看全部</Link>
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
                    <Link href="/reviews">去任务看板</Link>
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
                      <Link href="/reviews/new">开始新任务</Link>
                    </Button>
                  ) : null
                }
              />
            </div>
          ) : (
            <div className="divide-y divide-border-faint">
              {recentItems.map((item) => (
                <Link
                  key={item.run_id}
                  href={`/reviews/${item.run_id}`}
                  className="flex items-center gap-[12px] px-[20px] py-[12px] hover:bg-secondary transition-colors"
                >
                  <div className="flex-1 min-w-0">
                    <div className="text-caption font-medium text-foreground truncate">
                      {item.case_name}
                    </div>
                    <div className="text-badge text-muted-foreground mt-[2px]">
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
