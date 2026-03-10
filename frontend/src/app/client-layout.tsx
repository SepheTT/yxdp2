"use client";

import { ToastProvider } from "@/components/Toast";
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
                    </ToastProvider>
                </AntdProvider>
            </AppThemeProvider>
        </QueryProvider>
    );
}
