"use client";

import React, { useCallback, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Plus, Trash2, ChevronUp, ChevronDown, ChevronRight } from "lucide-react";
import type { StructuredDraftObject } from "./types";

const CHART_QC_DEFAULT_PRESET_REFS = {
  section_schema_id: "inpatient_cn_base_v1",
  facts_contract_id: "chart_qc_inpatient_v1",
  report_template_id: "chart_qc_inpatient_v1",
} as const;

type PresetRefField = keyof typeof CHART_QC_DEFAULT_PRESET_REFS;

type PlatformAuthoringPanelProps = {
  sectionSchema: StructuredDraftObject;
  factsContract: StructuredDraftObject;
  reportTemplate: StructuredDraftObject;
  authoringMeta: StructuredDraftObject;
  inheritedValues?: {
    sectionSchema?: StructuredDraftObject;
    factsContract?: StructuredDraftObject;
    reportTemplate?: StructuredDraftObject;
    authoringMeta?: StructuredDraftObject;
  };
  onSectionSchemaChange: (value: StructuredDraftObject) => void;
  onFactsContractChange: (value: StructuredDraftObject) => void;
  onReportTemplateChange: (value: StructuredDraftObject) => void;
  onAuthoringMetaChange: (value: StructuredDraftObject) => void;
};

type AuthoringValidationCard = {
  label: string;
  state: string;
  notes: string[];
};

function asStructuredRecord(value: StructuredDraftObject): Record<string, unknown> {
  if (value && value !== null) {
    return { ...value };
  }
  return {};
}

function structuredDraftToEditorText(value: StructuredDraftObject): string {
  if (value === undefined) {
    return "";
  }
  if (value === null) {
    return "null";
  }
  return JSON.stringify(value, null, 2);
}

function parseStructuredDraftText(raw: string):
  | { ok: true; value: StructuredDraftObject }
  | { ok: false; error: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { ok: true, value: undefined };
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return { ok: false, error: "JSON 格式无效，暂未保存到草稿状态。" };
  }
  if (parsed === null) {
    return { ok: true, value: null };
  }
  if (typeof parsed !== "object" || Array.isArray(parsed)) {
    return { ok: false, error: "这里只接受 JSON 对象或 null。" };
  }
  return { ok: true, value: parsed as Record<string, unknown> };
}

function structuredDraftEquals(left: StructuredDraftObject, right: StructuredDraftObject): boolean {
  if (left === right) {
    return true;
  }
  if (left === undefined || right === undefined || left === null || right === null) {
    return left === right;
  }
  try {
    return JSON.stringify(left) === JSON.stringify(right);
  } catch {
    return false;
  }
}

function formatStructuredDraftSummary(
  value: Record<string, unknown> | null | undefined,
  preferredArrayKeys: string[],
): string {
  if (!value) {
    return "未配置";
  }
  for (const key of preferredArrayKeys) {
    const candidate = value[key];
    if (Array.isArray(candidate)) {
      return `${candidate.length} 项`;
    }
  }
  const topLevelKeys = Object.keys(value);
  if (topLevelKeys.length === 0) {
    return "空对象";
  }
  return `${topLevelKeys.length} 个顶层键`;
}

function inspectCarryForwardDraft(
  label: string,
  value: StructuredDraftObject,
  inheritedValue: StructuredDraftObject,
  preferredArrayKeys: string[],
): AuthoringValidationCard {
  const inheritedSummary = formatStructuredDraftSummary(
    inheritedValue && inheritedValue !== null ? inheritedValue : undefined,
    preferredArrayKeys,
  );
  if (value === undefined) {
    if (inheritedValue === undefined) {
      return {
        label,
        state: "默认/继承",
        notes: ["当前版本也没有独立真源，保存时会继续不传，由平台 preset 或兼容逻辑兜底。"],
      };
    }
    if (inheritedValue === null) {
      return {
        label,
        state: "继承当前版本",
        notes: ["当前版本已显式保存为 null，本次保存会继续沿用 null。"],
      };
    }
    return {
      label,
      state: "继承当前版本",
      notes: [`本次保存不会传该字段，会沿用当前版本：${inheritedSummary}。`],
    };
  }
  if (value === null) {
    if (inheritedValue === null) {
      return {
        label,
        state: "保持清空",
        notes: ["当前版本已经是 null；保存后会继续保持显式清空。"],
      };
    }
    if (inheritedValue === undefined) {
      return {
        label,
        state: "显式清空",
        notes: ["当前版本原本未独立存储；保存后会把它显式写成 null。"],
      };
    }
    return {
      label,
      state: "显式清空",
      notes: [`会把当前版本中的对象真源清空为 null（当前版本：${inheritedSummary}）。`],
    };
  }
  const currentSummary = formatStructuredDraftSummary(value, preferredArrayKeys);
  if (structuredDraftEquals(value, inheritedValue)) {
    return {
      label,
      state: "与当前版本一致",
      notes: [`当前草稿和已加载版本一致；若保存，会把相同对象写入下一版本（${currentSummary}）。`],
    };
  }
  if (inheritedValue === undefined) {
    return {
      label,
      state: "新增覆盖",
      notes: [`当前版本原本未独立存储，本次保存会新增独立真源（${currentSummary}）。`],
    };
  }
  if (inheritedValue === null) {
    return {
      label,
      state: "覆盖 null",
      notes: [`当前版本是 null，本次保存会恢复为对象真源（${currentSummary}）。`],
    };
  }
  return {
    label,
    state: "覆盖当前版本",
    notes: [`当前版本：${inheritedSummary}。`, `本次保存会覆盖为：${currentSummary}。`],
  };
}

function inspectAuthoringDraft(
  label: string,
  kind: "section_schema" | "facts_contract" | "report_template" | "authoring_meta",
  value: StructuredDraftObject,
): AuthoringValidationCard {
  if (value === undefined) {
    return {
      label,
      state: "继承",
      notes: ["当前草稿留空，保存时会沿用上一版本或默认 preset。"],
    };
  }
  if (value === null) {
    return {
      label,
      state: "清空",
      notes: ["当前草稿会显式把该字段保存为 null。"],
    };
  }

  const notes: string[] = [];
  if (kind === "section_schema") {
    const schemaId = typeof value.schema_id === "string" ? value.schema_id : "";
    const sections = Array.isArray(value.sections) ? value.sections : [];
    if (!schemaId) notes.push("缺少 `schema_id`。");
    if (!Array.isArray(value.sections)) notes.push("缺少 `sections` 数组。");
    if (sections.length > 0) {
      notes.push(`已配置 ${sections.length} 个 section。`);
    }
  }

  if (kind === "facts_contract") {
    const contractId = typeof value.contract_id === "string" ? value.contract_id : "";
    const outputs = Array.isArray(value.outputs) ? value.outputs : [];
    if (!contractId) notes.push("缺少 `contract_id`。");
    if (!Array.isArray(value.outputs)) notes.push("缺少 `outputs` 数组。");
    if (!value.section_result_contract || typeof value.section_result_contract !== "object") {
      notes.push("缺少 `section_result_contract` 对象。");
    }
    if (outputs.length > 0) {
      notes.push(`已配置 ${outputs.length} 个输出批次。`);
    }
  }

  if (kind === "report_template") {
    const templateId = typeof value.template_id === "string" ? value.template_id : "";
    const header = value.header && typeof value.header === "object" ? value.header as Record<string, unknown> : null;
    const sections = Array.isArray(value.sections) ? value.sections : [];
    if (!templateId) notes.push("缺少 `template_id`。");
    if (!header) notes.push("缺少 `header` 对象。");
    if (!Array.isArray(value.sections)) notes.push("缺少 `sections` 数组。");
    if (header && typeof header.title === "string" && header.title.trim()) {
      notes.push(`报告标题：${header.title.trim()}。`);
    }
    if (sections.length > 0) {
      notes.push(`报告包含 ${sections.length} 个 section。`);
    }
  }

  if (kind === "authoring_meta") {
    const presetRefs = value.preset_refs && typeof value.preset_refs === "object"
      ? value.preset_refs as Record<string, unknown>
      : null;
    const checkpoints = Array.isArray(value.checkpoints) ? value.checkpoints : [];
    const compatMode = typeof value.compat_mode === "string" ? value.compat_mode : "";
    if (presetRefs) {
      const refKeys = Object.keys(presetRefs).filter((key) => String((presetRefs as Record<string, unknown>)[key] || "").trim());
      if (refKeys.length > 0) {
        notes.push(`preset refs：${refKeys.join(" / ")}。`);
      }
    }
    if (compatMode) {
      notes.push(`compat mode：${compatMode}。`);
    }
    if (checkpoints.length > 0) {
      notes.push(`checkpoints：${checkpoints.length} 项。`);
    }
    if (!presetRefs && !compatMode && checkpoints.length === 0) {
      notes.push("当前是自定义 authoring meta，对平台行为没有额外提示字段。");
    }
  }

  return {
    label,
    state: notes.some((note) => note.startsWith("缺少")) ? "待补全" : "已成形",
    notes: notes.length > 0 ? notes : ["对象结构有效。"],
  };
}

function carryForwardBorderClass(state: string): string {
  if (["继承当前版本", "默认/继承", "保持清空"].includes(state)) return "border-l-4 border-l-muted-foreground/30";
  if (["覆盖当前版本", "新增覆盖", "覆盖 null"].includes(state)) return "border-l-4 border-l-blue-500";
  if (state === "显式清空") return "border-l-4 border-l-amber-500";
  if (state === "与当前版本一致") return "border-l-4 border-l-emerald-500";
  return "";
}

function buildFactsContractPreview(value: StructuredDraftObject): string {
  if (value === undefined) {
    return "当前未单独配置 facts contract，保存时会沿用继承值。";
  }
  if (value === null) {
    return "当前草稿会显式清空 facts contract。";
  }
  const contractId = typeof value.contract_id === "string" ? value.contract_id.trim() : "";
  const outputs = Array.isArray(value.outputs) ? value.outputs : [];
  const sectionResultContract =
    value.section_result_contract && typeof value.section_result_contract === "object"
      ? (value.section_result_contract as Record<string, unknown>)
      : null;
  const requiredKeys = Array.isArray(sectionResultContract?.required_keys)
    ? (sectionResultContract.required_keys as unknown[]).map((item) => String(item)).filter(Boolean)
    : [];
  const lines: string[] = [];
  lines.push(`# ${contractId || "未命名契约"}`);
  lines.push("");
  if (outputs.length === 0) {
    lines.push("> 当前契约还没有配置 outputs。");
  } else {
    outputs.slice(0, 6).forEach((output, index) => {
      const item = output && typeof output === "object" ? (output as Record<string, unknown>) : {};
      const category = String(item.checklist_category || item.section_type || `output-${index + 1}`);
      const resultFileKey = String(item.result_file_key || "").trim();
      lines.push(`- ${category}${resultFileKey ? ` -> result_${resultFileKey}.json` : ""}`);
    });
  }
  lines.push("");
  lines.push(`required_keys: ${requiredKeys.length > 0 ? requiredKeys.join(", ") : "未配置"}`);
  return lines.join("\n").trim();
}

function buildReportTemplatePreview(value: StructuredDraftObject): string {
  if (value === undefined) {
    return "当前未单独配置报告模板，保存时会沿用继承值。";
  }
  if (value === null) {
    return "当前草稿会显式清空报告模板。";
  }
  const header = value.header && typeof value.header === "object" ? value.header as Record<string, unknown> : null;
  const sections = Array.isArray(value.sections) ? value.sections : [];
  const footer = typeof value.footer_note === "string" ? value.footer_note.trim() : "";
  const lines: string[] = [];
  lines.push(`# ${typeof header?.title === "string" && header.title.trim() ? header.title.trim() : "未命名报告"}`);
  lines.push("");
  if (sections.length === 0) {
    lines.push("> 当前模板还没有配置 section。");
  } else {
    sections.forEach((section, index) => {
      const title = section && typeof section === "object"
        ? String((section as Record<string, unknown>).title || (section as Record<string, unknown>).key || `section-${index + 1}`)
        : `section-${index + 1}`;
      lines.push(`## ${title}`);
      lines.push("...");
      lines.push("");
    });
  }
  if (footer) {
    lines.push(`> ${footer}`);
  }
  return lines.join("\n").trim();
}

function extractAuthoringMetaPresetRefs(value: StructuredDraftObject): Record<PresetRefField, string> {
  const meta = asStructuredRecord(value);
  const presetRefs =
    meta.preset_refs && typeof meta.preset_refs === "object" && !Array.isArray(meta.preset_refs)
      ? (meta.preset_refs as Record<string, unknown>)
      : {};
  return {
    section_schema_id: typeof presetRefs.section_schema_id === "string" ? presetRefs.section_schema_id : "",
    facts_contract_id: typeof presetRefs.facts_contract_id === "string" ? presetRefs.facts_contract_id : "",
    report_template_id: typeof presetRefs.report_template_id === "string" ? presetRefs.report_template_id : "",
  };
}

function extractAuthoringMetaStringField(
  value: StructuredDraftObject,
  fieldName: "preset_bundle_id" | "compat_mode",
): string {
  const meta = asStructuredRecord(value);
  return typeof meta[fieldName] === "string" ? String(meta[fieldName]) : "";
}

function updateAuthoringMetaPresetRefDraft(
  value: StructuredDraftObject,
  fieldName: PresetRefField,
  nextValue: string,
): StructuredDraftObject {
  const meta = asStructuredRecord(value);
  const presetRefs =
    meta.preset_refs && typeof meta.preset_refs === "object" && !Array.isArray(meta.preset_refs)
      ? { ...(meta.preset_refs as Record<string, unknown>) }
      : {};
  const trimmed = nextValue.trim();
  if (trimmed) {
    presetRefs[fieldName] = trimmed;
  } else {
    delete presetRefs[fieldName];
  }
  if (Object.keys(presetRefs).length > 0) {
    meta.preset_refs = presetRefs;
  } else {
    delete meta.preset_refs;
  }
  return meta;
}

function updateAuthoringMetaStringFieldDraft(
  value: StructuredDraftObject,
  fieldName: "preset_bundle_id" | "compat_mode",
  nextValue: string,
): StructuredDraftObject {
  const meta = asStructuredRecord(value);
  const trimmed = nextValue.trim();
  if (trimmed) {
    meta[fieldName] = trimmed;
  } else {
    delete meta[fieldName];
  }
  return meta;
}

function clearAuthoringMetaPresetRefsDraft(value: StructuredDraftObject): StructuredDraftObject {
  const meta = asStructuredRecord(value);
  delete meta.preset_refs;
  delete meta.preset_bundle_id;
  return Object.keys(meta).length > 0 ? meta : undefined;
}

function updateStructuredDraftStringField(
  value: StructuredDraftObject,
  fieldName: string,
  nextValue: string,
): StructuredDraftObject {
  const record = asStructuredRecord(value);
  const trimmed = nextValue.trim();
  if (trimmed) {
    record[fieldName] = trimmed;
  } else {
    delete record[fieldName];
  }
  return Object.keys(record).length > 0 ? record : undefined;
}

function updateReportTemplateHeaderField(
  value: StructuredDraftObject,
  fieldName: string,
  nextValue: string,
): StructuredDraftObject {
  const template = asStructuredRecord(value);
  const header =
    template.header && typeof template.header === "object" && !Array.isArray(template.header)
      ? { ...(template.header as Record<string, unknown>) }
      : {};
  const trimmed = nextValue.trim();
  if (trimmed) {
    header[fieldName] = trimmed;
  } else {
    delete header[fieldName];
  }
  if (Object.keys(header).length > 0) {
    template.header = header;
  } else {
    delete template.header;
  }
  return Object.keys(template).length > 0 ? template : undefined;
}

function extractStructuredStringArrayField(
  value: StructuredDraftObject,
  fieldName: string,
): string[] {
  const record = asStructuredRecord(value);
  const candidate = record[fieldName];
  if (!Array.isArray(candidate)) {
    return [];
  }
  return candidate
    .map((item) => (typeof item === "string" ? item.trim() : ""))
    .filter(Boolean);
}

function extractStructuredObjectArrayKeyField(
  value: StructuredDraftObject,
  fieldName: string,
  keyName: string,
): string[] {
  const record = asStructuredRecord(value);
  const candidate = record[fieldName];
  if (!Array.isArray(candidate)) {
    return [];
  }
  return candidate
    .map((item) => {
      if (!item || typeof item !== "object" || Array.isArray(item)) {
        return "";
      }
      const raw = (item as Record<string, unknown>)[keyName];
      return typeof raw === "string" ? raw.trim() : "";
    })
    .filter(Boolean);
}

function updateStructuredDraftStringArrayField(
  value: StructuredDraftObject,
  fieldName: string,
  linesText: string,
): StructuredDraftObject {
  const record = asStructuredRecord(value);
  const items = linesText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (items.length > 0) {
    record[fieldName] = items;
  } else {
    delete record[fieldName];
  }
  return Object.keys(record).length > 0 ? record : undefined;
}

function updateStructuredDraftObjectArrayKeyField(
  value: StructuredDraftObject,
  fieldName: string,
  keyName: string,
  linesText: string,
): StructuredDraftObject {
  const record = asStructuredRecord(value);
  const existingItems = Array.isArray(record[fieldName]) ? record[fieldName] : [];
  const items = linesText
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line, index) => {
      const existing =
        existingItems[index] && typeof existingItems[index] === "object" && !Array.isArray(existingItems[index])
          ? { ...(existingItems[index] as Record<string, unknown>) }
          : {};
      existing[keyName] = line;
      return existing;
    });
  if (items.length > 0) {
    record[fieldName] = items;
  } else {
    delete record[fieldName];
  }
  return Object.keys(record).length > 0 ? record : undefined;
}

type StructuredJsonDraftEditorProps = {
  label: string;
  description: string;
  value: StructuredDraftObject;
  placeholder?: string;
  rows?: number;
  onChange: (value: StructuredDraftObject) => void;
};

function StructuredJsonDraftEditor({
  label,
  description,
  value,
  placeholder,
  rows = 12,
  onChange,
}: StructuredJsonDraftEditorProps) {
  const [text, setText] = useState(() => structuredDraftToEditorText(value));
  const [error, setError] = useState<string | null>(null);
  const stateBadge = value === undefined ? "继承/不传" : value === null ? "显式清空" : "对象草稿";

  useEffect(() => {
    setText(structuredDraftToEditorText(value));
    setError(null);
  }, [value]);

  return (
    <Card className="border-dashed">
      <CardHeader className="space-y-1 py-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-sm">{label}</CardTitle>
          <Badge variant="secondary" className="text-[11px]">
            {stateBadge}
          </Badge>
        </div>
        <p className="text-xs leading-5 text-muted-foreground">{description}</p>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              setText("");
              setError(null);
              onChange(undefined);
            }}
          >
            设为继承
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              setText("null");
              setError(null);
              onChange(null);
            }}
          >
            设为 null
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => {
              const parsed = parseStructuredDraftText(text);
              if (!parsed.ok) {
                setError(parsed.error);
                return;
              }
              const formatted = structuredDraftToEditorText(parsed.value);
              setText(formatted);
              setError(null);
              onChange(parsed.value);
            }}
          >
            格式化 JSON
          </Button>
        </div>
        <Textarea
          className="resize-y font-mono text-sm"
          rows={rows}
          value={text}
          placeholder={placeholder}
          onChange={(event) => {
            const nextText = event.target.value;
            setText(nextText);
            const parsed = parseStructuredDraftText(nextText);
            if (!parsed.ok) {
              setError(parsed.error);
              return;
            }
            setError(null);
            onChange(parsed.value);
          }}
        />
        <p className="text-[11px] leading-5 text-muted-foreground">
          空白表示本次保存不传该字段；输入 <code>null</code> 表示显式清空；其余内容必须是 JSON 对象。
        </p>
        {error ? (
          <p className="text-xs text-danger-fg">{error}</p>
        ) : (
          <p className="text-xs text-success-fg">JSON 有效，已同步到当前草稿。</p>
        )}
      </CardContent>
    </Card>
  );
}

/* ─── Structured Item List Editor ─── */

type FieldDef = { key: string; label: string; placeholder?: string; type?: "text" | "textarea"; required?: boolean };

type StructuredItemListEditorProps = {
  items: Record<string, unknown>[];
  onChange: (items: Record<string, unknown>[]) => void;
  fieldDefs: FieldDef[];
  itemLabel: string;
  testIdPrefix?: string;
  inheritedItems?: Record<string, unknown>[];
};

function StructuredItemListEditor({ items, onChange, fieldDefs, itemLabel, testIdPrefix, inheritedItems }: StructuredItemListEditorProps) {
  const [expandedIndex, setExpandedIndex] = useState<number | null>(null);

  // ─── Phase A: per-item diff computation ───
  const identityKey = fieldDefs[0]?.key ?? "id";

  function getItemDiffStatus(item: Record<string, unknown>): "new" | "modified" | "unchanged" | null {
    if (!inheritedItems || inheritedItems.length === 0) return null;
    const itemId = String(item[identityKey] ?? "");
    if (!itemId) return "new";
    const matchedInherited = inheritedItems.find(inh => String(inh[identityKey] ?? "") === itemId);
    if (!matchedInherited) return "new";
    const changed = fieldDefs.some(fd => {
      const a = String(item[fd.key] ?? "");
      const b = String(matchedInherited[fd.key] ?? "");
      return a !== b;
    });
    return changed ? "modified" : "unchanged";
  }

  const deletedInheritedIds = useMemo(() => {
    if (!inheritedItems) return [];
    const currentIds = new Set(items.map(item => String(item[identityKey] ?? "")));
    return inheritedItems
      .filter(inh => {
        const inhId = String(inh[identityKey] ?? "");
        return inhId && !currentIds.has(inhId);
      })
      .map(inh => String(inh[identityKey] ?? ""));
  }, [items, inheritedItems, identityKey]);

  const summaryForItem = (item: Record<string, unknown>) => {
    const parts = fieldDefs
      .slice(0, 3)
      .map((fd) => {
        const v = item[fd.key];
        return typeof v === "string" && v.trim() ? v.trim() : "";
      })
      .filter(Boolean);
    return parts.length > 0 ? parts.join(" / ") : "(空)";
  };

  const handleFieldChange = (index: number, key: string, value: string) => {
    const next = items.map((item, i) => {
      if (i !== index) return item;
      const updated = { ...item };
      const trimmed = value.trim();
      if (trimmed) {
        updated[key] = trimmed;
      } else {
        delete updated[key];
      }
      return updated;
    });
    onChange(next);
  };

  const handleAdd = () => {
    const newItem: Record<string, unknown> = {};
    fieldDefs.forEach((fd) => { newItem[fd.key] = ""; });
    onChange([...items, newItem]);
    setExpandedIndex(items.length);
  };

  const handleRemove = (index: number) => {
    if (!window.confirm(`确定删除第 ${index + 1} 项吗？`)) return;
    const next = items.filter((_, i) => i !== index);
    onChange(next);
    if (expandedIndex === index) setExpandedIndex(null);
    else if (expandedIndex !== null && expandedIndex > index) setExpandedIndex(expandedIndex - 1);
  };

  const handleMoveUp = (index: number) => {
    if (index === 0) return;
    const next = [...items];
    [next[index - 1], next[index]] = [next[index], next[index - 1]];
    onChange(next);
    if (expandedIndex === index) setExpandedIndex(index - 1);
    else if (expandedIndex === index - 1) setExpandedIndex(index);
  };

  const handleMoveDown = (index: number) => {
    if (index >= items.length - 1) return;
    const next = [...items];
    [next[index], next[index + 1]] = [next[index + 1], next[index]];
    onChange(next);
    if (expandedIndex === index) setExpandedIndex(index + 1);
    else if (expandedIndex === index + 1) setExpandedIndex(index);
  };

  const listTestId = `structured-list-${testIdPrefix || itemLabel}`;

  return (
    <div className="space-y-2" data-testid={listTestId}>
      {items.map((item, index) => {
        const isExpanded = expandedIndex === index;
        return (
          <div key={index} className="rounded-lg border border-border/70 bg-muted/20" data-testid={`structured-list-item-${index}`}>
            <div
              className="flex cursor-pointer items-center gap-2 px-3 py-2"
              onClick={() => setExpandedIndex(isExpanded ? null : index)}
            >
              <ChevronRight className={`h-3.5 w-3.5 shrink-0 text-muted-foreground transition-transform ${isExpanded ? "rotate-90" : ""}`} />
              <span className="min-w-0 flex-1 truncate text-xs font-medium text-foreground">
                {itemLabel} {index + 1}: {summaryForItem(item)}
              </span>
              {(() => {
                const diffStatus = getItemDiffStatus(item);
                if (diffStatus === "new") return <Badge variant="default" className="shrink-0 text-[9px] bg-blue-100 text-blue-700 dark:bg-blue-900 dark:text-blue-300">新增</Badge>;
                if (diffStatus === "modified") return <Badge variant="default" className="shrink-0 text-[9px] bg-amber-100 text-amber-700 dark:bg-amber-900 dark:text-amber-300">已修改</Badge>;
                if (diffStatus === "unchanged") return <Badge variant="secondary" className="shrink-0 text-[9px] opacity-50">未变</Badge>;
                return null;
              })()}
              <div className="flex shrink-0 items-center gap-0.5" onClick={(e) => e.stopPropagation()}>
                <Button type="button" variant="ghost" size="sm" className="h-6 w-6 p-0" disabled={index === 0} onClick={() => handleMoveUp(index)}>
                  <ChevronUp className="h-3.5 w-3.5" />
                </Button>
                <Button type="button" variant="ghost" size="sm" className="h-6 w-6 p-0" disabled={index >= items.length - 1} onClick={() => handleMoveDown(index)}>
                  <ChevronDown className="h-3.5 w-3.5" />
                </Button>
                <Button type="button" variant="ghost" size="sm" className="h-6 w-6 p-0 text-destructive hover:text-destructive" data-testid={`structured-list-delete-${index}`} onClick={() => handleRemove(index)}>
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
            {isExpanded && (
              <div className="space-y-2 border-t border-border/50 px-3 py-2">
                {fieldDefs.map((fd) => {
                  const rawVal = item[fd.key];
                  const strVal = typeof rawVal === "string" ? rawVal : (rawVal != null ? String(rawVal) : "");
                  const fieldId = `${listTestId}-${index}-${fd.key}`;
                  return (
                    <div key={fd.key} className="space-y-1">
                      <Label htmlFor={fieldId} className="text-[11px] text-muted-foreground">{fd.label}</Label>
                      {fd.type === "textarea" ? (
                        <Textarea
                          id={fieldId}
                          rows={3}
                          className="text-xs"
                          value={strVal}
                          placeholder={fd.placeholder}
                          onChange={(e) => handleFieldChange(index, fd.key, e.target.value)}
                        />
                      ) : (
                        <Input
                          id={fieldId}
                          className="h-7 text-xs"
                          value={strVal}
                          placeholder={fd.placeholder}
                          onChange={(e) => handleFieldChange(index, fd.key, e.target.value)}
                        />
                      )}
                      {fd.required && !strVal.trim() && (
                        <span className="text-[10px] text-destructive">必填</span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        );
      })}
      {deletedInheritedIds.length > 0 && (
        <div className="mt-1 rounded-lg border border-dashed border-destructive/30 bg-destructive/5 px-3 py-2">
          <span className="text-[10px] text-destructive">本次保存将删除: {deletedInheritedIds.join(", ")}</span>
        </div>
      )}
      <Button type="button" variant="outline" size="sm" className="w-full" data-testid="structured-list-add-button" onClick={handleAdd}>
        <Plus className="mr-1.5 h-3.5 w-3.5" />
        添加{itemLabel}
      </Button>
    </div>
  );
}

export function PlatformAuthoringPanel({
  sectionSchema,
  factsContract,
  reportTemplate,
  authoringMeta,
  inheritedValues,
  onSectionSchemaChange,
  onFactsContractChange,
  onReportTemplateChange,
  onAuthoringMetaChange,
}: PlatformAuthoringPanelProps) {
  const summaryItems = useMemo(
    () => [
      {
        label: "文书切分",
        value: formatStructuredDraftSummary(sectionSchema ?? undefined, ["sections", "batches"]),
      },
      {
        label: "事实契约",
        value: formatStructuredDraftSummary(factsContract ?? undefined, ["required_facts", "fact_groups", "outputs"]),
      },
      {
        label: "报告模板",
        value: formatStructuredDraftSummary(reportTemplate ?? undefined, ["sections", "blocks"]),
      },
      {
        label: "创作元信息",
        value: formatStructuredDraftSummary(authoringMeta ?? undefined, ["warnings", "todos", "checkpoints"]),
      },
    ],
    [authoringMeta, factsContract, reportTemplate, sectionSchema],
  );

  const validationCards = useMemo(
    () => [
      inspectAuthoringDraft("文书切分", "section_schema", sectionSchema),
      inspectAuthoringDraft("事实契约", "facts_contract", factsContract),
      inspectAuthoringDraft("报告模板", "report_template", reportTemplate),
      inspectAuthoringDraft("创作元信息", "authoring_meta", authoringMeta),
    ],
    [authoringMeta, factsContract, reportTemplate, sectionSchema],
  );

  const carryForwardCards = useMemo(
    () => [
      inspectCarryForwardDraft("文书切分", sectionSchema, inheritedValues?.sectionSchema, ["sections", "batches"]),
      inspectCarryForwardDraft("事实契约", factsContract, inheritedValues?.factsContract, ["required_facts", "fact_groups", "outputs"]),
      inspectCarryForwardDraft("报告模板", reportTemplate, inheritedValues?.reportTemplate, ["sections", "blocks"]),
      inspectCarryForwardDraft("创作元信息", authoringMeta, inheritedValues?.authoringMeta, ["warnings", "todos", "checkpoints"]),
    ],
    [authoringMeta, factsContract, inheritedValues?.authoringMeta, inheritedValues?.factsContract, inheritedValues?.reportTemplate, inheritedValues?.sectionSchema, reportTemplate, sectionSchema],
  );

  const inheritedSummaryItems = useMemo(() => [
    { label: "文书切分", value: formatStructuredDraftSummary(inheritedValues?.sectionSchema ?? undefined, ["sections", "batches"]) },
    { label: "事实契约", value: formatStructuredDraftSummary(inheritedValues?.factsContract ?? undefined, ["required_facts", "fact_groups", "outputs"]) },
    { label: "报告模板", value: formatStructuredDraftSummary(inheritedValues?.reportTemplate ?? undefined, ["sections", "blocks"]) },
    { label: "创作元信息", value: formatStructuredDraftSummary(inheritedValues?.authoringMeta ?? undefined, ["warnings", "todos", "checkpoints"]) },
  ], [inheritedValues]);

  const factsContractPreview = useMemo(() => buildFactsContractPreview(factsContract), [factsContract]);
  const reportTemplatePreview = useMemo(() => buildReportTemplatePreview(reportTemplate), [reportTemplate]);
  const sectionSchemaId = useMemo(
    () => (sectionSchema && typeof sectionSchema?.schema_id === "string" ? sectionSchema.schema_id : ""),
    [sectionSchema],
  );
  const factsContractId = useMemo(
    () => (factsContract && typeof factsContract?.contract_id === "string" ? factsContract.contract_id : ""),
    [factsContract],
  );
  const reportTemplateId = useMemo(
    () => (reportTemplate && typeof reportTemplate?.template_id === "string" ? reportTemplate.template_id : ""),
    [reportTemplate],
  );
  const reportTitle = useMemo(() => {
    if (!reportTemplate || reportTemplate === null) {
      return "";
    }
    const header =
      reportTemplate.header && typeof reportTemplate.header === "object" && !Array.isArray(reportTemplate.header)
        ? (reportTemplate.header as Record<string, unknown>)
        : null;
    return header && typeof header.title === "string"
      ? header.title
      : "";
  }, [reportTemplate]);
  const reportFooterNote = useMemo(
    () => (reportTemplate && typeof reportTemplate?.footer_note === "string" ? reportTemplate.footer_note : ""),
    [reportTemplate],
  );
  const sectionSchemaCodes = useMemo(
    () => extractStructuredObjectArrayKeyField(sectionSchema, "sections", "code").join("\n"),
    [sectionSchema],
  );
  const factsRequiredFacts = useMemo(
    () => extractStructuredStringArrayField(factsContract, "required_facts").join("\n"),
    [factsContract],
  );
  const reportTemplateSectionKeys = useMemo(
    () => extractStructuredObjectArrayKeyField(reportTemplate, "sections", "key").join("\n"),
    [reportTemplate],
  );
  const authoringCheckpoints = useMemo(
    () => extractStructuredStringArrayField(authoringMeta, "checkpoints").join("\n"),
    [authoringMeta],
  );
  const authoringMetaPresetRefs = useMemo(() => extractAuthoringMetaPresetRefs(authoringMeta), [authoringMeta]);
  const authoringMetaPresetBundleId = useMemo(
    () => extractAuthoringMetaStringField(authoringMeta, "preset_bundle_id"),
    [authoringMeta],
  );
  const authoringMetaCompatMode = useMemo(
    () => extractAuthoringMetaStringField(authoringMeta, "compat_mode"),
    [authoringMeta],
  );

  // ─── Structured array items for StructuredItemListEditor ───
  const sectionSchemaItems = useMemo<Record<string, unknown>[]>(() => {
    if (!sectionSchema || sectionSchema === null) return [];
    const arr = (sectionSchema as Record<string, unknown>).sections;
    return Array.isArray(arr) ? arr.filter((item) => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [sectionSchema]);

  const factsContractOutputItems = useMemo<Record<string, unknown>[]>(() => {
    if (!factsContract || factsContract === null) return [];
    const arr = (factsContract as Record<string, unknown>).outputs;
    return Array.isArray(arr) ? arr.filter((item) => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [factsContract]);

  const reportTemplateSectionItems = useMemo<Record<string, unknown>[]>(() => {
    if (!reportTemplate || reportTemplate === null) return [];
    const arr = (reportTemplate as Record<string, unknown>).sections;
    return Array.isArray(arr) ? arr.filter((item) => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [reportTemplate]);

  const handleSectionSchemaItemsChange = useCallback((items: Record<string, unknown>[]) => {
    const current = asStructuredRecord(sectionSchema);
    current.sections = items;
    onSectionSchemaChange(Object.keys(current).length > 0 ? current : undefined);
  }, [sectionSchema, onSectionSchemaChange]);

  const handleFactsContractOutputsChange = useCallback((items: Record<string, unknown>[]) => {
    const current = asStructuredRecord(factsContract);
    current.outputs = items;
    onFactsContractChange(Object.keys(current).length > 0 ? current : undefined);
  }, [factsContract, onFactsContractChange]);

  const handleReportTemplateSectionsChange = useCallback((items: Record<string, unknown>[]) => {
    const current = asStructuredRecord(reportTemplate);
    current.sections = items;
    onReportTemplateChange(Object.keys(current).length > 0 ? current : undefined);
  }, [reportTemplate, onReportTemplateChange]);

  const sectionResultContractRequiredKeys = useMemo(() => {
    if (!factsContract || factsContract === null) return "";
    const src = (factsContract as Record<string, unknown>).section_result_contract;
    if (!src || typeof src !== "object") return "";
    const keys = (src as Record<string, unknown>).required_keys;
    return Array.isArray(keys) ? keys.filter(k => typeof k === "string").join("\n") : "";
  }, [factsContract]);

  const sectionResultContractFailItemRequiredKeys = useMemo(() => {
    if (!factsContract || factsContract === null) return "";
    const src = (factsContract as Record<string, unknown>).section_result_contract;
    if (!src || typeof src !== "object") return "";
    const keys = (src as Record<string, unknown>).fail_item_required_keys;
    return Array.isArray(keys) ? keys.filter(k => typeof k === "string").join("\n") : "";
  }, [factsContract]);

  // ─── Phase A: inherited item arrays for diff comparison ───
  const inheritedSectionSchemaItems = useMemo<Record<string, unknown>[]>(() => {
    const src = inheritedValues?.sectionSchema;
    if (!src || src === null) return [];
    const arr = (src as Record<string, unknown>).sections;
    return Array.isArray(arr) ? arr.filter(item => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [inheritedValues?.sectionSchema]);

  const inheritedFactsContractOutputItems = useMemo<Record<string, unknown>[]>(() => {
    const src = inheritedValues?.factsContract;
    if (!src || src === null) return [];
    const arr = (src as Record<string, unknown>).outputs;
    return Array.isArray(arr) ? arr.filter(item => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [inheritedValues?.factsContract]);

  const inheritedReportTemplateSectionItems = useMemo<Record<string, unknown>[]>(() => {
    const src = inheritedValues?.reportTemplate;
    if (!src || src === null) return [];
    const arr = (src as Record<string, unknown>).sections;
    return Array.isArray(arr) ? arr.filter(item => item && typeof item === "object") as Record<string, unknown>[] : [];
  }, [inheritedValues?.reportTemplate]);

  // ─── Phase A: inherited authoring_meta fields for diff ───
  const inheritedCheckpoints = useMemo(() => {
    const src = inheritedValues?.authoringMeta;
    if (!src || src === null) return [];
    return extractStructuredStringArrayField(src, "checkpoints");
  }, [inheritedValues?.authoringMeta]);

  const inheritedPresetRefs = useMemo(
    () => extractAuthoringMetaPresetRefs(inheritedValues?.authoringMeta),
    [inheritedValues?.authoringMeta],
  );

  // ─── Phase B: pre-save validation ───
  const preSaveWarnings = useMemo(() => {
    const warnings: string[] = [];
    sectionSchemaItems.forEach((item, i) => {
      if (!String(item.code ?? "").trim()) warnings.push(`Section #${i + 1}: code 为空`);
    });
    factsContractOutputItems.forEach((item, i) => {
      if (!String(item.checklist_category ?? "").trim()) warnings.push(`Output #${i + 1}: checklist_category 为空`);
    });
    reportTemplateSectionItems.forEach((item, i) => {
      if (!String(item.key ?? "").trim()) warnings.push(`Report Section #${i + 1}: key 为空`);
    });
    return warnings;
  }, [sectionSchemaItems, factsContractOutputItems, reportTemplateSectionItems]);

  const changeSummaryLines = useMemo(() => {
    const lines: string[] = [];
    const describe = (label: string, draft: StructuredDraftObject) => {
      if (draft === undefined) lines.push(`${label}: 继承（不传）`);
      else if (draft === null) lines.push(`${label}: 显式清空`);
      else lines.push(`${label}: 覆盖`);
    };
    describe("文书切分", sectionSchema);
    describe("事实契约", factsContract);
    describe("报告模板", reportTemplate);
    describe("创作元信息", authoringMeta);
    const addCountDiff = (label: string, current: unknown[], inherited: unknown[]) => {
      const diff = current.length - inherited.length;
      if (diff > 0) lines.push(`${label}: +${diff} 项`);
      else if (diff < 0) lines.push(`${label}: ${diff} 项`);
    };
    addCountDiff("sections", sectionSchemaItems, inheritedSectionSchemaItems);
    addCountDiff("outputs", factsContractOutputItems, inheritedFactsContractOutputItems);
    addCountDiff("report sections", reportTemplateSectionItems, inheritedReportTemplateSectionItems);
    return lines;
  }, [sectionSchema, factsContract, reportTemplate, authoringMeta, sectionSchemaItems, factsContractOutputItems, reportTemplateSectionItems, inheritedSectionSchemaItems, inheritedFactsContractOutputItems, inheritedReportTemplateSectionItems]);

  const handleSectionResultContractKeysChange = useCallback((fieldName: string, text: string) => {
    const current = asStructuredRecord(factsContract);
    const src = current.section_result_contract && typeof current.section_result_contract === "object"
      ? { ...(current.section_result_contract as Record<string, unknown>) }
      : {};
    const items = text.split(/\r?\n/).map(l => l.trim()).filter(Boolean);
    if (items.length > 0) { src[fieldName] = items; } else { delete src[fieldName]; }
    if (Object.keys(src).length > 0) { current.section_result_contract = src; } else { delete current.section_result_contract; }
    onFactsContractChange(Object.keys(current).length > 0 ? current : undefined);
  }, [factsContract, onFactsContractChange]);

  const [textModeExpanded, setTextModeExpanded] = useState(false);

  const handleResetAuthoringToInherited = () => {
    onSectionSchemaChange(undefined);
    onFactsContractChange(undefined);
    onReportTemplateChange(undefined);
    onAuthoringMetaChange(undefined);
    toast.success("已把四类平台草稿设为继承/不传");
  };

  const handleApplyChartQcPresetRefs = () => {
    const nextMeta = updateAuthoringMetaStringFieldDraft(authoringMeta, "preset_bundle_id", "chart_qc_inpatient_v1");
    let mergedMeta = nextMeta;
    (Object.keys(CHART_QC_DEFAULT_PRESET_REFS) as PresetRefField[]).forEach((fieldName) => {
      mergedMeta = updateAuthoringMetaPresetRefDraft(
        mergedMeta,
        fieldName,
        CHART_QC_DEFAULT_PRESET_REFS[fieldName],
      );
    });
    onAuthoringMetaChange(mergedMeta);
    toast.success("已把 chart_qc 默认 preset refs 写入 authoring_meta 草稿");
  };

  const handlePresetRefChange = (fieldName: PresetRefField, nextValue: string) => {
    onAuthoringMetaChange(updateAuthoringMetaPresetRefDraft(authoringMeta, fieldName, nextValue));
  };

  const handleAuthoringMetaStringFieldChange = (
    fieldName: "preset_bundle_id" | "compat_mode",
    nextValue: string,
  ) => {
    onAuthoringMetaChange(updateAuthoringMetaStringFieldDraft(authoringMeta, fieldName, nextValue));
  };

  const handleClearPresetRefs = () => {
    onAuthoringMetaChange(clearAuthoringMetaPresetRefsDraft(authoringMeta));
    toast.success("已清空 authoring_meta 里的 preset refs / preset_bundle_id");
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader className="py-3">
          <CardTitle className="text-sm">平台化真源编辑</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-sm text-muted-foreground">
          <p>这里直接编辑当前版本的四类 authoring 真源。保存时会作为独立字段进入新版本，不会再只靠透传。</p>
          <p>需要保留继承语义时可留空；需要显式清空时填 <code>null</code>；需要覆盖时填 JSON 对象。</p>
        </CardContent>
      </Card>

      <Card className="border-dashed">
        <CardHeader className="py-3">
          <CardTitle className="text-sm">当前草稿概览</CardTitle>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-2">
          {summaryItems.map((item, index) => (
            <div
              key={item.label}
              className="rounded-xl border border-border/70 bg-muted/30 px-3 py-3"
            >
              <div className="text-xs font-medium text-muted-foreground">{item.label}</div>
              <div className="mt-1 text-sm font-medium text-foreground">{item.value}</div>
              {inheritedSummaryItems[index]?.value !== item.value && (
                <div className="mt-0.5 text-[10px] text-blue-600 dark:text-blue-400">
                  已加载版本: {inheritedSummaryItems[index]?.value ?? "未配置"}
                </div>
              )}
            </div>
          ))}
        </CardContent>
      </Card>

      <div className="grid gap-4 xl:grid-cols-[1fr_1fr]">
        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">平台快速操作</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-wrap gap-2">
              <Button type="button" size="sm" variant="outline" onClick={handleResetAuthoringToInherited}>
                四类草稿全部设为继承
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={handleApplyChartQcPresetRefs}>
                写入 chart_qc 默认 preset refs
              </Button>
            </div>
            <div className="space-y-1">
              <p className="text-xs leading-5 text-muted-foreground">
                “四类草稿全部设为继承” 会把当前版本保存成不传这四个字段，适合回到 carry-forward / 平台兜底模式。
              </p>
              <p className="text-xs leading-5 text-muted-foreground">
                “写入 chart_qc 默认 preset refs” 只改 authoring_meta，不会强行覆盖你当前 section_schema / facts_contract / report_template 草稿。
              </p>
            </div>
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">结构校验</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            {validationCards.map((item) => (
              <div
                key={item.label}
                className="rounded-xl border border-border/70 bg-muted/30 px-3 py-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-sm font-medium text-foreground">{item.label}</div>
                  <Badge variant="secondary" className="text-[11px]">
                    {item.state}
                  </Badge>
                </div>
                <div className="mt-2 space-y-1">
                  {item.notes.map((note) => (
                    <p key={note} className="text-xs leading-5 text-muted-foreground">
                      {note}
                    </p>
                  ))}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Preset 引用编辑</CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 md:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="preset-bundle-id" className="text-xs font-medium text-muted-foreground">
                  Preset Bundle
                </Label>
                <Input
                  id="preset-bundle-id"
                  value={authoringMetaPresetBundleId}
                  onChange={(event) => handleAuthoringMetaStringFieldChange("preset_bundle_id", event.target.value)}
                  placeholder="chart_qc_inpatient_v1"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="preset-compat-mode" className="text-xs font-medium text-muted-foreground">
                  Compat Mode
                </Label>
                <Input
                  id="preset-compat-mode"
                  value={authoringMetaCompatMode}
                  onChange={(event) => handleAuthoringMetaStringFieldChange("compat_mode", event.target.value)}
                  placeholder="legacy_chart_qc_defaults"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="preset-section-schema-id" className="text-xs font-medium text-muted-foreground">
                  Section Schema Preset
                </Label>
                <Input
                  id="preset-section-schema-id"
                  value={authoringMetaPresetRefs.section_schema_id}
                  onChange={(event) => handlePresetRefChange("section_schema_id", event.target.value)}
                  placeholder="inpatient_cn_base_v1"
                />
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="preset-facts-contract-id" className="text-xs font-medium text-muted-foreground">
                  Facts Contract Preset
                </Label>
                <Input
                  id="preset-facts-contract-id"
                  value={authoringMetaPresetRefs.facts_contract_id}
                  onChange={(event) => handlePresetRefChange("facts_contract_id", event.target.value)}
                  placeholder="chart_qc_inpatient_v1"
                />
              </div>
              <div className="space-y-1.5 md:col-span-2">
                <Label htmlFor="preset-report-template-id" className="text-xs font-medium text-muted-foreground">
                  Report Template Preset
                </Label>
                <Input
                  id="preset-report-template-id"
                  value={authoringMetaPresetRefs.report_template_id}
                  onChange={(event) => handlePresetRefChange("report_template_id", event.target.value)}
                  placeholder="chart_qc_inpatient_v1"
                />
              </div>
            </div>
            <div className="flex flex-wrap gap-2">
              <Button type="button" size="sm" variant="outline" onClick={handleApplyChartQcPresetRefs}>
                回填 chart_qc 默认 preset
              </Button>
              <Button type="button" size="sm" variant="outline" onClick={handleClearPresetRefs}>
                清空 preset refs
              </Button>
            </div>
            <p className="text-xs leading-5 text-muted-foreground">
              这里直接编辑 <code>authoring_meta.preset_bundle_id / preset_refs / compat_mode</code>，不需要手写整段 JSON；下方 JSON 草稿仍然保留作精细覆盖入口。
            </p>
            {(inheritedPresetRefs.section_schema_id !== authoringMetaPresetRefs.section_schema_id ||
              inheritedPresetRefs.facts_contract_id !== authoringMetaPresetRefs.facts_contract_id ||
              inheritedPresetRefs.report_template_id !== authoringMetaPresetRefs.report_template_id) && (
              <p className="text-[10px] text-blue-600 dark:text-blue-400">
                Preset refs 与已加载版本不同
              </p>
            )}
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">保存语义 / Carry-forward</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            {carryForwardCards.map((item) => (
              <div
                key={item.label}
                className={`rounded-xl border border-border/70 bg-muted/30 px-3 py-3 ${carryForwardBorderClass(item.state)}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <div className="text-sm font-medium text-foreground">{item.label}</div>
                  <Badge variant="secondary" className="text-[11px]">
                    {item.state}
                  </Badge>
                </div>
                <div className="mt-2 space-y-1">
                  {item.notes.map((note) => (
                    <p key={note} className="text-xs leading-5 text-muted-foreground">
                      {note}
                    </p>
                  ))}
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-4 xl:grid-cols-[1fr_1fr]">
        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">常用结构字段</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="platform-section-schema-id">Section Schema ID</Label>
              <Input
                id="platform-section-schema-id"
                value={sectionSchemaId}
                placeholder="inpatient_cn_base_v1"
                onChange={(event) =>
                  onSectionSchemaChange(updateStructuredDraftStringField(sectionSchema, "schema_id", event.target.value))
                }
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-facts-contract-id">Facts Contract ID</Label>
              <Input
                id="platform-facts-contract-id"
                value={factsContractId}
                placeholder="chart_qc_inpatient_v1"
                onChange={(event) =>
                  onFactsContractChange(updateStructuredDraftStringField(factsContract, "contract_id", event.target.value))
                }
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-report-template-id">Report Template ID</Label>
              <Input
                id="platform-report-template-id"
                value={reportTemplateId}
                placeholder="chart_qc_inpatient_v1"
                onChange={(event) =>
                  onReportTemplateChange(updateStructuredDraftStringField(reportTemplate, "template_id", event.target.value))
                }
              />
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-report-title">Report Title</Label>
              <Input
                id="platform-report-title"
                value={reportTitle}
                placeholder="病历质控审核报告"
                onChange={(event) =>
                  onReportTemplateChange(updateReportTemplateHeaderField(reportTemplate, "title", event.target.value))
                }
              />
            </div>
            <div className="space-y-2 md:col-span-2">
              <Label htmlFor="platform-report-footer">Footer Note</Label>
              <Textarea
                id="platform-report-footer"
                rows={3}
                value={reportFooterNote}
                placeholder="用于报告尾注、人工复核提示或免责声明。"
                onChange={(event) =>
                  onReportTemplateChange(updateStructuredDraftStringField(reportTemplate, "footer_note", event.target.value))
                }
              />
            </div>
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Section Schema - sections[]</CardTitle>
            <p className="text-xs text-muted-foreground">管理文书切分方案的 sections 数组，每项可编辑多个字段。</p>
          </CardHeader>
          <CardContent>
            <StructuredItemListEditor
              items={sectionSchemaItems}
              onChange={handleSectionSchemaItemsChange}
              itemLabel="Section"
              testIdPrefix="schema-section"
              inheritedItems={inheritedSectionSchemaItems}
              fieldDefs={[
                { key: "code", label: "code", placeholder: "admission_note", required: true },
                { key: "title", label: "title", placeholder: "入院记录" },
                { key: "section_type", label: "section_type", placeholder: "narrative" },
                { key: "checklist_category", label: "checklist_category", placeholder: "admission" },
                { key: "scan_pattern", label: "scan_pattern", placeholder: "入院记录|入院病历" },
                { key: "merge_strategy", label: "merge_strategy", placeholder: "concat" },
                { key: "batch_key", label: "batch_key", placeholder: "batch_1" },
                { key: "required", label: "required", placeholder: "true/false" },
              ]}
            />
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Facts Contract - outputs[]</CardTitle>
            <p className="text-xs text-muted-foreground">管理事实契约的 outputs 数组，定义输出批次。</p>
          </CardHeader>
          <CardContent>
            <StructuredItemListEditor
              items={factsContractOutputItems}
              onChange={handleFactsContractOutputsChange}
              itemLabel="Output"
              testIdPrefix="contract-output"
              inheritedItems={inheritedFactsContractOutputItems}
              fieldDefs={[
                { key: "checklist_category", label: "checklist_category", placeholder: "admission", required: true },
                { key: "result_file_key", label: "result_file_key", placeholder: "admission" },
                { key: "section_type", label: "section_type", placeholder: "narrative" },
                { key: "batch_name", label: "batch_name", placeholder: "入院批次" },
                { key: "result_file_pattern", label: "result_file_pattern", placeholder: "result_{key}.json" },
              ]}
            />
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Facts Contract - section_result_contract</CardTitle>
            <p className="text-xs text-muted-foreground">定义 section 级结果契约的必填键，每行一个键名。</p>
          </CardHeader>
          <CardContent className="grid gap-3 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="platform-src-required-keys">required_keys</Label>
              <Textarea
                id="platform-src-required-keys"
                rows={4}
                value={sectionResultContractRequiredKeys}
                placeholder={"status\nsummary\nfindings"}
                onChange={(e) => handleSectionResultContractKeysChange("required_keys", e.target.value)}
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个键名，写回 `section_result_contract.required_keys`。</p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-src-fail-item-keys">fail_item_required_keys</Label>
              <Textarea
                id="platform-src-fail-item-keys"
                rows={4}
                value={sectionResultContractFailItemRequiredKeys}
                placeholder={"rule_code\nevidence\nrisk_level"}
                onChange={(e) => handleSectionResultContractKeysChange("fail_item_required_keys", e.target.value)}
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个键名，写回 `section_result_contract.fail_item_required_keys`。</p>
            </div>
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">Report Template - sections[]</CardTitle>
            <p className="text-xs text-muted-foreground">管理报告模板的 sections 数组，定义报告结构。</p>
          </CardHeader>
          <CardContent>
            <StructuredItemListEditor
              items={reportTemplateSectionItems}
              onChange={handleReportTemplateSectionsChange}
              itemLabel="Section"
              testIdPrefix="report-section"
              inheritedItems={inheritedReportTemplateSectionItems}
              fieldDefs={[
                { key: "key", label: "key", placeholder: "findings", required: true },
                { key: "title", label: "title", placeholder: "问题发现" },
                { key: "label", label: "label", placeholder: "问题发现列表" },
                { key: "severity_filter", label: "severity_filter", placeholder: "high,medium" },
                { key: "order", label: "order", placeholder: "1, 2, 3..." },
                { key: "empty_state_text", label: "empty_state_text", placeholder: "暂无内容" },
              ]}
            />
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader
            className="cursor-pointer py-3"
            onClick={() => setTextModeExpanded((prev) => !prev)}
          >
            <div className="flex items-center gap-2">
              <ChevronRight className={`h-3.5 w-3.5 text-muted-foreground transition-transform ${textModeExpanded ? "rotate-90" : ""}`} />
              <CardTitle className="text-sm">快捷列表编辑（文本模式）</CardTitle>
            </div>
          </CardHeader>
          {textModeExpanded && (
          <CardContent className="grid gap-3 md:grid-cols-2">
            <div className="space-y-2">
              <Label htmlFor="platform-section-codes">Section Codes</Label>
              <Textarea
                id="platform-section-codes"
                rows={5}
                value={sectionSchemaCodes}
                placeholder={"admission_note\ndischarge_note"}
                onChange={(event) =>
                  onSectionSchemaChange(
                    updateStructuredDraftObjectArrayKeyField(sectionSchema, "sections", "code", event.target.value),
                  )
                }
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个 section code，会写回 `section_schema.sections[].code`。</p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-required-facts">Required Facts</Label>
              <Textarea
                id="platform-required-facts"
                rows={5}
                value={factsRequiredFacts}
                placeholder={"chief_complaint\nmedication_names"}
                onChange={(event) =>
                  onFactsContractChange(
                    updateStructuredDraftStringArrayField(factsContract, "required_facts", event.target.value),
                  )
                }
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个 fact id，会写回 `facts_contract.required_facts`。</p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-report-section-keys">Report Section Keys</Label>
              <Textarea
                id="platform-report-section-keys"
                rows={5}
                value={reportTemplateSectionKeys}
                placeholder={"summary\nfindings\nactions"}
                onChange={(event) =>
                  onReportTemplateChange(
                    updateStructuredDraftObjectArrayKeyField(reportTemplate, "sections", "key", event.target.value),
                  )
                }
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个 section key，会写回 `report_template.sections[].key`。</p>
            </div>
            <div className="space-y-2">
              <Label htmlFor="platform-checkpoints">Checkpoints</Label>
              <Textarea
                id="platform-checkpoints"
                rows={5}
                value={authoringCheckpoints}
                placeholder={"schema-reviewed\ncitations-checked"}
                onChange={(event) =>
                  onAuthoringMetaChange(
                    updateStructuredDraftStringArrayField(authoringMeta, "checkpoints", event.target.value),
                  )
                }
              />
              <p className="text-[11px] leading-5 text-muted-foreground">每行一个 checkpoint，会写回 `authoring_meta.checkpoints`。</p>
              {inheritedCheckpoints.length > 0 && authoringCheckpoints !== inheritedCheckpoints.join("\n") && (
                <p className="text-[10px] text-blue-600 dark:text-blue-400">已加载版本: {inheritedCheckpoints.length} 项</p>
              )}
            </div>
          </CardContent>
          )}
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">结果契约预览</CardTitle>
          </CardHeader>
          <CardContent>
            <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-border/70 bg-muted/30 p-3 font-mono text-xs leading-6 text-foreground">
              {factsContractPreview}
            </pre>
          </CardContent>
        </Card>

        <Card className="border-dashed">
          <CardHeader className="py-3">
            <CardTitle className="text-sm">报告模板预览</CardTitle>
          </CardHeader>
          <CardContent>
            <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-border/70 bg-muted/30 p-3 font-mono text-xs leading-6 text-foreground">
              {reportTemplatePreview}
            </pre>
          </CardContent>
        </Card>
      </div>

      <Card className="border-dashed border-blue-200 dark:border-blue-800 bg-blue-50/30 dark:bg-blue-950/20">
        <CardHeader className="py-3">
          <CardTitle className="text-sm">保存前检查</CardTitle>
        </CardHeader>
        <CardContent className="space-y-2 text-xs">
          {preSaveWarnings.length > 0 ? (
            <div className="space-y-1">
              {preSaveWarnings.map((w, i) => (
                <div key={i} className="flex items-start gap-1.5 text-amber-600 dark:text-amber-400">
                  <span className="shrink-0">&#x26A0;</span>
                  <span>{w}</span>
                </div>
              ))}
            </div>
          ) : (
            <p className="text-emerald-600 dark:text-emerald-400">所有检查通过，可以保存。</p>
          )}
          <div className="space-y-0.5 text-muted-foreground">
            {changeSummaryLines.map((line, i) => (
              <p key={i}>{line}</p>
            ))}
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4">
        <StructuredJsonDraftEditor
          label="文书切分方案"
          description="定义 section 识别、合并、分批和 checklist 分类规则。"
          value={sectionSchema}
          placeholder='{"schema_id":"inpatient_cn_base_v1","sections":[...]}'
          onChange={onSectionSchemaChange}
        />
        <StructuredJsonDraftEditor
          label="事实契约"
          description="定义必须产出的事实、分组和 section result contract。"
          value={factsContract}
          placeholder='{"contract_id":"chart_qc_inpatient_v1","required_facts":[...]}'
          onChange={onFactsContractChange}
        />
        <StructuredJsonDraftEditor
          label="报告模板"
          description="定义报告 header、sections、severity 规则和 footer。"
          value={reportTemplate}
          placeholder='{"template_id":"chart_qc_inpatient_v1","sections":[...]}'
          onChange={onReportTemplateChange}
        />
        <StructuredJsonDraftEditor
          label="创作元信息"
          description="用于 preset refs、检查点和作者侧的补充元数据。"
          value={authoringMeta}
          placeholder='{"preset_refs":{"section_schema_id":"inpatient_cn_base_v1"}}'
          onChange={onAuthoringMetaChange}
        />
      </div>
    </div>
  );
}
