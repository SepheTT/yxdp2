"use client";

import { useEffect, useState, useRef, useCallback, useMemo } from "react";
import { useParams } from "next/navigation";
import { useChat, type Message } from "@ai-sdk/react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { CodeArtifact } from "@/components/chat/CodeArtifact";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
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
  uploadFiles,
  listSkills,
  type ChatModel,
  type ChatSession,
  type SkillItem,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { Badge } from "@/components/ui/badge";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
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

type AttachedFile = {
  file: File;
  batchId: string;
  fileId?: string;
  uploading: boolean;
  error?: string;
};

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
  const [modelOpen, setModelOpen] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [skillSearch, setSkillSearch] = useState("");
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();
  const autoOpenedRef = useRef<Set<string>>(new Set());
  // Hydration gate: skip auto-open for history messages on first render
  const hydratedRef = useRef(false);
  useEffect(() => {
    // Mark hydrated after initial render cycle completes
    hydratedRef.current = true;
  }, []);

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
    headers: {
      ...(getAuthToken() ? { "Authorization": `Bearer ${getAuthToken()}` } : {}),
      "X-User-Id": getUserId(),
    },
    initialMessages: initialMessages as unknown as Message[],
    experimental_prepareRequestBody: ({ messages: msgs }) => {
      const lastMsg = msgs[msgs.length - 1];
      const body: Record<string, unknown> = {
        content: lastMsg?.content ?? "",
      };
      // Attach uploaded file_ids
      const uploadedIds = attachedFiles
        .filter((f) => f.fileId && !f.error)
        .map((f) => f.fileId!);
      if (uploadedIds.length > 0) {
        body.file_ids = uploadedIds;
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

  // Auto-scroll on new messages
  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  // ─── Handlers ──────────────────────────────────────────────────

  const wrappedHandleSubmit = useCallback(
    (e: React.FormEvent) => {
      setStreamError(null);
      // allowEmptySubmit: when user attaches files but types no text,
      // useChat would silently skip without this option.
      const hasAttachments = attachedFiles.some((f) => f.fileId && !f.error);
      handleSubmit(e, { allowEmptySubmit: hasAttachments });
    },
    [handleSubmit, attachedFiles]
  );

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        if (input.trim() || attachedFiles.some((f) => f.fileId)) {
          wrappedHandleSubmit(e as unknown as React.FormEvent);
        }
      }
    },
    [wrappedHandleSubmit, input, attachedFiles]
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
        const fileIds = await uploadFiles(files);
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

  const handleModelChange = useCallback(
    async (modelId: string) => {
      setModelOpen(false);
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

  const filteredSkills = useMemo(() => {
    if (!skillSearch.trim()) return skills;
    const q = skillSearch.toLowerCase();
    return skills.filter(
      (s) =>
        s.skill_name.toLowerCase().includes(q) ||
        s.skill_code.toLowerCase().includes(q) ||
        s.skill_category.toLowerCase().includes(q)
    );
  }, [skills, skillSearch]);

  const handleSkillSelect = useCallback(
    (skill: SkillItem) => {
      setSkillsOpen(false);
      const prompt = `请使用「${skill.skill_name}」技能（${skill.skill_category}）进行审查分析。`;
      setInput(prompt);
    },
    [setInput]
  );

  const canSubmit = input.trim() || attachedFiles.some((f) => f.fileId);
  const hasUploadingFiles = attachedFiles.some((f) => f.uploading);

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
            {messages.map((message) => (
              <MessageBubble key={message.id} message={message} onOpenArtifact={openArtifact} autoOpenedRef={autoOpenedRef} hydratedRef={hydratedRef} />
            ))}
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
                <button
                  onClick={() => { setStreamError(null); reload(); }}
                  className="text-xs text-red-700 hover:text-red-900 underline ml-2 shrink-0"
                >
                  重试
                </button>
              </div>
            )}
          </div>
        </div>

        {/* Input area with toolbar */}
        <div className="border-t border-zinc-100 bg-white px-6 pt-2 pb-4">
          <div className="max-w-3xl mx-auto">
            {/* Toolbar */}
            <div className="flex items-center gap-1 mb-2">
              {/* File attach button */}
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs text-zinc-500"
                    onClick={() => fileInputRef.current?.click()}
                    disabled={status === "submitted" || status === "streaming"}
                  >
                    <PaperclipIcon className="h-3.5 w-3.5 mr-1" />
                    附件
                  </Button>
                </TooltipTrigger>
                <TooltipContent>上传文件作为参考</TooltipContent>
              </Tooltip>

              <input
                ref={fileInputRef}
                type="file"
                multiple
                className="hidden"
                onChange={handleFileSelect}
                accept=".pdf,.txt,.md,.csv,.json,.xml,.html"
              />

              <Separator orientation="vertical" className="h-4 mx-1" />

              {/* Model selector */}
              {models.length > 0 && (
                <Popover open={modelOpen} onOpenChange={setModelOpen}>
                  <PopoverTrigger asChild>
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      className="h-7 px-2 text-xs text-zinc-500"
                    >
                      <BrainIcon className="h-3.5 w-3.5 mr-1" />
                      {currentModel || "选择模型"}
                    </Button>
                  </PopoverTrigger>
                  <PopoverContent className="w-56 p-1" align="start">
                    {models.map((m) => (
                      <button
                        key={m.id}
                        className={`w-full text-left px-3 py-2 text-sm rounded-md transition-colors ${
                          m.id === currentModel
                            ? "bg-zinc-100 font-medium"
                            : "hover:bg-zinc-50"
                        }`}
                        onClick={() => handleModelChange(m.id)}
                      >
                        {m.name}
                        {m.default && (
                          <span className="ml-2 text-xs text-zinc-400">
                            默认
                          </span>
                        )}
                      </button>
                    ))}
                  </PopoverContent>
                </Popover>
              )}

              {/* Skills browser */}
              {skills.length > 0 && (
                <>
                  <Separator orientation="vertical" className="h-4 mx-1" />
                  <Popover open={skillsOpen} onOpenChange={setSkillsOpen}>
                    <PopoverTrigger asChild>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        className="h-7 px-2 text-xs text-zinc-500"
                      >
                        <SkillIcon className="h-3.5 w-3.5 mr-1" />
                        审查技能
                      </Button>
                    </PopoverTrigger>
                    <PopoverContent className="w-72 p-2" align="start">
                      <input
                        type="text"
                        placeholder="搜索技能..."
                        value={skillSearch}
                        onChange={(e) => setSkillSearch(e.target.value)}
                        className="w-full px-2.5 py-1.5 text-xs border border-zinc-200 rounded-md mb-2 outline-none focus:border-zinc-400"
                      />
                      <div className="max-h-60 overflow-auto space-y-0.5">
                        {filteredSkills.length === 0 && (
                          <div className="text-xs text-zinc-400 text-center py-3">
                            无匹配技能
                          </div>
                        )}
                        {filteredSkills.map((s) => (
                          <button
                            key={s.skill_id}
                            className="w-full text-left px-2.5 py-2 text-sm rounded-md hover:bg-zinc-50 transition-colors"
                            onClick={() => handleSkillSelect(s)}
                          >
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-zinc-700 text-xs">
                                {s.skill_name}
                              </span>
                              <Badge
                                variant="outline"
                                className="text-[10px] h-4 px-1 shrink-0"
                              >
                                {s.execution_profile === "general_flexible"
                                  ? "通用"
                                  : "医学"}
                              </Badge>
                            </div>
                            <div className="text-[11px] text-zinc-400 mt-0.5">
                              {s.skill_category} · {s.skill_code}
                            </div>
                          </button>
                        ))}
                      </div>
                    </PopoverContent>
                  </Popover>
                </>
              )}

              <Separator orientation="vertical" className="h-4 mx-1" />

              {/* Clear context */}
              <Tooltip>
                <TooltipTrigger asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs text-zinc-500"
                    onClick={handleClearContext}
                    disabled={status === "submitted" || status === "streaming" || messages.length === 0}
                  >
                    <RefreshIcon className="h-3.5 w-3.5 mr-1" />
                    清空上下文
                  </Button>
                </TooltipTrigger>
                <TooltipContent>清除所有消息历史</TooltipContent>
              </Tooltip>
            </div>

            {/* Attached files */}
            {attachedFiles.length > 0 && (
              <div className="flex flex-wrap gap-1.5 mb-2">
                {attachedFiles.map((af, i) => (
                  <Badge
                    key={i}
                    variant={af.error ? "destructive" : "secondary"}
                    className="gap-1 text-xs pr-1"
                  >
                    {af.uploading && (
                      <span className="animate-spin mr-1">⏳</span>
                    )}
                    {af.file.name.length > 20
                      ? af.file.name.slice(0, 17) + "..."
                      : af.file.name}
                    <button
                      className="ml-1 rounded-full hover:bg-zinc-200 w-4 h-4 flex items-center justify-center text-xs"
                      onClick={() => removeFile(i)}
                    >
                      ×
                    </button>
                  </Badge>
                ))}
              </div>
            )}

            {/* Input + send */}
            <form
              onSubmit={wrappedHandleSubmit}
              className="flex gap-2 items-end"
            >
              <Textarea
                value={input}
                onChange={handleInputChange}
                onKeyDown={handleKeyDown}
                placeholder="输入消息..."
                rows={1}
                className="flex-1 resize-none min-h-[42px] max-h-[160px]"
              />
              {status === "submitted" || status === "streaming" ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={stop}
                >
                  停止
                </Button>
              ) : (
                <Button
                  type="submit"
                  variant="accent"
                  size="sm"
                  disabled={!canSubmit || hasUploadingFiles}
                >
                  发送
                </Button>
              )}
            </form>
          </div>
        </div>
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
    </TooltipProvider>
  );
}

// ─── Message Bubble ─────────────────────────────────────────────────

function MessageBubble({ message, onOpenArtifact, autoOpenedRef, hydratedRef }: { message: Message; onOpenArtifact?: (data: import("@/components/chat/ArtifactPanel").ArtifactPanelData) => void; autoOpenedRef?: React.RefObject<Set<string>>; hydratedRef?: React.RefObject<boolean> }) {
  const isUser = message.role === "user";

  return (
    <div
      className={`mb-6 flex flex-col ${isUser ? "items-end" : "items-start"}`}
    >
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
              <MarkdownRenderer content={message.content} enableArtifactPanel={!!onOpenArtifact} onOpenArtifact={onOpenArtifact} />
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
}

// ─── Tool Invocation Card ───────────────────────────────────────────

function ToolInvocationCard({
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
                  {onOpenArtifact && (
                    <button
                      className="text-xs text-blue-600 hover:text-blue-800 underline"
                      onClick={() => onOpenArtifact({
                        id: `skill-${inv.toolCallId}`,
                        type: parsedResult.output_format === "html" ? "html" : "markdown",
                        code: parsedResult.output,
                        language: parsedResult.output_format,
                        title: parsedResult.skill_name || "技能输出",
                      })}
                    >
                      在面板中打开
                    </button>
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
}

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
    <button
      onClick={handleCopy}
      className="text-xs text-zinc-400 hover:text-zinc-600 px-1.5 py-0.5 rounded transition-colors"
      title="复制"
    >
      {copied ? "已复制" : "复制"}
    </button>
  );
}

// ─── Icons (inline SVG to avoid dependency) ─────────────────────────

function PaperclipIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
    </svg>
  );
}

function BrainIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M12 2a7 7 0 0 0-7 7c0 3 2 5.5 4 7l3 3 3-3c2-1.5 4-4 4-7a7 7 0 0 0-7-7z" />
      <circle cx="12" cy="9" r="1" />
    </svg>
  );
}

function SkillIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
    </svg>
  );
}

function RefreshIcon({ className }: { className?: string }) {
  return (
    <svg
      className={className}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <polyline points="23 4 23 10 17 10" />
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
    </svg>
  );
}
