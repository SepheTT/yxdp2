"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  type LaunchContract,
  type SkillItem,
  type SkillInstall,
  listSkills,
  listMyInstalls,
  setSkillVisibility,
  createChatSession,
  resolvePinnedSession,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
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
import { Share2, Pencil, Play, Sparkles, Clock3, MoreHorizontal } from "lucide-react";
import { toast } from "sonner";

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

function launchModeLabel(launchContract?: LaunchContract | null): string | null {
  if (!launchContract) return null;
  return launchContract.mode === "chat"
    ? "对话"
    : launchContract.mode === "workspace"
      ? "工作台"
      : "分析";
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
        "rounded-xl border px-2.5 py-2.5 shadow-sm",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : "border-border-faint bg-background/80",
      ].join(" ")}
    >
      <div className="text-[10px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-1 text-lg font-semibold tracking-tight text-foreground">{value}</div>
    </div>
  );
}

function SkillCard({
  skill,
  showActions,
  onShare,
  allowRun = false,
}: {
  skill: SkillItem;
  showActions?: boolean;
  onShare?: (skillId: string, shared: boolean) => void;
  allowRun?: boolean;
}) {
  const categoryLabel = skillCategoryLabel(skill.skill_category);
  const modeLabel = launchModeLabel(skill.launch_contract ?? skill.default_launch_contract ?? null);
  const statusLabel = skillStatusLabel(skill.status);

  return (
    <Card className="group h-full min-h-[144px] gap-0 overflow-hidden rounded-[14px] border border-border-faint bg-white/95 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md">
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
          <p className="mt-1 truncate text-[10px] text-muted-foreground">{skill.skill_code}</p>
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
        </div>

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span className="truncate">更新于 {formatCardTime(skill.updated_at)}</span>
          </div>
          <SkillActionArea
            skillId={skill.skill_id}
            skillName={skill.skill_name}
            launchContract={skill.launch_contract}
            executionProfile={skill.execution_profile}
            allowRun={allowRun && !!skill.can_run}
            editHref={showActions ? `/skills/${skill.skill_id}/edit` : undefined}
            shareAction={onShare ? { shared: skill.visibility_scope === "shared", onToggle: onShare } : undefined}
          />
        </div>
      </CardContent>
    </Card>
  );
}

function InstallCard({ install, allowRun = false }: { install: SkillInstall; allowRun?: boolean }) {
  const categoryLabel = skillCategoryLabel(install.skill_category);
  const modeLabel = launchModeLabel(install.launch_contract);
  const trustLabel = trustLevelLabel(install.trust_level);
  const secondaryLine = String(
    install.display_description
      || install.skill_code
      || install.skill_name
      || "暂无说明"
  ).trim();

  return (
    <Card className="group h-full min-h-[144px] gap-0 overflow-hidden rounded-[14px] border border-border-faint bg-white/95 shadow-sm transition-all duration-200 hover:-translate-y-0.5 hover:shadow-md">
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
          <p className="mt-1 truncate text-[10px] text-muted-foreground">{secondaryLine}</p>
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

        <div className="mt-auto flex items-end justify-between gap-2 pt-1">
          <div className="flex min-w-0 items-center gap-1 text-[10px] text-muted-foreground">
            <Clock3 className="size-3 shrink-0" />
            <span className="truncate">安装于 {formatCardTime(install.installed_at)}</span>
          </div>
          <SkillActionArea
            skillId={install.installed_skill_id}
            skillName={install.display_name || install.skill_name || "技能"}
            launchContract={install.launch_contract}
            executionProfile={install.execution_profile}
            allowRun={allowRun && install.skill_status !== "archived"}
            archived={install.skill_status === "archived"}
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

  const [allSkills, setAllSkills] = useState<SkillItem[]>([]);
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [loading, setLoading] = useState(true);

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
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载技能数据失败");
    } finally {
      setLoading(false);
    }
  }

  async function handleShare(skillId: string, share: boolean): Promise<void> {
    try {
      const newScope = share ? "shared" : "user";
      await setSkillVisibility(skillId, newScope);
      toast.success(share ? "已分享技能" : "已取消分享");
      await loadAll();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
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
      <Header breadcrumbs={[{ label: "我的技能" }]} />
      <Main className="space-y-6">
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.1fr_0.9fr] lg:items-center">
            <div className="space-y-3">
              <Badge variant="outline" className="bg-background/70">My Skills</Badge>
              <h1 className="text-3xl font-semibold tracking-tight text-foreground">我的技能</h1>
            </div>

            <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
              <HeroMetricCard label="我创建的" value={myCreated.length} />
              <HeroMetricCard label="已安装" value={installs.length} />
              <HeroMetricCard label="系统技能" value={systemSkills.length} />
              <HeroMetricCard label="共享技能" value={sharedSkills.length} />
              <HeroMetricCard
                label="运行入口"
                value={canUsePublicRun ? "开放" : "受限"}
                tone="success"
              />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="技能视图"
          description="按来源和所有权整理技能，保持原有的编辑、分享和运行操作。"
        >
          <div className="px-6 py-5">
            <Tabs defaultValue="created" className="space-y-5">
              <TabsList className="gap-4">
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
                <TabsTrigger value="system">系统技能</TabsTrigger>
                <TabsTrigger value="shared">共享技能</TabsTrigger>
              </TabsList>

              <TabsContent value="created">
                {loading ? (
                  <LoadingGrid />
                ) : myCreated.length === 0 ? (
                  <EmptyState
                    icon={<Sparkles className="h-10 w-10" />}
                    title="你还没有创建任何技能"
                    description="创建并发布第一个技能后，这里会展示你的私有与可分享资产。"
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
                    title="你还没有安装任何市场技能"
                    description="去技能市场挑选一个技能安装后，这里会自动同步安装记录。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {installs.map((install) => (
                      <InstallCard key={install.install_id} install={install} allowRun={canUsePublicRun} />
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
                    title="暂无系统技能"
                    description="系统技能会在这里统一展示，方便直接运行或参考。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {systemSkills.map((skill) => (
                      <SkillCard key={skill.skill_id} skill={skill} allowRun={canUsePublicRun} />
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
                    title="暂无共享技能"
                    description="其他成员分享出来的技能会集中显示在这里。"
                  />
                ) : (
                  <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                    {sharedSkills.map((skill) => (
                      <SkillCard key={skill.skill_id} skill={skill} allowRun={canUsePublicRun} />
                    ))}
                  </div>
                )}
              </TabsContent>
            </Tabs>
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}

function SkillActionArea({
  skillId,
  skillName,
  launchContract,
  executionProfile,
  allowRun,
  archived = false,
  editHref,
  shareAction,
}: {
  skillId: string;
  skillName: string;
  launchContract?: SkillItem["launch_contract"] | SkillInstall["launch_contract"];
  executionProfile?: string | null;
  allowRun?: boolean;
  archived?: boolean;
  editHref?: string;
  shareAction?: {
    shared: boolean;
    onToggle: (skillId: string, shared: boolean) => void;
  };
}) {
  const router = useRouter();
  const [loadingMode, setLoadingMode] = useState<"chat" | null>(null);
  const lc = launchContract;
  const mode = lc?.mode ?? "job";
  const supportsChatSession = mode === "chat" || executionProfile === "general_flexible";
  const hasMenu = Boolean(editHref || shareAction || supportsChatSession);

  if (mode === "workspace") {
    const handleWorkspaceChat = async () => {
      setLoadingMode("chat");
      try {
        const { session_id } = await resolvePinnedSession(skillId);
        router.push(`/chat/${session_id}`);
      } catch (error) {
        toast.error(error instanceof Error ? error.message : `打开 ${skillName} 对话失败`);
      } finally {
        setLoadingMode(null);
      }
    };
    return (
      <div className="flex shrink-0 items-center gap-2">
        {allowRun ? (
          <Button
            size="sm"
            className="h-7 px-2.5 text-[11px]"
            disabled={archived || loadingMode !== null}
            onClick={() => void handleWorkspaceChat()}
          >
            <Play className="mr-1 h-3 w-3" />
            运行
          </Button>
        ) : null}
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
            </DropdownMenuContent>
          </DropdownMenu>
        ) : null}
      </div>
    );
  }

  const handleDirectRun = () => {
    router.push(getSkillPrimaryRunHref(skillId, lc));
  };

  const handleChat = async () => {
    setLoadingMode("chat");
    try {
      const session = await createChatSession({ default_skill_id: skillId });
      router.push(`/chat/${session.session_id}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : `为 ${skillName} 创建对话失败`);
    } finally {
      setLoadingMode(null);
    }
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

    if (!supportsChatSession) {
      return (
        <Button size="sm" className="h-7 px-2.5 text-[11px]" disabled={loadingMode !== null} onClick={handleDirectRun}>
          <Play className="mr-1 h-3 w-3" />
          运行
        </Button>
      );
    }

    return (
      <Button size="sm" className="h-7 px-2.5 text-[11px]" disabled={loadingMode !== null} onClick={() => void handleChat()}>
        <Play className="mr-1 h-3 w-3" />
        {loadingMode === "chat" ? "运行中…" : "运行"}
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
            {supportsChatSession && !archived ? (
              <DropdownMenuItem disabled={loadingMode !== null} onSelect={handleDirectRun}>
                直接执行
              </DropdownMenuItem>
            ) : null}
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
          </DropdownMenuContent>
        </DropdownMenu>
      ) : null}
    </div>
  );
}
