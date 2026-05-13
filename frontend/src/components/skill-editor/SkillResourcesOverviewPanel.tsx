"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import type { ComponentProps, ComponentType } from "react";
import {
  BookOpenText,
  Database,
  FileText,
  FolderArchive,
  Loader2,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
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
import { cn } from "@/lib/utils";
import { getSkillResources } from "@/lib/api";
import type {
  SkillResourceAction,
  SkillResourceGroup,
  SkillResourceItem,
  SkillResourcesResponse,
} from "@/lib/api";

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

function GroupRows({
  group,
  compact,
}: {
  group: SkillResourceGroup;
  compact?: boolean;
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
          {shownItems.map((item, index) => {
            const readAction = item.actions?.read;
            const title = itemTitle(group.kind, item);
            const metaItems = itemMeta(group.kind, item);
            return (
              <div key={String(item.resource_id || `${group.kind}-${index}`)} className="grid gap-3 px-4 py-3 sm:grid-cols-[minmax(0,1fr)_auto]">
                <div className="min-w-0">
                  <div className="truncate text-sm font-medium text-foreground" title={title}>
                    {title}
                  </div>
                  {metaItems.length > 0 ? (
                    <div className="mt-1 flex flex-wrap gap-x-2 gap-y-1 text-xs text-muted-foreground">
                      {metaItems.map((part) => (
                        <span key={part}>{part}</span>
                      ))}
                    </div>
                  ) : null}
                </div>
                {readAction ? (
                  <div className="flex items-start justify-end">
                    <Badge variant={stateVariant(readAction.state)} className="text-[10px]">
                      {stateLabel(readAction.state)}
                    </Badge>
                  </div>
                ) : null}
              </div>
            );
          })}
          {hiddenCount > 0 ? (
            <div className="px-4 py-2 text-xs text-muted-foreground">
              还有 {hiddenCount} 项未展开展示。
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
            <div className={cn("grid gap-3", compact ? "xl:grid-cols-1" : "xl:grid-cols-3")}>
              {resources.groups.map((group) => (
                <GroupRows key={group.kind} group={group} compact={compact} />
              ))}
            </div>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

export default SkillResourcesOverviewPanel;
