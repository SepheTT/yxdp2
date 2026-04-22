"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, RefreshCcw } from "lucide-react";
import { createChatSession, listChatSessions } from "@/lib/api";
import { Button } from "@/components/ui/button";

export default function ChatIndexPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [retryKey, setRetryKey] = useState(0);

  useEffect(() => {
    let cancelled = false;

    async function openLatestSession(): Promise<void> {
      setLoading(true);
      setError(null);
      try {
        const result = await listChatSessions(1, 0);
        const latestSession = result.items[0];
        if (cancelled) return;
        if (latestSession?.session_id) {
          router.replace(`/chat/${latestSession.session_id}`);
          return;
        }
        const created = await createChatSession();
        if (cancelled) return;
        router.replace(`/chat/${created.session_id}`);
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "打开最近会话失败");
        setLoading(false);
      }
    }

    void openLatestSession();
    return () => {
      cancelled = true;
    };
  }, [router, retryKey]);

  return (
    <div className="flex h-full items-center justify-center bg-white">
      <div className="w-full max-w-md rounded-2xl border border-border bg-card px-6 py-8 text-center shadow-sm">
        {loading ? (
          <>
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-primary/10 text-primary">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
            <h1 className="mt-5 text-lg font-semibold text-foreground">正在打开最近会话</h1>
            <p className="mt-2 text-sm leading-6 text-muted-foreground">
              如果没有历史会话，系统会自动为你创建一个新的对话。
            </p>
          </>
        ) : (
          <>
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl bg-danger-bg text-danger-fg">
              <RefreshCcw className="h-5 w-5" />
            </div>
            <h1 className="mt-5 text-lg font-semibold text-foreground">打开会话失败</h1>
            <p className="mt-2 text-sm leading-6 text-muted-foreground">
              {error || "请稍后重试。"}
            </p>
            <div className="mt-5">
              <Button
                disabled={loading}
                onClick={() => {
                  setLoading(true);
                  setRetryKey((current) => current + 1);
                }}
              >
                重新尝试
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
