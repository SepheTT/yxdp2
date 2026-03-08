"use client";

import { useEffect, useRef, useState, useMemo, useCallback } from "react";
import { useChat, type Message } from "@ai-sdk/react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import {
  Dialog,
  DialogContent,
} from "@/components/ui/dialog";
import { ArrowLeft, Send } from "lucide-react";
import {
  STUDIO_AI_CREATE_API,
  getUserId,
  getAuthToken,
} from "@/lib/api";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CodeArtifact } from "@/components/chat/CodeArtifact";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";

type StudioToolInvocationPayload = {
  toolCallId: string;
  toolName: string;
  args: Record<string, unknown>;
  state: string;
  result?: unknown;
};

type StudioRequestMessage = {
  role: "user" | "assistant";
  content: string;
  parts: Array<
    | { type: "text"; text: string }
    | { type: "tool-invocation"; toolInvocation: StudioToolInvocationPayload }
  >;
};

function normalizeStudioMessages(messages: Message[]): StudioRequestMessage[] {
  return messages.flatMap((message) => {
    if (message.role !== "user" && message.role !== "assistant") {
      return [];
    }

    const parts: StudioRequestMessage["parts"] = [];
    if (Array.isArray(message.parts)) {
      for (const part of message.parts) {
        if (part.type === "text") {
          parts.push({ type: "text", text: part.text });
          continue;
        }
        if (part.type === "tool-invocation" && "toolInvocation" in part) {
          const inv = part.toolInvocation;
          const resultPayload =
            "result" in inv && inv.result !== undefined
              ? { result: inv.result }
              : {};
          parts.push({
            type: "tool-invocation",
            toolInvocation: {
              toolCallId: inv.toolCallId,
              toolName: inv.toolName,
              args: (inv.args ?? {}) as Record<string, unknown>,
              state: inv.state,
              ...resultPayload,
            },
          });
        }
      }
    }

    return [{
      role: message.role,
      content: message.content ?? "",
      parts,
    }];
  });
}

export default function AICreatePage() {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [creationToken, setCreationToken] = useState<string | null>(null);
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();

  const {
    messages,
    input,
    setInput,
    data,
    handleSubmit,
    status,
    reload,
    error,
  } = useChat({
    api: STUDIO_AI_CREATE_API,
    headers: {
      ...(getAuthToken()
        ? { Authorization: `Bearer ${getAuthToken()}` }
        : {}),
      "X-User-Id": getUserId(),
    },
    experimental_prepareRequestBody: ({ messages: msgs }) => {
      return {
        messages: normalizeStudioMessages(msgs),
        ...(creationToken ? { creation_token: creationToken } : {}),
      };
    },
    onFinish: (_message, options) => {
      if (options.finishReason === "error") {
        setStreamError("AI 回复出错，请重试");
      }
    },
    onError: (err) => {
      setStreamError(err.message || "网络错误，请重试");
    },
  });

  // Extract creation_token from the LATEST create_skill_from_chat result (reverse scan)
  useEffect(() => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const msg = messages[i];
      if (!msg.parts) continue;
      for (let j = msg.parts.length - 1; j >= 0; j--) {
        const part = msg.parts[j];
        if (part.type !== "tool-invocation" || !("toolInvocation" in part)) continue;
        const inv = part.toolInvocation;
        if (inv.toolName !== "create_skill_from_chat" || inv.state !== "result") continue;
        try {
          const result = typeof inv.result === "string" ? JSON.parse(inv.result) : inv.result;
          if (result?.ok && result?.creation_token) {
            setCreationToken((prev) => prev === result.creation_token ? prev : result.creation_token);
            return;
          }
        } catch { /* ignore parse errors */ }
      }
    }
  }, [messages]);

  // Check data parts for error events
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const dataLen = data?.length ?? 0;
  useEffect(() => {
    if (!data || data.length === 0) return;
    const last = data[data.length - 1] as unknown;
    if (Array.isArray(last)) {
      const errPart = last.find(
        (d: Record<string, unknown>) => d?.type === "error"
      );
      if (errPart && typeof errPart === "object" && "message" in errPart) {
        const msg = String((errPart as { message: string }).message);
        setStreamError((prev) => (prev === msg ? prev : msg));
      }
    }
  }, [dataLen]);

  // Auto-scroll
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent) => {
      setStreamError(null);
      handleSubmit(e);
    },
    [handleSubmit]
  );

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
    <div className="flex h-full bg-zinc-50">
      {/* Main content area */}
      <div className={`flex flex-col ${artifactOpen && isLargeScreen ? "w-[55%]" : "w-full"} transition-all duration-200 h-full`}>
        {/* Header */}
        <div className="flex items-center gap-3 px-4 py-3 border-b border-zinc-200 bg-white">
          <Link href="/skill-studio">
            <Button variant="ghost" size="icon" className="h-8 w-8">
              <ArrowLeft className="h-4 w-4" />
            </Button>
          </Link>
          <h1 className="text-sm font-semibold text-zinc-900">
            AI 对话创建技能
          </h1>
          <Badge variant="secondary" className="text-xs">
            无状态对话
          </Badge>
        </div>

        {/* Messages */}
        <div ref={scrollRef} className="flex-1 overflow-y-auto p-4 space-y-4">
          {messages.length === 0 && (
            <div className="text-center text-zinc-400 text-sm mt-20">
              <p>描述你想要创建的技能，AI 会引导你完成创建过程。</p>
              <p className="mt-1 text-xs">例如：&ldquo;帮我创建一个文本翻译技能&rdquo;</p>
            </div>
          )}

          {messages.map((message) => (
            <MessageBubble key={message.id} message={message} onOpenArtifact={openArtifact} />
          ))}

          {(status === "submitted" || status === "streaming") && messages.length > 0 && !messages[messages.length - 1]?.content && (
            <div className="flex justify-start">
              <div className="bg-[#f5f5f0] text-zinc-400 px-4 py-3 rounded-xl text-sm flex items-center gap-2">
                <span className="animate-pulse">●</span>
                {status === "submitted" ? "思考中..." : "生成中..."}
              </div>
            </div>
          )}
        </div>

        {/* Error bar */}
        {(streamError || error) && (
          <div className="px-4 py-2 bg-red-50 text-red-600 text-xs border-t border-red-100 flex items-center justify-between">
            <span>{streamError || error?.message}</span>
            <button
              onClick={() => { setStreamError(null); reload(); }}
              className="text-xs text-red-700 hover:text-red-900 underline ml-2 shrink-0"
            >
              重试
            </button>
          </div>
        )}

        {/* Input */}
        <div className="border-t border-zinc-200 bg-white p-4">
          <form onSubmit={wrappedHandleSubmit} className="flex gap-2">
            <Textarea
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={handleKeyDown}
              placeholder="描述你想创建的技能..."
              className="min-h-[44px] max-h-[120px] resize-none text-sm"
              rows={1}
            />
            <Button
              type="submit"
              size="icon"
              disabled={(status === "submitted" || status === "streaming") || !input.trim()}
              className="h-[44px] w-[44px] shrink-0"
            >
              <Send className="h-4 w-4" />
            </Button>
          </form>
        </div>
      </div>

      {/* Artifact side panel (lg+) */}
      {artifactOpen && isLargeScreen && artifactData && (
        <div className="w-[45%] border-l border-zinc-100 overflow-hidden">
          <ArtifactPanel data={artifactData} onClose={closeArtifact} />
        </div>
      )}

      {/* Artifact dialog (<lg) */}
      {artifactOpen && !isLargeScreen && artifactData && (
        <Dialog open onOpenChange={(open) => { if (!open) closeArtifact(); }}>
          <DialogContent className="max-w-[95vw] h-[90vh] p-0">
            <ArtifactPanel data={artifactData} onClose={closeArtifact} />
          </DialogContent>
        </Dialog>
      )}
    </div>
  );
}

// ─── Message Bubble ─────────────────────────────────────────────────

function MessageBubble({ message, onOpenArtifact }: { message: Message; onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void }) {
  const isUser = message.role === "user";

  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[85%] px-4 py-3 rounded-xl text-sm leading-relaxed ${
          isUser
            ? "bg-[#ae5630] text-white"
            : "bg-[#f5f5f0] text-[#1a1a18]"
        }`}
      >
        {message.parts && message.parts.length > 0
          ? message.parts.map((part, i) => {
              if (part.type === "text") {
                return isUser ? (
                  <span key={i}>{part.text}</span>
                ) : (
                  <MarkdownRenderer
                    key={i}
                    content={part.text}
                    enableArtifactPanel={!!onOpenArtifact}
                    onOpenArtifact={onOpenArtifact}
                  />
                );
              }
              if (part.type === "tool-invocation" && "toolInvocation" in part) {
                return (
                  <ToolResultCard
                    key={i}
                    inv={part.toolInvocation}
                    onOpenArtifact={onOpenArtifact}
                  />
                );
              }
              return null;
            })
          : isUser ? (
              <span>{message.content}</span>
            ) : (
              <MarkdownRenderer content={message.content} enableArtifactPanel={!!onOpenArtifact} onOpenArtifact={onOpenArtifact} />
            )}
      </div>
    </div>
  );
}

// ─── Tool Result Card ────────────────────────────────────────────────

function ToolResultCard({
  inv,
  onOpenArtifact,
}: {
  inv: {
    toolCallId: string;
    toolName: string;
    args: Record<string, unknown>;
    state: string;
    result?: unknown;
  };
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
}) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const isComplete = inv.state === "result";

  const parsedResult = useMemo(() => {
    if (!inv.result) return null;
    const text = typeof inv.result === "string" ? inv.result : JSON.stringify(inv.result);
    try {
      return JSON.parse(text);
    } catch {
      return null;
    }
  }, [inv.result]);

  const isSuccess = parsedResult?.ok === true;

  const toolLabel = useMemo(() => {
    switch (inv.toolName) {
      case "create_skill_from_chat": return "创建技能";
      case "preview_skill": return "预览技能";
      case "test_skill_prompt": return "测试 Prompt";
      case "update_skill_prompt": return "更新技能";
      default: return inv.toolName;
    }
  }, [inv.toolName]);

  const warnings = Array.isArray(parsedResult?.warnings)
    ? parsedResult.warnings.filter((w: unknown): w is string => typeof w === "string")
    : [];

  return (
    <div className="mt-2 space-y-2">
      <Collapsible open={open} onOpenChange={setOpen}>
        <div className="rounded-lg border border-zinc-200 bg-white/60 overflow-hidden">
          <CollapsibleTrigger className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-600 hover:bg-zinc-50 transition-colors">
            {isComplete ? (
              <span className={isSuccess ? "text-green-600" : "text-red-500"}>
                {isSuccess ? "\u2713" : "\u2717"}
              </span>
            ) : (
              <span className="text-zinc-400 animate-pulse">{"\u2022"}</span>
            )}
            <span className="font-medium">{toolLabel}</span>
          </CollapsibleTrigger>
          <CollapsibleContent>
            <div className="px-3 pb-2 text-xs">
              <CodeArtifact code={JSON.stringify(inv.args, null, 2)} language="json" showOpenInPanel={!!onOpenArtifact} onOpenInPanel={onOpenArtifact} />
              {inv.result != null && (
                <div className="mt-1">
                  <CodeArtifact
                    code={typeof inv.result === "string"
                      ? inv.result
                      : JSON.stringify(inv.result as Record<string, unknown>, null, 2)}
                    language="json"
                    showOpenInPanel={!!onOpenArtifact}
                    onOpenInPanel={onOpenArtifact}
                  />
                </div>
              )}
            </div>
          </CollapsibleContent>
        </div>
      </Collapsible>

      {/* preview_skill result card */}
      {isComplete && isSuccess && inv.toolName === "preview_skill" && parsedResult?.preview && (
        <div className="rounded-lg border border-blue-200 bg-blue-50 p-3 space-y-1.5">
          <div className="flex items-center gap-2">
            <span className="text-blue-600 text-sm font-medium">技能预览</span>
            <Badge variant="secondary" className="text-xs">
              {parsedResult.preview.skill_name}
            </Badge>
          </div>
          {parsedResult.preview.clinical_intent && (
            <p className="text-xs text-zinc-600">
              用途：{parsedResult.preview.clinical_intent}
            </p>
          )}
          {parsedResult.preview.fields_summary && (
            <div className="text-xs text-zinc-500">
              <p className="font-medium text-zinc-600 mb-0.5">输入字段：</p>
              <pre className="whitespace-pre-wrap">{parsedResult.preview.fields_summary}</pre>
            </div>
          )}
          {parsedResult.preview.prompt_preview && (
            <div className="text-xs text-zinc-500">
              <p className="font-medium text-zinc-600 mb-0.5">Prompt 预览：</p>
              <p className="bg-white/60 rounded px-2 py-1 font-mono">
                {parsedResult.preview.prompt_preview}
              </p>
            </div>
          )}
        </div>
      )}

      {/* test_skill_prompt result card */}
      {isComplete && inv.toolName === "test_skill_prompt" && parsedResult && (
        <div className={`rounded-lg border p-3 space-y-1.5 ${
          isSuccess ? "border-green-200 bg-green-50" : "border-yellow-200 bg-yellow-50"
        }`}>
          <div className="flex items-center gap-2">
            <span className={`text-sm font-medium ${isSuccess ? "text-green-600" : "text-yellow-600"}`}>
              {isSuccess ? "测试结果" : "测试失败"}
            </span>
            {isSuccess && parsedResult.usage?.total_tokens && (
              <Badge variant="secondary" className="text-xs">
                {parsedResult.usage.total_tokens} tokens
              </Badge>
            )}
          </div>
          {isSuccess && parsedResult.output ? (
            <div className="text-xs bg-white/60 rounded p-2 max-h-[300px] overflow-y-auto">
              <MarkdownRenderer content={parsedResult.output} />
            </div>
          ) : parsedResult.error ? (
            <p className="text-xs text-yellow-700">{parsedResult.error}</p>
          ) : null}
        </div>
      )}

      {/* update_skill_prompt result card */}
      {isComplete && isSuccess && inv.toolName === "update_skill_prompt" && parsedResult && (
        <div className="rounded-lg border border-green-200 bg-green-50 p-3 space-y-1">
          <div className="flex items-center gap-2">
            <span className="text-green-600 text-sm font-medium">版本已更新</span>
            {parsedResult.version_label && (
              <Badge variant="secondary" className="text-xs">
                {parsedResult.version_label}
              </Badge>
            )}
          </div>
          {warnings.length > 0 && (
            <div className="rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 text-xs text-amber-700 space-y-1">
              {warnings.map((warning: string, index: number) => (
                <div key={index}>⚠ {warning}</div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* create_skill_from_chat success card */}
      {isComplete && isSuccess && inv.toolName === "create_skill_from_chat" && parsedResult && (
        <div className="rounded-lg border border-green-200 bg-green-50 p-3 space-y-2">
          <div className="flex items-center gap-2">
            <span className="text-green-600 text-sm font-medium">
              技能创建成功
            </span>
            <Badge variant="secondary" className="text-xs">
              {parsedResult.skill_name}
            </Badge>
          </div>
          {parsedResult.activation_hint && (
            <p className="text-xs text-zinc-500">
              {parsedResult.activation_hint}
            </p>
          )}
          {warnings.length > 0 && (
            <div className="rounded-md border border-amber-200 bg-amber-50 px-2 py-1.5 text-xs text-amber-700 space-y-1">
              {warnings.map((warning: string, index: number) => (
                <div key={index}>⚠ {warning}</div>
              ))}
            </div>
          )}
          <Button
            size="sm"
            className="h-7 text-xs mt-1"
            onClick={() => router.push(parsedResult.editor_url || `/skill-studio/prompt/${parsedResult.skill_id}`)}
          >
            进入编辑器
          </Button>
        </div>
      )}
    </div>
  );
}
