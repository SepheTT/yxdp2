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
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

const TRUST_BADGE_CLASSES: Record<string, string> = {
  official: "bg-green-100 text-green-700",
  community: "bg-blue-100 text-blue-700",
  untrusted: "",
};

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
    return (
      <Card key={item.listing_id}>
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle className="text-base">{item.display_name || item.skill_name}</CardTitle>
          <Badge
            variant="secondary"
            className={TRUST_BADGE_CLASSES[item.trust_level] ?? ""}
          >
            {item.trust_level}
          </Badge>
        </CardHeader>
        <CardContent>
          <p className="text-sm">{item.display_description || "暂无描述"}</p>
          <div className="flex flex-wrap gap-1 mt-2">
            {(item.tags ?? []).map((t) => (
              <Badge key={t} variant="secondary">{t}</Badge>
            ))}
          </div>
          <div className="mt-2 text-muted-foreground text-xs">
            安装次数: {item.install_count ?? 0}
          </div>
          <div className="flex justify-end gap-2 mt-3">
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
    return (
      <Card key={item.install_id}>
        <CardHeader className="flex-row items-center justify-between">
          <CardTitle className="text-base">{item.display_name || item.skill_name}</CardTitle>
          <Badge
            variant="secondary"
            className={TRUST_BADGE_CLASSES[item.trust_level ?? "untrusted"] ?? ""}
          >
            {item.trust_level}
          </Badge>
        </CardHeader>
        <CardContent>
          <p className="text-sm">{item.display_description || "暂无描述"}</p>
          <div className="flex flex-wrap gap-1 mt-2">
            {(item.tags ?? []).map((t) => (
              <Badge key={t} variant="secondary">{t}</Badge>
            ))}
          </div>
          <div className="mt-2 text-muted-foreground text-xs">
            安装时间: {item.installed_at}
          </div>
          <div className="flex justify-end gap-2 mt-3">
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
      <Main>
        <Tabs defaultValue="browse">
          <TabsList>
            <TabsTrigger value="browse">市场浏览</TabsTrigger>
            <TabsTrigger value="installed">我的已安装</TabsTrigger>
          </TabsList>

          <TabsContent value="browse">
            <div className="flex gap-2 items-center mb-4">
              <Input
                placeholder="搜索技能..."
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") void loadListings(); }}
                className="w-[200px]"
              />
              <Input
                placeholder="标签过滤"
                value={tag}
                onChange={(e) => setTag(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") void loadListings(); }}
                className="w-[150px]"
              />
              <Button variant="outline" disabled={loading} onClick={() => void loadListings()}>
                {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                搜索
              </Button>
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {listings.map(renderListingCard)}
            </div>
            {!loading && listings.length === 0 && (
              <div className="text-center py-10 text-muted-foreground">
                暂无已发布的技能
              </div>
            )}
          </TabsContent>

          <TabsContent value="installed">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
              {installs.map(renderInstallCard)}
            </div>
            {installs.length === 0 && (
              <div className="text-center py-10 text-muted-foreground">
                尚未安装任何技能
              </div>
            )}
          </TabsContent>
        </Tabs>
      </Main>
    </>
  );
}
