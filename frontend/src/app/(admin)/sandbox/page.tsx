"use client";

import { useEffect, useState } from "react";
import {
  FlaskConical,
  Info,
  Loader2,
  ShieldCheck,
} from "lucide-react";
import { toast } from "sonner";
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
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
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

export default function SandboxPage(): JSX.Element {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [result, setResult] = useState<SandboxRunResult | null>(null);
  const [loadingSkills, setLoadingSkills] = useState(false);
  const [running, setRunning] = useState(false);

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
      toast.error(error instanceof Error ? error.message : "加载技能失败");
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
      toast.error(error instanceof Error ? error.message : "加载版本失败");
      setVersions([]);
    }
  }

  async function onRun(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!selectedFile) {
      toast.warning("请先上传测试文档");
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
      toast.error(error instanceof Error ? error.message : "沙箱运行失败");
    } finally {
      setRunning(false);
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "沙箱测试" }]} />
      <Main className="space-y-6">
        <section className="rounded-[28px] border border-border/70 bg-[radial-gradient(circle_at_top_left,rgba(168,85,247,0.14),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-6 py-6 shadow-sm">
          <div className="grid gap-5 lg:grid-cols-[1.15fr_0.85fr] lg:items-end">
            <div className="space-y-4">
              <Badge variant="outline" className="bg-background/70">Sandbox</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">沙箱测试</h1>
                <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
                  发布前可在这里对 Skill Version 做一次受控试跑，继续沿用原有上传文件与 createSandboxRun 调用。
                </p>
              </div>
              <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                <Badge variant="secondary" className="bg-background/80">可选 Skill {skills.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">可选版本 {versions.length} 个</Badge>
                <Badge variant="secondary" className="bg-background/80">运行模式 {runMode}</Badge>
              </div>
            </div>

            <div className="grid gap-3 sm:grid-cols-3">
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">技能池</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{skills.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">从已存在 Skill 列表中选择。</div>
              </div>
              <div className="rounded-2xl border border-border/70 bg-background/80 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">版本池</div>
                <div className="mt-2 text-2xl font-semibold tracking-tight text-foreground">{versions.length}</div>
                <div className="mt-1 text-xs text-muted-foreground">切换 Skill 后会同步刷新版本。</div>
              </div>
              <div className="rounded-2xl border border-success-border/60 bg-success-bg/60 px-4 py-4 shadow-sm">
                <div className="text-xs font-medium tracking-wide text-muted-foreground">门禁建议</div>
                <div className="mt-2 text-lg font-semibold tracking-tight text-foreground">先跑后发</div>
                <div className="mt-1 text-xs text-muted-foreground">最新沙箱运行通过更利于发布。</div>
              </div>
            </div>
          </div>
        </section>

        <PageSectionCard
          title="沙箱试跑"
          description="先选 Skill Version，再上传测试文档并执行 quick / full 试跑。"
        >
          <div className="space-y-5 px-6 py-5">
            <Alert className="border-info-border bg-info-bg text-info-fg">
              <Info className="h-4 w-4" />
              <AlertDescription>
                发布前建议先完成沙箱试跑。发布门禁要求最新沙箱运行通过。
              </AlertDescription>
            </Alert>

            <form className="flex flex-col gap-4" onSubmit={(e) => void onRun(e)}>
              <div className="flex flex-wrap gap-3 items-start">
                <div>
                  <label className="mb-1.5 block text-sm font-medium">Skill</label>
                  <Select value={skillId || undefined} onValueChange={(value) => void onSkillChange(value)}>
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
                  <label className="mb-1.5 block text-sm font-medium">Skill Version</label>
                  <Select value={skillVersionId || undefined} onValueChange={setSkillVersionId}>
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
                  <label className="mb-1.5 block text-sm font-medium">运行模式</label>
                  <Select value={runMode} onValueChange={(value) => setRunMode(value as "quick" | "full")}>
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
                  <label className="mb-1.5 block text-sm font-medium">KB Snapshot ID</label>
                  <Input
                    className="w-[220px]"
                    placeholder="可选"
                    value={kbSnapshotId}
                    onChange={(e) => setKbSnapshotId(e.target.value)}
                  />
                </div>
              </div>

              <div>
                <label className="mb-1.5 block text-sm font-medium">测试文档（支持 PDF/Word/文本）</label>
                <input
                  type="file"
                  accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                  onChange={(event) => {
                    const file = event.target.files?.[0] ?? null;
                    setSelectedFile(file);
                  }}
                />
                <div className="mt-2">
                  {selectedFile ? <Badge variant="info">{selectedFile.name}</Badge> : <span className="text-muted-foreground">未选择文件</span>}
                </div>
              </div>

              <div>
                <Button type="submit" disabled={running || loadingSkills}>
                  {running ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}
                  运行沙箱
                </Button>
              </div>
            </form>
          </div>
        </PageSectionCard>

        <PageSectionCard
          title="沙箱输出"
          description="Hard blockers、warnings 与命中规则 JSON 继续保持原展示逻辑。"
        >
          <div className="px-6 py-5">
            {!result ? (
              <EmptyState
                icon={<FlaskConical className="h-10 w-10" />}
                title="尚未运行沙箱"
                description="提交一次试跑后，这里会展示 blockers、warnings 和规则命中详情。"
              />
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
                      <Badge variant="success">none</Badge>
                    )}
                  </div>
                </div>

                <div>
                  <span className="font-semibold">Warnings</span>
                  <div className="mt-2 flex flex-wrap gap-2">
                    {result.warnings.length ? (
                      result.warnings.map((item) => (
                        <Badge variant="warning" key={item}>
                          {item}
                        </Badge>
                      ))
                    ) : (
                      <Badge variant="secondary">none</Badge>
                    )}
                  </div>
                </div>

                <div className="rounded-2xl border border-border/70 bg-muted/20 px-4 py-4 text-sm text-muted-foreground">
                  <div className="flex items-center gap-2 font-medium text-foreground">
                    <ShieldCheck className="h-4 w-4 text-muted-foreground" />
                    结果概览
                  </div>
                  <p className="mt-2">
                    命中规则 {result.matched_rules.length} 条，生成 findings {result.generated_findings.length} 条，
                    evidence hits {result.evidence_hits.length} 条。
                  </p>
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
          </div>
        </PageSectionCard>
      </Main>
    </>
  );
}
