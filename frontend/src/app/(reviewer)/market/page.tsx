"use client";

import { useEffect, useRef, useState } from "react";
import {
  MarketListing,
  SkillInstall,
  getFeatureFlags,
  installMarketSkill,
  listMarketListings,
  listMyInstalls,
  uninstallMarketSkill,
} from "@/lib/api";
import { getSkillEntryShellLabel } from "@/lib/skill-launch";
import { capabilityInputLine, capabilityOutputLine, capabilityUseLine } from "@/lib/skill-card-copy";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Clock3, Download, Loader2, Search, Store, WandSparkles } from "lucide-react";
import { toast } from "sonner";

const TRUST_BADGE_VARIANT: Record<string, "success" | "info" | "secondary"> = {
  official: "success",
  community: "info",
  untrusted: "secondary",
};

function buildMarketSearchKey(keyword: string, tag: string): string {
  return JSON.stringify({
    keyword: keyword.trim(),
    tag: tag.trim(),
  });
}

function formatCardTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function skillCategoryLabel(value?: string | null): string | null {
  const raw = String(value ?? "").trim();
  if (!raw) return null;
  const labels: Record<string, string> = {
    drug: "用药审查",
    disease: "专病管理",
    general: "通用任务",
  };
  return labels[raw] ?? raw;
}

function trustLevelLabel(value?: string | null): string {
  const raw = String(value ?? "").trim();
  const labels: Record<string, string> = {
    official: "官方",
    community: "社区",
    untrusted: "未认证",
  };
  return labels[raw] ?? (raw || "未认证");
}

function HeroMetricCard({
  label,
  value,
  tone = "default",
}: {
  label: string;
  value: string | number;
  tone?: "default" | "success";
}) {
  return (
    <div
      className={[
        "flex min-h-[38px] items-center justify-between gap-2 rounded-sm border px-2 py-1 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : "border-faint bg-surface",
      ].join(" ")}
    >
      <div className="min-w-0 text-badge text-muted-foreground">{label}</div>
      <div className="shrink-0 text-[13px] font-semibold text-foreground">{value}</div>
    </div>
  );
}

function ListingCard({
  item,
  installed,
  installDisabled = false,
  onInstall,
}: {
  item: MarketListing;
  installed: boolean;
  installDisabled?: boolean;
  onInstall: (listingId: string) => void;
}) {
  const categoryLabel = skillCategoryLabel(item.skill_category);
  const modeLabel = getSkillEntryShellLabel(item.preferred_entry_shell ?? null, item.launch_contract);
  const trustLabel = trustLevelLabel(item.trust_level);
  const secondaryLine = String(item.display_description || item.skill_code || item.skill_name || "暂无说明").trim();
  const useLine = capabilityUseLine(item);
  const inputLine = capabilityInputLine(item);
  const outputLine = capabilityOutputLine(item);

  return (
    <Card className="group h-full min-h-[168px] gap-0 overflow-hidden rounded-md border border-border bg-surface shadow-sm transition-colors hover:border-loud hover:bg-surface-raised">
      <CardHeader className="border-b-0 px-3.5 pt-3.5 pb-1">
        <div className="min-w-0">
          <div className="flex items-start justify-between gap-2.5">
            <CardTitle className="line-clamp-2 text-[14px] font-semibold leading-5 text-foreground">
              {item.display_name || item.skill_name}
            </CardTitle>
            <Badge variant={TRUST_BADGE_VARIANT[item.trust_level] ?? "secondary"} className="h-5 shrink-0 px-2 text-[10px]">
              {trustLabel}
            </Badge>
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted-foreground">{useLine || secondaryLine}</p>
        </div>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-2 px-3.5 pb-3.5 pt-0">
        <div className="flex flex-wrap gap-1">
          {categoryLabel ? (
            <Badge variant="secondary" className="h-5 px-2 text-[10px]">
              {categoryLabel}
            </Badge>
          ) : null}
          {modeLabel ? (
            <Badge variant="outline" className="h-5 px-2 text-[10px]">
              {modeLabel}
            </Badge>
          ) : null}
        </div>
        <div className="space-y-0.5 text-[10px] leading-4 text-muted-foreground">
          <div className="line-clamp-1">{inputLine}</div>
          <div className="line-clamp-1">{outputLine}</div>
        </div>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Download className="size-3 shrink-0" />
            <span className="truncate">{item.install_count ?? 0} 安装</span>
            {item.published_at ? (
              <>
                <Clock3 className="ml-1 size-3 shrink-0" />
                <span className="truncate">{formatCardTime(item.published_at)}</span>
              </>
            ) : null}
          </div>
          <Button
            size="sm"
            className="h-7 px-2.5 text-[11px]"
            variant={installed ? "outline" : "default"}
            disabled={installed || installDisabled}
            onClick={() => onInstall(item.listing_id)}
          >
            {installed ? "已安装" : "安装"}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function InstalledCard({
  item,
  onUninstall,
}: {
  item: SkillInstall;
  onUninstall: (installId: string) => void;
}) {
  const categoryLabel = skillCategoryLabel(item.skill_category);
  const modeLabel = getSkillEntryShellLabel(item.preferred_entry_shell ?? null, item.launch_contract);
  const trustLabel = trustLevelLabel(item.trust_level);
  const secondaryLine = String(item.display_description || item.skill_code || item.skill_name || "暂无说明").trim();
  const useLine = capabilityUseLine(item);
  const inputLine = capabilityInputLine(item);
  const outputLine = capabilityOutputLine(item);

  return (
    <Card className="group h-full min-h-[168px] gap-0 overflow-hidden rounded-md border border-border bg-surface shadow-sm transition-colors hover:border-loud hover:bg-surface-raised">
      <CardHeader className="border-b-0 px-3.5 pt-3.5 pb-1">
        <div className="min-w-0">
          <div className="flex items-start justify-between gap-2.5">
            <CardTitle className="line-clamp-2 text-[14px] font-semibold leading-5 text-foreground">
              {item.display_name || item.skill_name}
            </CardTitle>
            <Badge
              variant={TRUST_BADGE_VARIANT[item.trust_level ?? "untrusted"] ?? "secondary"}
              className="h-5 shrink-0 px-2 text-[10px]"
            >
              {trustLabel}
            </Badge>
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted-foreground">{useLine || secondaryLine}</p>
        </div>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-2 px-3.5 pb-3.5 pt-0">
        <div className="flex flex-wrap gap-1">
          {categoryLabel ? (
            <Badge variant="secondary" className="h-5 px-2 text-[10px]">
              {categoryLabel}
            </Badge>
          ) : null}
          {modeLabel ? (
            <Badge variant="outline" className="h-5 px-2 text-[10px]">
              {modeLabel}
            </Badge>
          ) : null}
        </div>
        <div className="space-y-0.5 text-[10px] leading-4 text-muted-foreground">
          <div className="line-clamp-1">{inputLine}</div>
          <div className="line-clamp-1">{outputLine}</div>
        </div>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span className="truncate">安装于 {formatCardTime(item.installed_at)}</span>
          </div>
          <Button
            variant="outline"
            size="sm"
            className="h-7 px-2.5 text-[11px]"
            onClick={() => onUninstall(item.install_id)}
          >
            卸载
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export default function MarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [tag, setTag] = useState("");
  const [installsLoading, setInstallsLoading] = useState(false);
  const [installsError, setInstallsError] = useState<string | null>(null);
  const [installedIds, setInstalledIds] = useState<Set<string>>(new Set());
  const [marketEnabled, setMarketEnabled] = useState<boolean | null>(null);
  const lastLoadedListingsKeyRef = useRef<string | null>(null);
  const hasLoadedListingsRef = useRef(false);

  useEffect(() => {
    let cancelled = false;
    void getFeatureFlags()
      .then((flags) => {
        if (cancelled) return;
        setMarketEnabled(Boolean(flags.skill_market));
        if (flags.skill_market) {
          void loadListings();
          void loadInstalls();
        }
      })
      .catch(() => {
        if (!cancelled) setMarketEnabled(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function loadListings(options?: { skipIfUnchanged?: boolean }): Promise<void> {
    const normalizedKeyword = keyword.trim();
    const normalizedTag = tag.trim();
    const filterKey = buildMarketSearchKey(normalizedKeyword, normalizedTag);
    if (
      options?.skipIfUnchanged &&
      hasLoadedListingsRef.current &&
      lastLoadedListingsKeyRef.current === filterKey
    ) {
      return;
    }

    setLoading(true);
    try {
      const result = await listMarketListings({
        keyword: normalizedKeyword || undefined,
        tag: normalizedTag || undefined,
      });
      setListings(result);
      lastLoadedListingsKeyRef.current = filterKey;
      hasLoadedListingsRef.current = true;
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载市场列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadInstalls(): Promise<void> {
    setInstallsLoading(true);
    setInstallsError(null);
    try {
      const result = await listMyInstalls();
      setInstalls(result);
      const idSet = new Set(result.map((i) => i.listing_id));
      setInstalledIds(idSet);
    } catch {
      setInstallsError("加载已安装能力列表失败，请重试");
    } finally {
      setInstallsLoading(false);
    }
  }

  async function handleInstall(listingId: string): Promise<void> {
    try {
      await installMarketSkill(listingId);
      toast.success("安装成功");
      await Promise.all([loadListings(), loadInstalls()]);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "安装失败");
    }
  }

  async function handleUninstall(installId: string): Promise<void> {
    try {
      await uninstallMarketSkill(installId);
      toast.success("已卸载");
      await Promise.all([loadListings(), loadInstalls()]);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "卸载失败");
    }
  }

  if (marketEnabled === null) {
    return (
      <>
        <Header breadcrumbs={[{ label: "能力广场" }]} />
        <Main>
          <EmptyState
            icon={<Loader2 className="animate-spin" />}
            title="正在检查能力广场"
            description="正在读取后端功能开关，确认该入口是否可用。"
          />
        </Main>
      </>
    );
  }

  if (!marketEnabled) {
    return (
      <>
        <Header breadcrumbs={[{ label: "能力广场" }]} />
        <Main>
          <EmptyState
            icon={<Store className="h-10 w-10" />}
            title="能力广场未启用"
            description="当前环境暂未开放能力广场，因此这里不会加载或安装能力。"
          />
        </Main>
      </>
    );
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "能力广场" }]} />
      <Main className="space-y-6">
        <section className="overflow-hidden rounded-md border border-border bg-surface shadow-sm">
          <div className="border-b border-faint bg-surface-raised px-[20px] py-[16px]">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <h1 className="text-page-title text-foreground">能力广场</h1>
              </div>

              <div className="grid gap-1.5 sm:grid-cols-2 xl:grid-cols-4 xl:min-w-[608px]">
                <HeroMetricCard label="广场能力" value={listings.length} />
                <HeroMetricCard label="我的安装" value={installsLoading ? "加载中" : installsError ? "加载失败" : installs.length} />
                <HeroMetricCard label="标签筛选" value={tag || "全部"} />
                <HeroMetricCard label="操作方式" value="安装" tone="success" />
              </div>
            </div>
          </div>

          <div className="bg-surface px-[20px] py-[16px]">
            {installsError && (
              <div role="alert" className="mb-3 flex items-center gap-3 text-sm text-danger-fg">
                <span>{installsError}</span>
                <Button variant="outline" size="sm" onClick={() => void loadInstalls()}>重试加载已安装能力</Button>
              </div>
            )}
            <Tabs defaultValue="browse" className="space-y-3.5">
              <TabsList className="gap-3">
                <TabsTrigger value="browse">市场浏览</TabsTrigger>
                <TabsTrigger value="installed">我的已安装</TabsTrigger>
              </TabsList>

              <TabsContent value="browse" className="space-y-5">
                <ListToolbar
                  className="rounded-md border border-faint bg-surface-raised px-4 py-4"
                  actions={(
                    <Button variant="outline" disabled={loading} onClick={() => void loadListings({ skipIfUnchanged: true })}>
                      {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Search className="mr-2 h-4 w-4" />}
                      搜索
                    </Button>
                  )}
                >
                  <div className="min-w-[220px] flex-1 space-y-1.5">
                    <div className="text-badge font-medium text-muted-foreground">关键词</div>
                    <Input
                      placeholder="搜索能力名称或用途..."
                      value={keyword}
                      onChange={(e) => setKeyword(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") void loadListings({ skipIfUnchanged: true }); }}
                    />
                  </div>
                  <div className="min-w-[180px] space-y-1.5">
                    <div className="text-badge font-medium text-muted-foreground">标签</div>
                    <Input
                      placeholder="标签过滤"
                      value={tag}
                      onChange={(e) => setTag(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") void loadListings({ skipIfUnchanged: true }); }}
                    />
                  </div>
                </ListToolbar>

                {loading ? (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {Array.from({ length: 6 }).map((_, index) => (
                      <div key={index} className="h-36 rounded-md border border-faint bg-surface-subtle" />
                    ))}
                  </div>
                ) : listings.length > 0 ? (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {listings.map((item) => (
                      <ListingCard
                        key={item.listing_id}
                        item={item}
                        installed={installedIds.has(item.listing_id)}
                        installDisabled={installsLoading || !!installsError}
                        onInstall={handleInstall}
                      />
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    icon={<Store className="h-10 w-10" />}
                    title="暂无已发布能力"
                    description="可以稍后重试，或者调整关键词和标签筛选。"
                  />
                )}
              </TabsContent>

              <TabsContent value="installed">
                {installsLoading ? (
                  <p role="status" className="text-sm text-muted-foreground">正在加载已安装能力…</p>
                ) : installsError ? null : installs.length > 0 ? (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {installs.map((item) => (
                      <InstalledCard key={item.install_id} item={item} onUninstall={handleUninstall} />
                    ))}
                  </div>
                ) : (
                  <EmptyState
                    icon={<WandSparkles className="h-10 w-10" />}
                    title="尚未安装任何能力"
                    description="在能力广场挑选一个合适的能力安装后，这里就会显示你的安装记录。"
                  />
                )}
              </TabsContent>
            </Tabs>
          </div>
        </section>
      </Main>
    </>
  );
}
