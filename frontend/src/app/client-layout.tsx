"use client";

import { usePathname } from "next/navigation";
import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { ClinicalShell } from "@/components/layout/clinical-shell";
import { GlobalSearchCommand } from "@/components/search/GlobalSearchCommand";
import { AppThemeProvider } from "@/context/theme-provider";
import { AuthProvider, AuthGuard, useAuth } from "@/lib/auth-context";
import { BrandingProvider } from "@/lib/branding-context";

function AppShell({ children }: { children: React.ReactNode }) {
    const { user } = useAuth();
    if (user?.access_profile === "chat_first") return <>{children}</>;
    return <ClinicalShell>{children}</ClinicalShell>;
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

    // Every authenticated page uses the clinical design system.
    return (
        <QueryProvider>
            <BrandingProvider>
                <AppThemeProvider>
                    <AuthProvider>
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
