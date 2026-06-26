"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  type LaunchContract,
  type SkillItem,
  type SkillInstall,
  type SkillLifecycleImpact,
  listSkills,
  listMyInstalls,
  setSkillVisibility,
  archiveSkill,
  restoreSkill,
  deleteSkill,
  uninstallMarketSkill,
  getSkillLifecycleImpact,
} from "@/lib/api";
import { getSkillEntryShellLabel, getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Share2, Pencil, Play, Sparkles, Clock3, MoreHorizontal, Archive, Trash2, RotateCcw, PackageX } from "lucide-react";
import { toast } from "sonner";
import { capabilityInputLine, capabilityOutputLine, capabilityUseLine } from "@/lib/skill-card-copy";

type LifecycleAction = "archive" | "restore" | "delete" | "uninstall";

interface PendingLifecycleOp {
  action: LifecycleAction;
  skillId: string;
  skillName: string;
  installId?: string;        // only for "uninstall"
  impact?: SkillLifecycleImpact | null;
  loadingImpact: boolean;
}

const CATEGORY_BADGE_VARIANT: Record<string, "info" | "success" | "secondary"> = {
  drug: "info",
  disease: "success",
  general: "secondary",
};

const STATUS_BADGE_VARIANT: Record<string, "success" | "secondary" | "warning"> = {
  published: "success",
  draft: "secondary",
  archived: "warning",
};

const TRUST_BADGE_VARIANT: Record<string, "success" | "info" | "secondary"> = {
  official: "success",
  community: "info",
  untrusted: "secondary",
};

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

function skillStatusLabel(value?: string | null): string {
  const raw = String(value ?? "").trim();
  const labels: Record<string, string> = {
    published: "已发布",
    draft: "草稿",
    archived: "已归档",
  };
  return labels[raw] ?? (raw || "未设置");
}

function trustLevelLabel(value?: string | null): string | null {
  const raw = String(value ?? "").trim();
  if (!raw) return null;
  const labels: Record<string, string> = {
    official: "官方",
    community: "社区",
    untrusted: "未认证",
  };
  return labels[raw] ?? raw;
}

function skillRunReadiness(skill: SkillItem): {
  label: string;
  variant: "success" | "warning" | "secondary";
  detail?: string;
} {
  if (skill.status === "archived") {
    return { label: "已下线", variant: "secondary" };
  }
  if (skill.status !== "published") {
    return { label: "草稿", variant: "secondary" };
  }
  if (skill.can_run === false) {
    return {
      label: "需配置",
      variant: "warning",
      detail: skill.run_block_reason || "运行条件未满足",
    };
  }
  return { label: "可运行", variant: "success" };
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
        "flex min-h-[38px] items-center justify-between gap-2 rounded-md border px-2 py-1 shadow-sm",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{value}</div>
    </div>
  );
}

function SkillCard({
  skill,
  showActions,
  onShare,
  allowRun = false,
  onArchive,
  onRestore,
  onDelete,
}: {
  skill: SkillItem;
  showActions?: boolean;
  onShare?: (skillId: string, shared: boolean) => void;
  allowRun?: boolean;
  onArchive?: (skillId: string, skillName: string) => void;
  onRestore?: (skillId: string, skillName: string) => void;
  onDelete?: (skillId: string, skillName: string) => void;
}) {
  const categoryLabel = skillCategoryLabel(skill.skill_category);
  const modeLabel = getSkillEntryShellLabel(
    skill.preferred_entry_shell ?? null,
    skill.launch_contract ?? skill.default_launch_contract ?? null,
  );
  const statusLabel = skillStatusLabel(skill.status);
  const readiness = skillRunReadiness(skill);
  const useLine = capabilityUseLine(skill);
  const inputLine = capabilityInputLine(skill);
  const outputLine = capabilityOutputLine(skill);

  return (
    <Card className="group h-full min-h-[168px] gap-0 overflow-hidden rounded-[14px] border border-border-faint bg-white/95 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md">
      <CardHeader className="border-b-0 px-3.5 pt-3.5 pb-1">
        <div className="min-w-0">
          <div className="flex items-start justify-between gap-2.5">
            <CardTitle className="line-clamp-2 text-[14px] font-semibold leading-5 text-foreground">
              {skill.skill_name}
            </CardTitle>
            <Badge
              variant={STATUS_BADGE_VARIANT[skill.status] ?? "secondary"}
              className="h-5 shrink-0 px-2 text-[10px]"
            >
              {statusLabel}
            </Badge>
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted-foreground">{useLine}</p>
        </div>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-2 px-3.5 pb-3.5 pt-0">
        <div className="flex flex-wrap gap-1">
          {categoryLabel ? (
            <Badge variant={CATEGORY_BADGE_VARIANT[skill.skill_category] ?? "secondary"} className="h-5 px-2 text-[10px]">
              {categoryLabel}
            </Badge>
          ) : null}
          {modeLabel ? <Badge variant="outline" className="h-5 px-2 text-[10px]">{modeLabel}</Badge> : null}
          <Badge variant={readiness.variant} className="h-5 px-2 text-[10px]">
            {readiness.label}
          </Badge>
        </div>
        {readiness.detail ? (
          <div className="line-clamp-1 text-[10px] text-warning-fg">
            {readiness.detail}
          </div>
        ) : null}
        <div className="space-y-0.5 text-[10px] leading-4 text-muted-foreground">
          <div className="line-clamp-1">{inputLine}</div>
          <div className="line-clamp-1">{outputLine}</div>
        </div>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span className="truncate">更新于 {formatCardTime(skill.updated_at)}</span>
          </div>
          <SkillActionArea
            skillId={skill.skill_id}
            skillName={skill.skill_name}
            preferredEntryShell={skill.preferred_entry_shell}
            launchContract={skill.launch_contract}
            executionProfile={skill.execution_profile}
            allowRun={allowRun && !!skill.can_run}
            archived={skill.status === "archived"}
            editHref={showActions ? `/skills/${skill.skill_id}/edit?returnTo=${encodeURIComponent("/my-skills")}` : undefined}
            shareAction={onShare ? { shared: skill.visibility_scope === "shared", onToggle: onShare } : undefined}
            onArchive={onArchive && skill.status !== "archived" ? () => onArchive(skill.skill_id, skill.skill_name) : undefined}
            onRestore={onRestore && skill.status === "archived" ? () => onRestore(skill.skill_id, skill.skill_name) : undefined}
            onDelete={onDelete ? () => onDelete(skill.skill_id, skill.skill_name) : undefined}
          />
        </div>
      </CardContent>
    </Card>
  );
}

function InstallCard({
  install,
  allowRun = false,
  onUninstall,
}: {
  install: SkillInstall;
  allowRun?: boolean;
  onUninstall?: (installId: string, skillName: string) => void;
}) {
  const categoryLabel = skillCategoryLabel(install.skill_category);
  const modeLabel = getSkillEntryShellLabel(
    install.preferred_entry_shell ?? null,
    install.launch_contract,
  );
  const trustLabel = trustLevelLabel(install.trust_level);
  const secondaryLine = String(
    install.display_description
      || install.skill_code
      || install.skill_name
      || "暂无说明"
  ).trim();
  const useLine = capabilityUseLine(install);
  const inputLine = capabilityInputLine(install);
  const outputLine = capabilityOutputLine(install);

  return (
    <Card className="group h-full min-h-[168px] gap-0 overflow-hidden rounded-[14px] border border-border-faint bg-white/95 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md">
      <CardHeader className="border-b-0 px-3.5 pt-3.5 pb-1">
        <div className="min-w-0">
          <div className="flex items-start justify-between gap-2.5">
            <CardTitle className="line-clamp-2 text-[14px] font-semibold leading-5 text-foreground">
              {install.display_name || install.skill_name}
            </CardTitle>
            {install.skill_status === "archived" ? (
              <Badge variant="warning" className="h-5 shrink-0 px-2 text-[10px]">已下线</Badge>
            ) : (
              <Badge
                variant={TRUST_BADGE_VARIANT[install.trust_level || ""] ?? "secondary"}
                className="h-5 shrink-0 px-2 text-[10px]"
              >
                {trustLabel || "已安装"}
              </Badge>
            )}
          </div>
          <p className="mt-1 line-clamp-2 text-[11px] leading-4 text-muted-foreground">{useLine || secondaryLine}</p>
        </div>
      </CardHeader>
      <CardContent className="flex flex-1 flex-col gap-2 px-3.5 pb-3.5 pt-0">
        <div className="flex flex-wrap gap-1">
          {categoryLabel ? (
            <Badge variant={CATEGORY_BADGE_VARIANT[install.skill_category || ""] ?? "secondary"} className="h-5 px-2 text-[10px]">
              {categoryLabel}
            </Badge>
          ) : null}
          {modeLabel ? <Badge variant="outline" className="h-5 px-2 text-[10px]">{modeLabel}</Badge> : null}
        </div>
        <div className="space-y-0.5 text-[10px] leading-4 text-muted-foreground">
          <div className="line-clamp-1">{inputLine}</div>
          <div className="line-clamp-1">{outputLine}</div>
        </div>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span className="truncate">安装于 {formatCardTime(install.installed_at)}</span>
          </div>
          <SkillActionArea
            skillId={install.installed_skill_id}
            skillName={install.display_name || install.skill_name || "能力"}
            preferredEntryShell={install.preferred_entry_shell}
            launchContract={install.launch_contract}
            executionProfile={install.execution_profile}
            allowRun={allowRun && install.skill_status !== "archived"}
            archived={install.skill_status === "archived"}
            onUninstall={onUninstall ? () => onUninstall(install.install_id, install.display_name || install.skill_name || "能力") : undefined}
          />
        </div>
      </CardContent>
    </Card>
  );
}

function LoadingGrid() {
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
      {Array.from({ length: 6 }).map((_, i) => (
        <Skeleton key={i} className="h-36 w-full rounded-[14px]" />
      ))}
    </div>
  );
}

export default function MySkillsPage(): JSX.Element {
  const { user } = useAuth();
  const userId = user?.user_id;
  const canUsePublicRun = user?.role === "admin" || user?.role === "member";
  const isAdmin = user?.role === "admin";

  const [allSkills, setAllSkills] = useState<SkillItem[]>([]);
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  useEffect(() => {
    void loadAll();
  }, []);

  async function loadAll(): Promise<void> {
    setLoading(true);
    try {
      const [skillsResult, installsResult] = await Promise.all([
        listSkills({ include_run_summary: true }),
        listMyInstalls().catch(() => [] as SkillInstall[]),
      ]);
      setAllSkills(skillsResult);
      setInstalls(installsResult);
      setLoadError(null);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : "加载能力数据失败");
      toast.error("能力列表加载失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleShare(skillId: string, share: boolean): Promise<void> {
    try {
      const newScope = share ? "shared" : "user";
      await setSkillVisibility(skillId, newScope);
      toast.success(share ? "已分享能力" : "已取消分享");
      await loadAll();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    }
  }

  // ─── Lifecycle actions (archive/restore/delete/uninstall) ────────
  const [pendingOp, setPendingOp] = useState<PendingLifecycleOp | null>(null);
  const [executing, setExecuting] = useState(false);

  function requestLifecycleOp(op: Omit<PendingLifecycleOp, "impact" | "loadingImpact">): void {
    // Restore + uninstall don't need impact preview (low-risk, easily reversible);
    // archive + delete pull live impact stats from the server before confirming.
    const needsImpact = op.action === "archive" || op.action === "delete";
    setPendingOp({ ...op, impact: null, loadingImpact: needsImpact });
    if (needsImpact) {
      getSkillLifecycleImpact(op.skillId)
        .then((impact) => {
          setPendingOp((prev) => (prev && prev.skillId === op.skillId
            ? { ...prev, impact, loadingImpact: false }
            : prev));
        })
        .catch((err) => {
          toast.error(err instanceof Error ? err.message : "获取影响面失败");
          setPendingOp((prev) => (prev && prev.skillId === op.skillId
            ? { ...prev, loadingImpact: false }
            : prev));
        });
    }
  }

  async function executePendingOp(): Promise<void> {
    if (!pendingOp) return;
    setExecuting(true);
    try {
      switch (pendingOp.action) {
        case "archive":
          await archiveSkill(pendingOp.skillId);
          toast.success("已归档");
          break;
        case "restore":
          await restoreSkill(pendingOp.skillId);
          toast.success("已恢复");
          break;
        case "delete": {
          // admin can force-cascade past block_reasons; non-admin still hits the gate.
          const blocked = !!(pendingOp.impact && pendingOp.impact.can_delete === false);
          const useForce = isAdmin && blocked;
          await deleteSkill(pendingOp.skillId, useForce ? { force: true } : undefined);
          toast.success(useForce ? "已强制删除（包含历史记录）" : "已删除");
          break;
        }
        case "uninstall":
          if (!pendingOp.installId) throw new Error("缺少安装记录");
          await uninstallMarketSkill(pendingOp.installId);
          toast.success("已卸载");
          break;
      }
      setPendingOp(null);
      await loadAll();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    } finally {
      setExecuting(false);
    }
  }

  const getOwner = (skill: SkillItem) => skill.owner_user_id || skill.updated_by;
  const myCreated = allSkills.filter((skill) => getOwner(skill) === userId);
  const installedSkillIds = new Set(installs.map((i) => i.installed_skill_id));
  const systemSkills = allSkills.filter(
    (skill) =>
      getOwner(skill) !== userId &&
      !installedSkillIds.has(skill.skill_id) &&
      skill.visibility_scope === "system"
  );
  const sharedSkills = allSkills.filter(
    (skill) =>
      getOwner(skill) !== userId &&
      !installedSkillIds.has(skill.skill_id) &&
      skill.visibility_scope === "shared"
  );

  return (
    <>
      <Header breadcrumbs={[{ label: "我的能力" }]} />
      <Main className="space-y-6">
        <section className="overflow-hidden rounded-2xl border border-border-faint shadow-sm">
          <div className="bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <h1 className="text-[23px] font-semibold tracking-tight text-foreground">我的能力</h1>
              </div>

              <div className="grid gap-1.5 sm:grid-cols-2 xl:grid-cols-5 xl:min-w-[760px]">
                <HeroMetricCard label="我创建的" value={myCreated.length} />
                <HeroMetricCard label="已安装" value={installs.length} />
                <HeroMetricCard label="系统能力" value={systemSkills.length} />
                <HeroMetricCard label="共享能力" value={sharedSkills.length} />
                <HeroMetricCard
                  label="运行入口"
                  value={canUsePublicRun ? "开放" : "受限"}
                  tone="success"
                />
              </div>
            </div>
          </div>

          <div className="border-t border-border-faint bg-background px-4 py-2.5">
            <Tabs defaultValue="created" className="space-y-3.5">
              <TabsList className="gap-3">
                <TabsTrigger value="created">
                  我创建的
                  {!loading && myCreated.length > 0 ? (
                    <Badge variant="secondary" className="ml-1.5 h-5 px-1.5">
                      {myCreated.length}
                    </Badge>
                  ) : null}
                </TabsTrigger>
                <TabsTrigger value="installed">
                  已安装
                  {!loading && installs.length > 0 ? (
                    <Badge variant="secondary" className="ml-1.5 h-5 px-1.5">
                      {installs.length}
                    </Badge>
                  ) : null}
                </TabsTrigger>
                <TabsTrigger value="system">系统能力</TabsTrigger>
                <TabsTrigger value="shared">共享能力</TabsTrigger>
              </TabsList>

              {!loading && loadError ? (
                <Alert className="border-warning-border bg-warning-bg/60">
                  <AlertDescription>
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                      <div>
                        <div className="font-medium text-foreground">能力列表加载失败</div>
                        <div className="mt-1 text-sm text-muted-foreground">
                          {loadError}。请稍后重试；这不是“暂无能力”。
                        </div>
                      </div>
                      <Button variant="outline" size="sm" onClick={() => void loadAll()}>
                        重新加载
                      </Button>
                    </div>
                  </AlertDescription>
                </Alert>
              ) : (
                <>
              <TabsContent value="created">
                {loading ? (
                  <LoadingGrid />
                ) : myCreated.length === 0 ? (
                  <EmptyState
                    icon={<Sparkles className="h-10 w-10" />}
                    title="你还没有创建任何能力"
                    description="创建并发布第一个能力后，这里会展示你的私有能力和可分享能力。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {myCreated.map((skill) => (
                      <SkillCard
                        key={skill.skill_id}
                        skill={skill}
                        showActions
                        onShare={handleShare}
                        allowRun={canUsePublicRun}
                        onArchive={(id, name) => requestLifecycleOp({ action: "archive", skillId: id, skillName: name })}
                        onRestore={(id, name) => requestLifecycleOp({ action: "restore", skillId: id, skillName: name })}
                        onDelete={(id, name) => requestLifecycleOp({ action: "delete", skillId: id, skillName: name })}
                      />
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="installed">
                {loading ? (
                  <LoadingGrid />
                ) : installs.length === 0 ? (
                  <EmptyState
                    icon={<Sparkles className="h-10 w-10" />}
                    title="你还没有安装任何能力"
                    description="去能力广场挑选一个合适的能力安装后，这里会自动同步安装记录。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {installs.map((install) => (
                      <InstallCard
                        key={install.install_id}
                        install={install}
                        allowRun={canUsePublicRun}
                        onUninstall={(installId, name) => requestLifecycleOp({
                          action: "uninstall",
                          skillId: install.installed_skill_id,
                          skillName: name,
                          installId,
                        })}
                      />
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="system">
                {loading ? (
                  <LoadingGrid />
                ) : systemSkills.length === 0 ? (
                  <EmptyState
                    icon={<Sparkles className="h-10 w-10" />}
                    title="暂无系统能力"
                    description="系统能力会在这里统一展示，方便直接运行或参考。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {systemSkills.map((skill) => (
                      <SkillCard
                        key={skill.skill_id}
                        skill={skill}
                        allowRun={canUsePublicRun}
                        // admin can manage system-owned skill lifecycle
                        // (backend can_manage_skill_lifecycle already permits this).
                        onArchive={isAdmin ? (id, name) => requestLifecycleOp({ action: "archive", skillId: id, skillName: name }) : undefined}
                        onRestore={isAdmin ? (id, name) => requestLifecycleOp({ action: "restore", skillId: id, skillName: name }) : undefined}
                        onDelete={isAdmin ? (id, name) => requestLifecycleOp({ action: "delete", skillId: id, skillName: name }) : undefined}
                      />
                    ))}
                  </div>
                )}
              </TabsContent>

              <TabsContent value="shared">
                {loading ? (
                  <LoadingGrid />
                ) : sharedSkills.length === 0 ? (
                  <EmptyState
                    icon={<Sparkles className="h-10 w-10" />}
                    title="暂无共享能力"
                    description="其他成员分享出来的能力会集中显示在这里。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {sharedSkills.map((skill) => (
                      <SkillCard
                        key={skill.skill_id}
                        skill={skill}
                        allowRun={canUsePublicRun}
                        // admin can manage shared skills they don't own (lifecycle service permits)
                        onArchive={isAdmin ? (id, name) => requestLifecycleOp({ action: "archive", skillId: id, skillName: name }) : undefined}
                        onRestore={isAdmin ? (id, name) => requestLifecycleOp({ action: "restore", skillId: id, skillName: name }) : undefined}
                        onDelete={isAdmin ? (id, name) => requestLifecycleOp({ action: "delete", skillId: id, skillName: name }) : undefined}
                      />
                    ))}
                  </div>
                )}
              </TabsContent>
                </>
              )}
            </Tabs>
          </div>
        </section>
      </Main>
      <LifecycleConfirmDialog
        op={pendingOp}
        executing={executing}
        isAdmin={isAdmin}
        onCancel={() => !executing && setPendingOp(null)}
        onConfirm={executePendingOp}
      />
    </>
  );
}

const ACTION_LABELS: Record<LifecycleAction, { title: string; verb: string; tone: "danger" | "warning" | "info" }> = {
  archive:   { title: "归档能力",   verb: "归档",   tone: "warning" },
  restore:   { title: "恢复能力",   verb: "恢复",   tone: "info" },
  delete:    { title: "永久删除能力", verb: "删除", tone: "danger" },
  uninstall: { title: "卸载能力",   verb: "卸载",   tone: "warning" },
};

function buildLifecycleImpactSentence(action: LifecycleAction, impact: SkillLifecycleImpact): string {
  const parts = [
    impact.historical_run_count ? `${impact.historical_run_count} 次历史运行` : "",
    impact.pinned_session_count ? `${impact.pinned_session_count} 个置顶对话` : "",
    impact.active_install_count || impact.archived_install_count
      ? `${impact.active_install_count + impact.archived_install_count} 个安装记录`
      : "",
    impact.scheduled_task_count ? `${impact.scheduled_task_count} 个定时任务` : "",
    impact.listing_count ? `${impact.listing_count} 个市场上架记录` : "",
  ].filter(Boolean);

  if (parts.length === 0) {
    return "当前没有相关运行、对话或安装记录。";
  }
  return `${action === "delete" ? "删除" : "操作"}后将影响 ${parts.join("、")}。`;
}

function LifecycleConfirmDialog({
  op,
  executing,
  isAdmin = false,
  onCancel,
  onConfirm,
}: {
  op: PendingLifecycleOp | null;
  executing: boolean;
  isAdmin?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  // Always render the dialog so Radix can run its close lifecycle (overlay
  // unmount, body pointer-events restore). Conditionally rendering the whole
  // wrapper based on `op` causes Radix to skip cleanup, leaving the page
  // unclickable until manual refresh.
  const meta = op ? ACTION_LABELS[op.action] : null;
  const impact = op?.impact;
  const blocked = !!(op?.action === "delete" && impact && impact.can_delete === false);
  const cannotArchive = !!(op?.action === "archive" && impact && impact.can_archive === false);
  // Admin can override delete block via force-cascade (cleans dependents first).
  const adminForcing = isAdmin && blocked;
  const disabled = !op || executing || op.loadingImpact || (blocked && !isAdmin) || cannotArchive;

  return (
    <AlertDialog
      open={!!op}
      onOpenChange={(open) => { if (!open && !executing) onCancel(); }}
    >
      <AlertDialogContent>
        {op && meta ? (
          <>
            <AlertDialogHeader>
              <AlertDialogTitle>{meta.title}</AlertDialogTitle>
              <AlertDialogDescription asChild>
                <div className="space-y-2">
                  <p>
                    确认{meta.verb}「<span className="font-semibold text-foreground">{op.skillName}</span>」吗？
                  </p>
                  {op.loadingImpact ? (
                    <p className="text-xs text-muted-foreground">正在加载影响面…</p>
                  ) : impact ? (
                    <div className="rounded-md border border-border-faint bg-muted/40 p-2 text-xs text-muted-foreground space-y-0.5">
                      <div>{buildLifecycleImpactSentence(op.action, impact)}</div>
                      {blocked && !isAdmin ? (
                        <div className="mt-1 text-danger-fg">
                          不可删除：{impact.delete_block_reasons.join("、") || "存在阻塞依赖"}
                        </div>
                      ) : null}
                      {cannotArchive ? (
                        <div className="mt-1 text-warning-fg">该能力当前不允许归档</div>
                      ) : null}
                    </div>
                  ) : op.action === "uninstall" ? (
                    <p className="text-xs text-muted-foreground">卸载后将从你的“我的安装”列表移除，原能力不会删除，可重新安装。</p>
                  ) : op.action === "restore" ? (
                    <p className="text-xs text-muted-foreground">恢复后该能力重新可用。</p>
                  ) : null}
                  {op.action === "delete" && adminForcing ? (
                    <div className="rounded-md border border-danger-border/60 bg-danger-bg/50 p-2 text-xs text-danger-fg space-y-0.5">
                      <div className="font-semibold">⚠️ 管理员强制删除</div>
                      <div>将级联清除所有依赖：历史运行、安装记录、市场上架、调度任务、评测记录等。</div>
                      <div>关联对话的固定能力会被清空（会话本身保留）。</div>
                      <div>所有数据不可恢复。</div>
                    </div>
                  ) : op.action === "delete" && !blocked ? (
                    <p className="text-xs text-danger-fg">⚠️ 此操作不可逆——能力与其所有版本将被永久删除。</p>
                  ) : null}
                </div>
              </AlertDialogDescription>
            </AlertDialogHeader>
            <AlertDialogFooter>
              <AlertDialogCancel disabled={executing}>取消</AlertDialogCancel>
              <AlertDialogAction
                onClick={(e) => { e.preventDefault(); if (!disabled) onConfirm(); }}
                disabled={disabled}
                className={meta.tone === "danger" ? "bg-red-600 hover:bg-red-700 focus:ring-red-600" : undefined}
              >
                {executing ? "处理中…" : adminForcing ? "强制删除" : `确认${meta.verb}`}
              </AlertDialogAction>
            </AlertDialogFooter>
          </>
        ) : null}
      </AlertDialogContent>
    </AlertDialog>
  );
}

function SkillActionArea({
  skillId,
  skillName,
  preferredEntryShell,
  launchContract,
  executionProfile,
  allowRun,
  archived = false,
  editHref,
  shareAction,
  onArchive,
  onRestore,
  onDelete,
  onUninstall,
}: {
  skillId: string;
  skillName: string;
  preferredEntryShell?: SkillItem["preferred_entry_shell"] | SkillInstall["preferred_entry_shell"];
  launchContract?: SkillItem["launch_contract"] | SkillInstall["launch_contract"];
  executionProfile?: string | null;
  allowRun?: boolean;
  archived?: boolean;
  editHref?: string;
  shareAction?: {
    shared: boolean;
    onToggle: (skillId: string, shared: boolean) => void;
  };
  onArchive?: () => void;
  onRestore?: () => void;
  onDelete?: () => void;
  onUninstall?: () => void;
}) {
  const router = useRouter();
  const preferredShell = preferredEntryShell ?? null;
  const hasMenu = Boolean(editHref || shareAction || onArchive || onRestore || onDelete || onUninstall);

  const handleDirectRun = () => {
    router.push(getSkillPrimaryRunHref(skillId, preferredShell, launchContract));
  };

  const renderPrimaryButton = () => {
    if (archived) {
      return (
        <Button size="sm" className="h-7 px-2.5 text-[11px]" disabled variant="outline">
          <Play className="mr-1 h-3 w-3" />
          已下线
        </Button>
      );
    }

    if (!allowRun) return null;

    return (
      <Button size="sm" className="h-7 px-2.5 text-[11px]" onClick={handleDirectRun}>
        <Play className="mr-1 h-3 w-3" />
        运行
      </Button>
    );
  };

  return (
    <div className="flex shrink-0 items-center gap-2">
      {renderPrimaryButton()}
      {hasMenu ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="icon" className="h-7 w-7">
              <MoreHorizontal className="h-3.5 w-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {editHref ? (
              <DropdownMenuItem asChild>
                <Link href={editHref}>编辑</Link>
              </DropdownMenuItem>
            ) : null}
            {shareAction ? (
              <DropdownMenuItem onSelect={() => shareAction.onToggle(skillId, !shareAction.shared)}>
                {shareAction.shared ? "取消分享" : "分享"}
              </DropdownMenuItem>
            ) : null}
            {/* Defer dialog open by one tick: opening AlertDialog inside DropdownMenu's
                onSelect (which closes the menu) causes their scroll-lock counters to
                race, leaving body `pointer-events:none` after dialog cancel. */}
            {onRestore ? (
              <DropdownMenuItem onSelect={() => setTimeout(onRestore, 0)}>
                <RotateCcw className="mr-2 h-3.5 w-3.5" />
                恢复
              </DropdownMenuItem>
            ) : null}
            {onArchive ? (
              <DropdownMenuItem onSelect={() => setTimeout(onArchive, 0)}>
                <Archive className="mr-2 h-3.5 w-3.5" />
                归档
              </DropdownMenuItem>
            ) : null}
            {onUninstall ? (
              <DropdownMenuItem onSelect={() => setTimeout(onUninstall, 0)}>
                <PackageX className="mr-2 h-3.5 w-3.5" />
                卸载
              </DropdownMenuItem>
            ) : null}
            {onDelete ? (
              <DropdownMenuItem
                onSelect={() => setTimeout(onDelete, 0)}
                className="text-red-600 focus:bg-red-50 focus:text-red-600"
              >
                <Trash2 className="mr-2 h-3.5 w-3.5" />
                删除
              </DropdownMenuItem>
            ) : null}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  );
}
