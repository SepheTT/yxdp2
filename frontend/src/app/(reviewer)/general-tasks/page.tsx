"use client";

import { useEffect, useRef, useState } from "react";
import {
  Button,
  Card,
  Input,
  Select,
  Space,
  Tag,
  message,
} from "antd";
import {
  GeneralTaskDetail,
  SkillInstall,
  createGeneralTask,
  getGeneralTask,
  listMyInstalls,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const STATUS_COLORS: Record<string, string> = {
  queued: "default",
  running: "processing",
  success: "success",
  failed: "error",
};

export default function GeneralTasksPage(): JSX.Element {
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string | undefined>();
  const [inputText, setInputText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [taskDetail, setTaskDetail] = useState<GeneralTaskDetail | null>(null);
  const [messageApi, contextHolder] = message.useMessage();
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);

  useEffect(() => {
    void loadInstalls();
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, []);

  async function loadInstalls(): Promise<void> {
    try {
      const all = await listMyInstalls();
      const general = all.filter(
        (i) => i.execution_profile === "general_flexible"
      );
      setInstalls(general);
    } catch {
      // ignore — feature may be off
    }
  }

  async function handleSubmit(): Promise<void> {
    if (!selectedSkillId) {
      messageApi.warning("请选择一个技能");
      return;
    }
    if (!inputText.trim()) {
      messageApi.warning("请输入文本");
      return;
    }

    setSubmitting(true);
    setTaskDetail(null);

    try {
      const result = await createGeneralTask({
        skill_id: selectedSkillId,
        input_text: inputText.trim(),
      });

      setTaskDetail({
        run_id: result.run_id,
        skill_id: selectedSkillId,
        user_id: "",
        status: result.status,
        engine_profile: result.engine_profile,
        runtime_mode: result.runtime_mode,
        artifacts: [],
        warnings: [],
        created_at: new Date().toISOString(),
      });

      messageApi.success("任务已提交");
      startPolling(result.run_id);
    } catch (error) {
      messageApi.error(
        error instanceof Error ? error.message : "提交失败"
      );
    } finally {
      setSubmitting(false);
    }
  }

  function startPolling(runId: string): void {
    if (pollRef.current) clearInterval(pollRef.current);

    pollRef.current = setInterval(async () => {
      try {
        const detail = await getGeneralTask(runId);
        setTaskDetail(detail);

        if (detail.status === "success" || detail.status === "failed") {
          if (pollRef.current) {
            clearInterval(pollRef.current);
            pollRef.current = null;
          }
        }
      } catch {
        // ignore poll errors
      }
    }, 3000);
  }

  return (
    <>
      <Header breadcrumbs={[{ label: '通用任务' }]} />
      <Main>
      {contextHolder}

      <Card style={{ marginBottom: 16 }}>
        <Space direction="vertical" style={{ width: "100%" }} size="middle">
          <div>
            <div style={{ marginBottom: 4, fontWeight: 500 }}>选择技能</div>
            <Select
              placeholder="选择一个已安装的通用技能"
              style={{ width: "100%" }}
              value={selectedSkillId}
              onChange={setSelectedSkillId}
              options={installs.map((i) => ({
                label: i.display_name || i.skill_name || i.installed_skill_id,
                value: i.installed_skill_id,
              }))}
              notFoundContent="暂无可用的通用技能，请先在技能市场安装"
            />
          </div>

          <div>
            <div style={{ marginBottom: 4, fontWeight: 500 }}>输入文本</div>
            <Input.TextArea
              rows={6}
              value={inputText}
              onChange={(e) => setInputText(e.target.value)}
              placeholder="请输入要处理的文本内容..."
            />
          </div>

          <Button
            type="primary"
            onClick={handleSubmit}
            loading={submitting}
            disabled={!selectedSkillId || !inputText.trim()}
          >
            提交任务
          </Button>
        </Space>
      </Card>

      {taskDetail && (
        <Card title="执行结果">
          <Space direction="vertical" style={{ width: "100%" }}>
            <div>
              <strong>Run ID: </strong>
              <code>{taskDetail.run_id}</code>
            </div>
            <div>
              <strong>状态: </strong>
              <Tag color={STATUS_COLORS[taskDetail.status] ?? "default"}>
                {taskDetail.status}
              </Tag>
              {taskDetail.runtime_mode === "deep_agent" && (
                <Tag color="purple">Deep Agent</Tag>
              )}
              {(taskDetail.status === "queued" ||
                taskDetail.status === "running") && (
                <span style={{ color: "#999", fontSize: 12, marginLeft: 8 }}>
                  自动刷新中...
                </span>
              )}
            </div>
            {taskDetail.duration_ms != null && (
              <div>
                <strong>耗时: </strong>
                {(taskDetail.duration_ms / 1000).toFixed(1)}s
              </div>
            )}
            {taskDetail.warnings.length > 0 && (
              <div>
                <strong>警告: </strong>
                <ul style={{ margin: "4px 0", paddingLeft: 20 }}>
                  {taskDetail.warnings.map((w, i) => (
                    <li key={i} style={{ color: "#d48806" }}>{w}</li>
                  ))}
                </ul>
              </div>
            )}
            {taskDetail.output && (
              <div>
                <strong>输出: </strong>
                <pre
                  style={{
                    background: "#f5f5f5",
                    padding: 12,
                    borderRadius: 6,
                    whiteSpace: "pre-wrap",
                    maxHeight: 400,
                    overflow: "auto",
                  }}
                >
                  {taskDetail.output}
                </pre>
              </div>
            )}
            {taskDetail.artifacts.length > 0 && (
              <div>
                <strong>产出文件: </strong>
                <ul style={{ margin: "4px 0", paddingLeft: 20 }}>
                  {taskDetail.artifacts.map((a, i) => (
                    <li key={i}>
                      {a.name}{" "}
                      <span style={{ color: "#999", fontSize: 12 }}>
                        ({(a.size_bytes / 1024).toFixed(1)} KB)
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {taskDetail.error && (
              <div>
                <strong>错误{taskDetail.error_stage ? ` (${taskDetail.error_stage})` : ""}: </strong>
                <pre
                  style={{
                    background: "#fff2f0",
                    padding: 12,
                    borderRadius: 6,
                    color: "#cf1322",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  {taskDetail.error}
                </pre>
              </div>
            )}
            {taskDetail.trace && (
              <div>
                <strong>执行轨迹: </strong>
                <span style={{ color: "#999", fontSize: 12 }}>
                  {taskDetail.trace.total_llm_calls} 次 LLM 调用,{" "}
                  {taskDetail.trace.steps.length} 步代码执行,{" "}
                  {(taskDetail.trace.total_duration_ms / 1000).toFixed(1)}s
                </span>
              </div>
            )}
          </Space>
        </Card>
      )}
      </Main>
    </>
  );
}
