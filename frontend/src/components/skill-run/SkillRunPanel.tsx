"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Play, Square, Loader2 } from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { useStreamOutput } from "@/hooks/use-stream-output";
import { startSkillRunStream } from "@/lib/api";

type SkillRunPanelProps = {
  skillId: string;
  inputs: Record<string, string>;
  /** Disable the run button externally (e.g. required fields missing) */
  disabled?: boolean;
};

export default function SkillRunPanel({
  skillId,
  inputs,
  disabled = false,
}: SkillRunPanelProps) {
  const { output, running, error: streamError, startStream, stopStream, reset } = useStreamOutput();
  const [fetchError, setFetchError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  const [showRendered, setShowRendered] = useState(true);
  const prevRunningRef = useRef(running);
  const pendingControllerRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!prevRunningRef.current && running) {
      setShowRendered(true);
    }
    prevRunningRef.current = running;
  }, [running]);

  const run = useCallback(async () => {
    if (disabled || running || starting) {
      return;
    }
    reset();
    setFetchError(null);
    setStarting(true);

    const controller = new AbortController();
    pendingControllerRef.current = controller;

    try {
      const response = await startSkillRunStream(skillId, inputs, controller.signal);

      if (!response.ok) {
        let msg = `请求失败 (${response.status})`;
        try {
          const body = await response.json();
          if (body?.detail) {
            msg = typeof body.detail === "string"
              ? body.detail
              : body.detail.message || JSON.stringify(body.detail);
          }
        } catch {
          // ignore parse errors
        }
        setFetchError(msg);
        return;
      }

      await startStream(response, controller);
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        setFetchError((err as Error).message || "运行失败");
      }
    } finally {
      pendingControllerRef.current = null;
      setStarting(false);
    }
  }, [disabled, inputs, reset, running, skillId, startStream, starting]);

  const handleStop = useCallback(() => {
    pendingControllerRef.current?.abort();
    stopStream();
  }, [stopStream]);

  const displayError = streamError || fetchError;
  const hasOutput = !!output;
  const busy = running || starting;
  const isRichMarkdown = hasOutput && !running && (
    (/\|.+\|/.test(output) && /\|[-:]+\|/.test(output)) ||
    /^#{1,3}\s+/m.test(output) ||
    /```\w*\n[\s\S]*?```/.test(output)
  );

  return (
    <div className="space-y-3 h-full flex flex-col">
      {/* Controls */}
      <div className="flex items-center gap-2">
        {busy ? (
          <Button variant="destructive" size="sm" onClick={handleStop}>
            <Square className="h-3.5 w-3.5 mr-1.5" />
            停止
          </Button>
        ) : (
          <Button size="sm" onClick={run} disabled={disabled || starting}>
            {starting ? (
              <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
            ) : (
              <Play className="h-3.5 w-3.5 mr-1.5" />
            )}
            {starting ? "启动中" : "运行"}
          </Button>
        )}
        {busy && (
          <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
        )}
      </div>

      {/* Output area */}
      <div className="rounded-[12px] border border-border-faint overflow-hidden flex-1 min-h-0">
        {/* Tab bar for preview/source toggle */}
        {!running && hasOutput && !displayError && isRichMarkdown && (
          <div className="flex items-center gap-1 px-3 py-1.5 bg-secondary border-b border-border-faint" role="tablist">
            <button
              role="tab"
              aria-selected={showRendered}
              className={`text-badge px-3 py-1 rounded-md font-medium transition-colors ${
                showRendered
                  ? "bg-card text-foreground shadow-sm border border-border-faint"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              onClick={() => setShowRendered(true)}
            >
              预览
            </button>
            <button
              role="tab"
              aria-selected={!showRendered}
              className={`text-badge px-3 py-1 rounded-md font-medium transition-colors ${
                !showRendered
                  ? "bg-card text-foreground shadow-sm border border-border-faint"
                  : "text-muted-foreground hover:text-foreground"
              }`}
              onClick={() => setShowRendered(false)}
            >
              源码
            </button>
          </div>
        )}

        <div className="min-h-[200px] max-h-[600px] overflow-auto bg-card">
          {displayError ? (
            <div className="p-4 text-caption-light text-danger-fg" role="alert">
              {displayError}
            </div>
          ) : hasOutput ? (
            running ? (
              <pre className="p-4 text-caption-light whitespace-pre-wrap break-words font-mono leading-relaxed text-foreground">
                {output}
              </pre>
            ) : showRendered && isRichMarkdown ? (
              <div className="p-4">
                <MarkdownRenderer content={output} />
              </div>
            ) : (
              <pre className="p-4 text-caption-light whitespace-pre-wrap break-words font-mono leading-relaxed text-foreground">
                {output}
              </pre>
            )
          ) : (
            <div className="p-4 text-caption-light text-muted-foreground flex items-center justify-center h-[200px]">
              {busy ? "正在执行..." : "点击「运行」执行该技能"}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
