"use client";

const STRUCTURED_SUMMARY_KEYS: Array<[string, string]> = [
  ["overall_summary", "总体摘要"],
  ["summary", "摘要"],
  ["final_outcome", "最终结论"],
  ["outcome", "结果"],
  ["answer", "答复"],
  ["message", "信息"],
  ["content", "内容"],
  ["text", "文本"],
];

function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function formatStructuredSummaryValue(value: unknown): string | null {
  if (typeof value === "string") {
    const text = value.trim();
    return text || null;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return null;
    }
    const textItems = value
      .filter((item): item is string => typeof item === "string" && item.trim().length > 0)
      .slice(0, 3);
    return textItems.length > 0 ? textItems.join("；") : `${value.length} 项`;
  }
  return null;
}

function collectStructuredSummary(value: unknown): Array<{ label: string; value: string; key: string }> {
  const root = recordValue(value);
  const candidates = [
    root,
    recordValue(root.report),
    recordValue(root.result),
    recordValue(root.final_result),
  ].filter((item) => Object.keys(item).length > 0);
  const items: Array<{ label: string; value: string; key: string }> = [];
  const seen = new Set<string>();

  for (const candidate of candidates) {
    for (const [key, label] of STRUCTURED_SUMMARY_KEYS) {
      if (seen.has(key)) {
        continue;
      }
      const displayValue = formatStructuredSummaryValue(candidate[key]);
      if (displayValue) {
        seen.add(key);
        items.push({ label, value: displayValue, key });
      }
    }
  }

  if (items.length === 0) {
    for (const [key, rawValue] of Object.entries(root)) {
      const displayValue = formatStructuredSummaryValue(rawValue);
      if (displayValue) {
        items.push({ label: key.replace(/_/g, " "), value: displayValue, key });
      }
      if (items.length >= 4) {
        break;
      }
    }
  }

  return items.slice(0, 4);
}

export function StructuredResultPreview({
  value,
  label = "结构化结果",
}: {
  value: unknown;
  label?: string;
}): JSX.Element {
  const summaryItems = collectStructuredSummary(value);
  const fieldNames = Object.keys(recordValue(value));

  return (
    <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-sm">
      {summaryItems.length > 0 ? (
        <div className="grid gap-3 md:grid-cols-2">
          {summaryItems.map((item) => (
            <div key={item.key} className="rounded-xl border border-border-faint bg-background px-3 py-3">
              <div className="text-xs text-muted-foreground">{item.label}</div>
              <div className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-foreground">
                {item.value}
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="text-muted-foreground">
          {label}包含 {fieldNames.length} 个字段
          {fieldNames.length > 0 ? `：${fieldNames.slice(0, 6).join("、")}` : ""}。完整内容可在下方"原始数据"展开查看。
        </div>
      )}
    </div>
  );
}
