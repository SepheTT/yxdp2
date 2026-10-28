"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, CheckCircle2, ChevronDown, CircleDot, Loader2, Square, XCircle } from "lucide-react";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { cn } from "@/lib/utils";

export type ExecutionStatus = "running" | "success" | "failed" | "cancelled" | "degraded" | "recorded" | "skipped";
export type ExecutionStep = {
  id: string | number;
  title: string;
  summary?: string;
  status: ExecutionStatus;
  durationMs?: number;
};

// 导出给 AgentActivityCard 组装「已完成 · 13.40 秒 · 未独立模型核查」这一行用（避免两处各写一份状态词）。
export const labels: Record<ExecutionStatus, string> = {
  running: "进行中", success: "已完成", failed: "未完成", cancelled: "已停止",
  degraded: "已降级完成", recorded: "已记录", skipped: "未执行",
};

export function executionDuration(ms?: number): string | undefined {
  if (ms === undefined || !Number.isFinite(ms) || ms < 0) return undefined;
  return ms < 60000 ? `${(ms / 1000).toFixed(2)} 秒` : `${Math.floor(ms / 60000)} 分 ${Math.floor(ms / 1000) % 60} 秒`;
}

function StepIcon({ status }: { status: ExecutionStatus }) {
  // 用户口径（2026-09-26）："思考的每个步骤前面那个对号的小图标，尺寸小一点" ——
  // 17.5px(size-5) → 14px(size-4)。外层的 size-6 占位不动，所以时间轴的竖线位置
  // （left-[11px]）和行间距都不受影响，只是图标本身变小。
  const cls = "size-4 shrink-0";
  if (status === "success") return <CheckCircle2 className={cn(cls, "text-success-fg")} aria-hidden="true" />;
  if (status === "failed") return <XCircle className={cn(cls, "text-danger-fg")} aria-hidden="true" />;
  if (status === "degraded") return <AlertTriangle className={cn(cls, "text-warning-fg")} aria-hidden="true" />;
  if (status === "cancelled") return <Square className={cn(cls, "text-muted-foreground")} aria-hidden="true" />;
  if (status === "running") return <Loader2 className={cn(cls, "motion-safe:animate-spin text-primary")} aria-hidden="true" />;
  return <CircleDot className={cn(cls, "text-muted-foreground")} aria-hidden="true" />;
}

/** Shared display only: never infer success from a later event or invent duration. */
export function ExecutionTimeline({ steps, rowTestId }: { steps: ExecutionStep[]; rowTestId?: string }) {
  return (
    <ol aria-label="执行步骤" className="relative space-y-0" data-testid="execution-timeline">
      {steps.map((step, index) => (
        <li key={step.id} className="relative flex min-w-0 gap-3 pb-4 last:pb-0 sm:gap-4" data-testid={rowTestId} data-step-status={step.status}>
          {index < steps.length - 1 ? <span aria-hidden="true" className="absolute bottom-0 left-[11px] top-6 border-l border-faint" /> : null}
          <span className="relative z-10 flex size-6 shrink-0 items-center justify-center"><StepIcon status={step.status} /></span>
          <div className="min-w-0 flex-1">
            {/* 步骤的右侧状态原来是 justify-between 顶到最右，写的是"已完成 · 0.12 秒"。
                用户口径："这个改成耗时，然后也别居右了，居左吧" ——
                所以时长紧跟标题（左对齐、不撑开），文案改成「耗时 X」；
                只有**非成功**状态才额外带上状态词（失败/降级/进行中这些不能丢）。 */}
            <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
              {/* 用户口径："思考的字号也减小" —— 标题 14→13、时长 13→12.5、说明 14→13 */}
              <p className="min-w-0 break-words text-[13px] font-normal leading-5 text-[#5b6b85]">{step.title}</p>
              <span className="shrink-0 text-[12.5px] leading-5 text-[#9aa8bf]">
                {step.status === "success" ? "" : labels[step.status]}
                {executionDuration(step.durationMs)
                  ? `${step.status === "success" ? "" : " · "}耗时 ${executionDuration(step.durationMs)}`
                  : ""}
              </span>
            </div>
            {step.summary ? <p className="mt-0.5 whitespace-pre-wrap break-words text-[13px] leading-5 text-[#8a99b0]">{step.summary}</p> : null}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** A single disclosure for the entire process; step details are always inline. */
export function ExecutionProcessCard({
  modeLabel, status, statusLabel, statusSuffix, summary, durationMs, count, children, actions, className, testId, toolCallId,
}: {
  modeLabel: string;
  status: ExecutionStatus;
  statusLabel?: string;
  /** 紧跟状态词之后的一段补充（例如资料问答的「未独立模型核查」）。
      单独一个节点，保证状态词本身仍是可精确匹配的文本（"已完成"/"未完成"）。 */
  statusSuffix?: string;
  summary?: ReactNode;
  durationMs?: number;
  count: number;
  children: ReactNode;
  actions?: ReactNode;
  className?: string;
  testId?: string;
  toolCallId?: string;
}) {
  // 用户口径（2026-09-26）："思考过程输出正文了，那个思考过程就可以收起来了" ——
  // **思考一进入终态（正文已经出来 / 本轮结束）就自动收起**（不需要用户手点），进行中保持展开。
  // 说明：手动收起/展开一直都在（右上角那个「收起过程/查看过程」），这里加的是"自动"这一半。
  // 资料问答的进度卡在"正文到达"那一刻会被重新挂载，所以初值直接按状态给
  // （终态 = 收起），否则重新挂载的第一帧会闪一下展开。
  const terminal = status === "success" || status === "failed" || status === "cancelled" || status === "degraded";
  const [open, setOpen] = useState(!terminal);
  // 本轮从"进行中"翻到终态时也自动收起一次；用户之后手动点开的，本次挂载内不再干预。
  const autoCollapsedRef = useRef(terminal);
  useEffect(() => {
    if (!terminal || autoCollapsedRef.current) return;
    autoCollapsedRef.current = true;
    setOpen(false);
  }, [terminal]);
  // UI v2（按用户口径仿氢离子的"完成思考"**样式**，不改我们的内容与结构）：
  //   氢离子那边是**没有卡片**的 —— 一行灰色小字 + 几行带绿勾的纯文本。
  //   所以我们把 18px 圆角卡 + 浅底 + 描边全部去掉，标题降成普通灰色小字，
  //   模式徽标从蓝底小胶囊改成裸文字，状态/耗时保持次级灰。
  //   行内的步骤文案、耗时、折叠开关、默认展开态都照旧（那是内容，不是样式）。
  return (
    <Collapsible open={open} onOpenChange={setOpen} className={cn("my-3 min-w-0 bg-transparent px-0 py-0", className)} data-testid={testId} data-tool-call-id={toolCallId} data-execution-process="true">
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            {/* 用户口径（2026-09-26）："咱之前优化好的这个思考的头是什么开始嘞？执行过程开头吗？我感觉怪怪的"
                → 先改成「思考过程」；再说"思考完成的时候，你要变成思考已完成" → 所以按状态给词：
                进行中 = 思考过程，终态 = 思考 + 状态词（已完成/未完成/已停止…）。两条路共用这一处。 */}
            <h3 className="text-[13px] font-normal text-[#6b7a90]">
              {status === "success" || status === "failed" || status === "cancelled" || status === "degraded"
                ? `思考${labels[status]}`
                : "思考过程"}
            </h3>
            <span className="text-[12.5px] text-[#8a99b0]">{modeLabel}</span>
            {/* 用户口径："这个顺序要调一下，时间要放在后面：思考过程 资料问答 未独立模型核查 已完成 · 9.84 秒"
                → 补充说明（如「未独立模型核查」）排在状态词**之前**，状态与耗时留在最后。 */}
            {statusSuffix ? <span className="text-[12.5px] text-[#8a99b0]">{statusSuffix}</span> : null}
            {/* 状态词与耗时合成**一个** flex 单元：视觉上是「已完成 · 10.36 秒」，
                但状态词本身仍是独立文本节点（有测试按精确文本匹配「已完成」/「未完成」）。 */}
            <span className="flex items-baseline text-[12.5px]">
              <span className={cn(status === "failed" || status === "degraded" ? "text-warning-fg" : "text-[#8a99b0]")}>
                {statusLabel || labels[status]}
              </span>
              {executionDuration(durationMs) ? <span className="text-[#8a99b0]">&nbsp;· {executionDuration(durationMs)}</span> : null}
            </span>
          </div>
          {/* summary（"已完成 · 1 个实际动作"）挪进 CollapsibleContent —— 用户口径：
              点「收起过程」时它要跟着一起隐藏，不能留在外面。 */}
        </div>
        <CollapsibleTrigger className="flex shrink-0 items-center gap-1 rounded-md py-0.5 text-[12.5px] text-[#8a99b0] transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring">
          <span>{open ? "收起过程" : "查看过程"}{count > 0 ? `（${count}）` : ""}</span>
          <ChevronDown aria-hidden="true" className={cn("size-3.5 transition-transform", open && "rotate-180")} />
        </CollapsibleTrigger>
      </div>
      <CollapsibleContent className="ch-collapse-content mt-3 space-y-3">
        {summary ? <div className="text-[13px] leading-5 text-[#8a99b0]">{summary}</div> : null}
        {children}
      </CollapsibleContent>
      {actions ? <div className="mt-2.5">{actions}</div> : null}
    </Collapsible>
  );
}
