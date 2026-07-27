"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Activity, Loader2, RefreshCw, ShieldAlert, ShieldCheck, Waves } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import type {
  LibraryStorageIntegrityOverview,
  LibraryStorageIntegrityRun,
  LibraryStorageIntegrityScanResult,
} from "@/lib/api";
import {
  archiveStrictIncompatibleLibraryFiles,
  getLibraryStorageIntegrityOverview,
  runLibraryStorageIntegrityScan,
} from "@/lib/api";
import { statusBadgeVariant } from "@/lib/badge-styles";

type StorageIntegrityManagerDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onScanComplete: () => void;
};

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function getScanModeLabel(run: Pick<LibraryStorageIntegrityRun, "scan_mode" | "notes">): string {
  if (run.scan_mode === "pre_cutover") {
    const phase = String(run.notes?.["phase"] || "").trim().toLowerCase();
    if (phase === "baseline") return "预切换基线";
    if (phase === "cutover") return "预切换检查";
    return "预切换扫描";
  }
  if (run.scan_mode === "scheduled") return "定时扫描";
  return "手动扫描";
}

function getGateBadge(run: LibraryStorageIntegrityRun) {
  if (run.scan_mode !== "pre_cutover") return null;
  const reason = String(run.notes?.["phase"] || "").trim().toLowerCase();
  return reason === "baseline" ? "baseline" : "cutover";
}

function summarizeScan(result: LibraryStorageIntegrityScanResult): string {
  const phase = String(result.notes?.["phase"] || "").trim().toLowerCase();
  const auditWarning = result.scan_run_recorded === false
    ? ` 本次扫描已生效，但审计记录写入失败${result.scan_run_record_error ? `（${result.scan_run_record_error}）` : ""}。`
    : "";
  if (result.scan_mode === "pre_cutover" && phase === "baseline") {
    const allowedResidual = Number(result.notes?.["allowed_residual_missing"] ?? result.missing_count);
    return `已登记预切换基线，当前允许残留 ${allowedResidual} 项。${auditWarning}`;
  }
  if (result.scan_mode === "pre_cutover" && result.gate) {
    return result.gate.passes
      ? `预切换检查通过：${result.gate.reason}。${auditWarning}`
      : `预切换检查未通过：${result.gate.reason}。${auditWarning}`;
  }
  return `扫描完成，当前 missing ${result.missing_count} 项，新增 ${result.newly_missing_count} 项。${auditWarning}`;
}

export function StorageIntegrityManagerDialog({
  open,
  onOpenChange,
  onScanComplete,
}: StorageIntegrityManagerDialogProps) {
  const [overview, setOverview] = useState<LibraryStorageIntegrityOverview | null>(null);
  const [loading, setLoading] = useState(false);
  const [actionTarget, setActionTarget] = useState<string | null>(null);

  const loadOverview = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getLibraryStorageIntegrityOverview();
      setOverview(data);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载存储完整性失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    void loadOverview();
  }, [open, loadOverview]);

  const summaryCards = useMemo(() => {
    const summary = overview?.summary;
    return [
      {
        key: "active",
        label: "本地文件",
        value: summary?.active_local_files ?? 0,
        hint: "纳入完整性扫描的 active 本地文件",
        icon: Activity,
      },
      {
        key: "ok",
        label: "正常",
        value: summary?.available_files ?? 0,
        hint: "最近一次扫描确认可读",
        icon: ShieldCheck,
      },
      {
        key: "missing",
        label: "缺失",
        value: summary?.missing_files ?? 0,
        hint: "数据库有记录，但当前环境找不到源文件",
        icon: ShieldAlert,
      },
      {
        key: "virtual",
        label: "虚拟",
        value: summary?.virtual_files ?? 0,
        hint: "sentinel / seed 等不对应真实源文件",
        icon: Waves,
      },
    ];
  }, [overview]);
  const latestStrictIncompatible = Number(overview?.latest_scan?.notes?.["strict_incompatible_rows"] ?? 0);
  const maintenanceInProgress = Boolean(overview?.maintenance_in_progress);
  const archiveButtonLabel = latestStrictIncompatible > 0
    ? `归档 strict 不兼容 (${latestStrictIncompatible})`
    : "归档 strict 不兼容";

  async function runScan(
    action: "manual" | "baseline" | "cutover",
  ) {
    const target = action;
    setActionTarget(target);
    try {
      const payload =
        action === "manual"
          ? { scan_mode: "manual" as const }
          : action === "baseline"
            ? {
                scan_mode: "pre_cutover" as const,
                phase: "baseline" as const,
                notes: { ui_source: "library" },
              }
            : {
                scan_mode: "pre_cutover" as const,
                phase: "cutover" as const,
                notes: { ui_source: "library" },
              };

      const result = await runLibraryStorageIntegrityScan(payload);
      if (result.scan_mode === "pre_cutover" && result.gate && !result.gate.passes) {
        toast.warning(summarizeScan(result));
      } else if (result.scan_run_recorded === false) {
        toast.warning(summarizeScan(result));
      } else {
        toast.success(summarizeScan(result));
      }
      await loadOverview();
      onScanComplete();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "执行扫描失败");
    } finally {
      setActionTarget(null);
    }
  }

  async function handleArchiveStrictIncompatible() {
    if (latestStrictIncompatible <= 0) {
      toast.info("最近一次扫描里没有 strict 不兼容记录，无需归档。");
      return;
    }
    if (!window.confirm("这会把当前 strict 不兼容的历史文件记录归档为虚拟记录，仅保留元数据。要继续吗？")) {
      return;
    }
    setActionTarget("archive");
    try {
      const result = await archiveStrictIncompatibleLibraryFiles({ confirm: true });
      const healedCount = Number(result.healed_count ?? 0);
      toast.success(
        healedCount > 0
          ? `已归档 ${result.archived_count} 条 strict 不兼容记录，并自动修复 ${healedCount} 条可恢复记录。`
          : `已归档 ${result.archived_count} 条 strict 不兼容记录。`,
      );
      await loadOverview();
      onScanComplete();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "归档 strict 不兼容记录失败");
    } finally {
      setActionTarget(null);
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="storage-integrity-manager-dialog"
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(760px,84vh)] sm:w-[92vw] sm:!max-w-[980px]"
      >
        <DialogHeader className="shrink-0 border-b border-border px-5 py-3.5 pr-14 text-left sm:pr-16">
          <div className="flex flex-col gap-3 pr-2 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0">
              <DialogTitle>存储完整性</DialogTitle>
              <DialogDescription className="mt-1">
                查看资料库中文件的源文件健康状态，并在切换到 strict keyed storage 前执行手动扫描或预切换检查。
              </DialogDescription>
            </div>
            <Badge variant="outline" className="shrink-0 text-xs">
              {overview?.latest_scan ? `最近扫描 ${formatDateTime(overview.latest_scan.started_at)}` : "未扫描"}
            </Badge>
          </div>
        </DialogHeader>

        <div className="flex shrink-0 flex-col gap-3 border-b border-border bg-muted/20 px-5 py-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="max-w-2xl text-sm leading-5 text-muted-foreground">
            基线登记会以本次扫描结果为准，自动把当前 missing 数登记为允许残留值。
          </div>
          <div className="flex min-w-0 flex-wrap items-center gap-2 lg:justify-end">
            <Button type="button" variant="outline" size="sm" disabled={loading} onClick={() => void loadOverview()}>
              {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCw className="mr-2 h-4 w-4" />}
              刷新
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!!actionTarget || maintenanceInProgress}
              onClick={() => void runScan("manual")}
            >
              {actionTarget === "manual" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Activity className="mr-2 h-4 w-4" />}
              手动扫描
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!!actionTarget || maintenanceInProgress}
              onClick={() => void runScan("baseline")}
            >
              {actionTarget === "baseline" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ShieldCheck className="mr-2 h-4 w-4" />}
              登记基线
            </Button>
            <Button
              type="button"
              size="sm"
              disabled={!!actionTarget || maintenanceInProgress}
              onClick={() => void runScan("cutover")}
            >
              {actionTarget === "cutover" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <ShieldAlert className="mr-2 h-4 w-4" />}
              预切换扫描
            </Button>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!!actionTarget || maintenanceInProgress || latestStrictIncompatible <= 0}
              onClick={() => void handleArchiveStrictIncompatible()}
              title={
                maintenanceInProgress
                  ? "当前有存储维护任务正在运行，请稍后再试"
                  : latestStrictIncompatible > 0
                    ? `最近扫描仍有 ${latestStrictIncompatible} 条 strict 不兼容记录`
                    : "最近扫描没有 strict 不兼容记录"
              }
            >
              {actionTarget === "archive" ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Waves className="mr-2 h-4 w-4" />}
              {archiveButtonLabel}
            </Button>
          </div>
        </div>

        <div className="min-h-0 flex-1 overflow-hidden">
          {loading && !overview ? (
            <div className="flex h-full items-center justify-center">
              <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
            </div>
          ) : (
            <ScrollArea className="h-full">
              <div className="space-y-5 px-5 py-4">
                <div className="grid gap-3 md:grid-cols-4">
                  {summaryCards.map((card) => {
                    const Icon = card.icon;
                    return (
                      <div key={card.key} className="rounded-lg border border-border bg-card/95 p-4 shadow-sm">
                        <div className="flex items-center justify-between gap-3">
                          <div>
                            <div className="text-xs uppercase tracking-[0.12em] text-muted-foreground">
                              {card.label}
                            </div>
                            <div className="mt-1 text-2xl font-semibold text-foreground">
                              {card.value}
                            </div>
                          </div>
                          <div className="flex h-9 w-9 items-center justify-center rounded-full bg-muted text-muted-foreground">
                            <Icon className="h-4 w-4" />
                          </div>
                        </div>
                        <div className="mt-2 text-xs leading-5 text-muted-foreground">
                          {card.hint}
                        </div>
                      </div>
                    );
                  })}
                </div>

                {latestStrictIncompatible > 0 ? (
                  <div className="rounded-lg border border-warning-border bg-warning-bg px-4 py-3 text-sm text-warning-fg">
                    最近一次扫描仍有 <strong>{latestStrictIncompatible}</strong> 条 strict 不兼容记录。
                    切换到 strict 前，请先修复 storage_key，或使用上方“归档 strict 不兼容”清理历史残留。
                  </div>
                ) : null}

                {maintenanceInProgress ? (
                  <div className="rounded-lg border border-info-border bg-info-bg px-4 py-3 text-sm text-info-fg">
                    当前有存储维护任务正在运行。扫描、归档和 cleanup 会互斥，请等待当前任务结束后再操作。
                  </div>
                ) : null}

                <section className="rounded-lg border border-border bg-card/95 shadow-sm">
                  <div className="border-b border-border px-4 py-3">
                    <div className="text-sm font-semibold text-foreground">最近扫描</div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      这里会显示最近的手动扫描与预切换检查，便于判断当前环境是否适合切 strict。
                    </p>
                  </div>
                  <div className="divide-y divide-border">
                    {overview?.recent_runs?.length ? (
                      overview.recent_runs.map((run) => {
                        const gateKind = getGateBadge(run);
                        return (
                          <div
                            key={`${run.scan_run_id || run.started_at}-${run.scan_mode}`}
                            className="flex flex-col gap-2 px-4 py-3 lg:flex-row lg:items-center lg:justify-between"
                          >
                            <div className="min-w-0">
                              <div className="flex flex-wrap items-center gap-2">
                                <div className="text-sm font-medium text-foreground">
                                  {getScanModeLabel(run)}
                                </div>
                                <Badge variant={statusBadgeVariant(run.scan_mode)} className="h-5 px-1.5 py-0 text-[10px]">
                                  {run.scan_mode}
                                </Badge>
                                {gateKind ? (
                                  <Badge variant={gateKind === "baseline" ? "outline" : "info"} className="h-5 px-1.5 py-0 text-[10px]">
                                    {gateKind === "baseline" ? "baseline" : "cutover"}
                                  </Badge>
                                ) : null}
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
                                <span>{formatDateTime(run.started_at)}</span>
                                <span>检查 {run.total_files} 份</span>
                                <span>missing {run.missing_count}</span>
                                <span>新增 {run.newly_missing_count}</span>
                                {typeof run.notes?.["strict_incompatible_rows"] === "number" ? (
                                  <span>strict 不兼容 {String(run.notes["strict_incompatible_rows"])}</span>
                                ) : null}
                                {typeof run.notes?.["legacy_available_with_stale_key_count"] === "number" &&
                                Number(run.notes["legacy_available_with_stale_key_count"]) > 0 ? (
                                  <span>legacy 兜底 {String(run.notes["legacy_available_with_stale_key_count"])}</span>
                                ) : null}
                                {typeof run.notes?.["healed_storage_key_count"] === "number" &&
                                Number(run.notes["healed_storage_key_count"]) > 0 ? (
                                  <span>自动修复 key {String(run.notes["healed_storage_key_count"])}</span>
                                ) : null}
                                {typeof run.notes?.["allowed_residual_missing"] === "number" ? (
                                  <span>允许残留 {String(run.notes["allowed_residual_missing"])}</span>
                                ) : null}
                              </div>
                            </div>
                            <div className="text-xs text-muted-foreground">
                              skipped recent {String(run.notes?.["skipped_recent_files"] ?? 0)}
                            </div>
                          </div>
                        );
                      })
                    ) : (
                      <div className="px-4 py-6 text-sm text-muted-foreground">
                        还没有扫描记录。你可以先跑一次手动扫描，确认当前环境下有哪些文件已经丢失。
                      </div>
                    )}
                  </div>
                </section>
              </div>
            </ScrollArea>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
