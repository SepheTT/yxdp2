import { useEffect, useId, useState } from "react";
import { Button } from "@/components/ui/button";
import EnhancedFilePicker from "@/components/skill-editor/EnhancedFilePicker";
import { PacketCheckItemsReport } from "@/components/skill-run/PacketCheckItemsReport";
import { buildPacketResultModel } from "@/components/skill-run/packet-result-model";
import { ItemDetail } from "@/components/skill-run/packet-result/ItemDetail";
import type { CheckItemsReportValue, PacketReaderReport } from "@/components/skill-run/CheckItemsReport";
import {
  ApiRequestError, getSavedVersionPreview, type AuthoringBridge, type AuthoringWorkspace, type BridgeConfirmation,
  type BridgeManualMaterialItem, type BridgeManualTargetScope, type BridgePreview, type SavedVersionPreviewDetail,
  type WorkspaceTarget,
} from "@/lib/api";
import { blankBasis, lightSignature, type CoreAnswer, type MethodReference, type ReferencePackage } from "@/lib/authoring-light";
import { BridgeGeneratePanel } from "./BridgeGeneratePanel";
import { bridgeError, bridgeMissing, bridgeRetainScopeReceipts, focusBridgeSection } from "./bridge-model";
import { LightCoreEditor } from "./LightCoreEditor";
import { WorkspaceRecordPicker } from "./WorkspaceRecordPicker";
import type { WorkspaceComparisonProps } from "./WorkspaceComparison";
import type { JudgmentBinding, JudgmentDraft } from "./report-blueprint-ui";
import type { WorkspaceConfigurationProps, WorkspaceUi } from "./workspace-ui";
import { CalculationConfiguration, calculationQuoteLabels, type CalculationOptions, type CalculationQuote } from "./checking-calculation-ui";
import { lightAuthoringStyles } from "./light-authoring-styles";
import { bridgeStyles } from "./bridge-styles";

type Question = {
  title: string; prompt: string; answer: CoreAnswer; original_quote?: string;
  no_special_rule?: string; confirmed: boolean; errors: { field: string; message: string }[];
};
type CheckingDraft = {
  base?: WorkspaceTarget;
  revision_text?: string;
  revision_changes?: { key: string; title: string; before: string; after: string }[];
  groups: { title: string; questions: Question[] }[];
  file_ids: string[];
  output_sample_count?: number;
  references?: MethodReference[];
  independent?: boolean;
  display_accepted?: boolean;
  unsupported?: string;
  material_options?: AuthoringBridge;
  material_notice?: string;
  sample?: NonNullable<AuthoringBridge["samples"]>[number];
  calculation?: CalculationOptions;
  calculation_quotes?: Partial<Record<CalculationQuote, string>> | null;
  calculation_suggestions?: {kind: string; quote: string}[];
  reference_packages?: ReferencePackage[];
  needs_calculation_confirmation?: boolean;
  ready?: boolean;
};

function view(workspace?: AuthoringWorkspace) {
  return workspace?.adapter_view as CheckingDraft | undefined;
}

function confirmedAspectIds(draft: CheckingDraft | undefined) {
  const answer = draft?.groups.flatMap(group => group.questions).find(q => q.answer.key === "C1")?.answer;
  return answer?.key === "C1" ? answer.aspects.map(aspect => aspect.id) : [];
}

function initialMaterialChoice(options?: AuthoringBridge, sample?: CheckingDraft["sample"]) {
  const choice = options?.confirmation || options?.suggestions;
  return choice && sample ? { ...choice, target: { ...choice.target, sample_version_ids: [sample.version_id] } } : choice;
}

function sampleReviewKey(choice: BridgeConfirmation) {
  return lightSignature([choice.checkpoint_id, choice.target.source_id, choice.target.scope_proposal_hash,
    choice.target.sample_version_ids, choice.reference_scope, choice.material_selection]);
}

function materialError(reason: unknown) {
  if (!(reason instanceof ApiRequestError) || reason.status < 400 || reason.status >= 500) return bridgeError(reason);
  if (reason.error_code === "workspace_sample_unavailable") return "这份样例已无法查看，请重新选择。";
  if (reason.error_code === "workspace_revision_conflict") return "草稿已在其他页面修改，请刷新后重新核对。";
  if (reason.error_code === "workspace_action_input_invalid") {
    const fields = (reason.raw_detail as {fields?: string[]})?.fields || [];
    if (fields.some(field => field === "confirmation.object_unit" || field.startsWith("confirmation.target."))) {
      return "请重新核对检查范围、判断单位和所选样例。";
    }
    if (fields.includes("version_id")) return "样例选择无效，请重新选择。";
  }
  return bridgeError(reason, undefined, reason.message);
}

function Configuration({ draft, disabled, setShape, action, renderReport }: WorkspaceConfigurationProps) {
  const saved = view(draft.workspace);
  const [groups, setGroups] = useState(saved?.groups || []);
  const [independent, setIndependent] = useState(saved?.independent === true);
  const [display, setDisplay] = useState(saved?.display_accepted === true);
  const [judgment, setJudgment] = useState<JudgmentBinding & { previousColumns: number }>();
  const [references, setReferences] = useState<MethodReference[]>(saved?.references || []);
  const [fileIds, setFileIds] = useState(saved?.file_ids || []);
  const [pickFiles, setPickFiles] = useState(false);
  const [retained, setRetained] = useState<string[]>(saved?.base && saved.calculation_quotes ? confirmedAspectIds(saved) : []);
  const [error, setError] = useState<{ action: string; message: string }>();
  const [options, setOptions] = useState(saved?.material_options);
  const [choice, setChoice] = useState(() => initialMaterialChoice(saved?.material_options, saved?.sample));
  const [reviewedSample, setReviewedSample] = useState<string>();
  const [attempted, setAttempted] = useState(false);
  const [operation, setOperation] = useState("");
  const [requirementsChanged, setRequirementsChanged] = useState(false);
  const [calculate, setCalculate] = useState(!!saved?.calculation_quotes);
  const [calculationQuotes, setCalculationQuotes] = useState(saved?.calculation_quotes || {});

  useEffect(() => {
    setGroups(saved?.groups || []);
    setReferences(saved?.references || []);
    setFileIds(saved?.file_ids || []);
    setIndependent(saved?.independent === true);
    setDisplay(saved?.display_accepted === true);
    setCalculate(!!saved?.calculation_quotes);
    setCalculationQuotes(saved?.calculation_quotes || {});
  }, [saved?.groups, saved?.references, saved?.file_ids, saved?.independent, saved?.display_accepted, saved?.calculation_quotes]);

  useEffect(() => {
    if (!judgment || !draft.workspace?.report_blueprint) return;
    const part = draft.workspace.report_blueprint[judgment.outline].parts.find(item => item.id === judgment.part_id);
    if (part?.kind === "ledger" && part.judgment_columns.length > judgment.previousColumns) setJudgment(undefined);
  }, [draft.workspace?.report_blueprint, judgment]);

  const description = saved?.material_options;
  useEffect(() => {
    if (!description) { setChoice(undefined); setOptions(undefined); return; }
    setOptions(description);
    setChoice(current => current?.checkpoint_id === description.checkpoint_id
      ? current : initialMaterialChoice(description, saved?.sample));
  }, [description, saved?.sample]);

  if (!saved) return <p>保存工作说明后，再核对本次要求。</p>;
  if (saved.unsupported) return <p role="status" className="rounded-md bg-warning-bg p-3 text-warning-fg">{saved.unsupported}</p>;

  const questions = groups.flatMap(group => group.questions);
  const scopeFields = questions.filter(q => q.confirmed).map(q => q.answer.key);
  const aspects = questions.find(q => q.answer.key === "C1")?.answer;
  const standards = questions.find(q => q.answer.key === "C3")?.answer;
  const labels = questions.find(q => q.answer.key === "C10")?.answer;
  const records = questions.find(q => q.answer.key === "C4")?.answer;
  const packageWarnings = options?.sources.find(source => source.id === choice?.target.source_id)?.reference_package_warnings;
  const reviewKey = choice && sampleReviewKey(choice);
  const savedReviewKey = saved.ready && options?.confirmation && sampleReviewKey(options.confirmation);
  const needsSampleReview = !!reviewKey && reviewedSample !== reviewKey && savedReviewKey !== reviewKey;

  function goToQuestion(key: string) {
    const target = document.getElementById(`workspace-question-${key}`);
    const group = target?.closest("details");
    if (group) group.open = true;
    target?.scrollIntoView?.({ block: "start" });
  }

  // Editing an item is the author's own wording: it keeps the item's confirmation
  // (and never clears other items). Only the checkbox changes the confirmation.
  function changeQuestion(answer: CoreAnswer, confirmed?: boolean) {
    setRequirementsChanged(true);
    setShape({ pending_confirmation: true });
    setGroups(all => all.map(group => ({ ...group, questions: group.questions.map(q => q.answer.key === answer.key
      ? { ...q, answer, confirmed: confirmed ?? q.confirmed } : q) })));
  }

  function changeChoice(next: BridgeConfirmation) {
    setShape({ pending_confirmation: true });
    setChoice(current => bridgeRetainScopeReceipts(current ?? null, next));
  }

  async function request<T>(name: string, payload: Record<string, unknown> = {}) {
    setError(undefined);
    setOperation(name);
    try { return await action<T>(name, payload); }
    catch (reason) { setError({ action: name, message: materialError(reason) }); throw reason; }
    finally { setOperation(""); }
  }

  async function suggest(name: string, payload?: Record<string, unknown>) {
    try {
      const result = await request<AuthoringBridge>(name, payload);
      if (result) setOptions(result);
      return null;
    } catch (reason) {
      return materialError(reason);
    }
  }

  function addJudgment(outline: JudgmentBinding["outline"], part_id: string, { title, rule }: JudgmentDraft) {
    if (aspects?.key !== "C1" || standards?.key !== "C3") return;
    const editor_id = crypto.randomUUID();
    const part = draft.workspace?.report_blueprint?.[outline].parts.find(item => item.id === part_id);
    setJudgment({ outline, part_id, editor_id, previousColumns: part?.kind === "ledger" ? part.judgment_columns.length : 0 });
    changeQuestion({ ...aspects, aspects: [...aspects.aspects, { id: editor_id, label: title }] }, false);
    changeQuestion({ ...standards, standards: [...standards.standards, { ...blankBasis(editor_id), mode: "own", method: rule }] }, false);
    goToQuestion("C3");
    requestAnimationFrame(() => document.getElementById("basis-method-" + editor_id)?.focus());
  }

  // confirmChange: the author confirms the one located edit; every other item keeps its confirmation.
  async function save(confirmChange = false) {
    const aspectIds = aspects?.key === "C1" ? aspects.aspects.map(item => item.id) : [];
    await request("save_requirements", {
      answers: questions.map(({ answer }) => answer.key === "C3"
        ? { ...answer, standards: answer.standards.filter(rule => aspectIds.includes(rule.aspect_id)) } : answer),
      confirmed: confirmChange ? questions.map(q => q.answer.key) : scopeFields,
      quotes: Object.fromEntries(questions.flatMap(q => q.original_quote ? [[q.answer.key, q.original_quote]] : [])),
      file_ids: fileIds, independent: calculate ? false : independent, display_accepted: display,
      ...(calculate ? {calculation_quotes: Object.fromEntries(Object.entries(calculationQuotes).filter(([, quote]) => quote.trim()))} : {}),
      retain_aspect_ids: confirmChange ? aspectIds : retained.filter(id => aspectIds.includes(id)),
      ...(judgment && aspectIds.includes(judgment.editor_id) && { report_judgment: {
        outline: judgment.outline, part_id: judgment.part_id, editor_id: judgment.editor_id,
      } }),
    });

    setRequirementsChanged(false);
    setShape(undefined);
  }

  // A revision whose edit was located in one item: only that item waits; the full form stays one click away.
  const changes = saved.revision_changes || [];
  const pendingQuestions = saved.groups.flatMap(group => group.questions).filter(q => !q.confirmed || q.errors.length);
  const changeIssues = pendingQuestions.flatMap(q => q.errors.filter(issue => issue.field !== "confirmed"));
  const located = changes.length > 0 && pendingQuestions.every(q => changes.some(change => change.key === q.answer.key));
  const requirementsForm = (
    <fieldset disabled={disabled} className="bl-stack">
      {!!saved.output_sample_count && <p className="text-sm">已保留 {saved.output_sample_count} 份结果示例。</p>}
      {judgment && <p role="status">请核对新增检查项和判断标准，再保存核对要求。</p>}
      {groups.map((group, index) => <details key={group.title} className="bl-card p-4" open={index === 0 || undefined}>
        <summary className="cursor-pointer font-semibold">{group.title}</summary>
        {group.questions.map(q => <section key={q.answer.key} id={`workspace-question-${q.answer.key}`} className="mt-4 space-y-2">
          <h3 className="font-medium">{q.prompt}</h3>
          {q.original_quote && <blockquote className="b2-source-quote whitespace-pre-wrap">{q.original_quote}</blockquote>}
          <LightCoreEditor answer={q.answer} onChange={answer => changeQuestion(answer)}
            aspects={aspects?.key === "C1" ? aspects.aspects : []} labels={labels?.key === "C10" ? labels.labels : []}
            files={references} packages={saved.reference_packages || []} packageWarnings={packageWarnings}
            confirmedScopes={scopeFields} onSources={() => setPickFiles(true)}
            onGo={goToQuestion} onAdded={id => document.getElementById(id)?.focus()}
            errorId={`workspace-question-error-${q.answer.key}`} invalidFields={q.errors.map(e => e.field)} />
          {q.answer.key === "C1" && saved.base && q.answer.aspects.map(aspect => <label className="block text-sm" key={aspect.id}>
            <input type="checkbox" checked={retained.includes(aspect.id)}
              onChange={event => setRetained(ids => event.target.checked ? [...ids, aspect.id] : ids.filter(id => id !== aspect.id))} />
            {" "}把“{aspect.label}”与上一版同一项对照
          </label>)}
          {q.errors.length > 0 && <ul id={`workspace-question-error-${q.answer.key}`} className="text-sm text-warning-fg">
            {q.errors.map((issue, i) => <li key={i}>{issue.message}</li>)}
          </ul>}
          <label className="block text-sm">
            <input type="checkbox" checked={q.confirmed} onChange={event => changeQuestion(q.answer, event.target.checked)} />
            {" "}我看过了，这一项就按上面这样检查
          </label>
        </section>)}
        {index === 0 && !calculate && <label className="mt-4 block text-sm">
          <input type="checkbox" checked={independent} onChange={event => { setIndependent(event.target.checked); setShape({ pending_confirmation: true }); }} />
          {" "}每条原始记录独立出结果，同一病历的其他记录可以作参考
        </label>}
        {index === 2 && <div className="mt-4 space-y-2">
          <Button type="button" variant="outline" onClick={() => setPickFiles(true)}>从资料库选择依据</Button>
          {references.map(file => <div key={file.file_id} className="flex items-center gap-2 text-sm">
            <span>{file.name}</span>
            <Button type="button" variant="ghost" size="sm" onClick={() => {
              setReferences(old => old.filter(item => item.file_id !== file.file_id));
              setFileIds(old => old.filter(id => id !== file.file_id));
              setShape({ pending_confirmation: true });
            }}>移除</Button>
          </div>)}
        </div>}
        {index === 3 && <label className="mt-4 block text-sm">
          <input type="checkbox" checked={display} onChange={event => { setDisplay(event.target.checked); setShape({ pending_confirmation: true }); }} />
          {" "}逐条列出需要查看的项目，通过的项目只计数
        </label>}
      </details>)}
      <details className="bl-card space-y-3 p-4" open={saved.needs_calculation_confirmation || calculate || undefined}>
        <summary className="font-semibold">按时段合并后逐段检查</summary>
        <label className="block text-sm">
          <input type="checkbox" checked={calculate} onChange={event => {
            const enabled = event.target.checked;
            setCalculate(enabled);
            setShape({pending_confirmation:true});
            if (enabled) setCalculationQuotes(current => ({
              ...Object.fromEntries((saved.calculation_suggestions || []).filter(s => s.kind in calculationQuoteLabels)
                .map(s => [s.kind, s.quote])),
              ...current,
            }));
          }}/> 先算时间线，再对每个分段分别判断
        </label>
        {calculate && <>
          <p className="text-sm">在检查方式中确认合并口径，再从自己的说明中引用以下原话。</p>
          {Object.entries(calculationQuoteLabels).map(([key, label]) => <label className="block text-sm" key={key}>
            {label}
            <textarea className="block w-full rounded-md border bg-background p-2" maxLength={1000}
              value={calculationQuotes[key as CalculationQuote] || ''} onChange={event => {
                setCalculationQuotes({...calculationQuotes, [key]: event.target.value});
                setShape({pending_confirmation:true});
              }}/>
          </label>)}
        </>}
      </details>
      <Button type="button" variant="outline" onClick={() => void save().catch(() => undefined)}>保存核对要求</Button>
    </fieldset>
  );

  return <div className="bl-stack [--bl-border:var(--border)] [--bl-muted:var(--muted-foreground)] [--bl-raised:#F4F8FE]">
    <style>{lightAuthoringStyles}{bridgeStyles}</style>
    {saved.revision_text && <details><summary>修订后的工作说明</summary><p className="whitespace-pre-wrap">{saved.revision_text}</p></details>}
    {located && <section aria-label="核对这处改动" className="bl-card space-y-3 p-4">
      <h3 className="font-semibold">这次只改了“{changes.map(change => change.title).join("”“")}”，其余检查要求保持原样</h3>
      {changes.map((change, index) => <div key={index} className="space-y-1 text-sm">
        <p><span className="font-medium">改前：</span>{change.before}</p>
        <p><span className="font-medium">改后：</span>{change.after}</p>
      </div>)}
      {changeIssues.length > 0 && <ul className="text-sm text-warning-fg">
        {changeIssues.map((issue, index) => <li key={index}>{issue.message}</li>)}
      </ul>}
      {pendingQuestions.length === 0 ? <p role="status" className="text-sm">已确认这处改动。</p>
        : requirementsChanged ? <p className="text-sm">你已在下方修改了要求，请在下方核对后保存。</p>
        : <Button type="button" disabled={disabled} onClick={() => void save(true).catch(() => undefined)}>请确认这处改动</Button>}
    </section>}
    {located ? <details className="bl-card p-4" open={changeIssues.length > 0 || undefined}><summary className="cursor-pointer font-semibold">查看或修改全部检查要求</summary>{requirementsForm}</details>
      : requirementsForm}
    {pickFiles && <EnhancedFilePicker open referenceDocumentsOnly authoringBindableOnly maxFiles={100}
      excludeFileIds={new Set(fileIds)} onClose={() => setPickFiles(false)} onConfirm={selection => {
        setReferences(old => [...old, ...selection.map(({ file }) => ({
          file_id: file.file_id, name: file.original_name, category: "参考资料", version: "", version_label: "当前可用版本",
        }))]);
        setFileIds(old => [...old, ...selection.map(({ file }) => file.file_id)]);
        setPickFiles(false);
        setShape({ pending_confirmation: true });
      }} />}
    {saved.material_notice && <p role="status">{saved.material_notice}</p>}
    {error && (!options || !choice || error.action === "save_requirements") && <p role="alert" className="text-danger-fg">{error.message}</p>}
    {renderReport?.({ addCheck: !judgment && aspects?.key === "C1" && standards?.key === "C3" ? addJudgment : undefined })}
    {saved.calculation && <CalculationConfiguration options={saved.calculation}
      aspects={aspects?.key === 'C1' ? aspects.aspects : []}
      labels={labels?.key === 'C10' ? labels.labels : []} disabled={disabled}
      workspaceRevision={draft.workspace?.workspace_revision} base={saved.base}
      requirementsPending={requirementsChanged || questions.some(question => !question.confirmed)}
      onChange={() => setShape({pending_confirmation:true})}
      onNarrow={facts => {
        if (records?.key === "C4") {
          changeQuestion({...records, facts, overview:"unused", limit:""}, false);
          for (const q of questions) {
            if (q.answer.key === "C3" || q.answer.key === "C7") changeQuestion(q.answer, false);
          }
        }
        goToQuestion("C4");
      }}
      onPreview={(choices, comparison_material) => request('preview_calculation', {choices, comparison_material})}
      onConfirm={async (choices, preview_hash, label_categories, comparison_material) => {
        await request('confirm_material', {choices, preview_hash, label_categories, comparison_material});
        setShape(undefined);
      }}/>}
    {options && choice && <section className="space-y-3" aria-label="核对试跑材料">
      <h3 className="text-lg font-semibold">需要查看哪些病历内容</h3>
      <BridgeGeneratePanel draftId={draft.form_draft_id} data={saved.sample ? { ...options, samples: [saved.sample] } : options}
        value={choice} disabled={disabled} attempted={attempted} onChange={changeChoice} workspaceMode
        needsSampleReview={needsSampleReview}
        onSample={async sample => { await request("select_sample", { version_id: sample.versionId }); }}
        onEditTarget={() => document.getElementById("workspace-question-C2")?.scrollIntoView()}
        onEditWords={() => document.getElementById("workspace-question-C10")?.scrollIntoView()}
        onSuggestTarget={async () => { await suggest("suggest_scope", options.target_source_preference
          ? { source_id: options.target_source_preference } : {}); }}
        onManualTarget={(manual_scope: BridgeManualTargetScope) => suggest("suggest_scope", { manual_scope })}
        targetSuggesting={operation === "suggest_scope"}
        onSourcePreferenceChange={async source_id => {
          const reset: BridgeConfirmation = { ...choice, object_unit: null,
            target: { source_id, mode: null, exact_names: [], sample_version_ids: [] } };
          delete reset.material_selection;
          if (!await suggest("choose_source", { source_id, confirmation: reset })) {
            changeChoice({ ...reset, target: { ...reset.target, sample_version_ids: saved.sample ? [saved.sample.version_id] : [] } });
          }
        }}
        onSuggest={async () => { await suggest("suggest_references"); }} suggesting={operation === "suggest_references"}
        onSuggestMaterials={async () => { await suggest("suggest_materials", { confirmation: choice }); }}
        onManualMaterial={(manual_item: BridgeManualMaterialItem) => suggest("suggest_materials", { confirmation: choice, manual_item })}
        suggestingMaterials={operation === "suggest_materials"}
        onPreview={async sample_version_id => {
          const result = await request<BridgePreview>("preview_scope", { sample_version_id, confirmation: choice });
          if (!result) throw new Error("样例无法查看");
          setReviewedSample(sampleReviewKey(choice));
          const ref = result.scope_receipt_ref;
          if (ref) setChoice(current => current && ({ ...current, target: { ...current.target,
            scope_receipt_refs: { ...current.target.scope_receipt_refs,
              [sample_version_id]: { scope_key: ref.scope_key, hash: ref.hash, receipt_hash: ref.receipt_hash } },
          } }));
          return result;
        }} />
      <Button type="button" variant="outline" disabled={disabled} onClick={() => {
        setAttempted(true);
        const [missing] = bridgeMissing(options, choice, needsSampleReview);
        if (missing) {
          setError({ action: "confirm_material", message: missing.message });
          focusBridgeSection(missing.section);
          return;
        }
        void request("confirm_material", { confirmation: choice }).then(() => setShape(undefined)).catch(() => undefined);
      }} aria-describedby={error?.action === "confirm_material" ? "workspace-confirm-material-error" : undefined}>确认试跑材料</Button>
      {error && error.action !== "save_requirements" && <p id="workspace-confirm-material-error" role="alert" className="text-danger-fg">{error.message}</p>}
    </section>}
  </div>;
}

function packet(preview: SavedVersionPreviewDetail): PacketReaderReport | undefined {
  const result = preview.workspace_result;
  if (result && "schema_version" in result && result.schema_version === "check_items/v1") {
    return { ...result, packet_presentation: preview.packet_presentation, result_completion: preview.result_completion };
  }
}

function Comparison({ comparison }: WorkspaceComparisonProps) {
  const [open, setOpen] = useState(false);
  const [reports, setReports] = useState<CheckItemsReportValue[]>();
  const [failed, setFailed] = useState(false);
  const [selected, setSelected] = useState<string>();
  const heading = useId();
  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setFailed(false);
    setReports(undefined);
    void Promise.all([comparison.before_run_id, comparison.after_run_id].map(async run => {
      const preview = await getSavedVersionPreview(run, controller.signal);
      const report = packet(preview);
      if (preview.run_id !== run || !report) throw new Error("unavailable");
      return report;
    })).then(result => { if (!controller.signal.aborted) setReports(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [open, comparison.before_run_id, comparison.after_run_id]);

  const sides = reports?.map(report => ({ report, items: new Map(buildPacketResultModel(report).entries.map(
    entry => [`${entry.item.object_id}:${entry.item.check_id}`, entry])) }));
  const selectedRow = comparison.groups.flatMap(group => group.rows).find(row => (row.after[0] || row.before[0]) === selected);
  return <details className="space-y-3 rounded-md border p-4" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="cursor-pointer font-medium">逐项对照改前和改后</summary>
    {open && (failed ? <p role="alert">目前无法同时读取两份结果。</p> : !sides ? <p role="status">正在读取结果…</p> : <>
      <div className="grid grid-cols-2 gap-4 font-semibold"><p>改前</p><p>改后</p></div>
      {!comparison.groups.some(group => group.rows.length) && <p>结论及出处没有变化。</p>}
      {comparison.groups.flatMap(group => group.rows.map(row => {
        const ids = [row.before, row.after], key = row.after[0] || row.before[0];
        return <button type="button" className="grid w-full grid-cols-2 gap-4 rounded border p-3 text-left"
          key={key} onClick={() => setSelected(key)}>
          {ids.map((entries, index) => <span key={index}>
            {!entries.length && "本次没有此项"}
            {entries.map(id => {
              const entry = sides[index].items.get(id);
              return entry && <span className="block" key={id}>
                {entry.object.name} · {entry.aspect.label} · {entry.item.conclusion || entry.reason}
              </span>;
            })}
          </span>)}
        </button>;
      }))}
      {selectedRow && <div className="grid grid-cols-2 gap-4">
        {[selectedRow.before, selectedRow.after].map((ids, index) => {
          const { report, items } = sides[index];
          return <div key={index}>{!ids.length && <p>本次没有此项。</p>}
            {ids.map((id, position) => {
              const entry = items.get(id);
              if (entry?.category === "no_concern" || entry?.category === "not_applicable") {
                return <p key={id}>{entry.object.name} · {entry.item.conclusion}</p>;
              }
              return <ItemDetail key={id} entry={entry} report={report} headingId={`${heading}-${index}-${position}`} expanded />;
            })}
          </div>;
        })}
      </div>}
    </>)}
  </details>;
}

export const checkingWorkspaceUi: WorkspaceUi = {
  materialName: "病历",
  noResult: "这次没有可查看的检查结果。可以更换材料或重试。",
  markPlaceholder: "例：请核对这条记录的原文和判断依据。",
  step: () => "materials",
  editableShape: () => undefined,
  savedShape: () => undefined,
  ready: (workspace, shape) => view(workspace)?.ready === true && !shape?.pending_confirmation,
  revision: workspace => view(workspace)?.base,
  markable: unit => {
    const part = unit.reader_parts as {status?: string; calculation?: unknown} | undefined;
    return !!part?.calculation || ["issue", "manual_required", "not_checked"].includes(part?.status || "");
  },
  revisionAction: "open_revision",
  cancelRevisionAction: "cancel_revision",
  configOwnsMaterial: true,
  Picker: WorkspaceRecordPicker,
  Configuration,
  renderResult: (preview, options) => {
    const report = packet(preview);
    return report ? <>
      <PacketCheckItemsReport report={report} inProgress={preview.status === "running"} readOnly countNormal />
      {options?.onReviseCurrent && report.calculation_segments?.objects.length === 0 &&
        <Button variant="outline" onClick={options.onReviseCurrent}>回到当前版本修改计算口径</Button>}
    </>
      : null;
  },
  Comparison,
};
