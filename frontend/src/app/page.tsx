"use client";

import Link from "next/link";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/lib/auth-context";

type AppRole = "viewer" | "member" | "admin";

type DashboardLink = {
  title: string;
  desc: string;
  href: string;
  icon: string;
  accent: string;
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
    icon: "📋",
    accent: "var(--accent)",
    minRole: "member",
  },
  {
    title: "任务看板",
    desc: "查看历史任务结果与报告",
    href: "/reviews",
    icon: "📑",
    accent: "var(--info)",
    minRole: "viewer",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理分析技能",
    href: "/skills",
    icon: "⚙️",
    accent: "var(--success)",
    minRole: "admin",
  },
  {
    title: "知识库",
    desc: "上传知识文档与参考文献",
    href: "/kb",
    icon: "📚",
    accent: "var(--warning)",
    minRole: "admin",
  },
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
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
          {visibleQuickLinks.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="no-underline text-inherit"
            >
              <Card className="cursor-pointer hover:shadow-md transition-shadow h-full">
                <CardContent className="pt-5">
                  <div className="flex items-center gap-3 mb-3">
                    <span className="text-[28px]">{item.icon}</span>
                    <span className="font-semibold text-base">
                      {item.title}
                    </span>
                  </div>
                  <p className="text-sm text-muted-foreground">{item.desc}</p>
                </CardContent>
              </Card>
            </Link>
          ))}
        </div>

        <Card>
          <CardHeader>
            <CardTitle>快速导航</CardTitle>
          </CardHeader>
          <CardContent>
            <div className="flex gap-3 flex-wrap">
              {role === "admin" ? (
                <>
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/sandbox">沙箱测试</Link>
                  </Button>
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/releases">发布中心</Link>
                  </Button>
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/audits">运行审计</Link>
                  </Button>
                </>
              ) : (
                <Button variant="outline" size="sm" asChild>
                  <Link href="/reviews">查看任务看板</Link>
                </Button>
              )}
            </div>
          </CardContent>
        </Card>
      </Main>
    </>
  );
}
