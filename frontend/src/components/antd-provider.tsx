"use client"

import { useTheme } from "next-themes"
import { ConfigProvider, theme } from "antd"

const SHARED_TOKEN = {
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
}

const SHARED_COMPONENTS = {
  Card: { borderRadiusLG: 10, paddingLG: 16 },
  Table: { borderRadiusLG: 10, headerBorderRadius: 10 },
  Button: {
    borderRadius: 8,
    borderRadiusLG: 10,
    borderRadiusSM: 6,
    controlHeight: 36,
    primaryShadow: "none",
    defaultShadow: "none",
    dangerShadow: "none",
  },
  Input: { borderRadius: 8, controlHeight: 36 },
  Select: { borderRadius: 8, controlHeight: 36 },
  Tag: { borderRadiusSM: 6 },
  Form: { labelFontSize: 13 },
  Alert: { borderRadiusLG: 8 },
  Divider: {},
  Modal: { borderRadiusLG: 12 },
  Dropdown: { borderRadiusLG: 8 },
  Tabs: {},
  Pagination: { borderRadius: 6 },
  Message: { borderRadiusLG: 8 },
}

const LIGHT_TOKEN = {
  ...SHARED_TOKEN,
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
  boxShadow: "0 1px 3px rgba(0, 0, 0, 0.04), 0 1px 2px rgba(0, 0, 0, 0.02)",
  boxShadowSecondary: "0 2px 8px rgba(0, 0, 0, 0.05)",
}

const DARK_TOKEN = {
  ...SHARED_TOKEN,
  colorPrimary: "#e2e8f0",
  colorSuccess: "#22c55e",
  colorWarning: "#eab308",
  colorError: "#ef4444",
  colorInfo: "#3b82f6",
  colorBgLayout: "#020817",
  colorBgContainer: "#0f172a",
  colorBgElevated: "#1e293b",
  colorBorder: "#1e293b",
  colorBorderSecondary: "#1e293b",
  colorText: "#f8fafc",
  colorTextSecondary: "#94a3b8",
  colorTextTertiary: "#64748b",
  colorTextQuaternary: "#475569",
  colorFillSecondary: "rgba(255, 255, 255, 0.06)",
  colorFillTertiary: "rgba(255, 255, 255, 0.04)",
  boxShadow: "0 1px 3px rgba(0, 0, 0, 0.3), 0 1px 2px rgba(0, 0, 0, 0.2)",
  boxShadowSecondary: "0 2px 8px rgba(0, 0, 0, 0.4)",
}

const LIGHT_COMPONENTS = {
  ...SHARED_COMPONENTS,
  Card: { ...SHARED_COMPONENTS.Card, colorBorderSecondary: "#e2e8f0" },
  Table: {
    ...SHARED_COMPONENTS.Table,
    headerBg: "#f1f5f9",
    headerColor: "#64748b",
    rowHoverBg: "#f8fafc",
    borderColor: "#e2e8f0",
  },
  Input: {
    ...SHARED_COMPONENTS.Input,
    activeBorderColor: "#0f172a",
    activeShadow: "0 0 0 2px rgba(15, 23, 42, 0.08)",
    hoverBorderColor: "#94a3b8",
  },
  Form: { ...SHARED_COMPONENTS.Form, labelColor: "#020618" },
  Switch: { colorPrimary: "#0f172a", colorPrimaryHover: "#1e293b" },
  Divider: { colorSplit: "#e2e8f0" },
  Tabs: {
    inkBarColor: "#0f172a",
    itemActiveColor: "#0f172a",
    itemSelectedColor: "#0f172a",
    itemHoverColor: "#334155",
  },
  Pagination: { ...SHARED_COMPONENTS.Pagination, colorPrimary: "#0f172a" },
}

const DARK_COMPONENTS = {
  ...SHARED_COMPONENTS,
  Card: { ...SHARED_COMPONENTS.Card, colorBorderSecondary: "#1e293b" },
  Table: {
    ...SHARED_COMPONENTS.Table,
    headerBg: "#1e293b",
    headerColor: "#94a3b8",
    rowHoverBg: "#0f172a",
    borderColor: "#1e293b",
  },
  Input: {
    ...SHARED_COMPONENTS.Input,
    activeBorderColor: "#e2e8f0",
    activeShadow: "0 0 0 2px rgba(203, 213, 225, 0.15)",
    hoverBorderColor: "#475569",
  },
  Form: { ...SHARED_COMPONENTS.Form, labelColor: "#f8fafc" },
  Switch: { colorPrimary: "#e2e8f0", colorPrimaryHover: "#cbd5e1" },
  Divider: { colorSplit: "#1e293b" },
  Tabs: {
    inkBarColor: "#e2e8f0",
    itemActiveColor: "#e2e8f0",
    itemSelectedColor: "#e2e8f0",
    itemHoverColor: "#cbd5e1",
  },
  Pagination: { ...SHARED_COMPONENTS.Pagination, colorPrimary: "#e2e8f0" },
}

export function AntdProvider({ children }: { children: React.ReactNode }) {
  const { forcedTheme, resolvedTheme } = useTheme()
  const isDark = (forcedTheme ?? resolvedTheme) === "dark"

  return (
    <ConfigProvider
      theme={{
        algorithm: isDark ? theme.darkAlgorithm : theme.defaultAlgorithm,
        token: isDark ? DARK_TOKEN : LIGHT_TOKEN,
        components: isDark ? DARK_COMPONENTS : LIGHT_COMPONENTS,
      }}
    >
      {children}
    </ConfigProvider>
  )
}
