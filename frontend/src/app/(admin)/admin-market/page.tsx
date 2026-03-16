"use client";

import { useEffect, useState } from "react";
import {
  ApiRequestError,
  CreateListingPayload,
  MarketListing,
  SkillItem,
  createMarketListing,
  listMarketListings,
  listSkills,
  publishListing,
  refreshListing,
  revalidateListing,
  unpublishListing,
  updateMarketListing,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";

const ADMIN_TOKEN_KEY = "admin_token";

function getAdminToken(): string {
  if (typeof window !== "undefined") {
    return localStorage.getItem(ADMIN_TOKEN_KEY) ?? "";
  }
  return "";
}

const TRUST_BADGE_CLASSES: Record<string, string> = {
  official: "bg-green-100 text-green-700",
  community: "bg-blue-100 text-blue-700",
  untrusted: "",
};

const STATUS_BADGE_CLASSES: Record<string, string> = {
  published: "bg-green-100 text-green-700",
  draft: "bg-orange-100 text-orange-700",
  archived: "",
};

export default function AdminMarketPage(): JSX.Element {
  const [listings, setListings] = useState<MarketListing[]>([]);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [tokenInput, setTokenInput] = useState(getAdminToken);
  const [tokenSaved, setTokenSaved] = useState(!!getAdminToken().trim());

  // Create form state
  const [formSkillId, setFormSkillId] = useState("");
  const [formDisplayName, setFormDisplayName] = useState("");
  const [formDescription, setFormDescription] = useState("");
  const [formTrustLevel, setFormTrustLevel] = useState("untrusted");
  const [formTags, setFormTags] = useState("");

  function resetForm() {
    setFormSkillId("");
    setFormDisplayName("");
    setFormDescription("");
    setFormTrustLevel("untrusted");
    setFormTags("");
  }

  function saveToken(): void {
    const token = tokenInput.trim();
    if (!token) {
      toast.error("请输入有效的管理员 Token");
      return;
    }
    if (typeof window !== "undefined") {
      localStorage.setItem(ADMIN_TOKEN_KEY, token);
    }
    setTokenInput(token);
    setTokenSaved(true);
    toast.success("Token 已保存");
    void loadListings();
  }

  useEffect(() => {
    void loadListings();
    void loadSkills();
  }, []);

  async function loadListings(): Promise<void> {
    setLoading(true);
    try {
      const token = getAdminToken();
      if (!token) {
        setListings([]);
        return;
      }
      const result = await listMarketListings({ include_all: true }, token);
      setListings(result);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载 listings 失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadSkills(): Promise<void> {
    try {
      const result = await listSkills();
      setSkills(result);
    } catch {
      // ignore
    }
  }

  async function handleCreate(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!formSkillId) {
      toast.error("请选择 Skill");
      return;
    }
    setCreating(true);
    try {
      const token = getAdminToken();
      const payload: CreateListingPayload = {
        skill_id: formSkillId,
        display_name: formDisplayName || undefined,
        display_description: formDescription || undefined,
        trust_level: formTrustLevel as "official" | "community" | "untrusted",
        tags: formTags
          ? formTags.split(",").map((t) => t.trim()).filter(Boolean)
          : [],
      };
      await createMarketListing(payload, token);
      toast.success("Listing 已创建");
      setModalOpen(false);
      resetForm();
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "创建失败");
    } finally {
      setCreating(false);
    }
  }

  async function handleStatusChange(
    listingId: string,
    newStatus: "published" | "archived"
  ): Promise<void> {
    try {
      const token = getAdminToken();
      await updateMarketListing(listingId, { status: newStatus }, token);
      toast.success(`状态已更新为 ${newStatus}`);
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新失败");
    }
  }

  // GitHub listing governance
  async function handleGitHubPublish(listingId: string, versionId?: string): Promise<void> {
    try {
      const token = getAdminToken();
      await publishListing(listingId, token, versionId ? { version_id: versionId } : undefined);
      toast.success("已发布到市场");
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "发布失败");
    }
  }

  async function handleGitHubUnpublish(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      await unpublishListing(listingId, token);
      toast.success("已取消发布（下线）");
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "取消发布失败");
    }
  }

  function showRefreshMessage(result: { source_ref?: string; post_commit_error?: string }): void {
    if (result.post_commit_error) {
      toast.warning(`已拉取候选版本，但尚未就绪：${result.post_commit_error}`);
      return;
    }
    toast.success(`已拉取候选版本 ${result.source_ref?.slice(0, 7)}，发布后生效`);
  }

  async function handleRefresh(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      const result = await refreshListing(listingId, token);
      showRefreshMessage(result);
      await loadListings();
    } catch (error) {
      if (error instanceof ApiRequestError && error.error_code === "runtime_upgrade_required") {
        const confirmed = window.confirm(
          "需要升级运行模式\n\n该技能新版本需要升级到 deep_agent 运行模式，是否确认升级？"
        );
        if (confirmed) {
          try {
            const token = getAdminToken();
            const result = await refreshListing(listingId, token, {
              runtime_mode: "deep_agent",
            });
            showRefreshMessage(result);
            await loadListings();
          } catch (err) {
            toast.error(err instanceof Error ? err.message : "刷新失败");
          }
        }
      } else {
        toast.error(error instanceof Error ? error.message : "刷新失败");
      }
    }
  }

  async function handleRevalidate(listingId: string): Promise<void> {
    try {
      const token = getAdminToken();
      const result = await revalidateListing(listingId, token);
      if (result.runtime_status === "ready") {
        toast.success("Runtime 校验通过");
      } else {
        toast.warning(
          `Runtime 状态：${result.runtime_status}${result.runtime_error_text ? ` — ${result.runtime_error_text}` : ""}`
        );
      }
      await loadListings();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "校验失败");
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "Listing 管理" }]} />
      <Main>
        {!tokenSaved && (
          <div className="mb-4 p-4 bg-amber-50 border border-amber-200 rounded-md">
            <div className="flex gap-2 items-center">
              <span className="text-sm">请输入管理员 Token：</span>
              <Input
                type="password"
                value={tokenInput}
                onChange={(e) => setTokenInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter") saveToken(); }}
                className="w-64"
                placeholder="ADMIN_TOKEN"
              />
              <Button onClick={saveToken}>保存</Button>
            </div>
          </div>
        )}
        <div className="flex gap-2 items-center mb-4">
          <h2 className="text-xl font-semibold m-0">Listing 管理</h2>
          <Button onClick={() => setModalOpen(true)}>创建 Listing</Button>
          {tokenSaved && (
            <Button size="sm" variant="outline" onClick={() => setTokenSaved(false)}>
              修改 Token
            </Button>
          )}
        </div>

        {loading ? (
          <div className="space-y-3">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-10 w-full" />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>名称</TableHead>
                  <TableHead>状态</TableHead>
                  <TableHead>信任级别</TableHead>
                  <TableHead>标签</TableHead>
                  <TableHead className="w-20">来源</TableHead>
                  <TableHead>安装数</TableHead>
                  <TableHead className="w-[280px]">操作</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {listings.map((record) => {
                  const isGitHub = record.source_type === "github";
                  const hasCandidateVersion = Boolean(
                    isGitHub &&
                    record.latest_imported_version_id &&
                    record.latest_imported_version_id !== record.version_id
                  );
                  return (
                    <TableRow key={record.listing_id}>
                      <TableCell>
                        {record.display_name || record.skill_name || record.skill_id}
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant="secondary"
                          className={STATUS_BADGE_CLASSES[record.status] ?? ""}
                        >
                          {record.status}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant="secondary"
                          className={TRUST_BADGE_CLASSES[record.trust_level] ?? ""}
                        >
                          {record.trust_level}
                        </Badge>
                      </TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {(record.tags ?? []).map((t) => (
                            <Badge key={t} variant="secondary">{t}</Badge>
                          ))}
                        </div>
                      </TableCell>
                      <TableCell>
                        <Badge
                          variant="secondary"
                          className={record.source_type === "github" ? "bg-purple-100 text-purple-700" : ""}
                        >
                          {record.source_type}
                        </Badge>
                      </TableCell>
                      <TableCell>{record.install_count}</TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-1">
                          {/* Publish / Unpublish */}
                          {record.status === "draft" && (
                            <Button
                              size="sm"
                              onClick={() =>
                                isGitHub
                                  ? handleGitHubPublish(record.listing_id)
                                  : handleStatusChange(record.listing_id, "published")
                              }
                            >
                              发布
                            </Button>
                          )}
                          {record.status === "published" && hasCandidateVersion && (
                            <Button
                              size="sm"
                              onClick={() =>
                                handleGitHubPublish(
                                  record.listing_id,
                                  record.latest_imported_version_id ?? undefined
                                )
                              }
                            >
                              发布候选
                            </Button>
                          )}
                          {record.status === "published" && (
                            <Button
                              size="sm"
                              variant="destructive"
                              onClick={() =>
                                isGitHub
                                  ? handleGitHubUnpublish(record.listing_id)
                                  : handleStatusChange(record.listing_id, "archived")
                              }
                            >
                              {isGitHub ? "下线" : "归档"}
                            </Button>
                          )}
                          {/* GitHub-specific actions */}
                          {isGitHub && (
                            <>
                              <Button size="sm" variant="outline" onClick={() => handleRefresh(record.listing_id)}>
                                刷新
                              </Button>
                              <Button size="sm" variant="outline" onClick={() => handleRevalidate(record.listing_id)}>
                                校验
                              </Button>
                            </>
                          )}
                          {/* Candidate version indicator */}
                          {hasCandidateVersion && (
                            <Badge variant="secondary" className="bg-orange-100 text-orange-700">
                              有候选版本
                            </Badge>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
                {listings.length === 0 && (
                  <TableRow>
                    <TableCell colSpan={7} className="text-center py-8 text-muted-foreground">
                      暂无数据
                    </TableCell>
                  </TableRow>
                )}
              </TableBody>
            </Table>
          </div>
        )}

        <Dialog open={modalOpen} onOpenChange={setModalOpen}>
          <DialogContent>
            <DialogHeader>
              <DialogTitle>创建 Listing</DialogTitle>
            </DialogHeader>
            <form onSubmit={handleCreate} className="flex flex-col gap-4">
              <div>
                <label className="text-sm font-medium mb-1.5 block">选择 Skill</label>
                <Select value={formSkillId} onValueChange={setFormSkillId}>
                  <SelectTrigger>
                    <SelectValue placeholder="选择一个 Skill" />
                  </SelectTrigger>
                  <SelectContent>
                    {skills.map((s) => (
                      <SelectItem key={s.skill_id} value={s.skill_id}>
                        {s.skill_name} ({s.skill_code})
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="text-sm font-medium mb-1.5 block">展示名称</label>
                <Input
                  placeholder="留空则使用 Skill 名称"
                  value={formDisplayName}
                  onChange={(e) => setFormDisplayName(e.target.value)}
                />
              </div>
              <div>
                <label className="text-sm font-medium mb-1.5 block">描述</label>
                <Textarea
                  rows={3}
                  value={formDescription}
                  onChange={(e) => setFormDescription(e.target.value)}
                />
              </div>
              <div>
                <label className="text-sm font-medium mb-1.5 block">信任级别</label>
                <Select value={formTrustLevel} onValueChange={setFormTrustLevel}>
                  <SelectTrigger>
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="untrusted">untrusted</SelectItem>
                    <SelectItem value="community">community</SelectItem>
                    <SelectItem value="official">official</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              <div>
                <label className="text-sm font-medium mb-1.5 block">标签（逗号分隔）</label>
                <Input
                  placeholder="如：脑卒中,用药审查"
                  value={formTags}
                  onChange={(e) => setFormTags(e.target.value)}
                />
              </div>
              <Button type="submit" disabled={creating}>
                {creating && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                创建
              </Button>
            </form>
          </DialogContent>
        </Dialog>
      </Main>
    </>
  );
}
