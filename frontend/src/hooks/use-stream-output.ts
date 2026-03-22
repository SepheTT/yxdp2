"use client";

import { useCallback, useRef, useState } from "react";

/**
 * Generic hook for consuming AI SDK Data Stream (SSE) format.
 *
 * Handles: text delta parsing (0:), finish signal (d:),
 * AbortController for stopping, and RAF-batched text append.
 */
export function useStreamOutput() {
  const [output, setOutput] = useState("");
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const pendingTextRef = useRef("");
  const rafRef = useRef<number | null>(null);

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

  const startStream = useCallback(
    async (response: Response, controller?: AbortController) => {
      setOutput("");
      setError(null);
      setRunning(true);

      const activeController = controller ?? new AbortController();
      abortRef.current = activeController;
      let aborted = false;
      let readerCancelled = false;
      let cancelReader: (() => void) | null = null;

      try {
        const reader = response.body?.getReader();
        if (!reader) {
          setError("无法读取响应流");
          setRunning(false);
          return;
        }

        cancelReader = () => {
          if (readerCancelled) return;
          readerCancelled = true;
          void reader.cancel().catch(() => {
            // ignore cancel errors after abort
          });
        };
        activeController.signal.addEventListener("abort", cancelReader);

        const decoder = new TextDecoder();
        let buffer = "";

        // eslint-disable-next-line no-constant-condition
        while (true) {
          if (activeController.signal.aborted) {
            aborted = true;
            break;
          }
          const { done, value } = await reader.read();
          if (done) {
            if (activeController.signal.aborted) {
              aborted = true;
            }
            break;
          }

          buffer += decoder.decode(value, { stream: true });
          const lines = buffer.split("\n");
          buffer = lines.pop() ?? "";

          for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed) continue;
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
                  setError("模型生成出错，请检查后重试");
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
                setError("模型生成出错，请检查后重试");
              }
            } catch {
              // ignore
            }
          }
        }
      } catch (err) {
        if ((err as Error).name === "AbortError") {
          aborted = true;
        } else {
          setError((err as Error).message || "运行失败");
        }
      } finally {
        if (cancelReader) {
          activeController.signal.removeEventListener("abort", cancelReader);
        }
        flushPending();
        if (aborted || activeController.signal.aborted) {
          setOutput((prev) => (prev ? `${prev}\n\n[已停止]` : "[已停止]"));
        }
        setRunning(false);
        if (abortRef.current === activeController) {
          abortRef.current = null;
        }
      }
    },
    [appendText, flushPending],
  );

  const stopStream = useCallback(() => {
    abortRef.current?.abort();
  }, []);

  const reset = useCallback(() => {
    abortRef.current?.abort();
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }
    pendingTextRef.current = "";
    setOutput("");
    setError(null);
    setRunning(false);
  }, []);

  return { output, running, error, startStream, stopStream, reset };
}
