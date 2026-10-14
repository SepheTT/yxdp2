"use client";
import { localTime } from "@/lib/local-time";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  ArchiveRestore,
  GitBranch,
  Loader2,
  PackageCheck,
  Rocket,
} from "lucide-react";
import { toast } from "sonner";
import {
  userFacingApiMessage,
  SkillItem,
  SkillVersion,
  listSkillVersions,
  listSkills,
  publishSkillVersion,
  rollbackSkillVersion,
  updateDefaultAgentAutoSelect,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Switch } from "@/components/ui/switch";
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

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success";
}) {
  return (
    <div
      className={[
        "rounded-lg border px-4 py-4 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : "border-faint bg-card",
      ].join(" ")}
    >
      <div className="text-xs font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{value}</div>
      <div className="mt-1 text-xs leading-relaxed text-muted-foreground">{hint}</div>
    </div>
  );
}

function ValidationBadge({ value }: { value: string | null | undefined }) {
  if (value === "pass") {
    return <Badge variant="success">通过</Badge>;
  }
  if (value === "error") {
    return <Badge variant="destructive">校验失败</Badge>;
  }
  return <Badge variant="warning">{value === "entry_shell_required" ? "请先补全能力入口" : value ? "待校验" : "未校验"}</Badge>;
}

export default function ReleasesPage(): JSX.Element {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string>("");
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [loading, setLoading] = useState(false);

  const [pubSkillId, setPubSkillId] = useState<string>("");
  const [pubVersionId, setPubVersionId] = useState<string>("");
  const [pubReleaseNote, setPubReleaseNote] = useState<string>("");
  const [publishing, setPublishing] = useState(false);

  const [rbSkillId, setRbSkillId] = useState<string>("");
  const [rbTargetVersion, setRbTargetVersion] = useState<string>("");
  const [rbReason, setRbReason] = useState<string>("");
  const [rollingBack, setRollingBack] = useState(false);
  const [updatingAutoSelectVersionId, setUpdatingAutoSelectVersionId] = useState<string | null>(null);

  useEffect(() => {
    void loadSkills();
  }, []);

  function selectSkillEverywhere(skillId: string) {
    setSelectedSkillId(skillId);
    setPubSkillId(skillId);
    setRbSkillId(skillId);
  }

  async function loadSkills(): Promise<void> {
    setLoading(true);
    try {
      const skillList = await listSkills();
      setSkills(skillList);
      const firstSkillId = skillList[0]?.skill_id ?? "";
      if (firstSkillId) {
        selectSkillEverywhere(firstSkillId);
        await loadVersions(firstSkillId);
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载发布中心数据失败");
    } finally {
      setLoading(false);
    }
  }

  async function loadVersions(skillId: string): Promise<void> {
    if (!skillId.trim()) return;
    try {
      const items = await listSkillVersions(skillId);
      setVersions(items);
      setPubVersionId(items[0]?.skill_version_id ?? "");
      setRbTargetVersion(
        items.find((item) => item.is_published)?.version_label
          || items[0]?.version_label
          || "",
      );
    } catch (error) {
      setVersions([]);
      toast.error(error instanceof Error ? error.message : "加载版本失败");
    }
  }

  async function onPublish(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!pubSkillId || !pubVersionId) return;
    setPublishing(true);
    try {
      await publishSkillVersion(pubSkillId, pubVersionId, pubReleaseNote.trim() || undefined);
      toast.success("发布成功");
      await loadVersions(pubSkillId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }

  async function onRollback(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!rbSkillId || !rbTargetVersion) return;
    setRollingBack(true);
    try {
      await rollbackSkillVersion(rbSkillId, rbTargetVersion, rbReason.trim() || undefined);
      toast.success(`已回滚到 ${rbTargetVersion}`);
      await loadVersions(rbSkillId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "回滚失败");
    } finally {
      setRollingBack(false);
    }
  }

  async function onAutoSelectChange(row: SkillVersion, enabled: boolean): Promise<void> {
    setUpdatingAutoSelectVersionId(row.skill_version_id);
    try {
      await updateDefaultAgentAutoSelect(row.skill_id, row.skill_version_id, enabled);
      toast.success(enabled ? "已允许 对话自动选用" : "已关闭 对话自动选用");
      await loadVersions(row.skill_id);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "更新自动选择授权失败");
    } finally {
      setUpdatingAutoSelectVersionId(null);
    }
  }

  const publishedVersionCount = versions.filter((item) => item.is_published).length;

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/platform-config" }, { label: "发布中心" }]} />
      <Main className="space-y-6">
        <section className="rounded-lg border border-border bg-card px-6 py-6">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-card">发布中心</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">发布中心</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  查看能力版本的校验结果和发布状态，发布通过校验的版本，或恢复到此前发布的版本。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-card">能力数量 {skills.length}</Badge>
                <Badge variant="secondary" className="bg-card">当前版本数 {versions.length}</Badge>
                <Badge variant="secondary" className="bg-card">已发布版本 {publishedVersionCount}</Badge>
              </div>
              <div className="flex flex-wrap gap-2">
                <Button asChild variant="outline">
                  <Link href="/skill-assets">
                    <PackageCheck className="mr-2 size-4" />
                    内容发布
                  </Link>
                </Button>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <MetricCard label="能力数量" value={String(skills.length)} hint="选择能力后查看对应版本。" />
              <MetricCard label="版本数" value={String(versions.length)} hint="当前选择能力 的全部版本记录。" />
              <MetricCard label="线上版本" value={String(publishedVersionCount)} hint="当前已发布的版本。" tone="success" />
            </div>
          </div>
        </section>

        <PageSectionCard
          title="版本列表"
          description="查看当前能力 的版本、校验结果和发布状态。"
        >
          <div className="space-y-4 px-6 py-5">
            <Select
              value={selectedSkillId || undefined}
              onValueChange={(value) => {
                if (!value) return;
                selectSkillEverywhere(value);
                void loadVersions(value);
              }}
            >
              <SelectTrigger className="w-full max-w-[420px]">
                <SelectValue placeholder="选择能力" />
              </SelectTrigger>
              <SelectContent>
                {skills.map((item) => (
                  <SelectItem key={item.skill_id} value={item.skill_id}>
                    {item.skill_name} ({item.skill_code})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>

            {versions.length ? (
              <div className="overflow-x-auto">
                <Table className="min-w-[1600px]">
                  <TableHeader>
                    <TableRow>
                      <TableHead className="w-[300px]">版本编号</TableHead>
                      <TableHead className="w-[120px]">版本</TableHead>
                      <TableHead className="w-[140px]">校验结果</TableHead>
                      <TableHead className="w-[120px]">发布状态</TableHead>
                      <TableHead className="w-[260px]">对话自动选用</TableHead>
                      <TableHead>发布说明</TableHead>
                      <TableHead className="w-[220px]">创建时间</TableHead>
                      <TableHead className="w-[140px]">操作</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {versions.map((row) => (
                      <TableRow key={row.skill_version_id}>
                        <TableCell>{row.skill_version_id}</TableCell>
                        <TableCell>{row.version_label}</TableCell>
                        <TableCell>
                          <ValidationBadge value={row.validation_result} />
                        </TableCell>
                        <TableCell>
                          {row.is_published ? <Badge variant="success">已发布</Badge> : <Badge variant="secondary">草稿</Badge>}
                        </TableCell>
                        <TableCell>
                          <div className="flex items-center gap-3">
                            <Switch
                              checked={Boolean(row.default_agent_auto_select_enabled)}
                              disabled={
                                updatingAutoSelectVersionId === row.skill_version_id
                                || (!row.default_agent_auto_select_enabled && !row.default_agent_auto_select_eligible)
                              }
                              onCheckedChange={(checked) => void onAutoSelectChange(row, checked)}
                              aria-label={`对话自动选用 ${row.version_label}`}
                            />
                            <span className="text-xs text-muted-foreground">
                              {row.default_agent_auto_select_eligible
                                ? "当前版本符合开启条件"
                                : row.default_agent_auto_select_reason ? userFacingApiMessage(row.default_agent_auto_select_reason, 409) : "当前版本不可开启"}
                            </span>
                          </div>
                        </TableCell>
                        <TableCell>{row.release_note}</TableCell>
                        <TableCell>{localTime(row.created_at)}</TableCell>
                        <TableCell>
                          <Link href={`/skills/${row.skill_id}/edit?returnTo=%2Freleases`} className="text-primary hover:underline">
                            进入编辑器
                          </Link>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            ) : (
              <EmptyState
                icon={<GitBranch className="h-10 w-10" />}
                title="当前能力 暂无版本"
                description="先创建一个版本草稿，或者切换到其他能力 查看发布历史。"
              />
            )}
          </div>
        </PageSectionCard>

        <div className="grid gap-6 xl:grid-cols-2">
          <Card className="gap-0 overflow-hidden">
            <CardHeader className="border-b border-faint bg-secondary">
              <CardTitle className="flex items-center gap-2">
                <Rocket className="h-4 w-4" />
                发布版本
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-6">
              <form className="flex flex-wrap gap-3 items-end" onSubmit={(e) => void onPublish(e)}>
                <div>
                  <label className="mb-1.5 block text-sm font-medium">能力</label>
                  <Select
                    value={pubSkillId || undefined}
                    onValueChange={(value) => {
                if (!value) return;
                      setPubSkillId(value);
                      setSelectedSkillId(value);
                      setRbSkillId(value);
                      void loadVersions(value);
                    }}
                  >
                    <SelectTrigger className="w-[320px]">
                      <SelectValue placeholder="选择能力" />
                    </SelectTrigger>
                    <SelectContent>
                      {skills.map((item) => (
                        <SelectItem key={item.skill_id} value={item.skill_id}>
                          {item.skill_name} ({item.skill_code})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="mb-1.5 block text-sm font-medium">版本</label>
                  <Select value={pubVersionId || undefined} onValueChange={setPubVersionId}>
                    <SelectTrigger className="w-[420px]">
                      <SelectValue placeholder="选择版本" />
                    </SelectTrigger>
                    <SelectContent>
                      {versions.map((item) => (
                        <SelectItem key={item.skill_version_id} value={item.skill_version_id}>
                          {item.version_label} ({item.skill_version_id.slice(0, 8)})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="mb-1.5 block text-sm font-medium">发布说明</label>
                  <Input
                    className="w-[280px]"
                    placeholder="可选"
                    value={pubReleaseNote}
                    onChange={(e) => setPubReleaseNote(e.target.value)}
                  />
                </div>

                <Button type="submit" disabled={publishing}>
                  {publishing ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  发布
                </Button>
              </form>
            </CardContent>
          </Card>

          <Card className="gap-0 overflow-hidden">
            <CardHeader className="border-b border-faint bg-secondary">
              <CardTitle className="flex items-center gap-2">
                <ArchiveRestore className="h-4 w-4" />
                回滚版本
              </CardTitle>
            </CardHeader>
            <CardContent className="pt-6">
              <form className="flex flex-wrap gap-3 items-end" onSubmit={(e) => void onRollback(e)}>
                <div>
                  <label className="mb-1.5 block text-sm font-medium">能力</label>
                  <Select
                    value={rbSkillId || undefined}
                    onValueChange={(value) => {
                if (!value) return;
                      setRbSkillId(value);
                      setSelectedSkillId(value);
                      setPubSkillId(value);
                      void loadVersions(value);
                    }}
                  >
                    <SelectTrigger className="w-[320px]">
                      <SelectValue placeholder="选择能力" />
                    </SelectTrigger>
                    <SelectContent>
                      {skills.map((item) => (
                        <SelectItem key={item.skill_id} value={item.skill_id}>
                          {item.skill_name} ({item.skill_code})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="mb-1.5 block text-sm font-medium">目标版本</label>
                  <Select value={rbTargetVersion || undefined} onValueChange={setRbTargetVersion}>
                    <SelectTrigger className="w-[220px]">
                      <SelectValue placeholder="选择版本" />
                    </SelectTrigger>
                    <SelectContent>
                      {versions.map((item) => (
                        <SelectItem key={item.version_label} value={item.version_label}>
                          {item.version_label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="mb-1.5 block text-sm font-medium">回滚原因</label>
                  <Input
                    className="w-[360px]"
                    placeholder="可选"
                    value={rbReason}
                    onChange={(e) => setRbReason(e.target.value)}
                  />
                </div>

                <Button type="submit" variant="destructive" disabled={rollingBack}>
                  {rollingBack ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  回滚
                </Button>
              </form>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}
