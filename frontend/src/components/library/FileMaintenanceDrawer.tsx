"use client";

import { Loader2 } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { CopyableId } from "@/components/ui/CopyableId";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { getStorageBackendLabel, getStorageStatusMeta } from "@/components/library/storage-status";
import {
  activationBlockedReasonLabel,
  availabilityBadge,
  isActivationBlockedDeferred,
  warningMessages,
} from "@/lib/document-availability";
import { statusBadgeVariant } from "@/lib/badge-styles";
import { localTime } from "@/lib/local-time";
import type { FileReferences, LibraryFile } from "@/lib/api";

const PARSE_STRATEGY_LABELS: Record<string, string> = {
  fast: "快速文本解析",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
  mineru_table_first: "MinerU 精确解析（表格优先）",
};

/** Raw pipeline states in plain words; anything unknown is shown as-is. */
const RAW_STATUS_LABELS: Record<string, string> = {
  success: "成功",
  completed: "已完成",
  ready: "就绪",
  running: "进行中",
  processing: "处理中",
  pending: "等待中",
  queued: "排队中",
  failed: "失败",
  error: "出错",
  skipped: "已跳过",
  disabled: "未启用",
  not_started: "未开始",
  none: "无",
  partial: "部分完成",
  deferred: "暂缓",
};

function rawStatusLabel(value: string | null | undefined): string {
  if (!value) return "无";
  return RAW_STATUS_LABELS[value] ?? value;
}

export function FileMaintenanceDrawer({
  open,
  onOpenChange,
  file,
  refs,
  loadingRefs,
  actionLoading,
  showIndexDiagnostics,
  canReprocess,
  canMineruRebuild,
  onOpenIndexDiagnostics,
  onReprocess,
  onMineruRebuild,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: LibraryFile;
  refs: FileReferences | null;
  loadingRefs: boolean;
  actionLoading: string | null;
  showIndexDiagnostics: boolean;
  canReprocess: boolean;
  canMineruRebuild: boolean;
  onOpenIndexDiagnostics: () => void;
  onReprocess: () => void;
  onMineruRebuild: () => void;
}) {
  // A 文档知识 source file is indexed by the document pipeline and never gets a
  // 资料库 index row: listing those facts would only say what is *not* there.
  const showLibraryIndexFacts = file.source_channel !== "document_distillation";
  const hasLibraryIndex = !!file.doc_id;
  const availability = availabilityBadge(file);
  const ingestWarnings = warningMessages(file);
  const storageMeta = getStorageStatusMeta(file);
  const structure = file.document_structure_summary;

  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="w-full gap-0 p-0 sm:max-w-[560px]" data-testid="file-maintenance-drawer">
        <SheetHeader className="border-b border-faint px-5 py-4 pr-12">
          <SheetTitle>诊断与维护</SheetTitle>
          <SheetDescription className="truncate">{file.original_name}</SheetDescription>
        </SheetHeader>
        <div className="min-h-0 flex-1 space-y-5 overflow-y-auto px-5 py-4 text-sm">
          {structure ? (
            <section data-testid="document-structure-summary" className="space-y-1.5 text-xs text-muted-foreground">
              <div className="file-detail-section-title">解析检查</div>
              <div className="flex items-center justify-between gap-3">
                <span>结构保真</span>
                <Badge variant={structure.status === "ready" ? "success" : "warning"}>
                  {structure.status === "ready" ? "已完成" : "暂不可用"}
                </Badge>
              </div>
              {structure.status === "ready" ? (
                <>
                  <div>{structure.block_count} 个内容块 · {structure.table_count} 张表格 · {structure.table_cell_count} 个单元格</div>
                  <div>来源定位：{structure.page_semantics === "logical_partition" ? "文档 / 逻辑分区" : "原始页码"}</div>
                  {(structure.limited_table_count ?? 0) > 0 ? <div>{structure.limited_table_count} 张表格需要限制性问答</div> : null}
                  {(structure.untrusted_table_count ?? 0) > 0 ? <div>{structure.untrusted_table_count} 张表格未通过完整矩阵校验</div> : null}
                  {(structure.figure_count ?? 0) > 0 && (structure.structured_figure_count ?? 0) === 0
                    ? <div>{structure.figure_count} 个图形尚未具备结构问答资格</div>
                    : null}
                  {structure.warning_count > 0 ? <div>另有 {structure.warning_count} 条处理提醒</div> : null}
                </>
              ) : (
                <div>当前解析结果没通过完整性校验，暂不展示结构统计。</div>
              )}
            </section>
          ) : null}

          <section className="space-y-2" data-testid="file-maintenance-tech-info">
            <div className="file-detail-section-title">技术信息</div>
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-xs">
              {showLibraryIndexFacts ? (
                <>
                  <dt className="text-muted-foreground">解析状态</dt>
                  <dd>{hasLibraryIndex ? rawStatusLabel(file.parse_status) : "未建立资料库索引"}</dd>

                  <dt className="text-muted-foreground">索引状态</dt>
                  <dd className="space-y-1">
                    {hasLibraryIndex ? (
                      <>
                        {/* Driven by availability_state, never by index_status. */}
                        <Badge variant={statusBadgeVariant(availability.tone)} className="text-badge h-5 px-1.5 py-0" data-testid="availability-badge">
                          {availability.label}
                        </Badge>
                        {availability.state === "deferred" ? (
                          <div className="text-muted-foreground">
                            {isActivationBlockedDeferred(file)
                              ? activationBlockedReasonLabel(file.latest_ingest_failure_code)
                              : "已接收，索引暂缓；恢复后会自动处理。"}
                          </div>
                        ) : null}
                        {ingestWarnings.length > 0 ? (
                          <ul className="list-disc pl-4 text-muted-foreground">
                            {ingestWarnings.map((message) => <li key={message}>{message}</li>)}
                          </ul>
                        ) : null}
                      </>
                    ) : "未建立资料库索引"}
                  </dd>

                  <dt className="text-muted-foreground">解析方式</dt>
                  <dd>{hasLibraryIndex && file.parse_strategy ? PARSE_STRATEGY_LABELS[file.parse_strategy] || file.parse_strategy : "无"}</dd>
                </>
              ) : null}

              <dt className="text-muted-foreground">存储位置</dt>
              <dd>{getStorageBackendLabel(file.storage_backend)}</dd>

              <dt className="text-muted-foreground">存储状态</dt>
              <dd className="space-y-0.5">
                <div>{storageMeta.label}</div>
                <div className="text-muted-foreground">{storageMeta.detail}</div>
              </dd>

              {showLibraryIndexFacts ? (
                <>
                  <dt className="text-muted-foreground">可检索</dt>
                  <dd>{!hasLibraryIndex ? "未建立资料库索引" : file.is_searchable ? "是" : "否"}</dd>
                </>
              ) : null}

              <dt className="text-muted-foreground">图谱状态</dt>
              <dd>{rawStatusLabel(file.graph_status)}</dd>

              <dt className="text-muted-foreground">最近扫描</dt>
              <dd>{file.storage_last_checked_at ? localTime(file.storage_last_checked_at) : "无"}</dd>

              <dt className="text-muted-foreground">发现缺失</dt>
              <dd>{file.storage_missing_detected_at ? localTime(file.storage_missing_detected_at) : "无"}</dd>
            </dl>
            <div className="flex items-center gap-2 text-[11px] text-muted-foreground">
              <span>所有者编号</span>
              <CopyableId value={file.owner_user_id} className="text-[11px]" />
            </div>
          </section>

          <section className="space-y-2">
            <div className="file-detail-section-title">引用统计</div>
            {loadingRefs ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : refs ? (
              <div className="flex flex-wrap gap-3 text-xs" data-testid="file-maintenance-refs">
                <span>技能 <strong>{refs.skill_count}</strong></span>
                <span>对话 <strong>{refs.chat_count}</strong></span>
                <span>分析 <strong>{refs.review_count}</strong></span>
                <span>文档知识 <strong>{refs.document_knowledge_count ?? 0}</strong></span>
              </div>
            ) : (
              <span className="text-xs text-muted-foreground">引用统计加载失败</span>
            )}
          </section>

          {showIndexDiagnostics || canReprocess || canMineruRebuild ? (
            <section className="space-y-2">
              <div className="file-detail-section-title">维护操作</div>
              <div className="flex flex-col gap-2">
                {showIndexDiagnostics ? (
                  <Button variant="outline" size="sm" className="w-full" data-testid="document-index-diagnostics-action" onClick={onOpenIndexDiagnostics}>
                    索引诊断
                  </Button>
                ) : null}
                {canReprocess ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button variant="outline" size="sm" className="w-full" disabled={actionLoading === "reprocess"}>
                        {actionLoading === "reprocess" ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}
                        重新解析并重建索引
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>确定重新解析并重建索引？</AlertDialogTitle>
                        <AlertDialogDescription>
                          将重新解析这份文件并重建资料库通用索引，不影响文档知识的原文处理结果。
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={onReprocess}>确定</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : null}
                {canMineruRebuild ? (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button variant="outline" size="sm" className="w-full" disabled={actionLoading === "mineru-rebuild"}>
                        {actionLoading === "mineru-rebuild" ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}
                        使用 MinerU 精确重建
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>使用 MinerU 精确重建资料库索引？</AlertDialogTitle>
                        <AlertDialogDescription>
                          将以 MinerU 精确解析（表格优先）创建新的解析版本。只有结构化内容、页覆盖和投影校验全部通过后，才会切换为当前可检索版本；现有可用版本不会被提前替换。
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={onMineruRebuild}>确定重建</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                ) : null}
              </div>
            </section>
          ) : null}
        </div>
      </SheetContent>
    </Sheet>
  );
}
