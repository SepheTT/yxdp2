"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiRequestError, BATCH_OBJECT_MAX, createBatchCheck, createUnifiedSkillRun, getSkillRunConfigV2, reuseTableReviewMapping, startTableReview, uploadCaseFiles, type PatientRecordRefresh, type SkillRunConfigV2 } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { RunDescription } from "./RunDescription";
import { prepareRecordInputs } from "@/lib/patient-record-refresh";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { RecordRefreshNotice } from "@/components/patient-records/RecordRefreshNotice";
import { CaseSkillRunPage } from "./CaseSkillRunPage";
import { RecordPicker, RecordSelectionSummary, type SelectedRecord } from "./RecordPicker";
import { hydrateRunPreselection, readRunPreselection } from "./run-preselection";
import { TableReviewPrepare } from "./TableReviewPrepare";
import { SkillRunsMaintenanceNotice, useSkillRunsMaintenanceStatus } from "./SkillRunsMaintenanceNotice";
import SupplementaryFilesControl, { supplementaryRequest, type SupplementarySelection } from "./SupplementaryFilesControl";
import { isWorkflowV2RunConfig, workflowV2DefaultValues, workflowV2InvalidNumberFields, workflowV2MissingFields, workflowV2RunFields, workflowV2RunInput, workflowV2UploadPlan, type WorkflowV2FileSelection, type WorkflowV2Resources } from "./workflow-v2-run-form";
import type { BatchResource } from "./batch-check-types";
import { GeneralInputFields, decisionUserFields, RunValueInput, RunInputSections } from "./GeneralInputFields";
import type { TableMapping } from "./table-review-types";

type Props = { skillId: string; versionId?: string | null; preselectedFileId?: string | null; fromRunId?: string | null; fixedEncounter?: BatchResource | null; batchSelectionKey?: string | null; batchInitiallyOpen?: boolean };
type PreparedTable = { fileId: string; mapping: TableMapping; materialHash: string };
const selectClass = "h-10 w-full rounded-md border border-input bg-background px-3 text-sm";

export function UnifiedSkillRunPage(props: Props) {
  const [config, setConfig] = useState<SkillRunConfigV2 | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let live = true; setConfig(null); setError("");
    void getSkillRunConfigV2(props.skillId, props.versionId).then(value => { if (live) setConfig(value); })
      .catch(reason => { if (live) setError(reason instanceof Error ? reason.message : "运行配置加载失败"); });
    return () => { live = false; };
  }, [props.skillId, props.versionId]);
  if (!config) return <><Header fixed /><Main>{error ? <p role="alert">{error}</p> : <Skeleton className="h-60" />}</Main></>;
  if (config.skill_scope === "case") return <CaseSkillRunPage {...props} />;
  return <RunForm key={`${props.skillId}:${config.selected_version_id}:${props.preselectedFileId || ""}:${props.fixedEncounter?.encounter_id || ""}:${props.fixedEncounter?.version_id || ""}:${props.batchSelectionKey || ""}:${props.fromRunId || ""}`} {...props} config={config} />;
}

function RunForm({ skillId, config, fixedEncounter = null, batchSelectionKey = null, batchInitiallyOpen = false, preselectedFileId, fromRunId }: Props & { config: SkillRunConfigV2 }) {
  const router = useRouter();
  const { user } = useAuth();
  const maintenance = useSkillRunsMaintenanceStatus();
  const flow = isWorkflowV2RunConfig(config);
  const workflowFields = workflowV2RunFields(config);
  const fields = config.input_schema?.fields || [];
  const recordField = !flow ? fields.find(field => field.type === "encounter") : undefined;
  const table = config.table_review_profile === "user_table_review/v1" ? { skill_id: skillId, skill_version_id: config.selected_version_id || "" } : config.table_batch_entry;
  const [values, setValues] = useState<Record<string, string | boolean>>(() => flow ? workflowV2DefaultValues(workflowFields) : Object.fromEntries(fields.map(field => [String(field.key), field.type === "switch" ? Boolean(field.defaultValue) : String(field.defaultValue ?? "")])));
  const [carriedFileId, setCarriedFileId] = useState(!table ? preselectedFileId || "" : "");
  const fileFields = (flow ? workflowFields : fields).filter(field => field.type === "file" || field.type === "list<file>");
  const [carriedFileKey, setCarriedFileKey] = useState(fileFields.length === 1 ? String(fileFields[0].key) : "");
  const [files, setFiles] = useState<WorkflowV2FileSelection>({});
  const [records, setRecords] = useState<SelectedRecord[]>([]);
  const [resources, setResources] = useState<Record<string, SelectedRecord[]>>({});
  const [pickerField, setPickerField] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(Boolean(fixedEncounter || batchSelectionKey));
  const [preselectionError, setPreselectionError] = useState("");
  const [preparedTable, setPreparedTable] = useState<PreparedTable | null>(null);
  const [mappingRestore, setMappingRestore] = useState<{loading: boolean; mapping?: TableMapping; notice?: string}>({loading: Boolean(table && preselectedFileId && fromRunId)});
  useEffect(() => {
    if (!table || !preselectedFileId || !fromRunId) return;
    let live = true;
    void reuseTableReviewMapping(fromRunId).then(mapping => {
      if (!mapping?.sheet || !Array.isArray(mapping.header_rows) || !mapping.column_mapping) throw new Error('mapping unavailable');
      if (live) setMappingRestore({loading: false, mapping});
    }).catch(() => {
      if (live) setMappingRestore({loading: false, notice: '未能带入上次运行的设置（可能无权查看或旧运行未保存设置），请重新核对列对应和分组。'});
    });
    return () => { live = false; };
  }, [fromRunId, preselectedFileId, table?.skill_id, table?.skill_version_id]);
  const [supplementary, setSupplementary] = useState<SupplementarySelection[]>([]);
  const [supplementaryBusy, setSupplementaryBusy] = useState(false);
  const [busy, setBusy] = useState(false);
  const submitLock = useRef(false);
  const [error, setError] = useState("");
  const [refreshResults, setRefreshResults] = useState<PatientRecordRefresh[]>([]);
  const [refreshBlocked, setRefreshBlocked] = useState(false);
  const permission = user?.role === "admin" || user?.role === "member";
  const selectedVersionIds = [...new Set([...records, ...Object.values(resources).flat()].map(r => r.version_id))];
  const [availability, setAvailability] = useState(config);
  const [checkingAvailability, setCheckingAvailability] = useState(false);
  useEffect(() => {
    if (!selectedVersionIds.length) { setAvailability(config); setCheckingAvailability(false); return; }
    let live = true; setCheckingAvailability(true);
    void getSkillRunConfigV2(skillId, config.selected_version_id, selectedVersionIds).then(value => {
      if (live) setAvailability(value);
    }).catch(() => { if (live) setAvailability({...config, can_run:false,block_message:'暂时无法核对所选病历是否可运行，请重新选择或刷新。'}); })
      .finally(() => { if (live) setCheckingAvailability(false); });
    return () => { live = false; };
  }, [selectedVersionIds.join('|'), skillId, config.selected_version_id]); // eslint-disable-line react-hooks/exhaustive-deps
  const blocked = !permission ? "当前账号没有运行权限。" : checkingAvailability ? "正在核对所选病历的运行条件…" : availability.can_run === false ? availability.block_message || availability.block_reason || "当前能力不能运行。" : maintenance?.create_accept === false ? "当前处于运行维护状态，暂不接受新运行。" : "";
  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const initial = readRunPreselection(fixedEncounter, batchSelectionKey);
        if (!initial.length) { if (live && batchInitiallyOpen && recordField) setPickerField(String(recordField.key)); return; }
        const selected = await hydrateRunPreselection(initial, skillId);
        if (live) {
          if (recordField) setRecords(selected);
          else {
            const field = workflowFields.find(f => f.type === "encounter" || f.type === "list<encounter>");
            if (field) setResources({ [field.key]: field.type === "encounter" ? selected.slice(0, 1) : selected });
          }
        }
      } catch (reason) { if (live) setPreselectionError(reason instanceof Error ? reason.message : "预选病历加载失败，请重新选择。"); }
      finally { if (live) setPreparing(false); }
    })();
    return () => { live = false; };
  }, [skillId, fixedEncounter?.encounter_id, fixedEncounter?.version_id, batchSelectionKey]);

  function clearRecords(key: string) {
    setPreselectionError(""); setRefreshBlocked(false); setRefreshResults([]);
    if (recordField) { setRecords([]); setSupplementary([]); } else setResources(previous => ({ ...previous, [key]: [] }));
  }
  async function submit() {
    if (submitLock.current || blocked || preparing || refreshBlocked) return;
    submitLock.current = true; setBusy(true); setError("");
    try {
      let result: { run_id: string };
      if (table) {
        if (!preparedTable) throw new Error("请先上传表格，预览并确认列对应和分组键。");
        result = await startTableReview({ skill_id: table.skill_id, skill_version_id: table.skill_version_id, file_id: preparedTable.fileId, mapping: preparedTable.mapping, material_hash: preparedTable.materialHash });
      } else {
        if (!flow) {
          const chosenFiles = Object.values(files).flat();
          const contract = config.launch_contract;
          const accepted = (contract?.accepts_file_types || []).map(type => type.replace(/^\./, "").toLowerCase());
          if (accepted.length && chosenFiles.some(file => !accepted.includes(file.name.split(".").pop()?.toLowerCase() || ""))) throw new Error(`文件类型不符合要求，仅支持 ${accepted.join("、")}`);
          if (contract?.max_files_per_run && chosenFiles.length > contract.max_files_per_run) throw new Error(`最多上传 ${contract.max_files_per_run} 个文件`);
          if (contract?.max_file_size_mb && chosenFiles.some(file => file.size > contract.max_file_size_mb! * 1024 * 1024)) throw new Error(`单个文件不能超过 ${contract.max_file_size_mb} MB`);
        }
        let generalInput: Record<string, unknown> = {};
        let inputFiles: string[] = carriedFileId ? [carriedFileId] : [];
        if (carriedFileId && fileFields.length > 1 && !carriedFileKey) throw new Error("请选择带入的文件用于哪个输入。");
        if (flow) {
          const flowResources: WorkflowV2Resources = Object.fromEntries(workflowFields.filter(f => f.type === "encounter" || f.type === "list<encounter>").map(f => [f.key, f.type === "encounter" ? resources[f.key]?.[0] ? resourceOnly(resources[f.key][0]) : null : (resources[f.key] || []).map(resourceOnly)]));
          const strings = Object.fromEntries(Object.entries(values).map(([key, value]) => [key, String(value)]));
          const missing = workflowV2MissingFields(workflowFields, strings, files, flowResources).filter(field => !(carriedFileId && field.key === carriedFileKey && (field.type === "file" || field.type === "list<file>")));
          if (missing.length) throw new Error(`请先填写：${missing.map(f => f.label).join("、")}`);
          if (workflowV2InvalidNumberFields(workflowFields, strings).length) throw new Error("请核对数字输入。");
          const plan = workflowV2UploadPlan(workflowFields, files);
          const uploaded = plan.files.length ? await uploadCaseFiles(plan.files) : [];
          inputFiles.push(...uploaded);
          generalInput = workflowV2RunInput(workflowFields, strings, files, uploaded, flowResources);
          for (const field of decisionUserFields(fields)) {
            const key = String(field.key);
            if (String(values[key] ?? '').trim()) generalInput[key] = values[key];
          }
          if (carriedFileId && carriedFileKey && !(files[carriedFileKey] || []).length) generalInput[carriedFileKey] = workflowFields.find(field => field.key === carriedFileKey)?.type === "list<file>" ? [carriedFileId] : carriedFileId;
        } else {
          if (recordField && (!records.length || records.length > BATCH_OBJECT_MAX)) throw new Error("请选择 1 至 300 份病历。");
          if (records.length > 1 && (supplementary.length || fields.some(f => f.type !== "encounter" && f.key !== "focus" && !f.decision_input && (f.required || String(values[String(f.key)] || "").trim())))) throw new Error("多份病历只支持逐份使用病历本身的材料；请清空补充资料，或选择一份病历填写其它输入。");
          for (const field of fields) {
            const key = String(field.key);
            if (field.type === "encounter") { if (records[0]) generalInput[key] = resourceOnly(records[0]); continue; }
            if (field.type === "file" || field.type === "list<file>") {
              const chosen = files[key] || [];
              if (carriedFileId && carriedFileKey === key && !chosen.length) { generalInput[key] = field.type === "file" ? carriedFileId : [carriedFileId]; continue; }
              if (field.required && !chosen.length) throw new Error(`请上传：${field.label || key}`);
              if (chosen.length) { const ids = await uploadCaseFiles(chosen); inputFiles.push(...ids); generalInput[key] = field.type === "file" ? ids[0] : ids; }
              continue;
            }
            const value = values[key];
            if (field.required && field.type !== "switch" && !String(value ?? "").trim() && !(!recordField && (carriedFileId || files._attachments?.length) && config.launch_contract?.accepts_file_types?.length)) throw new Error(`请先填写：${field.label || key}`);
            if (field.type === "switch") generalInput[key] = Boolean(value);
            else if (String(value ?? "").trim()) generalInput[key] = field.decision_input ? value : String(value).trim();
          }
          const attached = files._attachments || [];
          if (config.launch_contract?.requires_upload && !attached.length && !carriedFileId) throw new Error("请上传本次运行需要的文件。");
          if (attached.length) inputFiles.push(...await uploadCaseFiles(attached));
        }
        if (supplementaryBusy) throw new Error("补充资料正在上传，请稍候再运行。");
        if (!flow && !fields.length && !String(values._text || "").trim() && !inputFiles.length) throw new Error("请填写运行内容，或上传输入文件。");
        const checked = await prepareRecordInputs(records.length > 1 ? records.map(resourceOnly) : generalInput);
        setRefreshResults(checked);
        if (checked.some(r => r.status === "updated")) { setRefreshBlocked(true); return; }
        if (records.length > 1 && recordField) {
          if (!config.selected_version_id) throw new Error("请先选择可运行版本。");
          result = await createBatchCheck({ skill_id: skillId, skill_version_id: config.selected_version_id, encounters: records.map(resourceOnly), focus: String(values.focus || ""), general_input: Object.fromEntries(fields.filter(f => f.decision_input).filter(f => String(values[String(f.key)] ?? "").trim()).map(f => [String(f.key), values[String(f.key)]])) });
        } else {
          result = await createUnifiedSkillRun({ skill_id: skillId, skill_version_id: config.selected_version_id || undefined,
            general_input: Object.keys(generalInput).length ? generalInput : undefined,
            input_text: !fields.length && !flow ? String(values._text || "").trim() || undefined : undefined,
            input_files: inputFiles.length ? inputFiles : undefined,
            supplementary_files: recordField ? supplementaryRequest(supplementary) : undefined,
            runtime_options: { safe_mode: false, options: {} } });
        }
      }
      router.push(`/skill-runs/${result.run_id}`);
    } catch (reason) {
      if (reason instanceof ApiRequestError && reason.status === 503 && reason.error_code === "skill_runs_create_disabled") router.push("/status/skill-runs-maintenance");
      else setError(reason instanceof Error ? reason.message : "运行未创建，请重试。");
    } finally { setBusy(false); submitLock.current = false; }
  }
  const activeField = workflowFields.find(f => f.key === pickerField);
  const pickerValue = recordField ? records : resources[pickerField || ""] || [];
  const version = config.selected_version_number ? `第 ${config.selected_version_number} 版` : "";
  function alternativeUrl(versionId: string) {
    const query = new URLSearchParams({ skill_version_id: versionId });
    if (batchSelectionKey) query.set('batch_selection', batchSelectionKey);
    if (fixedEncounter) { query.set('encounter_id', fixedEncounter.encounter_id); query.set('record_version_id', fixedEncounter.version_id); }
    return `/skills/${encodeURIComponent(skillId)}/run?${query}`;
  }
  const stepTitle = recordField ? "选择要检查的病历" : table ? "上传表格" : flow ? "填写流程开始时需要的内容" : "填写运行内容";
  return <><Header fixed /><Main><div className="mx-auto max-w-[880px] space-y-4" data-testid="unified-skill-run-page">
    <Link href="/my-skills" className="text-sm text-primary">← 我的能力</Link>
    <SkillRunsMaintenanceNotice status={maintenance} />
    <Card><CardContent className="space-y-2 p-6"><div className="flex flex-wrap items-center justify-between gap-2"><h1 className="text-page-title">{config.skill_name}</h1><span className="text-sm text-muted-foreground">{config.selected_version_published === false ? "版本" : "已发布"} {version} · <Link href={`/skills/${encodeURIComponent(skillId)}?version_id=${encodeURIComponent(config.selected_version_id || "")}`} className="text-primary">看说明</Link></span></div><RunDescription description={config.description || "请按要求选择材料并开始运行。"} /></CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={1} />{stepTitle}</CardTitle></CardHeader><CardContent className="space-y-4">
      {preparing ? <p role="status">正在读取预选病历…</p> : null}{preselectionError ? <p role="alert" className="text-destructive">{preselectionError}</p> : null}
      {fixedEncounter && records.some(row => row.encounter_id === fixedEncounter.encounter_id && row.version_id === fixedEncounter.version_id) ? <p role="note" className="text-xs text-muted-foreground">已带入病历详情页选定的固定版本；修改选择后将使用新选择的版本。</p> : null}
      {table ? mappingRestore.loading ? <p role="status">正在读取上次运行的设置…</p> : <>
        {mappingRestore.notice ? <p role="note" className="text-sm text-muted-foreground">{mappingRestore.notice}</p> : null}
        <TableReviewPrepare requiredGrouping={config.batch_grouping} skillId={table.skill_id} versionId={table.skill_version_id} canRun={!blocked && !busy}
          preselectedFileId={preselectedFileId || undefined} restoredMapping={mappingRestore.mapping} onPrepared={setPreparedTable} preparationOnly />
      </>
        : recordField ? <RecordSelectionSummary records={records} onEdit={() => setPickerField(String(recordField.key))} onClear={() => clearRecords(String(recordField.key))} /> : null}
      {!table && carriedFileId ? <div className="space-y-2 rounded-md border p-3 text-sm"><p>已带入对话中的文件，将作为本次运行材料。<Button variant="link" onClick={() => setCarriedFileId("")}>移除带入文件</Button></p>{fileFields.length > 1 ? <label>文件用于<select aria-label="带入文件用于" className={selectClass} value={carriedFileKey} onChange={e => setCarriedFileKey(e.target.value)}><option value="">请选择输入</option>{fileFields.map(field => <option key={String(field.key)} value={String(field.key)}>{String(field.label || field.key)}</option>)}</select></label> : null}</div> : null}
      {!table ? <div className="space-y-4" data-testid={flow ? "workflow-input-fields" : "general-input-fields"}>
        <RunInputSections fields={flow ? workflowFields : fields.filter(f => f.type !== "encounter")} enabled={!flow && decisionUserFields(fields).length > 0} renderField={raw => {
          const field = raw as Record<string, unknown>; const key = String(field.key);
          const recordFocus = (key === "focus_scope" || key === "focus") && (recordField || flow && workflowFields.some(f => f.type === "encounter" || f.type === "list<encounter>"));
          const type = recordFocus ? "textarea" : String(field.type); const id = flow ? (type === "file" || type === "list<file>" ? `workflow-file-${key}` : `workflow-input-${key}`) : key;
          return <div className="space-y-2" key={key}><Label htmlFor={id}>{recordFocus ? [String(field.label || "").trim()].find(name => name && name !== key) || "关注范围" : String(field.label || key)}{field.required ? " *" : ""}</Label>
            {type === "encounter" || type === "list<encounter>" ? <RecordSelectionSummary max={type === "encounter" ? 1 : BATCH_OBJECT_MAX} records={resources[key] || []} onEdit={() => setPickerField(key)} onClear={() => clearRecords(key)} />
              : type === "file" || type === "list<file>" ? <Input id={flow ? `workflow-file-${key}` : id} type="file" multiple={type === "list<file>"} onChange={e => { if (key === carriedFileKey) setCarriedFileId(""); setFiles(v => ({ ...v, [key]: Array.from(e.target.files || []) })); }} />
              : <RunValueInput id={id} field={{ ...field, type: flow && type === "text" ? "textarea" : type }} value={values[key]} onChange={value => setValues(v => ({ ...v, [key]: value }))} />}
            {field.description ? <p className="text-xs text-muted-foreground">{String(field.description)}</p> : null}</div>;
        }} />
        {flow ? <GeneralInputFields fields={decisionUserFields(fields)} values={values} onChange={(key, value) => setValues(v => ({ ...v, [key]: value }))} /> : null}
        {!flow && !recordField && !fields.length ? <div><Label htmlFor="general-input-text">输入内容</Label><Textarea id="general-input-text" value={String(values._text || "")} onChange={e => setValues(v => ({ ...v, _text: e.target.value }))} /></div> : null}
        {!flow && !recordField && (config.launch_contract?.accepts_file_types?.length || config.launch_contract?.requires_upload) ? <div><Label htmlFor="general-files">输入文件</Label><Input id="general-files" type="file" accept={config.launch_contract?.accepts_file_types?.map(t => `.${t.replace(/^\./, "")}`).join(",")} onChange={e => { setCarriedFileId(""); setFiles(v => ({ ...v, _attachments: Array.from(e.target.files || []) })); }} /></div> : null}
        {recordField && records.length === 1 ? <SupplementaryFilesControl value={supplementary} onChange={setSupplementary} onBusyChange={setSupplementaryBusy} disabled={busy} /> : null}
      </div> : null}
    </CardContent></Card>
    <Card><CardHeader><CardTitle className="flex items-center gap-3 text-base"><Step n={2} />开始运行</CardTitle></CardHeader><CardContent className="space-y-3"><p className="text-sm leading-7 text-muted-foreground">{records.length > 1 ? `选了 ${records.length} 份，会逐份检查。` : ""}运行在后台进行，点了之后可以离开这个页面，回来在“运行记录”里看{records.length > 1 ? "；每份跑完就能先看结果，不用等全部完成" : ""}。</p>
      <RecordRefreshNotice results={refreshResults} />
      {blocked || error ? <p role="alert" className="text-sm text-destructive">{blocked || error}</p> : null}
      {blocked && availability.alternative_versions?.map(version => <p key={version.version_id}><Link className="text-primary underline" href={alternativeUrl(version.version_id)}>改用 {version.label}</Link></p>)}
      <Button size="lg" data-testid="create-run-button" disabled={busy || preparing || Boolean(blocked) || refreshBlocked || Boolean(recordField && !records.length) || Boolean(table && !preparedTable)} onClick={() => void submit()}>{busy ? "正在创建…" : `开始运行${records.length > 1 ? `（${records.length} 份）` : ""}`}</Button>
    </CardContent></Card>
    {pickerField ? <RecordPicker open onOpenChange={open => { if (!open) setPickerField(null); }} skillId={skillId} value={pickerValue} max={activeField?.type === "encounter" ? 1 : BATCH_OBJECT_MAX} onConfirm={selected => {
      setPreselectionError(""); setRefreshBlocked(false); setRefreshResults([]);
      if (recordField) { setRecords(selected); setSupplementary([]); } else setResources(v => ({ ...v, [pickerField]: selected }));
    }} /> : null}
  </div></Main></>;
}
function resourceOnly(row: BatchResource): BatchResource { return { encounter_id: row.encounter_id, version_id: row.version_id }; }
function Step({ n }: { n: number }) { return <span className="flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-sm text-primary-foreground">{n}</span>; }
