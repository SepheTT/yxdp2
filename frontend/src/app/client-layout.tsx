"use client";

import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard } from "@/lib/auth-context";

export function ClientLayout({ children }: { children: React.ReactNode }) {
    const pathname = usePathname();
    const isLoginPage = pathname === "/login";

    // Login page: no sidebar, no auth guard
    if (isLoginPage) {
        return (
            <QueryProvider>
                <AppThemeProvider>
                    <AuthProvider>
                        <ToastProvider>
                            {children}
                            <Toaster richColors position="top-center" />
                        </ToastProvider>
                    </AuthProvider>
                </AppThemeProvider>
            </QueryProvider>
        );
    }

    // Admin routes still authenticate via X-Admin-Token (PR2 migrates to JWT).
    // They need SidebarLayout but NOT AuthGuard, so operators can reach them
    // before establishing a JWT session.
    const isAdminRoute = pathname.startsWith("/skills") ||
        pathname.startsWith("/kb") ||
        pathname.startsWith("/sandbox") ||
        pathname.startsWith("/releases") ||
        pathname.startsWith("/admin-market") ||
        pathname.startsWith("/audits") ||
        pathname.startsWith("/nanobot-config") ||
        pathname.startsWith("/skill-studio");

    if (isAdminRoute) {
        return (
            <QueryProvider>
                <AppThemeProvider>
                    <AuthProvider>
                        <ToastProvider>
                            <SidebarLayout>{children}</SidebarLayout>
                            <Toaster richColors position="top-center" />
                        </ToastProvider>
                    </AuthProvider>
                </AppThemeProvider>
            </QueryProvider>
        );
    }

    // All other routes: require auth (JWT or debug/legacy credential)
    return (
        <QueryProvider>
            <AppThemeProvider>
                <AuthProvider>
                    <AuthGuard>
                        <ToastProvider>
                            <SidebarLayout>{children}</SidebarLayout>
                            <Toaster richColors position="top-center" />
                        </ToastProvider>
                    </AuthGuard>
                </AuthProvider>
            </AppThemeProvider>
        </QueryProvider>
    );
}
