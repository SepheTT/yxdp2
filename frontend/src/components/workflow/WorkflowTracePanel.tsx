"use client";

import { useState } from "react";
import { Badge } from "@/components/ui/badge";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { Separator } from "@/components/ui/separator";
import {
  ChevronDown,
  ChevronRight,
  Clock3,
  FileText,
  GitBranch,
  Link2,
} from "lucide-react";

export type WorkflowTraceArtifact = {
  name?: string | null;
  filename?: string | null;
  size_bytes?: number | null;
};

export type WorkflowTraceItem = {
  node_id?: string | null;
  skill_name?: string | null;
  status?: string | null;
  duration_ms?: number | null;
  output?: string | null;
  error?: string | null;
  child_run_id?: string | null;
  artifacts?: WorkflowTraceArtifact[] | null;
};

type WorkflowTracePanelProps = {
  trace: WorkflowTraceItem[];
  mode?: "summary" | "detail";
  defaultOpen?: boolean;
};

function formatDuration(ms?: number | null): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function getStatusVariant(status?: string | null): "success" | "danger" | "info" | "secondary" {
  switch (status) {
    case "success":
      return "success";
    case "failed":
    case "error":
      return "danger";
    case "running":
      return "info";
    default:
      return "secondary";
  }
}

function getStatusLabel(status?: string | null): string {
  switch (status) {
    case "success":
      return "成功";
    case "failed":
      return "失败";
    case "running":
      return "执行中";
    default:
      return status || "未知";
  }
}

function clipText(value?: string | null, limit = 240): string {
  const text = (value || "").trim();
  if (!text) return "";
  if (text.length <= limit) return text;
  return `${text.slice(0, limit)}...`;
}

function getArtifactName(artifact: WorkflowTraceArtifact, index: number): string {
  return artifact.name || artifact.filename || `artifact-${index + 1}`;
}

function WorkflowTraceSummary({ trace }: { trace: WorkflowTraceItem[] }) {
  const [open, setOpen] = useState(false);
  const failedCount = trace.filter((step) => step.status === "failed" || step.status === "error").length;

  return (
    <Collapsible open={open} onOpenChange={setOpen} className="rounded-xl border border-border/70 bg-muted/20">
      <CollapsibleTrigger className="flex w-full items-center gap-2 px-3 py-2.5 text-left">
        {open ? <ChevronDown className="h-4 w-4 text-muted-foreground" /> : <ChevronRight className="h-4 w-4 text-muted-foreground" />}
        <GitBranch className="h-4 w-4 text-muted-foreground" />
        <span className="min-w-0 flex-1 text-sm font-medium text-foreground">
          工作流 {trace.length} 步
        </span>
        {failedCount > 0 ? <Badge variant="danger">{failedCount} 失败</Badge> : <Badge variant="success">全部成功</Badge>}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <Separator />
        <div className="space-y-2 px-3 py-3">
          {trace.map((step, index) => (
            <div key={`${step.node_id || step.skill_name || "step"}-${index}`} className="flex items-center gap-2 text-xs">
              <Badge variant="outline" className="min-w-8 justify-center px-1.5">
                {index + 1}
              </Badge>
              <span className="min-w-0 flex-1 truncate text-foreground">
                {step.skill_name || step.node_id || `步骤 ${index + 1}`}
              </span>
              {step.duration_ms != null ? (
                <span className="text-muted-foreground">{formatDuration(step.duration_ms)}</span>
              ) : null}
              <Badge variant={getStatusVariant(step.status)}>{getStatusLabel(step.status)}</Badge>
            </div>
          ))}
        </div>
      </CollapsibleContent>
    </Collapsible>
  );
}

function WorkflowTraceDetail({ trace }: { trace: WorkflowTraceItem[] }) {
  const failedCount = trace.filter((step) => step.status === "failed" || step.status === "error").length;
  const successCount = trace.filter((step) => step.status === "success").length;

  return (
    <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-4 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-2 font-medium text-foreground">
          <GitBranch className="h-4 w-4 text-muted-foreground" />
          工作流轨迹
        </div>
        <Badge variant="outline">{trace.length} 步</Badge>
        <Badge variant="success">{successCount} 成功</Badge>
        {failedCount > 0 ? <Badge variant="danger">{failedCount} 失败</Badge> : null}
      </div>

      <div className="mt-4 space-y-3">
        {trace.map((step, index) => {
          const outputPreview = clipText(step.output);
          const errorPreview = clipText(step.error);
          const artifacts = Array.isArray(step.artifacts) ? step.artifacts : [];
          return (
            <div
              key={`${step.node_id || step.skill_name || "step"}-${index}`}
              className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm"
            >
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">Step {index + 1}</Badge>
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium text-foreground">
                    {step.skill_name || step.node_id || `步骤 ${index + 1}`}
                  </div>
                </div>
                {step.duration_ms != null ? (
                  <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
                    <Clock3 className="h-3 w-3" />
                    {formatDuration(step.duration_ms)}
                  </span>
                ) : null}
                <Badge variant={getStatusVariant(step.status)}>{getStatusLabel(step.status)}</Badge>
              </div>

              {(step.child_run_id || step.node_id) ? (
                <div className="mt-3 flex flex-wrap gap-2 text-xs text-muted-foreground">
                  {step.node_id ? <span>node: <code>{step.node_id}</code></span> : null}
                  {step.child_run_id ? (
                    <span className="inline-flex items-center gap-1">
                      <Link2 className="h-3 w-3" />
                      child run: <code>{step.child_run_id}</code>
                    </span>
                  ) : null}
                </div>
              ) : null}

              {outputPreview ? (
                <div className="mt-3 rounded-xl border border-border/60 bg-muted/30 px-3 py-3">
                  <div className="text-xs font-medium text-muted-foreground">输出预览</div>
                  <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-foreground">{outputPreview}</pre>
                </div>
              ) : null}

              {errorPreview ? (
                <div className="mt-3 rounded-xl border border-danger-border/60 bg-danger-bg/50 px-3 py-3">
                  <div className="text-xs font-medium text-danger-fg">错误信息</div>
                  <pre className="mt-2 whitespace-pre-wrap text-xs leading-5 text-danger-fg">{errorPreview}</pre>
                </div>
              ) : null}

              {artifacts.length > 0 ? (
                <div className="mt-3">
                  <div className="mb-2 text-xs font-medium text-muted-foreground">步骤产物</div>
                  <div className="flex flex-wrap gap-2">
                    {artifacts.map((artifact, artifactIndex) => (
                      <Badge key={`${getArtifactName(artifact, artifactIndex)}-${artifactIndex}`} variant="secondary">
                        <FileText className="h-3 w-3" />
                        {getArtifactName(artifact, artifactIndex)}
                      </Badge>
                    ))}
                  </div>
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export function WorkflowTracePanel({
  trace,
  mode = "detail",
  defaultOpen = false,
}: WorkflowTracePanelProps) {
  const [open, setOpen] = useState(defaultOpen);

  if (!trace.length) {
    return null;
  }

  if (mode === "summary") {
    return <WorkflowTraceSummary trace={trace} />;
  }

  return (
    <Collapsible open={open} onOpenChange={setOpen} className="w-full">
      <CollapsibleTrigger className="mb-2 flex w-full items-center justify-between rounded-2xl border border-border/70 bg-muted/10 px-4 py-3 text-left">
        <div className="flex items-center gap-2">
          <GitBranch className="h-4 w-4 text-muted-foreground" />
          <span className="text-sm font-medium text-foreground">查看工作流逐步轨迹</span>
        </div>
        {open ? <ChevronDown className="h-4 w-4 text-muted-foreground" /> : <ChevronRight className="h-4 w-4 text-muted-foreground" />}
      </CollapsibleTrigger>
      <CollapsibleContent>
        <WorkflowTraceDetail trace={trace} />
      </CollapsibleContent>
    </Collapsible>
  );
}

export default WorkflowTracePanel;
