"use client";

import { useCallback, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
} from "@/components/ui/dialog";
import { getAuthToken, getUserId } from "@/lib/api";
import { Play, Square, Loader2 } from "lucide-react";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { ArtifactPanel } from "@/components/chat/ArtifactPanel";
import { useArtifactPanel } from "@/components/chat/useArtifactPanel";
import type { ModelConfig } from "./types";

// ─── Types ───────────────────────────────────────────────────────────

type TestRunnerProps = {
  promptTemplate: string;
  inputs: Record<string, string>;
  modelConfig: ModelConfig;
};

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

// ─── Component ───────────────────────────────────────────────────────

export default function TestRunner({
  promptTemplate,
  inputs,
  modelConfig,
}: TestRunnerProps) {
  const [output, setOutput] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingTextRef = useRef("");
  const rafRef = useRef<number | null>(null);
  const { artifactData, isLargeScreen, isOpen: artifactOpen, openArtifact, closeArtifact } = useArtifactPanel();

  // Batched text append: accumulate deltas and flush on RAF
  const appendText = useCallback((text: string) => {
    pendingTextRef.current += text;
    if (rafRef.current === null) {
      rafRef.current = requestAnimationFrame(() => {
        const batch = pendingTextRef.current;
        pendingTextRef.current = "";
        rafRef.current = null;
        setOutput((prev) => prev + batch);
      });
    }
  }, []);

  const flushPending = useCallback(() => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    if (pendingTextRef.current) {
      const batch = pendingTextRef.current;
      pendingTextRef.current = "";
      setOutput((prev) => prev + batch);
    }
  }, []);

  const run = useCallback(async () => {
    // Reset state
    setOutput("");
    setError(null);
    setRunning(true);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const headers: Record<string, string> = {
        "Content-Type": "application/json",
      };
      const token = getAuthToken();
      if (token) headers["Authorization"] = `Bearer ${token}`;
      const uid = getUserId();
      if (uid) headers["X-User-Id"] = uid;

      const response = await fetch(`${API_BASE}/skill-editor/test-prompt`, {
        method: "POST",
        headers,
        body: JSON.stringify({
          prompt_template: promptTemplate,
          inputs,
          model_config: modelConfig,
        }),
        signal: controller.signal,
      });

      if (!response.ok) {
        const text = await response.text();
        let msg = `请求失败 (${response.status})`;
        try {
          const parsed = JSON.parse(text);
          msg = parsed.error?.message || parsed.detail || msg;
        } catch {
          if (text) msg = text;
        }
        setError(msg);
        setRunning(false);
        return;
      }

      // Parse AI SDK Data Stream format
      const reader = response.body?.getReader();
      if (!reader) {
        setError("无法读取响应流");
        setRunning(false);
        return;
      }

      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          const trimmed = line.trim();
          if (!trimmed) continue;
          // AI SDK Data Stream: `0:` = text delta, `d:` = finish message
          if (trimmed.startsWith("0:")) {
            try {
              const text = JSON.parse(trimmed.slice(2));
              if (typeof text === "string") {
                appendText(text);
              }
            } catch {
              appendText(trimmed.slice(2));
            }
          } else if (trimmed.startsWith("d:")) {
            try {
              const finish = JSON.parse(trimmed.slice(2));
              if (finish.finishReason === "error") {
                setError("模型生成出错，请检查 Prompt 或模型配置后重试");
              }
            } catch {
              // ignore malformed finish line
            }
          }
        }
      }

      // Process remaining buffer
      if (buffer.trim()) {
        const trimmed = buffer.trim();
        if (trimmed.startsWith("0:")) {
          try {
            const text = JSON.parse(trimmed.slice(2));
            if (typeof text === "string") {
              appendText(text);
            }
          } catch {
            appendText(trimmed.slice(2));
          }
        } else if (trimmed.startsWith("d:")) {
          try {
            const finish = JSON.parse(trimmed.slice(2));
            if (finish.finishReason === "error") {
              setError("模型生成出错，请检查 Prompt 或模型配置后重试");
            }
          } catch {
            // ignore
          }
        }
      }

      // Flush any remaining batched text
      flushPending();
    } catch (err) {
      flushPending();
      if ((err as Error).name === "AbortError") {
        setOutput((prev) => prev + "\n\n[已停止]");
      } else {
        setError((err as Error).message || "运行失败");
      }
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  }, [promptTemplate, inputs, modelConfig, appendText, flushPending]);

  const stop = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  return (
    <div className="space-y-3">
      <div className="flex items-center gap-2">
        {running ? (
          <Button
            variant="destructive"
            size="sm"
            onClick={stop}
          >
            <Square className="h-3.5 w-3.5 mr-1.5" />
            停止
          </Button>
        ) : (
          <Button
            size="sm"
            onClick={run}
            disabled={!promptTemplate.trim()}
          >
            <Play className="h-3.5 w-3.5 mr-1.5" />
            测试运行
          </Button>
        )}
        {running && (
          <Loader2 className="h-4 w-4 animate-spin text-zinc-400" />
        )}
      </div>

      {/* Output area */}
      <div className="flex gap-3">
        <div className={`rounded-lg border border-zinc-200 bg-zinc-50 min-h-[200px] max-h-[400px] overflow-auto ${artifactOpen && isLargeScreen ? "w-[55%]" : "w-full"} transition-all duration-200`}>
          {error ? (
            <div className="p-4 text-sm text-red-600">{error}</div>
          ) : output ? (
            running ? (
              // Lightweight rendering during streaming
              <pre className="p-4 text-sm whitespace-pre-wrap break-words font-mono leading-relaxed text-zinc-800">
                {output}
              </pre>
            ) : (
              // Full markdown + code highlight after completion
              <div className="p-4">
                <MarkdownRenderer
                  content={output}
                  enableArtifactPanel
                  onOpenArtifact={openArtifact}
                />
              </div>
            )
          ) : (
            <div className="p-4 text-sm text-zinc-400 flex items-center justify-center h-[200px]">
              {running ? "正在生成..." : "点击「测试运行」查看 AI 输出"}
            </div>
          )}
        </div>

        {/* Artifact side panel (lg+) */}
        {artifactOpen && isLargeScreen && artifactData && (
          <div className="w-[45%] rounded-lg border border-zinc-200 overflow-hidden">
            <ArtifactPanel data={artifactData} onClose={closeArtifact} />
          </div>
        )}
      </div>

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
