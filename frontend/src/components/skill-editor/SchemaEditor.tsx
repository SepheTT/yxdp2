"use client";

import { useCallback } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { ChevronDown, Plus, Trash2, X } from "lucide-react";
import type { FieldSchema } from "./types";

// ─── Types ───────────────────────────────────────────────────────────

type SchemaEditorProps = {
  fields: FieldSchema[];
  onChange: (fields: FieldSchema[]) => void;
};

const FIELD_TYPES: { label: string; value: FieldSchema["type"] }[] = [
  { label: "文本", value: "text" },
  { label: "数字", value: "number" },
  { label: "多行文本", value: "textarea" },
  { label: "下拉选择", value: "select" },
  { label: "日期", value: "date" },
  { label: "开关", value: "switch" },
];

// ─── Option Editor ───────────────────────────────────────────────────

function OptionEditor({
  options,
  onChange,
}: {
  options: { label: string; value: string }[];
  onChange: (options: { label: string; value: string }[]) => void;
}) {
  const addOption = () => {
    onChange([...options, { label: "", value: "" }]);
  };

  const removeOption = (index: number) => {
    onChange(options.filter((_, i) => i !== index));
  };

  const updateOption = (
    index: number,
    key: "label" | "value",
    val: string
  ) => {
    const updated = [...options];
    updated[index] = { ...updated[index], [key]: val };
    onChange(updated);
  };

  return (
    <div className="space-y-2">
      <Label className="text-xs text-muted-foreground">选项列表</Label>
      {options.map((opt, i) => (
        <div key={i} className="flex items-center gap-2">
          <Input
            className="h-8 text-sm"
            placeholder="显示名"
            value={opt.label}
            onChange={(e) => updateOption(i, "label", e.target.value)}
          />
          <Input
            className="h-8 text-sm"
            placeholder="值"
            value={opt.value}
            onChange={(e) => updateOption(i, "value", e.target.value)}
          />
          <Button
            variant="ghost"
            size="icon"
            className="h-8 w-8 shrink-0"
            onClick={() => removeOption(i)}
          >
            <X className="h-3.5 w-3.5" />
          </Button>
        </div>
      ))}
      <Button
        variant="outline"
        size="sm"
        className="h-7 text-xs"
        onClick={addOption}
      >
        <Plus className="h-3 w-3 mr-1" />
        添加选项
      </Button>
    </div>
  );
}

// ─── Field Card ──────────────────────────────────────────────────────

function FieldCard({
  field,
  index,
  onUpdate,
  onDelete,
}: {
  field: FieldSchema;
  index: number;
  onUpdate: (field: FieldSchema) => void;
  onDelete: () => void;
}) {
  const update = (partial: Partial<FieldSchema>) => {
    onUpdate({ ...field, ...partial });
  };

  return (
    <Collapsible defaultOpen={!field.label}>
      <Card className="border border-border">
        <div className="flex items-center justify-between px-4 py-2.5">
          <CollapsibleTrigger className="flex items-center gap-2 hover:text-foreground transition-colors">
            <ChevronDown className="h-4 w-4 text-muted-foreground transition-transform [[data-state=open]_&]:rotate-180" />
            <span className="text-sm font-medium">
              {field.label || field.key || `字段 ${index + 1}`}
            </span>
            <span className="text-xs text-muted-foreground font-mono">
              {field.key ? `{{${field.key}}}` : ""}
            </span>
          </CollapsibleTrigger>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7 text-muted-foreground hover:text-destructive"
            onClick={onDelete}
            aria-label="删除字段"
          >
            <Trash2 className="h-3.5 w-3.5" />
          </Button>
        </div>
        <CollapsibleContent>
          <CardContent className="pt-0 pb-4 space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label className="text-xs">字段 Key</Label>
                <Input
                  className="h-8 text-sm font-mono"
                  placeholder="field_key"
                  value={field.key}
                  onChange={(e) =>
                    update({
                      key: e.target.value.replace(/[^a-zA-Z0-9_]/g, ""),
                    })
                  }
                />
              </div>
              <div className="space-y-1.5">
                <Label className="text-xs">标签</Label>
                <Input
                  className="h-8 text-sm"
                  placeholder="字段显示名"
                  value={field.label}
                  onChange={(e) => update({ label: e.target.value })}
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label className="text-xs">类型</Label>
                <Select
                  value={field.type}
                  onValueChange={(v) =>
                    update({ type: v as FieldSchema["type"] })
                  }
                >
                  <SelectTrigger className="h-8 text-sm">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {FIELD_TYPES.map((t) => (
                      <SelectItem key={t.value} value={t.value}>
                        {t.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <div className="space-y-1.5">
                <Label className="text-xs">必填</Label>
                <div className="flex items-center h-8">
                  <Switch
                    checked={field.required ?? false}
                    onCheckedChange={(checked) =>
                      update({ required: checked })
                    }
                  />
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1.5">
                <Label className="text-xs">占位提示</Label>
                <Input
                  className="h-8 text-sm"
                  placeholder="placeholder..."
                  value={field.placeholder ?? ""}
                  onChange={(e) => update({ placeholder: e.target.value })}
                />
              </div>
              <div className="space-y-1.5">
                <Label className="text-xs">描述</Label>
                <Input
                  className="h-8 text-sm"
                  placeholder="字段说明"
                  value={field.description ?? ""}
                  onChange={(e) => update({ description: e.target.value })}
                />
              </div>
            </div>

            <div className="space-y-1.5">
              <Label className="text-xs">分组</Label>
              <Input
                className="h-8 text-sm"
                placeholder="可选分组名"
                value={field.group ?? ""}
                onChange={(e) => update({ group: e.target.value || undefined })}
              />
            </div>

            {/* Select options editor */}
            {field.type === "select" && (
              <OptionEditor
                options={field.options ?? []}
                onChange={(opts) => update({ options: opts })}
              />
            )}
          </CardContent>
        </CollapsibleContent>
      </Card>
    </Collapsible>
  );
}

// ─── Schema Editor ───────────────────────────────────────────────────

export default function SchemaEditor({ fields, onChange }: SchemaEditorProps) {
  const updateField = useCallback(
    (index: number, field: FieldSchema) => {
      const updated = [...fields];
      updated[index] = field;
      onChange(updated);
    },
    [fields, onChange]
  );

  const deleteField = useCallback(
    (index: number) => {
      const fieldName = fields[index]?.label || fields[index]?.key || `字段 ${index + 1}`;
      if (!window.confirm(`确定删除输入字段「${fieldName}」吗？`)) return;
      onChange(fields.filter((_, i) => i !== index));
    },
    [fields, onChange]
  );

  const addField = useCallback(() => {
    const newField: FieldSchema = {
      key: `field_${fields.length + 1}`,
      label: "",
      type: "text",
    };
    onChange([...fields, newField]);
  }, [fields, onChange]);

  return (
    <div className="space-y-3">
      {fields.length === 0 ? (
        <div className="rounded-lg border border-dashed border-border p-8 text-center">
          <p className="text-sm text-muted-foreground">
            添加字段后用{" "}
            <code className="bg-muted px-1.5 py-0.5 rounded text-xs font-mono text-info-fg">
              {"{{field_key}}"}
            </code>{" "}
            在 Prompt 中引用
          </p>
        </div>
      ) : (
        fields.map((field, index) => (
          <FieldCard
            key={`${field.key}-${index}`}
            field={field}
            index={index}
            onUpdate={(f) => updateField(index, f)}
            onDelete={() => deleteField(index)}
          />
        ))
      )}
      <Button
        variant="outline"
        className="w-full border-dashed"
        onClick={addField}
      >
        <Plus className="h-4 w-4 mr-2" />
        添加字段
      </Button>
    </div>
  );
}
