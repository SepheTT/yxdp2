"use client";

// Must load before any component that generates ids: crypto.randomUUID does not
// exist on plain-http intranet deployments (non-secure context).
import "@/lib/secure-context-polyfill";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
import { PortalLoading } from "@/components/portal/portal-loading";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard, useAuth } from "@/lib/auth-context";
import { BrandingDocumentMeta } from "@/components/branding/branding-document-meta";
import { BrandingProvider } from "@/lib/branding-context";
import { getFeatureFlagsResult } from "@/lib/api";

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
    // chat_first 用户不套全局工作台 sidebar；chat layout 自带 ChatShellHeader + 会话列表。
    // 这条分支的优先级不变：它仍然直接渲染 children，不因为访问这两条路由而被套上
    // workspace 壳层。
    if (user?.access_profile === "chat_first") {
        return <>{children}</>;
    }
    return (
        <SidebarLayout variant={resolveShellVariant(pathname)} routeKey={pathname ?? ""}>
            {children}
        </SidebarLayout>
    );
}

/**
 * 门户等待覆盖层（品牌加载页）。
 *
 * 必须和 AuthGuard 平级：AuthGuard 在等待登录态时不渲染 children，塞在它内部就永远
 * 不会出现。放在外面盖住整屏，AuthGuard 自带的转圈仍在下面、被完全遮住，因此不需要
 * 改动那个全站共用的等待态；非门禁路由不渲染任何东西。
 *
 * 2026-09-28：用户口径"UI 参考页 /portal 可以删了" —— `/portal` 页面与它的注册表条目
 * 一起删除，这里只剩 `/chat`（新建会话页）一条门禁路由。
 */
function PortalLoadingGate() {
    const pathname = usePathname();
    const { loading } = useAuth();
    // 品牌加载页覆盖的路由：只剩 /chat（新建会话页）。
    // 只认这条精确路由：进入某个会话（/chat/{id}）就回落到默认等待态。
    const gated = pathname === "/chat";
    const [showLoading, setShowLoading] = useState(gated && loading);

    useEffect(() => {
        if (!gated) {
            setShowLoading(false);
            return;
        }
        if (loading) {
            setShowLoading(true);
            return;
        }
        // 登录态就绪后再留 200ms 做淡出，避免动画被"啪"地切断
        const timer = setTimeout(() => setShowLoading(false), 200);
        return () => clearTimeout(timer);
    }, [gated, loading]);

    if (!showLoading) return null;
    return <PortalLoading fadingOut={!loading} />;
}

export function ClientLayout({ children }: { children: React.ReactNode }) {
    const pathname = usePathname();
    const isLoginPage = pathname === "/login";
    // LOCAL（非上游）：统一登录回调页和登录页一样是"公开入口"——此时用户还没登录，
    // 必须跳过 AuthGuard，否则会在换票之前被弹回 /login，形成"登录→回调→再登录"的回环。
    const isSsoCallbackPage = pathname === "/auth/sso/callback";
    const isPublicEntry = isLoginPage || isSsoCallbackPage;
    // 功能开关在壳层里到处要读（侧栏结构、新建会话页门禁…）。挂载即发请求，
    // 与 /auth/me 并行：等 AuthGuard 放行、侧栏第一次渲染时，开关通常已经就位，
    // 刷新时就不会先画一版默认菜单再替换。
    useEffect(() => {
        void getFeatureFlagsResult();
    }, []);
    // Standalone full-screen pages keep the auth guard and all providers but are
    // NOT wrapped in the global SidebarLayout.
    // 2026-09-28：唯一的 standalone 路由 `/portal` 已随"UI 参考页可以删了"一起删除，
    // 所以这里不再有例外，所有已登录路由统一套 AppShell。

    // Login page / SSO callback: no sidebar, no auth guard
    if (isPublicEntry) {
        return (
            <QueryProvider>
                <BrandingProvider>
                    <BrandingDocumentMeta />
                    <AppThemeProvider>
                        <AuthProvider>
                            <ToastProvider>
                                {children}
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
                <BrandingDocumentMeta />
                <AppThemeProvider>
                    <AuthProvider>
                        <PortalLoadingGate />
                        <AuthGuard>
                            <ToastProvider>
                                <AppShell>{children}</AppShell>
                                <GlobalSearchCommand />
                                <Toaster richColors position="top-center" />
                            </ToastProvider>
                        </AuthGuard>
                    </AuthProvider>
                </AppThemeProvider>
            </BrandingProvider>
        </QueryProvider>
    );
}
