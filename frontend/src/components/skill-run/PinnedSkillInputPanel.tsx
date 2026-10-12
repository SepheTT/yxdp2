"use client";

import { isChatSubmitKey } from "@/lib/chat-submit-key";

import { useCallback, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Send, Square, RotateCcw, Loader2 } from "lucide-react";

type PinnedSkillInputPanelProps = {
  onSend: (message: string) => void;
  onStop: () => void;
  onNewChat: () => void;
  running: boolean;
  disabled?: boolean;
  sendBlockedReason?: string | null;
};

export default function PinnedSkillInputPanel({
  onSend,
  onStop,
  onNewChat,
  running,
  disabled = false,
  sendBlockedReason = null,
}: PinnedSkillInputPanelProps) {
  const [value, setValue] = useState("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const sendBlocked = !!sendBlockedReason;

  const handleSend = useCallback(() => {
    const trimmed = value.trim();
    if (!trimmed || running || disabled || sendBlocked) return;
    onSend(trimmed);
    setValue("");
    // Focus back to textarea
    setTimeout(() => textareaRef.current?.focus(), 50);
  }, [value, running, disabled, sendBlocked, onSend]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if (isChatSubmitKey(e)) {
        e.preventDefault();
        handleSend();
      }
    },
    [handleSend],
  );

  return (
    <div className="space-y-3">
      <Textarea
        ref={textareaRef}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder="输入消息，Enter 发送，Shift + Enter 换行..."
        className="min-h-[140px] max-h-[280px] resize-none text-caption-light"
        disabled={running || disabled}
      />
      <div className="flex items-center gap-2">
        {running ? (
          <Button size="sm" variant="destructive" onClick={onStop} className="gap-1">
            <Square className="h-3 w-3" />
            停止
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={handleSend}
            disabled={!value.trim() || disabled || sendBlocked}
            className="gap-1"
          >
            {disabled ? <Loader2 className="h-3 w-3 animate-spin" /> : <Send className="h-3 w-3" />}
            发送
          </Button>
        )}
        <Button
          size="sm"
          variant="outline"
          onClick={onNewChat}
          disabled={running}
          className="gap-1"
        >
          <RotateCcw className="h-3 w-3" />
          新建对话
        </Button>
      </div>
      {sendBlockedReason ? (
        <p className="text-badge text-muted-foreground">{sendBlockedReason}</p>
      ) : null}
    </div>
  );
}
