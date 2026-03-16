"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { Info, Loader2 } from "lucide-react";
import {
  SandboxRunResult,
  SkillItem,
  SkillVersion,
  createSandboxRun,
  listSkillVersions,
  listSkills,
  uploadFiles,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

export default function SandboxPage(): JSX.Element {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [result, setResult] = useState<SandboxRunResult | null>(null);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [running, setRunning] = useState(false);

  // Form state (replaces Form.useForm)
  const [skillId, setSkillId] = useState<string>("");
  const [skillVersionId, setSkillVersionId] = useState<string>("");
  const [runMode, setRunMode] = useState<"quick" | "full">("quick");
  const [kbSnapshotId, setKbSnapshotId] = useState<string>("");

  useEffect(() => {
    void loadSkills();
  }, []);

  async function loadSkills(): Promise<void> {
    setLoadingSkills(true);
    try {
      const list = await listSkills();
      setSkills(list);
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "加载技能失败"
      );
    } finally {
      setLoadingSkills(false);
    }
  }

  async function onSkillChange(nextSkillId: string): Promise<void> {
    setSkillId(nextSkillId);
    try {
      const data = await listSkillVersions(nextSkillId);
      setVersions(data);
      setSkillVersionId(data[0]?.skill_version_id ?? "");
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "加载版本失败"
      );
      setVersions([]);
    }
  }

  async function onRun(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!selectedFile) {
      toast.warning("请先上传测试病历文件");
      return;
    }
    if (!skillVersionId) {
      toast.warning("请选择 Skill Version");
      return;
    }

    setRunning(true);
    try {
      const [fileId] = await uploadFiles([selectedFile]);
      const sandboxResult = await createSandboxRun({
        skill_version_id: skillVersionId,
        test_file_id: fileId,
        kb_snapshot_id: kbSnapshotId.trim() || undefined,
        run_mode: runMode,
      });
      setResult(sandboxResult);
      toast.success("沙箱试跑完成");
    } catch (error) {
      toast.error(
        error instanceof Error ? error.message : "沙箱运行失败"
      );
    } finally {
      setRunning(false);
    }
  }

  return (
    <>
      <Header
        breadcrumbs={[
          { label: "管理", href: "/skills" },
          { label: "沙箱测试" },
        ]}
      />
      <Main>
        <div className="flex flex-col gap-4">
          {/* Sandbox run form */}
          <Card>
            <CardHeader>
              <CardTitle>沙箱试跑</CardTitle>
            </CardHeader>
            <CardContent>
              <Alert className="border-blue-200 bg-blue-50 text-blue-800 mb-4">
                <Info className="h-4 w-4" />
                <AlertDescription>
                  发布前建议先完成沙箱试跑。发布门禁要求最新沙箱运行通过。
                </AlertDescription>
              </Alert>

              <form
                className="flex flex-col gap-4"
                onSubmit={(e) => void onRun(e)}
              >
                <div className="flex flex-wrap gap-3 items-start">
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">
                      Skill
                    </label>
                    <Select
                      value={skillId || undefined}
                      onValueChange={(value) => void onSkillChange(value)}
                    >
                      <SelectTrigger className="w-[320px]">
                        <SelectValue placeholder="选择 Skill" />
                      </SelectTrigger>
                      <SelectContent>
                        {skills.map((item) => (
                          <SelectItem
                            key={item.skill_id}
                            value={item.skill_id}
                          >
                            {item.skill_name} ({item.skill_code})
                          </SelectItem>
                        ))}
                      </SelectContent>
                    </Select>
                  </div>

                  <div>
                    <label className="text-sm font-medium mb-1.5 block">
                      Skill Version
                    </label>
                    <Select
                      value={skillVersionId || undefined}
                      onValueChange={setSkillVersionId}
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
                      运行模式
                    </label>
                    <Select
                      value={runMode}
                      onValueChange={(v) => setRunMode(v as "quick" | "full")}
                    >
                      <SelectTrigger className="w-[140px]">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="quick">quick</SelectItem>
                        <SelectItem value="full">full</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>

                  <div>
                    <label className="text-sm font-medium mb-1.5 block">
                      KB Snapshot ID
                    </label>
                    <Input
                      className="w-[220px]"
                      placeholder="可选"
                      value={kbSnapshotId}
                      onChange={(e) => setKbSnapshotId(e.target.value)}
                    />
                  </div>
                </div>

                <div>
                  <label className="text-sm font-medium mb-1.5 block">
                    测试病历文件（支持 PDF/Word/文本）
                  </label>
                  <input
                    type="file"
                    accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                    onChange={(event) => {
                      const file = event.target.files?.[0] ?? null;
                      setSelectedFile(file);
                    }}
                  />
                  <div className="mt-2">
                    {selectedFile ? (
                      <Badge
                        variant="secondary"
                        className="bg-blue-100 text-blue-700"
                      >
                        {selectedFile.name}
                      </Badge>
                    ) : (
                      <span className="text-muted-foreground">
                        未选择文件
                      </span>
                    )}
                  </div>
                </div>

                <div>
                  <Button type="submit" disabled={running}>
                    {running && (
                      <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                    )}
                    运行沙箱
                  </Button>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Sandbox output */}
          <Card>
            <CardHeader>
              <CardTitle>沙箱输出</CardTitle>
            </CardHeader>
            <CardContent>
              {!result ? (
                <div className="text-center py-8 text-muted-foreground">
                  尚未运行
                </div>
              ) : (
                <div className="flex flex-col gap-4">
                  <div>
                    <span className="font-semibold">Hard Blockers</span>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {result.hard_blockers.length ? (
                        result.hard_blockers.map((item) => (
                          <Badge variant="destructive" key={item}>
                            {item}
                          </Badge>
                        ))
                      ) : (
                        <Badge
                          variant="secondary"
                          className="bg-green-100 text-green-700"
                        >
                          none
                        </Badge>
                      )}
                    </div>
                  </div>

                  <div>
                    <span className="font-semibold">Warnings</span>
                    <div className="mt-2 flex flex-wrap gap-2">
                      {result.warnings.length ? (
                        result.warnings.map((item) => (
                          <Badge
                            variant="secondary"
                            className="bg-yellow-100 text-yellow-700"
                            key={item}
                          >
                            {item}
                          </Badge>
                        ))
                      ) : (
                        <Badge variant="secondary">none</Badge>
                      )}
                    </div>
                  </div>

                  <Table className="text-sm">
                    <TableHeader>
                      <TableRow>
                        <TableHead>Matched Rules (JSON)</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {result.matched_rules.length === 0 ? (
                        <TableRow>
                          <TableCell className="text-center text-muted-foreground">
                            无规则命中
                          </TableCell>
                        </TableRow>
                      ) : (
                        result.matched_rules.map((rule, index) => (
                          <TableRow key={`rule-${index}`}>
                            <TableCell>
                              <pre className="m-0 whitespace-pre-wrap break-words">
                                {JSON.stringify(rule, null, 2)}
                              </pre>
                            </TableCell>
                          </TableRow>
                        ))
                      )}
                    </TableBody>
                  </Table>
                </div>
              )}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}
