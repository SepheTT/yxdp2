"use client";

import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { ChevronDown, ChevronRight } from "lucide-react";
import FormPreview from "@/components/skill-editor/FormPreview";
import type { FieldSchema } from "@/components/skill-editor/types";

interface StructuredInputBarProps {
  fields: FieldSchema[];
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
}

export function StructuredInputBar({ fields, values, onChange }: StructuredInputBarProps) {
  const [collapsed, setCollapsed] = useState(false);

  const filledCount = useMemo(
    () => fields.filter((f) => (values[f.key] || "").trim()).length,
    [fields, values],
  );

  if (fields.length === 0) return null;

  return (
    <div className="border-b border-border-faint bg-secondary">
      <button
        type="button"
        className="flex w-full items-center gap-2 px-4 py-2 text-badge text-muted-foreground hover:bg-secondary transition-colors"
        onClick={() => setCollapsed(!collapsed)}
      >
        {collapsed ? <ChevronRight className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
        <span className="font-medium">运行上下文</span>
        <span>({filledCount}/{fields.length} 已填写)</span>
      </button>
      {!collapsed && (
        <div className="px-4 pb-3">
          <FormPreview fields={fields} values={values} onChange={onChange} />
        </div>
      )}
    </div>
  );
}
