import "antd/dist/reset.css";
import type { Metadata } from "next";
import Link from "next/link";

export const metadata: Metadata = {
  title: "Pharmacy Review MVP",
  description: "Phase 1 MVP UI"
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body style={{ margin: 0, fontFamily: "Source Han Sans CN, PingFang SC, sans-serif", background: "#f5f7fb" }}>
        <header
          style={{
            position: "sticky",
            top: 0,
            zIndex: 1000,
            background: "#0f172a",
            color: "#fff",
            padding: "12px 24px",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between"
          }}
        >
          <strong>Pharmacy Review MVP</strong>
          <nav style={{ display: "flex", gap: 16 }}>
            <Link href="/" style={{ color: "#fff" }}>
              首页
            </Link>
            <Link href="/reviews/new" style={{ color: "#fff" }}>
              新建点评
            </Link>
            <Link href="/reviews" style={{ color: "#fff" }}>
              点评记录
            </Link>
            <Link href="/skills" style={{ color: "#fff" }}>
              Skill 管理
            </Link>
            <Link href="/kb" style={{ color: "#fff" }}>
              知识库
            </Link>
            <Link href="/sandbox" style={{ color: "#fff" }}>
              沙箱
            </Link>
            <Link href="/releases" style={{ color: "#fff" }}>
              发布中心
            </Link>
            <Link href="/audits" style={{ color: "#fff" }}>
              审计
            </Link>
          </nav>
        </header>
        {children}
      </body>
    </html>
  );
}
