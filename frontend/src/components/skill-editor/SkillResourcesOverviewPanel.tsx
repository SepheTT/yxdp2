"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { ComponentProps, ComponentType } from "react";
import {
  BookOpenText,
  Database,
  Eye,
  FileText,
  FolderArchive,
  Loader2,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";
import { getLibraryFile, getSkillResources, readSkillPackageFile } from "@/lib/api";
import type {
  LibraryFile,
  SkillPackageFile,
  SkillResourceAction,
  SkillResourceGroup,
  SkillResourceItem,
  SkillResourcesResponse,
} from "@/lib/api";
import { LibraryFilePreviewDialog } from "@/components/library/LibraryFilePreviewDialog";

type SkillResourcesOverviewPanelProps = {
  skillId: string;
  className?: string;
  compact?: boolean;
  title?: string;
  description?: string;
};

type GroupMeta = {
  label: string;
  description: string;
  icon: ComponentType<{ className?: string }>;
};

type BadgeVariant = ComponentProps<typeof Badge>["variant"];

const GROUP_META: Record<string, GroupMeta> = {
  kb_document: {
    label: "KB 文档",
    description: "已绑定或可读取的知识库文档。",
    icon: BookOpenText,
  },
  package_file: {
    label: "Package 文件",
    description: "随 portable package 提供的只读资源文件。",
    icon: FolderArchive,
  },
  rule_asset: {
    label: "规则资产",
    description: "当前版本引用的结构化规则资产。",
    icon: ScrollText,
  },
};

const ACTION_LABELS: Record<string, string> = {
  read: "读取",
  bind: "绑定",
  preview: "预览",
  edit: "编辑",
};

const STATE_LABELS: Record<string, string> = {
  ready: "可用",
  empty: "暂无",
  disabled: "禁用",
  blocked: "阻塞",
};

const REASON_LABELS: Record<string, string> = {
  feature_disabled: "功能未开启",
  permission_denied: "权限不足",
  index_not_ready: "索引未就绪",
  package_missing: "未绑定 package",
  package_empty: "package 无文件",
  package_not_visible: "package 不可见",
  bundle_missing: "bundle 路径不存在",
  bundle_empty: "bundle 尚未创建",
  read_only_resource: "只读资源",
  rule_asset_missing: "规则资产缺失",
  rule_not_published: "规则未发布",
  source_file_missing: "原始文件未关联",
};

function stateLabel(state: string | undefined | null): string {
  const normalized = String(state || "").trim();
  return STATE_LABELS[normalized] || normalized || "未知";
}

function reasonLabel(reasonCode: string | undefined | null): string | null {
  const normalized = String(reasonCode || "").trim();
  if (!normalized) return null;
  return REASON_LABELS[normalized] || normalized;
}

function stateVariant(state: string | undefined | null): BadgeVariant {
  if (state === "ready") return "success";
  if (state === "blocked") return "danger";
  if (state === "disabled") return "warning";
  return "secondary";
}

function valueText(value: unknown, fallback = "-"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function formatBytes(value: unknown): string {
  const bytes = typeof value === "number" ? value : Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function itemTitle(kind: string, item: SkillResourceItem): string {
  if (kind === "kb_document") {
    return valueText(item.title || item.resource_id, "未命名文档");
  }
  if (kind === "package_file") {
    return valueText(item.path || item.filename || item.resource_id, "未命名文件");
  }
  if (kind === "rule_asset") {
    return valueText(item.rule_name || item.rule_code || item.rule_id || item.resource_id, "未命名规则");
  }
  return valueText(item.resource_id, "资源");
}

function itemMeta(kind: string, item: SkillResourceItem): string[] {
  if (kind === "kb_document") {
    return [
      valueText(item.doc_type, ""),
      valueText(item.version_label, ""),
      item.index_status ? `索引 ${valueText(item.index_status)}` : "",
      item.binding_role ? `角色 ${valueText(item.binding_role)}` : "",
      item.enabled === false ? "已停用" : "",
    ].filter(Boolean);
  }
  if (kind === "package_file") {
    return [
      valueText(item.directory, ""),
      valueText(item.extension, ""),
      formatBytes(item.size_bytes),
    ].filter(Boolean);
  }
  if (kind === "rule_asset") {
    return [
      valueText(item.collection_name, ""),
      valueText(item.capability_type, ""),
      item.status ? `状态 ${valueText(item.status)}` : "",
      item.scope ? `范围 ${valueText(item.scope)}` : "",
    ].filter(Boolean);
  }
  return [];
}

function actionSummary(actions: Record<string, SkillResourceAction> | undefined): Array<[string, SkillResourceAction]> {
  if (!actions) return [];
  return Object.entries(actions).sort(([left], [right]) => left.localeCompare(right));
}

function itemIdentity(kind: string, item: SkillResourceItem, title: string): string | null {
  const candidates = [
    kind === "package_file" ? item.path : null,
    kind === "rule_asset" ? item.rule_id : null,
    kind === "kb_document" ? item.resource_id : null,
    item.resource_id,
  ];
  for (const candidate of candidates) {
    const value = valueText(candidate, "");
    if (value && value !== title) return value;
  }
  return null;
}

function resourceString(item: SkillResourceItem, key: string): string {
  return String(item[key] ?? "").trim();
}

function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? {}, null, 2);
  } catch {
    return String(value ?? "");
  }
}

function canPreviewResource(groupKind: string, item: SkillResourceItem): boolean {
  if (item.actions?.preview?.state !== "ready") return false;
  if (groupKind === "kb_document") return Boolean(resourceString(item, "file_id"));
  if (groupKind === "package_file") {
    return Boolean(resourceString(item, "package_id") && resourceString(item, "path"));
  }
  if (groupKind === "rule_asset") return Boolean(resourceString(item, "rule_id"));
  return false;
}

function ResourcePreviewButton({
  disabled,
  onClick,
  label = "预览文件",
}: {
  disabled?: boolean;
  onClick: () => void;
  label?: string;
}) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="h-7 w-7 shrink-0 p-0"
          disabled={disabled}
          aria-label={label}
          onClick={onClick}
        >
          <Eye className="h-3.5 w-3.5" />
        </Button>
      </TooltipTrigger>
      <TooltipContent side="top">{label}</TooltipContent>
    </Tooltip>
  );
}

function ResourceItemRow({
  groupKind,
  item,
  index,
  detailed = false,
  onPreviewItem,
}: {
  groupKind: string;
  item: SkillResourceItem;
  index: number;
  detailed?: boolean;
  onPreviewItem?: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const readAction = item.actions?.read;
  const title = itemTitle(groupKind, item);
  const metaItems = itemMeta(groupKind, item);
  const identity = itemIdentity(groupKind, item, title);
  const previewable = canPreviewResource(groupKind, item);
  const actions = actionSummary(item.actions).filter(
    ([name]) => !(detailed && (name === "read" || (previewable && name === "preview"))),
  );

  return (
    <div className="grid gap-3 px-4 py-3 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="min-w-0">
        <div className={cn("text-sm font-medium text-foreground", detailed ? "break-words" : "truncate")} title={title}>
          {title}
        </div>
        {identity ? (
          <div className="mt-1 break-all font-mono text-[11px] leading-4 text-muted-foreground">
            {identity}
          </div>
        ) : null}
        {metaItems.length > 0 ? (
          <div className="mt-1 flex flex-wrap gap-x-2 gap-y-1 text-xs text-muted-foreground">
            {metaItems.map((part) => (
              <span key={`${index}-${part}`}>{part}</span>
            ))}
          </div>
        ) : null}
        {detailed && actions.length > 0 ? (
          <div className="mt-2 flex flex-wrap gap-1.5">
            {actions.map(([name, action]) => {
              const actionReason = reasonLabel(action.reason_code);
              return (
                <Badge
                  key={name}
                  variant={stateVariant(action.state)}
                  className="text-[10px]"
                  title={action.message || actionReason || undefined}
                >
                  {ACTION_LABELS[name] || name}: {stateLabel(action.state)}
                </Badge>
              );
            })}
          </div>
        ) : null}
      </div>
      {readAction || previewable ? (
        <div className="flex items-start justify-end gap-1.5">
          {previewable && onPreviewItem ? (
            <ResourcePreviewButton
              label={
                groupKind === "kb_document"
                  ? "预览原始文档"
                  : groupKind === "rule_asset"
                    ? "预览规则资产"
                    : "预览随包文件"
              }
              onClick={() => onPreviewItem(groupKind, item)}
            />
          ) : null}
          {readAction ? (
            <Badge variant={stateVariant(readAction.state)} className="text-[10px]">
              {stateLabel(readAction.state)}
            </Badge>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function ResourcesGroupDialog({
  group,
  open,
  onOpenChange,
  onPreviewItem,
}: {
  group: SkillResourceGroup | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onPreviewItem: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const [lastGroup, setLastGroup] = useState<SkillResourceGroup | null>(group);

  useEffect(() => {
    if (group) setLastGroup(group);
  }, [group]);

  const renderedGroup = group || lastGroup;
  if (!renderedGroup) return null;
  const meta = GROUP_META[renderedGroup.kind] || {
    label: renderedGroup.kind,
    description: "Skill resource group.",
    icon: Database,
  };
  const reason = reasonLabel(renderedGroup.reason_code);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1120px]">
        <DialogHeader>
          <DialogTitle className="text-base">{meta.label}</DialogTitle>
          <DialogDescription>
            {renderedGroup.message || reason || meta.description} 共 {renderedGroup.count} 项。
          </DialogDescription>
        </DialogHeader>
        <div className="min-h-0 flex-1 overflow-auto rounded-md border border-border-faint">
          {renderedGroup.items.length === 0 ? (
            <div className="px-4 py-6 text-sm text-muted-foreground">该分组暂无可展示资源。</div>
          ) : (
            <div className="divide-y divide-border-faint">
              {renderedGroup.items.map((item, index) => (
                <ResourceItemRow
                  key={String(item.resource_id || `${renderedGroup.kind}-${index}`)}
                  groupKind={renderedGroup.kind}
                  item={item}
                  index={index}
                  detailed
                  onPreviewItem={onPreviewItem}
                />
              ))}
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function GroupRows({
  group,
  compact,
  onOpenAll,
  onPreviewItem,
}: {
  group: SkillResourceGroup;
  compact?: boolean;
  onOpenAll: (group: SkillResourceGroup) => void;
  onPreviewItem: (groupKind: string, item: SkillResourceItem) => void;
}) {
  const meta = GROUP_META[group.kind] || {
    label: group.kind,
    description: "Skill resource group.",
    icon: Database,
  };
  const Icon = meta.icon;
  const maxItems = compact ? 3 : 5;
  const shownItems = group.items.slice(0, maxItems);
  const hiddenCount = Math.max(0, group.items.length - shownItems.length);
  const reason = reasonLabel(group.reason_code);

  return (
    <section className="rounded-md border border-border-faint bg-background">
      <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border-faint px-4 py-3">
        <div className="flex min-w-0 gap-3">
          <div className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-md bg-secondary">
            <Icon className="h-4 w-4 text-muted-foreground" />
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-sm font-medium text-foreground">{meta.label}</h3>
              <Badge variant="secondary" className="text-[10px]">
                {group.count} 项
              </Badge>
              <Badge variant={stateVariant(group.state)} className="text-[10px]">
                {stateLabel(group.state)}
              </Badge>
            </div>
            <p className="mt-1 text-xs leading-5 text-muted-foreground">
              {group.message || reason || meta.description}
            </p>
          </div>
        </div>
        <div className="flex flex-wrap justify-end gap-1.5">
          {group.items.length > 0 ? (
            <Button size="sm" variant="outline" className="h-7 px-2 text-xs" onClick={() => onOpenAll(group)}>
              查看全部
            </Button>
          ) : null}
          {actionSummary(group.actions).map(([name, action]) => {
            const actionReason = reasonLabel(action.reason_code);
            return (
              <Badge key={name} variant={stateVariant(action.state)} className="text-[10px]" title={action.message || actionReason || undefined}>
                {ACTION_LABELS[name] || name}: {stateLabel(action.state)}
              </Badge>
            );
          })}
        </div>
      </div>

      {shownItems.length === 0 ? (
        <div className="px-4 py-4 text-sm text-muted-foreground">
          该分组暂无可展示资源。
        </div>
      ) : (
        <div className="divide-y divide-border-faint">
          {shownItems.map((item, index) => (
            <ResourceItemRow
              key={String(item.resource_id || `${group.kind}-${index}`)}
              groupKind={group.kind}
              item={item}
              index={index}
              onPreviewItem={onPreviewItem}
            />
          ))}
          {hiddenCount > 0 ? (
            <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs text-muted-foreground">
              <span>当前预览 {shownItems.length} 项，另有 {hiddenCount} 项可查看。</span>
              <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => onOpenAll(group)}>
                查看全部 {group.count} 项
              </Button>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}

export function SkillResourcesOverviewPanel({
  skillId,
  className,
  compact = false,
  title = "统一资源视图",
  description = "只读汇总当前 Skill 的 KB、package 文件与规则资产。",
}: SkillResourcesOverviewPanelProps) {
  const [resources, setResources] = useState<SkillResourcesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selectedGroup, setSelectedGroup] = useState<SkillResourceGroup | null>(null);
  const [packageFilePreview, setPackageFilePreview] = useState<(SkillPackageFile & { content: string }) | null>(
    null,
  );
  const [packageFilePreviewLoading, setPackageFilePreviewLoading] = useState(false);
  const [libraryFilePreview, setLibraryFilePreview] = useState<LibraryFile | null>(null);
  const [libraryFilePreviewLoading, setLibraryFilePreviewLoading] = useState(false);
  const [ruleAssetPreview, setRuleAssetPreview] = useState<SkillResourceItem | null>(null);

  const loadResources = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await getSkillResources(skillId);
      setResources(result);
    } catch (err) {
      setResources(null);
      setError(err instanceof Error ? err.message : "读取资源视图失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    void getSkillResources(skillId)
      .then((result) => {
        if (!cancelled) setResources(result);
      })
      .catch((err) => {
        if (!cancelled) {
          setResources(null);
          setError(err instanceof Error ? err.message : "读取资源视图失败");
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [skillId]);

  const handlePreviewItem = useCallback(async (groupKind: string, item: SkillResourceItem) => {
    if (groupKind === "kb_document") {
      const fileId = resourceString(item, "file_id");
      if (!fileId) {
        toast.warning("这条 KB 文档没有关联原始文件，暂时不能预览。");
        return;
      }
      setLibraryFilePreview(null);
      setLibraryFilePreviewLoading(true);
      try {
        const file = await getLibraryFile(fileId);
        setLibraryFilePreview(file);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "加载原始文档预览失败");
      } finally {
        setLibraryFilePreviewLoading(false);
      }
      return;
    }

    if (groupKind === "package_file") {
      const packageId = resourceString(item, "package_id");
      const path = resourceString(item, "path");
      if (!packageId || !path) {
        toast.warning("这条随包文件缺少可读取定位，暂时不能预览。");
        return;
      }
      setPackageFilePreview(null);
      setPackageFilePreviewLoading(true);
      try {
        const file = await readSkillPackageFile(packageId, path);
        setPackageFilePreview(file);
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "读取随包文件失败");
      } finally {
        setPackageFilePreviewLoading(false);
      }
      return;
    }

    if (groupKind === "rule_asset") {
      setRuleAssetPreview(item);
    }
  }, []);

  const totalCount = useMemo(
    () => (resources?.groups || []).reduce((sum, group) => sum + group.count, 0),
    [resources?.groups],
  );

  return (
    <Card className={cn("gap-0 border-border-faint shadow-sm", className)}>
      <CardHeader className="py-3">
        <div className="flex min-w-0 items-start gap-2">
          <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-info-fg" />
          <div className="min-w-0">
            <CardTitle className="text-sm">{title}</CardTitle>
            <CardDescription className="mt-1 leading-5">{description}</CardDescription>
          </div>
        </div>
        <CardAction className="flex items-center gap-2">
          {resources?.version?.version_label ? (
            <Badge variant={resources.version.is_published ? "success" : "secondary"} className="text-[10px]">
              {resources.version.version_label}
            </Badge>
          ) : null}
          <Button size="sm" variant="ghost" className="h-7 px-2 text-xs" onClick={() => void loadResources()} disabled={loading}>
            {loading ? <Loader2 className="mr-1 h-3 w-3 animate-spin" /> : <RefreshCw className="mr-1 h-3 w-3" />}
            刷新
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="space-y-3 py-4">
        {loading ? (
          <div className="flex items-center justify-center py-6 text-sm text-muted-foreground">
            <Loader2 className="mr-2 h-4 w-4 animate-spin" />
            正在读取资源视图...
          </div>
        ) : error ? (
          <div className="flex items-start gap-2 rounded-md border border-danger-border bg-danger-bg px-3 py-3 text-sm text-danger-fg">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <div className="min-w-0">
              <div className="font-medium">资源视图读取失败</div>
              <div className="mt-1 break-words text-xs">{error}</div>
            </div>
          </div>
        ) : resources ? (
          <>
            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
              <Badge variant="outline" className="text-[10px]">
                schema {resources.schema_version}
              </Badge>
              <span>共 {totalCount} 项资源，按分组只读展示。</span>
            </div>
            <div className="grid gap-3">
              {resources.groups.map((group) => (
                <GroupRows
                  key={group.kind}
                  group={group}
                  compact={compact}
                  onOpenAll={setSelectedGroup}
                  onPreviewItem={handlePreviewItem}
                />
              ))}
            </div>
            <ResourcesGroupDialog
              group={selectedGroup}
              open={Boolean(selectedGroup)}
              onOpenChange={(open) => {
                if (!open) setSelectedGroup(null);
              }}
              onPreviewItem={handlePreviewItem}
            />
            <Dialog
              open={Boolean(packageFilePreview) || packageFilePreviewLoading}
              onOpenChange={(open) => {
                if (!open) {
                  setPackageFilePreview(null);
                  setPackageFilePreviewLoading(false);
                }
              }}
            >
              <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1100px]">
                <DialogHeader>
                  <DialogTitle className="break-all text-base">{packageFilePreview?.path || "随包文件"}</DialogTitle>
                  <DialogDescription>
                    {packageFilePreview
                      ? `${valueText(packageFilePreview.directory, "root")} · ${formatBytes(packageFilePreview.size_bytes)}`
                      : "正在读取随包文件内容。"}
                  </DialogDescription>
                </DialogHeader>
                {packageFilePreviewLoading && !packageFilePreview ? (
                  <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
                    <Loader2 className="h-4 w-4 animate-spin" />
                    正在读取文件内容...
                  </div>
                ) : (
                  <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words rounded-md bg-secondary p-4 font-mono text-xs leading-5">
                    {packageFilePreview?.content || ""}
                  </pre>
                )}
              </DialogContent>
            </Dialog>
            <LibraryFilePreviewDialog
              open={Boolean(libraryFilePreview) || libraryFilePreviewLoading}
              onOpenChange={(open) => {
                if (!open) {
                  setLibraryFilePreview(null);
                  setLibraryFilePreviewLoading(false);
                }
              }}
              file={libraryFilePreview}
            />
            <Dialog
              open={Boolean(ruleAssetPreview)}
              onOpenChange={(open) => {
                if (!open) setRuleAssetPreview(null);
              }}
            >
              <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1120px]">
                <DialogHeader>
                  <DialogTitle className="break-all text-base">
                    {ruleAssetPreview ? itemTitle("rule_asset", ruleAssetPreview) : "规则资产"}
                  </DialogTitle>
                  <DialogDescription>
                    {ruleAssetPreview
                      ? `${valueText(ruleAssetPreview.collection_name, "规则集")} · ${valueText(ruleAssetPreview.rule_id)}`
                      : "结构化规则卡预览。"}
                  </DialogDescription>
                </DialogHeader>
                {ruleAssetPreview ? (
                  <div className="min-h-0 flex-1 space-y-4 overflow-auto pr-1">
                    <div className="grid gap-2 text-xs sm:grid-cols-2 lg:grid-cols-4">
                      {[
                        ["规则编码", valueText(ruleAssetPreview.rule_code)],
                        ["严重程度", valueText(ruleAssetPreview.severity)],
                        ["能力类型", valueText(ruleAssetPreview.capability_type)],
                        ["范围", valueText(ruleAssetPreview.scope)],
                        ["状态", valueText(ruleAssetPreview.status)],
                        ["规则集", valueText(ruleAssetPreview.collection_name)],
                      ].map(([label, value]) => (
                        <div key={label} className="rounded-md border border-border-faint bg-background px-3 py-2">
                          <div className="text-muted-foreground">{label}</div>
                          <div className="mt-1 break-words font-medium text-foreground">{value}</div>
                        </div>
                      ))}
                    </div>
                    <pre className="min-h-[360px] overflow-auto whitespace-pre-wrap break-words rounded-md bg-secondary p-4 font-mono text-xs leading-5">
                      {formatJson(ruleAssetPreview.rule_card_json)}
                    </pre>
                  </div>
                ) : null}
              </DialogContent>
            </Dialog>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default SkillResourcesOverviewPanel;
