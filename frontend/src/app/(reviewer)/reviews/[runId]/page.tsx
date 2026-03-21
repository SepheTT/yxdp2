"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { ReviewDetail, downloadReviewReport, getReviewDetail, retryReview, setReviewVisibility } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { toast } from "sonner";
import { AlertCircle, AlertTriangle, CheckCircle2, Info, Share2, Lock, XCircle } from "lucide-react";

const ISSUE_TYPES = new Set(["issue", "unreasonable"]);
const isIssueFinding = (item: { finding_type: string }) => ISSUE_TYPES.has(item.finding_type);

const STATUS_COLOR: Record<string, string> = {
  queued: "default",
  running: "processing",
  success: "success",
  failed: "error",
  blocked: "warning"
};

const STATUS_LABEL: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  success: "成功",
  failed: "失败",
  blocked: "阻断"
};

const FINAL_OUTCOME_LABEL: Record<string, string> = {
  normal: "正常输出",
  insufficient_info: "信息不足",
  blocked: "阻断"
};

const CLINICAL_OUTCOME_LABEL: Record<string, string> = {
  blocked: "阻断",
  issue_present: "存在用药问题",
  needs_plan: "部分待核验",
  ok: "用药合理",
  insufficient: "信息不足",
};

const CLINICAL_OUTCOME_COLOR: Record<string, string> = {
  blocked: "warning",
  issue_present: "error",
  needs_plan: "gold",
  ok: "success",
  insufficient: "default",
};

const FINDING_TYPE_LABEL: Record<string, string> = {
  issue: "问题",
  needs_plan: "待完善",
  ok: "合理",
  insufficient: "信息不足",
  reasonable: "合理",
  unreasonable: "不合理",
  to_verify: "待核验",
  insufficient_info: "信息不足"
};

const FINDING_RESULT_COLOR: Record<string, string> = {
  issue: "error",
  needs_plan: "warning",
  ok: "success",
  insufficient: "info",
  reasonable: "success",
  unreasonable: "error",
  to_verify: "warning",
  insufficient_info: "info"
};

function formatFindingTypeLabel(value: string): string {
  return FINDING_TYPE_LABEL[value] ?? value ?? "-";
}

function compactFindingId(findingId: string): string {
  const raw = findingId || "";
  if (!raw) {
    return "-";
  }
  const parts = raw.split("::");
  return parts[parts.length - 1] || raw;
}

function normalizeQuote(value: string): string {
  return (value || "").replace(/\s+/g, " ").trim();
}

function formatScore(value?: number | null): string {
  if (value === undefined || value === null || Number.isNaN(value)) {
    return "-";
  }
  return value.toFixed(2);
}

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  try {
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

function formatDuration(ms?: number | null): string {
  if (ms === undefined || ms === null) return "-";
  if (ms < 1000) return `${ms}ms`;
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}秒`;
  const minutes = Math.floor(seconds / 60);
  const remainSeconds = seconds % 60;
  return `${minutes}分${remainSeconds}秒`;
}

function sourceScopeLabel(value?: string | null): string {
  const raw = String(value || "").toLowerCase();
  if (raw === "kb") {
    return "指南";
  }
  if (raw === "case") {
    return "文档";
  }
  return "未标注";
}

function findingVerdictText(
  findingType: string,
  medicationName?: string | null,
  conclusionText?: string | null
): string {
  if (conclusionText && conclusionText.trim()) {
    return conclusionText.trim();
  }
  const med = (medicationName || "该检查点").trim();
  if (findingType === "ok" || findingType === "reasonable") {
    return `${med}：判定为合理。`;
  }
  if (findingType === "issue" || findingType === "unreasonable") {
    return `${med}：判定为不合理。`;
  }
  if (findingType === "needs_plan" || findingType === "to_verify") {
    return `${med}：证据尚不足，暂列待核验。`;
  }
  return `${med}：信息不足，暂无法完成有效分析。`;
}

type TriggerConditionItem = {
  label: string;
  value: string;
};

const TRIGGER_KEY_LABELS: Record<string, string> = {
  rule_id: "规则ID",
  rule_type: "规则类型",
  title: "检查点",
  dedupe_key: "去重键",
  target_medications: "目标药物",
  target_medication_text: "药物文本",
  facts_id: "事实ID",
  evidence_spans: "证据段落",
  skill_rule: "规则ID",
  check: "检查器",
  条件: "条件",
  检查点: "检查点",
  规则动作: "规则动作",
  命中词: "命中词",
  诊断摘要: "诊断摘要",
  用药概览: "用药概览",
  病程摘要: "病程摘要",
  文档覆盖: "文档覆盖",
  关联用药: "关联用药",
  病历用药: "文档用药",
  主诉: "主诉"
};

function formatTriggerConditions(rawConditions?: Record<string, unknown> | string[] | null): TriggerConditionItem[] {
  if (!rawConditions) {
    return [{ label: "条件", value: "-" }];
  }

  // New structured dict format
  if (rawConditions && !Array.isArray(rawConditions) && typeof rawConditions === "object") {
    const output: TriggerConditionItem[] = [];
    for (const [key, val] of Object.entries(rawConditions)) {
      if (val == null || val === "") continue;
      const label = TRIGGER_KEY_LABELS[key] || key;
      let value: string;
      if (Array.isArray(val)) {
        value = val.length ? val.join("、") : "-";
      } else if (typeof val === "object") {
        value = JSON.stringify(val);
      } else {
        value = String(val);
      }
      output.push({ label, value });
    }
    return output.length ? output : [{ label: "条件", value: "-" }];
  }

  // Legacy string array format
  const items = Array.isArray(rawConditions) ? rawConditions : [];
  if (!items.length) {
    return [{ label: "条件", value: "-" }];
  }

  const output: TriggerConditionItem[] = [];
  const seen = new Set<string>();
  for (const raw of items) {
    const text = String(raw || "").trim();
    if (!text) continue;
    const matched = text.match(/^([^=：:]{1,24})[=：:]\s*(.+)$/);
    if (matched) {
      const label = TRIGGER_KEY_LABELS[matched[1].trim()] || matched[1].trim();
      const value = matched[2].trim() || "-";
      const dedupe = `${label}::${value}`;
      if (!seen.has(dedupe)) { seen.add(dedupe); output.push({ label, value }); }
    } else {
      const dedupe = `条件::${text}`;
      if (!seen.has(dedupe)) { seen.add(dedupe); output.push({ label: "条件", value: text }); }
    }
  }
  return output.length ? output : [{ label: "条件", value: "-" }];
}

function formatReasoningBlocks(raw: string | null | undefined): string[] {
  const text = String(raw || "")
    .replace(/\r\n/g, "\n")
    .replace(/[ \t]+/g, " ")
    .trim();
  if (!text) {
    return ["-"];
  }

  const byLines = text
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (byLines.length > 1) {
    return byLines;
  }

  const normalizedWithMarkers = text
    .replace(/\s*(结论：)/g, "\n$1")
    .replace(/\s*(人话解释：)/g, "\n$1")
    .replace(/\s*(判定依据：)/g, "\n$1")
    .replace(/\s*(病历具体情况：)/g, "\n$1")
    .replace(/\s*(病历用药方案：)/g, "\n$1")
    .replace(/\s*(指南具体条款：)/g, "\n$1")
    .replace(/\s*(冲突点：)/g, "\n$1")
    .replace(/\s*(一致点：)/g, "\n$1")
    .replace(/\s*(核验点：)/g, "\n$1")
    .replace(/\s*(病历证据：)/g, "\n$1")
    .replace(/\s*(指南证据：)/g, "\n$1")
    .trim();

  const chunks = normalizedWithMarkers
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (chunks.length > 1) {
    return chunks;
  }

  const sentenceChunks = normalizedWithMarkers
    .replace(/([。！？；;])(?=[^\s])/g, "$1\n")
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  return sentenceChunks.length ? sentenceChunks : [text];
}

/** Map antd-style color tokens to semantic Badge variant */
function statusBadgeVariant(color: string): "default" | "secondary" | "destructive" | "success" | "warning" | "danger" | "info" {
  switch (color) {
    case "success":
    case "green":
      return "success";
    case "error":
      return "danger";
    case "warning":
    case "gold":
      return "warning";
    case "processing":
    case "blue":
      return "info";
    case "purple":
      return "secondary";
    default:
      return "secondary";
  }
}

/** Map finding result color tokens to Alert styling */
function findingAlertProps(colorToken: string): { variant?: "destructive"; className?: string; icon: React.ReactNode } {
  switch (colorToken) {
    case "error":
      return { variant: "destructive", icon: <AlertCircle className="h-4 w-4" /> };
    case "warning":
      return { className: "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200", icon: <AlertTriangle className="h-4 w-4" /> };
    case "success":
      return { className: "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-800 dark:bg-emerald-950 dark:text-emerald-200", icon: <CheckCircle2 className="h-4 w-4" /> };
    case "info":
    default:
      return { className: "border-sky-200 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950 dark:text-sky-200", icon: <Info className="h-4 w-4" /> };
  }
}

export default function ReviewDetailPage(): JSX.Element {
  const { runId } = useParams<{ runId: string }>();
  const router = useRouter();
  const { user } = useAuth();
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [shared, setShared] = useState(false);

  const isOwnerOrAdmin = user?.role === "admin" ||
    (detail && (detail as Record<string, unknown>).owner_user_id === user?.user_id);

  useEffect(() => {
    if (!runId) {
      return;
    }
    void load();
  }, [runId]);

  async function load(): Promise<void> {
    setLoading(true);
    try {
      const data = await getReviewDetail(runId);
      setDetail(data);
      // Detect current visibility from detail if available
      setShared((data as Record<string, unknown>).visibility_scope === "shared");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "加载详情失败");
    } finally {
      setLoading(false);
    }
  }

  async function onToggleShare(): Promise<void> {
    if (!runId) return;
    try {
      const newScope = shared ? "user" : "shared";
      await setReviewVisibility(runId, newScope);
      setShared(!shared);
      toast.success(shared ? "已取消分享" : "已分享此报告");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    }
  }

  async function onRetry(): Promise<void> {
    if (!runId) {
      return;
    }
    try {
      const result = await retryReview(runId);
      toast.success(`已创建重跑任务 ${result.run_id}`);
      router.push(`/reviews/${result.run_id}`);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onDownload(format: "markdown" | "pdf" | "doctor_markdown"): Promise<void> {
    if (!runId) {
      return;
    }

    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      if (format === "pdf") {
        anchor.download = `${runId}.pdf`;
      } else if (format === "doctor_markdown") {
        anchor.download = `${runId}.doctor.md`;
      } else {
        anchor.download = `${runId}.md`;
      }
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  const metaItems = detail
    ? [
        { label: "案例名称", value: detail.case_name || "-" },
        { label: "案例标识", value: detail.patient_id_masked || "-" },
        { label: "总体结论", value: detail.overall_summary || "-" },
        { label: "模型", value: detail.model_info },
        { label: "技能版本", value: (Array.isArray(detail.skill_versions_used) ? detail.skill_versions_used : []).join(", ") || "-" },
        { label: "知识库快照", value: detail.kb_snapshot_id || "-" },
        { label: "创建时间", value: formatDateTime(detail.created_at) },
        { label: "结束时间", value: formatDateTime(detail.ended_at) },
        { label: "耗时", value: formatDuration(detail.duration_ms) }
      ]
    : [];

  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '分析详情' }]} />
      <Main>
      <Card>
        <CardHeader className="flex flex-row items-center justify-between space-y-0">
          <CardTitle>{`分析详情 ${runId}`}</CardTitle>
          <div className="flex gap-2">
            {isOwnerOrAdmin && (
              <Button
                variant="outline"
                onClick={() => void onToggleShare()}
                title={shared ? "取消分享" : "分享给团队"}
              >
                {shared ? <Lock className="mr-1 h-4 w-4" /> : <Share2 className="mr-1 h-4 w-4" />}
                {shared ? "取消分享" : "分享"}
              </Button>
            )}
            <Button variant="outline" onClick={() => void onDownload("markdown")}>导出 Markdown</Button>
            <Button variant="outline" onClick={() => void onDownload("doctor_markdown")}>导出完整报告 Markdown</Button>
            <Button variant="outline" disabled title="PDF 导出暂未实现">导出 PDF</Button>
            {isOwnerOrAdmin && (
              <Button variant="outline" onClick={() => void onRetry()}>重跑</Button>
            )}
          </div>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div className="flex flex-col gap-4">
              <Skeleton className="h-6 w-full" />
              <Skeleton className="h-6 w-full" />
              <Skeleton className="h-6 w-3/4" />
              <Skeleton className="h-40 w-full" />
              <Skeleton className="h-6 w-full" />
              <Skeleton className="h-6 w-2/3" />
            </div>
          ) : !detail ? (
            <div className="text-center py-8 text-muted-foreground">暂无数据</div>
          ) : (
            <div className="flex flex-col gap-4">
              {detail.status === "failed" ? (
                <Alert variant="destructive">
                  <AlertCircle className="h-4 w-4" />
                  <AlertTitle>本次分析执行异常</AlertTitle>
                  <AlertDescription>
                    {Array.isArray(detail.errors) && detail.errors.length > 0
                      ? JSON.stringify(detail.errors[0], null, 2)
                      : "流程执行失败，请重试。"}
                  </AlertDescription>
                </Alert>
              ) : detail.status === "blocked" ? (
                <Alert className="border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>本次分析被阻断</AlertTitle>
                  <AlertDescription>
                    {(() => {
                      const first = Array.isArray(detail.errors) && detail.errors.length > 0 ? detail.errors[0] : null;
                      if (first && typeof first === "object") {
                        const msg = (first as Record<string, unknown>).message;
                        if (typeof msg === "string" && msg.trim()) return msg;
                        return JSON.stringify(first, null, 2);
                      }
                      return detail.overall_summary || "知识库文献未绑定或未就绪，请先完成绑定后重试。";
                    })()}
                  </AlertDescription>
                </Alert>
              ) : Array.isArray(detail.errors) && detail.errors.length > 0 ? (
                <Alert className="border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-800 dark:bg-amber-950 dark:text-amber-200">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertTitle>本次分析包含告警</AlertTitle>
                  <AlertDescription>{JSON.stringify(detail.errors[0], null, 2)}</AlertDescription>
                </Alert>
              ) : null}

              <div className="flex flex-wrap gap-2">
                <Badge variant={statusBadgeVariant(STATUS_COLOR[detail.status] ?? "default")}>
                  状态: {STATUS_LABEL[detail.status] ?? detail.status}
                </Badge>
                {detail.clinical_outcome ? (
                  <Badge variant={statusBadgeVariant(CLINICAL_OUTCOME_COLOR[detail.clinical_outcome] ?? "default")}>
                    临床结论: {CLINICAL_OUTCOME_LABEL[detail.clinical_outcome] ?? detail.clinical_outcome}
                  </Badge>
                ) : null}
                <Badge variant={statusBadgeVariant(detail.final_outcome === "insufficient_info" ? "gold" : detail.final_outcome === "blocked" ? "warning" : "blue")}>
                  流程结论: {FINAL_OUTCOME_LABEL[detail.final_outcome] ?? detail.final_outcome}
                </Badge>
                <Badge variant="secondary">风险: {detail.overall_risk_level ?? "未知"}</Badge>
              </div>

              <div className="rounded-lg border divide-y">
                {metaItems.map((item) => (
                  <div key={item.label} className="px-4 py-2.5 flex gap-2">
                    <span className="font-semibold">{item.label}：</span>
                    <span>{item.value}</span>
                  </div>
                ))}
              </div>

              {detail.doctor_report ? (
                <Card className="border shadow-none">
                  <CardHeader className="flex flex-row items-center justify-between space-y-0">
                    <CardTitle className="text-base">完整分析报告</CardTitle>
                    <Button variant="outline" size="sm" onClick={() => void onDownload("doctor_markdown")}>
                      导出完整报告
                    </Button>
                  </CardHeader>
                  <CardContent>
                    <div className="flex flex-col gap-3">
                      <Alert className="border-sky-200 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950 dark:text-sky-200">
                        <Info className="h-4 w-4" />
                        <AlertTitle>{detail.doctor_report.headline || "完整报告已生成。"}</AlertTitle>
                      </Alert>
                      <div className="flex flex-wrap gap-2">
                        <Badge variant="danger">不合理: {detail.doctor_report.counts?.issue ?? 0}</Badge>
                        <Badge variant="warning">待核验: {detail.doctor_report.counts?.needs_plan ?? 0}</Badge>
                        <Badge variant="success">合理: {detail.doctor_report.counts?.ok ?? 0}</Badge>
                      </div>

                      <div className="flex items-center gap-3 my-3">
                        <Separator className="flex-1" />
                        <span className="text-sm text-muted-foreground whitespace-nowrap">不合理项（优先处理）</span>
                        <Separator className="flex-1" />
                      </div>
                      {(() => {
                        const issueItems = (detail.doctor_report.items || []).filter(isIssueFinding);
                        return issueItems.length === 0 ? (
                          <div className="text-center py-8 text-muted-foreground">未识别到明确不合理项</div>
                        ) : (
                          issueItems.map((item, idx) => (
                            <Card key={item.finding_id || `doctor-unreasonable-${idx}`} className="border shadow-none">
                              <CardHeader className="flex flex-row items-center justify-between space-y-0 py-3">
                                <CardTitle className="text-sm">{`${idx + 1}. ${item.problem || "-"}`}</CardTitle>
                                <Badge variant={statusBadgeVariant(item.risk_level === "high" ? "error" : item.risk_level === "medium" ? "gold" : "default")}>
                                  {item.risk_level || "-"}
                                </Badge>
                              </CardHeader>
                              <CardContent>
                                <div className="flex flex-col gap-1.5">
                                  <span>
                                    <span className="font-semibold">结论：</span>
                                    {formatFindingTypeLabel(item.finding_type)}
                                  </span>
                                  <span>
                                    <span className="font-semibold">人话解释：</span>
                                    {item.plain_reason || item.reason || "-"}
                                  </span>
                                  {item.plain_reason && item.reason && item.plain_reason !== item.reason ? (
                                    <span>
                                      <span className="font-semibold">详细依据：</span>
                                      {item.reason}
                                    </span>
                                  ) : null}
                                  {item.case_condition ? (
                                    <span>
                                      <span className="font-semibold">文档具体情况：</span>
                                      {item.case_condition}
                                    </span>
                                  ) : null}
                                  {item.regimen ? (
                                    <span>
                                      <span className="font-semibold">文档用药方案：</span>
                                      {item.regimen}
                                    </span>
                                  ) : null}
                                  {item.guideline_clause ? (
                                    <span>
                                      <span className="font-semibold">指南具体条款：</span>
                                      {item.guideline_clause}
                                    </span>
                                  ) : null}
                                  {item.conflict_point ? (
                                    <span>
                                      <span className="font-semibold">冲突点：</span>
                                      {item.conflict_point}
                                    </span>
                                  ) : null}
                                  <div>
                                    <span className="font-semibold">文档证据：</span>
                                    <div className="ml-4">
                                      {((item.case_evidence || []).length > 0 ? item.case_evidence! : ["-"]).map((evidence, i) => (
                                        <div key={i} className="py-0.5">
                                          <span>{evidence}</span>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                  <div>
                                    <span className="font-semibold">指南证据：</span>
                                    <div className="ml-4">
                                      {((item.kb_evidence || []).length > 0 ? item.kb_evidence! : ["-"]).map((evidence, i) => (
                                        <div key={i} className="py-0.5">
                                          <span>{evidence}</span>
                                        </div>
                                      ))}
                                    </div>
                                  </div>
                                  <span>
                                    <span className="font-semibold">处理建议：</span>
                                    {item.recommendation || "-"}
                                  </span>
                                </div>
                              </CardContent>
                            </Card>
                          ))
                        );
                      })()}

                      <div className="flex items-center gap-3 my-3">
                        <Separator className="flex-1" />
                        <span className="text-sm text-muted-foreground whitespace-nowrap">其他项（待核验/合理）</span>
                        <Separator className="flex-1" />
                      </div>
                      {(() => {
                        const otherItems = (detail.doctor_report.items || []).filter((item) => !isIssueFinding(item));
                        return otherItems.length === 0 ? (
                          <div className="text-center py-8 text-muted-foreground">无</div>
                        ) : (
                          <div className="rounded-lg border divide-y">
                            {otherItems.map((item, idx) => (
                              <div key={item.finding_id || `doctor-other-${idx}`} className="px-4 py-2.5">
                                <div className="flex flex-col gap-0.5">
                                  <span>
                                    <span className="font-semibold">{item.problem || "-"}</span> · {formatFindingTypeLabel(item.finding_type)}
                                  </span>
                                  <span className="text-muted-foreground">{item.reason || "-"}</span>
                                </div>
                              </div>
                            ))}
                          </div>
                        );
                      })()}
                    </div>
                  </CardContent>
                </Card>
              ) : null}

              <div className="flex items-center gap-3 my-3">
                <Separator className="flex-1" />
                <span className="text-sm text-muted-foreground whitespace-nowrap">Findings</span>
                <Separator className="flex-1" />
              </div>

              {detail.status === "blocked" ? (
                <Alert className="border-sky-200 bg-sky-50 text-sky-900 dark:border-sky-800 dark:bg-sky-950 dark:text-sky-200">
                  <Info className="h-4 w-4" />
                  <AlertTitle>任务已阻断，结构化 findings 已隐藏</AlertTitle>
                  <AlertDescription>请先完成知识库文献绑定并确保文献索引成功，再重新发起分析。</AlertDescription>
                </Alert>
              ) : (Array.isArray(detail.findings) ? detail.findings : []).length === 0 ? (
                <div className="text-center py-8 text-muted-foreground">无 findings</div>
              ) : (
                (Array.isArray(detail.findings) ? detail.findings : []).map((finding, index) => {
                  const alertColorToken = FINDING_RESULT_COLOR[finding.finding_type] ?? "info";
                  const alertProps = findingAlertProps(alertColorToken);

                  return (
                    <Card key={finding.finding_id} className="border shadow-none">
                      <CardHeader className="flex flex-row items-center justify-between space-y-0 py-3">
                        <CardTitle className="text-sm">{`结论 ${index + 1} · ${FINDING_TYPE_LABEL[finding.finding_type] ?? finding.finding_type}`}</CardTitle>
                        <div className="flex gap-2">
                          <Badge variant="secondary">{compactFindingId(finding.finding_id)}</Badge>
                          <Badge variant={statusBadgeVariant(finding.risk_level === "high" ? "error" : finding.risk_level === "medium" ? "gold" : "green")}>
                            {finding.risk_level || "unknown"}
                          </Badge>
                          {finding.blocked ? <Badge variant="warning">blocked</Badge> : null}
                        </div>
                      </CardHeader>
                      <CardContent>
                        <div className="flex flex-col gap-2">
                          <Alert variant={alertProps.variant} className={alertProps.className}>
                            {alertProps.icon}
                            <AlertTitle>{findingVerdictText(finding.finding_type, finding.medication_name, finding.conclusion_text)}</AlertTitle>
                          </Alert>
                          <div>
                            <span className="font-semibold">触发条件：</span>
                            <div className="ml-4">
                              {formatTriggerConditions(finding.trigger_conditions).map((item, i) => (
                                <div key={i} className="py-0.5">
                                  <span className="font-semibold">{item.label}：</span>
                                  <span>{item.value}</span>
                                </div>
                              ))}
                            </div>
                          </div>
                          <div>
                            <span className="font-semibold">推理链路：</span>
                            <div className="ml-4">
                              {formatReasoningBlocks(finding.reasoning_path).map((item, i) => (
                                <div key={i} className="py-0.5">
                                  <span>{item}</span>
                                </div>
                              ))}
                            </div>
                          </div>
                          <span>
                            <span className="font-semibold">建议：</span>
                            {finding.recommendation || "-"}
                          </span>
                          <span>
                            <span className="font-semibold">置信度：</span>
                            {finding.confidence_score ?? "-"}
                          </span>
                          <span>
                            <span className="font-semibold">文献引用摘要：</span>
                            {(Array.isArray(finding.citation_summary) ? finding.citation_summary : []).join("；") || "-"}
                          </span>

                          <Table className="text-xs">
                            <TableHeader>
                              <TableRow>
                                <TableHead className="w-[90px]">来源</TableHead>
                                <TableHead className="w-[200px]">文档</TableHead>
                                <TableHead className="w-[120px]">版本</TableHead>
                                <TableHead className="w-[80px]">页码</TableHead>
                                <TableHead className="w-[100px]">段落</TableHead>
                                <TableHead>引用</TableHead>
                                <TableHead className="w-[100px]">分数</TableHead>
                              </TableRow>
                            </TableHeader>
                            <TableBody>
                              {(Array.isArray(finding.evidence) ? finding.evidence : []).length === 0 ? (
                                <TableRow>
                                  <TableCell colSpan={7} className="text-center text-muted-foreground">无证据</TableCell>
                                </TableRow>
                              ) : (
                                (Array.isArray(finding.evidence) ? finding.evidence : []).map((ev) => (
                                  <TableRow key={ev.evidence_id}>
                                    <TableCell>{sourceScopeLabel(ev.source_scope)}</TableCell>
                                    <TableCell>{ev.doc_title}</TableCell>
                                    <TableCell>{ev.doc_version}</TableCell>
                                    <TableCell>{ev.page_no}</TableCell>
                                    <TableCell>{ev.paragraph_id}</TableCell>
                                    <TableCell>
                                      <span className="truncate block max-w-[300px]" title={normalizeQuote(ev.quote_text)}>
                                        {normalizeQuote(ev.quote_text)}
                                      </span>
                                    </TableCell>
                                    <TableCell>{formatScore(ev.retrieval_score)}</TableCell>
                                  </TableRow>
                                ))
                              )}
                            </TableBody>
                          </Table>
                        </div>
                      </CardContent>
                    </Card>
                  );
                })
              )}
            </div>
          )}
        </CardContent>
      </Card>
      </Main>
    </>
  );
}
