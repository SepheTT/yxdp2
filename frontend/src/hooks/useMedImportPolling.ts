import { useCallback, useEffect, useState } from "react";
import { MedImportError } from "@/lib/medcase-import";

/** Serial, abortable polling. A failed refresh keeps the last successful result. */
export function useMedImportPolling<T>(
  load: (signal: AbortSignal) => Promise<T>,
  enabled: boolean,
  interval: number,
  stopWhen?: (data: T) => boolean,
) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<Error | null>(null);
  const [loading, setLoading] = useState(false);
  const [revision, setRevision] = useState(0);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  // A different batch/filter/page must not retain another query's result.
  useEffect(() => {
    setData(null);
    setError(null);
  }, [load]);
  useEffect(() => {
    if (!enabled) {
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const run = async () => {
      setLoading(true);
      let stopped = false;
      try {
        const result = await load(controller.signal);
        if (controller.signal.aborted) return;
        setData(result);
        setError(null);
        stopped = stopWhen?.(result) ?? false;
      } catch (cause) {
        if (controller.signal.aborted) return;
        const failure =
          cause instanceof Error ? cause : new Error("请求失败，请重试");
        setError(failure);
        stopped =
          failure instanceof MedImportError &&
          [401, 403, 404].includes(failure.status);
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          if (!stopped) timer = setTimeout(run, interval);
        }
      }
    };
    void run();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [load, enabled, interval, revision, stopWhen]);
  return { data, error, loading, refresh };
}

export function useDocumentVisible() {
  const [visible, setVisible] = useState(true);
  useEffect(() => {
    const update = () => setVisible(document.visibilityState !== "hidden");
    update();
    document.addEventListener("visibilitychange", update);
    return () => document.removeEventListener("visibilitychange", update);
  }, []);
  return visible;
}
