"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  ArchiveRestore,
  CheckCircle2,
  Copy,
  FileJson,
  Loader2,
  PackageCheck,
  RefreshCw,
  ShieldAlert,
  UploadCloud,
  XCircle,
} from "lucide-react";
import { toast } from "sonner";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Textarea } from "@/components/ui/textarea";
import {
  createSkillAssetExport,
  createSkillAssetImport,
  distributeSkillAssetImport,
  listSkills,
  listSkillVersions,
  runSkillAssetExport,
  runSkillAssetImport,
  type SkillAssetExportDryRunResult,
  type SkillAssetExportDryRunSuccess,
  type SkillAssetExportRunResult,
  type SkillAssetExportType,
  type SkillAssetImportedSkill,
  type SkillAssetImportDryRunResult,
  type SkillAssetImportRecord,
  type SkillAssetImportRunResult,
  type SkillAssetExportRecord,
  type SkillItem,
} from "@/lib/api";
import {
  activationReplacementNotice,
  buildSkillAssetExportPayload,
  buildSkillAssetImportPayload,
  buildSkillAssetSkillListFilters,
  exportStatusLabel,
  formatSkillAssetWarning,
  importStatusLabel,
  installedSkillModeLabel,
  isExportDryRunFailure,
  isSelectableSkillForAssetExport,
  publishedVersionsForAssetExport,
  skillAssetErrorMessage,
  summarizeInstalledSkills,
  type SkillAssetSelectedItem,
} from "@/lib/skill-assets";

type ExportBusyAction = "load" | "versions" | "preflight" | "export";
type ImportBusyAction = "create" | "import" | "activate" | "distribute";

const DEFAULT_SOURCE_ENV = "local";
const DEFAULT_TARGET_ENV = "staging";

function fmtBytes(raw: number | null | undefined): string {
  if (raw == null || Number.isNaN(raw)) return "-";
  if (raw < 1024) return `${raw} B`;
  if (raw < 1024 * 1024) return `${(raw / 1024).toFixed(1)} KB`;
  return `${(raw / (1024 * 1024)).toFixed(1)} MB`;
}

function shortId(value: string | null | undefined, length = 8): string {
  if (!value) return "-";
  return value.length > length ? `${value.slice(0, length)}...` : value;
}

function StatusBadge({ label, tone = "secondary" }: { label: string; tone?: "secondary" | "success" | "warning" | "destructive" | "outline" }) {
  return <Badge variant={tone}>{label}</Badge>;
}

function StepTitle({ children }: { children: React.ReactNode }) {
  return <h2 className="text-sm font-semibold text-foreground">{children}</h2>;
}

function InlineMeta({ label, value }: { label: string; value: React.ReactNode }) {
  const displayValue = value === null || value === undefined || value === "" ? "-" : value;
  return (
    <div className="min-w-0">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 truncate text-sm font-medium text-foreground">{displayValue}</div>
    </div>
  );
}

function CodeBlockLine({ value }: { value: string | null | undefined }) {
  return (
    <code className="block rounded-sm bg-muted px-2 py-1 text-xs text-foreground">
      {value || "-"}
    </code>
  );
}

function exportStatusTone(status: string | null | undefined): "secondary" | "success" | "destructive" | "outline" {
  if (status === "exported") return "success";
  if (status === "failed") return "destructive";
  if (status === "pending") return "outline";
  return "secondary";
}

function importStatusTone(status: string | null | undefined): "secondary" | "success" | "warning" | "destructive" | "outline" {
  if (status === "activated") return "success";
  if (status === "installed") return "warning";
  if (status === "failed") return "destructive";
  if (status === "pending") return "outline";
  return "secondary";
}

function skippedKbDocsFromPreflight(preflight: SkillAssetExportDryRunSuccess | null): Array<{
  skill_code?: string | null;
  version_label?: string | null;
  doc_id?: string | null;
  title?: string | null;
  file_name?: string | null;
  reason?: string | null;
}> {
  if (!preflight?.manifest.skills?.length) return [];
  return preflight.manifest.skills.flatMap((skill) => {
    const skipped = skill.skipped_kb_docs ?? [];
    return skipped.map((doc) => ({
      skill_code: skill.skill_code,
      version_label: skill.version_label,
      doc_id: doc.doc_id,
      title: doc.title,
      file_name: doc.file_name,
      reason: doc.reason,
    }));
  });
}

function WarningList({ warnings }: { warnings: unknown[] | undefined }) {
  const items = (warnings ?? []).map(formatSkillAssetWarning).filter(Boolean);
  if (!items.length) return null;
  return (
    <Alert className="border-warning-border bg-warning-bg">
      <ShieldAlert className="size-4" />
      <AlertTitle>导入提醒</AlertTitle>
      <AlertDescription>
        <ul className="list-disc space-y-1 pl-4">
          {items.map((item, index) => (
            <li key={`${item}-${index}`}>{item}</li>
          ))}
        </ul>
      </AlertDescription>
    </Alert>
  );
}

function InstalledSkillRows({ skills }: { skills: SkillAssetImportedSkill[] }) {
  if (!skills.length) return null;
  return (
    <div className="overflow-x-auto rounded-sm border border-border">
      <Table className="min-w-[860px]">
        <TableHeader>
          <TableRow>
            <TableHead>能力</TableHead>
            <TableHead className="w-[120px]">目标动作</TableHead>
            <TableHead className="w-[160px]">版本</TableHead>
            <TableHead className="w-[180px]">知识库 / 数据表</TableHead>
            <TableHead>资产哈希</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {skills.map((skill) => (
            <TableRow key={`${skill.skill_id}-${skill.skill_version_id}`}>
              <TableCell>
                <div className="font-medium">{skill.skill_name || skill.skill_code || skill.skill_id}</div>
                <div className="text-xs text-muted-foreground">{skill.skill_code || shortId(skill.skill_id)}</div>
              </TableCell>
              <TableCell>
                <Badge variant={skill.created_skill ? "success" : "warning"}>
                  {installedSkillModeLabel(skill)}
                </Badge>
              </TableCell>
              <TableCell>{skill.version_label || shortId(skill.skill_version_id)}</TableCell>
              <TableCell>
                <span className="text-xs text-muted-foreground">
                  KB {(skill.kb_docs ?? []).length} / 表 {(skill.data_tables ?? []).length}
                </span>
              </TableCell>
              <TableCell>
                <code className="text-xs text-muted-foreground">{skill.asset_skill_hash || "-"}</code>
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

export default function SkillAssetsPage(): JSX.Element {
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillQuery, setSkillQuery] = useState("");
  const [selectedItems, setSelectedItems] = useState<SkillAssetSelectedItem[]>([]);
  const [exportType, setExportType] = useState<SkillAssetExportType>("release");
  const [sourceEnv, setSourceEnv] = useState(DEFAULT_SOURCE_ENV);
  const [targetEnv, setTargetEnv] = useState(DEFAULT_TARGET_ENV);
  const [exportRecord, setExportRecord] = useState<SkillAssetExportRecord | null>(null);
  const [exportDryRun, setExportDryRun] = useState<SkillAssetExportDryRunSuccess | null>(null);
  const [exportResult, setExportResult] = useState<SkillAssetExportRunResult | null>(null);
  const [exportError, setExportError] = useState<string | null>(null);
  const [exportBusy, setExportBusy] = useState<ExportBusyAction | null>(null);
  const [loadingVersionSkillId, setLoadingVersionSkillId] = useState<string | null>(null);

  const [manifestPath, setManifestPath] = useState("");
  const [sourceGitRepo, setSourceGitRepo] = useState("");
  const [sourceGitCommitSha, setSourceGitCommitSha] = useState("");
  const [importRecord, setImportRecord] = useState<SkillAssetImportRecord | null>(null);
  const [importDryRun, setImportDryRun] = useState<SkillAssetImportDryRunResult | null>(null);
  const [installResult, setInstallResult] = useState<SkillAssetImportRunResult | null>(null);
  const [importError, setImportError] = useState<string | null>(null);
  const [importBusy, setImportBusy] = useState<ImportBusyAction | null>(null);
  const [activateDialogOpen, setActivateDialogOpen] = useState(false);

  const candidateSkills = useMemo(() => {
    const query = skillQuery.trim().toLowerCase();
    const selectable = skills.filter(isSelectableSkillForAssetExport);
    if (!query) return selectable;
    return selectable.filter((skill) => {
      const haystack = `${skill.skill_name} ${skill.skill_code} ${skill.skill_category}`.toLowerCase();
      return haystack.includes(query);
    });
  }, [skillQuery, skills]);

  const selectedSkillCodes = useMemo(
    () => new Set(selectedItems.map((item) => item.skill_code || item.skill_id)),
    [selectedItems],
  );

  const skippedKbDocs = useMemo(() => skippedKbDocsFromPreflight(exportDryRun), [exportDryRun]);
  const installedSummary = useMemo(() => summarizeInstalledSkills(installResult), [installResult]);
  const canRunExport = selectedItems.length > 0 && sourceEnv.trim() && (exportType === "backup" || targetEnv.trim());
  const canImportPackage = Boolean(importRecord?.import_id && importDryRun && !importBusy);
  const canActivate = Boolean(importRecord?.import_id && installResult?.skills?.length && !installResult.activated && !importBusy);
  const canDistribute = Boolean(importRecord?.import_id && installResult?.activated && !installResult.distributed && !importBusy);

  const loadSkills = useCallback(async () => {
    setExportBusy("load");
    setExportError(null);
    try {
      const skillList = await listSkills(buildSkillAssetSkillListFilters());
      setSkills(skillList);
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setExportError(message);
      toast.error(message);
    } finally {
      setExportBusy(null);
    }
  }, []);

  useEffect(() => {
    void loadSkills();
  }, [loadSkills]);

  function resetExportResults(): void {
    setExportRecord(null);
    setExportDryRun(null);
    setExportResult(null);
    setExportError(null);
  }

  function removeSelectedItem(skillId: string): void {
    setSelectedItems((prev) => prev.filter((item) => item.skill_id !== skillId));
    resetExportResults();
  }

  async function addSkill(skill: SkillItem): Promise<void> {
    const key = skill.skill_code || skill.skill_id;
    if (selectedSkillCodes.has(key)) {
      toast.info("该能力已在导出清单中");
      return;
    }
    setLoadingVersionSkillId(skill.skill_id);
    setExportError(null);
    try {
      const versions = await listSkillVersions(skill.skill_id);
      const published = publishedVersionsForAssetExport(versions);
      if (!published.length) {
        toast.error("该能力没有已发布版本，不能导出");
        return;
      }
      const version = published[0];
      setSelectedItems((prev) => [
        ...prev,
        {
          skill_id: skill.skill_id,
          skill_name: skill.skill_name,
          skill_code: skill.skill_code,
          skill_version_id: version.skill_version_id,
          version_label: version.version_label,
          required: true,
        },
      ]);
      resetExportResults();
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setExportError(message);
      toast.error(message);
    } finally {
      setLoadingVersionSkillId(null);
    }
  }

  async function runExportPreflight(e?: React.FormEvent): Promise<void> {
    e?.preventDefault();
    if (!canRunExport) {
      setExportError("请先选择要导出的能力，并填写环境信息。");
      return;
    }
    setExportBusy("preflight");
    setExportError(null);
    setExportRecord(null);
    setExportDryRun(null);
    setExportResult(null);
    try {
      const payload = buildSkillAssetExportPayload({
        exportType,
        sourceEnv,
        targetEnv,
        items: selectedItems,
      });
      const record = await createSkillAssetExport(payload);
      setExportRecord(record);
      const dryRun = await runSkillAssetExport(record.export_id, { dry_run: true }) as SkillAssetExportDryRunResult;
      if (isExportDryRunFailure(dryRun)) {
        const message = skillAssetErrorMessage(dryRun.error);
        setExportError(message);
        toast.error(message);
        return;
      }
      setExportDryRun(dryRun);
      toast.success("导出预检查通过");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setExportError(message);
      toast.error(message);
    } finally {
      setExportBusy(null);
    }
  }

  async function runExport(): Promise<void> {
    if (!exportRecord || !exportDryRun) {
      await runExportPreflight();
      return;
    }
    setExportBusy("export");
    setExportError(null);
    try {
      const result = await runSkillAssetExport(exportRecord.export_id, { dry_run: false }) as SkillAssetExportRunResult;
      setExportResult(result);
      if (result.relative_manifest_path || result.manifest_path) {
        setManifestPath(result.relative_manifest_path || result.manifest_path);
      }
      toast.success("资产包已生成");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setExportError(message);
      toast.error(message);
    } finally {
      setExportBusy(null);
    }
  }

  async function copyText(value: string | null | undefined): Promise<void> {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      toast.success("已复制");
    } catch {
      toast.error("复制失败");
    }
  }

  function resetImportResults(): void {
    setImportRecord(null);
    setImportDryRun(null);
    setInstallResult(null);
    setImportError(null);
  }

  async function runImportPreflight(e?: React.FormEvent): Promise<void> {
    e?.preventDefault();
    if (!manifestPath.trim()) {
      setImportError(skillAssetErrorMessage("manifest_path_required"));
      return;
    }
    setImportBusy("create");
    setImportError(null);
    setImportRecord(null);
    setImportDryRun(null);
    setInstallResult(null);
    try {
      const record = await createSkillAssetImport(buildSkillAssetImportPayload({
        manifest_path: manifestPath,
        source_git_repo: sourceGitRepo,
        source_git_commit_sha: sourceGitCommitSha,
      }));
      setImportRecord(record);
      const dryRun = await runSkillAssetImport(record.import_id, { dry_run: true, activate: false }) as SkillAssetImportDryRunResult;
      setImportDryRun(dryRun);
      toast.success("导入预检查通过");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setImportError(message);
      toast.error(message);
    } finally {
      setImportBusy(null);
    }
  }

  async function importPackage(): Promise<void> {
    if (!importRecord) return;
    setImportBusy("import");
    setImportError(null);
    try {
      const result = await runSkillAssetImport(importRecord.import_id, { dry_run: false, activate: false }) as SkillAssetImportRunResult;
      setInstallResult(result);
      toast.success("资产包已导入到暂存区");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setImportError(message);
      toast.error(message);
    } finally {
      setImportBusy(null);
    }
  }

  async function activateImport(): Promise<void> {
    if (!importRecord) return;
    setImportBusy("activate");
    setImportError(null);
    try {
      const result = await runSkillAssetImport(importRecord.import_id, { dry_run: false, activate: true }) as SkillAssetImportRunResult;
      setInstallResult(result);
      setActivateDialogOpen(false);
      toast.success("导入版本已激活");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setImportError(message);
      toast.error(message);
    } finally {
      setImportBusy(null);
    }
  }

  async function distributeImport(): Promise<void> {
    if (!importRecord) return;
    if (!confirm("确认分发为系统能力？分发后普通用户将可直接使用这些已激活能力。")) return;
    setImportBusy("distribute");
    setImportError(null);
    try {
      const result = await distributeSkillAssetImport(importRecord.import_id, { distribution_scope: "system" });
      setInstallResult(result);
      toast.success("已分发为系统能力");
    } catch (error) {
      const message = skillAssetErrorMessage(error);
      setImportError(message);
      toast.error(message);
    } finally {
      setImportBusy(null);
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "能力资产" }]} />
      <Main className="space-y-6">
        <section className="rounded-lg border border-border bg-card px-6 py-6">
          <div className="flex flex-col gap-5 lg:flex-row lg:items-end lg:justify-between">
            <div className="space-y-3">
              <Badge variant="outline" className="bg-card">能力资产</Badge>
              <div className="space-y-2">
                <h1 className="text-3xl font-semibold tracking-tight text-foreground">能力资产</h1>
                <p className="max-w-3xl text-sm leading-6 text-muted-foreground">
                  生成可进入资产仓库的能力发布包，或从已同步的 manifest 导入、激活并显式分发到当前环境。
                </p>
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button asChild variant="outline">
                <Link href="/releases">
                  <ArchiveRestore className="mr-2 size-4" />
                  发布中心
                </Link>
              </Button>
              <Button type="button" variant="outline" onClick={() => void loadSkills()} disabled={exportBusy === "load"}>
                {exportBusy === "load" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <RefreshCw className="mr-2 size-4" />}
                刷新能力
              </Button>
            </div>
          </div>
        </section>

        <Tabs defaultValue="export" className="space-y-4">
          <TabsList>
            <TabsTrigger value="export">生成资产包</TabsTrigger>
            <TabsTrigger value="import">导入 / 激活 / 分发</TabsTrigger>
          </TabsList>

          <TabsContent value="export" className="space-y-4">
            {exportError ? (
              <Alert variant="destructive">
                <XCircle className="size-4" />
                <AlertTitle>导出流程异常</AlertTitle>
                <AlertDescription>{exportError}</AlertDescription>
              </Alert>
            ) : null}

            <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_420px]">
              <PageSectionCard
                title="选择能力"
                description="候选列表只请求当前可用版本，避免归档和被替换的能力混入导出。"
              >
                <div className="space-y-4 px-6 py-5">
                  <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    <Input
                      value={skillQuery}
                      onChange={(event) => setSkillQuery(event.target.value)}
                      placeholder="搜索名称、code、分类"
                      className="sm:max-w-[360px]"
                    />
                    <Badge variant="secondary" className="w-fit">候选 {candidateSkills.length}</Badge>
                  </div>

                  {candidateSkills.length ? (
                    <div className="overflow-x-auto rounded-sm border border-border">
                      <Table className="min-w-[760px]">
                        <TableHeader>
                          <TableRow>
                            <TableHead>能力</TableHead>
                            <TableHead className="w-[150px]">当前版本</TableHead>
                            <TableHead className="w-[140px]">分类</TableHead>
                            <TableHead className="w-[130px]">操作</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {candidateSkills.map((skill) => {
                            const isSelected = selectedSkillCodes.has(skill.skill_code || skill.skill_id);
                            const loadingVersion = loadingVersionSkillId === skill.skill_id;
                            return (
                              <TableRow key={skill.skill_id}>
                                <TableCell>
                                  <div className="font-medium">{skill.skill_name}</div>
                                  <div className="text-xs text-muted-foreground">{skill.skill_code}</div>
                                </TableCell>
                                <TableCell>{skill.published_version || skill.current_version || "-"}</TableCell>
                                <TableCell>{skill.skill_category || "-"}</TableCell>
                                <TableCell>
                                  <Button
                                    type="button"
                                    size="sm"
                                    variant={isSelected ? "secondary" : "outline"}
                                    disabled={isSelected || loadingVersion}
                                    onClick={() => void addSkill(skill)}
                                  >
                                    {loadingVersion ? <Loader2 className="mr-2 size-4 animate-spin" /> : <PackageCheck className="mr-2 size-4" />}
                                    {isSelected ? "已选择" : "加入"}
                                  </Button>
                                </TableCell>
                              </TableRow>
                            );
                          })}
                        </TableBody>
                      </Table>
                    </div>
                  ) : (
                    <EmptyState
                      icon={<PackageCheck />}
                      title={exportBusy === "load" ? "正在加载能力" : "暂无可导出能力"}
                      description="候选必须是当前发布、未归档、未被替换的能力。"
                    />
                  )}
                </div>
              </PageSectionCard>

              <PageSectionCard title="导出设置" description="release 包需要目标环境；backup 包可只保留来源环境。">
                <form className="space-y-4 px-6 py-5" onSubmit={(event) => void runExportPreflight(event)}>
                  <div className="space-y-2">
                    <Label>类型</Label>
                    <Select
                      value={exportType}
                      onValueChange={(value) => {
                        setExportType(value as SkillAssetExportType);
                        resetExportResults();
                      }}
                    >
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="release">release</SelectItem>
                        <SelectItem value="backup">backup</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1">
                    <div className="space-y-2">
                      <Label>来源环境</Label>
                      <Input value={sourceEnv} onChange={(event) => { setSourceEnv(event.target.value); resetExportResults(); }} />
                    </div>
                    <div className="space-y-2">
                      <Label>目标环境</Label>
                      <Input
                        value={targetEnv}
                        onChange={(event) => { setTargetEnv(event.target.value); resetExportResults(); }}
                        disabled={exportType === "backup"}
                        placeholder={exportType === "backup" ? "backup 可留空" : "staging / production"}
                      />
                    </div>
                  </div>

                  <div className="rounded-sm border border-border bg-muted/30 p-3">
                    <div className="mb-2 flex items-center justify-between gap-2">
                      <StepTitle>导出清单</StepTitle>
                      <Badge variant="secondary">{selectedItems.length} 个能力</Badge>
                    </div>
                    {selectedItems.length ? (
                      <div className="space-y-2">
                        {selectedItems.map((item) => (
                          <div key={item.skill_id} className="flex items-start justify-between gap-3 rounded-sm border border-border bg-card px-3 py-2">
                            <div className="min-w-0">
                              <div className="truncate text-sm font-medium">{item.skill_name || item.skill_code}</div>
                              <div className="truncate text-xs text-muted-foreground">
                                {item.skill_code} / {item.version_label || shortId(item.skill_version_id)}
                              </div>
                            </div>
                            <Button type="button" size="sm" variant="ghost" onClick={() => removeSelectedItem(item.skill_id)}>
                              移除
                            </Button>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <p className="text-sm text-muted-foreground">尚未选择能力。</p>
                    )}
                  </div>

                  <div className="flex flex-wrap gap-2">
                    <Button type="submit" disabled={!canRunExport || exportBusy === "preflight" || exportBusy === "export"}>
                      {exportBusy === "preflight" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <CheckCircle2 className="mr-2 size-4" />}
                      预检查
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      disabled={!exportDryRun || exportBusy === "export"}
                      onClick={() => void runExport()}
                    >
                      {exportBusy === "export" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <FileJson className="mr-2 size-4" />}
                      生成资产包
                    </Button>
                  </div>
                </form>
              </PageSectionCard>
            </div>

            {exportDryRun ? (
              <PageSectionCard title="导出预检查" description="预检查会完整打包并计算哈希，大包可能耗时。">
                <div className="space-y-4 px-6 py-5">
                  <div className="grid gap-3 md:grid-cols-4">
                    <InlineMeta label="Export ID" value={shortId(exportDryRun.export_id, 12)} />
                    <InlineMeta label="能力数" value={exportDryRun.summary.skill_count ?? exportDryRun.manifest.skills?.length ?? 0} />
                    <InlineMeta label="文件数" value={exportDryRun.summary.file_count ?? 0} />
                    <InlineMeta label="总大小" value={fmtBytes(exportDryRun.summary.total_size_bytes)} />
                  </div>
                  <div className="grid gap-3 md:grid-cols-2">
                    <InlineMeta label="package_hash" value={<code>{exportDryRun.manifest.package_hash || "-"}</code>} />
                    <InlineMeta label="目标环境" value={exportDryRun.manifest.target_env || "-"} />
                  </div>

                  {skippedKbDocs.length ? (
                    <Alert className="border-warning-border bg-warning-bg">
                      <ShieldAlert className="size-4" />
                      <AlertTitle>部分知识库不会进入资产包</AlertTitle>
                      <AlertDescription>
                        <div className="space-y-2">
                          <p>预检查发现 {skippedKbDocs.length} 个 KB 文档被跳过。</p>
                          <div className="overflow-x-auto rounded-sm border border-border bg-card">
                            <Table className="min-w-[760px]">
                              <TableHeader>
                                <TableRow>
                                  <TableHead>能力</TableHead>
                                  <TableHead>文档</TableHead>
                                  <TableHead>原因</TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {skippedKbDocs.map((doc, index) => (
                                  <TableRow key={`${doc.doc_id || doc.file_name || "doc"}-${index}`}>
                                    <TableCell>{doc.skill_code || "-"}</TableCell>
                                    <TableCell>{doc.title || doc.file_name || doc.doc_id || "-"}</TableCell>
                                    <TableCell>{doc.reason || "-"}</TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          </div>
                        </div>
                      </AlertDescription>
                    </Alert>
                  ) : null}

                  {exportDryRun.manifest.skills?.length ? (
                    <div className="overflow-x-auto rounded-sm border border-border">
                      <Table className="min-w-[960px]">
                        <TableHeader>
                          <TableRow>
                            <TableHead>能力</TableHead>
                            <TableHead className="w-[140px]">版本</TableHead>
                            <TableHead className="w-[170px]">KB / 数据表</TableHead>
                            <TableHead>资产路径</TableHead>
                            <TableHead>asset_skill_hash</TableHead>
                          </TableRow>
                        </TableHeader>
                        <TableBody>
                          {exportDryRun.manifest.skills.map((skill) => (
                            <TableRow key={`${skill.skill_id}-${skill.skill_version_id}`}>
                              <TableCell>{skill.skill_code || skill.skill_id || "-"}</TableCell>
                              <TableCell>{skill.version_label || "-"}</TableCell>
                              <TableCell>
                                KB {(skill.kb_docs ?? []).length} / 表 {(skill.data_tables ?? []).length}
                              </TableCell>
                              <TableCell>{skill.asset_path || "-"}</TableCell>
                              <TableCell><code className="text-xs text-muted-foreground">{skill.asset_skill_hash || "-"}</code></TableCell>
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </div>
                  ) : null}
                </div>
              </PageSectionCard>
            ) : null}

            {exportResult ? (
              <PageSectionCard title="生成结果" description="提交并推送资产仓库，由 SKILL_ASSET_REPO_ROOT 配置；目标环境用相对 manifest 路径导入。">
                <div className="space-y-4 px-6 py-5">
                  <Alert className="border-success-border bg-success-bg">
                    <CheckCircle2 className="size-4" />
                    <AlertTitle>资产包已生成</AlertTitle>
                    <AlertDescription>请确认资产仓库已同步到目标环境后再执行导入。</AlertDescription>
                  </Alert>
                  <div className="grid gap-3 md:grid-cols-3">
                    <InlineMeta label="状态" value={<StatusBadge label={exportStatusLabel(exportRecord?.status || "exported")} tone={exportStatusTone(exportRecord?.status || "exported")} />} />
                    <InlineMeta label="package_hash" value={<code>{exportResult.package_hash || "-"}</code>} />
                    <InlineMeta label="relative_manifest_path" value={exportResult.relative_manifest_path || "-"} />
                  </div>
                  <div className="space-y-2">
                    <div className="flex items-center justify-between gap-2">
                      <Label>导入路径</Label>
                      <Button type="button" size="sm" variant="outline" onClick={() => void copyText(exportResult.relative_manifest_path || exportResult.manifest_path)}>
                        <Copy className="mr-2 size-4" />
                        复制
                      </Button>
                    </div>
                    <CodeBlockLine value={exportResult.relative_manifest_path || exportResult.manifest_path} />
                  </div>
                  <div className="space-y-2">
                    <Label>manifest_path</Label>
                    <CodeBlockLine value={exportResult.manifest_path} />
                  </div>
                </div>
              </PageSectionCard>
            ) : null}
          </TabsContent>

          <TabsContent value="import" className="space-y-4">
            {importError ? (
              <Alert variant="destructive">
                <XCircle className="size-4" />
                <AlertTitle>导入流程异常</AlertTitle>
                <AlertDescription>{importError}</AlertDescription>
              </Alert>
            ) : null}

            <div className="grid gap-4 xl:grid-cols-[420px_minmax(0,1fr)]">
              <PageSectionCard title="导入 manifest" description="manifest 路径相对于 SKILL_ASSET_REPO_ROOT，可从生成结果直接带入。">
                <form className="space-y-4 px-6 py-5" onSubmit={(event) => void runImportPreflight(event)}>
                  <div className="space-y-2">
                    <Label>manifest 路径</Label>
                    <Textarea
                      value={manifestPath}
                      onChange={(event) => { setManifestPath(event.target.value); resetImportResults(); }}
                      placeholder="releases/<export_id>/manifest.json"
                      className="min-h-[88px]"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>来源 Git 仓库</Label>
                    <Input
                      value={sourceGitRepo}
                      onChange={(event) => { setSourceGitRepo(event.target.value); resetImportResults(); }}
                      placeholder="可选"
                    />
                  </div>
                  <div className="space-y-2">
                    <Label>来源 Git Commit</Label>
                    <Input
                      value={sourceGitCommitSha}
                      onChange={(event) => { setSourceGitCommitSha(event.target.value); resetImportResults(); }}
                      placeholder="可选"
                    />
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <Button type="submit" disabled={!manifestPath.trim() || importBusy === "create"}>
                      {importBusy === "create" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <CheckCircle2 className="mr-2 size-4" />}
                      预检查
                    </Button>
                    <Button type="button" variant="outline" onClick={() => void copyText(manifestPath)} disabled={!manifestPath.trim()}>
                      <Copy className="mr-2 size-4" />
                      复制路径
                    </Button>
                  </div>
                </form>
              </PageSectionCard>

              <div className="space-y-4">
                <PageSectionCard title="导入预检查" description="目标环境不会被后端强制校验，请在此处人工核对。">
                  <div className="space-y-4 px-6 py-5">
                    {importDryRun ? (
                      <>
                        <div className="grid gap-3 md:grid-cols-4">
                          <InlineMeta label="Import ID" value={shortId(importRecord?.import_id, 12)} />
                          <InlineMeta label="状态" value={<StatusBadge label={importStatusLabel(importRecord?.status || "pending")} tone={importStatusTone(importRecord?.status || "pending")} />} />
                          <InlineMeta label="来源环境" value={importDryRun.source_env || "-"} />
                          <InlineMeta label="目标环境" value={importDryRun.target_env || "-"} />
                        </div>
                        <div className="grid gap-3 md:grid-cols-2">
                          <InlineMeta label="package_hash" value={<code>{importDryRun.package_hash || "-"}</code>} />
                          <InlineMeta label="能力数" value={importDryRun.skill_count ?? importDryRun.skills?.length ?? 0} />
                        </div>
                        {importDryRun.skills?.length ? (
                          <div className="overflow-x-auto rounded-sm border border-border">
                            <Table className="min-w-[860px]">
                              <TableHeader>
                                <TableRow>
                                  <TableHead>能力</TableHead>
                                  <TableHead className="w-[150px]">版本</TableHead>
                                  <TableHead className="w-[170px]">KB / 数据表</TableHead>
                                  <TableHead>asset_skill_hash</TableHead>
                                </TableRow>
                              </TableHeader>
                              <TableBody>
                                {importDryRun.skills.map((skill) => (
                                  <TableRow key={`${skill.skill_code}-${skill.source_version_id}`}>
                                    <TableCell>
                                      <div className="font-medium">{skill.skill_name || skill.skill_code || "-"}</div>
                                      <div className="text-xs text-muted-foreground">{skill.skill_code || "-"}</div>
                                    </TableCell>
                                    <TableCell>{skill.version_label || "-"}</TableCell>
                                    <TableCell>KB {skill.kb_doc_count ?? 0} / 表 {skill.data_table_count ?? 0}</TableCell>
                                    <TableCell><code className="text-xs text-muted-foreground">{skill.asset_skill_hash || "-"}</code></TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          </div>
                        ) : null}
                        <div className="flex flex-wrap gap-2">
                          <Button type="button" onClick={() => void importPackage()} disabled={!canImportPackage}>
                            {importBusy === "import" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <UploadCloud className="mr-2 size-4" />}
                            导入到暂存
                          </Button>
                        </div>
                      </>
                    ) : (
                      <EmptyState
                        icon={<FileJson />}
                        title="等待 manifest 预检查"
                        description="预检查通过后会展示包内能力、目标环境和 package_hash。"
                      />
                    )}
                  </div>
                </PageSectionCard>

                {installResult ? (
                  <PageSectionCard title="导入结果" description="导入只写入暂存资源；激活发布本地版本；分发才会变成系统能力。">
                    <div className="space-y-4 px-6 py-5">
                      <div className="grid gap-3 md:grid-cols-4">
                        <InlineMeta
                          label="状态"
                          value={(
                            <StatusBadge
                              label={installResult.distributed ? "已分发" : installResult.activated ? "已激活，未分发" : "已导入，未激活"}
                              tone={installResult.distributed ? "success" : "warning"}
                            />
                          )}
                        />
                        <InlineMeta label="能力数" value={installedSummary.total} />
                        <InlineMeta label="新建" value={installedSummary.createdCount} />
                        <InlineMeta label="更新现有" value={installedSummary.updatedCount} />
                      </div>
                      <Alert className="border-warning-border bg-warning-bg">
                        <ShieldAlert className="size-4" />
                        <AlertTitle>激活影响</AlertTitle>
                        <AlertDescription>
                          {activationReplacementNotice(installResult.skills)}
                          激活不会自动分发给全员。
                        </AlertDescription>
                      </Alert>
                      <WarningList warnings={installResult.warnings} />
                      <InstalledSkillRows skills={installResult.skills ?? []} />
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          disabled={!canActivate}
                          onClick={() => setActivateDialogOpen(true)}
                        >
                          {importBusy === "activate" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <PackageCheck className="mr-2 size-4" />}
                          激活导入版本
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          disabled={!canDistribute}
                          onClick={() => void distributeImport()}
                        >
                          {importBusy === "distribute" ? <Loader2 className="mr-2 size-4 animate-spin" /> : <ShieldAlert className="mr-2 size-4" />}
                          分发为系统能力
                        </Button>
                      </div>
                    </div>
                  </PageSectionCard>
                ) : null}
              </div>
            </div>
          </TabsContent>
        </Tabs>
      </Main>

      <AlertDialog open={activateDialogOpen} onOpenChange={setActivateDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>确认激活导入版本</AlertDialogTitle>
            <AlertDialogDescription>
              {activationReplacementNotice(installResult?.skills)}
              激活后导入版本会成为当前已发布版本，目标环境同 code 的能力原已发布版本会被下线；激活不会自动全员可见。
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={importBusy === "activate"}>取消</AlertDialogCancel>
            <AlertDialogAction
              disabled={importBusy === "activate"}
              onClick={(event) => {
                event.preventDefault();
                void activateImport();
              }}
            >
              {importBusy === "activate" ? "激活中..." : "确认激活"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
}
