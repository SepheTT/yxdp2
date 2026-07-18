"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import { getVisibleAdminItems } from "@/components/layout/sidebar-data";
import { getFeatureFlagsResult } from "@/lib/api";
import { matchProductCapability } from "@/lib/product-capabilities";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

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
          {getVisibleAdminItems({ productRegistryEnabled }).map((item) => {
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
                          {matchProductCapability(item.url)?.description ?? ""}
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
