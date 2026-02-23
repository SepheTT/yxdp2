"use client";

import Link from "next/link";

const QUICK_LINKS = [
  {
    title: "新建点评",
    desc: "上传病例 PDF，运行药学审方",
    href: "/reviews/new",
    icon: "📋",
    accent: "var(--accent)",
  },
  {
    title: "点评记录",
    desc: "查看历史审方结果与报告",
    href: "/reviews",
    icon: "📑",
    accent: "var(--info)",
  },
  {
    title: "Skill 管理",
    desc: "创建和管理审方技能规则",
    href: "/skills",
    icon: "⚙️",
    accent: "var(--success)",
  },
  {
    title: "知识库",
    desc: "上传临床指南与证据文档",
    href: "/kb",
    icon: "📚",
    accent: "var(--warning)",
  },
];

export default function HomePage() {
  return (
    <div className="page-container">
      <div className="page-header">
        <h1 className="page-title">工作台</h1>
        <p className="page-subtitle">药学审方系统 — 证据约束型用药点评</p>
      </div>

      <div className="stat-grid" style={{ marginBottom: "var(--sp-8)" }}>
        {QUICK_LINKS.map((item) => (
          <Link key={item.href} href={item.href} style={{ textDecoration: "none", color: "inherit" }}>
            <div className="stat-card" style={{ cursor: "pointer" }}>
              <div className="flex items-center gap-3" style={{ marginBottom: "var(--sp-3)" }}>
                <span style={{ fontSize: 28 }}>{item.icon}</span>
                <span className="font-semibold" style={{ fontSize: 16, color: "var(--text-primary)" }}>
                  {item.title}
                </span>
              </div>
              <p className="text-sm text-secondary">{item.desc}</p>
            </div>
          </Link>
        ))}
      </div>

      <div className="card">
        <div className="card-header">
          <span className="card-title">快速导航</span>
        </div>
        <div className="card-body">
          <div className="flex gap-3 flex-wrap">
            <Link href="/sandbox" className="btn btn-secondary btn-sm">沙箱测试</Link>
            <Link href="/releases" className="btn btn-secondary btn-sm">发布中心</Link>
            <Link href="/audits" className="btn btn-secondary btn-sm">运行审计</Link>
          </div>
        </div>
      </div>
    </div>
  );
}
