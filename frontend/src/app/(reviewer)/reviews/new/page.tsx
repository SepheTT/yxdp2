"use client";

import { useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Alert, Button, Card, Form, Input, Select, Space, Switch, Tag, Typography, message } from "antd";
import { CreateReviewPayload, REVIEW_TYPE_OPTIONS, createReview, uploadFiles } from "@/lib/api";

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
};

export default function NewReviewPage(): JSX.Element {
  const [form] = Form.useForm<NewReviewValues>();
  const [uploadFilesState, setUploadFilesState] = useState<File[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const router = useRouter();
  const [messageApi, contextHolder] = message.useMessage();

  const selectedFileNames = useMemo(() => uploadFilesState.map((file) => file.name), [uploadFilesState]);

  async function onFinish(values: NewReviewValues): Promise<void> {
    if (!uploadFilesState.length) {
      messageApi.error("请先上传至少一个病历文件（支持 PDF/Word/文本）");
      return;
    }

    setSubmitting(true);
    try {
      const fileIds = await uploadFiles(uploadFilesState);

      const payload: CreateReviewPayload = {
        case_name: values.case_name.trim(),
        patient_id_masked: values.patient_id_masked.trim(),
        file_ids: fileIds,
        source_type: values.source_type,
        visit_date: values.visit_date || undefined,
        review_types: values.review_types,
        patient_context: {
          chief_complaint: values.chief_complaint?.trim() || "",
          known_allergies: values.known_allergies?.trim() || "",
          comorbidities: values.comorbidities || [],
          manual_notes: values.manual_notes?.trim() || ""
        },
        runtime_options: {
          strict_mode: values.strict_mode,
          evidence_detail_level: values.evidence_detail_level,
          allow_insufficient_judgement: values.allow_insufficient_judgement
        }
      };

      const run = await createReview(payload);
      messageApi.success(`点评任务已创建：${run.run_id}`);
      router.push(`/reviews/${run.run_id}`);
    } catch (error) {
      const text = error instanceof Error ? error.message : "创建点评失败";
      messageApi.error(text);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <main style={{ padding: 24 }}>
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
            review_types: ["ppi_medication_review"],
            comorbidities: [],
            strict_mode: true,
            evidence_detail_level: "full",
            allow_insufficient_judgement: true
          }}
        >
          <Form.Item label="病例名称" name="case_name" required>
            <Input placeholder="例如：张三住院病历" />
          </Form.Item>
          <Form.Item label="患者脱敏ID" name="patient_id_masked" required>
            <Input placeholder="P-2026-001" />
          </Form.Item>
          <Form.Item label="病历来源" name="source_type" required>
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
          <Form.Item label="点评类型" name="review_types" required>
            <Select mode="multiple" options={REVIEW_TYPE_OPTIONS} />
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
          <Form.Item label="证据详情级别" name="evidence_detail_level" required>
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
            <Button onClick={() => messageApi.info("Phase 1 暂未实现点评草稿保存")}>保存草稿</Button>
          </Space>
        </Form>
      </Card>
    </main>
  );
}
