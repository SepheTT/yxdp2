"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { toast } from "sonner";
import { ArrowLeft, BookOpenText, ChevronDown, ChevronRight, Eye, FileSpreadsheet, FileText, Loader2, Network, RefreshCw, Upload, AlertTriangle } from "lucide-react";
import {
  chartStudioGetAuthoring,
  chartStudioGetTableBatchDryRunReport,
  chartStudioRunTableBatchDryRun,
  chartStudioUpdateAuthoring,
  chartStudioValidate,
  chartStudioImportPreview,
  chartStudioImportConfirm,
  listSkillPackageFiles,
  readSkillPackageFile,
  uploadSandboxFiles,
  getPublishGateReadinessFromError,
  type ChartAuthoringResponse,
  type ChartTableBatchDryRunReport,
  type ChartValidationResult,
  type ImportPreviewResult,
  type PublishGateReadiness,
  type SkillItem,
  type SkillPackageFile,
  type SkillVersion,
} from "@/lib/api";
import {
  comparePpiRuleDimensions,
  ppiRuleDimensionLabel,
  ppiRuleOperatorLabel,
} from "@/lib/ppi-rule-dimensions";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle, DialogTrigger } from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";
import { Label } from "@/components/ui/label";
import { Separator } from "@/components/ui/separator";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

// Unit-first components
import { ReasoningUnitList, UnitNavigator, createEmptySchema, normalizeReasoningSchema } from "@/components/reasoning-unit";
import type { ReasoningSchema, ValidationIssue } from "@/components/reasoning-unit";

// Reused global panels
import { CaseReadingPanel } from "./CaseReadingPanel";
import { FactBuildingPanel } from "./FactBuildingPanel";
import { InputAssetsPanel } from "./InputAssetsPanel";
import { DraftGeneratorCard } from "./DraftGeneratorCard";
import { DraftPipelineSidebar } from "./DraftPipelineSidebar";
import { ClinicalEventConfigPanel } from "./ClinicalEventConfigPanel";
import { UnitDryRunPanel } from "./UnitDryRunPanel";
import { ChartRulePreviewButton } from "./ChartRulePreviewButton";
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { VersionHistoryPanel } from "@/components/observation/VersionHistoryPanel";
import SkillResourcesOverviewPanel from "@/components/skill-editor/SkillResourcesOverviewPanel";
import ClinicalOverlayGovernancePanel from "@/components/skill-editor/ClinicalOverlayGovernancePanel";
import PublishReadinessChecklistPanel from "@/components/skill-editor/PublishReadinessChecklistPanel";
import { ExternalApiPanel } from "@/components/skill-editor/ExternalApiPanel";

type Props = {
  skillId: string;
  backHref?: string;
};

type WorkbenchTab = "checkpoints" | "evidence" | "release" | "settings";

const WORKBENCH_TABS: WorkbenchTab[] = ["checkpoints", "evidence", "release", "settings"];

function isWorkbenchTab(value: string | null): value is WorkbenchTab {
  return Boolean(value && WORKBENCH_TABS.includes(value as WorkbenchTab));
}

function parseWorkbenchTab(value: string | null): WorkbenchTab {
  return isWorkbenchTab(value) ? value : "checkpoints";
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asRecords(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.filter((item): item is Record<string, unknown> => !!asRecord(item)) : [];
}

function textValue(value: unknown, fallback = "-"): string {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function numberValue(value: unknown): string {
  return typeof value === "number" ? String(value) : textValue(value, "0");
}

function formatPackageFileSize(value: unknown): string {
  const bytes = typeof value === "number" ? value : Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function packageDirectoryLabel(value: string): string {
  if (value === "root") return "包根目录";
  if (value === "compiled") return "编译产物";
  if (value === "source") return "源规则/契约";
  if (value === "source/clinical_dictionaries") return "临床词典";
  if (value === "dependencies") return "依赖声明";
  if (value === "examples") return "示例输入";
  if (value === "expected_outputs") return "预期输出";
  if (value === "signoff") return "签署模板";
  return value;
}

function PackageBackedTableBatchPanel({
  authoring,
  onDryRunPassed,
  mode = "table_batch",
}: {
  authoring: ChartAuthoringResponse;
  onDryRunPassed: () => void;
  mode?: "table_batch" | "prescription_json";
}) {
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [running, setRunning] = useState(false);
  const [reportOpen, setReportOpen] = useState(false);
  const [reportLoading, setReportLoading] = useState(false);
  const [dryRunReport, setDryRunReport] = useState<ChartTableBatchDryRunReport | null>(null);
  const [packageFiles, setPackageFiles] = useState<SkillPackageFile[]>([]);
  const [packageFilesLoading, setPackageFilesLoading] = useState(false);
  const [packageFilesError, setPackageFilesError] = useState<string | null>(null);
  const [packageFilePreview, setPackageFilePreview] = useState<(SkillPackageFile & { content: string }) | null>(null);
  const [packageFilePreviewLoading, setPackageFilePreviewLoading] = useState(false);
  const bundle = asRecord(authoring.authoring) || {};
  const parserPreset = asRecord(bundle.parser_preset) || {};
  const columnMapping = asRecord(parserPreset.column_mapping) || {};
  const compiledDsl = asRecord(authoring.compiled_dsl) || {};
  const rules = asRecords(compiledDsl.rules);
  const readiness = asRecord(authoring.table_batch_readiness) || {};
  const packageId = String(authoring.version.package_id || "").trim();
  const isTableBatchMode = mode === "table_batch";
  const approved = readiness.approved === true;
  const latestRunId = String(readiness.run_id || "");
  const reportViews = asRecord(dryRunReport?.human_facing_views) || {};
  const businessSummary = asRecord(reportViews.business_summary) || {};
  const screeningRows = asRecords(reportViews.prescription_screening_table);
  const hitRows = asRecords(reportViews.rule_hit_detail_table);
  const rulesByDimension = rules.reduce<Record<string, Array<Record<string, unknown>>>>((acc, rule) => {
    const dimension = String(rule.dimension || "unknown");
    acc[dimension] = [...(acc[dimension] || []), rule];
    return acc;
  }, {});
  const dimensions = Object.keys(rulesByDimension).sort(comparePpiRuleDimensions);
  const packageFileGroups = useMemo(() => {
    const grouped = packageFiles.reduce<Record<string, SkillPackageFile[]>>((acc, file) => {
      const key = String(file.directory || "root");
      acc[key] = [...(acc[key] || []), file];
      return acc;
    }, {});
    return Object.keys(grouped)
      .sort((a, b) => packageDirectoryLabel(a).localeCompare(packageDirectoryLabel(b), "zh-CN"))
      .map((directory) => ({ directory, files: grouped[directory].sort((a, b) => a.path.localeCompare(b.path)) }));
  }, [packageFiles]);

  const loadPackageFiles = useCallback(async () => {
    if (!packageId) {
      setPackageFiles([]);
      return;
    }
    setPackageFilesLoading(true);
    setPackageFilesError(null);
    try {
      const result = await listSkillPackageFiles(packageId);
      setPackageFiles(result.files || []);
    } catch (err) {
      setPackageFilesError(err instanceof Error ? err.message : "读取随包资源文件失败");
    } finally {
      setPackageFilesLoading(false);
    }
  }, [packageId]);

  useEffect(() => {
    void loadPackageFiles();
  }, [loadPackageFiles]);

  async function openPackageFile(file: SkillPackageFile): Promise<void> {
    if (!packageId) return;
    setPackageFilePreview(null);
    setPackageFilePreviewLoading(true);
    try {
      const result = await readSkillPackageFile(packageId, file.path);
      setPackageFilePreview(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "读取随包文件失败");
    } finally {
      setPackageFilePreviewLoading(false);
    }
  }

  async function runDryRun(): Promise<void> {
    if (!selectedFile) {
      toast.warning("请先选择一份 xlsx/xls/csv 测试文件");
      return;
    }
    setRunning(true);
    try {
      const [fileId] = await uploadSandboxFiles([selectedFile]);
      if (!fileId) throw new Error("测试文件上传失败");
      const result = await chartStudioRunTableBatchDryRun(authoring.skill_id, { file_id: fileId });
      toast.success("表格批量试跑通过");
      setSelectedFile(null);
      onDryRunPassed();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "表格批量试跑失败");
    } finally {
      setRunning(false);
    }
  }

  async function loadDryRunReport(runId = latestRunId): Promise<void> {
    const normalizedRunId = String(runId || "").trim();
    if (!normalizedRunId) {
      toast.warning("还没有可查看的表格批量试跑记录");
      return;
    }
    setReportOpen(true);
    setReportLoading(true);
    try {
      const result = await chartStudioGetTableBatchDryRunReport(authoring.skill_id, normalizedRunId);
      setDryRunReport(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "读取表格批量试跑报告失败");
    } finally {
      setReportLoading(false);
    }
  }

  return (
    <Card className="border-info-border bg-info-bg">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <FileSpreadsheet className="h-4 w-4 text-info-fg" />
            <CardTitle className="text-base">
              {isTableBatchMode ? "随包表格批量点评" : "随包 PPI-Single 点评"}
            </CardTitle>
          </div>
          <Badge variant={approved || !isTableBatchMode ? "default" : "secondary"}>
            {isTableBatchMode ? (approved ? "试跑已通过" : "发布前需试跑") : "JSON 输入"}
          </Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          <div className="rounded-lg border bg-background px-3 py-2 text-xs border-faint">
            <div className="text-muted-foreground">点评维度</div>
            <div className="mt-1 text-lg font-semibold">{dimensions.length}</div>
          </div>
          <div className="rounded-lg border bg-background px-3 py-2 text-xs border-faint">
            <div className="text-muted-foreground">规则数量</div>
            <div className="mt-1 text-lg font-semibold">{rules.length}</div>
          </div>
          <div className="rounded-lg border bg-background px-3 py-2 text-xs border-faint">
            <div className="text-muted-foreground">参考文献</div>
            <div className="mt-1 text-lg font-semibold">{authoring.kb_bindings.length}</div>
          </div>
          <div className="rounded-lg border bg-background px-3 py-2 text-xs border-faint">
            <div className="text-muted-foreground">资源文件</div>
            <div className="mt-1 text-lg font-semibold">{packageFiles.length}</div>
          </div>
        </div>

        <div className="grid gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(260px,0.6fr)]">
          <div className="space-y-3">
            <div>
              <div className="mb-2 text-sm font-medium">点评维度与规则</div>
              <div className="grid gap-2">
                {dimensions.map((dimension) => (
                  <div key={dimension} className="rounded-lg border bg-background px-3 py-2 border-faint">
                    <div className="flex items-center justify-between gap-2">
                      <div className="font-medium">{ppiRuleDimensionLabel(dimension)}</div>
                      <Badge variant="outline">{rulesByDimension[dimension].length} 条规则</Badge>
                    </div>
                    <div className="mt-2 space-y-1.5">
                      {rulesByDimension[dimension].map((rule) => {
                        const evaluation = asRecord(rule.evaluation) || {};
                        const conditions = asRecords(evaluation.conditions);
                        return (
                          <div key={String(rule.rule_id)} className="rounded-md bg-secondary px-2 py-2 text-xs">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="font-mono text-[11px]">{String(rule.rule_id || "-")}</span>
                              <Badge variant="secondary">{String(rule.rule_group || "-")}</Badge>
                              <Badge variant={rule.runtime_enabled === false ? "outline" : "default"}>
                                {rule.runtime_enabled === false ? "未启用" : "启用"}
                              </Badge>
                            </div>
                            {conditions.length > 0 ? (
                              <div className="mt-1 text-muted-foreground">
                                {String(evaluation.logic || "all").toUpperCase()} · {conditions.map((item) => ppiRuleOperatorLabel(item.op)).join(" / ")}
                              </div>
                            ) : null}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          <div className="space-y-3">
            <div className="rounded-lg border bg-background px-3 py-3 text-xs border-faint">
              <div className="mb-2 text-sm font-medium">{isTableBatchMode ? "表格解析" : "输入适配"}</div>
              <div className="space-y-1.5">
                {isTableBatchMode ? (
                  <>
                    <div className="flex justify-between gap-3"><span className="text-muted-foreground">Sheet</span><span>{String(parserPreset.sheet_name || "-")}</span></div>
                    <div className="flex justify-between gap-3"><span className="text-muted-foreground">分组键</span><span>{String(parserPreset.prescription_group_key || "序号")}</span></div>
                    <div className="flex justify-between gap-3"><span className="text-muted-foreground">列映射</span><span>{Object.keys(columnMapping).length} 项</span></div>
                  </>
                ) : (
                  <>
                    <div className="flex justify-between gap-3"><span className="text-muted-foreground">输入模式</span><span>JSON records[]</span></div>
                    <div className="flex justify-between gap-3"><span className="text-muted-foreground">运行适配</span><span>{String(authoring.version.runtime_adapter || authoring.runtime_adapter || "-")}</span></div>
                    <div className="text-muted-foreground">规则、词典、证据和报告模板继承 PPI 表格批量点评随包；仅输入与对外结果投影不同。</div>
                  </>
                )}
              </div>
            </div>
            <div className="rounded-lg border bg-background px-3 py-3 text-xs border-faint">
              <div className="mb-2 text-sm font-medium">参考文献</div>
              <div className={authoring.kb_bindings.length > 0 ? "text-success-fg" : "text-warning-fg"}>
                已绑定 {authoring.kb_bindings.length} 篇
              </div>
              <div className="mt-2 max-h-24 space-y-1 overflow-auto text-muted-foreground">
                {authoring.kb_bindings.slice(0, 8).map((binding) => (
                  <div key={binding.binding_id} className="truncate">{binding.doc_title}</div>
                ))}
              </div>
            </div>
            <div className="rounded-lg border bg-background px-3 py-3 text-xs border-faint">
              <div className="mb-2 flex items-center justify-between gap-2">
                <div className="text-sm font-medium">随包资源文件</div>
                <Button
                  type="button"
                  size="sm"
                  variant="ghost"
                  className="h-7 px-2"
                  disabled={packageFilesLoading}
                  onClick={() => void loadPackageFiles()}
                >
                  {packageFilesLoading ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <RefreshCw className="h-3.5 w-3.5" />
                  )}
                </Button>
              </div>
              <div className="mb-2 text-muted-foreground">
                这里展示当前技能随包携带的规则、词典、编译产物和签署模板。
              </div>
              {packageFilesError ? (
                <div className="rounded-md bg-danger-bg px-2 py-2 text-destructive">{packageFilesError}</div>
              ) : packageFilesLoading && packageFiles.length === 0 ? (
                <div className="flex items-center gap-2 py-3 text-muted-foreground">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  正在读取资源文件...
                </div>
              ) : packageFiles.length === 0 ? (
                <div className="py-3 text-muted-foreground">暂无可显示的资源文件。</div>
              ) : (
                <div className="max-h-72 space-y-3 overflow-y-auto pr-1">
                  {packageFileGroups.map((group) => (
                    <div key={group.directory}>
                      <div className="mb-1 flex items-center justify-between gap-2 text-[11px] font-medium text-muted-foreground">
                        <span>{packageDirectoryLabel(group.directory)}</span>
                        <span>{group.files.length} 个</span>
                      </div>
                      <div className="space-y-1">
                        {group.files.map((file) => (
                          <button
                            key={file.path}
                            type="button"
                            className="flex w-full items-start gap-2 rounded-md border px-2 py-2 text-left hover:bg-secondary border-faint"
                            onClick={() => void openPackageFile(file)}
                          >
                            <FileText className="mt-0.5 h-3.5 w-3.5 flex-none text-muted-foreground" />
                            <span className="min-w-0 flex-1">
                              <span className="block truncate font-mono text-[11px]">{file.path}</span>
                              <span className="text-[11px] text-muted-foreground">{formatPackageFileSize(file.size_bytes)}</span>
                            </span>
                            <Eye className="mt-0.5 h-3.5 w-3.5 flex-none text-muted-foreground" />
                          </button>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
            {isTableBatchMode ? (
              <div className="rounded-lg border bg-background px-3 py-3 text-xs border-faint">
                <div className="mb-2 text-sm font-medium">发布试跑</div>
                <div className="space-y-2">
                  <div className="text-muted-foreground">
                    {approved
                      ? "最近一次试跑已通过"
                      : "发布前需用真实表格跑通表格批量流程。"}
                  </div>
                  <input
                    type="file"
                    accept=".xlsx,.xls,.csv"
                    disabled={running}
                    onChange={(event) => setSelectedFile(event.target.files?.[0] ?? null)}
                    className="block w-full text-xs"
                  />
                  <Button type="button" size="sm" className="w-full" disabled={running || !selectedFile} onClick={() => void runDryRun()}>
                    {running ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <Upload className="mr-1 h-3.5 w-3.5" />}
                    {running ? "试跑中..." : "上传并运行试跑"}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    className="w-full"
                    disabled={!latestRunId || reportLoading}
                    onClick={() => void loadDryRunReport()}
                  >
                    {reportLoading ? <Loader2 className="mr-1 h-3.5 w-3.5 animate-spin" /> : <BookOpenText className="mr-1 h-3.5 w-3.5" />}
                    查看试跑报告
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
        </div>
        <DebugInfoPanel
          title="高级信息"
          description="用于排障和发布核对的版本标识，默认不影响日常编辑。"
          items={[
            { label: "Package ID", value: authoring.version.package_id, copyable: true },
            { label: "Method version", value: authoring.version.method_version },
            { label: "Compile hash", value: authoring.version.method_compile_hash, copyable: true },
            { label: "Support status", value: authoring.version.support_status || "pilot" },
            { label: "Runtime adapter", value: authoring.version.runtime_adapter || authoring.runtime_adapter },
            { label: "最近试跑 Run ID", value: latestRunId, copyable: true },
          ]}
        />
      </CardContent>
      <Dialog open={reportOpen} onOpenChange={setReportOpen}>
        <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1280px]">
          <DialogHeader>
            <DialogTitle>表格批量试跑报告</DialogTitle>
            <DialogDescription>
              读取最近一次发布前试跑的业务摘要和命中明细。
            </DialogDescription>
          </DialogHeader>
          {reportLoading ? (
            <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在读取试跑报告...
            </div>
          ) : dryRunReport ? (
            <div className="min-h-0 flex-1 space-y-5 overflow-y-auto pr-1">
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
                <div className="rounded-lg border px-3 py-2 border-faint">
                  <div className="text-xs text-muted-foreground">审核序号数</div>
                  <div className="mt-1 text-lg font-semibold">{numberValue(businessSummary.reviewed_patient_count)}</div>
                </div>
                <div className="rounded-lg border px-3 py-2 border-faint">
                  <div className="text-xs text-muted-foreground">处方/药品行</div>
                  <div className="mt-1 text-lg font-semibold">{numberValue(businessSummary.reviewed_prescription_count)}</div>
                </div>
                <div className="rounded-lg border px-3 py-2 border-faint">
                  <div className="text-xs text-muted-foreground">命中处方数</div>
                  <div className="mt-1 text-lg font-semibold">{numberValue(businessSummary.rule_hit_prescription_count)}</div>
                </div>
                <div className="rounded-lg border px-3 py-2 border-faint">
                  <div className="text-xs text-muted-foreground">命中序号数</div>
                  <div className="mt-1 text-lg font-semibold">{numberValue(businessSummary.rule_hit_patient_count)}</div>
                </div>
                <div className="rounded-lg border px-3 py-2 border-faint">
                  <div className="text-xs text-muted-foreground">命中率</div>
                  <div className="mt-1 text-lg font-semibold">{numberValue(businessSummary.rule_hit_rate_percent)}%</div>
                </div>
              </div>

              <div>
                <div className="mb-2 text-sm font-medium">处方筛查明细表</div>
                <div className="overflow-x-auto rounded-lg border border-faint">
                  <table className="w-full min-w-[1120px] text-left text-xs">
                    <thead className="bg-secondary text-muted-foreground">
                      <tr>
                        <th className="px-2 py-2">序号</th>
                        <th className="px-2 py-2">处方号</th>
                        <th className="px-2 py-2">患者ID</th>
                        <th className="px-2 py-2">科室</th>
                        <th className="px-2 py-2">诊断</th>
                        <th className="px-2 py-2">PPI药品名称及用法用量</th>
                        <th className="px-2 py-2">筛查状态</th>
                        <th className="px-2 py-2">存在问题</th>
                      </tr>
                    </thead>
                    <tbody>
                      {screeningRows.slice(0, 20).map((row, index) => (
                        <tr key={`${textValue(row.serial_no)}-${index}`} className="border-t align-top border-faint">
                          <td className="px-2 py-2">{textValue(row.serial_no)}</td>
                          <td className="px-2 py-2">{textValue(row.prescription_no)}</td>
                          <td className="px-2 py-2">{textValue(row.patient_id)}</td>
                          <td className="px-2 py-2">{textValue(row.department)}</td>
                          <td className="px-2 py-2">{textValue(row.diagnoses)}</td>
                          <td className="px-2 py-2">{textValue(row.ppi_medications)}</td>
                          <td className="px-2 py-2">{textValue(row.screening_status)}</td>
                          <td className="px-2 py-2">{textValue(row.issue_summary)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {screeningRows.length > 20 ? (
                  <div className="mt-1 text-xs text-muted-foreground">仅显示前 20 行，共 {screeningRows.length} 行。</div>
                ) : null}
              </div>

              <div>
                <div className="mb-2 text-sm font-medium">规则命中处方明细表</div>
                <div className="overflow-x-auto rounded-lg border border-faint">
                  <table className="w-full min-w-[1040px] text-left text-xs">
                    <thead className="bg-secondary text-muted-foreground">
                      <tr>
                        <th className="px-2 py-2">序号</th>
                        <th className="px-2 py-2">处方号</th>
                        <th className="px-2 py-2">患者ID</th>
                        <th className="px-2 py-2">科室</th>
                        <th className="px-2 py-2">诊断</th>
                        <th className="px-2 py-2">PPI药品名称及用法用量</th>
                        <th className="px-2 py-2">存在问题</th>
                      </tr>
                    </thead>
                    <tbody>
                      {hitRows.slice(0, 20).map((row, index) => (
                        <tr key={`${textValue(row.serial_no)}-${index}`} className="border-t align-top border-faint">
                          <td className="px-2 py-2">{textValue(row.serial_no)}</td>
                          <td className="px-2 py-2">{textValue(row.prescription_no)}</td>
                          <td className="px-2 py-2">{textValue(row.patient_id)}</td>
                          <td className="px-2 py-2">{textValue(row.department)}</td>
                          <td className="px-2 py-2">{textValue(row.diagnoses)}</td>
                          <td className="px-2 py-2">{textValue(row.ppi_medications)}</td>
                          <td className="px-2 py-2">{textValue(row.issue_summary)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                {hitRows.length > 20 ? (
                  <div className="mt-1 text-xs text-muted-foreground">仅显示前 20 行，共 {hitRows.length} 行。</div>
                ) : null}
              </div>
            </div>
          ) : (
            <div className="py-8 text-sm text-muted-foreground">暂无可展示的试跑报告。</div>
          )}
        </DialogContent>
      </Dialog>
      <Dialog open={!!packageFilePreview || packageFilePreviewLoading} onOpenChange={(open) => { if (!open) setPackageFilePreview(null); }}>
        <DialogContent className="flex max-h-[90vh] w-[96vw] max-w-none flex-col overflow-hidden sm:max-w-[1100px]">
          <DialogHeader>
            <DialogTitle className="break-all text-base">{packageFilePreview?.path || "随包文件"}</DialogTitle>
            <DialogDescription>
              {packageFilePreview
                ? `${packageDirectoryLabel(packageFilePreview.directory)} · ${formatPackageFileSize(packageFilePreview.size_bytes)}`
                : "正在读取随包文件内容。"}
            </DialogDescription>
          </DialogHeader>
          {packageFilePreviewLoading && !packageFilePreview ? (
            <div className="flex items-center gap-2 py-8 text-sm text-muted-foreground">
              <Loader2 className="h-4 w-4 animate-spin" />
              正在读取文件内容...
            </div>
          ) : (
            <pre className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap break-words rounded-md bg-secondary p-4 font-mono text-xs leading-5">
              {packageFilePreview?.content || ""}
            </pre>
          )}
        </DialogContent>
      </Dialog>
    </Card>
  );
}

export function ChartSkillWorkbenchV2({ skillId, backHref }: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [activeWorkbenchTab, setActiveWorkbenchTab] = useState<WorkbenchTab>(() =>
    parseWorkbenchTab(searchParams.get("workbench_tab")),
  );
  const warnedInvalidWorkbenchTabRef = useRef<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [publishReadiness, setPublishReadiness] = useState<PublishGateReadiness | null>(null);
  const [externalApiOpen, setExternalApiOpen] = useState(false);
  const [authoring, setAuthoring] = useState<ChartAuthoringResponse | null>(null);
  const [validation, setValidation] = useState<ChartValidationResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Draft fields
  const [clinicalIntent, setClinicalIntent] = useState("");
  const [logicNotes, setLogicNotes] = useState("");
  const [enabledExtensions, setEnabledExtensions] = useState<string[]>([]);
  const [requiredCaseViews, setRequiredCaseViews] = useState<string[]>([]);
  const [eventTrigger, setEventTrigger] = useState<Record<string, unknown>>({});
  const [inputSchema, setInputSchema] = useState<Record<string, unknown>>({});
  const [dirty, setDirty] = useState(false);

  // Reasoning schema state
  const [reasoningSchema, setReasoningSchema] = useState<ReasoningSchema>(createEmptySchema());

  // Section collapse state
  const [overviewExpanded, setOverviewExpanded] = useState(true);
  const [globalExpanded, setGlobalExpanded] = useState(false);
  const [activeUnitId, setActiveUnitId] = useState<string | null>(null);
  const isClinicalEvent = authoring?.clinical_mode === "clinical_event";

  const buildInputSchemaPayload = useCallback(() => {
    const fields = Array.isArray(inputSchema.fields)
      ? inputSchema.fields.filter((item) => item && typeof item === "object")
      : [];
    return {
      ...inputSchema,
      schema_id: typeof inputSchema.schema_id === "string" && inputSchema.schema_id.trim()
        ? inputSchema.schema_id
        : "clinical_event_input_v1",
      source: typeof inputSchema.source === "string" && inputSchema.source.trim()
        ? inputSchema.source
        : "general",
      fields,
    } as Record<string, unknown>;
  }, [inputSchema]);

  const buildEventTriggerPayload = useCallback(() => {
    const supportedEventTypes = Array.isArray(eventTrigger.supported_event_types)
      ? eventTrigger.supported_event_types
          .map((item) => String(item || "").trim())
          .filter(Boolean)
      : [];
    return {
      ...eventTrigger,
      trigger_type: typeof eventTrigger.trigger_type === "string" && eventTrigger.trigger_type.trim()
        ? eventTrigger.trigger_type
        : "manual_event",
      dispatch_mode: typeof eventTrigger.dispatch_mode === "string" && eventTrigger.dispatch_mode.trim()
        ? eventTrigger.dispatch_mode
        : "manual",
      summary_field: typeof eventTrigger.summary_field === "string" && eventTrigger.summary_field.trim()
        ? eventTrigger.summary_field
        : "event_summary",
      supported_event_types: supportedEventTypes,
    } as Record<string, unknown>;
  }, [eventTrigger]);

  // ── Load ──
  const loadAuthoring = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await chartStudioGetAuthoring(skillId);
      setAuthoring(data);
      setClinicalIntent(data.version.clinical_intent || "");
      setLogicNotes(data.version.logic_notes || "");
      setEnabledExtensions(data.enabled_extensions || []);
      setRequiredCaseViews(data.required_case_views || []);
      setEventTrigger(data.event_trigger && typeof data.event_trigger === "object" ? data.event_trigger : {});
      setInputSchema(data.input_schema && typeof data.input_schema === "object" ? data.input_schema : {});

      // Load reasoning_schema if exists, otherwise init empty
      // For now, reasoning_schema is stored inline or mock
      // TODO: load from reasoning_schema_json when backend supports it
      // Load reasoning_schema from API response
      if (data.reasoning_schema && typeof data.reasoning_schema === "object") {
        setReasoningSchema(normalizeReasoningSchema(data.reasoning_schema));
      } else {
        setReasoningSchema(createEmptySchema());
      }

      const hasContent = data.version.clinical_intent || data.enabled_extensions?.length;
      setOverviewExpanded(!hasContent);
      setGlobalExpanded(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载编辑数据失败");
    } finally {
      setLoading(false);
    }
  }, [skillId]);

  useEffect(() => { loadAuthoring(); }, [loadAuthoring]);

  const handleWorkbenchTabChange = useCallback((value: string) => {
    const nextTab = parseWorkbenchTab(value);
    setActiveWorkbenchTab(nextTab);
    const params = new URLSearchParams(searchParams.toString());
    params.set("workbench_tab", nextTab);
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  }, [pathname, router, searchParams]);

  useEffect(() => {
    const rawTab = searchParams.get("workbench_tab");
    if (rawTab && !isWorkbenchTab(rawTab)) {
      if (warnedInvalidWorkbenchTabRef.current !== rawTab) {
        console.warn(`Unknown workbench_tab "${rawTab}", falling back to checkpoints.`);
        warnedInvalidWorkbenchTabRef.current = rawTab;
      }
      handleWorkbenchTabChange("checkpoints");
      return;
    }
    const nextTab = parseWorkbenchTab(rawTab);
    setActiveWorkbenchTab((current) => (current === nextTab ? current : nextTab));
  }, [handleWorkbenchTabChange, searchParams]);

  // Warn on page leave
  useEffect(() => {
    const handler = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty]);

  // ── Save ──
  const handleSave = useCallback(async () => {
    if (
      authoring?.version.runtime_adapter === "clinical_table_batch" &&
      Boolean(String(authoring.version.package_id || "").trim())
    ) {
      toast.info("随包表格批量点评当前由随包资源管理；本页仅支持知识库绑定和发布前试跑。");
      return;
    }
    setSaving(true);
    try {
      const currentContract = (authoring?.authoring.facts_contract ?? {}) as Record<string, unknown>;
      const updatedContract = { ...currentContract, enabled_extensions: enabledExtensions };
      const currentMeta = (authoring?.authoring.authoring_meta ?? {}) as Record<string, unknown>;
      const updatedMeta = { ...currentMeta };
      const currentSectionSchema = (authoring?.authoring.section_schema ?? undefined) as Record<string, unknown> | undefined;
      const currentReportTemplate = (authoring?.authoring.report_template ?? undefined) as Record<string, unknown> | undefined;
      const eventPayload = isClinicalEvent
        ? {
            input_schema: buildInputSchemaPayload(),
            event_trigger: buildEventTriggerPayload(),
          }
        : {};

      await chartStudioUpdateAuthoring(skillId, {
        clinical_intent: clinicalIntent,
        logic_notes: logicNotes,
        section_schema: currentSectionSchema,
        facts_contract: updatedContract,
        report_template: currentReportTemplate,
        authoring_meta: updatedMeta,
        required_case_views: requiredCaseViews,
        reasoning_schema: reasoningSchema.reasoning_units.length > 0 ? (reasoningSchema as unknown as Record<string, unknown>) : null,
        ...eventPayload,
      });
      toast.success("已保存");
      await loadAuthoring();
      setDirty(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  }, [skillId, clinicalIntent, logicNotes, enabledExtensions, requiredCaseViews, reasoningSchema, authoring, loadAuthoring, isClinicalEvent, buildInputSchemaPayload, buildEventTriggerPayload]);

  // ── Validate ──
  const handleValidate = useCallback(async () => {
    try {
      const eventPayload = isClinicalEvent
        ? {
            input_schema: buildInputSchemaPayload(),
            event_trigger: buildEventTriggerPayload(),
          }
        : {};
      const result = await chartStudioValidate(skillId, {
        reasoning_schema: reasoningSchema.reasoning_units.length > 0
          ? (reasoningSchema as unknown as Record<string, unknown>)
          : null,
        ...eventPayload,
      });
      setValidation(result);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "校验失败");
    }
  }, [skillId, reasoningSchema, isClinicalEvent, buildInputSchemaPayload, buildEventTriggerPayload]);

  useEffect(() => { if (authoring) handleValidate(); }, [authoring, handleValidate]);

  // ── Publish ──
  const handlePublish = useCallback(async () => {
    if (!authoring || dirty) {
      toast.error("请先保存草稿再发布");
      return;
    }
    setPublishing(true);
    setPublishReadiness(null);
    try {
      const { chartStudioPublish } = await import("@/lib/api");
      const result = await chartStudioPublish(skillId);
      if (result.warnings?.length) {
        toast.warning(`已发布，但有 ${result.warnings.length} 条警告`);
      } else {
        toast.success("已发布");
      }
      await loadAuthoring();
    } catch (err) {
      const readiness = getPublishGateReadinessFromError(err);
      if (readiness) {
        setPublishReadiness(readiness);
        handleWorkbenchTabChange("release");
        toast.error(readiness.message_zh);
        return;
      }
      const message = err instanceof Error ? err.message : "发布失败";
      if (message.includes("dryrun_not_approved")) {
        toast.error("发布被拒绝：请先用真实表格完成表格批量试跑。");
      } else if (message.includes("sandbox") && message.includes("pass")) {
        toast.error("发布被拒绝：当前版本尚未通过发布前验证。");
      } else {
        toast.error(message);
      }
    } finally {
      setPublishing(false);
    }
  }, [skillId, authoring, dirty, loadAuthoring, handleWorkbenchTabChange]);

  // ── Extension toggle ──
  const handleExtensionToggle = useCallback((extensionId: string, enabled: boolean) => {
    setEnabledExtensions((prev) =>
      enabled ? (prev.includes(extensionId) ? prev : [...prev, extensionId]) : prev.filter((id) => id !== extensionId),
    );
    setDirty(true);
  }, []);

  // ── Reasoning schema change ──
  const handleSchemaChange = useCallback((schema: ReasoningSchema) => {
    setReasoningSchema(normalizeReasoningSchema(schema));
    setDirty(true);
  }, []);

  const isPackageBackedTableBatch =
    authoring?.version.runtime_adapter === "clinical_table_batch" &&
    Boolean(String(authoring.version.package_id || "").trim());
  const isPackageBackedPpiSingle =
    authoring?.version.runtime_adapter === "clinical_prescription_json" &&
    Boolean(String(authoring.version.package_id || "").trim());
  const isPackageBackedPpiReview = isPackageBackedTableBatch || isPackageBackedPpiSingle;

  // ── Validation issues (local, for reasoning units) ──
  const unitIssues = useMemo<ValidationIssue[]>(() => {
    const issues: ValidationIssue[] = [];
    if (isPackageBackedPpiReview) {
      return issues;
    }
    if (reasoningSchema.reasoning_units.length === 0) {
      issues.push({ level: "blocker", message: "至少需要 1 个审查单元" });
    }
    for (const unit of reasoningSchema.reasoning_units) {
      if (unit.unit_type === "review" && unit.checkpoints.length === 0) {
        issues.push({ level: "blocker", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有检查点` });
      }
      if (
        unit.unit_type === "review" &&
        unit.section_selectors.length === 0 &&
        unit.fact_selectors.length === 0
      ) {
        issues.push({ level: "blocker", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有数据依赖` });
      }
      if (unit.unit_type === "review" && unit.evidence_plan.intents.length === 0) {
        issues.push({ level: "warning", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有证据意图` });
      }
      if (!unit.task_template.trim()) {
        issues.push({ level: "warning", unit_id: unit.unit_id, message: `「${unit.unit_name}」没有任务说明` });
      }
    }
    return issues;
  }, [reasoningSchema, isPackageBackedPpiReview]);

  // ── Loading / Error ──
  if (loading) {
    return (
      <div className="flex h-96 items-center justify-center">
        <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error || !authoring) {
    return (
      <div className="flex h-96 flex-col items-center justify-center gap-4">
        <p className="text-sm text-destructive">{error || "加载失败"}</p>
        <Button variant="outline" onClick={loadAuthoring}>重试</Button>
      </div>
    );
  }

  const chartCatalog = asRecord(authoring.version.chart_qc_catalog);
  const catalogId = String(chartCatalog?.catalog_id || authoring.version.catalog_id || "").trim();
  const catalogRuleCount =
    typeof chartCatalog?.rule_count === "number" ? chartCatalog.rule_count : authoring.version.rule_count;
  const tableBatchReadiness = asRecord(authoring.table_batch_readiness);
  const tableBatchPublishBlocked = isPackageBackedTableBatch && tableBatchReadiness?.approved !== true;
  const isPackageBacked = Boolean(String(authoring.version.package_id || "").trim());
  const publishReadinessSeverity = String(publishReadiness?.severity || "").toLowerCase();
  const publishReadinessBadgeVariant: "destructive" | "warning" | "secondary" =
    publishReadinessSeverity === "error"
      ? "destructive"
      : publishReadinessSeverity === "warning"
        ? "warning"
        : "secondary";
  const externalApiSkill = {
    skill_id: authoring.skill_id,
    skill_name: authoring.skill_name,
    skill_code: authoring.skill_code,
    skill_category: "医疗质控",
    applicable_review_type: authoring.review_type,
    status: authoring.version.is_published ? "published" : "draft",
    execution_profile: "medical_strict",
    domain_engine: "clinical",
    capability_type: authoring.capability_type,
    runtime_adapter: authoring.runtime_adapter,
    created_at: "",
    updated_at: "",
  } as SkillItem;
  const externalApiVersion = {
    skill_version_id: authoring.version.version_id,
    skill_id: authoring.skill_id,
    version_label: authoring.version.version_label,
    clinical_intent: authoring.version.clinical_intent,
    logic_notes: authoring.version.logic_notes,
    input_schema: authoring.input_schema || {},
    output_schema: {},
    rule_templates: [],
    risk_mapping_rules: [],
    compiled_dsl: {},
    validation_messages: [],
    is_published: authoring.version.is_published,
    release_note: null,
    created_at: "",
    runtime_adapter: authoring.version.runtime_adapter || authoring.runtime_adapter,
  } as SkillVersion;

  return (
    <div className="flex h-full flex-col">
      {/* ── Top bar ── */}
      <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3 border-faint">
        <Button variant="ghost" size="sm" onClick={() => router.push(backHref || "/skill-studio")}>
          <ArrowLeft className="mr-1 h-4 w-4" />返回
        </Button>
        <div className="min-w-[180px] flex-1">
          <h1 className="text-lg font-semibold">{authoring.skill_name}</h1>
          <p className="break-all text-xs text-muted-foreground">
            {authoring.skill_code} &middot; {authoring.version.version_label}
            {authoring.version.is_published && (
              <span className="ml-1.5 inline-flex items-center rounded-full bg-success-bg px-1.5 py-0.5 text-[10px] font-medium text-success-fg">
                已发布
              </span>
            )}
          </p>
        </div>
        {dirty && <span className="text-xs text-warning-fg">● 未保存</span>}
        <ChartRulePreviewButton skillId={skillId} skillName={authoring.skill_name} />
        <ImportCheckpointsButton skillId={skillId} dirty={dirty} onImported={() => { void loadAuthoring(); }} />
        <Dialog open={externalApiOpen} onOpenChange={setExternalApiOpen}>
          <DialogTrigger asChild>
            <Button size="sm" variant="outline">
              <Network className="mr-1 h-3.5 w-3.5" />
              开放 API
            </Button>
          </DialogTrigger>
          <DialogContent className="flex h-[100dvh] w-screen max-w-none flex-col gap-0 overflow-hidden rounded-none p-0 sm:h-[min(90vh,900px)] sm:w-[92vw] sm:max-w-[1180px] sm:rounded-lg">
            <DialogHeader className="border-b border-faint px-4 py-4 text-left sm:px-6">
              <DialogTitle>开放 API</DialogTitle>
              <DialogDescription>
                配置并测试当前已发布版本的开放 API，系统会按技能类型生成对应的输入示例与调用契约。
              </DialogDescription>
            </DialogHeader>
            <div className="min-h-0 flex-1 overflow-y-auto px-4 py-4 sm:px-6">
              <ExternalApiPanel skill={externalApiSkill} selectedVersion={externalApiVersion} />
            </div>
          </DialogContent>
        </Dialog>
        <Button
          size="sm"
          variant={dirty ? "default" : "outline"}
          disabled={!dirty || saving || isPackageBackedPpiReview}
          title={isPackageBackedPpiReview ? "随包 PPI 点评当前不通过旧编辑器保存" : undefined}
          onClick={handleSave}
        >
          {saving && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}保存草稿
        </Button>
        <Button
          size="sm"
          disabled={dirty || saving || publishing || authoring.version.is_published || tableBatchPublishBlocked}
          title={tableBatchPublishBlocked ? "请先完成表格批量发布前试跑" : undefined}
          onClick={handlePublish}
        >
          {publishing && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
          {authoring.version.is_published ? "已发布" : "发布"}
          {publishReadiness ? <AlertTriangle className="ml-1 h-3 w-3 text-warning" /> : null}
        </Button>
      </div>

      {/* ── Main content ── */}
      <div className="flex flex-1 overflow-hidden">
        {/* Left — task-oriented workspace */}
        <div className="min-w-0 flex-1 overflow-hidden p-4">
          <Tabs
            value={activeWorkbenchTab}
            onValueChange={handleWorkbenchTabChange}
            className="flex h-full min-h-0 flex-col gap-4"
          >
            <TabsList className="shrink-0 justify-start overflow-x-auto">
              <TabsTrigger value="checkpoints">检查点</TabsTrigger>
              <TabsTrigger value="evidence">规则依据</TabsTrigger>
              <TabsTrigger value="release" className="gap-2">
                发布与开放
                {publishReadiness ? (
                  <Badge variant={publishReadinessBadgeVariant} className="h-4 px-1.5 text-[10px] leading-none">
                    待处理
                  </Badge>
                ) : null}
              </TabsTrigger>
              <TabsTrigger value="settings">技能设置</TabsTrigger>
            </TabsList>

            <TabsContent
              forceMount
              hidden={activeWorkbenchTab !== "checkpoints"}
              value="checkpoints"
              className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1"
            >
              {isPackageBackedPpiReview ? (
                <PackageBackedTableBatchPanel
                  authoring={authoring}
                  mode={isPackageBackedPpiSingle ? "prescription_json" : "table_batch"}
                  onDryRunPassed={() => {
                    void loadAuthoring();
                  }}
                />
              ) : isPackageBacked ? (
                <Alert className="border-info-border bg-info-bg text-info-fg">
                  <FileText className="h-4 w-4" />
                  <AlertTitle>随包技能</AlertTitle>
                  <AlertDescription>
                    当前版本带随包来源；运行时以已发布版本和资源快照为准。请在「规则依据」查看资源、知识库与规则资产。
                  </AlertDescription>
                </Alert>
              ) : null}

              {isPackageBackedPpiReview ? (
                <Alert className="border-info-border bg-info-bg text-info-fg">
                  <FileSpreadsheet className="h-4 w-4" />
                  <AlertTitle>由随包规则维度驱动</AlertTitle>
                  <AlertDescription>
                    <p>
                      当前技能使用 PPI 表格批量规则包；五维规则、运算条件、结构化字典和资源文件请在上方随包面板查看。
                      旧审查单元编辑器不会改写随包运行时。
                    </p>
                  </AlertDescription>
                </Alert>
              ) : catalogId ? (
                <Alert className="bg-secondary/40">
                  <BookOpenText className="h-4 w-4" />
                  <AlertTitle>规则库驱动的质控 skill</AlertTitle>
                  <AlertDescription>
                    <p>
                      当前绑定 <span className="font-mono text-foreground">{catalogId}</span>
                      {catalogRuleCount ? `，共 ${catalogRuleCount} 条结构化规则` : ""}。审查单元只负责把规则按临床工作流组织执行；
                      完整规则请通过「规则依据/清单」查看，不需要、也不应该为每一条规则单独创建审查单元。
                    </p>
                  </AlertDescription>
                </Alert>
              ) : null}

              {!isPackageBackedPpiReview && reasoningSchema.reasoning_units.length > 0 ? (
                <UnitNavigator
                  units={reasoningSchema.reasoning_units}
                  activeUnitId={activeUnitId}
                  issues={unitIssues}
                  onSelect={(id) => {
                    setActiveUnitId(id);
                    document.getElementById(`unit-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" });
                  }}
                />
              ) : null}

              {!isPackageBackedPpiReview ? (
                <>
                  <ReasoningUnitList
                    schema={reasoningSchema}
                    issues={unitIssues}
                    onSchemaChange={handleSchemaChange}
                  />

                  <UnitDryRunPanel
                    skillId={skillId}
                    versionId={authoring?.version?.version_id}
                    units={reasoningSchema.reasoning_units.filter((u) => u.unit_type === "review")}
                  />
                </>
              ) : null}
            </TabsContent>

            <TabsContent
              forceMount
              hidden={activeWorkbenchTab !== "evidence"}
              value="evidence"
              className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1"
            >
              <Alert className="bg-secondary/40">
                <BookOpenText className="h-4 w-4" />
                <AlertTitle>规则依据与医生审核材料</AlertTitle>
                <AlertDescription>
                  当前页展示运行时可见资源；医生审核材料暂未接入页面下载。
                </AlertDescription>
              </Alert>

              {isPackageBacked ? (
                <Alert className="border-info-border bg-info-bg text-info-fg">
                  <FileText className="h-4 w-4" />
                  <AlertTitle>随包资源</AlertTitle>
                  <AlertDescription>
                    该版本关联随包资源。规则、知识库绑定和资源文件请以发布版本快照为准；本页不展示本机资源路径。
                  </AlertDescription>
                </Alert>
              ) : null}

              <SkillResourcesOverviewPanel
                skillId={skillId}
                compact
                title="规则、知识库与资源"
                description="只读汇总此临床方法当前可见的知识库、随包文件与规则资产，供技能维护者准备医生审核材料。"
              />
              <ClinicalOverlayGovernancePanel compact />
            </TabsContent>

            <TabsContent
              forceMount
              hidden={activeWorkbenchTab !== "release"}
              value="release"
              className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1"
            >
              {publishReadiness ? (
                <PublishReadinessChecklistPanel
                  readiness={publishReadiness}
                  onDismiss={() => setPublishReadiness(null)}
                />
              ) : (
                <Card>
                  <CardHeader className="py-3 px-4">
                    <CardTitle className="text-base">发布就绪</CardTitle>
                  </CardHeader>
                  <CardContent className="space-y-2 text-sm text-muted-foreground">
                    <p>当前没有待处理的发布门槛详情。点击发布后，如后端返回阻断原因，此处会显示完整检查清单。</p>
                    <p>右侧侧栏仍保留校验、KB 绑定和配置摘要；完整发布阻断信息以本页清单为准。</p>
                  </CardContent>
                </Card>
              )}

              <Card>
                <CardHeader className="py-3 px-4">
                  <CardTitle className="text-base">开放 API</CardTitle>
                </CardHeader>
                <CardContent className="space-y-3 text-sm">
                  <p className="text-muted-foreground">
                    配置外部调用、测试请求，并查看当前版本的最近外部调用记录。这里复用顶部工具栏同一个开放 API 面板。
                  </p>
                  <Button size="sm" onClick={() => setExternalApiOpen(true)}>
                    <Network className="mr-1 h-3.5 w-3.5" />
                    打开开放 API 面板
                  </Button>
                </CardContent>
              </Card>
            </TabsContent>

            <TabsContent
              forceMount
              hidden={activeWorkbenchTab !== "settings"}
              value="settings"
              className="min-h-0 flex-1 space-y-4 overflow-y-auto pr-1"
            >
              <Card>
                <CardHeader
                  className="cursor-pointer px-4 py-3 hover:bg-secondary"
                  onClick={() => setOverviewExpanded(!overviewExpanded)}
                >
                  <div className="flex items-center gap-2">
                    {overviewExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                    <CardTitle className="text-base">技能概要</CardTitle>
                  </div>
                </CardHeader>
                {overviewExpanded && (
                  <CardContent className="space-y-4 pt-0">
                    <div className="space-y-1.5">
                      <Label className="text-xs">临床意图</Label>
                      <Textarea
                        rows={2}
                        className="resize-none text-sm"
                        placeholder="这条技能要做什么？如：对脑卒中住院患者的用药方案进行合理性点评"
                        value={clinicalIntent}
                        disabled={isPackageBackedPpiReview}
                        onChange={(e) => { setClinicalIntent(e.target.value); setDirty(true); }}
                      />
                    </div>
                    <div className="space-y-1.5">
                      <Label className="text-xs">技能说明</Label>
                      <Textarea
                        rows={3}
                        className="resize-y text-sm"
                        placeholder="技能的详细说明，如重点审查的方向、覆盖的维度..."
                        value={logicNotes}
                        disabled={isPackageBackedPpiReview}
                        onChange={(e) => { setLogicNotes(e.target.value); setDirty(true); }}
                      />
                    </div>
                    {isPackageBackedPpiReview ? (
                      <Alert className="border-info-border bg-info-bg text-info-fg">
                        <FileSpreadsheet className="h-4 w-4" />
                        <AlertTitle>随包技能</AlertTitle>
                        <AlertDescription className="text-xs">
                          当前版本的点评维度、规则、结构化字典和资源文件由随包面板维护；旧编辑器的草稿保存不会改写随包资源。
                        </AlertDescription>
                      </Alert>
                    ) : null}
                    {isClinicalEvent && (
                      <ClinicalEventConfigPanel
                        eventTrigger={eventTrigger}
                        inputSchema={inputSchema}
                        onEventTriggerChange={(next) => {
                          setEventTrigger(next);
                          setDirty(true);
                        }}
                        onInputSchemaChange={(next) => {
                          setInputSchema(next);
                          setDirty(true);
                        }}
                      />
                    )}
                    <InputAssetsPanel
                      skillId={skillId}
                      kbBindings={authoring.kb_bindings}
                      onBindingsChanged={loadAuthoring}
                    />
                    {!isPackageBackedPpiReview ? (
                      <DraftGeneratorCard
                        skillId={skillId}
                        clinicalIntent={clinicalIntent}
                        skillDescription={logicNotes}
                        onApplySuggestions={(draft, selectedItems) => {
                          const draftAny = draft as Record<string, unknown>;
                          const allUnits = (draftAny.suggested_reasoning_units || []) as Array<Record<string, unknown>>;
                          if (allUnits.length > 0 && selectedItems) {
                            const filteredUnits = allUnits.filter((u) => {
                              const unitName = String(u.unit_name || "");
                              const selectedIds = selectedItems.get(unitName);
                              return selectedIds && selectedIds.size > 0;
                            }).map((u) => {
                              const unitName = String(u.unit_name || "");
                              const selectedIds = selectedItems.get(unitName);
                              if (!selectedIds) return u;
                              const allCps = (u.checkpoints || []) as Array<Record<string, unknown>>;
                              const filteredCps = allCps.filter((cp) => selectedIds.has(String(cp.id || "")));
                              return { ...u, checkpoints: filteredCps };
                            });
                            setReasoningSchema((prev) => ({
                              ...prev,
                              reasoning_units: filteredUnits as unknown as import("@/components/reasoning-unit").ReasoningUnit[],
                            }));
                            setDirty(true);
                            const totalCps = filteredUnits.reduce((s, u) => s + ((u.checkpoints as unknown[]) || []).length, 0);
                            toast.success(`已采纳 ${filteredUnits.length} 个审查单元（${totalCps} 个检查点）`);
                          } else if (allUnits.length > 0) {
                            setReasoningSchema((prev) => ({
                              ...prev,
                              reasoning_units: allUnits as unknown as import("@/components/reasoning-unit").ReasoningUnit[],
                            }));
                            setDirty(true);
                            toast.success(`已采纳 ${allUnits.length} 个审查单元`);
                          }
                          if (draftAny.suggested_extensions) {
                            setEnabledExtensions(draftAny.suggested_extensions as string[]);
                          }
                        }}
                      />
                    ) : null}
                  </CardContent>
                )}
              </Card>

              <Card>
                <CardHeader
                  className="cursor-pointer px-4 py-3 hover:bg-secondary"
                  onClick={() => setGlobalExpanded(!globalExpanded)}
                >
                  <div className="flex items-center gap-2">
                    {globalExpanded ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
                    <CardTitle className="text-base">全局设置</CardTitle>
                  </div>
                </CardHeader>
                {globalExpanded && (
                  <CardContent className="space-y-4 pt-0">
                    {isPackageBackedPpiReview ? (
                      <Alert className="border-info-border bg-info-bg text-info-fg">
                        <FileSpreadsheet className="h-4 w-4" />
                        <AlertDescription className="text-xs">
                          输入适配、事实字典、规则组与输出面由随包资源提供；本版本不使用旧全局设置面板。
                        </AlertDescription>
                      </Alert>
                    ) : isClinicalEvent ? (
                      <Alert>
                        <AlertTriangle className="h-4 w-4" />
                        <AlertDescription className="text-xs">
                          事件触发型技能不使用病例切分与事实扩展配置；请在上方维护事件 trigger 与输入 schema。
                        </AlertDescription>
                      </Alert>
                    ) : (
                      <>
                        <CaseReadingPanel
                          authoring={authoring.authoring}
                          resolvedSources={authoring.resolved_sources}
                          onSectionSchemaChange={(schema) => {
                            setAuthoring((prev) =>
                              prev ? { ...prev, authoring: { ...prev.authoring, section_schema: schema } } : prev,
                            );
                            setDirty(true);
                          }}
                        />
                        <FactBuildingPanel
                          enabledExtensions={enabledExtensions}
                          onToggle={handleExtensionToggle}
                        />
                      </>
                    )}
                  </CardContent>
                )}
              </Card>

              <Card>
                <CardHeader className="px-4 py-3">
                  <CardTitle className="text-base">版本快照</CardTitle>
                </CardHeader>
                <CardContent className="px-4 pb-4 pt-0">
                  <VersionHistoryPanel skillId={skillId} />
                </CardContent>
              </Card>
            </TabsContent>
          </Tabs>
        </div>

        {/* Right sidebar */}
        <DraftPipelineSidebar
          authoring={authoring}
          validation={validation}
          enabledExtensionCount={enabledExtensions.length}
          kbBindingCount={authoring.kb_bindings.length}
          hasLocalPolicy={false}
          requiredCaseViews={requiredCaseViews}
          onRequiredCaseViewsChange={(views) => { setRequiredCaseViews(views); setDirty(true); }}
          onValidate={handleValidate}
        />
      </div>
    </div>
  );
}


// ── Import Checkpoints Dialog ──

function ImportCheckpointsButton({ skillId, dirty, onImported }: { skillId: string; dirty?: boolean; onImported: () => void }) {
  const fileRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(false);
  const [step, setStep] = useState<"pick" | "preview" | "confirming">("pick");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [fileName, setFileName] = useState("");
  const [fileContent, setFileContent] = useState("");
  const [sourceFormat, setSourceFormat] = useState<"markdown" | "json">("markdown");
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [strategy, setStrategy] = useState<"append" | "replace_standard">("append");

  const reset = () => {
    setStep("pick");
    setLoading(false);
    setError("");
    setFileName("");
    setFileContent("");
    setPreview(null);
    setStrategy("append");
  };

  const handleFileSelect = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setFileName(file.name);
    const fmt = file.name.endsWith(".json") ? "json" : "markdown";
    setSourceFormat(fmt as "markdown" | "json");
    const text = await file.text();
    setFileContent(text);
    setError("");
    setLoading(true);
    try {
      const res = await chartStudioImportPreview(skillId, {
        source_format: fmt,
        file_name: file.name,
        content: text,
      });
      setPreview(res.preview);
      // Default to replace if same standard already exists
      if (res.preview.existing_standard) {
        setStrategy("replace_standard");
      }
      setStep("preview");
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
    // Reset file input
    if (fileRef.current) fileRef.current.value = "";
  };

  const handleConfirm = async () => {
    if (!preview) return;
    setStep("confirming");
    setLoading(true);
    try {
      const res = await chartStudioImportConfirm(skillId, {
        source_format: sourceFormat,
        file_name: fileName,
        content: fileContent,
        conflict_strategy: strategy,
        base_version_id: preview.base_version_id,
      });
      toast.success(
        `已导入 ${res.imported.checkpoints_created} 个检查点到 ${res.imported.units_created} 个单元` +
        `（新版本：${res.imported.version_id.slice(0, 8)}…）`
      );
      setOpen(false);
      reset();
      onImported();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
      setStep("preview");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(v) => {
      if (v && dirty) {
        if (!window.confirm("当前有未保存的修改，导入将基于已保存版本创建。确定继续？")) return;
      }
      setOpen(v);
      if (!v) reset();
    }}>
      <DialogTrigger asChild>
        <Button size="sm" variant="outline">
          <Upload className="mr-1 h-3.5 w-3.5" />导入标准
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-lg">
        <DialogHeader>
          <DialogTitle>导入质控标准</DialogTitle>
          <DialogDescription>上传 Markdown 或 JSON 格式的质控标准文件</DialogDescription>
        </DialogHeader>

        {error && (
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription className="text-xs">{error}</AlertDescription>
          </Alert>
        )}

        {step === "pick" && (
          <div className="space-y-3 py-2">
            <p className="text-sm text-muted-foreground">
              支持 <code>.md</code>（Markdown DSL）和 <code>.json</code> 两种格式
            </p>
            <input ref={fileRef} type="file" accept=".md,.json,.txt" className="text-sm" onChange={handleFileSelect} />
            {loading && <div className="flex items-center gap-2 text-xs text-muted-foreground"><Loader2 className="h-3 w-3 animate-spin" />解析中...</div>}
          </div>
        )}

        {step === "preview" && preview && (
          <div className="space-y-3 py-2 text-sm">
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div>标准名称：<strong>{preview.standard_name}</strong></div>
              <div>格式：{preview.source_format}</div>
              <div>新增单元：{preview.units_to_create}</div>
              <div>新增检查点：{preview.checkpoints_to_create}</div>
            </div>

            {preview.existing_standard && (
              <Alert>
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription className="text-xs">已存在相同标准的导入记录（{preview.affected_unit_ids.length} 个单元）</AlertDescription>
              </Alert>
            )}

            {preview.id_conflicts.length > 0 && (
              <div className="text-xs">
                <span className="font-medium">ID 冲突（已自动重命名）：</span>
                {preview.id_conflicts.map((id) => (
                  <Badge key={id} variant="outline" className="ml-1 text-[10px]">
                    {id} → {preview.id_renamed[id]}
                  </Badge>
                ))}
              </div>
            )}

            {preview.warnings.length > 0 && (
              <div className="space-y-1">
                {preview.warnings.map((w, i) => (
                  <p key={i} className="text-xs text-warning-fg">⚠ {w}</p>
                ))}
              </div>
            )}

            {preview.existing_standard && (
              <div className="flex gap-3 text-xs">
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="strategy" value="append" checked={strategy === "append"} onChange={() => setStrategy("append")} />
                  追加
                </label>
                <label className="flex items-center gap-1.5">
                  <input type="radio" name="strategy" value="replace_standard" checked={strategy === "replace_standard"} onChange={() => setStrategy("replace_standard")} />
                  替换该标准
                </label>
              </div>
            )}
          </div>
        )}

        {(step === "preview" || step === "confirming") && (
          <DialogFooter>
            <Button variant="outline" size="sm" onClick={() => { reset(); }}>取消</Button>
            <Button size="sm" disabled={loading || step === "confirming"} onClick={handleConfirm}>
              {loading && <Loader2 className="mr-1 h-3 w-3 animate-spin" />}
              确认导入
            </Button>
          </DialogFooter>
        )}
      </DialogContent>
    </Dialog>
  );
}
