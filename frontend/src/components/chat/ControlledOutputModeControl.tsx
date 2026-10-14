"use client";
/**
 * 「本轮交付」选择框：原文摘录 / 有限资料解释。
 *
 * 用户口径（2026-09-25）："能不能做成胶囊的选择框，和问答模式一样，放在问答模式的左边"。
 * 所以它复用 SourceQaModeControl 的胶囊外观与交互（触发器＝当前项 + 箭头，点开是两项菜单），
 * data-testid 单独一个，chat-hero.css 里把它排在问答模式胶囊左边、两个状态都紧挨发送键。
 *
 * 两个模式的含义（后端 controlled_output_mode）：
 * - excerpt     原文摘录：只发布检索到的原文单元，不写解释；
 * - explanation 有限资料解释：模型按原文写说明，且由隔离模型逐段复核，复核不过整段不发。
 */
import { Check, ChevronDown } from "lucide-react";

import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

const DELIVERY_MODES = [
  {
    value: "excerpt",
    label: "原文摘录",
    description: "只发布检索到的原文单元，逐条带出处；不由模型改写或解释。",
  },
  {
    value: "explanation",
    label: "有限资料解释",
    description: "模型按原文写说明，再由隔离模型逐段复核；复核不通过整段不发布。",
  },
] as const;

export function ControlledOutputModeControl({
  mode,
  onChange,
  disabled = false,
}: {
  mode: "excerpt" | "explanation";
  onChange: (mode: "excerpt" | "explanation") => void;
  disabled?: boolean;
}) {
  const current = DELIVERY_MODES.find((item) => item.value === mode) ?? DELIVERY_MODES[0];

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          data-testid="controlled-output-mode-control"
          aria-label="本轮交付"
          title={`本轮交付：${current.label}。${current.description}`}
          disabled={disabled}
          className="flex h-8 shrink-0 items-center gap-1 rounded-lg bg-white/70 px-2 text-[14px] leading-none text-[#526889] outline-none transition-colors hover:bg-white focus-visible:ring-2 focus-visible:ring-ring disabled:cursor-default disabled:opacity-60"
        >
          <span className="relative top-[1px]">{current.label}</span>
          <ChevronDown className="size-3.5 opacity-60" aria-hidden="true" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" side="top" sideOffset={6} className="chat-popover !w-[272px]">
        {DELIVERY_MODES.map((item) => {
          const active = item.value === current.value;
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
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
