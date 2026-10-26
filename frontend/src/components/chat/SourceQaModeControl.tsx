"use client";
/**
 * 回答模式选择框。
 *
 * 位置：输入框动作行左组的第三位（引用 → 机器人 → 问答模式）。
 * 触发器**不带边框**（按需求），点开是应用自己的 Radix 弹窗——原生 <select> 的弹出层
 * 由浏览器/系统绘制、CSS 管不到，所以必须自己画。
 *
 * 弹窗内容：两个模式项，每项带一句说明（这些说明原先挂在输入框上方、后来按要求删掉，
 * 现在收进弹窗里，界面上依然不占常驻文字）。标题按要求去掉，卡片直接是两项。
 * 已选专用能力 / 带附件时后端会把模式强制成增强核验，这时触发器禁用，原因放在 title 里。
 */
import { Check, ChevronDown } from "lucide-react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

const ANSWER_MODES = [
  {
    value: "source_qa",
    label: "资料问答",
    description: "基于所选资料直接回答，适合查阅、概括和比较。不增加独立模型核查，关键结论可点击引用核对。",
  },
  {
    value: "enhanced",
    label: "增强核验",
    description: "回答后增加一次模型核查，通常耗时更长。模型核查不等于人工审核或临床认证。",
  },
] as const;

export function SourceQaModeControl({ mode, onChange, disabled = false, taskReason,
  libraryAvailable = false, includeLibrary = false, onLibraryChange }: {
  mode: "source_qa" | "enhanced";
  onChange: (mode: "source_qa" | "enhanced") => void;
  disabled?: boolean;
  taskReason?: string;
  /* 上游（origin/main）新增：药品说明书库开关。本地 UI 把它并进同一个弹窗（见下面的菜单项），
     避免上游那版"输入框上方再放一份控件"与本地输入框内的模式胶囊重复。 */
  libraryAvailable?: boolean;
  includeLibrary?: boolean;
  onLibraryChange?: (value: boolean) => void;
}) {
  const forced = Boolean(taskReason);
  const current = forced ? "enhanced" : mode;
  const currentItem = ANSWER_MODES.find((item) => item.value === current) ?? ANSWER_MODES[1];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-testid="source-qa-mode-control"
          aria-label="回答模式"
          title={forced
            ? `已选择专用能力或附加文件，本次使用原任务流程：${taskReason}。资料问答仅提供所选资料的文本回答。`
            : undefined}
          disabled={disabled || forced}
          /* 高度与图标按钮取齐：默认 h-8（= `size-8`，会话页那两个图标按钮就是这个），
             hero 里由 chat-hero.css 覆写成 31px（同样等于那两个按钮）。 */
          className="flex h-8 shrink-0 items-center gap-1 rounded-lg bg-white/70 px-2 text-[14px] leading-none text-[#526889] outline-none transition-colors hover:bg-white focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60"
        >
          {/* 文字与箭头都靠 flex 的 items-center 居中，**不要再给文字加 top 补偿**。
              2026-10-13 用户口径："资料问答胶囊下拉箭头不垂直居中" —— 实测（canvas measureText
              的墨迹盒 + getBoundingClientRect）：箭头的几何中心本来就等于胶囊中心（dy=0），
              是文字被上一版的 `relative top-[1px]` 压低了 1px（hero 14px 字号下墨迹中心
              = 胶囊中心 +1.00px；会话页 13px 字号下 = +1.50px），于是并排看着箭头偏高。
              去掉那 1px 后：hero 文字墨迹中心 = 箭头中心 = 胶囊中心（都 497.84）；
              会话页文字墨迹中心只比中心低 0.5px（字体本身的行盒差异，肉眼不可见）。 */}
          <span>{currentItem.label}</span>
          <ChevronDown className="size-3.5 opacity-60" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent
        align="start"
        side="top"
        sideOffset={6}
        className="chat-popover !w-[272px]"
      >
        {ANSWER_MODES.map((item) => {
          const active = item.value === current;
          return (
            <DropdownMenuItem
              key={item.value}
              onSelect={() => onChange(item.value)}
              className={`!rounded-[10px] ${active ? "bg-[#eef4ff]" : ""}`}
            >
              <Check
                className={active ? "size-3.5 text-[#1978f3]" : "size-3.5 opacity-0"}
                aria-hidden="true"
              />
              <span className="flex min-w-0 flex-col gap-0.5">
                <span
                  className={`text-[13px] ${
                    active ? "font-semibold text-[#1978f3]" : "text-[#263a61]"
                  }`}
                >
                  {item.label}
                </span>
                <span className="text-[11px] leading-4 text-[#8392ad]">{item.description}</span>
              </span>
            </DropdownMenuItem>
          );
        })}
        {/* 上游新增的「药品说明书库」开关：本地收进同一个弹窗（原来是输入框上方独立一段）。
            用 onSelect + preventDefault 保持菜单不关。 */}
        {libraryAvailable ? (
          <DropdownMenuItem
            onSelect={(event) => {
              event.preventDefault();
              onLibraryChange?.(!includeLibrary);
            }}
            className={`!rounded-[10px] ${includeLibrary ? "bg-[#eef4ff]" : ""}`}
          >
            <Check
              className={includeLibrary ? "size-3.5 text-[#1978f3]" : "size-3.5 opacity-0"}
              aria-hidden="true"
            />
            <span className="flex min-w-0 flex-col gap-0.5">
              <span
                className={`text-[13px] ${
                  includeLibrary ? "font-semibold text-[#1978f3]" : "text-[#263a61]"
                }`}
              >
                药品说明书库
              </span>
              <span className="text-[11px] leading-4 text-[#8392ad]">
                勾选后本次回答会一并检索说明书库。
              </span>
            </span>
          </DropdownMenuItem>
        ) : null}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
