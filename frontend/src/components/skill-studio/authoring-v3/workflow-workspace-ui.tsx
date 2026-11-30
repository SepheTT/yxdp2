"use client";

import { useEffect, useState } from "react";
import { AuthorResult } from "@/components/result-view/AuthorResult";
import { LibraryMaterialPicker } from "@/components/skill-editor/LibraryMaterialPicker";
import { DocumentSectionResult } from "@/components/skill-run/DocumentSectionResult";
import { RecordItemReport } from "@/components/skill-run/BatchCheckSummary";
import type { BatchSummary } from "@/components/skill-run/batch-check-types";
import { RecordPicker, type SelectedRecord } from "@/components/skill-run/RecordPicker";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { downloadBatchCheck, downloadTableReview, getLibraryFile,
  type AuthoringWorkspace, type LibraryFile, type SavedVersionPreviewDetail } from "@/lib/api";
import { downloadBlob } from "@/lib/artifact-export";
import { libraryMaterialIssue } from "@/lib/library-material";
import type { WorkspaceUi, WorkspaceConfigurationProps, MaterialPickerProps } from "./workspace-ui";
import type { WorkspaceComparisonProps } from "./WorkspaceComparison";
import { PublishedStepRevision, TableBatchConfiguration, TableBatchPicker, TableBatchResult, type TableBatchDetails } from "./workflow-published-step-ui";

type RecordStep = { skill_id: string; version_id: string; label: string; accepts_focus: boolean };
type Material = {
  selection_digest: string;
  original_object_count: number;
  objects: { item_key?: string; position?: number; pages?: number[]; section_path?: string[] }[];
  page_gaps: { page_no: number; notice: string }[];
};
type ChainStep = { text: string; columns?: string[] };
type WorkflowDetails = Omit<TableBatchDetails, "kind" | "requirements"> & {
  kind?: "document_parts" | "encounter_batch" | "step_chain" | "table_batch";
  steps?: ChainStep[];
  suggested_columns?: string[];
  confirmed_columns?: string[];
  focus?: string;
  summary?: string;
  requirements?: { skill_id?: string; version_id?: string; columns?: string[]; steps?: ChainStep[];
    grouping?: "row" | "group"; summary?: string };
  materials?: Record<string, Material>;
};

const emptyRecords: SelectedRecord[] = [];
const pdfExtensions = [".pdf"];
const chainExtensions = [".pdf", ".docx", ".txt", ".md"];

const NUMERALS = ["一", "二", "三", "四"];
type ChainChoice = { source: "private" } | { source: "published"; skill_id: string; version_id: string };
type ChainOption = { skill_id: string; version_id: string; label: string; version_label: string; private_only: boolean };

function ChainConfiguration({ data, confirm, action }: { data: WorkflowDetails;
  confirm: (value: Record<string, unknown>) => Promise<void>; action: WorkspaceConfigurationProps["action"] }) {
  const steps = data.steps || data.requirements?.steps || [];
  const saved = (data.requirements?.steps || []) as (ChainStep & { source?: string; skill_id?: string; version_id?: string })[];
  const [columns, setColumns] = useState(() => saved[0]?.columns || ["要点"]);
  const [choices, setChoices] = useState<ChainChoice[]>(() => steps.map((_, index) => saved[index]?.source === "published"
    ? { source: "published", skill_id: saved[index].skill_id!, version_id: saved[index].version_id! } : { source: "private" }));
  const [options, setOptions] = useState<Record<number, ChainOption[]>>({});
  const [error, setError] = useState("");
  const normalized = columns.map(column => column.trim()).filter(Boolean);
  const firstPrivate = choices[0]?.source !== "published";
  const allPrivate = choices.every(choice => choice.source === "private");
  const ready = (!firstPrivate || (normalized.length > 0 && new Set(normalized).size === normalized.length))
    && choices.every(choice => choice.source === "private" || choice.version_id);

  async function loadOptions(position: number) {
    setError("");
    try {
      const found = await action<{ options: ChainOption[]; preselected: string | null }>("available_workflow_chain_steps", { position });
      setOptions(previous => ({ ...previous, [position]: found?.options || [] }));
      const preselected = found?.options.find(option => option.version_id === found?.preselected);
      setChoices(previous => previous.map((choice, index) => index === position
        ? preselected ? { source: "published", skill_id: preselected.skill_id, version_id: preselected.version_id }
          : { source: "published", skill_id: "", version_id: "" } : choice));
    } catch { setError("暂时无法读取可用的已发布技能。"); }
  }

  function choose(position: number, versionId: string) {
    const option = options[position]?.find(item => item.version_id === versionId);
    setChoices(previous => previous.map((choice, index) => index === position
      ? { source: "published", skill_id: option?.skill_id || "", version_id: option?.version_id || "" } : choice));
  }

  return <>
    <ol className="list-decimal space-y-3 pl-5 text-sm">
      {steps.map((step, index) => <li key={index} className="space-y-1">
        <span className="font-medium">第{NUMERALS[index]}步　</span>{step.text}
        <div className="flex flex-wrap gap-3">
          <label><input type="radio" name={`chain-step-${index}`} checked={choices[index]?.source !== "published"}
            onChange={() => setChoices(previous => previous.map((choice, i) => i === index ? { source: "private" } : choice))} />
            {index === 0 ? " 由助手按这段要求读主资料并整理" : " 由助手按这段要求，依据上一步结果来写"}</label>
          <label><input type="radio" name={`chain-step-${index}`} checked={choices[index]?.source === "published"}
            onChange={() => void loadOptions(index)} /> 使用已发布技能</label>
        </div>
        {choices[index]?.source === "published" && (options[index]?.length
          ? <select aria-label={`第${NUMERALS[index]}步使用的技能`} className="rounded border bg-background p-1"
              value={(choices[index] as { version_id: string }).version_id} onChange={event => choose(index, event.target.value)}>
              <option value="">请选择</option>
              {options[index].map(option => <option key={option.version_id} value={option.version_id}>
                {[option.label, option.version_label, option.private_only ? "仅自己可用" : ""].filter(Boolean).join(" · ")}</option>)}
            </select>
          : options[index] && <p>这一步当前没有能放进串联的已发布技能（第一步须能读一份主资料，之后的步骤须能逐条核对结果）。</p>)}
        <p className="text-muted-foreground">{index === 0 ? "读一份主资料，每条带原文出处。" : `只依据第${NUMERALS[index - 1]}步核对过的内容来做。`}</p>
      </li>)}
    </ol>
    {firstPrivate && <>
      <p className="text-sm font-medium">第一步交出的栏目</p>
      {columns.map((column, index) => <div key={index} className="flex gap-2">
        <Input aria-label={`第一步栏目 ${index + 1}`} value={column} maxLength={40}
          onChange={event => setColumns(previous => previous.map((item, i) => i === index ? event.target.value : item))} />
        {columns.length > 1 && <Button type="button" variant="ghost"
          onClick={() => setColumns(previous => previous.filter((_, i) => i !== index))}>移除</Button>}
      </div>)}
      <Button type="button" variant="outline" disabled={columns.length >= 20}
        onClick={() => setColumns(previous => [...previous, ""])}>添加栏目</Button>
    </>}
    <Button type="button" variant="outline" disabled={!ready} onClick={() => void confirm(allPrivate && steps.length === 2
      ? { first_columns: normalized }
      : { steps: choices.map((choice, index) => choice.source === "private"
          ? (index === 0 ? { source: "private", columns: normalized } : { source: "private" }) : choice) })}>
      {`确认${steps.length === 2 ? "两" : NUMERALS[steps.length - 1]}步${firstPrivate ? "和第一步栏目" : ""}`}</Button>
    {error && <p role="alert">{error}</p>}
  </>;
}

function details(workspace?: AuthoringWorkspace) {
  return (workspace?.adapter_view || {}) as WorkflowDetails;
}

function Configuration({ draft, action, disabled, locked }: WorkspaceConfigurationProps) {
  const data = details(draft.workspace);
  const [columns, setColumns] = useState(() => data.confirmed_columns || data.suggested_columns || []);
  const [steps, setSteps] = useState<RecordStep[]>();
  const [selected, setSelected] = useState("");
  const [error, setError] = useState("");
  const selectedStep = steps?.find(step => step.version_id === selected);
  const normalized = columns.map(column => column.trim()).filter(Boolean);

  async function confirm(value: Record<string, unknown>) {
    setError("");
    try { await action("confirm_workflow_requirements", value); }
    catch { setError("暂时无法确认要求，请核对后重试。"); }
  }

  if (data.kind === "table_batch") return <fieldset className="space-y-3" disabled={disabled || locked}>
    <legend className="font-medium">确认表格每行执行的技能</legend>
    <TableBatchConfiguration data={data} action={action} locked={disabled || locked} />
  </fieldset>;
  return <fieldset className="space-y-3" disabled={disabled || locked}>
    <legend className="font-medium">{data.kind === "step_chain" ? "确认先后各步" : data.kind === "document_parts"
      ? "确认整理结果的栏目" : "确认每份病历执行的技能"}</legend>
    {data.kind === "step_chain" ? <ChainConfiguration data={data} confirm={confirm} action={action} /> : data.kind === "document_parts" ? <>
      {columns.map((column, index) => <div key={index} className="flex gap-2">
        <Input aria-label={`栏目 ${index + 1}`} value={column} maxLength={40}
          onChange={event => setColumns(previous => previous.map((item, i) => i === index ? event.target.value : item))} />
        <Button type="button" variant="ghost"
          onClick={() => setColumns(previous => previous.filter((_, i) => i !== index))}>移除</Button>
      </div>)}
      <Button type="button" variant="outline" onClick={() => setColumns(previous => [...previous, ""])}>添加栏目</Button>
      <Button type="button" variant="outline" disabled={!normalized.length || new Set(normalized).size !== normalized.length}
        onClick={() => void confirm({ columns: normalized })}>确认栏目</Button>
    </> : <>
      {data.focus && <p className="text-sm">逐份要求　{data.focus}</p>}
      {data.summary && <p className="text-sm">汇总要求　{data.summary}</p>}
      {!steps ? <Button type="button" variant="outline" onClick={() => {
        setError("");
        void action<RecordStep[]>("available_workflow_record_steps").then(value => setSteps(value || []))
          .catch(() => setError("暂时无法读取已发布的病历技能。"));
      }}>查看可用的病历技能</Button> : steps.length ? <label className="block text-sm">
        病历技能 <select className="ml-2 rounded border bg-background p-1" value={selected}
          onChange={event => setSelected(event.target.value)}>
          <option value="">请选择</option>
          {steps.map(step => <option key={step.version_id} value={step.version_id}>{step.label}</option>)}
        </select>
      </label> : <p>当前没有可用于逐份处理的已发布病历技能。</p>}
      {selectedStep && <Button type="button" variant="outline" onClick={() => void confirm({
        skill_id: selectedStep.skill_id, version_id: selectedStep.version_id, summary_kind: "coverage",
        use_saved_scope: !selectedStep.accepts_focus,
      })}>{selectedStep.accepts_focus ? "确认技能，汇总覆盖与问题数" : "沿用技能原有范围，汇总覆盖与问题数"}</Button>}
    </>}
    {data.requirements && <p role="status" className="text-sm">已保存执行要求。</p>}
    {error && <p role="alert">{error}</p>}
  </fieldset>;
}

function Picker({ open, onClose, onSelect, draft, slot, action }: MaterialPickerProps) {
  const data = details(draft?.workspace);
  const [inspected, setInspected] = useState<{ selection: Material; args: Record<string, unknown>; label: string }>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [candidates, setCandidates] = useState<LibraryFile[]>([]);
  const form = draft?.form;
  const tableAttachments = data.kind === "table_batch" && !draft?.workspace?.current && slot === "primary"
    && form?.mode === "ability" && (form.basis_file_ids.length > 0 || form.assets.length > 0);
  const attachmentKey = (data.kind === "document_parts" || data.kind === "step_chain") && !draft?.workspace?.current
    && slot === "primary" && form?.mode === "ability"
    ? [...new Set([...form.basis_file_ids, ...form.assets.map(asset => asset.file_id)])].join(",") : "";

  useEffect(() => {
    if (!open || !attachmentKey) return;
    let active = true;
    setCandidates([]);
    void Promise.all(attachmentKey.split(",").map(id => getLibraryFile(id).catch(() => null))).then(files => {
      if (active) setCandidates(files.filter((file): file is LibraryFile => !!file && !libraryMaterialIssue(file, pdfExtensions)));
    });
    return () => { active = false; };
  }, [open, attachmentKey]);

  function close() {
    setInspected(undefined);
    setSelectedKeys([]);
    setError("");
    setLibraryOpen(false);
    onClose();
  }

  async function inspect(args: Record<string, unknown>, label: string) {
    if (!action || busy) return;
    setBusy(true);
    setError("");
    try {
      const selection = await action<Material>("inspect_workflow_material", args);
      if (selection) {
        setInspected({ selection, args, label });
        setSelectedKeys(selection.objects.length <= 2 ? selection.objects.flatMap(obj => obj.item_key || []) : []);
      }
    } catch { setError("不能读取这批资料，请更换后重试。"); }
    finally { setBusy(false); }
  }

  async function confirm() {
    if (!action || !slot || !inspected || busy) return;
    setBusy(true);
    setError("");
    try {
      const isSection = data.kind === "document_parts" && inspected.selection.objects.length > 0;
      const args = isSection ? { ...inspected.args, item_keys: selectedKeys } : inspected.args;
      const selection = isSection
        ? await action<Material>("inspect_workflow_material", args) : inspected.selection;
      if (!selection) throw new Error("missing material");
      const value = await action<{ material_id: string; material_revision: string }>("confirm_workflow_material",
        { ...args, selection_digest: selection.selection_digest, slot,
          ...(attachmentKey ? { confirm_attachment_roles: true } : {}) });
      if (value) onSelect({ id: value.material_id, revision: value.material_revision, label: inspected.label });
      close();
    } catch { setError("资料发生变化，请重新选择。"); }
    finally { setBusy(false); }
  }

  if (!open) return null;
  if (data.kind === "table_batch") return action && slot
    ? <TableBatchPicker data={data} action={action} slot={slot} attachments={Boolean(tableAttachments)}
        onSelect={choice => { onSelect(choice); close(); }} onClose={close} />
    : null;
  if (inspected || busy || error) return <Card className="space-y-3 p-4">
    {inspected && <>
      <h3 className="font-medium">确认本次试用资料</h3>
      {data.kind === "document_parts" && inspected.selection.objects.length > 0 &&
        <p className="text-sm">从 {inspected.selection.original_object_count} 段中最多选 2 段试跑。</p>}
      <ol className="list-decimal space-y-1 pl-5 text-sm">{inspected.selection.objects.map((object, index) =>
        <li key={index}>{object.item_key && <input type="checkbox" className="mr-2"
          aria-label={"选择第 " + (index + 1) + " 段"} checked={selectedKeys.includes(object.item_key)}
          disabled={!selectedKeys.includes(object.item_key) && selectedKeys.length >= 2}
          onChange={event => {
            const key = object.item_key!;
            setSelectedKeys(previous => event.target.checked ? [...previous, key] : previous.filter(item => item !== key));
          }} />}{object.pages ? [object.section_path?.join(" / "), `第 ${object.pages.join("、")} 页`].filter(Boolean).join(" · ")
          : data.kind === "step_chain" ? `主资料：${inspected.label}` : `第 ${object.position || index + 1} 份病历`}</li>)}</ol>
      {inspected.selection.page_gaps.map(gap => <p className="text-sm" key={gap.page_no}>{gap.notice}</p>)}
      {attachmentKey && <p className="text-sm">{data.kind === "step_chain" ? "本次只用所选文件作为第一步的主资料。"
        : "本次只用所选 PDF 作为主资料。"}其余参考资料和示例留在草稿中。</p>}
      <Button disabled={busy || data.kind === "document_parts" && inspected.selection.objects.length > 0 && !selectedKeys.length}
        onClick={() => void confirm()}>{attachmentKey ? "确认资料用途和试跑范围" : "确认清单"}</Button>
    </>}
    {busy && <p role="status">正在核对试用资料…</p>}
    {error && <p role="alert">{error}</p>}
    <Button variant="ghost" disabled={busy} onClick={close}>返回</Button>
  </Card>;
  if (data.kind === "step_chain") return <LibraryMaterialPicker open={open} onClose={close} extensions={chainExtensions}
    closeOnSelect={false} onSelect={file => void inspect({ file_id: file.file_id }, file.original_name)} />;
  if (data.kind === "document_parts") {
    if (attachmentKey && !libraryOpen) return <Card className="space-y-2 p-4">
      <p>从随附资料或资料库选一份 PDF 作为主资料。</p>
      {candidates.map(file => <Button key={file.file_id} variant="outline"
        onClick={() => void inspect({ file_id: file.file_id }, file.original_name)}>{file.original_name}</Button>)}
      <Button variant="outline" onClick={() => setLibraryOpen(true)}>从资料库选 PDF</Button>
      <Button variant="ghost" onClick={close}>返回</Button>
    </Card>;
    return <LibraryMaterialPicker open={open} onClose={close} extensions={pdfExtensions} closeOnSelect={false}
      onSelect={file => void inspect({ file_id: file.file_id }, file.original_name)} />;
  }
  if (!data.requirements?.skill_id) return <Card className="space-y-2 p-4">
    <p>先确认每份病历执行的技能，再选病历。</p><Button variant="ghost" onClick={close}>返回</Button>
  </Card>;
  return <RecordPicker open={open} onOpenChange={value => { if (!value) close(); }}
    skillId={data.requirements.skill_id} value={emptyRecords} max={2}
    onConfirm={records => void inspect({ encounters: records.map(({ encounter_id, version_id }) => ({ encounter_id, version_id })) },
      `${records.length} 份病历`)} />;
}

type ResultPacket = { kind: "encounter_batch"; report: BatchSummary; complete: boolean }
  | { kind: "table_batch"; report: unknown; complete: boolean }
  | { kind: "document_parts"; report: unknown; complete: boolean }
  | { kind: "step_chain"; report: unknown; complete: boolean };

type ResultOptions = Parameters<WorkspaceUi["renderResult"]>[1];

function Result({ preview, options }: { preview: SavedVersionPreviewDetail; options?: ResultOptions }) {
  const [error, setError] = useState("");
  const packet = (preview as unknown as { workspace_result?: ResultPacket }).workspace_result;
  if (!packet) return <p>当前还没有可查看的结果。</p>;
  const data = (options?.adapterView || {}) as WorkflowDetails;
  if (packet.kind === "table_batch") return <TableBatchResult preview={preview} action={options?.action}
    current={options?.current} data={data} />;
  if (packet.kind === "step_chain") return preview.result_view
    ? <AuthorResult runId={preview.run_id} view={{ ...preview.result_view, editable: false }} />
    : <p>当前还没有可查看的结果。</p>;
  async function exportResult(format: "xlsx" | "docx") {
    setError("");
    try {
      const file = await (packet!.kind === "document_parts" ? downloadTableReview(preview.run_id, format) : downloadBatchCheck(preview.run_id));
      downloadBlob(file, `试跑结果.${format}`);
    } catch { setError("当前无法下载，请核对资料权限后重试。"); }
  }
  return <div className="space-y-3">
    {packet.kind === "document_parts" ? <DocumentSectionResult value={packet.report} /> : <>
      <p>已选 {packet.report.counts.total} 份，完整 {packet.report.counts.success + packet.report.counts.not_applicable} 份，
        部分完成 {packet.report.counts.partial} 份，未完成 {packet.report.counts.total - packet.report.counts.success - packet.report.counts.not_applicable - packet.report.counts.partial} 份。</p>
      {packet.report.items.map(item => <details key={item.item_index} className="rounded-md border p-3">
        <summary className="cursor-pointer">第 {item.item_index + 1} 份 · {item.result_completion?.label || item.safe_reason || "查看检查结果"}{item.reused && " · 沿用上次结果"}</summary>
        <RecordItemReport item={item} />
      </details>)}
    </>}
    <div className="flex gap-2">
      <Button variant="outline" onClick={() => void exportResult("xlsx")}>下载 Excel</Button>
      {packet.kind === "document_parts" && <Button variant="outline" onClick={() => void exportResult("docx")}>下载 Word</Button>}
    </div>
    {error && <p role="alert">{error}</p>}
  </div>;
}

function Comparison({ comparison, views }: WorkspaceComparisonProps) {
  const before = new Map(views[comparison.before_run_id]?.units.map(unit => [unit.unit_id, unit.text]));
  const after = new Map(views[comparison.after_run_id]?.units.map(unit => [unit.unit_id, unit.text]));
  return <details className="rounded-md border p-4">
    <summary className="cursor-pointer font-medium">对照改前和改后</summary>
    <div className="grid grid-cols-2 gap-3 pt-3">
      <strong>改前</strong><strong>改后</strong>
      {[...new Set([...before.keys(), ...after.keys()])].map(key => <div className="contents" key={key}>
        <p className="whitespace-pre-wrap break-words">{before.get(key) || "当时未交付"}</p>
        <p className="whitespace-pre-wrap break-words">{after.get(key) || "本次未交付"}</p>
      </div>)}
    </div>
  </details>;
}

export const workflowWorkspaceUi: WorkspaceUi = {
  materialName: "试用资料",
  noResult: "当前还没有可查看的结果。",
  markPlaceholder: "指出哪一份、哪一段、哪一步或哪项结果需要调整。",
  step: () => "materials",
  editableShape: () => undefined,
  savedShape: () => undefined,
  ready: workspace => Boolean(details(workspace).requirements),
  revision: () => undefined,
  showRevisionImpact: true,
  showRevisionReferences: false,
  retryMarked: true,
  Picker,
  Configuration,
  renderResult: (preview, options) => (preview as unknown as { workspace_result?: ResultPacket }).workspace_result
    ? <Result preview={preview} options={options} /> : null,
  Comparison,
  RevisionExtras: PublishedStepRevision,
};
