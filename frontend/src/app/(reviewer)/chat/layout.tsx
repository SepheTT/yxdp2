"use client";

import { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { RefreshCw } from "lucide-react";
import { ChatSessionSidebarNav } from "@/components/chat/ChatSessionSidebarNav";
import { ChatShellHeader } from "@/components/chat/ChatShellHeader";
import {
  getChatFeatureUnavailableMessage,
  getFeatureFlagsResult,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ProductMobileNavTrigger } from "@/components/layout/product-mobile-nav-trigger";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname() || "";
  const { user } = useAuth();
  const isChatFirst = user?.access_profile === "chat_first";
  // null = 开关还没问回来。这段时间按"可用"直接渲染页面（参考页没有等待态，
  // 转圈/空屏都会让首屏难看），只有明确拿到 false 才进不可用态并弹回。
  const [chatEnabled, setChatEnabled] = useState<boolean | null>(null);
  const [productShellEnabled, setProductShellEnabled] = useState(false);
  // 开关没问回来之前不渲染左栏：否则旧任务栏会先出现再被产品导航替换，闪一下
  const [shellKnown, setShellKnown] = useState(false);
  const [chatUnavailableMessage, setChatUnavailableMessage] = useState("任务功能当前不可用");

  useEffect(() => {
    let cancelled = false;

    async function ensureChatEnabled(): Promise<void> {
      const result = await getFeatureFlagsResult();
      if (cancelled) return;
      setProductShellEnabled(result.flags.product_shell_v1);
      setShellKnown(true);
      if (!result.flags.chat) {
        setChatEnabled(false);
        setChatUnavailableMessage(getChatFeatureUnavailableMessage(result, "enter"));
        toast.error(getChatFeatureUnavailableMessage(result, "enter"));
        if (!isChatFirst) {
          router.replace("/");
        }
        return;
      }
      setChatEnabled(true);
    }

    void ensureChatEnabled();

    return () => {
      cancelled = true;
    };
  }, [isChatFirst, router]);

  if (chatEnabled === false) {
    const unavailableState = (
      <div className="flex min-h-0 flex-1 items-center justify-center bg-background px-6">
        <div className="max-w-md text-center">
          <h1 className="text-lg font-semibold text-foreground">任务功能当前不可用</h1>
          <p className="mt-2 text-sm leading-6 text-muted-foreground">{chatUnavailableMessage}</p>
          <Button className="mt-5" variant="outline" onClick={() => window.location.reload()}>
            <RefreshCw className="size-4" aria-hidden="true" />
            刷新
          </Button>
        </div>
      </div>
    );
    if (isChatFirst) {
      return (
        <div className="flex h-[100dvh] flex-col overflow-hidden bg-background">
          <ChatShellHeader />
          {unavailableState}
        </div>
      );
    }
    return unavailableState;
  }

  // chat_first：独占视口（无全局 sidebar），自带 ChatShellHeader + 任务列表
  if (isChatFirst) {
    return (
      <div className="flex h-[100dvh] flex-col overflow-hidden bg-background">
        <ChatShellHeader />
        <div className="relative flex min-h-0 flex-1 overflow-hidden bg-background">
          <ChatSessionSidebarNav featureEnabled showOnlyPersistedTasks />
          <div className="flex flex-1 flex-col overflow-hidden">
            {children}
          </div>
        </div>
      </div>
    );
  }

  // 标准 Product Shell 内嵌任务列表；Flag 关闭时保留旧任务栏。
  // 新建会话页（/chat）内容区透明，让画布光晕透上来；会话页保持不透明底色。
  const isNewSessionPage = pathname === "/chat";
  return (
    <div className={isNewSessionPage ? "relative flex h-full overflow-hidden" : "relative flex h-full overflow-hidden bg-background"}>
      {shellKnown ? (
        productShellEnabled ? (
          /* 手机端「打开产品导航」按钮：走全站唯一实现 ProductMobileNavTrigger
             （标准写在那个文件里：40×40 / 圆角 10 / 图标 26px / 只有新建会话页不带底色，
             其它页面都带半透明白底）。2026-09-26 用户口径："我已经把展开按钮的标准制定好了"——
             所以这里不再自己拼 class、也不再自己写 Menu 图标。
             data-testid 仍传旧值：standard-chat-mobile-sidebar.dom.test.tsx 在断言它。 */
          <div className="absolute left-[12px] top-[10px] z-30 md:hidden">
            <ProductMobileNavTrigger
              bare={isNewSessionPage}
              data-testid="standard-chat-product-sidebar-trigger"
            />
          </div>
        ) : (
          <ChatSessionSidebarNav featureEnabled showOnlyPersistedTasks />
        )
      ) : null}
      {/* 用户口径（2026-09-26）："手机模式下新建会话页面滚动不了"。
          这一层原来是 overflow-hidden，而它的高度是固定的 h-full；
          新建会话页内容在 390×844 下比视口高 49px，被裁掉且没有滚动条。
          滚动容器交给 hero 自己（.ch-main 的 height:100% + overflow-y:auto，见 chat-hero.css），
          所以这里保持 overflow-hidden 不动（会话页要靠它 + 内部线程滚动）。 */}
      <div className="flex flex-1 flex-col overflow-hidden">
        {children}
      </div>
    </div>
  );
}
