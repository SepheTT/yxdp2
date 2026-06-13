"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { useAuth } from "@/lib/auth-context";
import { ADMIN_ITEMS } from "@/components/layout/sidebar-data";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ImageIcon } from "lucide-react";

const PLATFORM_CONFIG_ITEMS = [
  {
    title: "品牌与登录页",
    url: "/platform-config/branding",
    icon: ImageIcon,
  },
  ...ADMIN_ITEMS,
];

export default function PlatformConfigPage() {
  const { user } = useAuth();
  const router = useRouter();

  // Guard: only admin can access
  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  if (!user || user.role !== "admin") {
    return null;
  }

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <h1 className="text-lg font-semibold">平台配置</h1>
          <span className="text-sm text-muted-foreground">系统管理与运维</span>
        </div>
      </Header>
      <Main>
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {PLATFORM_CONFIG_ITEMS.map((item) => {
            const Icon = item.icon;
            return (
              <Link key={item.url} href={item.url}>
                <Card className="h-full transition-colors hover:bg-secondary cursor-pointer">
                  <CardHeader>
                    <div className="flex items-center gap-3">
                      <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
                        <Icon className="h-5 w-5" />
                      </div>
                      <div>
                        <CardTitle className="text-base">{item.title}</CardTitle>
                        <CardDescription className="text-xs">
                          {ADMIN_DESCRIPTIONS[item.url] ?? ""}
                        </CardDescription>
                      </div>
                    </div>
                  </CardHeader>
                </Card>
              </Link>
            );
          })}
        </div>
      </Main>
    </>
  );
}

const ADMIN_DESCRIPTIONS: Record<string, string> = {
  "/platform-config/branding": "配置系统名称和登录页 Logo",
  "/platform-config/offline-delivery": "查看离线部署回执与验证状态（只读）",
  "/platform-config/api-readiness": "查看外部 API 暴露、token 可见性与 smoke 回执（只读）",
  "/platform-config/runtime-diagnostics": "按 run id 查看脱敏运行诊断（只读）",
  "/users": "管理系统用户、角色和访问权限",
  "/departments": "管理科室与部门架构",
  "/skills": "查看、编辑和管理所有技能",
  "/kb": "管理知识库文档和索引",
  "/admin-market": "管理技能市场和上架审核",
  "/admin-settings": "系统参数、模型和全局配置",
  "/sandbox-settings": "技能沙箱运行环境配置",
  "/audits": "查看运行审计日志和追溯记录",
  "/nanobot-config": "配置 IM 助手和消息通道",
};
