"use client";

import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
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

    // All routes: require auth (JWT or debug/legacy credential) + sidebar
    return (
        <QueryProvider>
            <AppThemeProvider>
                <AuthProvider>
                    <AuthGuard>
                        <ToastProvider>
                            <SidebarLayout>{children}</SidebarLayout>
                            <GlobalSearchCommand />
                            <Toaster richColors position="top-center" />
                        </ToastProvider>
                    </AuthGuard>
                </AuthProvider>
            </AppThemeProvider>
        </QueryProvider>
    );
}
