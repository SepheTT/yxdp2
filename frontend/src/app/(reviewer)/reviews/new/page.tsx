"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import {
  Alert,
  Button,
  Card,
  Form,
  Input,
  Select,
  Space,
  Steps,
  Switch,
  Tag,
  Typography,
  message,
} from "antd";
import { CheckCircle2, Clock, XCircle, Loader2 } from "lucide-react";
import {
  CreateReviewPayload,
  PHASE_GROUPS,
  type PhaseGroup,
  type ProgressEvent,
  REVIEW_TYPE_OPTIONS,
  type SkillItem,
  createReview,
  listSkills,
  subscribeReviewProgress,
  uploadFiles,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

type NewReviewValues = {
  case_name: string;
  patient_id_masked: string;
  source_type: "outpatient" | "inpatient" | "other";
  visit_date?: string;
  review_types: CreateReviewPayload["review_types"];
  chief_complaint?: string;
  known_allergies?: string;
  comorbidities: string[];
  manual_notes?: string;
  strict_mode: boolean;
  evidence_detail_level: "brief" | "full";
  allow_insufficient_judgement: boolean;
  selected_skill_ids: string[];
};

const REVIEW_DRAFT_KEY = "phase1_review_draft_v1";

function stripExtension(name: string): string {
  const trimmed = (name || "").trim();
  const dot = trimmed.lastIndexOf(".");
  if (dot <= 0) {
    return trimmed;
  }
  return trimmed.slice(0, dot);
}

function buildAutoCaseName(files: File[]): string {
  if (!files.length) {
    return "未命名病历";
  }
  const first = stripExtension(files[0]?.name || "") || "病历";
  if (files.length === 1) {
    return first;
  }
  return `${first} 等${files.length}份病历`;
}

function buildAutoPatientId(): string {
  const stamp = new Date().toISOString().replace(/[-:TZ.]/g, "").slice(0, 14);
  return `AUTO-${stamp}`;
}

// ─── Progress tracking types ─────────────────────────────────────────

type PhaseStatus = "waiting" | "running" | "done" | "error";

type PhaseState = {
  status: PhaseStatus;
  currentNodeLabel?: string;
  elapsed_s?: number;
};

function getPhaseIcon(status: PhaseStatus) {
  switch (status) {
    case "running":
      return <Loader2 className="w-4 h-4 animate-spin" />;
    case "done":
      return <CheckCircle2 className="w-4 h-4" />;
    case "error":
      return <XCircle className="w-4 h-4" />;
    default:
      return <Clock className="w-4 h-4" />;
  }
}

function getStepStatus(status: PhaseStatus): "wait" | "process" | "finish" | "error" {
  switch (status) {
    case "running":
      return "process";
    case "done":
      return "finish";
    case "error":
      return "error";
    default:
      return "wait";
  }
}

// ─── Progress Panel Component ────────────────────────────────────────

function ProgressPanel({
  runId,
  phases,
  doneNodes,
  totalNodes,
  errorMessage,
  onRetry,
}: {
  runId: string;
  phases: PhaseState[];
  doneNodes: number;
  totalNodes: number;
  errorMessage?: string | null;
  onRetry: () => void;
}) {
  return (
    <Card
      title="点评进行中"
      style={{ maxWidth: 920 }}
      extra={
        <Typography.Text type="secondary">
          {doneNodes}/{totalNodes} 节点完成
        </Typography.Text>
      }
    >
      <div style={{ marginBottom: 8 }}>
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          任务 ID: {runId}
        </Typography.Text>
      </div>

      <Steps
        direction="vertical"
        size="small"
        items={PHASE_GROUPS.map((group: PhaseGroup, idx: number) => {
          const ps = phases[idx] || { status: "waiting" as PhaseStatus };
          return {
            title: group.label,
            status: getStepStatus(ps.status),
            icon: getPhaseIcon(ps.status),
            description:
              ps.status === "running" && ps.currentNodeLabel
                ? `正在${ps.currentNodeLabel}...`
                : ps.status === "done" && ps.elapsed_s != null
                  ? `已完成 (${ps.elapsed_s.toFixed(1)}s)`
                  : ps.status === "error"
                    ? "执行出错"
                    : undefined,
          };
        })}
      />

      {errorMessage && (
        <div style={{ marginTop: 16 }}>
          <Alert
            type="error"
            showIcon
            message="执行失败"
            description={errorMessage}
            action={
              <Button size="small" onClick={onRetry}>
                重试
              </Button>
            }
          />
        </div>
      )}
    </Card>
  );
}

// ─── Main Page Component ─────────────────────────────────────────────

export default function NewReviewPage(): JSX.Element {
  const [form] = Form.useForm<NewReviewValues>();
  const [uploadFilesState, setUploadFilesState] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const router = useRouter();
  const [messageApi, contextHolder] = message.useMessage();

  // Progress tracking state
  const [trackingRunId, setTrackingRunId] = useState<string | null>(null);
  const [phaseStates, setPhaseStates] = useState<PhaseState[]>(
    PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus })),
  );
  const [doneNodeCount, setDoneNodeCount] = useState(0);
  const [progressError, setProgressError] = useState<string | null>(null);
  const totalNodes = 12;
  const cleanupRef = useRef<(() => void) | null>(null);
  // Track per-phase elapsed time accumulation
  const phaseElapsedRef = useRef<number[]>(PHASE_GROUPS.map(() => 0));

  const selectedFileNames = useMemo(() => uploadFilesState.map((file) => file.name), [uploadFilesState]);
  const selectedReviewTypes = Form.useWatch("review_types", form) ?? [];
  const skillOptions = useMemo(() => {
    const reviewTypeSet = new Set(selectedReviewTypes);
    const scoped = reviewTypeSet.size
      ? skills.filter((skill) => reviewTypeSet.has(skill.applicable_review_type))
      : skills;
    return scoped.map((skill) => ({
      label: `${skill.skill_name} (${skill.skill_code})`,
      value: skill.skill_id,
    }));
  }, [selectedReviewTypes, skills]);

  // Cleanup SSE on unmount
  useEffect(() => {
    return () => {
      cleanupRef.current?.();
    };
  }, []);

  useEffect(() => {
    try {
      const raw = window.localStorage.getItem(REVIEW_DRAFT_KEY);
      if (!raw) {
        return;
      }
      const parsed = JSON.parse(raw) as { values?: Partial<NewReviewValues>; saved_at?: string };
      if (!parsed?.values) {
        return;
      }
      form.setFieldsValue(parsed.values);
      if (parsed.saved_at) {
        messageApi.info(`已恢复草稿（${new Date(parsed.saved_at).toLocaleString()}）`);
      } else {
        messageApi.info("已恢复草稿");
      }
    } catch {
      // Ignore malformed drafts.
    }
  }, [form, messageApi]);

  useEffect(() => {
    let active = true;
    async function loadPublishedSkills(): Promise<void> {
      setSkillsLoading(true);
      try {
        const items = await listSkills({ status: "published" });
        if (!active) {
          return;
        }
        setSkills(items);
      } catch (error) {
        if (!active) {
          return;
        }
        messageApi.error(error instanceof Error ? error.message : "加载已发布 Skill 失败");
      } finally {
        if (active) {
          setSkillsLoading(false);
        }
      }
    }
    void loadPublishedSkills();
    return () => {
      active = false;
    };
  }, [messageApi]);

  useEffect(() => {
    const reviewTypeSet = new Set(selectedReviewTypes);
    if (!reviewTypeSet.size) {
      return;
    }
    const allowedIds = new Set(
      skills.filter((item) => reviewTypeSet.has(item.applicable_review_type)).map((item) => item.skill_id),
    );
    const selectedIds: string[] = Array.isArray(form.getFieldValue("selected_skill_ids"))
      ? form.getFieldValue("selected_skill_ids")
      : [];
    const nextSelected = selectedIds.filter((id) => allowedIds.has(id));
    if (nextSelected.length !== selectedIds.length) {
      form.setFieldValue("selected_skill_ids", nextSelected);
    }
  }, [form, selectedReviewTypes, skills]);

  const startProgressTracking = useCallback(
    (runId: string) => {
      setTrackingRunId(runId);
      setProgressError(null);
      setDoneNodeCount(0);
      const freshPhases = PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus }));
      setPhaseStates(freshPhases);
      phaseElapsedRef.current = PHASE_GROUPS.map(() => 0);

      const cleanup = subscribeReviewProgress(
        runId,
        // onEvent
        (event: ProgressEvent) => {
          const phaseIdx = event.phase ? event.phase - 1 : -1;

          setPhaseStates((prev) => {
            const next = [...prev];
            if (phaseIdx >= 0 && phaseIdx < next.length) {
              if (event.status === "start") {
                next[phaseIdx] = {
                  status: "running",
                  currentNodeLabel: event.label,
                };
              } else if (event.status === "done") {
                // Accumulate elapsed time for this phase
                phaseElapsedRef.current[phaseIdx] += event.elapsed_s ?? 0;

                // Check if this is the last node in the phase
                const phaseNodes = PHASE_GROUPS[phaseIdx].nodes;
                const isLastNode = event.node === phaseNodes[phaseNodes.length - 1];
                if (isLastNode) {
                  next[phaseIdx] = {
                    status: "done",
                    elapsed_s: phaseElapsedRef.current[phaseIdx],
                  };
                } else {
                  next[phaseIdx] = {
                    status: "running",
                    currentNodeLabel: event.label,
                  };
                }
              } else if (event.status === "error") {
                next[phaseIdx] = { status: "error" };
              }
            }
            return next;
          });

          if (event.status === "done") {
            setDoneNodeCount((c) => c + 1);
          }
        },
        // onComplete
        (status: string) => {
          // Mark all remaining phases as done
          setPhaseStates((prev) =>
            prev.map((ps) => (ps.status === "waiting" || ps.status === "running" ? { ...ps, status: "done" } : ps)),
          );
          // Navigate to result after a short delay
          setTimeout(() => {
            router.push(`/reviews/${runId}`);
          }, 1000);
        },
        // onError
        (errorMsg: string) => {
          setProgressError(errorMsg);
        },
      );

      cleanupRef.current = cleanup;
    },
    [router],
  );

  function onSaveDraft(): void {
    try {
      const values = form.getFieldsValue();
      window.localStorage.setItem(
        REVIEW_DRAFT_KEY,
        JSON.stringify({
          saved_at: new Date().toISOString(),
          values,
        }),
      );
      if (!uploadFilesState.length) {
        messageApi.success("草稿已保存");
      } else {
        messageApi.success("草稿已保存（文件需再次选择）");
      }
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "草稿保存失败");
    }
  }

  async function onFinish(values: NewReviewValues): Promise<void> {
    const caseName = (values?.case_name ?? "").trim() || buildAutoCaseName(uploadFilesState);
    const patientIdMasked = (values?.patient_id_masked ?? "").trim() || buildAutoPatientId();
    const reviewTypes = Array.isArray(values?.review_types) ? values.review_types : [];
    const sourceType = values?.source_type ?? "other";

    if (!reviewTypes.length) {
      messageApi.error("请至少选择一个点评类型");
      return;
    }
    if (!uploadFilesState.length) {
      messageApi.error("请先上传至少一个病历文件（支持 PDF/Word/文本）");
      return;
    }

    setSubmitting(true);
    try {
      const fileIds = await uploadFiles(uploadFilesState);

      const payload: CreateReviewPayload = {
        case_name: caseName,
        patient_id_masked: patientIdMasked,
        file_ids: fileIds,
        source_type: sourceType,
        visit_date: values.visit_date || undefined,
        review_types: reviewTypes,
        patient_context: {
          chief_complaint: values.chief_complaint?.trim() || "",
          known_allergies: values.known_allergies?.trim() || "",
          comorbidities: values.comorbidities || [],
          manual_notes: values.manual_notes?.trim() || "",
        },
        runtime_options: {
          strict_mode: values.strict_mode,
          evidence_detail_level: values.evidence_detail_level,
          allow_insufficient_judgement: values.allow_insufficient_judgement,
          selected_skill_ids: values.selected_skill_ids || [],
        },
      };

      const run = await createReview(payload);
      window.localStorage.removeItem(REVIEW_DRAFT_KEY);
      messageApi.success(`点评任务已提交：${run.run_id}`);

      // Switch to progress tracking view
      startProgressTracking(run.run_id);
    } catch (error) {
      console.error("create review failed", error);
      const text = error instanceof Error ? error.message : "创建点评失败";
      messageApi.error(text);
    } finally {
      setSubmitting(false);
    }
  }

  function handleRetry(): void {
    setTrackingRunId(null);
    setProgressError(null);
    setDoneNodeCount(0);
    setPhaseStates(PHASE_GROUPS.map(() => ({ status: "waiting" as PhaseStatus })));
    cleanupRef.current?.();
    cleanupRef.current = null;
  }

  // ─── Render ──────────────────────────────────────────────────────────

  // Progress tracking view
  if (trackingRunId) {
    return (
      <>
        <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '开始任务' }]} />
        <Main>
        {contextHolder}
        <ProgressPanel
          runId={trackingRunId}
          phases={phaseStates}
          doneNodes={doneNodeCount}
          totalNodes={totalNodes}
          errorMessage={progressError}
          onRetry={handleRetry}
        />
        </Main>
      </>
    );
  }

  // Form view
  return (
    <>
      <Header breadcrumbs={[{ label: '任务看板', href: '/reviews' }, { label: '开始任务' }]} />
      <Main>
      {contextHolder}
      <Card title="开始任务" style={{ maxWidth: 920 }}>
        <Alert
          style={{ marginBottom: 16 }}
          type="info"
          showIcon
          message={"先上传病历，再发起点评。系统会执行\u201c无证据不出结论\u201d的硬门禁。"}
        />
        <Form<NewReviewValues>
          form={form}
          layout="vertical"
          onFinish={onFinish}
          initialValues={{
            source_type: "inpatient",
            review_types: [],
            comorbidities: [],
            strict_mode: true,
            evidence_detail_level: "full",
            allow_insufficient_judgement: true,
            selected_skill_ids: [],
          }}
        >
          <Form.Item label="病例名称（可选，留空自动生成）" name="case_name">
            <Input placeholder="例如：张三住院病历（不填则按文件名生成）" />
          </Form.Item>
          <Form.Item label="患者脱敏ID（可选，留空自动生成）" name="patient_id_masked">
            <Input placeholder="P-2026-001（不填则自动生成）" />
          </Form.Item>
          <Form.Item label="病历来源" name="source_type" rules={[{ required: true, message: "请选择病历来源" }]}>
            <Select
              options={[
                { label: "住院", value: "inpatient" },
                { label: "门诊", value: "outpatient" },
                { label: "其他", value: "other" },
              ]}
            />
          </Form.Item>
          <Form.Item label="就诊日期" name="visit_date">
            <Input type="date" />
          </Form.Item>
          <Form.Item label="病历文件（支持 PDF/Word/文本）" required>
            <input
              type="file"
              accept=".pdf,.doc,.docx,.txt,.md,.rtf"
              multiple
              onChange={(event) => {
                const files = event.target.files ? Array.from(event.target.files) : [];
                setUploadFilesState(files);
                const existingCaseName = String(form.getFieldValue("case_name") || "").trim();
                if (!existingCaseName && files.length) {
                  form.setFieldValue("case_name", buildAutoCaseName(files));
                }
                const existingPatientId = String(form.getFieldValue("patient_id_masked") || "").trim();
                if (!existingPatientId) {
                  form.setFieldValue("patient_id_masked", buildAutoPatientId());
                }
              }}
            />
            <div style={{ marginTop: 8 }}>
              {selectedFileNames.length ? (
                selectedFileNames.map((name) => <Tag key={name}>{name}</Tag>)
              ) : (
                <Typography.Text type="secondary">尚未选择文件</Typography.Text>
              )}
            </div>
          </Form.Item>
          <Form.Item
            label="点评类型"
            name="review_types"
            rules={[{ required: true, type: "array", min: 1, message: "请至少选择一个点评类型" }]}
          >
            <Select mode="multiple" options={REVIEW_TYPE_OPTIONS} />
          </Form.Item>
          <Form.Item label="指定点评 Skill（可选）" name="selected_skill_ids">
            <Select
              mode="multiple"
              allowClear
              loading={skillsLoading}
              placeholder={
                skillOptions.length
                  ? "选择要使用的已发布 Skill（不选则自动匹配）"
                  : "暂无可用 Skill，请先在 Skill 管理中发布"
              }
              options={skillOptions}
            />
          </Form.Item>
          <Form.Item label="主诉" name="chief_complaint">
            <Input.TextArea rows={3} placeholder="可选" />
          </Form.Item>
          <Form.Item label="已知过敏史" name="known_allergies">
            <Input placeholder="可选" />
          </Form.Item>
          <Form.Item label="合并症" name="comorbidities">
            <Select mode="tags" placeholder="输入后回车" />
          </Form.Item>
          <Form.Item label="补充备注" name="manual_notes">
            <Input.TextArea rows={4} placeholder="可选" />
          </Form.Item>
          <Form.Item
            label="证据详情级别"
            name="evidence_detail_level"
            rules={[{ required: true, message: "请选择证据详情级别" }]}
          >
            <Select
              options={[
                { label: "简略", value: "brief" },
                { label: "完整", value: "full" },
              ]}
            />
          </Form.Item>
          <Form.Item label="严格模式" name="strict_mode" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Form.Item label="允许信息不足结论" name="allow_insufficient_judgement" valuePropName="checked">
            <Switch />
          </Form.Item>
          <Space>
            <Button type="primary" htmlType="submit" loading={submitting}>
              开始点评
            </Button>
            <Button onClick={() => onSaveDraft()}>保存草稿</Button>
          </Space>
        </Form>
      </Card>
      </Main>
    </>
  );
}
