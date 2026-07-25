"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, RefreshCw } from "lucide-react";
import { ChatSessionSidebarNav } from "@/components/chat/ChatSessionSidebarNav";
import { ChatShellHeader } from "@/components/chat/ChatShellHeader";
import {
  getChatFeatureUnavailableMessage,
  getFeatureFlagsResult,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { SidebarTrigger } from "@/components/ui/sidebar";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const { user } = useAuth();
  const isChatFirst = user?.access_profile === "chat_first";
  const [chatEnabled, setChatEnabled] = useState(false);
  const [productShellEnabled, setProductShellEnabled] = useState(false);
  const [checkingChatFeature, setCheckingChatFeature] = useState(true);
  const [chatUnavailableMessage, setChatUnavailableMessage] = useState("任务功能当前不可用");

  useEffect(() => {
    let cancelled = false;

    async function ensureChatEnabled(): Promise<void> {
      const result = await getFeatureFlagsResult();
      if (cancelled) return;
      setProductShellEnabled(result.flags.product_shell_v1);
      if (!result.flags.chat) {
        setChatEnabled(false);
        setChatUnavailableMessage(getChatFeatureUnavailableMessage(result, "enter"));
        setCheckingChatFeature(false);
        toast.error(getChatFeatureUnavailableMessage(result, "enter"));
        if (!isChatFirst) {
          router.replace("/");
        }
        return;
      }
      setChatEnabled(true);
      setCheckingChatFeature(false);
    }

    void ensureChatEnabled();

    return () => {
      cancelled = true;
    };
  }, [isChatFirst, router]);

  if (checkingChatFeature) {
    return (
      <div className="flex h-full items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-3 text-sm text-muted-foreground">
          <Loader2 className="h-6 w-6 animate-spin text-primary" />
          <span>正在检查任务功能…</span>
        </div>
      </div>
    );
  }

  if (!chatEnabled) {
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
  return (
    <div className="relative flex h-full overflow-hidden bg-background">
      {productShellEnabled ? (
        <div className="absolute left-3 top-3 z-30 md:hidden">
          <SidebarTrigger
            aria-label="打开产品导航"
            data-testid="standard-chat-product-sidebar-trigger"
            className="size-9 rounded-full bg-surface shadow-sm"
          />
        </div>
      ) : (
        <ChatSessionSidebarNav featureEnabled showOnlyPersistedTasks />
      )}
      <div className="flex flex-1 flex-col overflow-hidden">
        {children}
      </div>
    </div>
  );
}
