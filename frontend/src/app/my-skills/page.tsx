"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  type SkillItem,
  type SkillInstall,
  listSkills,
  listMyInstalls,
  setSkillVisibility,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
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
import { Share2, Lock, Pencil } from "lucide-react";
import { toast } from "sonner";

const CATEGORY_BADGE: Record<string, string> = {
  drug: "bg-blue-100 text-blue-700",
  disease: "bg-green-100 text-green-700",
  general: "bg-purple-100 text-purple-700",
};

const STATUS_BADGE: Record<string, string> = {
  published: "bg-green-100 text-green-700",
  draft: "bg-zinc-100 text-zinc-700",
  archived: "bg-amber-100 text-amber-700",
};

function SkillCard({
  skill,
  showActions,
  onShare,
}: {
  skill: SkillItem;
  showActions?: boolean;
  onShare?: (skillId: string, shared: boolean) => void;
}) {
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div className="flex-1 min-w-0">
          <CardTitle className="text-base truncate">{skill.skill_name}</CardTitle>
          <p className="text-xs text-muted-foreground mt-1 truncate">
            {skill.skill_code}
          </p>
        </div>
        <div className="flex gap-1 flex-shrink-0">
          <Badge
            variant="secondary"
            className={CATEGORY_BADGE[skill.skill_category] ?? ""}
          >
            {skill.skill_category}
          </Badge>
          <Badge
            variant="secondary"
            className={STATUS_BADGE[skill.status] ?? ""}
          >
            {skill.status}
          </Badge>
        </div>
      </CardHeader>
      <CardContent>
        <div className="text-sm text-muted-foreground space-y-1">
          {skill.execution_profile && (
            <div>
              <span className="font-medium">模式: </span>
              {skill.execution_profile === "medical_strict" ? "医学严格" : "通用灵活"}
            </div>
          )}
          {skill.current_version && (
            <div>
              <span className="font-medium">版本: </span>
              {skill.current_version}
            </div>
          )}
          <div>
            <span className="font-medium">更新: </span>
            {skill.updated_at ? new Date(skill.updated_at).toLocaleString("zh-CN", { hour12: false }) : "-"}
          </div>
        </div>
        {showActions && (
          <div className="flex justify-end gap-2 mt-3">
            <Link href={`/skills/${skill.skill_id}/edit`}>
              <Button variant="outline" size="sm">
                <Pencil className="mr-1 h-3.5 w-3.5" />
                编辑
              </Button>
            </Link>
            {onShare && (
              <Button
                variant="outline"
                size="sm"
                onClick={() => onShare(skill.skill_id, true)}
              >
                <Share2 className="mr-1 h-3.5 w-3.5" />
                分享
              </Button>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function InstallCard({ install }: { install: SkillInstall }) {
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-2">
        <div className="flex-1 min-w-0">
          <CardTitle className="text-base truncate">
            {install.display_name || install.skill_name}
          </CardTitle>
          <p className="text-xs text-muted-foreground mt-1 truncate">
            {install.skill_code || install.skill_name}
          </p>
        </div>
        {install.trust_level && (
          <Badge
            variant="secondary"
            className={
              install.trust_level === "official"
                ? "bg-green-100 text-green-700"
                : install.trust_level === "community"
                  ? "bg-blue-100 text-blue-700"
                  : ""
            }
          >
            {install.trust_level}
          </Badge>
        )}
      </CardHeader>
      <CardContent>
        <p className="text-sm text-muted-foreground">
          {install.display_description || "暂无描述"}
        </p>
        <div className="flex flex-wrap gap-1 mt-2">
          {(install.tags ?? []).map((t) => (
            <Badge key={t} variant="secondary">
              {t}
            </Badge>
          ))}
        </div>
        <div className="mt-2 text-xs text-muted-foreground">
          安装时间: {install.installed_at}
        </div>
      </CardContent>
    </Card>
  );
}

function EmptyState({ message }: { message: string }) {
  return (
    <div className="text-center py-12 text-muted-foreground">{message}</div>
  );
}

function LoadingGrid() {
  return (
    <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
      {Array.from({ length: 6 }).map((_, i) => (
        <Skeleton key={i} className="h-40 w-full rounded-lg" />
      ))}
    </div>
  );
}

export default function MySkillsPage(): JSX.Element {
  const { user } = useAuth();
  const userId = user?.user_id;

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
        listSkills(),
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

  // Categorize skills by owner_user_id (authoritative owner field)
  const getOwner = (s: Record<string, unknown>) => (s.owner_user_id as string) || s.updated_by;
  const myCreated = allSkills.filter((s) => getOwner(s as Record<string, unknown>) === userId);
  const installedSkillIds = new Set(installs.map((i) => i.installed_skill_id));
  // Group non-owned by visibility_scope
  const systemSkills = allSkills.filter(
    (s) => getOwner(s as Record<string, unknown>) !== userId && !installedSkillIds.has(s.skill_id)
      && (s as Record<string, unknown>).visibility_scope === "system"
  );
  const sharedSkills = allSkills.filter(
    (s) => getOwner(s as Record<string, unknown>) !== userId && !installedSkillIds.has(s.skill_id)
      && (s as Record<string, unknown>).visibility_scope === "shared"
  );

  return (
    <>
      <Header breadcrumbs={[{ label: "我的技能" }]} />
      <Main>
        <Tabs defaultValue="created">
          <TabsList>
            <TabsTrigger value="created">
              我创建的
              {!loading && myCreated.length > 0 && (
                <Badge variant="secondary" className="ml-1.5 h-5 px-1.5">
                  {myCreated.length}
                </Badge>
              )}
            </TabsTrigger>
            <TabsTrigger value="installed">
              已安装
              {!loading && installs.length > 0 && (
                <Badge variant="secondary" className="ml-1.5 h-5 px-1.5">
                  {installs.length}
                </Badge>
              )}
            </TabsTrigger>
            <TabsTrigger value="system">系统技能</TabsTrigger>
            <TabsTrigger value="shared">共享技能</TabsTrigger>
          </TabsList>

          <TabsContent value="created">
            {loading ? (
              <LoadingGrid />
            ) : myCreated.length === 0 ? (
              <EmptyState message="你还没有创建任何技能" />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {myCreated.map((skill) => (
                  <SkillCard
                    key={skill.skill_id}
                    skill={skill}
                    showActions
                    onShare={handleShare}
                  />
                ))}
              </div>
            )}
          </TabsContent>

          <TabsContent value="installed">
            {loading ? (
              <LoadingGrid />
            ) : installs.length === 0 ? (
              <EmptyState message="你还没有安装任何市场技能" />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {installs.map((install) => (
                  <InstallCard key={install.install_id} install={install} />
                ))}
              </div>
            )}
          </TabsContent>

          <TabsContent value="system">
            {loading ? (
              <LoadingGrid />
            ) : systemSkills.length === 0 ? (
              <EmptyState message="暂无系统技能" />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {systemSkills.map((skill) => (
                  <SkillCard key={skill.skill_id} skill={skill} />
                ))}
              </div>
            )}
          </TabsContent>

          <TabsContent value="shared">
            {loading ? (
              <LoadingGrid />
            ) : sharedSkills.length === 0 ? (
              <EmptyState message="暂无共享技能" />
            ) : (
              <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {sharedSkills.map((skill) => (
                  <SkillCard key={skill.skill_id} skill={skill} />
                ))}
              </div>
            )}
          </TabsContent>
        </Tabs>
      </Main>
    </>
  );
}
