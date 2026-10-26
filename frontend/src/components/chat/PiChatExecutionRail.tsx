"use client";

import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  Loader2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import type { PiChatActivity, PiChatActivityStatus } from "@/lib/pi-chat-activity";
import { ExecutionProcessCard, ExecutionTimeline } from "./ExecutionTimeline";

type PendingExecutionProgress = {
  stage: string;
  message: string;
};

function statusLabel(status: PiChatActivityStatus): string {
  if (status === "success") return "已完成";
  if (status === "degraded") return "已降级完成";
  if (status === "failed") return "未完成";
  if (status === "cancelled") return "已停止";
  return "进行中";
}

function ExecutionContent({
  activity,
  pendingKind,
  pendingProgress,
  verificationSuffix,
  taskRoute = false,
}: {
  activity?: PiChatActivity;
  /** 下面四个仍留在接口里（调用方照旧传），但**引用文献块已经不在这里渲染了** ——
      用户口径："引用不应该是在最下面吗？" 现在它由 ChatView 渲染在答案正文之后，
      见 ChatView.tsx 里 <AnswerSourceWorkspace/> 的位置。 */
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef?: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer" | "task";
  pendingProgress?: PendingExecutionProgress | null;
  /** 核查说明（"已执行额外模型核查"等）。用户口径（2026-09-26）："增强核验 · 已执行额外模型核查，
      并没有合并到上面思考最开始的地方" —— 原来它是正文开头单独一行，现在并进这条首行。 */
  verificationSuffix?: string;
  /** 上游新增：本次请求带了专用能力或附件（走任务处理），首行标签据此显示"任务处理"。 */
  taskRoute?: boolean;
}) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (activity?.run_status !== "running") return undefined;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [activity?.run_status]);
  const elapsed = useMemo(() => {
    if (!activity?.started_at) return activity?.duration_ms;
    return activity.run_status === "running"
      ? Math.max(0, now - Date.parse(activity.started_at))
      : activity.duration_ms;
  }, [activity, now]);
  const isKbFastPending = !activity && pendingKind === "kb_fast_answer";

  // 用户口径（2026-09-25）："我发完问题之后，它会提示已提交，正在开始一个蓝加载特效，太丑了，
  // 第二个甚至都没什么必要。" —— 当时因此改成"还没有任何真实活动就整块不渲染"。
  //
  // 用户口径（2026-10-09）反过来要求："发了内容，左侧应该立即出来思考，不应有延迟，
  // 不论增强检索还是资料问答" —— 所以卡片从提交那一刻就渲染，不再等第一个 activity。
  // 两点保留：① 不恢复当年被否掉的蓝色加载条（pending 且没有检索进度时只给一行
  // 「正在思考…」）；② 资料问答若已经拿到检索进度，仍旧沿用它的文案与进度条。
  // 想回到"有真实活动才出现"：把下面这段卡片的渲染加上 `if (!activity) return null;`。

  return (
    <>
    <ExecutionProcessCard
      modeLabel={isKbFastPending ? "资料检索" : taskRoute || pendingKind === "task" || activity?.actions.some(action => action.kind === "skill_call") ? "任务处理" : "增强核验"}
      status={activity?.run_status || "running"}
      durationMs={elapsed}
      count={activity?.actions.length || 0}
      statusSuffix={verificationSuffix}
      // 用户口径（2026-09-26）："已完成 · 7 个实际动作这去掉" —— 有真实动作时不再显示那行汇总；
      // 但"还没有任何动作、正在等"的那句进度提示保留，它是唯一的在途反馈。
      // 2026-10-09 补：没有检索进度文案时也要有字（否则卡片刚出现时是空的）。
      summary={activity ? undefined : (pendingProgress?.message || "正在思考…")}
      testId="pi-execution-rail"
    >
      {activity ? (
        activity.actions.length > 0 ? (
          <ExecutionTimeline rowTestId="pi-activity-action" steps={activity.actions.map(action => ({
            id: action.action_id, title: action.title, summary: action.summary, status: action.status,
            durationMs: action.status === "running" && action.started_at
              ? Math.max(0, now - Date.parse(action.started_at)) : action.duration_ms,
          }))} />
        ) : (
          <div className="flex items-center gap-2 rounded-xl bg-surface-subtle/65 px-3 py-2.5 text-xs text-muted-foreground">
            {activity.run_status === "running" ? <Loader2 className="size-3.5 motion-safe:animate-spin" /> : <Check className="size-3.5" />}
            {activity.run_status === "running" ? "正在处理；尚未执行外部工具" : "本轮无需执行外部工具"}
          </div>
        )
      ) : isKbFastPending && pendingProgress ? (
        <div
          className="h-1.5 overflow-hidden rounded-full bg-surface-subtle"
          data-testid="pi-kb-fast-progress"
          data-stage={pendingProgress?.stage || "pending"}
          aria-hidden="true"
        >
          <div className="h-full w-full animate-pulse rounded-full bg-primary/30 motion-reduce:animate-none" />
        </div>
      ) : (
        /* 已提交、还没收到任何真实动作：立刻给一行在途反馈（用户口径 2026-10-09：
           "左侧应该立即出来思考，不应有延迟"）。刻意不再用当年被否掉的蓝色加载条。 */
        <div
          className="flex items-center gap-2 rounded-xl bg-surface-subtle/65 px-3 py-2.5 text-xs text-muted-foreground"
          data-testid="pi-execution-pending"
        >
          <Loader2 className="size-3.5 motion-safe:animate-spin" aria-hidden="true" />
          正在思考…
        </div>
      )}

      {activity?.run_status === "failed" ? (
        <div className="flex items-start gap-2 rounded-xl bg-danger-bg px-3 py-2 text-xs leading-5 text-danger-fg">
          <AlertTriangle className="mt-0.5 size-3.5 shrink-0" aria-hidden="true" />
          {activity.actions.find(action => action.action_id === "finalization" && action.status === "failed")?.summary || "本轮未能完成，已完成的动作记录仍保留。"}
        </div>
      ) : null}

      {/* UI v2：删掉「技术详情」折叠块（用户口径："在思考过程里面的技术详情去掉吧，没啥用"）。
          run_id / completion / model_calls / receipt 这几个字段是给排障看的，界面上没人用；
          后端仍然照常记录（去掉的只是这块 UI）。 */}

    </ExecutionProcessCard>
    </>
  );
}

export function PiChatExecutionRail(props: {
  activity?: PiChatActivity;
  grounding?: KnowledgeGrounding | null;
  selectedRef?: string | null;
  onSelectRef: (sourceRef: string) => void;
  onOpenOriginal?: (sourceRef: string) => void;
  pendingKind?: "kb_fast_answer" | "task";
  pendingProgress?: PendingExecutionProgress | null;
  /** 核查说明（"已执行额外模型核查"等）。ChatView 传进来、由 ExecutionContent 并进首行；
      出口类型漏了这个字段会让 `next build` 的类型检查报 TS2322（2026-09-28 修）。 */
  verificationSuffix?: string;
  /** 上游新增：本次请求带了专用能力或附件（走任务处理）。 */
  taskRoute?: boolean;
}) {
  return <ExecutionContent {...props} />;
}
