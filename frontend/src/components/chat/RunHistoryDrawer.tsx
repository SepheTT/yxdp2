"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Check,
  CheckCircle2,
  XCircle,
  Loader2,
  Download,
  Eye,
  FolderPlus,
  MapPin,
  X,
  AlertTriangle,
} from "lucide-react";
import {
  type WorkflowTraceStep,
  type SessionRun,
  type SessionRunsResponse,
  ApiRequestError,
  getSessionRuns,
  getGeneralTask,
  downloadChatArtifact,
} from "@/lib/api";
import type { ArtifactPanelData } from "./ArtifactPanel";
import { fetchChatArtifactText } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { useSavedArtifacts } from "./useSavedArtifacts";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { toast } from "sonner";

interface RunHistoryDrawerProps {
  sessionId: string;
  /** The currently active session_id on the page (for [定位] visibility) */
  activeSessionId?: string;
  scope: "session" | "skill";
  open: boolean;
  onClose: () => void;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  onScrollToToolCall?: (toolCallId: string) => void;
}

type WorkflowTraceDetailState = {
  loaded: boolean;
  loading: boolean;
  error: string | null;
  trace: WorkflowTraceStep[] | null;
};

function formatTime(value?: string | null): string {
  if (!value) return "-";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatDuration(ms?: number | null): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(0)}s`;
}

function getRunBadgeVariant(status: string): "success" | "destructive" | "secondary" {
  if (status === "success") return "success";
  if (status === "failed" || status === "error") return "destructive";
  return "secondary";
}

const STATUS_CONFIG: Record<string, { icon: typeof CheckCircle2; color: string; label: string }> = {
  success: { icon: CheckCircle2, color: "text-success-fg", label: "成功" },
  failed: { icon: XCircle, color: "text-danger-fg", label: "失败" },
  error: { icon: XCircle, color: "text-danger-fg", label: "失败" },
  running: { icon: Loader2, color: "text-primary", label: "执行中" },
  queued: { icon: Loader2, color: "text-muted-foreground", label: "排队中" },
};

export function RunHistoryDrawer({
  sessionId,
  activeSessionId,
  scope,
  open,
  onClose,
  onOpenArtifact,
  onScrollToToolCall,
}: RunHistoryDrawerProps) {
  // For scope=session, activeSessionId defaults to sessionId
  const locatableSessionId = activeSessionId ?? sessionId;
  const [data, setData] = useState<SessionRunsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [workflowDetails, setWorkflowDetails] = useState<Record<string, WorkflowTraceDetailState>>({});

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    setError(null);
    setWorkflowDetails({});
    getSessionRuns(sessionId, scope)
      .then(setData)
      .catch((err) => setError(err?.message || "加载失败"))
      .finally(() => setLoading(false));
  }, [open, sessionId, scope]);

  const handleDownload = useCallback(async (runId: string, filename: string) => {
    try {
      await downloadChatArtifact(runId, filename, filename);
    } catch (err) {
      toast.error(err instanceof ApiRequestError && (err.status === 403 || err.status === 404)
        ? "该产物无法下载或不存在，请检查权限或重新生成"
        : "下载产物失败，请重试");
    }
  }, []);

  const handleView = useCallback(async (runId: string, filename: string, skillName: string) => {
    if (!onOpenArtifact) return;
    try {
      const html = await fetchChatArtifactText(runId, filename);
      onOpenArtifact({
        id: `run-${runId}-${filename}`,
        type: filename.endsWith(".md") ? "markdown" : "html",
        code: html,
        language: filename.endsWith(".md") ? "markdown" : "html",
        title: `${skillName} — ${filename}`,
      });
      onClose(); // close drawer when opening artifact
    } catch (err) {
      toast.error(err instanceof ApiRequestError && err.status === 403
        ? "无权查看该产物，请联系管理员确认权限"
        : err instanceof ApiRequestError && err.status === 404
          ? "该产物不存在，请重新生成"
          : "查看产物失败，请重试");
    }
  }, [onOpenArtifact, onClose]);

  const handleLoadWorkflowTrace = useCallback(async (runId: string) => {
    let shouldFetch = true;
    setWorkflowDetails((prev) => {
      const cached = prev[runId];
      if (cached?.loaded || cached?.loading) {
        shouldFetch = false;
        return prev;
      }
      return {
        ...prev,
        [runId]: {
          loaded: false,
          loading: true,
          error: null,
          trace: null,
        },
      };
    });

    if (!shouldFetch) return;

    try {
      const detail = await getGeneralTask(runId);
      setWorkflowDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: true,
          loading: false,
          error: null,
          trace: detail.workflow_trace || null,
        },
      }));
    } catch (err) {
      setWorkflowDetails((prev) => ({
        ...prev,
        [runId]: {
          loaded: false,
          loading: false,
          error: err instanceof Error ? err.message : "加载完整轨迹失败",
          trace: null,
        },
      }));
    }
  }, []);

  if (!open) return null;

  return (
    <div className="fixed inset-y-0 right-0 z-40 w-[360px] border-l border-faint bg-white shadow-xl flex flex-col">
      {/* Header */}
      <div className="flex items-center justify-between border-b border-faint px-4 py-3">
        <h2 className="text-sm font-semibold">本次对话的运行记录</h2>
        <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={onClose}>
          <X className="h-4 w-4" />
        </Button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto">
        {loading ? (
          <div className="flex items-center justify-center py-12 text-muted-foreground">
            <Loader2 className="h-5 w-5 animate-spin mr-2" />
            加载中...
          </div>
        ) : error ? (
          <div className="p-4 text-sm text-destructive">{error}</div>
        ) : !data || data.runs.length === 0 ? (
          <div className="p-4 text-sm text-muted-foreground text-center py-12">
            暂无运行记录
          </div>
        ) : (
          <div className="divide-y divide-faint">
            {data.runs.map((run) => (
              <RunItem
                key={run.run_id}
                run={run}
                workflowDetail={workflowDetails[run.run_id]}
                onLoadWorkflowTrace={() => void handleLoadWorkflowTrace(run.run_id)}
                onDownload={handleDownload}
                onView={(filename) => handleView(run.run_id, filename, run.skill_name)}
                onLocate={onScrollToToolCall && run.tool_call_id && run.session_id === locatableSessionId ? () => {
                  onScrollToToolCall(run.tool_call_id!);
                  onClose();
                } : undefined}
              />
            ))}
          </div>
        )}

        {/* Truncation notice */}
        {data?.truncated && (
          <div className="flex items-center gap-2 px-4 py-3 text-xs text-muted-foreground bg-secondary border-t border-faint">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            仅展示最近历史，更早的记录未加载
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Run item ───────────────────────────────────────────────────

function RunItem({
  run,
  workflowDetail,
  onLoadWorkflowTrace,
  onDownload,
  onView,
  onLocate,
}: {
  run: SessionRun;
  workflowDetail?: WorkflowTraceDetailState;
  onLoadWorkflowTrace?: () => void;
  onDownload: (runId: string, filename: string) => void;
  onView: (filename: string) => void;
  onLocate?: () => void;
}) {
  const { user } = useAuth();
  const canSaveArtifacts = user?.role === "admin" || user?.role === "member";
  const { isSaved, isSaving, saveArtifact } = useSavedArtifacts(
    canSaveArtifacts && run.artifacts.length > 0 ? run.run_id : null,
  );
  const statusCfg = STATUS_CONFIG[run.status] || STATUS_CONFIG.error;
  const StatusIcon = statusCfg.icon;
  const hasWorkflowSummary = !!(run.workflow_trace_summary && run.workflow_trace_summary.length > 0);
  const hasWorkflowDetail = !!(workflowDetail?.trace && workflowDetail.trace.length > 0);

  return (
    <div className="px-4 py-3 space-y-2">
      {/* Header row */}
      <div className="flex items-center gap-2">
        <StatusIcon className={`h-4 w-4 shrink-0 ${statusCfg.color} ${run.status === "running" ? "animate-spin" : ""}`} />
        <span className="text-sm font-medium truncate flex-1">{run.skill_name}</span>
        <span className="text-[11px] text-muted-foreground shrink-0">{formatTime(run.created_at)}</span>
      </div>

      {/* Status line */}
      <div className="flex items-center gap-2 text-xs text-muted-foreground pl-6">
        <Badge variant={getRunBadgeVariant(run.status)} className="text-[10px]">
          {statusCfg.label}
        </Badge>
        {run.runtime_mode === "workflow" ? <Badge variant="info" className="text-[10px]">Workflow</Badge> : null}
        {run.runtime_mode === "deep_agent" ? <Badge variant="outline" className="text-[10px]">Deep Agent</Badge> : null}
        {run.duration_ms != null && (
          <span>{formatDuration(run.duration_ms)}</span>
        )}
        {run.error_text && (
          <span className="text-destructive truncate">{run.error_text}</span>
        )}
        {onLocate && (
          <button type="button" className="ml-auto text-muted-foreground hover:text-foreground" onClick={onLocate} title="定位到消息">
            <MapPin className="h-3 w-3" />
          </button>
        )}
      </div>

      {hasWorkflowSummary && !hasWorkflowDetail ? (
        <div className="pl-6">
          <WorkflowTracePanel trace={run.workflow_trace_summary!} mode="summary" />
        </div>
      ) : null}

      {hasWorkflowSummary ? (
        <div className="pl-6 space-y-2">
          {workflowDetail?.loading ? (
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
              正在加载完整工作流轨迹...
            </div>
          ) : hasWorkflowDetail ? (
            <WorkflowTracePanel trace={workflowDetail!.trace!} mode="detail" defaultOpen />
          ) : workflowDetail?.error ? (
            <div className="rounded-md border border-danger-border bg-danger-bg px-3 py-3 text-xs text-danger-fg">
              <div>{workflowDetail.error}</div>
              {onLoadWorkflowTrace ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  className="mt-2 h-7 px-2.5 text-[11px]"
                  onClick={onLoadWorkflowTrace}
                >
                  重试加载完整轨迹
                </Button>
              ) : null}
            </div>
          ) : workflowDetail?.loaded ? (
            <div className="rounded-md border border-border bg-secondary px-3 py-3 text-xs text-muted-foreground">
              当前没有可展示的完整工作流轨迹。
            </div>
          ) : onLoadWorkflowTrace ? (
            <Button
              type="button"
              variant="outline"
              size="sm"
              className="h-7 px-2.5 text-[11px]"
              onClick={onLoadWorkflowTrace}
            >
              查看完整轨迹
            </Button>
          ) : null}
        </div>
      ) : null}

      {/* Artifacts */}
      {run.artifacts.length > 0 && (
        <div className="pl-6 space-y-1">
          {run.artifacts.map((art) => (
            <div key={art.filename} className="flex items-center gap-1.5 text-xs">
              <span className="truncate flex-1 text-muted-foreground">📄 {art.filename}</span>
              {(art.filename.endsWith(".html") || art.filename.endsWith(".md")) && (
                <button
                  type="button"
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => onView(art.filename)}
                  title="查看"
                >
                  <Eye className="h-3 w-3" />
                </button>
              )}
              {art.downloadable && (
                <button
                  type="button"
                  className="text-muted-foreground hover:text-foreground"
                  onClick={() => onDownload(run.run_id, art.filename)}
                  title="下载"
                >
                  <Download className="h-3 w-3" />
                </button>
              )}
              {canSaveArtifacts && art.downloadable && (
                <Button
                  type="button"
                  variant={isSaved(art.filename) ? "secondary" : "ghost"}
                  size="sm"
                  className="h-5 px-1.5 text-[11px]"
                  disabled={isSaving(art.filename)}
                  onClick={() => {
                    void saveArtifact(art.filename, art.filename.split("/").pop() || art.filename)
                      .then((result) => {
                        toast.success(result.already_saved ? "已在资料库中" : "已保存到资料库");
                      })
                      .catch((err: unknown) => {
                        toast.error(err instanceof Error ? err.message : "保存失败");
                      });
                  }}
                >
                  {isSaving(art.filename) ? (
                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                  ) : isSaved(art.filename) ? (
                    <Check className="mr-1 h-3 w-3" />
                  ) : (
                    <FolderPlus className="mr-1 h-3 w-3" />
                  )}
                  {isSaved(art.filename) ? "已保存" : "保存"}
                </Button>
              )}
              {!art.downloadable && (
                <span className="text-muted-foreground text-[10px]">不可用</span>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
