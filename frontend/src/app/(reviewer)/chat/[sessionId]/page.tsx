"use client";

import React, { useEffect, useState, useRef, useCallback, useMemo } from "react";
import { useParams } from "next/navigation";
import { useChat, type Message } from "@ai-sdk/react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CodeArtifact } from "@/components/chat/CodeArtifact";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import { ChatInputArea } from "@/components/chat/ChatInputArea";
import { Button } from "@/components/ui/button";
import type { AttachedFile } from "@/components/chat/ChatInputArea";
import { ReferencedFilePicker } from "@/components/chat/ReferencedFilePicker";
import type { ReferencedFile } from "@/components/chat/ReferencedFileChips";
import { userHeaders } from "@/lib/api";
import type { LibraryFile } from "@/lib/api";
import { parseMessageSegments } from "@/components/chat/parseArtifacts";
import ArtifactCard from "@/components/chat/ArtifactCard";
import {
  Dialog,
  DialogContent,
} from "@/components/ui/dialog";
import {
  getChatSession,
  toInitialMessages,
  CHAT_API_BASE,
  getUserId,
  getAuthToken,
  listChatModels,
  updateChatSession,
  clearChatMessages,
  uploadChatFiles,
  getChatFileParseStatus,
  listSkills,
  type ChatModel,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
import { Skeleton } from "@/components/ui/skeleton";
import { Badge } from "@/components/ui/badge";
import { TooltipProvider } from "@/components/ui/tooltip";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Separator } from "@/components/ui/separator";

export default function ChatSessionPage() {
  const params = useParams();
  const sessionId = params.sessionId as string;
  const [loadingSession, setLoadingSession] = useState(true);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [initialMessages, setInitialMessages] = useState<
    ReturnType<typeof toInitialMessages>
  >([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [models, setModels] = useState<ChatModel[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);

  // Load session + history + models + skills
  useEffect(() => {
    let cancelled = false;
    setLoadingSession(true);
    setLoadError(null);

    Promise.all([
      getChatSession(sessionId),
      listChatModels(),
      listSkills({ status: "published" }).catch(() => [] as SkillItem[]),
    ])
      .then(([data, modelList, skillList]) => {
        if (cancelled) return;
        setSession(data);
        setInitialMessages(toInitialMessages(data.messages));
        setModels(modelList);
        // Deduplicate skills by skill_name, keep the latest (first in desc-order list)
        const seen = new Set<string>();
        const uniqueSkills = skillList.filter((s) => {
          if (seen.has(s.skill_name)) return false;
          seen.add(s.skill_name);
          return true;
        });
        setSkills(uniqueSkills);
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
      <div className="p-8 flex flex-col gap-4">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-20 w-full" />
        <Skeleton className="h-20 w-3/4" />
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="flex items-center justify-center h-full text-red-600">
        {loadError}
      </div>
    );
  }

  return (
    <ChatView
      key={sessionId}
      sessionId={sessionId}
      session={session!}
      initialMessages={initialMessages}
      models={models}
      skills={skills}
      onSessionUpdate={setSession}
    />
  );
}

// ─── File attachment state ──────────────────────────────────────────

let _batchCounter = 0;
function nextBatchId() {
  return `batch-${++_batchCounter}-${Date.now()}`;
}

// ─── ChatView ───────────────────────────────────────────────────────

function ChatView({
  sessionId,
  session,
  initialMessages,
  models,
  skills,
  onSessionUpdate,
}: {
  sessionId: string;
  session: ChatSession;
  initialMessages: ReturnType<typeof toInitialMessages>;
  models: ChatModel[];
  skills: SkillItem[];
  onSessionUpdate: (s: ChatSession) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const [streamError, setStreamError] = useState<string | null>(null);
  const [attachedFiles, setAttachedFiles] = useState<AttachedFile[]>([]);
  // Referenced library files — persist across messages until user removes them
  const [referencedFiles, setReferencedFiles] = useState<ReferencedFile[]>([]);
  const [refPickerOpen, setRefPickerOpen] = useState(false);
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();
  // Artifact feature flag — from session response (no extra /features fetch)
  const chatArtifactsEnabled = session.artifactsEnabled ?? false;
  const autoOpenedRef = useRef<Set<string>>(new Set());
  // Hydration gate: skip auto-open for history messages on first render
  const hydratedRef = useRef(false);
  const initialMessageIdsRef = useRef<Set<string>>(new Set(initialMessages.map((m) => m.id)));
  useEffect(() => {
    // Mark hydrated after initial render cycle completes
    hydratedRef.current = true;

    // Auto-open artifact for the LAST run_skill result in history
    if (!messages?.length) return;
    for (let i = messages.length - 1; i >= 0; i--) {
      const msg = messages[i];
      if (!msg.parts) continue;
      for (let j = (msg.parts as Array<{ type: string }>).length - 1; j >= 0; j--) {
        const part = (msg.parts as Array<Record<string, unknown>>)[j];
        if (part.type !== "tool-invocation") continue;
        const inv = part.toolInvocation as { toolName: string; state: string; toolCallId: string; result?: string };
        if (inv?.toolName !== "run_skill" || inv?.state !== "result") continue;
        try {
          const parsed = JSON.parse(typeof inv.result === "string" ? inv.result : JSON.stringify(inv.result));
          if (parsed?.output && ["html", "markdown"].includes(parsed.output_format)) {
            autoOpenedRef.current.add(inv.toolCallId);
            openArtifact({
              id: `skill-${inv.toolCallId}`,
              type: parsed.output_format === "html" ? "html" : "markdown",
              code: parsed.output,
              language: parsed.output_format,
              title: parsed.skill_name || "技能输出",
            });
            return; // found the last one, stop
          }
        } catch { /* ignore */ }
      }
    }
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const currentModel = session.model_name
    || models.find((m) => m.default)?.id
    || models[0]?.id
    || "";

  const {
    messages,
    input,
    setInput,
    data,
    setMessages,
    handleInputChange,
    handleSubmit,
    status,
    reload,
    stop,
    error,
  } = useChat({
    api: `${CHAT_API_BASE}/chat/sessions/${sessionId}/messages`,
    headers: userHeaders(),
    initialMessages: initialMessages as unknown as Message[],
    experimental_prepareRequestBody: ({ messages: msgs }) => {
      const lastMsg = msgs[msgs.length - 1];
      const body: Record<string, unknown> = {
        content: lastMsg?.content ?? "",
      };
      // Attach uploaded file_ids (new uploads)
      const uploadedIds = attachedFiles
        .filter((f) => f.fileId && !f.error)
        .map((f) => f.fileId!);
      if (uploadedIds.length > 0) {
        body.file_ids = uploadedIds;
      }
      // Referenced library file_ids — dedup against uploads
      const uploadSet = new Set(uploadedIds);
      const refIds = referencedFiles
        .map((f) => f.file_id)
        .filter((id) => !uploadSet.has(id));
      if (refIds.length > 0) {
        body.referenced_file_ids = refIds;
      }
      return body;
    },
    onFinish: (_message, options) => {
      if (options.finishReason !== "error") {
        setAttachedFiles([]);
      }
      if (options.finishReason === "error") {
        setStreamError("生成回复时出错，请重试");
      }
    },
    onError: (err) => {
      setStreamError(err.message || "网络错误，请重试");
    },
  });

  // Check data parts for error events from backend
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

  // Auto-scroll on new messages
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  // ─── Handlers ──────────────────────────────────────────────────

  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent) => {
      setStreamError(null);
      // allowEmptySubmit: when user attaches files or references but types no text,
      // useChat would silently skip without this option.
      const hasAttachments = attachedFiles.some((f) => f.fileId && !f.error);
      const hasReferences = referencedFiles.length > 0;
      handleSubmit(e, { allowEmptySubmit: hasAttachments || hasReferences });
    },
    [handleSubmit, attachedFiles, referencedFiles]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0) {
          wrappedHandleSubmit(e as unknown as React.FormEvent);
        }
      }
    },
    [wrappedHandleSubmit, input, attachedFiles, referencedFiles]
  );

  const handleFileSelect = useCallback(
    async (e: React.ChangeEvent<HTMLInputElement>) => {
      const files = Array.from(e.target.files || []);
      if (!files.length) return;

      // Tag this batch so concurrent uploads don't cross-contaminate
      const bid = nextBatchId();
      const newAttached: AttachedFile[] = files.map((f) => ({
        file: f,
        batchId: bid,
        uploading: true,
      }));
      setAttachedFiles((prev) => [...prev, ...newAttached]);

      // Upload all files, then only update entries from THIS batch
      try {
        const fileIds = await uploadChatFiles(files);
        setAttachedFiles((prev) =>
          prev.map((af) => {
            if (af.batchId !== bid) return af;
            const idx = files.indexOf(af.file);
            if (idx >= 0 && fileIds[idx]) {
              return { ...af, fileId: fileIds[idx], uploading: false };
            }
            return { ...af, uploading: false, error: "上传失败" };
          })
        );
      } catch {
        setAttachedFiles((prev) =>
          prev.map((af) =>
            af.batchId === bid
              ? { ...af, uploading: false, error: "上传失败" }
              : af
          )
        );
      }

      // Reset file input
      if (fileInputRef.current) fileInputRef.current.value = "";
    },
    []
  );

  const removeFile = useCallback((index: number) => {
    setAttachedFiles((prev) => prev.filter((_, i) => i !== index));
  }, []);

  // Poll parse status for uploaded files until all are ready
  useEffect(() => {
    const pending = attachedFiles.filter((af) => af.fileId && !af.parseReady && !af.error);
    if (!pending.length) return;

    const interval = setInterval(async () => {
      for (const af of pending) {
        if (!af.fileId) continue;
        try {
          const status = await getChatFileParseStatus(af.fileId);
          setAttachedFiles((prev) =>
            prev.map((f) => {
              if (f.fileId !== af.fileId) return f;
              return {
                ...f,
                parseProgress: status.progress,
                parseReady: status.is_ready || status.parse_status === "failed",
              };
            })
          );
        } catch {
          // ignore polling errors
        }
      }
    }, 2000);
    return () => clearInterval(interval);
  }, [attachedFiles]);

  const handleAddReference = useCallback((file: LibraryFile) => {
    setRefPickerOpen(false);
    setReferencedFiles((prev) => {
      if (prev.some((f) => f.file_id === file.file_id)) return prev;
      return [...prev, {
        file_id: file.file_id,
        original_name: file.original_name,
        is_searchable: file.is_searchable,
        visibility_scope: file.visibility_scope,
      }];
    });
  }, []);

  const handleRemoveReference = useCallback((fileId: string) => {
    setReferencedFiles((prev) => prev.filter((f) => f.file_id !== fileId));
  }, []);

  const handleModelChange = useCallback(
    async (modelId: string) => {
      if (modelId === currentModel) return;
      try {
        const updated = await updateChatSession(sessionId, {
          model_name: modelId,
        });
        onSessionUpdate(updated);
      } catch {
        // silently ignore
      }
    },
    [sessionId, currentModel, onSessionUpdate]
  );

  const handleClearContext = useCallback(async () => {
    try {
      await clearChatMessages(sessionId);
      setMessages([]);
    } catch {
      // silently ignore
    }
  }, [sessionId, setMessages]);

  const handleSkillSelect = useCallback(
    (prompt: string) => {
      setInput(prompt);
    },
    [setInput]
  );

  const referencedFileIds = useMemo(
    () => new Set(referencedFiles.map((f) => f.file_id)),
    [referencedFiles]
  );
  const canSubmit = !!(input.trim() || attachedFiles.some((f) => f.fileId) || referencedFiles.length > 0);
  const hasUploadingFiles = attachedFiles.some((f) => f.uploading);
  // Block send while any file is still being parsed by KB worker
  const hasParsingFiles = attachedFiles.some((f) => f.fileId && !f.parseReady && !f.error);

  return (
    <TooltipProvider delayDuration={300}>
      <div className="flex h-full">
        {/* Main chat area */}
        <div className={`flex flex-col ${artifactOpen && isLargeScreen ? "w-[55%]" : "w-full"} transition-all duration-200 h-full`}>
        {/* Messages area */}
        <div ref={scrollRef} className="flex-1 overflow-auto py-6">
          <div className="max-w-3xl mx-auto px-6">
            {messages.length === 0 && (
              <div className="text-center text-zinc-400 py-16">
                开始对话吧
              </div>
            )}
            {messages.map((message, idx) => {
              const isStreaming = status === "streaming" && message.role === "assistant" && idx === messages.length - 1;
              // Find last assistant message index for artifact auto-expand
              const lastAssistantIdx = messages.reduce((acc, m, i) => m.role === "assistant" ? i : acc, -1);
              return (
                <MessageBubble
                  key={message.id}
                  message={message}
                  onOpenArtifact={openArtifact}
                  autoOpenedRef={autoOpenedRef}
                  hydratedRef={hydratedRef}
                  isStreaming={isStreaming}
                  chatArtifactsEnabled={chatArtifactsEnabled}
                  isLatestAssistantMessage={idx === lastAssistantIdx}
                  isInitialHistoryMessage={initialMessageIdsRef.current.has(message.id)}
                />
              );
            })}
            {(status === "submitted" || status === "streaming") &&
              messages[messages.length - 1]?.role === "user" && (
                <div className="flex items-center gap-2 text-zinc-400 text-sm">
                  <span className="animate-pulse">●</span>
                  {status === "submitted" ? "正在思考..." : "生成中..."}
                </div>
              )}
            {(streamError || error) && (
              <div className="px-3.5 py-2.5 rounded-lg bg-red-50 text-red-600 text-sm mt-2 flex items-center justify-between">
                <span>{streamError || error?.message || "发生错误"}</span>
                <Button
                  variant="link"
                  size="sm"
                  className="text-xs text-red-700 hover:text-red-900 h-auto p-0 ml-2 shrink-0"
                  onClick={() => { setStreamError(null); reload(); }}
                >
                  重试
                </Button>
              </div>
            )}
          </div>
        </div>

        {/* Input area with toolbar */}
        <ChatInputArea
          input={input}
          onInputChange={handleInputChange}
          onSubmit={wrappedHandleSubmit}
          onKeyDown={handleKeyDown}
          onStop={stop}
          status={status}
          models={models}
          currentModel={currentModel}
          onModelChange={handleModelChange}
          skills={skills}
          onSkillSelect={handleSkillSelect}
          attachedFiles={attachedFiles}
          onFileSelect={handleFileSelect}
          onRemoveFile={removeFile}
          fileInputRef={fileInputRef}
          referencedFiles={referencedFiles}
          onOpenReferencePicker={() => setRefPickerOpen(true)}
          onRemoveReference={handleRemoveReference}
          onClearContext={handleClearContext}
          messagesLength={messages.length}
          canSubmit={canSubmit}
          hasUploadingFiles={hasUploadingFiles || hasParsingFiles}
        />
        </div>{/* end main chat area */}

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

      {/* Referenced file picker */}
      <ReferencedFilePicker
        open={refPickerOpen}
        onClose={() => setRefPickerOpen(false)}
        onSelect={handleAddReference}
        alreadyReferencedIds={referencedFileIds}
      />
    </TooltipProvider>
  );
}

// ─── Message Bubble ─────────────────────────────────────────────────

const MessageBubble = React.memo(function MessageBubble({ message, onOpenArtifact, autoOpenedRef, hydratedRef, isStreaming = false, chatArtifactsEnabled = false, isLatestAssistantMessage = false, isInitialHistoryMessage = false }: { message: Message; onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void; autoOpenedRef?: React.RefObject<Set<string>>; hydratedRef?: React.RefObject<boolean>; isStreaming?: boolean; chatArtifactsEnabled?: boolean; isLatestAssistantMessage?: boolean; isInitialHistoryMessage?: boolean }) {
  const isUser = message.role === "user";

  return (
    <div
      className={`mb-6 flex flex-col ${isUser ? "items-end" : "items-start"}`}
    >
      <div
        className={`max-w-[85%] px-4 py-3 rounded-xl text-sm leading-relaxed ${
          isUser
            ? "bg-primary text-primary-foreground"
            : "bg-muted text-foreground"
        }`}
      >
        {message.parts && message.parts.length > 0
          ? message.parts.map((part, i) => {
              if (part.type === "text") {
                if (isUser) return <span key={i}>{part.text}</span>;

                // Artifact parsing conditions:
                // 1. Flag enabled (kill switch)
                // 2. Not streaming (parse only after completion)
                // 3. Last text part after all tool invocations
                // 4. Either backend-approved history, or the latest assistant
                //    message created in THIS live session (not initial history)
                const isLastTextPart = !message.parts!.slice(i + 1).some(p => p.type === "text");
                const isAfterAllTools = !message.parts!.slice(i + 1).some(p => p.type === "tool-invocation");
                const hasBackendArtifact = (message as Message & { hasArtifact?: boolean }).hasArtifact === true;
                const isLiveLatestAssistant = isLatestAssistantMessage && !isInitialHistoryMessage;
                const shouldParseArtifacts = chatArtifactsEnabled && !isStreaming && isLastTextPart && isAfterAllTools
                  && (hasBackendArtifact || isLiveLatestAssistant);

                // During streaming, if text contains <artifact, show as plain pre
                // to avoid MarkdownRenderer choking on raw HTML/CSS/JS
                if (isStreaming && part.text.includes("<artifact")) {
                  return (
                    <React.Fragment key={i}>
                      <pre className="text-xs whitespace-pre-wrap font-mono opacity-60 max-h-[400px] overflow-auto">
                        {part.text}
                      </pre>
                      <span className="inline-block w-[2px] h-[1em] bg-foreground/70 ml-0.5 align-middle animate-blink" />
                    </React.Fragment>
                  );
                }

                if (shouldParseArtifacts) {
                  const segments = parseMessageSegments(part.text);
                  if (segments.length > 1 || (segments.length === 1 && segments[0].type === "artifact")) {
                    return (
                      <React.Fragment key={i}>
                        {segments.map((seg, si) =>
                          seg.type === "text" ? (
                            <MarkdownRenderer key={si} content={seg.content} enableArtifactPanel={!!onOpenArtifact} onOpenArtifact={onOpenArtifact} />
                          ) : (
                            <ArtifactCard
                              key={si}
                              segment={seg}
                              artifactId={`${message.id}-artifact-${si}`}
                              isLatestAssistantMessage={isLatestAssistantMessage}
                              onOpenPanel={onOpenArtifact}
                              interactiveEnabled={chatArtifactsEnabled}
                            />
                          )
                        )}
                      </React.Fragment>
                    );
                  }
                }

                // Default: MarkdownRenderer (no artifact or flag off)
                return (
                  <React.Fragment key={i}>
                    <MarkdownRenderer
                      content={part.text}
                      enableArtifactPanel={!!onOpenArtifact}
                      onOpenArtifact={onOpenArtifact}
                    />
                    {isStreaming && i === message.parts!.length - 1 && (
                      <span className="inline-block w-[2px] h-[1em] bg-foreground/70 ml-0.5 align-middle animate-blink" />
                    )}
                  </React.Fragment>
                );
              }
              if (part.type === "tool-invocation" && "toolInvocation" in part) {
                return (
                  <ToolInvocationCard
                    key={i}
                    inv={part.toolInvocation}
                    onOpenArtifact={onOpenArtifact}
                    autoOpenedRef={autoOpenedRef}
                    hydratedRef={hydratedRef}
                  />
                );
              }
              return null;
            })
          : // Fallback: render content directly
            isUser ? (
              <span>{message.content}</span>
            ) : (
              <>
                <MarkdownRenderer content={message.content} enableArtifactPanel={!!onOpenArtifact} onOpenArtifact={onOpenArtifact} />
                {isStreaming && (
                  <span className="inline-block w-[2px] h-[1em] bg-foreground/70 ml-0.5 align-middle animate-blink" />
                )}
              </>
            )}
      </div>

      {/* Message action bar (copy) */}
      {!isUser && message.content && (
        <div className="flex mt-1 opacity-0 hover:opacity-100 transition-opacity">
          <CopyButton text={message.content} />
        </div>
      )}
    </div>
  );
}, (prev, next) => {
  // These prop changes must always trigger re-render (before identity fast-path)
  if (prev.chatArtifactsEnabled !== next.chatArtifactsEnabled) return false;
  if (prev.isLatestAssistantMessage !== next.isLatestAssistantMessage) return false;
  if (prev.isInitialHistoryMessage !== next.isInitialHistoryMessage) return false;
  if (prev.isStreaming !== next.isStreaming) return false; // streaming→complete must re-render for artifact parsing
  // Other props are stable refs (useCallback / useRef), only compare message
  if (prev.message === next.message) return true;
  if (prev.message.id !== next.message.id) return false;

  const prevParts = prev.message.parts || [];
  const nextParts = next.message.parts || [];
  if (prevParts.length !== nextParts.length) return false;

  // Compare all parts for render-critical changes
  for (let i = 0; i < prevParts.length; i++) {
    const pp = prevParts[i];
    const np = nextParts[i];
    if (pp.type !== np.type) return false;
    if (pp.type === "text" && np.type === "text") {
      if (pp.text !== np.text) return false;
    }
    if (pp.type === "tool-invocation" && np.type === "tool-invocation"
        && "toolInvocation" in pp && "toolInvocation" in np) {
      if (pp.toolInvocation?.state !== np.toolInvocation?.state) return false;
      if (pp.toolInvocation?.toolCallId !== np.toolInvocation?.toolCallId) return false;
    }
  }

  // Fallback content field
  if (prev.message.content !== next.message.content) return false;

  // Streaming cursor state
  if (prev.isStreaming !== next.isStreaming) return false;

  return true;
});

// ─── Tool Invocation Card ───────────────────────────────────────────

const ToolInvocationCard = React.memo(function ToolInvocationCard({
  inv,
  onOpenArtifact,
  autoOpenedRef,
  hydratedRef,
}: {
  inv: {
    toolCallId: string;
    toolName: string;
    args: Record<string, unknown>;
    state: string;
    result?: unknown;
  };
  onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void;
  autoOpenedRef?: React.RefObject<Set<string>>;
  hydratedRef?: React.RefObject<boolean>;
}) {
  const [open, setOpen] = useState(false);
  const isComplete = inv.state === "result";
  const resultText = useMemo(() => {
    if (!inv.result) return "";
    if (typeof inv.result === "string") return inv.result;
    return JSON.stringify(inv.result, null, 2);
  }, [inv.result]);

  // Parse result to check if it's structured data
  const parsedResult = useMemo(() => {
    if (!resultText) return null;
    try {
      return JSON.parse(resultText);
    } catch {
      return null;
    }
  }, [resultText]);

  // Auto-open artifact panel for run_skill with formatted output
  // Skip during initial hydration (history replay) to avoid panel hijacking
  useEffect(() => {
    if (!hydratedRef?.current) return; // still in initial render — history replay
    if (inv.toolName !== "run_skill" || inv.state !== "result" || !onOpenArtifact) return;
    if (autoOpenedRef?.current?.has(inv.toolCallId)) return;
    try {
      const parsed = JSON.parse(resultText);
      if (!parsed?.output || !["html", "markdown"].includes(parsed.output_format)) return;
      autoOpenedRef?.current?.add(inv.toolCallId);
      onOpenArtifact({
        id: `skill-${inv.toolCallId}`,
        type: parsed.output_format === "html" ? "html" : "markdown",
        code: parsed.output,
        language: parsed.output_format,
        title: parsed.skill_name || "技能输出",
      });
    } catch { /* ignore */ }
  }, [inv.state, inv.toolName, inv.toolCallId, resultText, onOpenArtifact, autoOpenedRef, hydratedRef]);

  const toolLabel = TOOL_DISPLAY_NAMES[inv.toolName] || inv.toolName;

  // Determine if this is a run_skill result with formatted output
  const isRunSkillFormatted = inv.toolName === "run_skill" && isComplete && parsedResult?.output
    && ["html", "markdown"].includes(parsedResult.output_format);

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className="mt-2 rounded-lg border border-zinc-200 bg-white/60 overflow-hidden">
        <CollapsibleTrigger className="w-full flex items-center gap-2 px-3 py-2 text-xs text-zinc-600 hover:bg-zinc-50 transition-colors">
          {isComplete ? (
            <span className="text-green-600">&#10003;</span>
          ) : (
            <span className="animate-spin">&#9696;</span>
          )}
          <span className="font-medium">{toolLabel}</span>
          {isRunSkillFormatted ? (
            <Badge variant="secondary" className="text-[10px] h-4 px-1">
              {parsedResult.skill_name}
            </Badge>
          ) : inv.args && Object.keys(inv.args).length > 0 ? (
            <span className="text-zinc-400 truncate">
              {Object.entries(inv.args)
                .map(([k, v]) => `${k}: ${JSON.stringify(v)}`)
                .join(", ")
                .slice(0, 60)}
            </span>
          ) : null}
          <span className="ml-auto text-zinc-400">
            {open ? "▾" : "▸"}
          </span>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <Separator />
          <div className="px-3 py-2 text-xs max-h-60 overflow-auto">
            {isComplete ? (
              isRunSkillFormatted ? (
                <div className="space-y-2">
                  {parsedResult.output_format === "markdown" ? (
                    <MarkdownRenderer content={parsedResult.output} />
                  ) : (
                    <p className="text-zinc-500">HTML 文档，共 {parsedResult.output.length} 字符</p>
                  )}
                  {parsedResult.warnings?.length > 0 && (
                    <div className="text-amber-600 text-[11px]">
                      {parsedResult.warnings.map((w: string, i: number) => (
                        <div key={i}>⚠ {w}</div>
                      ))}
                    </div>
                  )}
                  {parsedResult.artifacts?.length > 0 && (
                    <div className="text-zinc-500 text-[11px]">
                      <span className="font-medium">产出文件: </span>
                      {parsedResult.artifacts.map((a: { name: string; size_bytes: number }, i: number) => (
                        <span key={i}>
                          {i > 0 ? ", " : ""}
                          {parsedResult.run_id ? (
                            <a
                              href={`${process.env.NEXT_PUBLIC_API_BASE_URL || "http://127.0.0.1:8000/api/v1"}/chat/artifacts/${parsedResult.run_id}/${encodeURIComponent(a.name)}`}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="text-blue-600 hover:text-blue-800 hover:underline"
                            >
                              {a.name}
                            </a>
                          ) : (
                            <span>{a.name}</span>
                          )}
                          {" "}({(a.size_bytes / 1024).toFixed(1)}KB)
                        </span>
                      ))}
                    </div>
                  )}
                  {onOpenArtifact && (
                    <Button
                      variant="link"
                      size="sm"
                      className="text-xs text-blue-600 hover:text-blue-800 h-auto p-0"
                      onClick={() => onOpenArtifact({
                        id: `skill-${inv.toolCallId}`,
                        type: parsedResult.output_format === "html" ? "html" : "markdown",
                        code: parsedResult.output,
                        language: parsedResult.output_format,
                        title: parsedResult.skill_name || "技能输出",
                      })}
                    >
                      在面板中打开
                    </Button>
                  )}
                </div>
              ) : parsedResult && Array.isArray(parsedResult.results) ? (
                <KBSearchResults results={parsedResult.results} />
              ) : (
                <CodeArtifact code={resultText} language="json" showOpenInPanel={!!onOpenArtifact} onOpenInPanel={onOpenArtifact} />
              )
            ) : (
              <span className="text-zinc-400">执行中...</span>
            )}
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}, (prev, next) => {
  return (
    prev.inv.toolCallId === next.inv.toolCallId &&
    prev.inv.state === next.inv.state &&
    prev.inv.result === next.inv.result &&
    prev.inv.args === next.inv.args &&
    prev.onOpenArtifact === next.onOpenArtifact
  );
});

const TOOL_DISPLAY_NAMES: Record<string, string> = {
  search_knowledge_base: "搜索知识库",
  list_review_skills: "查询审查技能",
  run_skill: "执行技能",
};

// ─── KB Search Results Display ──────────────────────────────────────

function KBSearchResults({
  results,
}: {
  results: Array<{
    doc_title?: string;
    page_no?: number;
    content?: string;
    score?: number;
  }>;
}) {
  return (
    <div className="space-y-2">
      {results.map((r, i) => (
        <div
          key={i}
          className="rounded border border-zinc-100 p-2 bg-zinc-50/50"
        >
          <div className="flex items-center gap-2 mb-1">
            <span className="font-medium text-zinc-700">
              {r.doc_title || "文档"}
            </span>
            {r.page_no != null && (
              <Badge variant="outline" className="text-[10px] h-4 px-1">
                P{r.page_no}
              </Badge>
            )}
            {r.score != null && (
              <span className="text-zinc-400 text-[10px] ml-auto">
                {(r.score * 100).toFixed(0)}%
              </span>
            )}
          </div>
          <p className="text-zinc-600 line-clamp-3">{r.content}</p>
        </div>
      ))}
    </div>
  );
}

// ─── Copy button ────────────────────────────────────────────────────

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // silently ignore
    }
  }, [text]);

  return (
    <Button
      variant="ghost"
      size="sm"
      className="text-xs text-zinc-400 hover:text-zinc-600 h-auto px-1.5 py-0.5"
      onClick={handleCopy}
      title="复制"
    >
      {copied ? "已复制" : "复制"}
    </Button>
  );
}
