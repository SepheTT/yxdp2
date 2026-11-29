import { useState } from "react";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { LibraryMaterialPicker } from "@/components/skill-editor/LibraryMaterialPicker";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { canQueryDocument } from "@/lib/document-availability";
import { getLibraryFile, type AbilityAuthoringFormInput, type AuthoringWorkspace, type WorkspaceUpdate } from "@/lib/api";
import { WritingWorkspaceComparison } from "./WritingWorkspaceComparison";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";

type Shape = {
  kind: "row" | "sections";
  fields?: {key: string; label: string; type: "cited_text"}[];
  sections?: {key: string; title: string; cited: true}[];
};
type DraftDetails = {
  policy?: "fixed" | "per_run";
  suggestion?: { source?: string; source_quote?: string; granularity?: string };
  suggested_shape?: Shape;
  sections?: Record<string, string>;
};

function details(workspace?: AuthoringWorkspace): DraftDetails {
  return (workspace?.adapter_view || {}) as DraftDetails;
}

function readShape(shape: WorkspaceUpdate["shape"]): Shape {
  return (shape || {kind: "row", fields: [{key: "field_1", label: "", type: "cited_text"}]}) as Shape;
}

function shapeReady(shape: WorkspaceUpdate["shape"]) {
  const s = readShape(shape);
  const names = s.kind === "row" ? s.fields?.map(f => f.label.trim()) : s.sections?.map(f => f.title.trim());
  return !!names?.length && names.every(Boolean) && new Set(names).size === names.length;
}

function Configuration({ draft, shape, setShape, material, disabled, locked, action }: WorkspaceConfigurationProps) {
  const [error, setError] = useState("");
  const data = details(draft.workspace);
  const parts = data.suggestion?.granularity === "parts_then_merge";
  const knownSource = data.policy === "per_run" && data.suggestion?.source === "per_run" && data.suggestion.source_quote;
  const value = readShape(shape);
  const fields = value.kind === "row" ? value.fields || [] : value.sections || [];
  const selectShape = (kind: Shape["kind"]) => setShape(kind === "row" ? readShape(null) :
    { kind, sections: [{key: "body", title: "正文", cited: true}] });
  async function choose(policy: "fixed" | "per_run") {
    setError("");
    try { await action("confirm_document_input", { policy }); }
    catch { setError("暂时没能确认资料用途，请重试。"); }
  }

  return <>
    {!parts && (knownSource || data.sections?.input) && <p className="text-sm">
      <span className="font-medium">主资料要求</span>　{knownSource || data.sections?.input}
    </p>}
    {!parts && material && !knownSource && <fieldset className="space-y-2" disabled={disabled || locked}>
      <legend className="font-medium">这份文件是本次要处理的主资料吗？</legend>
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant={data.policy === "per_run" ? "default" : "outline"}
          onClick={() => void choose("per_run")}>是，每次运行提供一份</Button>
        <Button type="button" variant={data.policy === "fixed" ? "default" : "outline"}
          onClick={() => void choose("fixed")}>是，固定使用已选资料</Button>
      </div>
      {error && <p role="alert">{error}</p>}
    </fieldset>}
    {!parts && <fieldset className="space-y-2" disabled={disabled || locked}>
      <legend className="font-medium">结果怎么交付</legend>
      {data.sections?.output && <p className="text-sm">{data.sections.output}</p>}
      <label className="text-sm">交付形式 <select aria-label="交付形式" value={value.kind}
        className="ml-2 rounded border p-1" onChange={event => selectShape(event.target.value as Shape["kind"])}>
        <option value="row">表格</option>
        <option value="sections">正文或小标题</option>
      </select></label>
      {fields.map((field, index) => <div key={field.key} className="flex gap-2">
        <Input aria-label={`${value.kind === "row" ? "栏目" : "小标题"} ${index + 1}`}
          placeholder={value.kind === "row" ? "填写栏目名称" : "填写小标题"}
          maxLength={40} value={"label" in field ? field.label : field.title} onChange={event => {
            const text = event.target.value;
            setShape(value.kind === "row" ? {...value, fields: value.fields!.map((item, i) => i === index ? {...item, label: text} : item)}
              : {...value, sections: value.sections!.map((item, i) => i === index ? {...item, title: text} : item)});
          }}/>
        {fields.length > 1 && <Button type="button" variant="ghost" onClick={() => setShape(value.kind === "row"
          ? {...value, fields: value.fields!.filter(item => item.key !== field.key)}
          : {...value, sections: value.sections!.filter(item => item.key !== field.key)})}>移除</Button>}
      </div>)}
      <Button type="button" variant="outline" disabled={fields.length >= 20} onClick={() => {
        const key = "part_" + crypto.randomUUID().replace(/-/g, "");
        setShape(value.kind === "row" ? {...value, fields: [...value.fields!, {key, label: "", type: "cited_text"}]}
          : {...value, sections: [...value.sections!, {key, title: "", cited: true}]});
      }}>{value.kind === "row" ? "添加栏目" : "添加小标题"}</Button>
    </fieldset>}
  </>;
}

export const documentWorkspaceUi: WorkspaceUi = {
  materialName: "主资料",
  noResult: "本次没有可查看的内容。可以更换原件后再试。",
  markPlaceholder: "例：规格一栏请保留原文单位和括号。",
  requireResultUnits: true,
  step: () => "materials",
  editableShape: workspace => readShape(workspace?.shape || details(workspace).suggested_shape),
  savedShape: shape => shapeReady(shape) ? shape : undefined,
  ready: (workspace, shape) => details(workspace).suggestion?.granularity === "whole"
    && Boolean(details(workspace).policy) && shapeReady(shape),
  revision: () => undefined,
  Picker: ({ open, onClose, onSelect }) => <LibraryMaterialPicker open={open} onClose={onClose}
    onSelect={file => onSelect({id: file.file_id, revision: "current", label: file.original_name})} />,
  Configuration,
  Result: ({ preview }) => preview.result_view
    ? <AuthorResult runId={preview.run_id} view={{ ...preview.result_view, editable: false }} showExport={false} />
    : <p>本次没有可查看的内容。可以更换原件后再试。</p>,
  Comparison: WritingWorkspaceComparison,
  legacyTransfer: {
    hint: "document",
    button: "带上要求去整理",
    async form(draft, material) {
      const current = draft.form as AbilityAuthoringFormInput;
      const file = material ? await getLibraryFile(material.material_id).catch(() => undefined) : undefined;
      const basis_file_ids = file && file.doc_id && canQueryDocument(file)
        && file.active_parse_run_id && file.active_retrieval_projection_id ? [file.file_id] : [];
      const text = current.authoring_entry!.original_text;
      return {
        form: {...current, ...details(draft.workspace).sections, purpose: details(draft.workspace).sections?.purpose || text,
          processing: "document", basis_file_ids, authoring_entry: {original_text: text, route: "document"} },
        notice: basis_file_ids.length ? undefined : "工作说明会一起带过去。请在原入口补选已解析的主资料。",
      };
    },
  },
};
