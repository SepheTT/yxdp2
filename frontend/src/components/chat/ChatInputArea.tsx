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
import type { ChatModel, SkillItem } from "@/lib/api";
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
  onStop: () => void;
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
}: ChatInputAreaProps) {
  // UI-only state — changes here only re-render this component
  const [modelOpen, setModelOpen] = useState(false);
  const [skillsOpen, setSkillsOpen] = useState(false);
  const [skillSearch, setSkillSearch] = useState("");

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
      const prompt = `请使用「${skill.skill_name}」技能（${skill.skill_category}）进行审查分析。`;
      onSkillSelect(prompt);
    },
    [onSkillSelect]
  );

  return (
    <div className="border-t border-border bg-card px-6 pt-2 pb-4">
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
                className="h-7 px-2 text-xs text-muted-foreground"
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
            accept=".pdf,.txt,.md,.csv,.json,.xml,.html"
          />

          {/* Reference library files */}
          <Tooltip>
            <TooltipTrigger asChild>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="h-7 px-2 text-xs text-muted-foreground"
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

          <Separator orientation="vertical" className="h-4 mx-1" />

          {/* Model selector */}
          {models.length > 0 && (
            <Popover open={modelOpen} onOpenChange={setModelOpen}>
              <PopoverTrigger asChild>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  className="h-7 px-2 text-xs text-muted-foreground"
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
                        ? "bg-muted font-medium"
                        : "hover:bg-muted"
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
          {skills.length > 0 && (
            <>
              <Separator orientation="vertical" className="h-4 mx-1" />
              <Popover open={skillsOpen} onOpenChange={setSkillsOpen}>
                <PopoverTrigger asChild>
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    className="h-7 px-2 text-xs text-muted-foreground"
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
                    aria-label="搜索技能"
                    className="w-full px-2.5 py-1.5 text-xs border border-border rounded-md mb-2 outline-none focus:border-ring"
                  />
                  <div className="max-h-60 overflow-auto space-y-0.5">
                    {filteredSkills.length === 0 && (
                      <div className="text-xs text-muted-foreground text-center py-3">
                        无匹配技能
                      </div>
                    )}
                    {filteredSkills.map((s) => (
                      <button
                        key={s.skill_id}
                        className="w-full text-left px-2.5 py-2 text-sm rounded-md hover:bg-muted transition-colors"
                        onClick={() => handleSkillClick(s)}
                      >
                        <div className="flex items-center gap-1.5">
                          <span className="font-medium text-foreground text-xs">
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
                        <div className="text-[11px] text-muted-foreground mt-0.5">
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
                className="h-7 px-2 text-xs text-muted-foreground"
                onClick={onClearContext}
                disabled={status === "submitted" || status === "streaming" || messagesLength === 0}
              >
                <RefreshIcon className="h-3.5 w-3.5 mr-1" />
                清空上下文
              </Button>
            </TooltipTrigger>
            <TooltipContent>清除所有消息历史</TooltipContent>
          </Tooltip>
        </div>

        {/* Attached files (new uploads) */}
        {attachedFiles.length > 0 && (
          <div className="flex flex-wrap gap-1.5 mb-2">
            {attachedFiles.map((af, i) => {
              const isParsing = !af.uploading && af.fileId && !af.parseReady && !af.error;
              const displayName = af.file.name.length > 20
                ? af.file.name.slice(0, 17) + "..."
                : af.file.name;
              return (
                <Badge
                  key={i}
                  variant={af.error ? "destructive" : "secondary"}
                  className="gap-1 text-xs pr-1"
                >
                  {af.uploading && (
                    <span className="animate-spin mr-1">⏳</span>
                  )}
                  {isParsing && (
                    <span className="text-[10px] mr-0.5 text-info-fg">{af.parseProgress ?? 0}%</span>
                  )}
                  {af.parseReady && (
                    <span className="text-[10px] mr-0.5 text-success-fg">&#10003;</span>
                  )}
                  {!af.uploading && !isParsing && !af.parseReady && !af.error && (
                    <span className="text-[10px] mr-0.5">📎</span>
                  )}
                  {displayName}
                  <Button
                    variant="ghost"
                    size="sm"
                    className="ml-1 h-4 w-4 p-0 rounded-full hover:bg-muted text-xs"
                    onClick={() => onRemoveFile(i)}
                  >
                    ×
                  </Button>
                </Badge>
              );
            })}
          </div>
        )}

        {/* Referenced library files */}
        <ReferencedFileChips
          files={referencedFiles}
          onRemove={onRemoveReference}
        />

        {/* Input + send */}
        <form onSubmit={onSubmit} className="flex gap-2 items-end">
          <Textarea
            value={input}
            onChange={onInputChange}
            onKeyDown={onKeyDown}
            placeholder="输入消息..."
            rows={1}
            className="flex-1 resize-none min-h-[42px] max-h-[160px]"
          />
          {status === "submitted" || status === "streaming" ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onStop}
            >
              停止
            </Button>
          ) : (
            <Button
              type="submit"
              variant="default"
              size="sm"
              disabled={!canSubmit || hasUploadingFiles}
            >
              发送
            </Button>
          )}
        </form>
      </div>
    </div>
  );
});

export { ChatInputArea };
