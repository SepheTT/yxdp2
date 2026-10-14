"use client";
import { skillRunDetailHref } from "@/lib/skill-studio-navigation";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import {
  Activity,
  ArchiveRestore,
  BookOpen,
  Briefcase,
  FileText,
  FlaskConical,
  MessageSquare,
  Plus,
  Rocket,
  Settings,
  Store,
} from "lucide-react";
import { type ReviewListItem, getFeatureFlagsResult, listSkillRuns } from "@/lib/api";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAuth } from "@/lib/auth-context";
import { PortalLoading } from "@/components/portal/portal-loading";
import { getSkillRunStatusMeta } from "@/components/skill-run/skillRunStatus";
import { getSkillRunDisplaySubtitle, getSkillRunDisplayTitle } from "@/lib/skill-run-display";
import { buildHomeCapabilityLinks, type HomeFeatureFlags } from "@/lib/home-capability-links";
import { canAccessProductCapability, matchProductCapability } from "@/lib/product-capabilities";

type AppRole = "viewer" | "member" | "admin";

const ROLE_LEVELS: Record<AppRole, number> = {
  viewer: 0,
  member: 1,
  admin: 2,
};

const ROLE_LABEL: Record<AppRole, string> = {
  viewer: "只读用户",
  member: "成员",
  admin: "管理员",
};

const QUICK_LINK_ICONS = {
  chat: MessageSquare,
  capability: Briefcase,
  market: Store,
  create: Plus,
  tasks: FileText,
  knowledge: BookOpen,
  management: Settings,
};

const ADMIN_SHORTCUTS = [
  { label: "沙箱测试", href: "/sandbox", icon: FlaskConical },
  { label: "发布中心", href: "/releases", icon: Rocket },
  { label: "内容发布", href: "/skill-assets", icon: ArchiveRestore },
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
  const { user, loading } = useAuth();
  const router = useRouter();
  const role = (user?.role ?? "member") as AppRole;
  // / 现在是"入口收口页"：判定完成前不渲染老首页，免得先闪一下 dashboard 再跳走
  const [entryChecked, setEntryChecked] = useState(false);
  const [featureFlags, setFeatureFlags] = useState<HomeFeatureFlags>({ chat: false, skill_market: false, skill_studio: false });
  const visibleQuickLinks = buildHomeCapabilityLinks(role, featureFlags);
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

  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then((result) => {
      if (active) setFeatureFlags({
        chat: result.flags.chat,
        skill_market: result.flags.skill_market,
        skill_studio: result.flags.skill_studio,
      });
    });
    return () => { active = false; };
  }, []);

  // 打开应用的第一个页面统一是新的 /chat 初始页：这里是唯一的收口点。
  // 判定刻意与 AuthGuard 同源（同一份 registry 谓词 + 同一个 chat 开关）：
  // 只要开关没开、或 AuthGuard 不会放行 /chat，就老实留在老首页 ——
  // 否则 / → /chat → 被 AuthGuard 弹回 / 会变成死循环。
  useEffect(() => {
    if (loading) return;
    if (!user) {
      setEntryChecked(true);
      return;
    }
    let active = true;
    void getFeatureFlagsResult().then((result) => {
      if (!active) return;
      const chatCapability = matchProductCapability("/chat");
      const chatAllowed = result.flags.chat && (
        !chatCapability || canAccessProductCapability(chatCapability, {
          role,
          accessProfile: user.access_profile,
          isDepartmentHead: user.is_department_head,
          isClinicalReviewer: user.is_clinical_reviewer,
        })
      );
      if (chatAllowed) {
        router.replace("/chat");
        return;
      }
      setEntryChecked(true);
    });
    return () => { active = false; };
  }, [loading, role, router, user]);

  if (loading || !entryChecked) {
    // 入口等待态同样用品牌加载动画（原来是一个 Tailwind 转圈）
    return <PortalLoading />;
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "首页" }]} />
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
            {role !== "viewer" && featureFlags.chat ? (
              <Button size="sm" asChild>
                <Link href="/chat">
                  <MessageSquare className="size-4" />
                  直接说需求
                </Link>
              </Button>
            ) : null}
            <Button variant="outline" size="sm" asChild>
              <Link href="/my-skills">选择能力</Link>
            </Button>
            <Button variant="outline" size="sm" asChild>
              <Link href="/skill-runs">查看任务</Link>
            </Button>
          </div>
        </div>

        <PageSectionCard
          title="常用入口"
          description={`${ROLE_LABEL[role]}当前可达的能力、任务、知识与管理入口。`}
          contentClassName="divide-y divide-faint"
        >
          {visibleQuickLinks.map((item) => (
            <Link key={item.href} href={item.href} className="flex items-center gap-3 px-5 py-3 transition-colors hover:bg-surface-hover">
              <div className="flex size-9 shrink-0 items-center justify-center rounded-sm border border-faint bg-surface-subtle text-muted-foreground">{(() => { const Icon = QUICK_LINK_ICONS[item.icon]; return <Icon className="size-4" />; })()}</div>
              <div className="min-w-0 flex-1"><div className="text-body-medium text-foreground">{item.title}</div><div className="truncate text-caption-light text-muted-foreground">{item.desc}</div></div>
              <span className="text-muted-foreground" aria-hidden="true">→</span>
            </Link>
          ))}
        </PageSectionCard>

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
                  ROLE_LEVELS[role] >= ROLE_LEVELS.member && featureFlags.chat ? (
                      <Button variant="accent" size="sm" asChild>
                      <Link href="/chat">直接说需求</Link>
                    </Button>
                  ) : null
                }
              />
            </div>
          ) : (
            <div className="divide-y divide-faint">
              {recentItems.map((item) => {
                const statusMeta = getSkillRunStatusMeta(item.status);
                const displayTitle = getSkillRunDisplayTitle(item);
                const displaySubtitle = getSkillRunDisplaySubtitle(item);
                return (
                <Link
                  key={item.run_id}
                  href={skillRunDetailHref(item.run_id, "/")}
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
