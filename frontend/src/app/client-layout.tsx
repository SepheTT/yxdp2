"use client";

import { ToastProvider } from "@/components/Toast";
import { Toaster } from "@/components/ui/sonner";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { AppThemeProvider } from "@/context/theme-provider";
import { AntdProvider } from "@/components/antd-provider";

export function ClientLayout({ children }: { children: React.ReactNode }) {
    return (
        <QueryProvider>
            <AppThemeProvider>
                <AntdProvider>
                    <ToastProvider>
                        <SidebarLayout>{children}</SidebarLayout>
                        <Toaster richColors position="top-center" />
                    </ToastProvider>
                </AntdProvider>
            </AppThemeProvider>
        </QueryProvider>
    );
}
