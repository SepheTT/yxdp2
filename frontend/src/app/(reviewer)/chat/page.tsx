"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, RefreshCcw } from "lucide-react";
import { createChatSession, listChatSessions } from "@/lib/api";
import { Button } from "@/components/ui/button";

const OPEN_RECENT_TIMEOUT_MS = 6000;
const CREATE_SESSION_TIMEOUT_MS = 6000;

function withTimeout<T>(promise: Promise<T>, timeoutMs: number, message: string): Promise<T> {
  return new Promise((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error(message)), timeoutMs);
    promise.then(
      (value) => {
        window.clearTimeout(timer);
        resolve(value);
      },
      (error) => {
        window.clearTimeout(timer);
        reject(error);
      },
    );
  });
}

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
        const result = await withTimeout(
          listChatSessions(1, 0),
          OPEN_RECENT_TIMEOUT_MS,
          "打开最近会话超时",
        );
        const latestSession = result.items[0];
        if (cancelled) return;
        if (latestSession?.session_id) {
          router.replace(`/chat/${latestSession.session_id}`);
          return;
        }
      } catch {
        // Recent-session lookup is a convenience. If it is slow or unavailable,
        // fall through and open a new session instead of trapping users here.
      }

      try {
        if (cancelled) return;
        const created = await withTimeout(
          createChatSession(),
          CREATE_SESSION_TIMEOUT_MS,
          "创建新会话超时",
        );
        if (cancelled) return;
        router.replace(`/chat/${created.session_id}`);
      } catch (err) {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "没有打开最近会话，你可以重新尝试。");
        setLoading(false);
      }
    }

    void openLatestSession();
    return () => {
      cancelled = true;
    };
  }, [router, retryKey]);

  return (
    <div className="flex h-full items-center justify-center bg-background px-4">
      <div className="w-full max-w-md rounded-md border border-border bg-surface px-6 py-8 text-center shadow-sm">
        {loading ? (
          <>
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-sm border border-border-faint bg-surface-subtle text-primary">
              <Loader2 className="h-6 w-6 animate-spin" />
            </div>
            <h1 className="mt-5 text-lg font-semibold text-foreground">正在打开最近会话</h1>
            <p className="mt-2 text-sm leading-6 text-muted-foreground">
              如果最近会话没有及时打开，系统会直接为你创建一个新的对话。
            </p>
          </>
        ) : (
          <>
            <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-sm border border-danger-border bg-danger-bg text-danger-fg">
              <RefreshCcw className="h-5 w-5" />
            </div>
            <h1 className="mt-5 text-lg font-semibold text-foreground">没有打开会话</h1>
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
