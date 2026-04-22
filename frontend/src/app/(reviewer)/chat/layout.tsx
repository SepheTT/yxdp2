"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2 } from "lucide-react";
import { ChatSessionSidebarNav } from "@/components/chat/ChatSessionSidebarNav";
import { ChatShellHeader } from "@/components/chat/ChatShellHeader";
import {
  getChatFeatureUnavailableMessage,
  getFeatureFlagsResult,
} from "@/lib/api";
import { toast } from "sonner";

export default function ChatLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [chatEnabled, setChatEnabled] = useState(false);
  const [checkingChatFeature, setCheckingChatFeature] = useState(true);

  useEffect(() => {
    let cancelled = false;

    async function ensureChatEnabled(): Promise<void> {
      const result = await getFeatureFlagsResult();
      if (cancelled) return;
      if (!result.flags.chat) {
        setChatEnabled(false);
        setCheckingChatFeature(false);
        toast.error(getChatFeatureUnavailableMessage(result, "enter"));
        router.replace("/");
        return;
      }
      setChatEnabled(true);
      setCheckingChatFeature(false);
    }

    void ensureChatEnabled();

    return () => {
      cancelled = true;
    };
  }, [router]);

  if (checkingChatFeature || !chatEnabled) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-background">
        <div className="flex flex-col items-center gap-3 text-sm text-muted-foreground">
          <Loader2 className="h-6 w-6 animate-spin text-primary" />
          <span>正在检查聊天功能…</span>
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-[100dvh] flex-col overflow-hidden bg-background">
      <ChatShellHeader />
      <div className="relative flex min-h-0 flex-1 overflow-hidden bg-background">
        <ChatSessionSidebarNav featureEnabled />
        <div className="flex flex-1 flex-col overflow-hidden">
          {children}
        </div>
      </div>
    </div>
  );
}
