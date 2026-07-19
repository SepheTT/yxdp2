"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { getFeatureFlagsResult } from "@/lib/api";
import { getManagementCapabilities, type ProductCapabilityEntry } from "@/lib/product-capabilities";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Bot, BookOpen, Building2, Settings, ShieldCheck } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

const DOMAINS = [
  { id: "people", title: "人员与组织", description: "用户、角色、工作模式与部门结构", icon: Building2 },
  { id: "agent_admin", title: "能力与智能体", description: "Skill 创作、产品展示、测试、发布与曝光诊断", icon: Bot },
  { id: "knowledge_admin", title: "知识与规则", description: "资料、知识库、文档蒸馏与规则资产", icon: BookOpen },
  { id: "platform", title: "平台配置", description: "模型、品牌、外部接口和平台参数", icon: Settings },
  { id: "operations", title: "运行与运维", description: "运行诊断、审计、离线交付与就绪状态", icon: ShieldCheck },
] as const;

function domainFor(entry: ProductCapabilityEntry): string {
  const group = entry.managementGroup ?? entry.ownerDomain;
  if (group === "knowledge") return "knowledge_admin";
  return group;
}

export default function PlatformConfigPage() {
  const { user } = useAuth();
  const router = useRouter();
  const [productRegistryEnabled, setProductRegistryEnabled] = useState(false);

  // Guard: only admin can access
  useEffect(() => {
    if (user && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, router]);

  useEffect(() => {
    getFeatureFlagsResult()
      .then((result) => setProductRegistryEnabled(result.flags.product_registry_v1))
      .catch(() => setProductRegistryEnabled(false));
  }, []);

  if (!user || user.role !== "admin") {
    return null;
  }

  const capabilities = getManagementCapabilities({ role: "admin", accessProfile: "standard" })
    .filter((entry) => entry.id !== "agent_admin.capability_matrix" || productRegistryEnabled);

  return (
    <>
      <Header fixed>
        <div className="flex items-center gap-3">
          <h1 className="text-page-title">管理中心</h1>
          <span className="text-caption text-muted-foreground">五个管理域，保留全部专业入口</span>
        </div>
      </Header>
      <Main>
        <div className="grid gap-4 xl:grid-cols-2">
          {DOMAINS.map((domain) => {
            const Icon = domain.icon;
            const entries = capabilities.filter((entry) => domainFor(entry) === domain.id);
            return (
              <Card key={domain.id} className="h-full">
                <CardHeader className="pb-3">
                  <div className="flex items-center gap-3">
                    <div className="flex size-10 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary"><Icon className="size-5" /></div>
                    <div><CardTitle>{domain.title}</CardTitle><CardDescription>{domain.description}</CardDescription></div>
                  </div>
                </CardHeader>
                <CardContent>
                  <div className="divide-y divide-border-faint rounded-md border border-border-faint">
                    {entries.map((entry) => (
                      <Link key={entry.id} href={entry.route} className="flex items-center justify-between gap-3 px-3 py-3 transition-colors hover:bg-secondary">
                        <div className="min-w-0"><div className="text-body-medium">{entry.label}</div><div className="mt-0.5 text-caption-light text-muted-foreground">{entry.description}</div></div>
                        <span className="shrink-0 text-muted-foreground" aria-hidden="true">→</span>
                      </Link>
                    ))}
                    {entries.length === 0 ? <div className="px-3 py-4 text-caption text-muted-foreground">暂无可用入口</div> : null}
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      </Main>
    </>
  );
}
