"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  getGeneralTask,
  listGeneralTaskAudits,
  type GeneralTaskAuditItem,
  type GeneralTaskDetail,
  type WorkflowTraceStep,
} from "@/lib/api";
import { formatWorkflowRunTimestamp } from "./workflow-run-presenters";

type UseWorkflowRunOverlayOptions = {
  isEditMode: boolean;
  skillId?: string;
  skillVersionId?: string;
  onAutoFocusNode: (nodeId: string) => void;
};

type UseWorkflowRunOverlayResult = {
  recentWorkflowRuns: GeneralTaskAuditItem[];
  recentRunsLoading: boolean;
  recentRunsError: string | null;
  selectedRunOverlayId: string | null;
  selectedRunOverlayDetail: GeneralTaskDetail | null;
  selectedRunOverlayLoading: boolean;
  selectedRunOverlayError: string | null;
  selectedRunOverlaySummary: GeneralTaskAuditItem | null;
  selectedRunOverlayTrace: WorkflowTraceStep[];
  selectedRunOverlayLabel: string;
  loadRecentWorkflowRuns: () => Promise<void>;
  loadRunOverlay: (runId: string, silent?: boolean) => Promise<void>;
  selectRunOverlay: (runId: string) => void;
  clearRunOverlay: () => void;
};

function getPreferredRuntimeNodeId(trace: WorkflowTraceStep[]): string | null {
  for (const step of trace) {
    if ((step.status === "running" || step.status === "queued") && step.node_id) {
      return step.node_id;
    }
  }
  for (let index = trace.length - 1; index >= 0; index -= 1) {
    const step = trace[index];
    if (step?.node_id) {
      return step.node_id;
    }
  }
  return null;
}

export function useWorkflowRunOverlay({
  isEditMode,
  skillId,
  skillVersionId,
  onAutoFocusNode,
}: UseWorkflowRunOverlayOptions): UseWorkflowRunOverlayResult {
  const shouldAutoFocusRuntimeNodeRef = useRef(false);

  const [recentWorkflowRuns, setRecentWorkflowRuns] = useState<GeneralTaskAuditItem[]>([]);
  const [recentRunsLoading, setRecentRunsLoading] = useState(false);
  const [recentRunsError, setRecentRunsError] = useState<string | null>(null);
  const [selectedRunOverlayId, setSelectedRunOverlayId] = useState<string | null>(null);
  const [selectedRunOverlayDetail, setSelectedRunOverlayDetail] = useState<GeneralTaskDetail | null>(null);
  const [selectedRunOverlayLoading, setSelectedRunOverlayLoading] = useState(false);
  const [selectedRunOverlayError, setSelectedRunOverlayError] = useState<string | null>(null);

  const selectedRunOverlaySummary = useMemo(
    () => selectedRunOverlayId
      ? recentWorkflowRuns.find((item) => item.run_id === selectedRunOverlayId) ?? null
      : null,
    [recentWorkflowRuns, selectedRunOverlayId],
  );
  const selectedRunOverlayTrace = selectedRunOverlayDetail?.workflow_trace ?? [];
  const selectedRunOverlayLabel = selectedRunOverlaySummary
    ? `${formatWorkflowRunTimestamp(selectedRunOverlaySummary.created_at)} · ${selectedRunOverlaySummary.run_id.slice(0, 8)}`
    : selectedRunOverlayDetail
      ? `${formatWorkflowRunTimestamp(selectedRunOverlayDetail.created_at)} · ${selectedRunOverlayDetail.run_id.slice(0, 8)}`
      : "";

  const loadRecentWorkflowRuns = useCallback(async () => {
    if (!isEditMode || !skillId || !skillVersionId) {
      setRecentWorkflowRuns([]);
      setRecentRunsError(null);
      return;
    }

    setRecentRunsLoading(true);
    try {
      const result = await listGeneralTaskAudits({
        skill_id: skillId,
        skill_version_id: skillVersionId,
        page_size: 8,
      });
      const runs = result.items.filter((item) => (item.runtime_mode ?? "workflow") === "workflow");
      setRecentWorkflowRuns(runs);
      setRecentRunsError(null);
      if (selectedRunOverlayId && !runs.some((item) => item.run_id === selectedRunOverlayId)) {
        setSelectedRunOverlayId(runs[0]?.run_id ?? null);
      }
    } catch (err) {
      setRecentWorkflowRuns([]);
      setRecentRunsError(err instanceof Error ? err.message : "加载最近运行失败");
    } finally {
      setRecentRunsLoading(false);
    }
  }, [isEditMode, selectedRunOverlayId, skillId, skillVersionId]);

  const loadRunOverlay = useCallback(async (runId: string, silent = false) => {
    if (!runId) {
      return;
    }

    if (!silent) {
      setSelectedRunOverlayLoading(true);
    }
    try {
      const detail = await getGeneralTask(runId);
      setSelectedRunOverlayDetail(detail);
      setSelectedRunOverlayError(null);

      if (shouldAutoFocusRuntimeNodeRef.current) {
        const preferredNodeId = getPreferredRuntimeNodeId(detail.workflow_trace ?? []);
        if (preferredNodeId) {
          onAutoFocusNode(preferredNodeId);
        }
        shouldAutoFocusRuntimeNodeRef.current = false;
      }
    } catch (err) {
      setSelectedRunOverlayDetail(null);
      setSelectedRunOverlayError(err instanceof Error ? err.message : "加载运行覆盖层失败");
      shouldAutoFocusRuntimeNodeRef.current = false;
    } finally {
      if (!silent) {
        setSelectedRunOverlayLoading(false);
      }
    }
  }, [onAutoFocusNode]);

  const selectRunOverlay = useCallback((runId: string) => {
    if (runId === selectedRunOverlayId) {
      shouldAutoFocusRuntimeNodeRef.current = true;
      void loadRunOverlay(runId);
      return;
    }
    shouldAutoFocusRuntimeNodeRef.current = true;
    setSelectedRunOverlayId(runId);
  }, [loadRunOverlay, selectedRunOverlayId]);

  const clearRunOverlay = useCallback(() => {
    shouldAutoFocusRuntimeNodeRef.current = false;
    setSelectedRunOverlayId(null);
    setSelectedRunOverlayDetail(null);
    setSelectedRunOverlayError(null);
  }, []);

  useEffect(() => {
    if (!isEditMode || !skillId || !skillVersionId) {
      return;
    }
    void loadRecentWorkflowRuns();
  }, [isEditMode, loadRecentWorkflowRuns, skillId, skillVersionId]);

  useEffect(() => {
    if (!selectedRunOverlayId) {
      setSelectedRunOverlayDetail(null);
      setSelectedRunOverlayError(null);
      return;
    }
    void loadRunOverlay(selectedRunOverlayId);
  }, [loadRunOverlay, selectedRunOverlayId]);

  useEffect(() => {
    const overlayStatus = selectedRunOverlaySummary?.status ?? selectedRunOverlayDetail?.status;
    if (!selectedRunOverlayId || (overlayStatus !== "running" && overlayStatus !== "queued")) {
      return;
    }

    const timer = window.setTimeout(() => {
      void loadRecentWorkflowRuns();
      void loadRunOverlay(selectedRunOverlayId, true);
    }, 2500);

    return () => window.clearTimeout(timer);
  }, [
    loadRecentWorkflowRuns,
    loadRunOverlay,
    selectedRunOverlayDetail?.status,
    selectedRunOverlayId,
    selectedRunOverlaySummary?.status,
  ]);

  useEffect(() => {
    setRecentWorkflowRuns([]);
    setRecentRunsError(null);
    setSelectedRunOverlayId(null);
    setSelectedRunOverlayDetail(null);
    setSelectedRunOverlayError(null);
    shouldAutoFocusRuntimeNodeRef.current = false;
  }, [skillId, skillVersionId]);

  return {
    recentWorkflowRuns,
    recentRunsLoading,
    recentRunsError,
    selectedRunOverlayId,
    selectedRunOverlayDetail,
    selectedRunOverlayLoading,
    selectedRunOverlayError,
    selectedRunOverlaySummary,
    selectedRunOverlayTrace,
    selectedRunOverlayLabel,
    loadRecentWorkflowRuns,
    loadRunOverlay,
    selectRunOverlay,
    clearRunOverlay,
  };
}
