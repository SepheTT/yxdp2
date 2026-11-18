"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import {
  ApiRequestError,
  createScheduledTask,
  updateScheduledTask,
  listSelectableScheduledSkills,
  previewCron,
  type ScheduledTask,
} from "@/lib/api";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogFooter,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { RadioGroup, RadioGroupItem } from "@/components/ui/radio-group";
import { Switch } from "@/components/ui/switch";
import { Loader2 } from "lucide-react";
import { oneShotInputValue, oneShotInstant } from './one-shot';

const CRON_PRESETS: { label: string; template: string }[] = [
  { label: "每天", template: "{MM} {HH} * * *" },
  { label: "每周一", template: "{MM} {HH} * * 1" },
  { label: "工作日", template: "{MM} {HH} * * 1-5" },
  { label: "每月1日", template: "{MM} {HH} 1 * *" },
  { label: "自定义", template: "" },
];

interface TaskDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  task: ScheduledTask | null;
  onSuccess: () => void;
  /**
   * Pre-selection handed over by 「创建定时任务」 on the publish success page.
   * `versionId` is an exact published version: it is submitted with the task and
   * the scheduler runs that version, instead of re-resolving "whatever is
   * published" at fire time.
   */
  presetSkillId?: string | null;
  presetSkillVersionId?: string | null;
}

export function TaskDialog({
  open,
  onOpenChange,
  task,
  onSuccess,
  presetSkillId = null,
  presetSkillVersionId = null,
}: TaskDialogProps) {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isEdit = !!task;

  // Form state
  const [taskName, setTaskName] = useState("");
  const [skillId, setSkillId] = useState("");
  const [skillVersionId, setSkillVersionId] = useState<string | null>(null);
  const [inputText, setInputText] = useState("");
  const [triggerType, setTriggerType] = useState<ScheduledTask['trigger_type']>("cron");
  const [runAt, setRunAt] = useState('');
  const [cronPreset, setCronPreset] = useState("每天");
  const [cronTime, setCronTime] = useState("08:00");
  const [cronExpression, setCronExpression] = useState("0 8 * * *");
  const [intervalSeconds, setIntervalSeconds] = useState(3600);
  const [intervalUnit, setIntervalUnit] = useState<"minutes" | "hours">("hours");
  const [intervalValue, setIntervalValue] = useState(1);
  const [maxRetries, setMaxRetries] = useState(0);
  const [retryDelay, setRetryDelay] = useState(60);
  const [timeoutSeconds, setTimeoutSeconds] = useState(600);
  const [networkEnabled, setNetworkEnabled] = useState(false);
  const [notifyOn, setNotifyOn] = useState<"always" | "failure" | "never">("failure");

  // Skills list
  const [skills, setSkills] = useState<Array<{ skill_id: string; skill_name: string }>>([]);

  // Cron preview
  const [cronPreviewRuns, setCronPreviewRuns] = useState<string[]>([]);
  const [cronError, setCronError] = useState("");
  const [cronRetry, setCronRetry] = useState(0);
  const [skillsError, setSkillsError] = useState("");
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillsRetry, setSkillsRetry] = useState(0);

  // UI state
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Load skills
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setSkills([]); setSkillsLoading(true); setSkillsError("");
    void listSelectableScheduledSkills().then((items) => {
      if (!cancelled) setSkills(items);
    }).catch(() => {
      if (!cancelled) setSkillsError("加载能力列表失败，可能是权限已变化或网络异常，请重试。");
    }).finally(() => { if (!cancelled) setSkillsLoading(false); });
    return () => { cancelled = true; };
  }, [open, skillsRetry]);

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      if (task) {
        setTaskName(task.task_name);
        setSkillId(task.skill_id);
        setSkillVersionId(task.skill_version_id ?? null);
        setInputText(task.input_text || "");
        setTriggerType(task.trigger_type);
        setRunAt(oneShotInputValue(task.run_at));
        setCronExpression(task.cron_expression || "0 8 * * *");
        const secs = task.interval_seconds || 3600;
        setIntervalSeconds(secs);
        if (secs >= 3600 && secs % 3600 === 0) {
          setIntervalUnit("hours");
          setIntervalValue(secs / 3600);
        } else {
          setIntervalUnit("minutes");
          setIntervalValue(Math.round(secs / 60));
        }
        setMaxRetries(task.max_retries);
        setRetryDelay(task.retry_delay_seconds);
        setTimeoutSeconds(task.timeout_seconds);
        setNetworkEnabled(task.network_enabled);
        setNotifyOn(task.notify_on as "always" | "failure" | "never");
        setCronPreset("自定义");
      } else {
        setTaskName("");
        setSkillId(presetSkillId ?? "");
        setSkillVersionId(presetSkillId ? presetSkillVersionId ?? null : null);
        setInputText("");
        setTriggerType("cron");
        setRunAt('');
        setCronPreset("每天");
        setCronTime("08:00");
        setCronExpression("0 8 * * *");
        setIntervalSeconds(3600);
        setIntervalUnit("hours");
        setIntervalValue(1);
        setMaxRetries(0);
        setRetryDelay(60);
        setTimeoutSeconds(600);
        setNetworkEnabled(false);
        setNotifyOn("failure");
      }
      setError("");
      setCronPreviewRuns([]);
    }
  }, [open, presetSkillId, presetSkillVersionId, task]);

  // Auto-build cron from preset + time
  useEffect(() => {
    if (triggerType !== "cron" || cronPreset === "自定义") return;
    const preset = CRON_PRESETS.find((p) => p.label === cronPreset);
    if (!preset) return;
    const [hh, mm] = cronTime.split(":");
    const expr = preset.template.replace("{HH}", hh || "8").replace("{MM}", mm || "0");
    setCronExpression(expr);
  }, [cronPreset, cronTime, triggerType]);

  // Auto-calc interval seconds
  useEffect(() => {
    const secs = intervalUnit === "hours" ? intervalValue * 3600 : intervalValue * 60;
    setIntervalSeconds(secs);
  }, [intervalValue, intervalUnit]);

  // Preview cron (debounced)
  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setCronPreviewRuns([]); setCronError("");
    if (triggerType !== "cron") return;
    if (!cronExpression.trim()) {
      setCronError("重复规则不能为空，请填写后重试。");
      return;
    }
    const t = setTimeout(() => {
      void previewCron(cronExpression).then((r) => {
        if (!cancelled) setCronPreviewRuns(r.next_runs);
      }).catch((cause) => {
        if (!cancelled) setCronError(cause instanceof ApiRequestError && cause.status === 422
          ? "重复规则无效，请检查后重试。"
          : "加载执行时间预览失败，可能是权限已变化或网络异常，请重试。");
      });
    }, 500);
    return () => { cancelled = true; clearTimeout(t); };
  }, [open, cronExpression, triggerType, cronRetry]);

  const handleSubmit = async () => {
    setError("");
    if (!taskName.trim()) { setError("请输入任务名称"); return; }
    if (!skillId) { setError("请选择能力"); return; }
    const instant = triggerType === 'run_at' ? oneShotInstant(runAt) : undefined;
    if (triggerType === 'run_at' && !instant) { setError('请选择晚于当前时间的执行日期和时间'); return; }

    setLoading(true);
    try {
      const payload = {
        task_name: taskName.trim(),
        skill_id: skillId,
        // Only kept while the user stays on the pre-selected capability. Picking
        // a different skill drops the pin, and the host drops it too.
        skill_version_id: skillVersionId ?? undefined,
        input_text: inputText,
        trigger_type: triggerType,
        run_at: instant,
        cron_expression: triggerType === "cron" ? cronExpression : undefined,
        interval_seconds: triggerType === "interval" ? intervalSeconds : undefined,
        network_enabled: networkEnabled,
        timeout_seconds: timeoutSeconds,
        max_retries: maxRetries,
        retry_delay_seconds: retryDelay,
        notify_on: notifyOn,
      };

      if (isEdit) {
        await updateScheduledTask(task!.task_id, payload);
      } else {
        await createScheduledTask(payload);
      }
      onSuccess();
    } catch (exc: any) {
      setError(exc?.detail || exc?.message || "操作失败");
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-lg max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{isEdit ? "编辑定时任务" : "新建定时任务"}</DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          {/* Task Name */}
          <div>
            <Label>任务名称 *</Label>
            <Input value={taskName} onChange={(e) => setTaskName(e.target.value)} placeholder="如：每日药品价格采集" maxLength={100} />
          </div>

          {/* Skill */}
          <div>
            <Label>选择能力 *</Label>
            <Select
              value={skillId}
              onValueChange={(value) => {
                setSkillId(value);
                setSkillVersionId(value === presetSkillId ? presetSkillVersionId ?? null : null);
              }}
            >
              <SelectTrigger><SelectValue placeholder="选择一个能力" /></SelectTrigger>
              <SelectContent>
                {skills.map((s) => (
                  <SelectItem key={s.skill_id} value={s.skill_id}>{s.skill_name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            {skillsLoading ? <p role="status" className="text-sm text-muted-foreground">正在加载能力列表…</p> : skillsError ? <div role="alert" className="text-sm text-danger-fg">{skillsError}<Button variant="outline" size="sm" onClick={() => setSkillsRetry((value) => value + 1)}>重试加载能力</Button></div> : !skills.length ? <p className="text-sm text-muted-foreground">暂无可选能力，请先发布可用于定时任务的能力，或联系管理员确认权限。</p> : null}
          </div>

          {/* Input Text */}
          <div>
            <Label>输入内容</Label>
            <Textarea value={inputText} onChange={(e) => setInputText(e.target.value)} placeholder="能力的输入参数..." rows={3} />
          </div>

          {/* Schedule Config */}
          <div className="border-t border-faint pt-4">
            <Label className="text-caption font-semibold">调度配置</Label>
            <RadioGroup value={triggerType} onValueChange={(v) => setTriggerType(v as ScheduledTask['trigger_type'])} className="flex gap-4 mt-2">
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="run_at" id="run_at" />
                <Label htmlFor="run_at" className="font-normal">只执行一次</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="cron" id="cron" />
                <Label htmlFor="cron" className="font-normal">按规则重复（高级）</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="interval" id="interval" />
                <Label htmlFor="interval" className="font-normal">固定间隔</Label>
              </div>
            </RadioGroup>

            {triggerType === 'run_at' && <div className="mt-3 space-y-2">
              <Label htmlFor="task-run-at">执行日期和时间（北京时间）</Label>
              <Input id="task-run-at" type="datetime-local" value={runAt} onChange={e => setRunAt(e.target.value)} />
              <p className="text-xs text-muted-foreground">执行结束后自动完成，不会循环。错过指定时间不补跑，会显示“已错过，未执行”。手动执行会使用这唯一一次。</p>
            </div>}

            {triggerType === "cron" && (
              <div className="mt-3 space-y-2">
                <p className="text-xs text-muted-foreground">例如：每天早上 8 点执行，或仅在工作日的指定时间执行。</p>
                <div className="flex gap-2">
                  <Select value={cronPreset} onValueChange={setCronPreset}>
                    <SelectTrigger className="w-[100px] h-9"><SelectValue /></SelectTrigger>
                    <SelectContent>
                      {CRON_PRESETS.map((p) => (
                        <SelectItem key={p.label} value={p.label}>{p.label}</SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  {cronPreset !== "自定义" && (
                    <Input type="time" value={cronTime} onChange={(e) => setCronTime(e.target.value)} className="w-[120px] h-9" />
                  )}
                </div>
                {cronPreset === "自定义" && (
                  <div className="space-y-1"><Input aria-label="自定义重复规则" value={cronExpression} onChange={(e) => setCronExpression(e.target.value)} placeholder="0 8 * * *" className="h-9" />
                    <p className="text-xs text-muted-foreground">按“分 时 日 月 星期”填写，例如 0 8 * * 1-5 表示每周一至周五早上 8 点执行。</p></div>
                )}
                {cronError ? <div role="alert" className="text-sm text-danger-fg">{cronError}<Button size="sm" variant="outline" onClick={() => setCronRetry((value) => value + 1)}>重试执行时间预览</Button></div> : null}
                {cronPreviewRuns.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    接下来：{cronPreviewRuns.map((r) => new Date(r).toLocaleString("zh-CN")).join("、")}
                  </p>
                )}
              </div>
            )}

            {triggerType === "interval" && (
              <div className="mt-3 flex items-center gap-2">
                <span className="text-sm">每</span>
                <Input type="number" min={1} value={intervalValue} onChange={(e) => setIntervalValue(Number(e.target.value) || 1)} className="w-[80px] h-9" />
                <Select value={intervalUnit} onValueChange={(v) => setIntervalUnit(v as "minutes" | "hours")}>
                  <SelectTrigger className="w-[80px] h-9"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    <SelectItem value="minutes">分钟</SelectItem>
                    <SelectItem value="hours">小时</SelectItem>
                  </SelectContent>
                </Select>
                <span className="text-sm">执行一次</span>
              </div>
            )}
          </div>

          {/* Execution Policy */}
          <div className="border-t border-faint pt-4 space-y-3">
            <Label className="text-caption font-semibold">执行策略</Label>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <Label className="text-xs">失败重试</Label>
                <Input type="number" min={0} max={5} value={maxRetries} onChange={(e) => setMaxRetries(Number(e.target.value))} className="h-9" />
              </div>
              <div>
                <Label className="text-xs">重试间隔（秒）</Label>
                <Input type="number" min={10} max={600} value={retryDelay} onChange={(e) => setRetryDelay(Number(e.target.value))} className="h-9" />
              </div>
            </div>
            <div>
              <Label className="text-xs">执行超时（秒）</Label>
              <Input type="number" min={1} max={3600} value={timeoutSeconds} onChange={(e) => setTimeoutSeconds(Number(e.target.value))} className="h-9 w-[120px]" />
            </div>
            {isAdmin && (
              <div className="flex items-center gap-2">
                <Switch checked={networkEnabled} onCheckedChange={setNetworkEnabled} />
                <Label className="text-sm font-normal">允许联网</Label>
              </div>
            )}
          </div>

          {/* Notification */}
          <div className="border-t border-faint pt-4">
            <Label className="text-caption font-semibold">通知</Label>
            <RadioGroup value={notifyOn} onValueChange={(v) => setNotifyOn(v as "always" | "failure" | "never")} className="flex gap-4 mt-2">
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="failure" id="nf" />
                <Label htmlFor="nf" className="font-normal">仅失败</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="always" id="na" />
                <Label htmlFor="na" className="font-normal">每次</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="never" id="nn" />
                <Label htmlFor="nn" className="font-normal">不通知</Label>
              </div>
            </RadioGroup>
          </div>

          {error && <p className="text-sm text-danger-fg">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>取消</Button>
          <Button onClick={handleSubmit} disabled={loading || skillsLoading || Boolean(skillsError) || !skills.length}>
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {isEdit ? "保存" : "创建定时任务"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
