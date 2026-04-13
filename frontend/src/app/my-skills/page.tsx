"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import {
  type SkillItem,
  type SkillInstall,
  listSkills,
  listMyInstalls,
  setSkillVisibility,
  createChatSession,
} from "@/lib/api";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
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
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { Share2, Pencil, Play, Sparkles, Clock3, Tag, MessageSquare } from "lucide-react";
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

function packageSourceLabel(sourceType?: string | null): string | null {
  const value = String(sourceType ?? "").trim();
  if (!value) return null;
  return `pkg:${value}`;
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
  return (
    <Card className="gap-0 overflow-hidden rounded-[12px] border border-border shadow-sm transition-shadow hover:shadow">
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <CardTitle className="text-caption font-semibold leading-snug truncate">{skill.skill_name}</CardTitle>
          <Badge
            variant={STATUS_BADGE_VARIANT[skill.status] ?? "secondary"}
            className="shrink-0"
          >
            {skill.status}
          </Badge>
        </div>
        <p className="text-badge text-muted-foreground truncate">{skill.skill_code}</p>
      </CardHeader>
      <CardContent className="space-y-3 pt-0">
        <div className="flex flex-wrap gap-1.5">
          <Badge variant={CATEGORY_BADGE_VARIANT[skill.skill_category] ?? "secondary"}>
            {skill.skill_category}
          </Badge>
          {skill.skill_kind && (
            <Badge variant="secondary">{skill.skill_kind}</Badge>
          )}
          {skill.domain_engine && (
            <Badge variant="outline">{skill.domain_engine}</Badge>
          )}
          {skill.runtime_adapter && (
            <Badge variant="outline">{skill.runtime_adapter}</Badge>
          )}
          {skill.capability_family && (
            <Badge variant="outline">{skill.capability_family}</Badge>
          )}
          {packageSourceLabel(skill.package_source_type) && (
            <Badge variant="outline">{packageSourceLabel(skill.package_source_type)}</Badge>
          )}
          {skill.package_pack_format && (
            <Badge variant="outline">{skill.package_pack_format}</Badge>
          )}
          {skill.execution_profile && (
            <Badge variant="outline">
              {skill.execution_profile === "medical_strict" ? "医学严格" : "通用灵活"}
            </Badge>
          )}
          {skill.current_version && (
            <Badge variant="outline">v{skill.current_version}</Badge>
          )}
          {skill.launch_contract && (
            <Badge variant="outline" className="text-[10px]">
              {skill.launch_contract.mode === "chat" ? "对话" : skill.launch_contract.mode === "workspace" ? "文件工作台" : "分析生成"}
            </Badge>
          )}
        </div>

        <div className="flex items-center gap-1.5 text-badge text-muted-foreground">
          <Clock3 className="size-3 shrink-0" />
          <span>{formatTime(skill.updated_at)}</span>
        </div>

        {(showActions || (allowRun && skill.can_run)) && (
          <div className="flex justify-end gap-2 border-t border-faint pt-3">
            {allowRun && skill.can_run && (
              <SkillLaunchActions
                skillId={skill.skill_id}
                skillName={skill.skill_name}
                launchContract={skill.launch_contract}
                executionProfile={skill.execution_profile}
              />
            )}
            {showActions && (
              <>
                <Link href={`/skills/${skill.skill_id}/edit`}>
                  <Button variant="outline" size="sm">
                    <Pencil className="mr-1 h-3.5 w-3.5" />
                    编辑
                  </Button>
                </Link>
                {onShare && (
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button variant="outline" size="sm">
                        <Share2 className="mr-1 h-3.5 w-3.5" />
                        分享
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>确认分享此技能？</AlertDialogTitle>
                        <AlertDialogDescription>
                          分享后，其他成员可以在技能市场中看到并安装「{skill.skill_name}」。你可以随时取消分享。
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>取消</AlertDialogCancel>
                        <AlertDialogAction onClick={() => onShare(skill.skill_id, true)}>确认分享</AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                )}
              </>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function InstallCard({ install, allowRun = false }: { install: SkillInstall; allowRun?: boolean }) {
  return (
    <Card className="gap-0 overflow-hidden rounded-[12px] border border-border shadow-sm transition-shadow hover:shadow">
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between gap-2">
          <CardTitle className="text-caption font-semibold leading-snug truncate">
            {install.display_name || install.skill_name}
          </CardTitle>
          {install.skill_status === "archived" ? (
            <Badge variant="warning" className="shrink-0">已下线</Badge>
          ) : install.trust_level ? (
            <Badge
              variant={
                install.trust_level === "official"
                  ? "success"
                  : install.trust_level === "community"
                    ? "info"
                    : "secondary"
              }
              className="shrink-0"
            >
              {install.trust_level}
            </Badge>
          ) : null}
        </div>
        <p className="text-badge text-muted-foreground truncate">
          {install.skill_code || install.skill_name}
        </p>
      </CardHeader>
      <CardContent className="space-y-3 pt-0">
        {install.display_description ? (
          <p className="text-caption-light leading-relaxed text-muted-foreground line-clamp-2">
            {install.display_description}
          </p>
        ) : (
          <p className="text-caption-light italic text-muted-foreground/60">暂无描述</p>
        )}

        {(install.tags ?? []).length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {install.tags!.map((t) => (
              <Badge key={t} variant="secondary">
                <Tag className="mr-1 size-2.5" />
                {t}
              </Badge>
            ))}
          </div>
        )}

        <div className="flex flex-wrap gap-1.5">
          {install.skill_kind && <Badge variant="secondary">{install.skill_kind}</Badge>}
          {install.domain_engine && <Badge variant="outline">{install.domain_engine}</Badge>}
          {install.runtime_adapter && <Badge variant="outline">{install.runtime_adapter}</Badge>}
          {install.capability_family && <Badge variant="outline">{install.capability_family}</Badge>}
          {packageSourceLabel(install.package_source_type) && (
            <Badge variant="outline">{packageSourceLabel(install.package_source_type)}</Badge>
          )}
          {install.package_pack_format && (
            <Badge variant="outline">{install.package_pack_format}</Badge>
          )}
          {install.launch_contract && (
            <Badge variant="outline" className="text-[10px]">
              {install.launch_contract.mode === "chat" ? "对话" : install.launch_contract.mode === "workspace" ? "文件工作台" : "分析生成"}
            </Badge>
          )}
        </div>

        {(install.package_source_repo || install.package_source_path) ? (
          <div className="text-badge text-muted-foreground">
            {[install.package_source_repo, install.package_source_path]
              .filter((value): value is string => Boolean(String(value ?? "").trim()))
              .join(" / ")}
          </div>
        ) : null}

        <div className="flex items-center gap-1.5 text-badge text-muted-foreground">
          <Clock3 className="size-3 shrink-0" />
          <span>安装于 {formatTime(install.installed_at)}</span>
        </div>

        {allowRun && (
          <div className="flex justify-end border-t border-faint pt-3">
            {install.skill_status === "archived" ? (
              <Button size="sm" disabled variant="outline">
                <Play className="mr-1 h-3.5 w-3.5" />
                已下线
              </Button>
            ) : (
              <SkillLaunchActions
                skillId={install.installed_skill_id}
                skillName={install.display_name || install.skill_name || "技能"}
                launchContract={install.launch_contract}
                executionProfile={install.execution_profile}
              />
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function LoadingGrid() {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-[16px]">
      {Array.from({ length: 6 }).map((_, i) => (
        <Skeleton key={i} className="h-40 w-full rounded-[12px]" />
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
        <section className="rounded-2xl border border-border-faint bg-[radial-gradient(circle_at_top_left,rgba(2,132,199,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">My Skills</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">我的技能</h1>
                <p className="max-w-2xl text-caption-light leading-6 text-muted-foreground">
                  统一查看自己创建的技能、市场安装项，以及系统和共享技能池。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-badge text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">我创建的 {myCreated.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">已安装 {installs.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">系统技能 {systemSkills.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">共享技能 {sharedSkills.length} 个</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">我的创建</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{myCreated.length}</div>
                <div className="mt-1 text-badge text-muted-foreground">支持编辑、分享和运行。</div>
              </div>
              <div className="rounded-2xl border border-border-faint bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">已安装</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{installs.length}</div>
                <div className="mt-1 text-badge text-muted-foreground">来自市场的技能安装记录。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-badge font-medium tracking-wide text-muted-foreground">可运行</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">{canUsePublicRun ? "已开放" : "受限"}</div>
                <div className="mt-1 text-badge text-muted-foreground">根据当前角色显示运行入口。</div>
              </div>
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
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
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
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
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
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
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
                  <div className="grid grid-cols-1 gap-[16px] sm:grid-cols-2 lg:grid-cols-3">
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

function SkillLaunchActions({
  skillId,
  skillName,
  launchContract,
  executionProfile,
}: {
  skillId: string;
  skillName: string;
  launchContract?: SkillItem["launch_contract"] | SkillInstall["launch_contract"];
  executionProfile?: string | null;
}) {
  const router = useRouter();
  const [loadingMode, setLoadingMode] = useState<"chat" | null>(null);
  const lc = launchContract;
  const mode = lc?.mode ?? "job";
  const supportsChatSession = mode === "chat" || executionProfile === "general_flexible";

  if (mode === "workspace") {
    return (
      <Button size="sm" onClick={() => router.push(getSkillPrimaryRunHref(skillId, lc))}>
        <Play className="mr-1 h-3.5 w-3.5" />
        {lc?.entry_label ?? "工作台"}
      </Button>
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

  if (!supportsChatSession) {
    return (
      <Button size="sm" disabled={loadingMode !== null} onClick={handleDirectRun}>
        <Play className="mr-1 h-3.5 w-3.5" />
        {lc?.entry_label ?? "直接执行"}
      </Button>
    );
  }

  return (
    <div className="flex flex-wrap gap-2">
      <Button size="sm" disabled={loadingMode !== null} onClick={() => void handleChat()}>
        <MessageSquare className="mr-1 h-3.5 w-3.5" />
        {loadingMode === "chat" ? "创建中…" : "开始对话"}
      </Button>
      <Button size="sm" variant="outline" disabled={loadingMode !== null} onClick={handleDirectRun}>
        <Play className="mr-1 h-3.5 w-3.5" />
        直接执行
      </Button>
    </div>
  );
}
