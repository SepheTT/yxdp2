"use client";

import { useEffect, useState } from "react";
import { useParams, useRouter } from "next/navigation";
import { Alert, Button, Card, Divider, Empty, List, Space, Table, Tag, Typography, message } from "antd";
import { ReviewDetail, downloadReviewReport, getReviewDetail, retryReview } from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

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
    return "病历";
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
  return `${med}：信息不足，暂无法完成有效点评。`;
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
  病历用药: "病历用药",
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

export default function ReviewDetailPage(): JSX.Element {
  const { runId } = useParams<{ runId: string }>();
  const router = useRouter();
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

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
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载详情失败");
    } finally {
      setLoading(false);
    }
  }

  async function onRetry(): Promise<void> {
    if (!runId) {
      return;
    }
    try {
      const result = await retryReview(runId);
      messageApi.success(`已创建重跑任务 ${result.run_id}`);
      router.push(`/reviews/${result.run_id}`);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "重跑失败");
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
      messageApi.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '点评详情' }]} />
      <Main>
      {contextHolder}
      <Card
        loading={loading}
        title={`点评详情 ${runId}`}
        extra={
          <Space>
            <Button onClick={() => void onDownload("markdown")}>导出 Markdown</Button>
            <Button onClick={() => void onDownload("doctor_markdown")}>导出医生版 Markdown</Button>
            <Button disabled title="PDF 导出暂未实现">导出 PDF</Button>
            <Button onClick={() => void onRetry()}>重跑</Button>
          </Space>
        }
      >
        {!detail ? (
          <Empty description="暂无数据" />
        ) : (
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            {detail.status === "failed" ? (
              <Alert
                type="error"
                showIcon
                message="本次点评执行异常"
                description={
                  Array.isArray(detail.errors) && detail.errors.length > 0
                    ? JSON.stringify(detail.errors[0], null, 2)
                    : "流程执行失败，请重试。"
                }
              />
            ) : detail.status === "blocked" ? (
              <Alert
                type="warning"
                showIcon
                message="本次点评被阻断"
                description={
                  (() => {
                    const first = Array.isArray(detail.errors) && detail.errors.length > 0 ? detail.errors[0] : null;
                    if (first && typeof first === "object") {
                      const msg = (first as Record<string, unknown>).message;
                      if (typeof msg === "string" && msg.trim()) return msg;
                      return JSON.stringify(first, null, 2);
                    }
                    return detail.overall_summary || "知识库文献未绑定或未就绪，请先完成绑定后重试。";
                  })()
                }
              />
            ) : Array.isArray(detail.errors) && detail.errors.length > 0 ? (
              <Alert
                type="warning"
                showIcon
                message="本次点评包含告警"
                description={JSON.stringify(detail.errors[0], null, 2)}
              />
            ) : null}

            <Space wrap>
              <Tag color={STATUS_COLOR[detail.status] ?? "default"}>
                状态: {STATUS_LABEL[detail.status] ?? detail.status}
              </Tag>
              {detail.clinical_outcome ? (
                <Tag color={CLINICAL_OUTCOME_COLOR[detail.clinical_outcome] ?? "default"}>
                  临床结论: {CLINICAL_OUTCOME_LABEL[detail.clinical_outcome] ?? detail.clinical_outcome}
                </Tag>
              ) : null}
              <Tag color={detail.final_outcome === "insufficient_info" ? "gold" : detail.final_outcome === "blocked" ? "warning" : "blue"}>
                流程结论: {FINAL_OUTCOME_LABEL[detail.final_outcome] ?? detail.final_outcome}
              </Tag>
              <Tag color="purple">风险: {detail.overall_risk_level ?? "未知"}</Tag>
            </Space>

            <List
              bordered
              dataSource={[
                { label: "病例名称", value: detail.case_name || "-" },
                { label: "患者标识", value: detail.patient_id_masked || "-" },
                { label: "总体结论", value: detail.overall_summary || "-" },
                { label: "模型", value: detail.model_info },
                { label: "技能版本", value: (Array.isArray(detail.skill_versions_used) ? detail.skill_versions_used : []).join(", ") || "-" },
                { label: "知识库快照", value: detail.kb_snapshot_id || "-" },
                { label: "创建时间", value: formatDateTime(detail.created_at) },
                { label: "结束时间", value: formatDateTime(detail.ended_at) },
                { label: "耗时", value: formatDuration(detail.duration_ms) }
              ]}
              renderItem={(item) => (
                <List.Item>
                  <Typography.Text strong>{item.label}：</Typography.Text>
                  <Typography.Text>{item.value}</Typography.Text>
                </List.Item>
              )}
            />

            {detail.doctor_report ? (
              <Card
                type="inner"
                title="医生可用点评报告"
                extra={
                  <Button size="small" onClick={() => void onDownload("doctor_markdown")}>
                    导出医生版
                  </Button>
                }
              >
                <Space direction="vertical" size={12} style={{ width: "100%" }}>
                  <Alert type="info" showIcon message={detail.doctor_report.headline || "医生版报告已生成。"} />
                  <Space wrap>
                    <Tag color="error">不合理: {detail.doctor_report.counts?.issue ?? 0}</Tag>
                    <Tag color="gold">待核验: {detail.doctor_report.counts?.needs_plan ?? 0}</Tag>
                    <Tag color="green">合理: {detail.doctor_report.counts?.ok ?? 0}</Tag>
                  </Space>

                  <Divider style={{ margin: "8px 0" }}>不合理项（优先处理）</Divider>
                  {(() => {
                    const issueItems = (detail.doctor_report.items || []).filter(isIssueFinding);
                    return issueItems.length === 0 ? (
                    <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="未识别到明确不合理项" />
                  ) : (
                    issueItems
                      .map((item, idx) => (
                        <Card
                          key={item.finding_id || `doctor-unreasonable-${idx}`}
                          type="inner"
                          title={`${idx + 1}. ${item.problem || "-"}`}
                          extra={<Tag color={item.risk_level === "high" ? "error" : item.risk_level === "medium" ? "gold" : "default"}>{item.risk_level || "-"}</Tag>}
                        >
                          <Space direction="vertical" size={6} style={{ width: "100%" }}>
                            <Typography.Text>
                              <Typography.Text strong>结论：</Typography.Text>
                              {formatFindingTypeLabel(item.finding_type)}
                            </Typography.Text>
                            <Typography.Text>
                              <Typography.Text strong>人话解释：</Typography.Text>
                              {item.plain_reason || item.reason || "-"}
                            </Typography.Text>
                            {item.plain_reason && item.reason && item.plain_reason !== item.reason ? (
                              <Typography.Text>
                                <Typography.Text strong>详细依据：</Typography.Text>
                                {item.reason}
                              </Typography.Text>
                            ) : null}
                            {item.case_condition ? (
                              <Typography.Text>
                                <Typography.Text strong>病历具体情况：</Typography.Text>
                                {item.case_condition}
                              </Typography.Text>
                            ) : null}
                            {item.regimen ? (
                              <Typography.Text>
                                <Typography.Text strong>病历用药方案：</Typography.Text>
                                {item.regimen}
                              </Typography.Text>
                            ) : null}
                            {item.guideline_clause ? (
                              <Typography.Text>
                                <Typography.Text strong>指南具体条款：</Typography.Text>
                                {item.guideline_clause}
                              </Typography.Text>
                            ) : null}
                            {item.conflict_point ? (
                              <Typography.Text>
                                <Typography.Text strong>冲突点：</Typography.Text>
                                {item.conflict_point}
                              </Typography.Text>
                            ) : null}
                            <div>
                              <Typography.Text strong>病历证据：</Typography.Text>
                              <List
                                size="small"
                                split={false}
                                dataSource={(item.case_evidence || []).length > 0 ? item.case_evidence : ["-"]}
                                renderItem={(evidence) => (
                                  <List.Item style={{ padding: "2px 0" }}>
                                    <Typography.Text>{evidence}</Typography.Text>
                                  </List.Item>
                                )}
                              />
                            </div>
                            <div>
                              <Typography.Text strong>指南证据：</Typography.Text>
                              <List
                                size="small"
                                split={false}
                                dataSource={(item.kb_evidence || []).length > 0 ? item.kb_evidence : ["-"]}
                                renderItem={(evidence) => (
                                  <List.Item style={{ padding: "2px 0" }}>
                                    <Typography.Text>{evidence}</Typography.Text>
                                  </List.Item>
                                )}
                              />
                            </div>
                            <Typography.Text>
                              <Typography.Text strong>处理建议：</Typography.Text>
                              {item.recommendation || "-"}
                            </Typography.Text>
                          </Space>
                        </Card>
                      ))
                  );
                  })()}

                  <Divider style={{ margin: "8px 0" }}>其他项（待核验/合理）</Divider>
                  <List
                    size="small"
                    bordered
                    dataSource={(detail.doctor_report.items || []).filter((item) => !isIssueFinding(item))}
                    locale={{ emptyText: "无" }}
                    renderItem={(item) => (
                      <List.Item>
                        <Space direction="vertical" size={2} style={{ width: "100%" }}>
                          <Typography.Text>
                            <Typography.Text strong>{item.problem || "-"}</Typography.Text> · {formatFindingTypeLabel(item.finding_type)}
                          </Typography.Text>
                          <Typography.Text type="secondary">{item.reason || "-"}</Typography.Text>
                        </Space>
                      </List.Item>
                    )}
                  />
                </Space>
              </Card>
            ) : null}

            <Divider style={{ margin: "8px 0" }}>Findings</Divider>

            {detail.status === "blocked" ? (
              <Alert
                type="info"
                showIcon
                message="任务已阻断，结构化 findings 已隐藏"
                description="请先完成知识库文献绑定并确保文献索引成功，再重新发起点评。"
              />
            ) : (Array.isArray(detail.findings) ? detail.findings : []).length === 0 ? (
              <Empty description="无 findings" />
            ) : (
              (Array.isArray(detail.findings) ? detail.findings : []).map((finding, index) => (
                <Card
                  key={finding.finding_id}
                  type="inner"
                  title={`结论 ${index + 1} · ${FINDING_TYPE_LABEL[finding.finding_type] ?? finding.finding_type}`}
                  extra={
                    <Space>
                      <Tag>{compactFindingId(finding.finding_id)}</Tag>
                      <Tag color={finding.risk_level === "high" ? "error" : finding.risk_level === "medium" ? "gold" : "green"}>
                        {finding.risk_level || "unknown"}
                      </Tag>
                      {finding.blocked ? <Tag color="warning">blocked</Tag> : null}
                    </Space>
                  }
                >
                  <Space direction="vertical" size={8} style={{ width: "100%" }}>
                    <Alert
                      type={(FINDING_RESULT_COLOR[finding.finding_type] as "success" | "error" | "warning" | "info") ?? "info"}
                      message={findingVerdictText(finding.finding_type, finding.medication_name, finding.conclusion_text)}
                      showIcon
                    />
                    <div>
                      <Typography.Text strong>触发条件：</Typography.Text>
                      <List
                        size="small"
                        split={false}
                        dataSource={formatTriggerConditions(finding.trigger_conditions)}
                        renderItem={(item) => (
                          <List.Item style={{ padding: "2px 0" }}>
                            <Typography.Text strong>{item.label}：</Typography.Text>
                            <Typography.Text>{item.value}</Typography.Text>
                          </List.Item>
                        )}
                      />
                    </div>
                    <div>
                      <Typography.Text strong>推理链路：</Typography.Text>
                      <List
                        size="small"
                        split={false}
                        dataSource={formatReasoningBlocks(finding.reasoning_path)}
                        renderItem={(item) => (
                          <List.Item style={{ padding: "2px 0" }}>
                            <Typography.Text>{item}</Typography.Text>
                          </List.Item>
                        )}
                      />
                    </div>
                    <Typography.Text>
                      <Typography.Text strong>建议：</Typography.Text>
                      {finding.recommendation || "-"}
                    </Typography.Text>
                    <Typography.Text>
                      <Typography.Text strong>置信度：</Typography.Text>
                      {finding.confidence_score ?? "-"}
                    </Typography.Text>
                    <Typography.Text>
                      <Typography.Text strong>文献引用摘要：</Typography.Text>
                      {(Array.isArray(finding.citation_summary) ? finding.citation_summary : []).join("；") || "-"}
                    </Typography.Text>

                    <Table
                      rowKey="evidence_id"
                      size="small"
                      pagination={false}
                      dataSource={Array.isArray(finding.evidence) ? finding.evidence : []}
                      columns={[
                        {
                          title: "来源",
                          dataIndex: "source_scope",
                          key: "source_scope",
                          width: 90,
                          render: (value: string | null) => sourceScopeLabel(value)
                        },
                        { title: "文档", dataIndex: "doc_title", key: "doc_title", width: 200 },
                        { title: "版本", dataIndex: "doc_version", key: "doc_version", width: 120 },
                        { title: "页码", dataIndex: "page_no", key: "page_no", width: 80 },
                        { title: "段落", dataIndex: "paragraph_id", key: "paragraph_id", width: 100 },
                        {
                          title: "引用",
                          dataIndex: "quote_text",
                          key: "quote_text",
                          render: (value: string) => (
                            <Typography.Text ellipsis={{ tooltip: normalizeQuote(value) }}>
                              {normalizeQuote(value)}
                            </Typography.Text>
                          )
                        },
                        {
                          title: "分数",
                          dataIndex: "retrieval_score",
                          key: "retrieval_score",
                          width: 100,
                          render: (value: number | null) => formatScore(value)
                        }
                      ]}
                      locale={{ emptyText: "无证据" }}
                      scroll={{ x: 1000 }}
                    />
                  </Space>
                </Card>
              ))
            )}
          </Space>
        )}
      </Card>
      </Main>
    </>
  );
}
