"use client";

import { Button, Card, Form, Input, Select, Space, Switch } from "antd";

const REVIEW_TYPES = [
  { label: "脑卒中", value: "stroke_medication_review" },
  { label: "肺炎", value: "pneumonia_medication_review" },
  { label: "PPI", value: "ppi_medication_review" },
  { label: "抗菌药", value: "antibiotic_medication_review" }
];

export default function NewReviewPage() {
  return (
    <main style={{ padding: 24 }}>
      <Card title="新建点评（Phase 1）" style={{ maxWidth: 920 }}>
        <Form layout="vertical">
          <Form.Item label="病例名称" name="case_name" required>
            <Input placeholder="例如：张三住院病历" />
          </Form.Item>
          <Form.Item label="患者脱敏ID" name="patient_id_masked" required>
            <Input placeholder="P-2026-001" />
          </Form.Item>
          <Form.Item label="点评类型" name="review_types" required>
            <Select mode="multiple" options={REVIEW_TYPES} />
          </Form.Item>
          <Form.Item label="严格模式" name="strict_mode" initialValue={true}>
            <Switch defaultChecked />
          </Form.Item>
          <Space>
            <Button type="primary">开始点评</Button>
            <Button>保存草稿</Button>
          </Space>
        </Form>
      </Card>
    </main>
  );
}
