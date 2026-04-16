"use client";

import { useCallback, useRef, useState } from "react";
import type { WorkflowConditionDraft, WorkflowStepDraft } from "./workflow-definition";

export type WorkflowSnapshot = {
  steps: WorkflowStepDraft[];
  conditionDraft: WorkflowConditionDraft | null;
};

type HistoryStack = {
  past: WorkflowSnapshot[];
  future: WorkflowSnapshot[];
};

type UseWorkflowHistoryOptions = {
  maxHistory?: number;
  debounceDurationMs?: number;
};

type UseWorkflowHistoryResult = {
  pushSnapshot: (current: WorkflowSnapshot, debounce?: boolean) => void;
  undo: (
    getCurrent: () => WorkflowSnapshot,
    apply: (snapshot: WorkflowSnapshot) => void,
  ) => void;
  redo: (
    getCurrent: () => WorkflowSnapshot,
    apply: (snapshot: WorkflowSnapshot) => void,
  ) => void;
  canUndo: boolean;
  canRedo: boolean;
  undoCount: number;
  redoCount: number;
  resetHistory: () => void;
};

function cloneSnapshot(snapshot: WorkflowSnapshot): WorkflowSnapshot {
  return structuredClone(snapshot);
}

export function useWorkflowHistory({
  maxHistory = 50,
  debounceDurationMs = 500,
}: UseWorkflowHistoryOptions = {}): UseWorkflowHistoryResult {
  const [stack, setStack] = useState<HistoryStack>({ past: [], future: [] });
  const debounceTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingSnapshotRef = useRef<WorkflowSnapshot | null>(null);

  const flushDebounce = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    const pending = pendingSnapshotRef.current;
    if (pending) {
      pendingSnapshotRef.current = null;
      setStack((prev) => ({
        past: [...prev.past, cloneSnapshot(pending)].slice(-maxHistory),
        future: [],
      }));
    }
  }, [maxHistory]);

  const pushSnapshot = useCallback((current: WorkflowSnapshot, debounce = false) => {
    if (debounce) {
      if (debounceTimerRef.current !== null) {
        clearTimeout(debounceTimerRef.current);
      }
      if (!pendingSnapshotRef.current) {
        pendingSnapshotRef.current = cloneSnapshot(current);
      }
      debounceTimerRef.current = setTimeout(() => {
        debounceTimerRef.current = null;
        const snapshot = pendingSnapshotRef.current;
        pendingSnapshotRef.current = null;
        if (snapshot) {
          setStack((prev) => ({
            past: [...prev.past, snapshot].slice(-maxHistory),
            future: [],
          }));
        }
      }, debounceDurationMs);
      return;
    }

    flushDebounce();
    setStack((prev) => ({
      past: [...prev.past, cloneSnapshot(current)].slice(-maxHistory),
      future: [],
    }));
  }, [debounceDurationMs, flushDebounce, maxHistory]);

  const undo = useCallback((
    getCurrent: () => WorkflowSnapshot,
    apply: (snapshot: WorkflowSnapshot) => void,
  ) => {
    flushDebounce();
    setStack((prev) => {
      if (prev.past.length === 0) return prev;
      const newPast = [...prev.past];
      const restored = newPast.pop()!;
      const current = getCurrent();
      apply(cloneSnapshot(restored));
      return {
        past: newPast,
        future: [...prev.future, cloneSnapshot(current)],
      };
    });
  }, [flushDebounce]);

  const redo = useCallback((
    getCurrent: () => WorkflowSnapshot,
    apply: (snapshot: WorkflowSnapshot) => void,
  ) => {
    flushDebounce();
    setStack((prev) => {
      if (prev.future.length === 0) return prev;
      const newFuture = [...prev.future];
      const restored = newFuture.pop()!;
      const current = getCurrent();
      apply(cloneSnapshot(restored));
      return {
        past: [...prev.past, cloneSnapshot(current)],
        future: newFuture,
      };
    });
  }, [flushDebounce]);

  const resetHistory = useCallback(() => {
    if (debounceTimerRef.current !== null) {
      clearTimeout(debounceTimerRef.current);
      debounceTimerRef.current = null;
    }
    pendingSnapshotRef.current = null;
    setStack({ past: [], future: [] });
  }, []);

  return {
    pushSnapshot,
    undo,
    redo,
    canUndo: stack.past.length > 0,
    canRedo: stack.future.length > 0,
    undoCount: stack.past.length,
    redoCount: stack.future.length,
    resetHistory,
  };
}
