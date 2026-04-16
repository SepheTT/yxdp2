"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiRequestError,
  type ImportResult,
  type MarketListing,
  type SkillEntry,
  type SkillSource,
  importFromGitHub,
  importRepoShortcutFromUrl,
  listGitHubSkills,
  listGitHubSources,
  listMarketListings,
  parseImportUrl,
} from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Sheet,
  SheetContent,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { AlertCircle, AlertTriangle, Info, Loader2 } from "lucide-react";
import { toast } from "sonner";
import SkillPreviewModal from "./SkillPreviewModal";

type Props = {
  open: boolean;
  onClose: () => void;
  onImportSuccess: () => void;
};

export default function SkillRepoImportPanel({ open, onClose, onImportSuccess }: Props) {
  // State
  const [sources, setSources] = useState<SkillSource[]>([]);
  const [selectedSourceId, setSelectedSourceId] = useState<string>("");
  const [skills, setSkills] = useState<SkillEntry[]>([]);
  const [existingListings, setExistingListings] = useState<MarketListing[]>([]);
  const [loadingSources, setLoadingSources] = useState(false);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [search, setSearch] = useState("");
  const [urlInput, setUrlInput] = useState("");
  const [importingUrl, setImportingUrl] = useState(false);
  const [importingPath, setImportingPath] = useState<string | null>(null);
  const [lastImportResult, setLastImportResult] = useState<ImportResult | null>(null);
  const [featureDisabled, setFeatureDisabled] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [rateLimited, setRateLimited] = useState(false);

  // Preview modal
  const [previewSourceId, setPreviewSourceId] = useState<string>("");
  const [previewSkillPath, setPreviewSkillPath] = useState<string>("");
  const [previewOpen, setPreviewOpen] = useState(false);

  const loadSourcesAndListings = useCallback(async () => {
    if (!open) return;

    setLoadingSources(true);
    setFeatureDisabled(false);
    setError(null);

    try {
      const data = await listGitHubSources();
      setSources(data);
      const builtin = data.find((s) => s.builtin);
      setSelectedSourceId((prev) => {
        if (prev && data.some((source) => source.source_id === prev)) {
          return prev;
        }
        return builtin?.source_id || data[0]?.source_id || "";
      });
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 404) {
        setFeatureDisabled(true);
        setSources([]);
        setSkills([]);
        setSelectedSourceId("");
      } else {
        setError(err instanceof Error ? err.message : "加载技能源失败");
      }
    } finally {
      setLoadingSources(false);
    }

    listMarketListings({ include_all: true })
      .then(setExistingListings)
      .catch(() => {});
  }, [open]);

  const loadSkillsForSource = useCallback(async (sourceId: string) => {
    if (!open || !sourceId) return;

    setLoadingSkills(true);
    setError(null);
    setRateLimited(false);

    try {
      const data = await listGitHubSkills(sourceId);
      setSkills([...data].sort((a, b) => a.skill_path.localeCompare(b.skill_path)));
    } catch (err) {
      if (err instanceof ApiRequestError && (err.status === 403 || err.status === 429)) {
        setRateLimited(true);
      } else {
        setError(err instanceof Error ? err.message : "加载技能列表失败");
      }
    } finally {
      setLoadingSkills(false);
    }
  }, [open]);

  // Load sources when drawer opens
  useEffect(() => {
    void loadSourcesAndListings();
  }, [loadSourcesAndListings]);

  // Load skills when source changes
  useEffect(() => {
    if (!selectedSourceId) return;
    void loadSkillsForSource(selectedSourceId);
  }, [selectedSourceId, loadSkillsForSource]);

  // Filtered list
  const filteredSkills = useMemo(() => {
    if (!search.trim()) return skills;
    const q = search.trim().toLowerCase();
    return skills.filter(
      (s) => s.skill_path.toLowerCase().includes(q) || s.name.toLowerCase().includes(q)
    );
  }, [skills, search]);

  // Import handler (quick import, no preview)
  const handleQuickImport = useCallback(
    async (entry: SkillEntry) => {
      setImportingPath(entry.skill_path);
      try {
        const result = await importFromGitHub(
          { source_id: selectedSourceId, skill_path: entry.skill_path, auto_publish: false },
        );
        setLastImportResult(result);
        showImportResult(result);
        listMarketListings({ include_all: true })
          .then(setExistingListings)
          .catch(() => {});
        onImportSuccess();
      } catch (err) {
        toast.error(err instanceof Error ? err.message : "导入失败");
      } finally {
        setImportingPath(null);
      }
    },
    [selectedSourceId, existingListings, onImportSuccess]
  );

  // URL import handler
  const handleUrlImport = useCallback(async () => {
    const url = urlInput.trim();
    if (!url) return;

    // Pre-validate URL format before making API call
    const parsed = parseImportUrl(url, sources);
    if (!parsed) {
      toast.error("不支持的 URL 格式，请输入 ClawHub 或 GitHub 仓库技能链接");
      return;
    }

    setImportingUrl(true);
    try {
      const result = await importRepoShortcutFromUrl(url, sources);
      setLastImportResult(result);
      showImportResult(result);
      setUrlInput("");
      listMarketListings({ include_all: true })
        .then(setExistingListings)
        .catch(() => {});
      onImportSuccess();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "URL 导入失败");
    } finally {
      setImportingUrl(false);
    }
  }, [urlInput, sources, existingListings, onImportSuccess]);

  // Show import result with new/update distinction and partial success warnings
  function showImportResult(result: ImportResult) {
    const isUpdate = existingListings.some((l) => l.listing_id === result.listing_id);
    const verb = isUpdate ? "已更新" : "已导入";
    const packageSuffix = result.package_id ? ` · package ${result.package_id.slice(0, 8)}…` : "";

    if (result.post_commit_error) {
      toast.warning(`${verb}技能${packageSuffix}，但 bundle/runtime 尚未就绪：${result.post_commit_error}`);
    } else if (result.auto_publish_failed) {
      toast.warning(
        `${verb}技能${packageSuffix}，但未自动发布${result.auto_publish_failure_reason ? `：${result.auto_publish_failure_reason}` : ""}`
      );
    } else {
      toast.success(`${verb}技能 ${result.source_path}（${result.runtime_mode}）${packageSuffix}`);
    }

    // Show missing sandbox dependency warning (applies to all import paths)
    if (result.missing_dependencies?.length) {
      toast.warning(
        `沙箱缺失依赖：${result.missing_dependencies.join(", ")}。请前往「沙箱环境」页面添加后重建镜像。`,
        { duration: 8000 },
      );
    }
  }

  return (
    <Sheet open={open} onOpenChange={(isOpen) => { if (!isOpen) onClose(); }}>
      <SheetContent className="w-[560px] sm:max-w-[560px] overflow-y-auto" side="right">
        <SheetHeader>
          <SheetTitle>从技能仓库导入</SheetTitle>
        </SheetHeader>

        <div className="mt-4">
          {featureDisabled ? (
            <Alert className="border-info-border bg-info-bg text-info-fg">
              <Info className="h-4 w-4" />
              <AlertDescription>
                <p className="font-medium">技能市场功能未启用</p>
                <p className="text-sm">后端未配置 FEATURE_SKILL_MARKET=true，仓库导入不可用。</p>
              </AlertDescription>
            </Alert>
          ) : (
            <div className="flex flex-col gap-4">
              {/* Source selector */}
              <div>
                <div className="mb-2 font-medium text-sm">技能源</div>
                {loadingSources ? (
                  <Skeleton className="h-9 w-full" />
                ) : (
                  <Select
                    value={selectedSourceId || undefined}
                    onValueChange={setSelectedSourceId}
                  >
                    <SelectTrigger className="w-full">
                      <SelectValue placeholder="选择技能源" />
                    </SelectTrigger>
                    <SelectContent>
                      {sources.map((s) => (
                        <SelectItem key={s.source_id} value={s.source_id}>
                          {s.label || `${s.owner}/${s.repo}`}{s.builtin ? "（内置）" : ""}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                )}
              </div>

              {/* URL quick import */}
              <div>
                <div className="mb-2 text-muted-foreground text-xs">
                  或粘贴 URL 直接导入
                </div>
                <div className="flex">
                  <Input
                    placeholder="https://clawhub.ai/owner/skill 或 GitHub 仓库技能链接"
                    value={urlInput}
                    onChange={(e) => setUrlInput(e.target.value)}
                    onKeyDown={(e) => { if (e.key === "Enter") void handleUrlImport(); }}
                    className="rounded-r-none"
                  />
                  <Button
                    disabled={importingUrl}
                    onClick={() => void handleUrlImport()}
                    className="rounded-l-none"
                  >
                    {importingUrl && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                    导入
                  </Button>
                </div>
              </div>

              {/* Search */}
              <Input
                placeholder="搜索 skill 路径或 slug..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />

              {/* Error states */}
              {error && (
                <Alert variant="destructive">
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription className="flex items-center justify-between">
                    <span>{error}</span>
                    <div className="flex items-center gap-2">
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => {
                          setError(null);
                          void loadSourcesAndListings();
                          if (selectedSourceId) {
                            void loadSkillsForSource(selectedSourceId);
                          }
                        }}
                      >
                        重试
                      </Button>
                      <button
                        className="text-sm underline"
                        onClick={() => setError(null)}
                      >
                        关闭
                      </button>
                    </div>
                  </AlertDescription>
                </Alert>
              )}
              {rateLimited && (
                <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>
                    <p className="font-medium">GitHub API 请求频率超限</p>
                    <p className="text-sm">请在 .env 中配置 GITHUB_TOKEN 以提高配额（5000 次/小时）</p>
                  </AlertDescription>
                </Alert>
              )}

              {lastImportResult ? (
                <Alert className="border-success-border bg-success-bg/60 text-foreground">
                  <Info className="h-4 w-4" />
                  <AlertDescription className="space-y-2">
                    <div className="font-medium">
                      最近一次导入：{lastImportResult.source_path}
                    </div>
                    <div className="flex flex-wrap gap-2 text-xs">
                      <Badge variant="secondary">{lastImportResult.runtime_mode}</Badge>
                      <Badge variant="outline">{lastImportResult.pack_format}</Badge>
                      {lastImportResult.package_id ? (
                        <Badge variant="outline" className="font-mono">
                          {lastImportResult.package_id}
                        </Badge>
                      ) : null}
                    </div>
                    <div className="flex flex-wrap gap-3 text-xs">
                      {lastImportResult.package_id ? (
                        <Link
                          href={`/skill-packages/${lastImportResult.package_id}`}
                          className="text-info-fg hover:underline"
                        >
                          查看 Package
                        </Link>
                      ) : null}
                      <Link
                        href="/admin-market"
                        className="text-info-fg hover:underline"
                      >
                        查看 Listing 管理
                      </Link>
                      <Link
                        href={`/skills/${lastImportResult.skill_id}/edit`}
                        className="text-info-fg hover:underline"
                      >
                        打开 Skill
                      </Link>
                    </div>
                  </AlertDescription>
                </Alert>
              ) : null}

              {/* Skill list */}
              {loadingSkills ? (
                <div className="flex flex-col gap-3">
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-full" />
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-4 w-5/6" />
                  </div>
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-full" />
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-4 w-5/6" />
                  </div>
                  <div className="space-y-2">
                    <Skeleton className="h-4 w-full" />
                    <Skeleton className="h-4 w-3/4" />
                    <Skeleton className="h-4 w-5/6" />
                  </div>
                </div>
              ) : filteredSkills.length === 0 && !error && !rateLimited ? (
                <div className="text-center py-8 text-muted-foreground">
                  {skills.length === 0 ? "该源暂无可用技能" : "无匹配结果"}
                </div>
              ) : (
                <div className="flex flex-col gap-2">
                  {filteredSkills.map((entry) => (
                    <SkillCard
                      key={entry.skill_path}
                      entry={entry}
                      importing={importingPath === entry.skill_path}
                      onPreview={() => {
                        setPreviewSourceId(selectedSourceId);
                        setPreviewSkillPath(entry.skill_path);
                        setPreviewOpen(true);
                      }}
                      onImport={() => handleQuickImport(entry)}
                    />
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Preview modal */}
        <SkillPreviewModal
          open={previewOpen}
          sourceId={previewSourceId}
          skillPath={previewSkillPath}
          existingListings={existingListings}
          onClose={() => setPreviewOpen(false)}
          onImportSuccess={() => {
            onImportSuccess();
            // Refresh existing listings for subsequent new/update detection
            listMarketListings({ include_all: true })
              .then(setExistingListings)
              .catch(() => {});
          }}
        />
      </SheetContent>
    </Sheet>
  );
}

// Individual skill card in the list
function SkillCard({
  entry,
  importing,
  onPreview,
  onImport,
}: {
  entry: SkillEntry;
  importing: boolean;
  onPreview: () => void;
  onImport: () => void;
}) {
  const bundleTags: string[] = [];
  if (entry.has_scripts) bundleTags.push("scripts");
  if (entry.has_references) bundleTags.push("references");
  if (entry.has_assets) bundleTags.push("assets");

  return (
    <div className="border rounded-lg px-4 py-3 flex justify-between items-center">
      <div className="flex-1 min-w-0">
        <div className="flex items-center gap-2">
          <span className="text-[15px] font-medium">
            {entry.is_bundle ? "\u{1F4E6}" : "\u{1F4C4}"} {entry.name}
          </span>
          {entry.is_bundle && (
            <Badge variant="info">
              Bundle
            </Badge>
          )}
        </div>
        <div className="text-muted-foreground text-xs mt-0.5">{entry.skill_path}</div>
        <div className="text-muted-foreground/60 text-xs mt-0.5">
          {entry.is_bundle ? "Bundle" : "单文件"} · {entry.file_count} file
          {entry.file_count > 1 ? "s" : ""}
          {bundleTags.length > 0 && ` · ${bundleTags.join(" · ")}`}
        </div>
      </div>
      <div className="flex gap-2 items-center">
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              <Button size="sm" variant="outline" onClick={onPreview}>
                预览
              </Button>
            </TooltipTrigger>
            <TooltipContent>查看详情和兼容性</TooltipContent>
          </Tooltip>
        </TooltipProvider>
        <Button size="sm" disabled={importing} onClick={onImport}>
          {importing && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
          导入
        </Button>
      </div>
    </div>
  );
}
