"use client";

import { ChevronDown } from "lucide-react";
import { CopyableId } from "@/components/ui/CopyableId";
import { cn } from "@/lib/utils";

export type DebugInfoItem = {
  label: string;
  value?: unknown;
  copyable?: boolean;
};

type DebugInfoPanelProps = {
  title?: string;
  description?: string;
  items?: DebugInfoItem[];
  rawItems?: Array<{
    label: string;
    value: unknown;
  }>;
  className?: string;
};

function hasValue(value: unknown): boolean {
  if (value == null) {
    return false;
  }
  if (typeof value === "string") {
    return value.trim().length > 0;
  }
  return true;
}

function formatValue(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? null, null, 2);
  } catch {
    return String(value ?? "");
  }
}

export function DebugInfoPanel({
  title = "运行信息",
  description = "用于排障和工单沟通的技术信息，默认不影响主结果阅读。",
  items = [],
  rawItems = [],
  className,
}: DebugInfoPanelProps): JSX.Element | null {
  const visibleItems = items.filter((item) => hasValue(item.value));
  const visibleRawItems = rawItems.filter((item) => hasValue(item.value));

  if (visibleItems.length === 0 && visibleRawItems.length === 0) {
    return null;
  }

  return (
    <details
      className={cn(
        "group rounded-sm border border-border-faint bg-secondary/60 px-4 py-3 text-sm",
        className,
      )}
    >
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm font-medium text-foreground">
        <span>{title}</span>
        <ChevronDown className="size-4 text-muted-foreground transition-transform group-open:rotate-180" />
      </summary>
      {description ? (
        <p className="mt-2 text-xs leading-5 text-muted-foreground">{description}</p>
      ) : null}
      {visibleItems.length > 0 ? (
        <dl className="mt-3 grid gap-3 md:grid-cols-2">
          {visibleItems.map((item, index) => {
            const value = formatValue(item.value);
            return (
              <div key={`${item.label}-${index}`} className="min-w-0 rounded-sm border border-border-faint bg-background px-3 py-2">
                <dt className="text-xs text-muted-foreground">{item.label}</dt>
                <dd className="mt-1 min-w-0 text-xs text-foreground">
                  {item.copyable ? (
                    <CopyableId value={value} maxLength={28} />
                  ) : (
                    <span className="break-words">{value}</span>
                  )}
                </dd>
              </div>
            );
          })}
        </dl>
      ) : null}
      {visibleRawItems.length > 0 ? (
        <div className="mt-4 space-y-3">
          {visibleRawItems.map((item, index) => (
            <details key={`${item.label}-${index}`} className="rounded-sm border border-border-faint bg-background px-3 py-2">
              <summary className="cursor-pointer text-xs font-medium text-foreground">{item.label}</summary>
              <pre className="mt-2 max-h-[360px] overflow-auto whitespace-pre-wrap break-words rounded-sm bg-secondary px-3 py-3 text-xs leading-5 text-muted-foreground">
                {formatJson(item.value)}
              </pre>
            </details>
          ))}
        </div>
      ) : null}
    </details>
  );
}
