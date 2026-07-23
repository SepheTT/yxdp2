"use client";

import React, { useState, useCallback, useMemo } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { Separator } from "@/components/ui/separator";
import { Files } from "lucide-react";
import type { ChatModel, SkillItem } from "@/lib/api";
import { filterActivePublishedSkills } from "@/lib/skills";
import {
  ReferencedFileChips,
  type ReferencedFile,
} from "./ReferencedFileChips";

// ─── Icons (inline SVG) ──────────────────────────────────────────────

function PaperclipIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
      <path d="M21.44 11.05l-9.19 9.19a6 6 0 0 1-8.49-8.49l9.19-9.19a4 4 0 0 1 5.66 5.66l-9.2 9.19a2 2 0 0 1-2.83-2.83l8.49-8.48" />
    </svg>
  );
}

function BrainIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 2a7 7 0 0 0-7 7c0 3 2 5.5 4 7l3 3 3-3c2-1.5 4-4 4-7a7 7 0 0 0-7-7z" />
      <circle cx="12" cy="9" r="1" />
    </svg>
  );
}

function SkillIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
      <path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94l-3.76 3.76z" />
    </svg>
  );
}

function BookOpenIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
      <path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z" />
      <path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z" />
    </svg>
  );
}

function RefreshIcon({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round">
      <polyline points="23 4 23 10 17 10" />
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
    </svg>
  );
}

// ─── Types ──────────────────────────────────────────────────────────

export type AttachedFile = {
  file: File;
  batchId: string;
  fileId?: string;
  uploading: boolean;
  error?: string;
  /** Parse progress: 0-100. Only tracked after upload completes. */
  parseProgress?: number;
  /** Whether KB parsing is complete and high-quality text is ready. */
  parseReady?: boolean;
};

type ChatInputAreaProps = {
  input: string;
  onInputChange: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onSubmit: (e: React.FormEvent) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  onStop: (event: React.MouseEvent<HTMLButtonElement>) => void;
  status: string;
  models: ChatModel[];
  currentModel: string;
  onModelChange: (modelId: string) => Promise<void>;
  skills: SkillItem[];
  onSkillSelect: (prompt: string) => void;
  attachedFiles: AttachedFile[];
  onFileSelect: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onRemoveFile: (index: number) => void;
  fileInputRef: React.RefObject<HTMLInputElement>;
  referencedFiles: ReferencedFile[];
  onOpenReferencePicker: () => void;
  onRemoveReference: (fileId: string) => void;
  onClearContext: () => void;
  messagesLength: number;
  canSubmit: boolean;
  hasUploadingFiles: boolean;
  documentMode?: boolean;
  documentModeLabel?: string;
  documentInputPlaceholder?: string;
  allowDocumentPicker?: boolean;
  onOpenDocumentPicker?: () => void;
};

// ─── ChatInputArea ──────────────────────────────────────────────────

const ChatInputArea = React.memo(function ChatInputArea({
  input,
  onInputChange,
  onSubmit,
  onKeyDown,
  onStop,
  status,
  models,
  currentModel,
  onModelChange,
  skills,
  onSkillSelect,
  attachedFiles,
  onFileSelect,
  onRemoveFile,
  fileInputRef,
  referencedFiles,
  onOpenReferencePicker,
  onRemoveReference,
  onClearContext,
  messagesLength,
  canSubmit,
  hasUploadingFiles,
  documentMode = false,
  documentModeLabel = "仅查询当前已绑定文档",
  documentInputPlaceholder = "询问这份文档中的内容...",
  allowDocumentPicker = false,
  onOpenDocumentPicker,
}: ChatInputAreaProps) {
  // UI-only state — changes here only re-render this component
  const [modelOpen, setModelOpen] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [skillSearch, setSkillSearch] = useState("");
  const activeSkills = useMemo(() => filterActivePublishedSkills(skills), [skills]);

  const filteredSkills = useMemo(() => {
    if (!skillSearch.trim()) return activeSkills;
    const q = skillSearch.toLowerCase();
    return activeSkills.filter(
      (s) =>
        s.skill_name.toLowerCase().includes(q) ||
        s.skill_code.toLowerCase().includes(q) ||
        s.skill_category.toLowerCase().includes(q)
    );
  }, [activeSkills, skillSearch]);

  const handleModelSelect = useCallback(
    async (modelId: string) => {
      setModelOpen(false);
      await onModelChange(modelId);
    },
    [onModelChange]
  );

  const handleSkillClick = useCallback(
    (skill: SkillItem) => {
      setSkillsOpen(false);
      setSkillSearch("");
      const prompt = `使用【${skill.skill_name}】能力，请输入指令：`;
      onSkillSelect(prompt);
    },
    [onSkillSelect]
  );

  return (
    <div className="border-t border-border-faint bg-surface px-4 py-4 md:px-6">
      <div className="mx-auto max-w-3xl">
        <div className="rounded-md border border-border bg-surface p-3 shadow-sm md:p-4">
          <div className="flex flex-wrap items-center gap-2">
          {!documentMode ? <>
          {/* File attach button */}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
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
            onChange={onFileSelect}
            accept=".pdf,.doc,.docx,.rtf,.txt,.md,.csv,.tsv,.xlsx,.xls,.json,.jsonl,.xml,.html,.htm,.png,.jpg,.jpeg,.bmp,.tif,.tiff"
          />

          {/* Reference library files */}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
                onClick={onOpenReferencePicker}
                disabled={status === "submitted" || status === "streaming"}
              >
                <BookOpenIcon className="h-3.5 w-3.5 mr-1" />
                引用资料
                {referencedFiles.length > 0 && (
                  <span className="ml-1 bg-success-bg text-success-fg rounded-full px-1.5 text-[10px] font-medium">
                    {referencedFiles.length}
                  </span>
                )}
              </Button>
            </TooltipTrigger>
            <TooltipContent>从资料库引用已有文件</TooltipContent>
          </Tooltip>

          {allowDocumentPicker && onOpenDocumentPicker ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
                  onClick={onOpenDocumentPicker}
                  disabled={status === "submitted" || status === "streaming"}
                  data-testid="document-set-picker-trigger"
                >
                  <Files className="mr-1 size-3.5" />
                  资料
                </Button>
              </TooltipTrigger>
              <TooltipContent>选择 1–5 份已审核文档开始独立问答</TooltipContent>
            </Tooltip>
          ) : null}

          <Separator orientation="vertical" className="mx-0.5 hidden h-5 md:block" />

          {/* Model selector */}
          {models.length > 0 && (
            <Popover open={modelOpen} onOpenChange={setModelOpen}>
              <PopoverTrigger asChild>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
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
                        ? "bg-surface-subtle font-medium"
                        : "hover:bg-surface-subtle"
                    }`}
                    onClick={() => handleModelSelect(m.id)}
                  >
                    {m.name}
                    {m.default && (
                      <span className="ml-2 text-xs text-muted-foreground">
                        默认
                      </span>
                    )}
                  </button>
                ))}
              </PopoverContent>
            </Popover>
          )}

          {/* Skills browser */}
          {activeSkills.length > 0 && (
            <>
              <Separator orientation="vertical" className="mx-0.5 hidden h-5 md:block" />
              <Popover open={skillsOpen} onOpenChange={setSkillsOpen}>
                <PopoverTrigger asChild>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
                  >
                    <SkillIcon className="h-3.5 w-3.5 mr-1" />
                    能力
                  </Button>
                </PopoverTrigger>
                <PopoverContent className="w-64 p-2 overflow-x-hidden" align="start">
                  <input
                    type="text"
                    placeholder="搜索能力..."
                    value={skillSearch}
                    onChange={(e) => setSkillSearch(e.target.value)}
                    aria-label="搜索能力"
                    className="w-full px-2.5 py-1.5 text-xs border border-border rounded-md mb-2 outline-none focus:border-ring"
                  />
                  <div className="max-h-60 overflow-y-auto overflow-x-hidden space-y-0.5">
                    {filteredSkills.length === 0 && (
                      <div className="text-xs text-muted-foreground text-center py-3">
                        无匹配能力
                      </div>
                    )}
                    {filteredSkills.map((s) => (
                      <Tooltip key={s.skill_id} delayDuration={300}>
                        <TooltipTrigger asChild>
                          <button
                            className="w-full overflow-hidden rounded-sm px-2.5 py-2 text-left text-sm transition-colors hover:bg-surface-subtle"
                            onClick={() => handleSkillClick(s)}
                          >
                            <div className="flex items-center gap-1.5">
                              <span className="font-medium text-foreground text-xs truncate">
                                {s.skill_name}
                              </span>
                              <Badge
                                variant="outline"
                                className="text-[10px] h-4 px-1 shrink-0"
                              >
                                {s.execution_profile === "general_flexible"
                                  ? "通用"
                                  : "分析"}
                              </Badge>
                            </div>
                            <div className="text-[11px] text-muted-foreground mt-0.5 truncate">
                              {s.skill_category} · {s.skill_code}
                            </div>
                          </button>
                        </TooltipTrigger>
                        <TooltipContent
                          side="right"
                          align="start"
                          className="max-w-xs bg-popover text-popover-foreground border border-border shadow-lg px-4 py-3 text-xs leading-relaxed space-y-2"
                        >
                          <div>
                            <span className="font-semibold text-foreground">功能：</span>
                            <span className="text-muted-foreground">
                              {s.clinical_intent
                                ? s.clinical_intent.length > 150
                                  ? s.clinical_intent.slice(0, 150) + "..."
                                  : s.clinical_intent
                                : "暂无描述"}
                            </span>
                          </div>
                          <div>
                            <span className="font-semibold text-foreground">指令要求：</span>
                            <span className="text-muted-foreground">
                              {s.execution_profile === "general_flexible"
                                ? "输入文本指令即可执行，支持多轮对话"
                                : "需要选择分析类型并配置参数"}
                            </span>
                          </div>
                          <div>
                            <span className="font-semibold text-foreground">上传文件：</span>
                            <span className="text-muted-foreground">
                              {s.execution_profile === "medical_strict"
                                ? "需要上传文档"
                                : "可选，支持附加文件辅助分析"}
                            </span>
                          </div>
                        </TooltipContent>
                      </Tooltip>
                    ))}
                  </div>
                </PopoverContent>
              </Popover>
            </>
          )}
          </> : <span className="text-xs font-medium text-muted-foreground">{documentModeLabel}</span>}

          {!documentMode ? <><Separator orientation="vertical" className="mx-0.5 hidden h-5 md:block" />
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="h-8 rounded-full border-border px-3 text-xs text-muted-foreground"
                onClick={onClearContext}
                disabled={status === "submitted" || status === "streaming" || messagesLength === 0}
              >
                <RefreshIcon className="h-3.5 w-3.5 mr-1" />
                清空上下文
              </Button>
            </TooltipTrigger>
            <TooltipContent>清除所有消息历史</TooltipContent>
          </Tooltip></> : null}
        </div>

        {/* Attached files (new uploads) */}
        {attachedFiles.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {attachedFiles.map((af, i) => {
              const isParsing = !af.uploading && af.fileId && !af.parseReady && !af.error;
              const displayName = af.file.name.length > 20
                ? af.file.name.slice(0, 17) + "..."
                : af.file.name;
              const statusText = af.error
                ? af.error
                : af.uploading
                  ? "上传中"
                  : isParsing
                    ? "解析中"
                    : af.parseReady
                      ? "已可用"
                      : "等待发送";
              return (
                <div
                  key={i}
                  title={`${af.file.name} · ${statusText}`}
                  className={`flex min-w-[180px] max-w-full items-center gap-2 rounded-md border px-3 py-2 text-xs ${
                    af.error
                      ? "border-danger-border bg-danger-bg text-danger-fg"
                      : "border-border bg-surface-subtle text-foreground"
                  }`}
                >
                  <div className="flex size-7 shrink-0 items-center justify-center rounded-sm bg-surface text-muted-foreground">
                    {af.uploading ? (
                      <span className="animate-spin text-[11px]">⏳</span>
                    ) : isParsing ? (
                      <span className="text-[10px] text-info-fg">{af.parseProgress ?? 0}%</span>
                    ) : af.parseReady ? (
                      <span className="text-[10px] text-success-fg">&#10003;</span>
                    ) : (
                      <span className="text-[10px]">📎</span>
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{displayName}</div>
                    <div className="truncate text-[11px] text-muted-foreground">
                      {statusText}
                    </div>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    className="size-7 rounded-sm p-0 text-muted-foreground hover:bg-surface"
                    onClick={() => onRemoveFile(i)}
                  >
                    ×
                  </Button>
                </div>
              );
            })}
          </div>
        )}

        {/* Referenced library files */}
        <div className="mt-3">
          <ReferencedFileChips
            files={referencedFiles}
            onRemove={onRemoveReference}
          />
        </div>

        {/* Input + send */}
          <form onSubmit={onSubmit} className="mt-3 rounded-md border border-border bg-surface-subtle p-3">
            <Textarea
              value={input}
              onChange={onInputChange}
              onKeyDown={onKeyDown}
              placeholder={documentMode ? documentInputPlaceholder : "输入消息，或先引用资料/插入能力提示..."}
              rows={1}
              className="min-h-[88px] max-h-[220px] resize-none border-0 bg-transparent px-0 py-0 text-sm shadow-none focus-visible:ring-0"
            />

            <div className="mt-3 flex flex-col gap-3 border-t border-border-faint pt-3 sm:flex-row sm:items-center sm:justify-end">
              {status === "submitted" || status === "streaming" ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="h-9 px-4"
                  onClick={onStop}
                >
                  停止
                </Button>
              ) : (
                <Button
                  type="submit"
                  variant="default"
                  size="sm"
                  className="h-9 px-4"
                  disabled={!canSubmit || hasUploadingFiles}
                >
                  发送
                </Button>
              )}
            </div>
          </form>
        </div>
      </div>
    </div>
  );
});

export { ChatInputArea };
