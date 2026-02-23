"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Alert, Button, Card, Form, Input, Select, Space, Switch, Tag, Typography, message } from "antd";
import { CreateReviewPayload, REVIEW_TYPE_OPTIONS, SkillItem, createReview, listSkills, uploadFiles } from "@/lib/api";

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

export default function NewReviewPage(): JSX.Element {
  const [form] = Form.useForm<NewReviewValues>();
  const [uploadFilesState, setUploadFilesState] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [skills, setSkills] = useState<SkillItem[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const router = useRouter();
  const [messageApi, contextHolder] = message.useMessage();

  const selectedFileNames = useMemo(() => uploadFilesState.map((file) => file.name), [uploadFilesState]);
  const selectedReviewTypes = Form.useWatch("review_types", form) ?? [];
  const skillOptions = useMemo(() => {
    const reviewTypeSet = new Set(selectedReviewTypes);
    const scoped = reviewTypeSet.size
      ? skills.filter((skill) => reviewTypeSet.has(skill.applicable_review_type))
      : skills;
    return scoped.map((skill) => ({
      label: `${skill.skill_name} (${skill.skill_code})`,
      value: skill.skill_id
    }));
  }, [selectedReviewTypes, skills]);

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
      skills.filter((item) => reviewTypeSet.has(item.applicable_review_type)).map((item) => item.skill_id)
    );
    const selectedIds: string[] = Array.isArray(form.getFieldValue("selected_skill_ids"))
      ? form.getFieldValue("selected_skill_ids")
      : [];
    const nextSelected = selectedIds.filter((id) => allowedIds.has(id));
    if (nextSelected.length !== selectedIds.length) {
      form.setFieldValue("selected_skill_ids", nextSelected);
    }
  }, [form, selectedReviewTypes, skills]);

  function onSaveDraft(): void {
    try {
      const values = form.getFieldsValue();
      window.localStorage.setItem(
        REVIEW_DRAFT_KEY,
        JSON.stringify({
          saved_at: new Date().toISOString(),
          values
        })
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
          manual_notes: values.manual_notes?.trim() || ""
        },
        runtime_options: {
          strict_mode: values.strict_mode,
          evidence_detail_level: values.evidence_detail_level,
          allow_insufficient_judgement: values.allow_insufficient_judgement,
          selected_skill_ids: values.selected_skill_ids || []
        }
      };

      const run = await createReview(payload);
      window.localStorage.removeItem(REVIEW_DRAFT_KEY);
      messageApi.success(`点评任务已创建：${run.run_id}`);
      router.push(`/reviews/${run.run_id}`);
    } catch (error) {
      // Keep client-side stack for local debugging while showing concise toast to users.
      console.error("create review failed", error);
      const text = error instanceof Error ? error.message : "创建点评失败";
      messageApi.error(text);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="page-container">
      {contextHolder}
      <Card title="新建点评（Phase 1）" style={{ maxWidth: 920 }}>
        <Alert
          style={{ marginBottom: 16 }}
          type="info"
          showIcon
          message="先上传病历，再发起点评。系统会执行“无证据不出结论”的硬门禁。"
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
            selected_skill_ids: []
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
                { label: "其他", value: "other" }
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
            rules={[
              { required: true, type: "array", min: 1, message: "请至少选择一个点评类型" }
            ]}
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
                { label: "完整", value: "full" }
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
    </div>
  );
}
