"use client";

import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard, useAuth } from "@/lib/auth-context";
import { BrandingProvider } from "@/lib/branding-context";

function AppShell({ children }: { children: React.ReactNode }) {
    const { user } = useAuth();
    // chat_first 用户不套全局工作台 sidebar；chat layout 自带 ChatShellHeader + 会话列表
    if (user?.access_profile === "chat_first") {
        return <>{children}</>;
    }
    return <SidebarLayout>{children}</SidebarLayout>;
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
                                <Toaster richColors position="top-center" />
                            </ToastProvider>
                        </AuthGuard>
                    </AuthProvider>
                </AppThemeProvider>
            </BrandingProvider>
        </QueryProvider>
    );
}
