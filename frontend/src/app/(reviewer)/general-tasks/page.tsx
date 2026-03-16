"use client";

import { useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { toast } from "sonner";
import {
  GeneralTaskDetail,
  SkillInstall,
  createGeneralTask,
  getGeneralTask,
  listMyInstalls,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";

const STATUS_BADGE: Record<string, string> = {
  queued: "bg-zinc-100 text-zinc-700 border-zinc-200",
  running: "bg-blue-100 text-blue-700 border-blue-200",
  success: "bg-green-100 text-green-700 border-green-200",
  failed: "bg-red-100 text-red-700 border-red-200",
};

export default function GeneralTasksPage(): JSX.Element {
  const [installs, setInstalls] = useState<SkillInstall[]>([]);
  const [selectedSkillId, setSelectedSkillId] = useState<string | undefined>();
  const [inputText, setInputText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [taskDetail, setTaskDetail] = useState<GeneralTaskDetail | null>(null);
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
      toast.warning("请选择一个技能");
      return;
    }
    if (!inputText.trim()) {
      toast.warning("请输入文本");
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

      toast.success("任务已提交");
      startPolling(result.run_id);
    } catch (error) {
      toast.error(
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
      <Header breadcrumbs={[{ label: "通用任务" }]} />
      <Main>
        <Card className="mb-4">
          <CardContent className="pt-6">
            <div className="flex flex-col gap-4">
              <div>
                <div className="mb-1 font-medium text-sm">选择技能</div>
                <Select
                  value={selectedSkillId}
                  onValueChange={setSelectedSkillId}
                >
                  <SelectTrigger className="w-full">
                    <SelectValue placeholder="选择一个已安装的通用技能" />
                  </SelectTrigger>
                  <SelectContent>
                    {installs.length === 0 ? (
                      <SelectItem value="__empty" disabled>
                        暂无可用的通用技能，请先在技能市场安装
                      </SelectItem>
                    ) : (
                      installs.map((i) => (
                        <SelectItem
                          key={i.installed_skill_id}
                          value={i.installed_skill_id}
                        >
                          {i.display_name || i.skill_name || i.installed_skill_id}
                        </SelectItem>
                      ))
                    )}
                  </SelectContent>
                </Select>
              </div>

              <div>
                <div className="mb-1 font-medium text-sm">输入文本</div>
                <Textarea
                  rows={6}
                  value={inputText}
                  onChange={(e) => setInputText(e.target.value)}
                  placeholder="请输入要处理的文本内容..."
                />
              </div>

              <Button
                onClick={handleSubmit}
                disabled={submitting || !selectedSkillId || !inputText.trim()}
              >
                {submitting && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                提交任务
              </Button>
            </div>
          </CardContent>
        </Card>

        {taskDetail && (
          <Card>
            <CardHeader>
              <CardTitle>执行结果</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="flex flex-col gap-3">
                <div>
                  <strong>Run ID: </strong>
                  <code className="text-sm">{taskDetail.run_id}</code>
                </div>
                <div className="flex items-center gap-2">
                  <strong>状态: </strong>
                  <Badge
                    variant="secondary"
                    className={STATUS_BADGE[taskDetail.status] ?? ""}
                  >
                    {taskDetail.status}
                  </Badge>
                  {taskDetail.runtime_mode === "deep_agent" && (
                    <Badge
                      variant="secondary"
                      className="bg-purple-100 text-purple-700 border-purple-200"
                    >
                      Deep Agent
                    </Badge>
                  )}
                  {(taskDetail.status === "queued" ||
                    taskDetail.status === "running") && (
                    <span className="text-muted-foreground text-xs ml-2">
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
                    <ul className="my-1 pl-5">
                      {taskDetail.warnings.map((w, i) => (
                        <li key={i} className="text-amber-600">{w}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {taskDetail.output && (
                  <div>
                    <strong>输出: </strong>
                    <pre className="bg-muted p-3 rounded-md whitespace-pre-wrap max-h-[400px] overflow-auto text-sm mt-1">
                      {taskDetail.output}
                    </pre>
                  </div>
                )}
                {taskDetail.artifacts.length > 0 && (
                  <div>
                    <strong>产出文件: </strong>
                    <ul className="my-1 pl-5">
                      {taskDetail.artifacts.map((a, i) => (
                        <li key={i}>
                          {a.name}{" "}
                          <span className="text-muted-foreground text-xs">
                            ({(a.size_bytes / 1024).toFixed(1)} KB)
                          </span>
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
                {taskDetail.error && (
                  <div>
                    <strong>
                      错误{taskDetail.error_stage ? ` (${taskDetail.error_stage})` : ""}:{" "}
                    </strong>
                    <pre className="bg-red-50 p-3 rounded-md text-red-700 whitespace-pre-wrap text-sm mt-1">
                      {taskDetail.error}
                    </pre>
                  </div>
                )}
                {taskDetail.trace && (
                  <div>
                    <strong>执行轨迹: </strong>
                    <span className="text-muted-foreground text-xs">
                      {taskDetail.trace.total_llm_calls} 次 LLM 调用,{" "}
                      {taskDetail.trace.steps.length} 步代码执行,{" "}
                      {(taskDetail.trace.total_duration_ms / 1000).toFixed(1)}s
                    </span>
                  </div>
                )}
              </div>
            </CardContent>
          </Card>
        )}
      </Main>
    </>
  );
}
