"use client";

import Link from "next/link";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";

const QUICK_LINKS = [
  {
    title: "开始任务",
    desc: "上传病例 PDF，运行智能审方",
    href: "/reviews/new",
    icon: "📋",
    accent: "var(--accent)",
  },
  {
    title: "任务看板",
    desc: "查看历史任务结果与报告",
    href: "/reviews",
    icon: "📑",
    accent: "var(--info)",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理审方技能规则",
    href: "/skills",
    icon: "⚙️",
    accent: "var(--success)",
  },
  {
    title: "知识库",
    desc: "上传临床指南与证据文档",
    href: "/kb",
    icon: "📚",
    accent: "var(--warning)",
  },
];

export default function HomePage() {
  return (
    <>
      <Header breadcrumbs={[{ label: "工作台" }]} />
      <Main>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
          {QUICK_LINKS.map((item) => (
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
              <Button variant="outline" size="sm" asChild>
                <Link href="/sandbox">沙箱测试</Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link href="/releases">发布中心</Link>
              </Button>
              <Button variant="outline" size="sm" asChild>
                <Link href="/audits">运行审计</Link>
              </Button>
            </div>
          </CardContent>
        </Card>
      </Main>
    </>
  );
}
