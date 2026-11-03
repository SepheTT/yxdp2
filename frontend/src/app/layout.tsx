import "./globals.css";
// 本地：UI v2 的设计令牌与新建会话页 hero。两者只定义 --ui-* 变量、只命中 .ch-* 类名，
// 不覆盖任何老 token，因此放在 clinical.css 之前是零视觉影响。
import "./ui-tokens.css";
import "./chat-hero.css";
// 上游：院内工作站临床设计（深蓝顶栏 + 白工作区 + 3px 圆角 + 无阴影）。
// 必须排在 globals.css 之后：它用同权重规则覆盖全站基础组件的填充/描边/圆角/阴影。
import "./clinical.css";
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

export const metadata: Metadata = {
  title: "院内药师工作站",
  description: "患者病历、药学检查、定时任务与知识管理"
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning className={`${spaceGrotesk.variable} ${GeistMono.variable}`}>
      <head />
      <body>
        <ClientLayout>{children}</ClientLayout>
      </body>
    </html>
  );
}
