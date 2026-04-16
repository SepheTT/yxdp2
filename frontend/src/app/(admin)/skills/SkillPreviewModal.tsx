"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiRequestError,
  type ImportResult,
  type MarketListing,
  type PreviewResponse,
  importFromGitHub,
  previewGitHubSkill,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Switch } from "@/components/ui/switch";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { AlertCircle, AlertTriangle, CheckCircle, Loader2 } from "lucide-react";
import { toast } from "sonner";

type Props = {
  open: boolean;
  sourceId: string;
  skillPath: string;
  existingListings: MarketListing[];
  onClose: () => void;
  onImportSuccess: () => void;
};

export default function SkillPreviewModal({
  open,
  sourceId,
  skillPath,
  existingListings,
  onClose,
  onImportSuccess,
}: Props) {
  const [loading, setLoading] = useState(false);
  const [preview, setPreview] = useState<PreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [importing, setImporting] = useState(false);

  // Import settings
  const [runtimeMode, setRuntimeMode] = useState<"auto" | "default" | "deep_agent">("auto");
  const [autoPublish, setAutoPublish] = useState(false);

  // Load preview when modal opens
  useEffect(() => {
    if (!open || !sourceId || !skillPath) return;
    setLoading(true);
    setError(null);
    setPreview(null);
    setRuntimeMode("auto");
    setAutoPublish(false);
    previewGitHubSkill(sourceId, skillPath)
      .then(setPreview)
      .catch((err) => {
        if (err instanceof ApiRequestError && (err.status === 403 || err.status === 429)) {
          setError("GitHub API 请求频率超限，请配置 GITHUB_TOKEN");
        } else {
          setError(err instanceof Error ? err.message : "加载预览失败");
        }
      })
      .finally(() => setLoading(false));
  }, [open, sourceId, skillPath]);

  const compatStatus = preview?.compatibility_preview?.status;
  const isIncompatible = compatStatus === "incompatible";
  const hasWarnings = compatStatus === "compatible_with_warnings";

  const handleImport = useCallback(async () => {
    setImporting(true);
    try {
      const payload: {
        source_id: string;
        skill_path: string;
        runtime_mode?: "default" | "deep_agent";
        auto_publish: boolean;
      } = {
        source_id: sourceId,
        skill_path: skillPath,
        auto_publish: autoPublish,
      };
      // "auto" = don't send runtime_mode, let backend decide
      if (runtimeMode !== "auto") {
        payload.runtime_mode = runtimeMode;
      }

      const result = await importFromGitHub(payload);
      showImportResult(result);
      onImportSuccess();
      onClose();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "导入失败");
    } finally {
      setImporting(false);
    }
  }, [sourceId, skillPath, runtimeMode, autoPublish, existingListings, onImportSuccess, onClose]);

  function showImportResult(result: ImportResult) {
    const isUpdate = existingListings.some((l) => l.listing_id === result.listing_id);
    const verb = isUpdate ? "已更新" : "已导入";

    if (result.post_commit_error) {
      toast.warning(`${verb}技能，但 bundle/runtime 尚未就绪：${result.post_commit_error}`);
    } else if (result.auto_publish_failed) {
      toast.warning(
        `${verb}技能，但未自动发布${result.auto_publish_failure_reason ? `：${result.auto_publish_failure_reason}` : ""}`
      );
    } else {
      toast.success(
        `${verb}技能 ${result.source_path}（${result.runtime_mode} / ${result.execution_protocol ?? "code_block_v1"}）`
      );
    }

    if (result.missing_dependencies?.length) {
      toast.warning(
        `沙箱缺失依赖：${result.missing_dependencies.join(", ")}。请前往「沙箱环境」页面添加后重建镜像。`,
        { duration: 8000 },
      );
    }
  }

  const fm = preview?.frontmatter ?? {};
  const suggested = preview?.compatibility_preview?.suggested_runtime_mode;
  const suggestedProtocol = preview?.compatibility_preview?.suggested_execution_protocol;

  return (
    <Dialog open={open} onOpenChange={(isOpen) => { if (!isOpen) onClose(); }}>
      <DialogContent className="max-w-[640px] max-h-[90vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{preview?.skill_path ?? skillPath}</DialogTitle>
        </DialogHeader>

        {loading ? (
          <div className="space-y-2">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-3/4" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-5/6" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-4 w-full" />
          </div>
        ) : error ? (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : preview ? (
          <div className="flex flex-col gap-4">
            {/* Basic info */}
            <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm border rounded-lg p-3">
              <dt className="text-muted-foreground">名称</dt>
              <dd>{String(fm.name ?? preview.skill_path)}</dd>
              <dt className="text-muted-foreground">来源</dt>
              <dd>{sourceId}</dd>
              {fm.description ? (
                <>
                  <dt className="text-muted-foreground col-span-2">描述</dt>
                  <dd className="col-span-2">{String(fm.description)}</dd>
                </>
              ) : null}
              {fm.tags ? (
                <>
                  <dt className="text-muted-foreground col-span-2">标签</dt>
                  <dd className="col-span-2">
                    <div className="flex flex-wrap gap-1">
                      {(Array.isArray(fm.tags) ? (fm.tags as string[]) : [String(fm.tags)]).map((t) => (
                        <Badge key={t} variant="secondary">{t}</Badge>
                      ))}
                    </div>
                  </dd>
                </>
              ) : null}
              {fm.license ? (
                <>
                  <dt className="text-muted-foreground">协议</dt>
                  <dd>{String(fm.license)}</dd>
                </>
              ) : null}
              <dt className="text-muted-foreground">Commit</dt>
              <dd>{preview.resolved_ref?.slice(0, 7)}</dd>
            </dl>

            {/* Bundle summary */}
            <div>
              <span className="font-semibold">文件结构</span>
              <div className="mt-1">
                {preview.is_bundle ? (
                  <div className="flex flex-wrap gap-1">
                    <Badge variant="info">
                      Bundle · {preview.bundle_summary.file_count} files
                    </Badge>
                    {preview.bundle_summary.has_scripts && <Badge variant="secondary">scripts</Badge>}
                    {preview.bundle_summary.has_references && <Badge variant="secondary">references</Badge>}
                    {preview.bundle_summary.has_assets && <Badge variant="secondary">assets</Badge>}
                  </div>
                ) : (
                  <Badge variant="secondary">
                    单文件 · {(preview.raw_size / 1024).toFixed(1)} KB
                  </Badge>
                )}
              </div>
              {preview.compatibility_preview.bundle_manifest &&
                Object.keys(preview.compatibility_preview.bundle_manifest).length > 0 && (
                  <div className="mt-2 text-xs text-muted-foreground">
                    {Object.entries(preview.compatibility_preview.bundle_manifest).map(
                      ([path, size]) => (
                        <div key={path}>
                          {path} ({((size as number) / 1024).toFixed(1)} KB)
                        </div>
                      )
                    )}
                  </div>
                )}
            </div>

            {/* Compatibility */}
            <div>
              <span className="font-semibold">兼容性扫描（预估）</span>
              <div className="mt-2">
                {isIncompatible ? (
                  <Alert variant="destructive">
                    <AlertCircle className="h-4 w-4" />
                    <AlertDescription>
                      <p>该技能与当前运行环境不兼容，无法导入</p>
                      {preview.compatibility_preview.notes.length > 0 && (
                        <ul className="list-disc pl-4 mt-1">
                          {preview.compatibility_preview.notes.map((n, i) => (
                            <li key={i}>{n}</li>
                          ))}
                        </ul>
                      )}
                    </AlertDescription>
                  </Alert>
                ) : hasWarnings ? (
                  <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                    <AlertTriangle className="h-4 w-4" />
                    <AlertDescription>
                      <p>该技能存在兼容性风险，导入后可能需要额外配置</p>
                      {preview.compatibility_preview.notes.length > 0 && (
                        <ul className="list-disc pl-4 mt-1">
                          {preview.compatibility_preview.notes.map((n, i) => (
                            <li key={i}>{n}</li>
                          ))}
                        </ul>
                      )}
                    </AlertDescription>
                  </Alert>
                ) : (
                  <Alert className="border-success-border bg-success-bg text-success-fg">
                    <CheckCircle className="h-4 w-4" />
                    <AlertDescription>兼容</AlertDescription>
                  </Alert>
                )}
              </div>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm mt-2">
                <dt className="text-muted-foreground">建议运行模式</dt>
                <dd>{suggested ?? "-"}</dd>
                <dt className="text-muted-foreground">建议执行协议</dt>
                <dd>{suggestedProtocol ?? "code_block_v1"}</dd>
                <dt className="text-muted-foreground">需要网络访问</dt>
                <dd>{preview.compatibility_preview.network_requirement ? "是" : "否"}</dd>
              </dl>
              {preview.compatibility_preview.entrypoint_hints?.length ? (
                <div className="mt-2 text-xs text-muted-foreground">
                  入口提示：{preview.compatibility_preview.entrypoint_hints.join(", ")}
                </div>
              ) : null}
            </div>

            {/* SKILL.md preview */}
            {preview.body_preview && (
              <div>
                <span className="font-semibold">SKILL.md 预览</span>
                <pre className="mt-2 p-3 bg-muted rounded-md text-xs max-h-[200px] overflow-auto whitespace-pre-wrap break-words">
                  {preview.body_preview}
                </pre>
              </div>
            )}

            {/* Import settings */}
            <div className="bg-secondary rounded-lg p-4 border">
              <span className="font-semibold">导入设置</span>
              <div className="flex items-center gap-4 mt-3 flex-wrap">
                <div className="flex items-center gap-2">
                  <span className="text-sm">运行模式：</span>
                  <Select value={runtimeMode} onValueChange={(v) => setRuntimeMode(v as "auto" | "default" | "deep_agent")}>
                    <SelectTrigger className="w-[200px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="auto">
                        自动{suggested ? `（推荐 ${suggested}）` : ""}
                      </SelectItem>
                      <SelectItem value="default">default</SelectItem>
                      <SelectItem value="deep_agent">deep_agent</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="flex items-center gap-2">
                  <span className="text-sm">自动发布：</span>
                  <Switch checked={autoPublish} onCheckedChange={setAutoPublish} />
                  {autoPublish && (
                    <span className="text-warning-fg text-xs">将直接发布到市场</span>
                  )}
                </div>
              </div>
            </div>
          </div>
        ) : null}

        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            取消
          </Button>
          <Button
            disabled={isIncompatible || loading || !!error || importing}
            onClick={handleImport}
          >
            {importing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            确认导入
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
