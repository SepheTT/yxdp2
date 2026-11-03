"use client";

// Must load before any component that generates ids: crypto.randomUUID does not
// exist on plain-http intranet deployments (non-secure context).
import "@/lib/secure-context-polyfill";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { ClinicalShell } from "@/components/layout/clinical-shell";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
import { PortalLoading } from "@/components/portal/portal-loading";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard, useAuth } from "@/lib/auth-context";
import { BrandingDocumentMeta } from "@/components/branding/branding-document-meta";
import { BrandingProvider } from "@/lib/branding-context";
import { getFeatureFlagsResult } from "@/lib/api";

function AppShell({ children }: { children: React.ReactNode }) {
    const { user } = useAuth();
    // chat_first 用户不套全局工作站顶栏：chat layout 自带 ChatShellHeader + 会话列表。
    if (user?.access_profile === "chat_first") {
        return <>{children}</>;
    }
    return <ClinicalShell>{children}</ClinicalShell>;
}

/**
 * 门户等待覆盖层（品牌加载页）。
 *
 * 必须和 AuthGuard 平级：AuthGuard 在等待登录态时不渲染 children，塞在它内部就永远
 * 不会出现。放在外面盖住整屏，AuthGuard 自带的骨架仍在下面、被完全遮住，因此不需要
 * 改动那个全站共用的等待态；非门禁路由不渲染任何东西。
 */
function PortalLoadingGate() {
    const pathname = usePathname();
    const { loading } = useAuth();
    // 品牌加载页覆盖的路由：只剩 /chat（新建会话页）。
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
    // 功能开关在壳层里到处要读（顶栏菜单、新建会话页门禁…）。挂载即发请求。
    useEffect(() => {
        void getFeatureFlagsResult();
    }, []);

    // Login page / SSO callback: no shell, no auth guard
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

    // Every authenticated page uses the clinical design system.
    return (
        <QueryProvider>
            <BrandingProvider>
                <BrandingDocumentMeta />
                <AppThemeProvider>
                    <AuthProvider>
                        <PortalLoadingGate />
                        <ToastProvider>
                            <AppShell><AuthGuard>{children}</AuthGuard></AppShell>
                            <GlobalSearchCommand />
                            <Toaster richColors position="top-center" />
                        </ToastProvider>
                    </AuthProvider>
                </AppThemeProvider>
            </BrandingProvider>
        </QueryProvider>
    );
}
