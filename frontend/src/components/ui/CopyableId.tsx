"use client";

import { Check, Copy } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

type CopyableIdProps = {
  value?: string | null;
  label?: string;
  className?: string;
  maxLength?: number;
  /** Show the whole id wrapped onto multiple lines instead of abbreviating it. */
  wrap?: boolean;
};

function abbreviate(value: string, maxLength: number): string {
  if (value.length <= maxLength) {
    return value;
  }
  const head = Math.max(6, Math.floor((maxLength - 1) / 2));
  const tail = Math.max(4, maxLength - head - 1);
  return `${value.slice(0, head)}…${value.slice(-tail)}`;
}

export function CopyableId({
  value,
  label,
  className,
  maxLength = 22,
  wrap = false,
}: CopyableIdProps): JSX.Element | null {
  const text = String(value || "").trim();
  const [copied, setCopied] = useState(false);

  if (!text) {
    return null;
  }

  async function onCopy(): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      toast.success(label ? `${label} 已复制` : "已复制");
      window.setTimeout(() => setCopied(false), 1400);
    } catch {
      toast.error("复制失败");
    }
  }

  const rendered = wrap ? text : abbreviate(text, maxLength);

  return (
    <span className={cn("inline-flex max-w-full items-center gap-1.5", className)}>
      {label ? <span className="shrink-0 text-muted-foreground">{label}</span> : null}
      <Tooltip>
        <TooltipTrigger asChild>
          <code
            className={cn(
              "min-w-0 rounded-sm bg-secondary px-1.5 py-0.5 text-[11px] text-muted-foreground",
              wrap ? "break-all whitespace-normal" : "truncate",
            )}
          >
            {rendered}
          </code>
        </TooltipTrigger>
        <TooltipContent className="max-w-[420px] break-all">
          {text}
        </TooltipContent>
      </Tooltip>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="size-7 shrink-0"
        aria-label={label ? `复制${label}` : "复制"}
        onClick={onCopy}
      >
        {copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
      </Button>
    </span>
  );
}
