"use client";

import { Sparkles, Stethoscope, Target } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { cn } from "@/lib/utils";

type NLInputPanelProps = {
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
};

const PROMPT_GUIDES = [
  "任务目标：想检查什么临床问题，期望拦截什么风险",
  "适用人群：住院 / 老年 / 抗菌药 / 围手术期等",
  "判断标准：什么情况下算通过、什么情况下需要提示",
  "输出要求：希望返回问题点、建议动作还是证据说明",
  "依据来源：指南、院内规范，或仅作为经验性草稿",
] as const;

const PLACEHOLDER = [
  "例：",
  "请帮我做一个围手术期抗菌药使用规范性检查方法。",
  "任务目标：识别预防性抗菌药是否超时使用或用药时机不当。",
  "适用人群：接受 I 类切口或清洁-污染切口手术的住院患者。",
  "判断标准：术前 60 分钟内给药为合规；无指征继续用药超过 24 小时应提示问题。",
  "输出要求：列出触发问题的依据、相关病历章节，并给出整改建议。",
  "依据：参考围手术期抗菌药使用指南与院内手术抗菌药管理规范。",
].join("\n");

export default function NLInputPanel({ value, onChange, disabled }: NLInputPanelProps) {
  return (
    <div className="space-y-4 px-6 py-6">
      <div className="rounded-2xl border border-[rgba(8,145,178,0.12)] bg-[linear-gradient(135deg,rgba(8,145,178,0.08),rgba(14,165,233,0.02))] p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-sm font-medium text-foreground">
              <Sparkles className="h-4 w-4 text-primary" />
              自然语言描述
            </div>
            <p className="max-w-2xl text-sm leading-6 text-muted-foreground">
              用医生日常表达写出你想要的检查方法。这里不需要写 YAML、规则 DSL 或字段名，
              只要把临床目标、适用场景和输出期望说明白即可。
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <Badge variant="info">支持长文本</Badge>
            <Badge variant="secondary">建议先写目的再写标准</Badge>
          </div>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-5">
        {PROMPT_GUIDES.map((item, index) => (
          <div
            key={item}
            className={cn(
              "rounded-xl border border-border bg-[rgba(248,250,252,0.86)] p-3",
              index === 0 && "border-[rgba(8,145,178,0.22)] bg-[rgba(8,145,178,0.05)]",
            )}
          >
            <div className="mb-1 flex items-center gap-2 text-xs font-medium uppercase tracking-[0.12em] text-muted-foreground">
              {index < 2 ? (
                <Target className="h-3.5 w-3.5 text-primary" />
              ) : (
                <Stethoscope className="h-3.5 w-3.5 text-primary" />
              )}
              维度 {index + 1}
            </div>
            <p className="text-sm leading-6 text-foreground">{item}</p>
          </div>
        ))}
      </div>

      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <label className="text-sm font-medium text-foreground">方法描述</label>
          <span className="text-xs text-muted-foreground">{value.trim().length} 字</span>
        </div>
        <Textarea
          value={value}
          onChange={(event) => onChange(event.target.value)}
          placeholder={PLACEHOLDER}
          className="min-h-[320px] rounded-2xl bg-white px-4 py-4 text-sm leading-7 shadow-none"
          disabled={disabled}
        />
      </div>
    </div>
  );
}
