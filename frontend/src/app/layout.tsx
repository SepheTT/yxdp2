import "./globals.css";
// 院内工作站临床设计（深蓝侧栏 + 白工作区 + 3px 圆角 + 无阴影）。
// 必须排在 globals.css 之后：它用同权重规则覆盖全站基础组件的填充/描边/圆角/阴影。
import "./clinical.css";
import type { Metadata } from "next";
import { unstable_noStore } from "next/cache";
import localFont from "next/font/local";
import { GeistMono } from "geist/font/mono";
import { readPlatformTitle } from "@/lib/branding-title.server";
import { ClientLayout } from "./client-layout";

const spaceGrotesk = localFont({
  src: "../../public/fonts/SpaceGrotesk-Variable.woff2",
  variable: "--font-space-grotesk",
  display: "swap",
  weight: "300 700",
});

export async function generateMetadata(): Promise<Metadata> {
  // The internal address is supplied at runtime, after the frontend image is built.
  unstable_noStore();
  return {
    title: await readPlatformTitle(),
    description: "AI 技能编排、知识增强、任务协同一体化平台",
  };
}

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
