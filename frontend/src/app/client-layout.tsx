"use client";

// Must load before any component that generates ids: crypto.randomUUID does not
// exist on plain-http intranet deployments (non-secure context).
import "@/lib/secure-context-polyfill";

import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { ClinicalShell } from "@/components/layout/clinical-shell";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard, useAuth } from "@/lib/auth-context";
import { BrandingProvider } from "@/lib/branding-context";
import { ConfirmHost } from "@/components/ui/confirm";

/**
 * 工作台壳层只覆盖这两条精确路由。
 *
 * 资料库保留收缩后的全局图标轨道，避免进入三栏工作台时导航突然消失；文档知识任务
 * 仍使用无轨道的全宽抽屉。`/document-distillation/documents/[documentId]` 是既有的
 * 单文档三栏审核工作台，把它顺带纳入就等于在本次范围外重做一个已经上线的页面。
 */
const WORKSPACE_SHELL_ROUTES: Record<string, "workspace" | "workspace_rail"> = {
    "/library": "workspace_rail",
    "/document-distillation": "workspace",
};

export function resolveShellVariant(pathname: string | null | undefined): "standard" | "workspace" | "workspace_rail" {
    return WORKSPACE_SHELL_ROUTES[String(pathname || "")] ?? "standard";
}

function AppShell({ children }: { children: React.ReactNode }) {
    const { user } = useAuth();
    const pathname = usePathname();
    // 院内分支：标准用户统一套院内工作站外壳（ClinicalShell，固定院内菜单）。
    // chat_first 用户不套全局工作台 sidebar；chat layout 自带 ChatShellHeader + 会话列表。
    // 这条分支的优先级不变：它仍然直接渲染 children，不因为访问这两条路由而被套上
    // workspace 壳层。
    if (user?.access_profile === "chat_first") {
        return <>{children}</>;
    }
    return (
        <ClinicalShell variant={resolveShellVariant(pathname)}>
            {children}
        </ClinicalShell>
    );
}

export function ClientLayout({ children }: { children: React.ReactNode }) {
    const pathname = usePathname();
    const isLoginPage = pathname === "/login";

    // Login page: no sidebar, no auth guard
    if (isLoginPage) {
        return (
            <QueryProvider>
                <BrandingProvider>
                    <AppThemeProvider>
                        <AuthProvider>
                            <ToastProvider>
                                {children}
                                <ConfirmHost />
                                <Toaster richColors position="top-center" />
                            </ToastProvider>
                        </AuthProvider>
                    </AppThemeProvider>
                </BrandingProvider>
            </QueryProvider>
        );
    }

    // Authenticated: AppShell 按 access_profile 决定是否套全局 SidebarLayout。
    return (
        <QueryProvider>
            <BrandingProvider>
                <AppThemeProvider>
                    <AuthProvider>
                        <AuthGuard>
                            <ToastProvider>
                                <AppShell>{children}</AppShell>
                                <GlobalSearchCommand />
                                <ConfirmHost />
                                <Toaster richColors position="top-center" />
                            </ToastProvider>
                        </AuthGuard>
                    </AuthProvider>
                </AppThemeProvider>
            </BrandingProvider>
        </QueryProvider>
    );
}
