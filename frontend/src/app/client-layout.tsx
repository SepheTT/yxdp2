"use client";

import { ToastProvider } from "@/components/Toast";
import { QueryProvider } from "@/components/query-provider";
import { SidebarLayout } from "@/components/layout/sidebar-layout";
import { ConfigProvider } from "antd";

const SLATE_THEME = {
    token: {
        // Colors — slate cold palette
        colorPrimary: "#0f172a",
        colorSuccess: "#16a34a",
        colorWarning: "#ca8a04",
        colorError: "#dc2626",
        colorInfo: "#2563eb",
        colorBgLayout: "#f8fafc",
        colorBgContainer: "#ffffff",
        colorBgElevated: "#ffffff",
        colorBorder: "#e2e8f0",
        colorBorderSecondary: "#f1f5f9",
        colorText: "#020618",
        colorTextSecondary: "#475569",
        colorTextTertiary: "#94a3b8",
        colorTextQuaternary: "#cbd5e1",
        colorFillSecondary: "rgba(0, 0, 0, 0.04)",
        colorFillTertiary: "rgba(0, 0, 0, 0.02)",

        // Shape
        borderRadius: 8,
        borderRadiusLG: 10,
        borderRadiusSM: 6,
        borderRadiusXS: 4,

        // Sizing
        controlHeight: 36,
        controlHeightLG: 40,
        controlHeightSM: 28,

        // Typography
        fontFamily:
            "'Inter', 'Noto Sans SC', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
        fontSize: 14,

        // Shadow
        boxShadow: "0 1px 3px rgba(0, 0, 0, 0.04), 0 1px 2px rgba(0, 0, 0, 0.02)",
        boxShadowSecondary: "0 2px 8px rgba(0, 0, 0, 0.05)",
    },
    components: {
        Card: {
            borderRadiusLG: 10,
            paddingLG: 16,
            colorBorderSecondary: "#e2e8f0",
        },
        Table: {
            borderRadiusLG: 10,
            headerBg: "#f1f5f9",
            headerColor: "#64748b",
            rowHoverBg: "#f8fafc",
            borderColor: "#e2e8f0",
            headerBorderRadius: 10,
        },
        Button: {
            borderRadius: 8,
            borderRadiusLG: 10,
            borderRadiusSM: 6,
            controlHeight: 36,
            primaryShadow: "none",
            defaultShadow: "none",
            dangerShadow: "none",
        },
        Input: {
            borderRadius: 8,
            controlHeight: 36,
            activeBorderColor: "#0f172a",
            activeShadow: "0 0 0 2px rgba(15, 23, 42, 0.08)",
            hoverBorderColor: "#94a3b8",
        },
        Select: {
            borderRadius: 8,
            controlHeight: 36,
        },
        Tag: {
            borderRadiusSM: 6,
        },
        Form: {
            labelColor: "#020618",
            labelFontSize: 13,
        },
        Alert: {
            borderRadiusLG: 8,
        },
        Switch: {
            colorPrimary: "#0f172a",
            colorPrimaryHover: "#1e293b",
        },
        Divider: {
            colorSplit: "#e2e8f0",
        },
        Modal: {
            borderRadiusLG: 12,
        },
        Dropdown: {
            borderRadiusLG: 8,
        },
        Tabs: {
            inkBarColor: "#0f172a",
            itemActiveColor: "#0f172a",
            itemSelectedColor: "#0f172a",
            itemHoverColor: "#334155",
        },
        Pagination: {
            borderRadius: 6,
            colorPrimary: "#0f172a",
        },
        Message: {
            borderRadiusLG: 8,
        },
    },
};

export function ClientLayout({ children }: { children: React.ReactNode }) {
    return (
        <QueryProvider>
            <ConfigProvider theme={SLATE_THEME}>
                <ToastProvider>
                    <SidebarLayout>{children}</SidebarLayout>
                </ToastProvider>
            </ConfigProvider>
        </QueryProvider>
    );
}
