"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Sparkles, RefreshCw, Expand, Languages, SpellCheck, X, Check, Undo2, Loader2 } from "lucide-react";
import { streamAIEdit } from "@/lib/api";

const AI_ACTIONS = [
  { key: "rewrite", label: "改写", icon: RefreshCw, instruction: "改写这段文字，保持原意但换一种表达方式" },
  { key: "expand", label: "扩写", icon: Expand, instruction: "扩写这段文字，补充更多细节和论述" },
  { key: "translate", label: "翻译", icon: Languages, instruction: "将这段文字翻译成英文" },
  { key: "fix", label: "修正", icon: SpellCheck, instruction: "修正这段文字中的语法和表述错误" },
] as const;

interface PlateAIToolbarProps {
  selectedText: string;
  contextBefore?: string;
  contextAfter?: string;
  position: { top: number; left: number } | null;
  onReplace: (newText: string) => void;
  onCancel: () => void;
}

export function PlateAIToolbar({
  selectedText,
  contextBefore,
  contextAfter,
  position,
  onReplace,
  onCancel,
}: PlateAIToolbarProps) {
  const [streaming, setStreaming] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  // Reset when selection changes
  useEffect(() => {
    setResult(null);
    setStreaming(false);
  }, [selectedText]);

  const handleAction = useCallback(async (instruction: string) => {
    setStreaming(true);
    setResult("");
    abortRef.current = new AbortController();

    try {
      const resp = await streamAIEdit(
        {
          selected_text: selectedText,
          instruction,
          context_before: contextBefore || "",
          context_after: contextAfter || "",
        },
        abortRef.current.signal,
      );

      if (!resp.ok) {
        const text = await resp.text();
        setResult(`[错误: ${resp.status} ${text}]`);
        setStreaming(false);
        return;
      }

      const reader = resp.body?.getReader();
      if (!reader) {
        setResult("[错误: 无响应流]");
        setStreaming(false);
        return;
      }

      const decoder = new TextDecoder();
      let accumulated = "";
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        accumulated += decoder.decode(value, { stream: true });
        setResult(accumulated);
      }
      setStreaming(false);
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") {
        setStreaming(false);
        return;
      }
      setResult(`[错误: ${String(err)}]`);
      setStreaming(false);
    }
  }, [selectedText, contextBefore, contextAfter]);

  const handleAbort = useCallback(() => {
    abortRef.current?.abort();
    setStreaming(false);
  }, []);

  const handleAccept = useCallback(() => {
    if (result) onReplace(result);
  }, [result, onReplace]);

  const handleReject = useCallback(() => {
    setResult(null);
    setStreaming(false);
  }, []);

  if (!position || !selectedText) return null;

  return (
    <div
      className="fixed z-50 bg-popover border border-border rounded-lg shadow-lg p-1.5"
      style={{ top: position.top, left: position.left, minWidth: 200, maxWidth: 400 }}
    >
      {result === null && !streaming ? (
        // Action buttons
        <div className="flex items-center gap-0.5">
          <div className="flex items-center gap-1 px-1.5 text-xs text-muted-foreground">
            <Sparkles className="h-3 w-3" />
            AI
          </div>
          {AI_ACTIONS.map((action) => (
            <Button
              key={action.key}
              variant="ghost"
              size="sm"
              className="h-7 px-2 text-xs"
              onClick={() => handleAction(action.instruction)}
            >
              <action.icon className="h-3 w-3 mr-1" />
              {action.label}
            </Button>
          ))}
          <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={onCancel}>
            <X className="h-3 w-3" />
          </Button>
        </div>
      ) : (
        // Result / streaming view
        <div className="space-y-2">
          <div className="text-xs text-muted-foreground px-1">
            {streaming ? (
              <span className="flex items-center gap-1"><Loader2 className="h-3 w-3 animate-spin" /> AI 生成中...</span>
            ) : (
              "AI 建议替换为："
            )}
          </div>
          <div className="px-1 py-1.5 text-sm bg-secondary rounded-sm max-h-40 overflow-auto whitespace-pre-wrap">
            {result || "..."}
          </div>
          <div className="flex items-center gap-1 justify-end">
            {streaming ? (
              <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={handleAbort}>
                <X className="h-3 w-3 mr-1" /> 停止
              </Button>
            ) : (
              <>
                <Button variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={handleReject}>
                  <Undo2 className="h-3 w-3 mr-1" /> 放弃
                </Button>
                <Button variant="default" size="sm" className="h-7 px-2 text-xs" onClick={handleAccept}>
                  <Check className="h-3 w-3 mr-1" /> 采纳
                </Button>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
