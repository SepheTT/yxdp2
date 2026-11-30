"use client";

import { useEffect, useState } from "react";
import { useAuth } from "@/lib/auth-context";
import {
  ApiRequestError,
  createScheduledTask,
  updateScheduledTask,
  previewCron,
  type ScheduledTask,
  type SelectableScheduledSkill,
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
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { useSelectableScheduledSkills, type SelectableScheduledSkills } from "./selectable";
import { scheduleConfigError } from "./presentation";
import { Switch } from "@/components/ui/switch";
import { Loader2 } from "lucide-react";
import { oneShotInputValue, oneShotInstant, shanghaiMinute } from './one-shot';

const CRON_PRESETS: { label: string; template: string }[] = [
  { label: "每天", template: "{MM} {HH} * * *" },
  { label: "每周一", template: "{MM} {HH} * * mon" },
  { label: "工作日", template: "{MM} {HH} * * mon-fri" },
  { label: "每月1日", template: "{MM} {HH} 1 * *" },
  { label: "自定义", template: "" },
];

interface TaskDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  task: ScheduledTask | null;
  onSuccess: () => void;
  catalog: SelectableScheduledSkills;
  handoff?: SelectableScheduledSkill | null;
  /** 新建时预填的任务名与输入（院内药师工作台带入筛选范围）；不传时行为不变。 */
  presetTaskName?: string;
  presetInputText?: string;
}

export function TaskDialog({
  open,
  onOpenChange,
  task,
  onSuccess,
  catalog,
  handoff = null,
  presetTaskName = "",
  presetInputText = "",
}: TaskDialogProps) {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const isEdit = !!task;

  // Form state
  const [taskName, setTaskName] = useState("");
  const [skillId, setSkillId] = useState("");
  const [inputText, setInputText] = useState("");
  const [triggerType, setTriggerType] = useState<ScheduledTask['trigger_type']>("cron");
  const [runAt, setRunAt] = useState('');
  const [cronPreset, setCronPreset] = useState("每天");
  const [cronTime, setCronTime] = useState("08:00");
  const [cronExpression, setCronExpression] = useState("0 8 * * *");
  const [intervalSeconds, setIntervalSeconds] = useState(3600);
  const [intervalUnit, setIntervalUnit] = useState<"seconds" | "minutes" | "hours">("hours");
  const [intervalValue, setIntervalValue] = useState(1);
  const [maxRetries, setMaxRetries] = useState(0);
  const [retryDelay, setRetryDelay] = useState(60);
  const [timeoutSeconds, setTimeoutSeconds] = useState(600);
  const [networkEnabled, setNetworkEnabled] = useState(false);
  const [notifyOn, setNotifyOn] = useState<"always" | "failure" | "never">("failure");

  const pin = task?.skill_version_id;
  const exact = useSelectableScheduledSkills(user?.user_id, open && Boolean(pin), task?.skill_id, pin ?? undefined);
  const exactOption = pin ? exact.items[0] : handoff;
  const exactSkillId = pin ? task?.skill_id : handoff?.skill_id;
  const skills = exactSkillId
    ? [...(exactOption ? [exactOption] : []), ...catalog.items.filter((item) => item.skill_id !== exactSkillId)]
    : catalog.items;
  const selected = skills.find((item) => item.skill_id === skillId);
  const [advancedOpen, setAdvancedOpen] = useState(false);

  const [cronPreviewRuns, setCronPreviewRuns] = useState<string[]>([]);
  const [cronError, setCronError] = useState("");
  const [cronRetry, setCronRetry] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      if (task) {
        setTaskName(task.task_name);
        setSkillId(task.skill_id);
        setInputText(task.input_text || "");
        setTriggerType(task.trigger_type);
        setRunAt(oneShotInputValue(task.run_at));
        setCronExpression(task.cron_expression || "0 8 * * *");
        const secs = task.interval_seconds || 3600;
        setIntervalSeconds(secs);
        if (secs >= 3600 && secs % 3600 === 0) {
          setIntervalUnit("hours");
          setIntervalValue(secs / 3600);
        } else if (secs % 60 === 0) {
          setIntervalUnit("minutes");
          setIntervalValue(secs / 60);
        } else {
          setIntervalUnit("seconds");
          setIntervalValue(secs);
        }
        setMaxRetries(task.max_retries ?? 0);
        setRetryDelay(task.retry_delay_seconds ?? 60);
        setTimeoutSeconds(task.timeout_seconds ?? 600);
        setNetworkEnabled(task.network_enabled ?? false);
        setNotifyOn(task.notify_on ?? "failure");
        setCronPreset("自定义");
      } else {
        setTaskName(presetTaskName);
        setSkillId(handoff?.skill_id ?? "");
        setInputText(presetInputText);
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
      setAdvancedOpen(false);
      setCronPreviewRuns([]);
    }
  }, [open, handoff, task, presetTaskName, presetInputText]);

  // Auto-build cron from preset + time
  useEffect(() => {
    if (triggerType !== "cron" || cronPreset === "自定义") return;
    const preset = CRON_PRESETS.find((p) => p.label === cronPreset);
    if (!preset) return;
    const [hh, mm] = cronTime.split(":");
    const expr = preset.template.replace("{HH}", hh || "8").replace("{MM}", mm || "0");
    setCronExpression(expr);
  }, [cronPreset, cronTime, triggerType]);

  function changeInterval(value: number, unit: typeof intervalUnit) {
    setIntervalValue(value);
    setIntervalUnit(unit);
    setIntervalSeconds(value * (unit === "hours" ? 3600 : unit === "minutes" ? 60 : 1));
  }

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
    if (!selected) { setError("请选择可用于定时任务的能力"); return; }
    if (selected.requires_input_text && !inputText.trim()) {
      setError("请填写每次执行的内容。");
      return;
    }
    if (selected.supports_sandbox_settings && (!Number.isInteger(timeoutSeconds) || timeoutSeconds < 1 || timeoutSeconds > 3600)) {
      setAdvancedOpen(true);
      setError("一次代码运行最长时间须为 1 到 3600 秒。");
      return;
    }
    if (!Number.isInteger(maxRetries) || !Number.isInteger(retryDelay) || maxRetries < 0 || maxRetries > 5 || retryDelay < 10 || retryDelay > 600) {
      setAdvancedOpen(true);
      setError("再试次数须为 0 到 5 次，等待时间须为 10 到 600 秒。");
      return;
    }
    const instant = triggerType === 'run_at' ? oneShotInstant(runAt) : undefined;
    if (triggerType === 'run_at' && !instant) { setError('请选择晚于当前时间的执行日期和时间'); return; }

    setLoading(true);
    try {
      const payload = {
        task_name: taskName.trim(),
        skill_id: skillId,
        skill_version_id: handoff?.skill_id === skillId ? handoff.skill_version_id : undefined,
        input_text: inputText,
        trigger_type: triggerType,
        run_at: instant,
        cron_expression: triggerType === "cron" ? cronExpression : undefined,
        interval_seconds: triggerType === "interval" ? intervalSeconds : undefined,
        network_enabled: isAdmin && selected.supports_sandbox_settings ? networkEnabled : undefined,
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
    } catch (exc: unknown) {
      const detail = exc instanceof ApiRequestError && typeof exc.detail === "string" ? exc.detail : "";
      if (detail.startsWith("skill_not_runnable:")) {
        setError(scheduleConfigError(detail.slice("skill_not_runnable:".length).trim()).alert);
      } else {
        setError(detail || "暂时无法保存定时任务，请稍后再试。");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="max-w-lg max-h-[80vh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{isEdit ? "编辑定时任务" : "新建定时任务"}</DialogTitle>
        </DialogHeader>

        <div className="space-y-4 py-2">
          {/* Task Name */}
          <div>
            <Label htmlFor="schedule-name">任务名称 *</Label>
            <Input id="schedule-name" value={taskName} onChange={(e) => setTaskName(e.target.value)} placeholder="例如：药事制度重点提示" maxLength={100} />
          </div>

          {/* Skill */}
          <div>
            <Label id="schedule-skill-label">选择能力 *</Label>
            <Select value={selected?.skill_id ?? ""} onValueChange={setSkillId}>
              <SelectTrigger aria-labelledby="schedule-skill-label"><SelectValue placeholder="选择一个能力" /></SelectTrigger>
              <SelectContent>
                {skills.map((skill) => (
                  <SelectItem key={skill.skill_id} value={skill.skill_id}>{skill.skill_name}</SelectItem>
                ))}
              </SelectContent>
            </Select>
            {catalog.status === "loading" && <p role="status">正在加载可选能力…</p>}
            {catalog.status === "error" && <div role="alert">加载能力列表失败。<Button variant="outline" size="sm" onClick={catalog.retry}>重试加载能力</Button></div>}
            {pin && exact.status === "loading" && <p role="status">正在确认当前能力版本…</p>}
            {pin && exact.status === "error" && <div role="alert">暂时无法确认已选版本。<Button variant="outline" size="sm" onClick={exact.retry}>重试确认版本</Button></div>}
            {pin && exact.status === "ready" && !exactOption && <p role="alert">原版本已无法定时运行，请另选一个能力。</p>}
            {catalog.status === "ready" && !skills.length && !pin && (
              <p className="text-sm text-muted-foreground">暂无可选能力，请联系平台管理员开通。</p>
            )}
            <p className="text-sm text-muted-foreground">可以选择只需填写文字即可运行的能力。</p>
          </div>

          <div>
            <Label htmlFor="schedule-input">每次执行的内容{selected?.requires_input_text ? " *" : ""}</Label>
            <Textarea id="schedule-input" aria-describedby="schedule-input-help" aria-required={selected?.requires_input_text}
              value={inputText} onChange={(e) => setInputText(e.target.value)}
              placeholder="例如：从已绑定的院内药事制度中整理交接班注意事项。" rows={3} />
            <p id="schedule-input-help" className="text-sm text-muted-foreground">写下每次都要做的事和希望得到的结果。任务每次都会收到同一段文字。</p>
          </div>

          {/* Schedule Config */}
          <div className="border-t border-faint pt-4">
            <Label className="text-caption font-semibold">什么时候执行</Label>
            <RadioGroup value={triggerType} onValueChange={(v) => setTriggerType(v as ScheduledTask['trigger_type'])} className="flex gap-4 mt-2">
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="run_at" id="run_at" />
                <Label htmlFor="run_at" className="font-normal">只执行一次</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="cron" id="cron" />
                <Label htmlFor="cron" className="font-normal">按日历重复</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="interval" id="interval" />
                <Label htmlFor="interval" className="font-normal">每隔一段时间</Label>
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
                    <p className="text-xs text-muted-foreground">按“分 时 日 月 星期”填写，例如 0 8 * * mon-fri 表示每周一至周五早上 8 点执行。</p></div>
                )}
                {cronError ? <div role="alert" className="text-sm text-danger-fg">{cronError}<Button size="sm" variant="outline" onClick={() => setCronRetry((value) => value + 1)}>重试执行时间预览</Button></div> : null}
                {cronPreviewRuns.length > 0 && (
                  <p className="text-xs text-muted-foreground">
                    接下来：{cronPreviewRuns.map(shanghaiMinute).join("、")}
                  </p>
                )}
              </div>
            )}

            {triggerType === "interval" && (
              <div className="mt-3 flex items-center gap-2">
                <span className="text-sm">每</span>
                <Input type="number" min={1} value={intervalValue} onChange={(e) => changeInterval(Number(e.target.value) || 1, intervalUnit)} className="w-[80px] h-9" />
                <Select value={intervalUnit} onValueChange={(v) => changeInterval(intervalValue, v as typeof intervalUnit)}>
                  <SelectTrigger className="w-[80px] h-9"><SelectValue /></SelectTrigger>
                  <SelectContent>
                    {task?.interval_seconds && task.interval_seconds % 60 !== 0 ? <SelectItem value="seconds">秒</SelectItem> : null}
                    <SelectItem value="minutes">分钟</SelectItem>
                    <SelectItem value="hours">小时</SelectItem>
                  </SelectContent>
                </Select>
                <span className="text-sm">执行一次</span>
              </div>
            )}
          </div>

          <Collapsible open={advancedOpen} onOpenChange={setAdvancedOpen} className="rounded-md border border-faint">
            <CollapsibleTrigger asChild>
              <Button variant="ghost" className="w-full justify-start">高级设置</Button>
            </CollapsibleTrigger>
            <CollapsibleContent className="space-y-3 px-3 pb-3">
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <Label htmlFor="schedule-retries">失败后再试几次</Label>
                  <Input id="schedule-retries" type="number" min={0} max={5} value={maxRetries} onChange={(e) => setMaxRetries(Number(e.target.value))} />
                  <p className="text-xs text-muted-foreground">填 0 时，失败后就结束这次执行。</p>
                </div>
                <div>
                  <Label htmlFor="schedule-retry-delay">再试前等多久（秒）</Label>
                  <Input id="schedule-retry-delay" type="number" min={10} max={600} value={retryDelay} onChange={(e) => setRetryDelay(Number(e.target.value))} />
                  <p className="text-xs text-muted-foreground">设置了再试次数时才生效。</p>
                </div>
              </div>
              {selected?.supports_sandbox_settings && (
                <div>
                  <Label htmlFor="schedule-timeout">一次代码运行最长时间（秒）</Label>
                  <Input id="schedule-timeout" type="number" min={1} max={3600} value={timeoutSeconds} onChange={(e) => setTimeoutSeconds(Number(e.target.value))} className="w-[120px]" />
                  <p className="text-xs text-muted-foreground">默认 10 分钟，适用于能力执行中的代码运行。</p>
                  {isAdmin && <div className="mt-3">
                    <div className="flex items-center gap-2">
                      <Switch id="schedule-network" checked={networkEnabled} onCheckedChange={setNetworkEnabled} />
                      <Label htmlFor="schedule-network">为本任务额外开启联网</Label>
                    </div>
                    <p className="text-xs text-muted-foreground">实际访问仍受能力和系统权限限制。</p>
                  </div>}
                </div>
              )}
            </CollapsibleContent>
          </Collapsible>

          {/* Notification */}
          <div className="border-t border-faint pt-4">
            <Label className="text-caption font-semibold">通知</Label>
            <p className="mt-1 text-xs text-muted-foreground">消息发到你的「定时任务通知」对话。对话功能关闭时，可在定时任务中查看执行记录。</p>
            <RadioGroup value={notifyOn} onValueChange={(v) => setNotifyOn(v as "always" | "failure" | "never")} className="flex gap-4 mt-2">
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="failure" id="nf" />
                <Label htmlFor="nf" className="font-normal">仅失败时</Label>
              </div>
              <div className="flex items-center gap-1.5">
                <RadioGroupItem value="always" id="na" />
                <Label htmlFor="na" className="font-normal">每次执行后</Label>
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
          <Button onClick={handleSubmit} disabled={loading || !selected}>
            {loading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            {isEdit ? "保存" : "创建任务"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
