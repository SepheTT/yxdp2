import "antd/dist/reset.css";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Pharmacy Review MVP",
  description: "Phase 1 MVP UI"
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body style={{ margin: 0, fontFamily: "Source Han Sans CN, PingFang SC, sans-serif" }}>{children}</body>
    </html>
  );
}
