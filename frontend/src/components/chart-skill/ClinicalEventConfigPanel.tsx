"use client";

import { useMemo, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import SchemaEditor from "@/components/skill-editor/SchemaEditor";
import FormPreview from "@/components/skill-editor/FormPreview";
import type { FieldSchema } from "@/components/skill-editor/types";

type ClinicalEventConfigPanelProps = {
  eventTrigger: Record<string, unknown>;
  inputSchema: Record<string, unknown>;
  onEventTriggerChange: (next: Record<string, unknown>) => void;
  onInputSchemaChange: (next: Record<string, unknown>) => void;
};

function readString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function readStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => String(item || "").trim())
    .filter(Boolean);
}

function readFieldSchemaList(value: unknown): FieldSchema[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is FieldSchema => Boolean(item && typeof item === "object"));
}

export function ClinicalEventConfigPanel({
  eventTrigger,
  inputSchema,
  onEventTriggerChange,
  onInputSchemaChange,
}: ClinicalEventConfigPanelProps) {
  const [previewValues, setPreviewValues] = useState<Record<string, string>>({});

  const triggerType = readString(eventTrigger.trigger_type, "manual_event");
  const dispatchMode = readString(eventTrigger.dispatch_mode, "manual");
  const summaryField = readString(eventTrigger.summary_field, "event_summary");
  const supportedEventTypes = readStringArray(eventTrigger.supported_event_types);

  const schemaId = readString(inputSchema.schema_id, "clinical_event_input_v1");
  const schemaSource = readString(inputSchema.source, "general");
  const schemaFields = readFieldSchemaList(inputSchema.fields);

  const supportedEventTypeText = useMemo(
    () => supportedEventTypes.join(", "),
    [supportedEventTypes],
  );

  const updateTrigger = (partial: Record<string, unknown>) => {
    onEventTriggerChange({
      ...eventTrigger,
      ...partial,
    });
  };

  const updateSchema = (partial: Record<string, unknown>) => {
    onInputSchemaChange({
      ...inputSchema,
      ...partial,
    });
  };

  return (
    <Card className="border-dashed">
      <CardHeader className="pb-2">
        <CardTitle className="text-sm">事件触发配置</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1.5">
            <Label className="text-xs">触发类型</Label>
            <Input
              className="text-sm"
              value={triggerType}
              placeholder="manual_event"
              onChange={(e) => updateTrigger({ trigger_type: e.target.value })}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">分发模式</Label>
            <Select
              value={dispatchMode || "manual"}
              onValueChange={(value) => updateTrigger({ dispatch_mode: value })}
            >
              <SelectTrigger className="text-sm">
                <SelectValue placeholder="选择分发模式" />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="manual">manual</SelectItem>
                <SelectItem value="automatic">automatic</SelectItem>
                <SelectItem value="queued">queued</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">摘要字段</Label>
            <Input
              className="text-sm font-mono"
              value={summaryField}
              placeholder="event_summary"
              onChange={(e) => updateTrigger({ summary_field: e.target.value })}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">支持的事件类型</Label>
            <Input
              className="text-sm"
              value={supportedEventTypeText}
              placeholder="medication_order, lab_result, discharge"
              onChange={(e) =>
                updateTrigger({
                  supported_event_types: e.target.value
                    .split(",")
                    .map((item) => item.trim())
                    .filter(Boolean),
                })
              }
            />
          </div>
        </div>

        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1.5">
            <Label className="text-xs">Schema ID</Label>
            <Input
              className="text-sm font-mono"
              value={schemaId}
              placeholder="clinical_event_input_v1"
              onChange={(e) => updateSchema({ schema_id: e.target.value })}
            />
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">Schema Source</Label>
            <Input
              className="text-sm font-mono"
              value={schemaSource}
              placeholder="general"
              onChange={(e) => updateSchema({ source: e.target.value })}
            />
          </div>
        </div>

        <div className="space-y-2">
          <Label className="text-xs">输入字段</Label>
          <SchemaEditor
            fields={schemaFields}
            onChange={(fields) => updateSchema({ fields })}
          />
        </div>

        <div className="space-y-2">
          <Label className="text-xs">运行表单预览</Label>
          <div className="rounded-lg border bg-secondary p-3">
            <FormPreview
              fields={schemaFields}
              values={previewValues}
              onChange={setPreviewValues}
            />
          </div>
        </div>

        <div className="space-y-1.5">
          <Label className="text-xs">触发说明</Label>
          <Textarea
            rows={3}
            className="text-xs"
            value={[
              `trigger_type=${triggerType || "-"}`,
              `dispatch_mode=${dispatchMode || "-"}`,
              `summary_field=${summaryField || "-"}`,
              `supported_event_types=${supportedEventTypes.join(", ") || "-"}`,
            ].join("\n")}
            readOnly
          />
        </div>
      </CardContent>
    </Card>
  );
}
