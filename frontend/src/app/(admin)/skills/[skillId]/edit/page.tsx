"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  Alert,
  Button,
  Card,
  Empty,
  Form,
  Input,
  InputNumber,
  Modal,
  Popconfirm,
  Select,
  Space,
  Switch,
  Table,
  Tag,
  Typography,
  message
} from "antd";
import type { ColumnsType } from "antd/es/table";
import {
  KbBinding,
  KbSelectableDoc,
  SkillItem,
  SkillVersion,
  bindExistingDoc,
  compileSkillVersion,
  createSkillVersion,
  deleteKbBinding,
  getSelectableKb,
  getSkillDetail,
  listSkillBindings,
  listSkillVersions,
  publishSkillVersion,
  rollbackSkillVersion,
  updateKbBinding,
  validateSkillVersion
} from "@/lib/api";

type DraftVersionValues = {
  version_label?: string;
  clinical_intent?: string;
  logic_notes?: string;
  contraindication_notes?: string;
  input_schema_text: string;
  output_schema_text: string;
  rule_templates_text: string;
  risk_mapping_rules_text: string;
};

function parseJsonValue<T>(raw: string, fallback: T): T {
  const value = raw.trim();
  if (!value) {
    return fallback;
  }
  return JSON.parse(value) as T;
}

const ADMIN_TOKEN_KEY = "admin_token";
function getAdminToken(): string {
  return (typeof window !== "undefined" && localStorage.getItem(ADMIN_TOKEN_KEY)) || "";
}

export default function SkillEditPage(): JSX.Element {
  const { skillId } = useParams<{ skillId: string }>();
  const [draftForm] = Form.useForm<DraftVersionValues>();
  const [publishForm] = Form.useForm<{ version_id: string; release_note?: string }>();
  const [rollbackForm] = Form.useForm<{ target_version: string; rollback_reason?: string }>();

  const [skill, setSkill] = useState<SkillItem | null>(null);
  const [versions, setVersions] = useState<SkillVersion[]>([]);
  const [selectedVersionId, setSelectedVersionId] = useState<string>("");
  const [compiledDslText, setCompiledDslText] = useState("{}");
  const [validationResult, setValidationResult] = useState<string>("-");
  const [validationMessages, setValidationMessages] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [savingDraft, setSavingDraft] = useState(false);
  const [runningCompile, setRunningCompile] = useState(false);
  const [runningValidate, setRunningValidate] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [messageApi, contextHolder] = message.useMessage();

  // KB Binding state
  const [bindings, setBindings] = useState<KbBinding[]>([]);
  const [bindModalOpen, setBindModalOpen] = useState(false);
  const [selectableDocs, setSelectableDocs] = useState<KbSelectableDoc[]>([]);
  const [selectedDocId, setSelectedDocId] = useState<string>("");
  const [bindingLoading, setBindingLoading] = useState(false);

  useEffect(() => {
    if (!skillId) {
      return;
    }
    void load();
  }, [skillId]);

  const selectedVersion = useMemo(
    () => versions.find((item) => item.skill_version_id === selectedVersionId) ?? null,
    [versions, selectedVersionId]
  );

  function hydrateDraftForm(version: SkillVersion | null): void {
    if (!version) {
      draftForm.setFieldsValue({
        input_schema_text: "{}",
        output_schema_text: "{}",
        rule_templates_text: "[]",
        risk_mapping_rules_text: "[]"
      });
      setCompiledDslText("{}");
      setValidationResult("-");
      setValidationMessages([]);
      return;
    }

    draftForm.setFieldsValue({
      version_label: version.version_label,
      clinical_intent: version.clinical_intent ?? "",
      logic_notes: version.logic_notes ?? "",
      contraindication_notes: version.contraindication_notes ?? "",
      input_schema_text: JSON.stringify(version.input_schema ?? {}, null, 2),
      output_schema_text: JSON.stringify(version.output_schema ?? {}, null, 2),
      rule_templates_text: JSON.stringify(version.rule_templates ?? [], null, 2),
      risk_mapping_rules_text: JSON.stringify(version.risk_mapping_rules ?? [], null, 2)
    });
    setCompiledDslText(JSON.stringify(version.compiled_dsl ?? {}, null, 2));
    setValidationResult(version.validation_result ?? "-");
    setValidationMessages(version.validation_messages ?? []);
  }

  async function load(nextVersionId?: string): Promise<void> {
    setLoading(true);
    try {
      const [skillData, versionList] = await Promise.all([getSkillDetail(skillId), listSkillVersions(skillId)]);
      setSkill(skillData);
      setVersions(versionList);
      // Load KB bindings (best-effort, feature may be disabled)
      listSkillBindings(skillId, getAdminToken())
        .then(setBindings)
        .catch((err) => {
          console.error("KB bindings load failed:", err);
          const msg = err instanceof Error ? err.message.toLowerCase() : "";
          if (/admin.token|missing|invalid|forbidden|403|401/.test(msg)) {
            messageApi.warning("KB 绑定加载失败：鉴权未通过，请检查 Admin Token");
          } else if (/not.found|404|disabled/.test(msg)) {
            // feature disabled, silently skip
          } else {
            messageApi.warning("KB 绑定加载失败");
          }
        });

      const defaultVersion = nextVersionId
        ? versionList.find((item) => item.skill_version_id === nextVersionId)
        : versionList.find((item) => item.skill_version_id === selectedVersionId) ?? versionList[0];

      const versionId = defaultVersion?.skill_version_id ?? "";
      setSelectedVersionId(versionId);
      hydrateDraftForm(defaultVersion ?? null);
      publishForm.setFieldsValue({ version_id: versionId });
      rollbackForm.setFieldsValue({
        target_version: skillData.current_version ?? versionList[0]?.version_label
      });
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载 skill 详情失败");
    } finally {
      setLoading(false);
    }
  }

  async function onCreateDraft(values: DraftVersionValues): Promise<void> {
    setSavingDraft(true);
    try {
      const result = await createSkillVersion(skillId, {
        version_label: values.version_label?.trim() || undefined,
        clinical_intent: values.clinical_intent?.trim(),
        logic_notes: values.logic_notes?.trim(),
        contraindication_notes: values.contraindication_notes?.trim(),
        input_schema: parseJsonValue(values.input_schema_text, {}),
        output_schema: parseJsonValue(values.output_schema_text, {}),
        rule_templates: parseJsonValue(values.rule_templates_text, []),
        risk_mapping_rules: parseJsonValue(values.risk_mapping_rules_text, [])
      });

      messageApi.success(`草稿版本已创建：${result.version_id}`);
      await load(result.version_id);
    } catch (error) {
      const text = error instanceof Error ? error.message : "保存草稿失败";
      messageApi.error(text);
    } finally {
      setSavingDraft(false);
    }
  }

  async function onCompile(): Promise<void> {
    if (!selectedVersionId) {
      messageApi.warning("请先选择一个版本");
      return;
    }

    setRunningCompile(true);
    try {
      const result = await compileSkillVersion(skillId, selectedVersionId);
      setCompiledDslText(JSON.stringify(result.compiled_dsl, null, 2));
      setValidationResult(result.validation_result);
      setValidationMessages(result.validation_messages ?? []);
      messageApi.success("编译完成");
      await load(selectedVersionId);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "编译失败");
    } finally {
      setRunningCompile(false);
    }
  }

  async function onValidate(): Promise<void> {
    if (!selectedVersionId) {
      messageApi.warning("请先选择一个版本");
      return;
    }

    setRunningValidate(true);
    try {
      const parsedDsl = parseJsonValue<Record<string, unknown>>(compiledDslText, {});
      const result = await validateSkillVersion(skillId, selectedVersionId, parsedDsl);
      setValidationResult(result.validation_result);
      setValidationMessages(result.validation_messages ?? []);
      messageApi.success("校验完成");
      await load(selectedVersionId);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "校验失败，请确认 DSL JSON 合法");
    } finally {
      setRunningValidate(false);
    }
  }

  async function onPublish(values: { version_id: string; release_note?: string }): Promise<void> {
    setPublishing(true);
    try {
      await publishSkillVersion(skillId, values.version_id, values.release_note?.trim());
      messageApi.success("发布成功");
      await load(values.version_id);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "发布失败");
    } finally {
      setPublishing(false);
    }
  }

  async function onRollback(values: { target_version: string; rollback_reason?: string }): Promise<void> {
    setRollingBack(true);
    try {
      await rollbackSkillVersion(skillId, values.target_version, values.rollback_reason?.trim());
      messageApi.success(`已回滚到 ${values.target_version}`);
      await load();
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "回滚失败");
    } finally {
      setRollingBack(false);
    }
  }

  // ─── KB Binding Handlers ──────────────────────────────────────────

  async function openBindModal(): Promise<void> {
    setBindModalOpen(true);
    try {
      const docs = await getSelectableKb(skillId, getAdminToken());
      setSelectableDocs(docs);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "加载可选文档失败");
    }
  }

  async function onBindDoc(): Promise<void> {
    if (!selectedDocId) {
      messageApi.warning("请选择一个文档");
      return;
    }
    setBindingLoading(true);
    try {
      await bindExistingDoc(skillId, { doc_id: selectedDocId }, getAdminToken());
      messageApi.success("绑定成功");
      setBindModalOpen(false);
      setSelectedDocId("");
      const updated = await listSkillBindings(skillId, getAdminToken());
      setBindings(updated);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "绑定失败");
    } finally {
      setBindingLoading(false);
    }
  }

  async function onToggleEnabled(bindingId: string, enabled: boolean): Promise<void> {
    try {
      await updateKbBinding(skillId, bindingId, { enabled }, getAdminToken());
      const updated = await listSkillBindings(skillId, getAdminToken());
      setBindings(updated);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "更新失败");
    }
  }

  async function onPriorityChange(bindingId: string, priority: number): Promise<void> {
    try {
      await updateKbBinding(skillId, bindingId, { priority }, getAdminToken());
      const updated = await listSkillBindings(skillId, getAdminToken());
      setBindings(updated);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "更新优先级失败");
    }
  }

  async function onDeleteBinding(bindingId: string): Promise<void> {
    try {
      await deleteKbBinding(skillId, bindingId, getAdminToken());
      messageApi.success("已解绑");
      const updated = await listSkillBindings(skillId, getAdminToken());
      setBindings(updated);
    } catch (error) {
      messageApi.error(error instanceof Error ? error.message : "解绑失败");
    }
  }

  const bindingColumns: ColumnsType<KbBinding> = [
    { title: "文档标题", dataIndex: "doc_title", key: "doc_title", ellipsis: true },
    { title: "类型", dataIndex: "doc_type", key: "doc_type", width: 100 },
    { title: "范围", dataIndex: "binding_scope", key: "binding_scope", width: 120 },
    {
      title: "启用",
      dataIndex: "enabled",
      key: "enabled",
      width: 80,
      render: (value: boolean, record: KbBinding) => (
        <Switch checked={value} size="small" onChange={(checked) => void onToggleEnabled(record.binding_id, checked)} />
      ),
    },
    {
      title: "优先级",
      dataIndex: "priority",
      key: "priority",
      width: 100,
      render: (value: number, record: KbBinding) => (
        <InputNumber
          size="small"
          value={value}
          min={0}
          max={999}
          style={{ width: 70 }}
          onBlur={(e) => {
            const newVal = parseInt(e.target.value, 10);
            if (!isNaN(newVal) && newVal !== value) {
              void onPriorityChange(record.binding_id, newVal);
            }
          }}
        />
      ),
    },
    {
      title: "操作",
      key: "actions",
      width: 80,
      render: (_: unknown, record: KbBinding) => (
        <Popconfirm title="确认解绑？" onConfirm={() => void onDeleteBinding(record.binding_id)}>
          <Button type="link" danger size="small">
            解绑
          </Button>
        </Popconfirm>
      ),
    },
  ];

  const versionColumns: ColumnsType<SkillVersion> = [
    { title: "Version ID", dataIndex: "skill_version_id", key: "skill_version_id", width: 300 },
    { title: "版本号", dataIndex: "version_label", key: "version_label", width: 140 },
    {
      title: "校验",
      dataIndex: "validation_result",
      key: "validation_result",
      width: 120,
      render: (value: string | null) => <Tag color={value === "pass" ? "success" : value === "error" ? "error" : "gold"}>{value || "-"}</Tag>
    },
    {
      title: "已发布",
      dataIndex: "is_published",
      key: "is_published",
      width: 100,
      render: (value: boolean) => (value ? <Tag color="success">yes</Tag> : <Tag>no</Tag>)
    },
    { title: "创建时间", dataIndex: "created_at", key: "created_at", width: 220 }
  ];

  return (
    <div className="page-container">
      {contextHolder}
      <Space direction="vertical" size={16} style={{ width: "100%" }}>
        <Card
          loading={loading}
          title={`Skill 编辑器 · ${skill?.skill_name || skillId}`}
          extra={<Link href="/skills">返回 Skill 列表</Link>}
        >
          {skill ? (
            <Space direction="vertical" size={8}>
              <Typography.Text>
                <Typography.Text strong>Skill Code：</Typography.Text>
                {skill.skill_code}
              </Typography.Text>
              <Typography.Text>
                <Typography.Text strong>状态：</Typography.Text>
                {skill.status}
              </Typography.Text>
              <Typography.Text>
                <Typography.Text strong>当前版本：</Typography.Text>
                {skill.current_version || "-"}
              </Typography.Text>
            </Space>
          ) : (
            <Empty description="Skill 不存在或加载失败" />
          )}
        </Card>

        <Card title="版本历史">
          <Space style={{ marginBottom: 12 }} wrap>
            <Select
              placeholder="选择版本"
              value={selectedVersionId || undefined}
              style={{ width: 420 }}
              options={versions.map((item) => ({
                value: item.skill_version_id,
                label: `${item.version_label} (${item.skill_version_id.slice(0, 8)})${item.is_published ? " · published" : ""}`
              }))}
              onChange={(value) => {
                setSelectedVersionId(value);
                const version = versions.find((item) => item.skill_version_id === value) ?? null;
                hydrateDraftForm(version);
                publishForm.setFieldsValue({ version_id: value });
              }}
            />
          </Space>

          <Table<SkillVersion>
            rowKey="skill_version_id"
            dataSource={versions}
            columns={versionColumns}
            pagination={false}
            scroll={{ x: 1200 }}
          />
        </Card>

        <Card title="草稿编辑 / 新建版本">
          <Alert
            type="info"
            showIcon
            style={{ marginBottom: 16 }}
            message="保存会创建新版本。若要修改已有版本，请复制其 JSON/文本后新建草稿。"
          />
          <Form<DraftVersionValues>
            form={draftForm}
            layout="vertical"
            onFinish={onCreateDraft}
            initialValues={{
              input_schema_text: "{}",
              output_schema_text: "{}",
              rule_templates_text: "[]",
              risk_mapping_rules_text: "[]"
            }}
          >
            <Form.Item label="版本号（可选）" name="version_label">
              <Input placeholder="如：v1.1.0-draft" />
            </Form.Item>
            <Form.Item label="临床意图" name="clinical_intent">
              <Input.TextArea rows={3} />
            </Form.Item>
            <Form.Item label="逻辑说明" name="logic_notes">
              <Input.TextArea rows={3} />
            </Form.Item>
            <Form.Item label="禁忌说明" name="contraindication_notes">
              <Input.TextArea rows={3} />
            </Form.Item>
            <Form.Item label="Input Schema(JSON)" name="input_schema_text" rules={[{ required: true, message: "必填" }]}>
              <Input.TextArea rows={6} />
            </Form.Item>
            <Form.Item label="Output Schema(JSON)" name="output_schema_text" rules={[{ required: true, message: "必填" }]}>
              <Input.TextArea rows={6} />
            </Form.Item>
            <Form.Item label="Rule Templates(JSON Array)" name="rule_templates_text" rules={[{ required: true, message: "必填" }]}>
              <Input.TextArea rows={6} />
            </Form.Item>
            <Form.Item
              label="Risk Mapping Rules(JSON Array)"
              name="risk_mapping_rules_text"
              rules={[{ required: true, message: "必填" }]}
            >
              <Input.TextArea rows={6} />
            </Form.Item>
            <Button type="primary" htmlType="submit" loading={savingDraft}>
              保存草稿版本
            </Button>
          </Form>
        </Card>

        <Card
          title="编译与校验"
          extra={
            <Space>
              <Button loading={runningCompile} onClick={() => void onCompile()}>
                自动编译
              </Button>
              <Button loading={runningValidate} onClick={() => void onValidate()}>
                校验 DSL
              </Button>
            </Space>
          }
        >
          {selectedVersion ? (
            <Space direction="vertical" size={10} style={{ width: "100%" }}>
              <Typography.Text>
                当前版本：{selectedVersion.version_label} ({selectedVersion.skill_version_id})
              </Typography.Text>
              <Typography.Text>
                校验结果：
                <Tag color={validationResult === "pass" ? "success" : validationResult === "error" ? "error" : "gold"}>
                  {validationResult}
                </Tag>
              </Typography.Text>
              <Input.TextArea rows={10} value={compiledDslText} onChange={(event) => setCompiledDslText(event.target.value)} />
              <Card type="inner" title="校验消息">
                {validationMessages.length ? (
                  <ul style={{ margin: 0 }}>
                    {validationMessages.map((item) => (
                      <li key={item}>{item}</li>
                    ))}
                  </ul>
                ) : (
                  <Typography.Text type="secondary">无消息</Typography.Text>
                )}
              </Card>
            </Space>
          ) : (
            <Empty description="暂无版本可编译" />
          )}
        </Card>

        <Card title="发布与回滚">
          <Space direction="vertical" size={16} style={{ width: "100%" }}>
            <Form form={publishForm} layout="inline" onFinish={onPublish}>
              <Form.Item label="发布版本" name="version_id" rules={[{ required: true, message: "必选" }]}>
                <Select
                  style={{ width: 420 }}
                  options={versions.map((item) => ({
                    label: `${item.version_label} (${item.skill_version_id.slice(0, 8)})`,
                    value: item.skill_version_id
                  }))}
                />
              </Form.Item>
              <Form.Item label="发布说明" name="release_note">
                <Input style={{ width: 360 }} placeholder="例如：调整 PPI 风险映射" />
              </Form.Item>
              <Form.Item>
                <Button type="primary" htmlType="submit" loading={publishing}>
                  发布
                </Button>
              </Form.Item>
            </Form>

            <Form form={rollbackForm} layout="inline" onFinish={onRollback}>
              <Form.Item label="回滚目标版本" name="target_version" rules={[{ required: true, message: "必选" }]}>
                <Select
                  style={{ width: 260 }}
                  options={versions.map((item) => ({
                    label: item.version_label,
                    value: item.version_label
                  }))}
                />
              </Form.Item>
              <Form.Item label="回滚原因" name="rollback_reason">
                <Input style={{ width: 360 }} placeholder="例如：线上误判率升高" />
              </Form.Item>
              <Form.Item>
                <Button danger htmlType="submit" loading={rollingBack}>
                  回滚
                </Button>
              </Form.Item>
            </Form>
          </Space>
        </Card>

        {/* KB 绑定管理 */}
        <Card
          title="KB 绑定管理"
          extra={
            <Button type="primary" size="small" onClick={() => void openBindModal()}>
              绑定已有文档
            </Button>
          }
        >
          {bindings.length > 0 ? (
            <Table<KbBinding>
              rowKey="binding_id"
              dataSource={bindings}
              columns={bindingColumns}
              pagination={false}
              size="small"
            />
          ) : (
            <Empty description="暂无绑定文档" />
          )}
        </Card>

        <Modal
          title="绑定已有 KB 文档"
          open={bindModalOpen}
          onOk={() => void onBindDoc()}
          onCancel={() => { setBindModalOpen(false); setSelectedDocId(""); }}
          confirmLoading={bindingLoading}
          okText="绑定"
          cancelText="取消"
        >
          <Select
            placeholder="选择文档"
            value={selectedDocId || undefined}
            style={{ width: "100%" }}
            showSearch
            optionFilterProp="label"
            options={selectableDocs
              .filter((doc) => !doc.already_bound)
              .map((doc) => ({
                value: doc.doc_id,
                label: `${doc.doc_title} (${doc.doc_type})`,
              }))}
            onChange={setSelectedDocId}
          />
        </Modal>
      </Space>
    </div>
  );
}
