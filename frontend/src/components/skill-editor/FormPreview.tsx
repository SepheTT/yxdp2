"use client";

import { useMemo } from "react";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Switch } from "@/components/ui/switch";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import type { FieldSchema } from "./types";

// ─── Types ───────────────────────────────────────────────────────────

type FormPreviewProps = {
  fields: FieldSchema[];
  values: Record<string, string>;
  onChange: (values: Record<string, string>) => void;
};

// ─── Field Renderer ──────────────────────────────────────────────────

function FieldRenderer({
  field,
  value,
  onValueChange,
}: {
  field: FieldSchema;
  value: string;
  onValueChange: (val: string) => void;
}) {
  switch (field.type) {
    case "textarea":
      return (
        <Textarea
          className="text-sm resize-none"
          rows={3}
          placeholder={field.placeholder}
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
        />
      );

    case "number":
      return (
        <Input
          type="number"
          className="text-sm"
          placeholder={field.placeholder}
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
        />
      );

    case "date":
      return (
        <Input
          type="date"
          className="text-sm"
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
        />
      );

    case "select":
      return (
        <Select value={value || undefined} onValueChange={onValueChange}>
          <SelectTrigger className="text-sm">
            <SelectValue placeholder={field.placeholder || "请选择"} />
          </SelectTrigger>
          <SelectContent>
            {(field.options ?? []).map((opt) => (
              <SelectItem key={opt.value} value={opt.value}>
                {opt.label}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      );

    case "switch":
      return (
        <div className="flex items-center h-9">
          <Switch
            checked={value === "true"}
            onCheckedChange={(checked) =>
              onValueChange(checked ? "true" : "false")
            }
          />
        </div>
      );

    default: // text
      return (
        <Input
          className="text-sm"
          placeholder={field.placeholder}
          value={value}
          onChange={(e) => onValueChange(e.target.value)}
        />
      );
  }
}

// ─── Main Component ──────────────────────────────────────────────────

export default function FormPreview({
  fields,
  values,
  onChange,
}: FormPreviewProps) {
  // Group fields by group property
  const groups = useMemo(() => {
    const map = new Map<string, FieldSchema[]>();
    for (const field of fields) {
      const groupKey = field.group || "";
      if (!map.has(groupKey)) {
        map.set(groupKey, []);
      }
      map.get(groupKey)!.push(field);
    }
    return map;
  }, [fields]);

  const updateValue = (key: string, val: string) => {
    onChange({ ...values, [key]: val });
  };

  if (fields.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-border p-6 text-center">
        <p className="text-sm text-muted-foreground">暂无输入字段</p>
        <p className="text-xs text-muted-foreground mt-1">
          在左侧"输入字段"面板添加字段后，这里会显示表单预览
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {Array.from(groups.entries()).map(([groupName, groupFields]) => (
        <div key={groupName || "__default"}>
          {groupName && (
            <h4 className="text-sm font-medium text-foreground mb-2 border-b border-border-faint pb-1">
              {groupName}
            </h4>
          )}
          <div className="space-y-3">
            {groupFields.map((field) => (
              <div key={field.key} className="space-y-1.5">
                <Label className="text-sm">
                  {field.label || field.key}
                  {field.required && (
                    <span className="text-danger-fg ml-0.5">*</span>
                  )}
                </Label>
                {field.description && (
                  <p className="text-xs text-muted-foreground">{field.description}</p>
                )}
                <FieldRenderer
                  field={field}
                  value={values[field.key] ?? ""}
                  onValueChange={(v) => updateValue(field.key, v)}
                />
              </div>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}
