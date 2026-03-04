"use client";

import { useEffect, useState, useRef, useCallback } from "react";
import { useParams } from "next/navigation";
import { useChat, type Message } from "@ai-sdk/react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { getChatSession, toInitialMessages, CHAT_API_BASE } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";

export default function ChatSessionPage() {
  const params = useParams();
  const sessionId = params.sessionId as string;
  const [loadingSession, setLoadingSession] = useState(true);
  const [initialMessages, setInitialMessages] = useState<
    ReturnType<typeof toInitialMessages>
  >([]);
  const [loadError, setLoadError] = useState<string | null>(null);

  // Load session + history
  useEffect(() => {
    let cancelled = false;
    setLoadingSession(true);
    setLoadError(null);
    getChatSession(sessionId)
      .then((data) => {
        if (cancelled) return;
        setInitialMessages(toInitialMessages(data.messages));
      })
      .catch((err) => {
        if (!cancelled) {
          setInitialMessages([]);
          setLoadError(err?.message || "加载会话失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoadingSession(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  if (loadingSession) {
    return (
      <div
        style={{
          padding: 32,
          display: "flex",
          flexDirection: "column",
          gap: 16,
        }}
      >
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-3/4" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          height: "100%",
          color: "#c0392b",
        }}
      >
        {loadError}
      </div>
    );
  }

  // key={sessionId} forces useChat to re-initialize when switching sessions,
  // ensuring initialMessages is always applied correctly.
  return (
    <ChatView
      key={sessionId}
      sessionId={sessionId}
      initialMessages={initialMessages}
    />
  );
}

/** Inner component — remounted per session via key prop. */
function ChatView({
  sessionId,
  initialMessages,
}: {
  sessionId: string;
  initialMessages: ReturnType<typeof toInitialMessages>;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [streamError, setStreamError] = useState<string | null>(null);

  const { messages, input, data, handleInputChange, handleSubmit, isLoading, stop, error } =
    useChat({
      api: `${CHAT_API_BASE}/chat/sessions/${sessionId}/messages`,
      initialMessages: initialMessages as unknown as Message[],
      experimental_prepareRequestBody: ({ messages: msgs }) => ({
        content: msgs[msgs.length - 1]?.content ?? "",
      }),
      onFinish: (_message, options) => {
        if (options.finishReason === "error") {
          setStreamError("生成回复时出错，请重试");
        }
      },
      onError: (err) => {
        setStreamError(err.message || "网络错误，请重试");
      },
    });

  // Check data parts for error events from backend
  useEffect(() => {
    if (!data || data.length === 0) return;
    const last = data[data.length - 1] as unknown;
    if (Array.isArray(last)) {
      const errPart = last.find(
        (d: Record<string, unknown>) => d?.type === "error"
      );
      if (errPart && typeof errPart === "object" && "message" in errPart) {
        setStreamError(String((errPart as { message: string }).message));
      }
    }
  }, [data]);

  // Clear error when user starts a new message
  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent) => {
      setStreamError(null);
      handleSubmit(e);
    },
    [handleSubmit]
  );

  // Auto-scroll on new messages
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (input.trim()) {
          wrappedHandleSubmit(e as unknown as React.FormEvent);
        }
      }
    },
    [wrappedHandleSubmit, input]
  );

  return (
    <div style={{ display: "flex", flexDirection: "column", height: "100%" }}>
      {/* Messages area */}
      <div
        ref={scrollRef}
        style={{ flex: 1, overflow: "auto", padding: "24px 0" }}
      >
        <div style={{ maxWidth: 768, margin: "0 auto", padding: "0 24px" }}>
          {messages.length === 0 && (
            <div
              style={{
                textAlign: "center",
                color: "#9a9a95",
                padding: "64px 0",
              }}
            >
              开始对话吧
            </div>
          )}
          {messages.map((message) => (
            <div
              key={message.id}
              style={{
                marginBottom: 24,
                display: "flex",
                flexDirection: "column",
                alignItems:
                  message.role === "user" ? "flex-end" : "flex-start",
              }}
            >
              <div
                style={{
                  maxWidth: "85%",
                  padding: "12px 16px",
                  borderRadius: 12,
                  background:
                    message.role === "user" ? "#ae5630" : "#f5f5f0",
                  color: message.role === "user" ? "#fff" : "#1a1a18",
                  fontSize: 14,
                  lineHeight: 1.7,
                }}
              >
                {message.parts?.map((part, i) => {
                  if (part.type === "text") {
                    return message.role === "assistant" ? (
                      <div key={i} className="prose prose-sm max-w-none">
                        <ReactMarkdown remarkPlugins={[remarkGfm]}>
                          {part.text}
                        </ReactMarkdown>
                      </div>
                    ) : (
                      <span key={i}>{part.text}</span>
                    );
                  }
                  if (
                    part.type === "tool-invocation" &&
                    "toolInvocation" in part
                  ) {
                    const inv = part.toolInvocation;
                    return (
                      <div
                        key={i}
                        style={{
                          padding: "8px 12px",
                          borderRadius: 8,
                          background: "rgba(0,0,0,0.04)",
                          fontSize: 12,
                          color: "#6b6b65",
                          marginTop: 8,
                        }}
                      >
                        <div style={{ fontWeight: 500 }}>
                          🔧 {inv.toolName}
                          {inv.state === "result" ? " ✓" : " ..."}
                        </div>
                        {inv.state === "result" && inv.result && (
                          <div style={{ marginTop: 4, whiteSpace: "pre-wrap" }}>
                            {typeof inv.result === "string"
                              ? inv.result.slice(0, 200)
                              : JSON.stringify(inv.result).slice(0, 200)}
                          </div>
                        )}
                      </div>
                    );
                  }
                  return null;
                }) ??
                  // Fallback: render content directly
                  (message.role === "assistant" ? (
                    <div className="prose prose-sm max-w-none">
                      <ReactMarkdown remarkPlugins={[remarkGfm]}>
                        {message.content}
                      </ReactMarkdown>
                    </div>
                  ) : (
                    <span>{message.content}</span>
                  ))}
              </div>
            </div>
          ))}
          {isLoading &&
            messages[messages.length - 1]?.role === "user" && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  color: "#9a9a95",
                  fontSize: 13,
                }}
              >
                <span className="animate-pulse">●</span> 正在思考...
              </div>
            )}
          {(streamError || error) && (
            <div
              style={{
                padding: "10px 14px",
                borderRadius: 8,
                background: "rgba(192, 57, 43, 0.08)",
                color: "#c0392b",
                fontSize: 13,
                marginTop: 8,
              }}
            >
              {streamError || error?.message || "发生错误"}
            </div>
          )}
        </div>
      </div>

      {/* Input area */}
      <div
        style={{
          borderTop: "1px solid rgba(0,0,0,0.08)",
          padding: "12px 24px 16px",
          background: "#fff",
        }}
      >
        <form
          onSubmit={wrappedHandleSubmit}
          style={{
            maxWidth: 768,
            margin: "0 auto",
            display: "flex",
            gap: 8,
            alignItems: "flex-end",
          }}
        >
          <Textarea
            value={input}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            placeholder="输入消息..."
            rows={1}
            style={{
              flex: 1,
              resize: "none",
              minHeight: 42,
              maxHeight: 160,
            }}
          />
          {isLoading ? (
            <Button type="button" variant="outline" size="sm" onClick={stop}>
              停止
            </Button>
          ) : (
            <Button
              type="submit"
              variant="accent"
              size="sm"
              disabled={!input.trim()}
            >
              发送
            </Button>
          )}
        </form>
      </div>
    </div>
  );
}
