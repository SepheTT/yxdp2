"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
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
import { toast } from "sonner";
import { Loader2 } from "lucide-react";
import {
  SkillItem,
  SkillVersion,
  listSkillVersions,
  listSkills,
  publishSkillVersion,
  rollbackSkillVersion,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

export default function ReleasesPage(): JSX.Element {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string>("");
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [loading, setLoading] = useState(false);

  // Publish form state
  const [pubSkillId, setPubSkillId] = useState<string>("");
  const [pubVersionId, setPubVersionId] = useState<string>("");
  const [pubReleaseNote, setPubReleaseNote] = useState<string>("");
  const [publishing, setPublishing] = useState(false);

  // Rollback form state
  const [rbSkillId, setRbSkillId] = useState<string>("");
  const [rbTargetVersion, setRbTargetVersion] = useState<string>("");
  const [rbReason, setRbReason] = useState<string>("");
  const [rollingBack, setRollingBack] = useState(false);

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
      toast.error(
        error instanceof Error ? error.message : "加载发布中心数据失败"
      );
    } finally {
      setLoading(false);
    }
  }

  async function loadVersions(skillId: string): Promise<void> {
    try {
      const items = await listSkillVersions(skillId);
      setVersions(items);
      setPubVersionId(items[0]?.skill_version_id ?? "");
      setRbTargetVersion(
        items.find((item) => item.is_published)?.version_label ||
          items[0]?.version_label ||
          ""
      );
    } catch (error) {
      setVersions([]);
      toast.error(
        error instanceof Error ? error.message : "加载版本失败"
      );
    }
  }

  async function onPublish(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!pubSkillId || !pubVersionId) return;
    setPublishing(true);
    try {
      await publishSkillVersion(
        pubSkillId,
        pubVersionId,
        pubReleaseNote.trim() || undefined
      );
      toast.success("发布成功");
      await loadVersions(pubSkillId);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "发布失败"
      );
    } finally {
      setPublishing(false);
    }
  }

  async function onRollback(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!rbSkillId || !rbTargetVersion) return;
    setRollingBack(true);
    try {
      await rollbackSkillVersion(
        rbSkillId,
        rbTargetVersion,
        rbReason.trim() || undefined
      );
      toast.success(`已回滚到 ${rbTargetVersion}`);
      await loadVersions(rbSkillId);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "回滚失败"
      );
    } finally {
      setRollingBack(false);
    }
  }

  function ValidationBadge({ value }: { value: string | null | undefined }) {
    if (value === "pass") {
      return (
        <Badge variant="secondary" className="bg-green-100 text-green-700">
          {value}
        </Badge>
      );
    }
    if (value === "error") {
      return <Badge variant="destructive">{value}</Badge>;
    }
    return (
      <Badge variant="secondary" className="bg-yellow-100 text-yellow-700">
        {value || "-"}
      </Badge>
    );
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "管理", href: "/skills" },
          { label: "发布中心" },
        ]}
      />
      <Main>
        <div className="flex flex-col gap-4">
          {/* Skill selector + version table */}
          <Card>
            <CardHeader>
              <CardTitle>发布中心</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex flex-wrap gap-3 mb-4">
                <Select
                  value={selectedSkillId || undefined}
                  onValueChange={(value) => {
                    selectSkillEverywhere(value);
                    void loadVersions(value);
                  }}
                >
                  <SelectTrigger className="w-[380px]">
                    <SelectValue placeholder="选择 Skill" />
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

              {versions.length ? (
                <div className="overflow-x-auto">
                  <Table className="min-w-[1400px]">
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-[300px]">Version ID</TableHead>
                        <TableHead className="w-[120px]">版本</TableHead>
                        <TableHead className="w-[140px]">校验结果</TableHead>
                        <TableHead className="w-[120px]">发布状态</TableHead>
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
                            {row.is_published ? (
                              <Badge
                                variant="secondary"
                                className="bg-green-100 text-green-700"
                              >
                                published
                              </Badge>
                            ) : (
                              <Badge variant="secondary">draft</Badge>
                            )}
                          </TableCell>
                          <TableCell>{row.release_note}</TableCell>
                          <TableCell>{row.created_at}</TableCell>
                          <TableCell>
                            <Link href={`/skills/${row.skill_id}/edit`}>
                              进入编辑器
                            </Link>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ) : (
                <div className="text-center py-8 text-muted-foreground">
                  当前 Skill 暂无版本
                </div>
              )}
            </CardContent>
          </Card>

          {/* Publish form */}
          <Card>
            <CardHeader>
              <CardTitle>发布版本</CardTitle>
            </CardHeader>
            <CardContent>
              <form
                className="flex flex-wrap gap-3 items-end"
                onSubmit={(e) => void onPublish(e)}
              >
                <div>
                  <label className="text-sm font-medium mb-1.5 block">
                    Skill
                  </label>
                  <Select
                    value={pubSkillId || undefined}
                    onValueChange={(value) => {
                      setPubSkillId(value);
                      setSelectedSkillId(value);
                      setRbSkillId(value);
                      void loadVersions(value);
                    }}
                  >
                    <SelectTrigger className="w-[320px]">
                      <SelectValue placeholder="选择 Skill" />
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
                  <label className="text-sm font-medium mb-1.5 block">
                    版本
                  </label>
                  <Select
                    value={pubVersionId || undefined}
                    onValueChange={setPubVersionId}
                  >
                    <SelectTrigger className="w-[420px]">
                      <SelectValue placeholder="选择版本" />
                    </SelectTrigger>
                    <SelectContent>
                      {versions.map((item) => (
                        <SelectItem
                          key={item.skill_version_id}
                          value={item.skill_version_id}
                        >
                          {item.version_label} (
                          {item.skill_version_id.slice(0, 8)})
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="text-sm font-medium mb-1.5 block">
                    发布说明
                  </label>
                  <Input
                    className="w-[280px]"
                    placeholder="可选"
                    value={pubReleaseNote}
                    onChange={(e) => setPubReleaseNote(e.target.value)}
                  />
                </div>

                <Button type="submit" disabled={publishing}>
                  {publishing && (
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  )}
                  发布
                </Button>
              </form>
            </CardContent>
          </Card>

          {/* Rollback form */}
          <Card>
            <CardHeader>
              <CardTitle>回滚版本</CardTitle>
            </CardHeader>
            <CardContent>
              <form
                className="flex flex-wrap gap-3 items-end"
                onSubmit={(e) => void onRollback(e)}
              >
                <div>
                  <label className="text-sm font-medium mb-1.5 block">
                    Skill
                  </label>
                  <Select
                    value={rbSkillId || undefined}
                    onValueChange={(value) => {
                      setRbSkillId(value);
                      setSelectedSkillId(value);
                      setPubSkillId(value);
                      void loadVersions(value);
                    }}
                  >
                    <SelectTrigger className="w-[320px]">
                      <SelectValue placeholder="选择 Skill" />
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
                  <label className="text-sm font-medium mb-1.5 block">
                    目标版本
                  </label>
                  <Select
                    value={rbTargetVersion || undefined}
                    onValueChange={setRbTargetVersion}
                  >
                    <SelectTrigger className="w-[220px]">
                      <SelectValue placeholder="选择版本" />
                    </SelectTrigger>
                    <SelectContent>
                      {versions.map((item) => (
                        <SelectItem
                          key={item.version_label}
                          value={item.version_label}
                        >
                          {item.version_label}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>

                <div>
                  <label className="text-sm font-medium mb-1.5 block">
                    回滚原因
                  </label>
                  <Input
                    className="w-[360px]"
                    placeholder="可选"
                    value={rbReason}
                    onChange={(e) => setRbReason(e.target.value)}
                  />
                </div>

                <Button
                  type="submit"
                  variant="destructive"
                  disabled={rollingBack}
                >
                  {rollingBack && (
                    <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                  )}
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
