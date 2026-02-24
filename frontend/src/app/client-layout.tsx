"use client";

import Sidebar from "@/components/Sidebar";
import { ToastProvider } from "@/components/Toast";
import { QueryProvider } from "@/components/query-provider";
import { ConfigProvider } from "antd";

const CLAUDE_THEME = {
    token: {
        // Colors
        colorPrimary: "#ae5630",
        colorSuccess: "#3d7a3d",
        colorWarning: "#b5850a",
        colorError: "#c0392b",
        colorInfo: "#2e6b9e",
        colorBgLayout: "#F5F5F0",
        colorBgContainer: "#ffffff",
        colorBgElevated: "#ffffff",
        colorBorder: "rgba(0, 0, 0, 0.08)",
        colorBorderSecondary: "rgba(0, 0, 0, 0.06)",
        colorText: "#1a1a18",
        colorTextSecondary: "#6b6b65",
        colorTextTertiary: "#9a9a95",
        colorTextQuaternary: "#b5b5b0",
        colorFillSecondary: "rgba(0, 0, 0, 0.04)",
        colorFillTertiary: "rgba(0, 0, 0, 0.02)",

        // Shape
        borderRadius: 12,
        borderRadiusLG: 16,
        borderRadiusSM: 8,
        borderRadiusXS: 6,

        // Sizing
        controlHeight: 38,
        controlHeightLG: 44,
        controlHeightSM: 30,

        // Typography
        fontFamily:
            "'Inter', 'Noto Sans SC', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
        fontSize: 14,

        // Shadow
        boxShadow:
            "0 2px 8px rgba(0, 0, 0, 0.05)",
        boxShadowSecondary:
            "0 4px 12px rgba(0, 0, 0, 0.06)",
    },
    components: {
        Card: {
            borderRadiusLG: 16,
            paddingLG: 24,
            colorBorderSecondary: "rgba(0, 0, 0, 0.08)",
        },
        Table: {
            borderRadiusLG: 16,
            headerBg: "rgba(0, 0, 0, 0.02)",
            headerColor: "#9a9a95",
            rowHoverBg: "rgba(0, 0, 0, 0.03)",
            borderColor: "rgba(0, 0, 0, 0.06)",
            headerBorderRadius: 16,
        },
        Button: {
            borderRadius: 12,
            borderRadiusLG: 16,
            borderRadiusSM: 8,
            controlHeight: 38,
            primaryShadow: "none",
            defaultShadow: "none",
            dangerShadow: "none",
        },
        Input: {
            borderRadius: 12,
            controlHeight: 38,
            activeBorderColor: "#ae5630",
            activeShadow: "0 0 0 3px rgba(174, 86, 48, 0.08)",
            hoverBorderColor: "rgba(0, 0, 0, 0.15)",
        },
        Select: {
            borderRadius: 12,
            controlHeight: 38,
        },
        Tag: {
            borderRadiusSM: 999,
        },
        Form: {
            labelColor: "#1a1a18",
            labelFontSize: 13,
        },
        Alert: {
            borderRadiusLG: 12,
        },
        Switch: {
            colorPrimary: "#3d7a3d",
            colorPrimaryHover: "#4a8f4a",
        },
        Divider: {
            colorSplit: "rgba(0, 0, 0, 0.06)",
        },
        Modal: {
            borderRadiusLG: 16,
        },
        Dropdown: {
            borderRadiusLG: 12,
        },
        Tabs: {
            inkBarColor: "#ae5630",
            itemActiveColor: "#ae5630",
            itemSelectedColor: "#ae5630",
            itemHoverColor: "#da7756",
        },
        Pagination: {
            borderRadius: 8,
            colorPrimary: "#ae5630",
        },
        Message: {
            borderRadiusLG: 12,
        },
    },
};

export function ClientLayout({ children }: { children: React.ReactNode }) {
    return (
        <QueryProvider>
            <ConfigProvider theme={CLAUDE_THEME}>
                <ToastProvider>
                    <div className="app-shell">
                        <Sidebar />
                        <main className="main-content">{children}</main>
                    </div>
                </ToastProvider>
            </ConfigProvider>
        </QueryProvider>
    );
}
