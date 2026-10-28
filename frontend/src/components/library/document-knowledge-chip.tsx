/**
 * 「文档知识 / 处理状态」两列共用的标签胶囊（单一来源，2026-10-12 抽出）。
 *
 * 为什么抽出来：切片预览面板也要显示同一枚「文档知识」标签（用户口径 2026-10-12：
 * "文档知识的标签可不可以放到点开后的切片预览的对比原文的左边"），
 * 而配色/形状是逐点从参考稿采样出来的、必须和列表一模一样，不能各写一份。
 *
 * 采样与口径（原样搬自 FileTable，改这里列表与面板一起变）：
 *   成功/已索引  #D8F5EE 底 + #0EAC88 字；降级/可用（有降级） #FCEDD5 底 + #D67C2E 字；
 *   进行中      #E6EFFE 底 + #3184FE 字；不可用 #FDE7E7 底 + #D93A44 字（与 PDF 图标同一红）。
 *   形状是**圆角矩形 6px**，不是胶囊；文字与正文同档 12px（稿子里标签文字并不比正文小）。
 *   只覆盖这两处：全局 `Badge` 组件不动，别的页面没要求跟着变（要推广再说）。
 * 几何（用户口径 2026-09-29："标签圆角和 UI 不一致，标签字号和 UI 不一致"）：
 *   按参考稿改成**胶囊**、高 20px、字号 11px、左右内距 8px；
 *   2026-09-30："处理状态 文档知识 的标签字号减小" → 字号 11px → 10px；
 *   随后"收到 18px" → 胶囊高度 20px → 18px（左右内距 8px、圆角不动）。
 */
import { ChevronsUpDown } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type { LibraryDocumentKnowledgeCell } from "@/lib/library-document-knowledge-column";

export const MOCK_BADGE_TONE: Record<string, { bg: string; fg: string }> = {
  success: { bg: "#D8F5EE", fg: "#0EAC88" },
  warning: { bg: "#FCEDD5", fg: "#D67C2E" },
  danger: { bg: "#FDE7E7", fg: "#D93A44" },
  info: { bg: "#E6EFFE", fg: "#3184FE" },
  none: { bg: "#F1F3F5", fg: "#5B6473" },
};

export const MOCK_BADGE_CLASS =
  "h-[18px] shrink-0 whitespace-nowrap rounded-full border-0 px-[8px] text-[10px] font-normal leading-none";

export function mockBadgeTone(variant: string | undefined) {
  return MOCK_BADGE_TONE[variant ?? "none"] ?? MOCK_BADGE_TONE.none;
}

export const PRIMARY_TONE_VARIANT = {
  none: "secondary",
  building: "info",
  failed: "warning",
  available: "success",
  // 2026-10-28 合并补：上游在 lib/library-document-knowledge-column.ts 里加了 limited
  // （"可以问答（有限）"这一档），这里少一项就会在 tone 查表处报类型错。
  limited: "warning",
} as const;

/**
 * 文档知识状态的那一枚标签。`tone === "none"`（未建立/不进知识库）时列表里是浅灰文字、
 * 不做胶囊，这里保持同一表现，免得两处看着不是一个东西。
 *
 * `count` 只有切片预览面板在用：用户口径（2026-10-12）"可问答，需核对，后面能不能跟着数字啊？
 * 就是有几个切片需要核对的" —— 传进来就跟着标签显示（>0 才显示），列表那列不传、保持原样。
 *
 * `step` + `onCountClick`：同一个口径的下一句"我们可以点击，然后就跳到对应的切片位置……
 * 点一下就跳到第一个切片，再点第二下又跳到第二个，一直到第八个为止" ——
 * 给了 `onCountClick` 时整枚标签变成按钮（可点），数字显示成"第几个/共几个"（没点过时只显示总数）。
 */
export function DocumentKnowledgePrimaryChip({
  cell,
  testId,
  className,
  count = null,
  step = null,
  onCountClick,
}: {
  cell: LibraryDocumentKnowledgeCell;
  testId?: string;
  className?: string;
  count?: number | null;
  /** 当前跳到第几个（1 起；null/0 = 还没点过）。 */
  step?: number | null;
  onCountClick?: () => void;
}) {
  const hasCount = typeof count === "number" && count > 0;
  const actionable = hasCount && typeof onCountClick === "function";
  const suffix = hasCount ? (step && step > 0 ? ` ${step}/${count}` : ` ${count}`) : "";
  const text = `${cell.primary.label}${suffix}`;
  const title = hasCount
    ? actionable
      ? `点一下跳到下一个待核对切片（共 ${count} 个，当前第 ${step && step > 0 ? step : 0} 个）`
      : `${count} 个切片待核对`
    : undefined;

  const toneNone = cell.primary.tone === "none";
  const baseClass = toneNone
    ? (className ?? "text-caption-light text-muted-foreground")
    : (className ? `${MOCK_BADGE_CLASS} ${className}` : MOCK_BADGE_CLASS);
  const toneStyle = toneNone
    ? undefined
    : {
        backgroundColor: mockBadgeTone(PRIMARY_TONE_VARIANT[cell.primary.tone]).bg,
        color: mockBadgeTone(PRIMARY_TONE_VARIANT[cell.primary.tone]).fg,
      };

  if (actionable) {
    return (
      <button
        type="button"
        onClick={onCountClick}
        title={title}
        data-testid={testId}
        data-review-step={step && step > 0 ? step : 0}
        /* 和 Badge 同一套外观（胶囊几何来自 MOCK_BADGE_CLASS），只是换成可点的 button；
           hover 只压一点透明度，不改配色 —— 这枚标签的配色是逐点采样定的。
           末尾那颗 ChevronsUpDown 是"可点、点一下往下一条"的提示：用户口径先要「提示它可以点击的图标」
           （2026-10-12，原本是 ChevronRight），随后指定「换成一个上箭头一个下箭头的那种类似排序图标」
           （2026-10-13，改为 lucide 的 ChevronsUpDown）。 */
        className={`group inline-flex w-fit cursor-pointer items-center justify-center gap-1 py-[2px] transition-opacity hover:opacity-80 ${baseClass}`}
        style={toneStyle}
      >
        {text}
        <ChevronsUpDown
          className="size-[13px] shrink-0"
          aria-hidden="true"
        />
      </button>
    );
  }

  if (toneNone) {
    return (
      <span className={baseClass} data-testid={testId} title={title}>
        {text}
      </span>
    );
  }
  const variant = PRIMARY_TONE_VARIANT[cell.primary.tone];
  return (
    <Badge
      variant={variant}
      className={baseClass}
      style={toneStyle}
      data-testid={testId}
      title={title}
    >
      {text}
    </Badge>
  );
}
