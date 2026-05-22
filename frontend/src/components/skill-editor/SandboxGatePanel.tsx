"use client";

import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  CheckCircle2,
  XCircle,
  Loader2,
  Upload,
  ShieldCheck,
  AlertTriangle,
} from "lucide-react";
import {
  createSandboxRun,
  getLatestSandboxRun,
  uploadSandboxFiles,
} from "@/lib/api";
import type { LatestSandboxRun, SandboxRunResult } from "@/lib/api";

type SandboxGatePanelProps = {
  skillVersionId: string;
  onSandboxPass?: () => void;
  showToast: (type: "success" | "error", msg: string) => void;
};

export function SandboxGatePanel({
  skillVersionId,
  onSandboxPass,
  showToast,
}: SandboxGatePanelProps) {
  const [latestRun, setLatestRun] = useState<LatestSandboxRun>(null);
  const [loading, setLoading] = useState(true);
  const [running, setRunning] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [runMode, setRunMode] = useState<"quick" | "full">("quick");
  const [runResult, setRunResult] = useState<SandboxRunResult | null>(null);

  const fetchLatest = useCallback(async () => {
    if (!skillVersionId) return;
    setLoading(true);
    try {
      const result = await getLatestSandboxRun(skillVersionId);
      setLatestRun(result);
    } catch {
      // ignore - no sandbox run yet
    } finally {
      setLoading(false);
    }
  }, [skillVersionId]);

  useEffect(() => {
    void fetchLatest();
  }, [fetchLatest]);

  // Clear stale results when switching versions
  useEffect(() => {
    setRunResult(null);
    setRunning(false);
    setUploading(false);
  }, [skillVersionId]);

  const handleUploadAndRun = useCallback(async () => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".pdf,.txt,.md";
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) return;
      setUploading(true);
      try {
        const [fileId] = await uploadSandboxFiles([file]);
        setUploading(false);
        setRunning(true);
        setRunResult(null);
        const result = await createSandboxRun({
          skill_version_id: skillVersionId,
          test_file_id: fileId,
          run_mode: runMode,
        });
        setRunResult(result);
        await fetchLatest();
        if (result.hard_blockers.length === 0) {
          showToast("success", "Sandbox 验证通过");
          onSandboxPass?.();
        } else {
          showToast("error", `Sandbox 验证未通过: ${result.hard_blockers.length} 个阻塞项`);
        }
      } catch (err) {
        showToast("error", err instanceof Error ? err.message : "Sandbox 运行失败");
      } finally {
        setUploading(false);
        setRunning(false);
      }
    };
    input.click();
  }, [skillVersionId, runMode, fetchLatest, onSandboxPass, showToast]);

  const handleRunWithExistingFile = useCallback(async () => {
    if (!latestRun?.test_file_id) return;
    setRunning(true);
    setRunResult(null);
    try {
      const result = await createSandboxRun({
        skill_version_id: skillVersionId,
        test_file_id: latestRun.test_file_id,
        run_mode: runMode,
      });
      setRunResult(result);
      await fetchLatest();
      if (result.hard_blockers.length === 0) {
        showToast("success", "Sandbox 验证通过");
        onSandboxPass?.();
      } else {
        showToast("error", `Sandbox 验证未通过: ${result.hard_blockers.length} 个阻塞项`);
      }
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Sandbox 运行失败");
    } finally {
      setRunning(false);
    }
  }, [skillVersionId, latestRun?.test_file_id, runMode, fetchLatest, onSandboxPass, showToast]);

  const passed = latestRun?.passed === true;

  return (
    <Card data-testid="sandbox-gate-panel">
      <CardHeader className="py-3">
        <div className="flex items-center gap-2">
          <ShieldCheck className="h-4 w-4 text-info-fg" />
          <CardTitle className="text-sm">Sandbox 发布门禁</CardTitle>
          {loading ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" data-testid="sandbox-gate-loading" />
          ) : passed ? (
            <Badge variant="default" className="bg-success-bg text-success-fg text-[10px]" data-testid="sandbox-gate-passed">
              <CheckCircle2 className="mr-1 h-3 w-3" /> 已通过
            </Badge>
          ) : latestRun ? (
            <Badge variant="destructive" className="text-[10px]" data-testid="sandbox-gate-failed">
              <XCircle className="mr-1 h-3 w-3" /> 未通过
            </Badge>
          ) : (
            <Badge variant="secondary" className="text-[10px]" data-testid="sandbox-gate-none">
              <AlertTriangle className="mr-1 h-3 w-3" /> 未运行
            </Badge>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          medical_strict 类型的 Skill 在发布前必须通过 Sandbox 验证。上传测试病历文件并运行验证以确认规则和证据链路正常。
        </p>

        {latestRun && (
          <div className="rounded-lg border border-border bg-secondary p-3 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="text-muted-foreground">
                最近一次运行：{new Date(latestRun.created_at).toLocaleString("zh-CN")}
              </span>
              <span className="text-muted-foreground">
                模式：{latestRun.run_mode}
              </span>
            </div>
            {!latestRun.test_file_id ? (
              <div className="text-xs text-muted-foreground">
                来源：系统 auto-pass（无真实测试文件）
              </div>
            ) : null}
            {latestRun.response && (
              <div className="grid grid-cols-3 gap-2 text-xs">
                <div className="rounded border bg-background px-2 py-1.5">
                  <div className="text-muted-foreground">匹配规则</div>
                  <div className="font-medium">{latestRun.response.matched_rules?.length ?? 0}</div>
                </div>
                <div className="rounded border bg-background px-2 py-1.5">
                  <div className="text-muted-foreground">证据命中</div>
                  <div className="font-medium">{latestRun.response.evidence_hits?.length ?? 0}</div>
                </div>
                <div className="rounded border bg-background px-2 py-1.5">
                  <div className="text-muted-foreground">阻塞项</div>
                  <div className={`font-medium ${(latestRun.response.hard_blockers?.length ?? 0) > 0 ? "text-danger-fg" : "text-success-fg"}`}>
                    {latestRun.response.hard_blockers?.length ?? 0}
                  </div>
                </div>
              </div>
            )}
          </div>
        )}

        {runResult && (
          <div className="space-y-2">
            {runResult.hard_blockers.length > 0 && (
              <div className="rounded-lg border border-danger-border bg-danger-bg/30 p-3" data-testid="sandbox-blockers">
                <div className="text-xs font-medium text-danger-fg mb-1">阻塞项：</div>
                <ul className="list-disc pl-4 text-xs text-danger-fg space-y-0.5">
                  {runResult.hard_blockers.map((blocker, i) => (
                    <li key={i}>{blocker}</li>
                  ))}
                </ul>
              </div>
            )}
            {runResult.warnings.length > 0 && (
              <div className="rounded-lg border border-warning-border bg-warning-bg/30 p-3" data-testid="sandbox-warnings">
                <div className="text-xs font-medium text-warning-fg mb-1">警告：</div>
                <ul className="list-disc pl-4 text-xs text-warning-fg space-y-0.5">
                  {runResult.warnings.map((warning, i) => (
                    <li key={i}>{warning}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Select value={runMode} onValueChange={(val) => setRunMode(val as "quick" | "full")}>
            <SelectTrigger className="h-8 w-24 text-xs">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="quick">快速</SelectItem>
              <SelectItem value="full">完整</SelectItem>
            </SelectContent>
          </Select>

          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={handleUploadAndRun}
            disabled={running || uploading}
            className="h-8"
            data-testid="sandbox-upload-run-button"
          >
            {uploading ? (
              <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
            ) : running ? (
              <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
            ) : (
              <Upload className="h-3.5 w-3.5 mr-1.5" />
            )}
            {uploading ? "上传中..." : running ? "运行中..." : "上传测试文件并运行"}
          </Button>

          {latestRun?.test_file_id && (
            <Button
              type="button"
              size="sm"
              variant="outline"
              onClick={handleRunWithExistingFile}
              disabled={running || uploading}
              className="h-8"
              data-testid="sandbox-rerun-button"
            >
              {running ? (
                <Loader2 className="h-3.5 w-3.5 mr-1.5 animate-spin" />
              ) : (
                <ShieldCheck className="h-3.5 w-3.5 mr-1.5" />
              )}
              用上次文件重跑
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
