"use client";

import Link from "next/link";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth-context";
import {
  ClipboardList,
  FileText,
  Settings,
  BookOpen,
  FlaskConical,
  Rocket,
  Activity,
  ChevronRight,
} from "lucide-react";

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

const QUICK_LINKS: DashboardLink[] = [
  {
    title: "开始任务",
    desc: "上传医疗文档，运行智能分析",
    href: "/reviews/new",
    icon: <ClipboardList className="size-5 text-teal-600" />,
    minRole: "member",
  },
  {
    title: "任务看板",
    desc: "查看历史任务结果与报告",
    href: "/reviews",
    icon: <FileText className="size-5 text-slate-500" />,
    minRole: "viewer",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理分析技能",
    href: "/skills",
    icon: <Settings className="size-5 text-slate-500" />,
    minRole: "admin",
  },
  {
    title: "知识库",
    desc: "上传知识文档与参考文献",
    href: "/kb",
    icon: <BookOpen className="size-5 text-slate-500" />,
    minRole: "admin",
  },
];

const ADMIN_SHORTCUTS = [
  { label: "沙箱测试", href: "/sandbox", icon: FlaskConical },
  { label: "发布中心", href: "/releases", icon: Rocket },
  { label: "运行审计", href: "/audits", icon: Activity },
];

export default function HomePage() {
  const { user } = useAuth();
  const role = (user?.role ?? "member") as AppRole;
  const visibleQuickLinks = QUICK_LINKS.filter(
    (item) => ROLE_LEVELS[role] >= ROLE_LEVELS[item.minRole]
  );

  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }]} />
      <Main>
        <div className="max-w-[1400px] mx-auto">
          {/* Hero area — asymmetric split */}
          <div className="grid grid-cols-1 lg:grid-cols-[1fr_340px] gap-8 mb-10">
            {/* Left — welcome + primary CTA */}
            <div className="flex flex-col justify-center py-6">
              <h1 className="text-3xl font-semibold tracking-tight text-foreground mb-2">
                {user?.display_name ? `${user.display_name}，` : ""}欢迎回来
              </h1>
              <p className="text-muted-foreground text-base leading-relaxed max-w-[50ch] mb-6">
                上传病历文档，运行药学点评分析，获取循证审查报告。
              </p>
              <div className="flex gap-3">
                <Button asChild size="lg">
                  <Link href="/reviews/new">
                    <ClipboardList className="size-4" />
                    开始新任务
                  </Link>
                </Button>
                <Button variant="outline" size="lg" asChild>
                  <Link href="/reviews">查看任务看板</Link>
                </Button>
              </div>
            </div>

            {/* Right — quick navigation list */}
            <div className="border rounded-lg divide-y bg-card stagger-children">
              {visibleQuickLinks.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="flex items-center gap-4 px-5 py-4 no-underline text-inherit transition-colors hover:bg-accent group"
                >
                  <div className="shrink-0">{item.icon}</div>
                  <div className="min-w-0 flex-1">
                    <div className="font-medium text-sm text-foreground">
                      {item.title}
                    </div>
                    <div className="text-xs text-muted-foreground truncate">
                      {item.desc}
                    </div>
                  </div>
                  <ChevronRight className="size-4 text-muted-foreground/50 group-hover:text-muted-foreground transition-colors shrink-0" />
                </Link>
              ))}
            </div>
          </div>

          {/* Admin shortcuts — flat divider-separated list */}
          {role === "admin" && (
            <div className="animate-fade-in-up">
              <h2 className="text-xs font-medium uppercase tracking-wider text-muted-foreground mb-3">
                管理工具
              </h2>
              <div className="flex gap-2 flex-wrap">
                {ADMIN_SHORTCUTS.map((s) => (
                  <Button key={s.href} variant="outline" size="sm" asChild>
                    <Link href={s.href}>
                      <s.icon className="size-3.5" />
                      {s.label}
                    </Link>
                  </Button>
                ))}
              </div>
            </div>
          )}
        </div>
      </Main>
    </>
  );
}
