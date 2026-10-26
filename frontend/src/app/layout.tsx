import "./globals.css";
// UI v2 新设计令牌层：只定义 --ui-* 变量，不覆盖任何老 token、不命中任何老类名，
// 所以引入它是零视觉变化；页面逐个迁移时才会用到（见该文件头注释）。
import "./ui-tokens.css";
// UI v2 产品侧栏：数值逐条搬自 /portal 设计稿的 .pp-* 规则，只作用于 .ps-* 类名，
// 因此对未迁移的页面零影响（见该文件头注释）。
import "./product-sidebar.css";
// 新建会话页 hero：数值逐条搬自 /portal 设计稿的 .pp-* 规则，只作用于 .ch-* 类名
import "./chat-hero.css";
// UI v2 基础层：把全站基础组件（卡片/输入/浮层/表格/徽标）的灰蓝洗底换成 v2 语言。
// 只改填充/描边/圆角/阴影，不动字号与布局；集中在一个文件，回退只需删这两行。
import "./ui-base-v2.css";
import type { Metadata } from "next";
import localFont from "next/font/local";
import { GeistMono } from "geist/font/mono";
import { ClientLayout } from "./client-layout";

const spaceGrotesk = localFont({
  src: "../../public/fonts/SpaceGrotesk-Variable.woff2",
  variable: "--font-space-grotesk",
  display: "swap",
  weight: "300 700",
});

// 新 UI（/portal 预览页与桌面静态稿）的字体栈第一位是 Inter，但此前没有任何 @font-face
// 加载它，"Inter" 一直解析不到、实际落回系统字体；文件其实早就在 public/fonts 里。
// 这里把它接上：--font-sans / tailwind 的 font-sans 都改以它打头。
// SpaceGrotesk 保留（文件与加载都不删），只是不再排在普通文字的首位。
const inter = localFont({
  src: "../../public/fonts/Inter-Variable.woff2",
  variable: "--font-inter",
  display: "swap",
  weight: "100 900",
});

export const metadata: Metadata = {
  title: "MedAI OS",
  description: "AI 技能编排、知识增强、任务协同一体化平台"
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning className={`${inter.variable} ${spaceGrotesk.variable} ${GeistMono.variable}`}>
      <head />
      <body>
        <ClientLayout>{children}</ClientLayout>
      </body>
    </html>
  );
}
