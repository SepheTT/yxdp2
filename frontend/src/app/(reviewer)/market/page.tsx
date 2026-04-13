"use client";

import { useEffect, useState } from "react";
import {
  MarketListing,
  SkillInstall,
  installMarketSkill,
  listMarketListings,
  listMyInstalls,
  uninstallMarketSkill,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { ListToolbar } from "@/components/shared/ListToolbar";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { Clock3, Download, Loader2, Search, Store, Tag, WandSparkles } from "lucide-react";
import { toast } from "sonner";

const DESC_TRUNCATE_LEN = 60;

function formatTime(value?: string | null): string {
  if (!value) return "-";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function DescriptionText({ text }: { text?: string | null }) {
  if (!text) return <p className="text-caption-light italic text-muted-foreground/60">暂无描述</p>;
  if (text.length <= DESC_TRUNCATE_LEN) {
    return <p className="text-caption-light leading-relaxed text-muted-foreground">{text}</p>;
  }
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <p className="text-caption-light leading-relaxed text-muted-foreground cursor-default">
          {text.slice(0, DESC_TRUNCATE_LEN)}…
        </p>
      </TooltipTrigger>
      <TooltipContent
        side="top"
        className="max-w-sm whitespace-pre-wrap bg-popover text-popover-foreground border border-border shadow-lg text-caption-light leading-relaxed px-4 py-3"
      >
        {text}
      </TooltipContent>
    </Tooltip>
  );
}

const TRUST_BADGE_VARIANT: Record<string, "success" | "info" | "secondary"> = {
  official: "success",
  community: "info",
  untrusted: "secondary",
};

function canonicalBadges(item: {
  skill_kind?: string | null;
  domain_engine?: string | null;
  runtime_adapter?: string | null;
  capability_family?: string | null;
}): string[] {
  return [
    item.skill_kind ? `kind:${item.skill_kind}` : null,
    item.domain_engine ? `domain:${item.domain_engine}` : null,
    item.runtime_adapter ? `runtime:${item.runtime_adapter}` : null,
    item.capability_family ? `family:${item.capability_family}` : null,
  ].filter((value): value is string => Boolean(value));
}

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim().toLowerCase();
  if (!value) {
    return null;
  }
  switch (value) {
    case "github":
      return "pkg:GitHub";
    case "upload_file":
      return "pkg:上传文件";
    case "studio":
      return "pkg:Studio";
    case "api":
      return "pkg:API";
    default:
      return `pkg:${sourceType}`;
  }
}

export default function MarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState("");
  const [tag, setTag] = useState("");
  const [installedIds, setInstalledIds] = useState<Set<string>>(new Set());
  const [installMap, setInstallMap] = useState<Map<string, string>>(new Map());

  useEffect(() => {
    void loadListings();
    void loadInstalls();
  }, []);

  async function loadListings(): Promise<void> {
    setLoading(true);
    try {
      const result = await listMarketListings({
        keyword: keyword || undefined,
        tag: tag || undefined,
      });
      setListings(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载市场列表失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadInstalls(): Promise<void> {
    try {
      const result = await listMyInstalls();
      setInstalls(result);
      const idSet = new Set(result.map((i) => i.listing_id));
      const idMap = new Map(result.map((i) => [i.listing_id, i.install_id]));
      setInstalledIds(idSet);
      setInstallMap(idMap);
    } catch {
      // Silently ignore — installs tab may just be empty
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

  function renderListingCard(item: MarketListing) {
    const installed = installedIds.has(item.listing_id);
    const installId = installMap.get(item.listing_id);
    const metadataBadges = canonicalBadges(item);
    return (
      <Card key={item.listing_id} className="gap-0 overflow-hidden rounded-[12px] border border-border shadow-sm transition-shadow hover:shadow">
        <CardHeader className="pb-2">
          <div className="flex items-start justify-between gap-2">
            <CardTitle className="text-caption font-semibold leading-snug truncate">
              {item.display_name || item.skill_name}
            </CardTitle>
            <Badge
              variant={TRUST_BADGE_VARIANT[item.trust_level] ?? "secondary"}
              className="shrink-0"
            >
              {item.trust_level}
            </Badge>
          </div>
          {item.skill_code && (
            <p className="text-badge text-muted-foreground truncate">{item.skill_code}</p>
          )}
        </CardHeader>
        <CardContent className="space-y-3 pt-0">
          <DescriptionText text={item.display_description} />

          {metadataBadges.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {metadataBadges.map((badge) => (
                <Badge key={badge} variant="outline">
                  {badge}
                </Badge>
              ))}
              {item.launch_contract?.mode ? (
                <Badge variant="outline">launch:{item.launch_contract.mode}</Badge>
              ) : null}
              {packageSourceLabel(item.package_source_type) ? (
                <Badge variant="outline">{packageSourceLabel(item.package_source_type)}</Badge>
              ) : null}
              {item.package_pack_format ? (
                <Badge variant="outline">{item.package_pack_format}</Badge>
              ) : null}
            </div>
          ) : null}

          {(item.package_source_repo || item.package_source_path) ? (
            <div className="text-badge text-muted-foreground">
              {[item.package_source_repo, item.package_source_path]
                .filter((value): value is string => Boolean(String(value ?? "").trim()))
                .join(" / ")}
            </div>
          ) : null}

          {(item.tags ?? []).length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {item.tags.map((t) => (
                <Badge key={t} variant="secondary">
                  <Tag className="mr-1 size-2.5" />
                  {t}
                </Badge>
              ))}
            </div>
          )}

          <div className="flex items-center gap-3 text-badge text-muted-foreground">
            <span className="inline-flex items-center gap-1">
              <Download className="size-3" />
              {item.install_count ?? 0} 次安装
            </span>
            {item.published_at && (
              <span className="inline-flex items-center gap-1">
                <Clock3 className="size-3" />
                {formatTime(item.published_at)}
              </span>
            )}
          </div>

          <div className="flex justify-end border-t border-faint pt-3">
            {installed ? (
              <Button
                variant="destructive"
                size="sm"
                onClick={() => installId && handleUninstall(installId)}
              >
                卸载
              </Button>
            ) : (
              <Button
                size="sm"
                onClick={() => handleInstall(item.listing_id)}
              >
                安装
              </Button>
            )}
          </div>
        </CardContent>
      </Card>
    );
  }

  function renderInstallCard(item: SkillInstall) {
    const metadataBadges = canonicalBadges(item);
    return (
      <Card key={item.install_id} className="gap-0 overflow-hidden rounded-[12px] border border-border shadow-sm transition-shadow hover:shadow">
        <CardHeader className="pb-2">
          <div className="flex items-start justify-between gap-2">
            <CardTitle className="text-caption font-semibold leading-snug truncate">
              {item.display_name || item.skill_name}
            </CardTitle>
            <Badge
              variant={TRUST_BADGE_VARIANT[item.trust_level ?? "untrusted"] ?? "secondary"}
              className="shrink-0"
            >
              {item.trust_level}
            </Badge>
          </div>
          {item.skill_code && (
            <p className="text-badge text-muted-foreground truncate">{item.skill_code}</p>
          )}
        </CardHeader>
        <CardContent className="space-y-3 pt-0">
          <DescriptionText text={item.display_description} />

          {metadataBadges.length > 0 ? (
            <div className="flex flex-wrap gap-1.5">
              {metadataBadges.map((badge) => (
                <Badge key={badge} variant="outline">
                  {badge}
                </Badge>
              ))}
              {item.launch_contract?.mode ? (
                <Badge variant="outline">launch:{item.launch_contract.mode}</Badge>
              ) : null}
            </div>
          ) : null}

          {(item.tags ?? []).length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {item.tags!.map((t) => (
                <Badge key={t} variant="secondary">
                  <Tag className="mr-1 size-2.5" />
                  {t}
                </Badge>
              ))}
            </div>
          )}

          <div className="flex items-center gap-1.5 text-badge text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span>安装于 {formatTime(item.installed_at)}</span>
          </div>

          <div className="flex justify-end border-t border-faint pt-3">
            <Button
              variant="destructive"
              size="sm"
              onClick={() => handleUninstall(item.install_id)}
            >
              卸载
            </Button>
          </div>
        </CardContent>
      </Card>
    );
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "技能市场" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Marketplace</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">技能市场</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  继续使用现有安装、卸载和列表接口，集中改善浏览体验、筛选布局和已安装视图的层级。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">市场技能 {listings.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">我的安装 {installs.length} 个</Badge>
                {tag ? <Badge variant="warning" className="bg-background/80">标签筛选: {tag}</Badge> : null}
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">市场浏览</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{listings.length}</div>
                <div className="mt-1 text-badge text-muted-foreground">当前筛选结果数量。</div>
              </div>
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">已安装</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{installs.length}</div>
                <div className="mt-1 text-badge text-muted-foreground">可在“我的已安装”页管理。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">操作方式</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">一键安装</div>
                <div className="mt-1 text-badge text-muted-foreground">支持安装、卸载和查看当前技能来源。</div>
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="技能市场"
          description="浏览可安装技能，或者查看自己已经安装的市场技能。"
        >
          <div className="px-6 py-5">
            <Tabs defaultValue="browse" className="space-y-5">
              <TabsList>
                <TabsTrigger value="browse">市场浏览</TabsTrigger>
                <TabsTrigger value="installed">我的已安装</TabsTrigger>
              </TabsList>

              <TabsContent value="browse" className="space-y-5">
                <ListToolbar
                  className="rounded-2xl border border-border-faint bg-secondary px-4 py-4"
                  actions={(
                    <Button variant="outline" disabled={loading} onClick={() => void loadListings()}>
                      {loading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <Search className="mr-2 h-4 w-4" />}
                      搜索
                    </Button>
                  )}
                >
                  <div className="min-w-[220px] flex-1 space-y-1.5">
                    <div className="text-badge font-medium text-muted-foreground">关键词</div>
                    <Input
                      placeholder="搜索技能..."
                      value={keyword}
                      onChange={(e) => setKeyword(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") void loadListings(); }}
                    />
                  </div>
                  <div className="min-w-[180px] space-y-1.5">
                    <div className="text-badge font-medium text-muted-foreground">标签</div>
                    <Input
                      placeholder="标签过滤"
                      value={tag}
                      onChange={(e) => setTag(e.target.value)}
                      onKeyDown={(e) => { if (e.key === "Enter") void loadListings(); }}
                    />
                  </div>
                </ListToolbar>

                {loading ? (
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
                    {Array.from({ length: 6 }).map((_, index) => (
                      <div key={index} className="h-52 rounded-[12px] border border-border-faint bg-secondary" />
                    ))}
                  </div>
                ) : listings.length > 0 ? (
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
                    {listings.map(renderListingCard)}
                  </div>
                ) : (
                  <EmptyState
                    icon={<Store className="h-10 w-10" />}
                    title="暂无已发布技能"
                    description="可以稍后重试，或者调整关键词和标签筛选。"
                  />
                )}
              </TabsContent>

              <TabsContent value="installed">
                {installs.length > 0 ? (
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
                    {installs.map(renderInstallCard)}
                  </div>
                ) : (
                  <EmptyState
                    icon={<WandSparkles className="h-10 w-10" />}
                    title="尚未安装任何技能"
                    description="在市场浏览页挑选一个合适的技能安装后，这里就会显示你的安装记录。"
                  />
                )}
              </TabsContent>
            </Tabs>
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
