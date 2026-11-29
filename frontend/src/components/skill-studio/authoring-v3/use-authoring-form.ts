"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { saveAuthoringAssistEdit, switchAuthoringCreationRoute } from "@/lib/api";
import { ApiRequestError, adoptRecordQuestionnaire, createAuthoringForm, generateAuthoringForm, getAuthoringForm, reopenAuthoringForm, prepareAuthoringForm, updateAuthoringForm,
  confirmAuthoringQuestion, confirmAuthoringQuestionGroup, completeAuthoringQuestionnaire, confirmAuthoringShape } from "@/lib/api";
import type { QuestionnaireEdit, AuthoringQuestion, AuthorShapeValue, QuestionGroup, ConfirmQuestionGroupRequest } from "@/lib/api";
import type { AuthoringFormApplyResult, AuthoringFormDraft, AbilityAuthoringFormInput, AuthoringFormInput, AuthoringFormPrepared, PrepareAuthoringFormRequest } from "@/lib/api";
import { capabilityEditorBlockedLabel } from "@/lib/capability-editor";
import { emptyForm } from "./form-content";
import { emptyWorkflowForm } from "./workflow-cards/workflow-form-model";

// Legacy input shapes have equivalent optional defaults; JSON key order is not an edit.
// Save acknowledgements adopt the server's complete canonical form below.
function same(a: AuthoringFormInput, b: AuthoringFormInput) {
  function normalized(form: AuthoringFormInput) {
    return form.mode === 'workflow' ? { ...form, cards: { ...form.cards,
      start_fields: form.cards.start_fields.map(f => ({ ...f, options: f.options || [] })),
      steps: form.cards.steps.map(s => ({ ...s, inputs: Object.fromEntries(Object.entries(s.inputs).map(([key, binding]) => [key, { ...binding, transform: binding.transform ?? null }])) })),
    } } : { ...form, mode: 'ability', asset_operations: (form.asset_operations || []).map(o => ({...o, file_id: o.file_id ?? null, target_ref: o.target_ref ?? null, before_sha256: o.before_sha256 ?? null, confirmed: o.confirmed ?? false})), processing: form.processing || 'material', record_variant: form.record_variant || 'general_record_check' };
  }
  function ordered(value: unknown): unknown {
    if (Array.isArray(value)) return value.map(ordered);
    if (value && typeof value === 'object') return Object.fromEntries(Object.entries(value).sort(([a], [b]) => a.localeCompare(b)).map(([key, item]) => [key, ordered(item)]));
    return value;
  }
  return JSON.stringify(ordered(normalized(a))) === JSON.stringify(ordered(normalized(b)));
}
function isAbility(form: AuthoringFormInput): form is AbilityAuthoringFormInput { return form.mode !== "workflow"; }

/** A first workflow form opened from an ability form starts from the words the author already wrote there. */
function workflowFrom(previous: AuthoringFormInput) {
  const { input, checks, steps, output, basis, notes } = previous;
  const purpose = previous.authoring_entry?.original_text || [previous.purpose, input, checks, steps, output, basis, notes]
    .map(part => part.trim()).filter(Boolean).join("\n\n");
  const common = { purpose, input, checks, steps, output, basis, notes };
  return { ...emptyWorkflowForm(), ...common, name: previous.name, assets: previous.assets, basis_file_ids: previous.basis_file_ids,
    ...(previous.authoring_entry ? {authoring_entry: {...previous.authoring_entry, route: 'workflow' as const}} : {}) };
}
/** The table check gate may arrive directly or inside a platform-issues response. */
export function hasTableChecksIssue(value: unknown): boolean {
  if (value === "form_table_checks_required") return true;
  if (Array.isArray(value)) return value.some(hasTableChecksIssue);
  if (!value || typeof value !== "object") return false;
  const item = value as Record<string, unknown>;
  return [item.code, item.error_code, item.issues, item.detail, item.raw_detail].some(hasTableChecksIssue);
}
export function formError(error: unknown) {
  if (error instanceof ApiRequestError) {
    if (error.status === 404) return "无法读取填写内容或当前服务尚未提供填写页接口，请确认链接和服务版本。原文仍保留在本页。";
    if (error.status === 410) return "生成准备已过期，请重新核对；已保存的原稿仍保留。";
    if (error.status === 403) return "你目前没有执行这项操作的权限。原文仍保留在本页。";
    if (hasTableChecksIssue(error)) return "表格检查项还没整理好，请回到 ② 重新整理，成功后再试跑。";
    const code = error.error_code || error.detail || error.message;
    const messages: Record<string, string> = {
      content_release_managed: capabilityEditorBlockedLabel("content_release_managed")!,
      assist_edit_changed: "这段正文已变化。请直接编辑原文，或请助手重新核对。",
      workflow_return_batch_single_ineligible: "这个版本暂不能用于逐份汇总。请核对输入和结果样子，病历检查还需完成管理员批准。",
      form_version_source_unavailable: "这个版本的填写原稿无法恢复。",
      legacy_authoring_read_only: "这类能力已改到“新建技能”里创建，这里不能再保存。原文仍保留在本页，可复制后去新建技能。",
      form_preserved_body_required: "请填写正文。",
      form_preserved_assets_unsupported: "这个技能导入时只有正文、没有附件，沿用原设置时不能添加附件；请移除附件后重新核对。",
      form_preserved_unavailable: "暂时读不到原版本的设置，不能在表单里修改；请稍后重试，仍不行请联系管理员。",
      form_platform_issues: "平台目前做不到的要求还未解决，请重新核对并按提示修改后生成。原文仍保留在本页。",
      candidate_invalid: "生成的草稿没有通过平台检查，未保存为新版本。请重新核对后再生成；仍失败请联系管理员查看服务日志。原文仍保留在本页。",
      form_platform_check_unavailable: "暂时无法核对平台是否支持这些要求，请稍后重新核对再生成。",
      batch_flow_out_of_scope: "目前支持一套只读技能逐份或逐行处理，再汇总。多技能串联、发消息、写回、跨对象关联和复杂分支需要另外安排。",
      batch_flow_confirm_single_required: "请先选定已发布的单份技能版本，并确认这三步工作。",
      batch_flow_grouping_required: "请确认每行一份，还是同一编号的多行合成一份。",
      batch_flow_summary_required: "请写下最后要怎样汇总。",
      batch_flow_report_contract_required: "这个技能还没有可汇总的结果栏目，请先在单份技能里确认结果样子。",
      batch_flow_extra_inputs_unsupported: "这个技能还需要额外输入，目前的逐份流程无法完整传入。请先调整单份技能。",
      batch_flow_published_readonly_required: "只能选已正式发布、没有外部写入的单份技能。",
      batch_flow_owner_required: "只能试跑或发布你自己的个人只读批量流程。",
      batch_flow_author_required: "需要有效的作者账号才能试跑或发布批量流程。",
      form_prepare_required: "请先核对当前填写内容，再生成草稿。",
      form_review_required: "检查项核对已失效，请重新核对后生成。",
      form_catalog_changed: "平台可用操作已变化，请重新核对填写内容后生成。",
      form_revision_conflict: "原流程的保存内容已变化，不能自动回填。新能力仍保留，请回原流程核对。",
      workflow_return_step_changed: "原流程的这一步已修改，不能自动回填。新能力仍已保存，请回流程核对后选择。",
      workflow_return_parent_changed: "原流程已修改，不能自动回填。新能力仍已保存，请回流程核对后选择。",
      workflow_return_version_unrelated: "这个版本不属于本次新建能力，请回原流程重新核对。",
      workflow_return_conflict: "返回记录已变化，请重新读取原流程；新能力仍已保存。",
      workflow_skill_unavailable: "能力尚未发布或当前不能用于流程，请发布后再返回。",
      form_source_changed: "填写内容或文件已变化，请重新生成并试跑。",
      form_preview_mismatch: "这次试跑与当前草稿版本不一致，请重新试跑。",
      UNSUPPORTED_EXTENSION: "这种文件类型暂不支持，请使用常见文档或 .py、.sh、.js、.mjs 文字脚本。",
      AUTHORING_UPLOAD_USER_SCOPE_REQUIRED: "随附文件需要保存在个人文件库，请重新选择上传位置。",
      form_duplicate_asset_path: "文件落点重名，或使用说明超过一份。请调整文件用途或移除重复文件后重试。",
      form_asset_name_invalid: "文件名称不能用于目录，请改用普通文件名后重新上传。",
      form_script_extension_invalid: "这种脚本文件类型暂不支持，请使用平台支持的文字脚本。",
      asset_delete_confirmation_required: "已移除的随附文件仍在上一版能力目录中，请在下方确认从新版本删除，再重新核对。",
      asset_replace_required: "同名文件不能自动覆盖，请选择原目录文件并明确替换。",
      asset_operation_target_hash_invalid: "文件目标或旧内容已变化，请重新核对；本页修改仍保留。",
      asset_upload_drift: "文件内容已变化，请重新核对和试跑。",
      asset_file_not_accessible: "所选文件已归档或无权读取，请重新选择。",
      asset_path_collision: "文件落点重名，请显式替换原文件。",
      asset_upload_text_required: "脚本和使用说明需要严格 UTF-8 文本。",
      asset_role_change_requires_explicit_operation: "更改文件用途需要先确认删除原落点，再添加到新落点。",
      form_asset_unavailable: "无法读取随附文件，请检查文件是否仍可用。",
      form_file_not_accessible: "所选文件当前无法访问，请移除或重新选择。",
      resource_not_ready: "所选依据资料尚未准备好，请稍后重试或重新选择。",
      bundle_file_too_large: "某份文本文件过大，请减小文件后重试。",
      bundle_too_large: "随附文本总量过大，请减少文件后重试。",
      form_basis_not_reference: "所选依据资料不是已分类的正式参考资料，请在资料库核对文档类型后重新选择。",
      resource_not_accessible: "所选依据资料不存在、已归档或当前账号无权绑定，请移除后重新选择。",
      resource_binding_invalid: "所选依据资料当前不能绑定，请移除后重新选择。",
      resource_access_denied: "所选资料当前账号无权使用，请移除后重新选择。",
      resource_change_requires_new_object: "当前运行方式还不能在这个入口更换资料，请保留原资料。",
      reference_change_runtime_unsupported: "这个技能的运行方式还不能试跑草稿新资料，请保留原资料。",
      reference_source_changed_regenerate_required: "草稿已变化，请重新生成并用当前资料试跑。",
      reference_published_baseline_changed: "正式版本或资料已变化，请保留草稿原文，从当前已发布版重新核对资料。",
      reference_file_mapping_unavailable: "正式依据中有资料缺少文件映射，请先在资料库补齐，不能将它自动当作删除。",
      reference_basis_malformed: "候选资料快照不完整，请重新生成并试跑。",
      basis_bound_with_other_role: "所选资料已作为样例或其他用途绑定，不能直接转为依据，请先核对资料用途。",
      form_previous_generation_pending: "上一次生成还没有结束，请稍后刷新页面再核对。",
      form_check_selection_invalid: "检查项范围的设置已失效，请重新核对检查项后再试。",
      form_catalog_unavailable: "暂时无法核对平台能力，请稍后重试。",
      form_mode_change_requires_new_form: "已生成过版本的填写内容不能切换能力/流程，请新建一份。",
      form_archived: "这份填写内容已归档，不能再修改。",
      questionnaire_runtime_not_open: "这份创建草稿尚未开放生成运行版本，请继续核对并保存完整草稿。",
      questionnaire_light_answer_invalid: "请按题内提示补充后，再点“确认这一题”。已填写的内容会保留。",
      questionnaire_light_supplement_invalid: "先写一条补充做法；不填写也可以继续完成。采用前请先确认主要要求。",
      questionnaire_platform_readonly: "系统统一处理的说明无需填写、无需确认。",
      questionnaire_light_scope_at_core: "要改变检查范围，请回对应的主要问题修改并重新确认。",
      questionnaire_light_labels_at_core: "要增加或修改结论词，请回“结果用词”修改并重新确认。",
      questionnaire_readback_changed: "服务器中的问题、正文或出处已有变化。请保留本页输入，重新读取并比较后再确认。",
      questionnaire_source_changed: "资料无法读取或版本已变化，请重新选择原条款并核对适用范围。",
      questionnaire_host_fields_readonly: "已采用正文只能回到对应问题修改并重新确认。",
      questionnaire_incomplete: "仍有未核对的问题或输出样式，请按未解决目录逐条补充。",
      questionnaire_bindings_unexpanded: "请先登记本题所需字段和情形；确实不涉及时请填写原因和影响范围。",
      questionnaire_answer_scope_required: "请填写本次决定、适用范围和前提，再保存候选。",
      questionnaire_na_reason_required: "请说明为什么不涉及，以及这一决定的影响范围。",
      questionnaire_labels_unconfirmed: "请先回到②逐个确认允许的结论词，再确认样式。",
      questionnaire_shape_business_labels_changed: "样式包含尚未在②确认的业务结论词，请先核对对应问题。",
      questionnaire_capacity_exceeded: "草稿内容或历史超过容量，未截断任何已保存内容。请联系管理员核对。",
      questionnaire_capacity_or_input_invalid: "内容、字符或确认历史超出允许容量或格式；没有截断已保存的草稿，请核对后重试。",
      questionnaire_body_capacity_exceeded: "已确认正文超出现有表单容量，本次没有写入；请联系管理员核对，不会截断正文。",
      questionnaire_source_context_required: "请展开相关前提、表头和脚注，并明确确认适用范围。",
      questionnaire_scope_dependants_remain: "这项内容仍被其他登记项或补充问题引用，请先处理这些依赖再停止检查。",
      questionnaire_aspect_required: "至少保留一个实际检查方面，并确认任务与清单。",
      questionnaire_empty_inventory_reason_required: "必要字段清单仍为空，请先补登记；确实没有时，请明确说明理由并确认。",
      questionnaire_scope_unresolved: "本表成员的关联范围尚未明确。请回登记表声明当前名单，再保存本表候选。",
      questionnaire_explicit_scenarios_required: "字段的适用情形尚未选择；请选择具体情形，确实不涉及时说明理由与影响。",
      questionnaire_exception_protected: "本次范围包含独立答案或待定例外。请保留它，或在单独例外入口明确取消后再沿用。",
      questionnaire_resolution_changed: "某项当前采用关系已变化，请保留输入，重新保存候选并核对完整名单。",
      questionnaire_empty_inventory_contradiction: "当前已有这一类登记项，不能以空清单声明关闭。请先核对任务范围。",
      record_questionnaire_checks_capacity: "检查方面超过问卷可填写的数量。完整原话和分栏已保存，请到“核对做法”继续填写。",
      questionnaire_output_readback_required: "请先保存并展开完整输出表、采用名单与例外，再一并确认样式。",
      questionnaire_reference_stale: "实际引用的决定尚未有效确认或已经变化，请先核对依赖。",
      questionnaire_family_invalid: "只能确认当前主题表中的问题，请重新保存本表候选。",
      questionnaire_impact_cases_required: "请分别填写六类缺口的影响，或明确声明哪些缺口共用同一说明，不能用一种缺口替其他种作答。",
      form_describe_text_empty: "请先用几句话说说你要做什么，再点“帮我整理成表单”。",
      form_writing_runtime_not_ready: "要求已保存，生成与试跑暂未开放。",
      form_writing_sections_required: "请先填写章节和每节内容要求，再确认结果样子。",
      form_writing_requirements_invalid: "章节与内容要求尚未对应，请回②补充后再确认。",
      shape_proposal_invalid: "这次没排出来，可以重试，也可以自己加项。",
      writing_intent_required: "请先核对这次想完成的工作，再确认成文要求。",
      writing_one_bound_record_required: "这次成文需要每次选择一份住院病历；其他材料或组合任务请先说明要写的内容。",
      writing_sections_shape_required: "请填写要写的章节；每节会保留出处，全部章节都显示。",
      writing_section_requirements_invalid: "请为每一节填写要写哪些内容；删除章节时同时删除对应要求。",
      writing_section_source_priorities_invalid: "请在②核对每章先读的原文，再保存草稿。",
      form_describe_text_too_large: "这段描述太长，没法一次整理。请先写主要要求再整理，或直接填表。原文仍保留在本页。",
      form_text_invalid_character: "描述里有无法保存的特殊字符，请删除后重试。原文仍保留在本页。",
      route_unavailable: "生成所需的模型当前不可用，请联系管理员检查模型配置后重试。",
      authoring_route_changed: "生成所用的模型配置刚刚变化，请重新核对后生成。",
      apply_in_progress: "这份草稿正在生成中，请稍后刷新页面查看结果。",
      base_version_conflict: "原能力版本已变化，请刷新页面后重新核对。",
      draft_store_unavailable: "草稿服务暂时不可用，请稍后重试。",
      asset_add_invalid: "要添加的文件已不在随附文件中，请重新选择后核对。",
      asset_replace_invalid: "用于替换的文件已不在随附文件中，请重新选择后核对。",
      asset_delete_selection_conflict: "要删除的文件仍在随附文件中，请先移除它再确认删除。",
      asset_operation_replay_conflict: "文件操作记录与上次生成不一致，请刷新页面后重新核对。",
      asset_upload_name_invalid: "文件名称不能用于目录，请改用普通文件名后重新上传。",
      asset_script_extension_invalid: "这种脚本文件类型暂不支持，请使用平台支持的文字脚本。",
      asset_source_drift: "文件内容已变化，请重新核对和试跑。",
      asset_source_unreadable: "随附文件无法读取，请检查文件是否仍可用，或重新上传。",
      asset_file_count_exceeded: "随附文件数量超过上限，请减少文件后重试。",
      asset_single_file_exceeded: "某个随附文件超过大小上限，请减小文件后重试。",
      asset_total_bytes_exceeded: "随附文件总大小超过上限，请减少文件后重试。",
      asset_text_file_count_exceeded: "随附文本文件数量超过上限，请减少文件后重试。",
      asset_text_total_exceeded: "随附文本总量过大，请减少文件后重试。",
    };
    if (messages[code]) return messages[code];
    // Server-written explanations (e.g. which basis file cannot be bound) are
    // shown as they are; anything else surfaces only as a reason code.
    const reason = readableReason(error.raw_detail);
    if (reason) return `${reason}${/[。！？]$/.test(reason) ? "" : "。"}原文仍保留在本页。`;
    if ([400, 409, 422].includes(error.status) && /^[a-zA-Z][a-zA-Z0-9_]*$/.test(code)) return `操作未通过服务器检查（原因码：${code}）。请核对填写内容和所选文件后重试；仍无法解决请把原因码告诉管理员。原文仍保留在本页。`;
    if (error.status === 422) return "填写内容或所选文件未通过检查，请核对文本长度、文件数量和资料权限后重试。原文仍保留在本页。";
  }
  return "操作未完成，原文仍保留在本页，请稍后重试。";
}
/** A short, single-line Chinese explanation written by the server; never a stack or raw exception text. */
function readableReason(detail: unknown) {
  const text = typeof detail === "string" ? detail : detail && typeof detail === "object" && typeof (detail as { message?: unknown }).message === "string" ? (detail as { message: string }).message : "";
  const value = text.trim();
  return value && value.length <= 200 && /[\u3400-\u9fff]/.test(value) && !/[\r\n]|Traceback|File "/.test(value) ? value : "";
}
export type PendingAssetDelete = { asset_ref: string; path: string; sha256: string };
/** Exact directory files the server still needs a confirmed delete for. */
function pendingAssetDeletes(error: unknown): PendingAssetDelete[] {
  if (!(error instanceof ApiRequestError) || error.error_code !== "asset_delete_confirmation_required") return [];
  const files = (error.raw_detail as { files?: unknown } | null)?.files;
  return Array.isArray(files) ? files.filter((f): f is PendingAssetDelete => !!f && typeof f.asset_ref === "string"
    && typeof f.path === "string" && typeof f.sha256 === "string") : [];
}

export function useAuthoringForm() {
  const [form, setForm] = useState<AuthoringFormInput>({ ...emptyForm });
  const [draft, setDraft] = useState<AuthoringFormDraft | null>(null);
  const [prepared, setPrepared] = useState<AuthoringFormPrepared | null>(null);
  const preparedState = prepared;
  const [generationAttempt, setGenerationAttempt] = useState(0);
  const [generated, setGenerated] = useState<AuthoringFormApplyResult | null>(null);
  const [generationStale, setGenerationStale] = useState(false);
  const [previewRunId, setPreviewRunId] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState(false);
  const reviewedState = reviewed;
  const [busy, setBusy] = useState(false);
  const [recordAdopting, setRecordAdopting] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadFailure, setLoadFailure] = useState<{ id: string; message: string; code?: string } | null>(null);
  const [actionError, setError] = useState<string | null>(null);
  const loadFailedId = loadFailure?.id ?? null;
  const currentLoadFailed = !!loadFailedId && (!draft || loadFailedId === draft.form_draft_id);
  const error = actionError ?? loadFailure?.message ?? null;
  const [tableChecksRequired, setTableChecksRequired] = useState(false);
  const [questionErrorIds,setQuestionErrorIds]=useState<string[]>([]);
  const [conflict, setConflict] = useState(false);
  const [pendingDeletes, setPendingDeletes] = useState<PendingAssetDelete[]>([]);
  const current = useRef(form);
  const saved = useRef<AuthoringFormDraft | null>(null);
  const operation = useRef(false);
  const recordAdoption = useRef(false);
  const requestId = useRef<string>();
  const reopenRequestId = useRef<string>();
  const recordRequest = useRef<{source: string; requestId: string}>();
  const epoch = useRef(0);
  const initialized = useRef(false);
  const mounted = useRef(true);
  useEffect(()=>{mounted.current=true;return()=>{mounted.current=false;};},[]);
  type Slot = { form: AuthoringFormInput; saved: AuthoringFormDraft | null; requestId?: string };
  const slots = useRef<Partial<Record<'ability' | 'workflow', Slot>>>({});
  const dirty = draft ? !same(form, draft.form) : !same(form, form.mode === 'workflow' ? emptyWorkflowForm() : emptyForm);

  const change = useCallback((next: AuthoringFormInput) => {
    if (recordAdoption.current) return;
    current.current = next; epoch.current += 1;
    setForm(next); setPreviewRunId(null); setGenerationStale(true); setPrepared(null); setReviewed(false); setError(null); setTableChecksRequired(false); setPendingDeletes([]);
  }, []);

  const receiveSaved = useCallback((next: AuthoringFormDraft) => {
    // Saving this draft must preserve the retry for a different draft.
    if (saved.current?.form_draft_id !== next.form_draft_id) setLoadFailure(null);
    current.current = next.form; saved.current = next; epoch.current += 1;
    setForm(next.form); setDraft(next);
    setPrepared(next.generation?.source_revision === next.revision ? next.generation : null);
    setGenerated(next.generation?.source_revision === next.revision ? next.generation?.apply_result || next.last_applied_generation?.apply_result || null : next.last_applied_generation?.apply_result || null);
    setGenerationAttempt(value => value + 1);
    setGenerationStale(!!next.recovery_reason || (!!next.last_applied_generation && next.last_applied_generation.source_revision !== next.revision));
    setPreviewRunId(next.generation?.preview_run_id || null);
    setReviewed(false); setConflict(false); setError(null); setTableChecksRequired(false); setPendingDeletes([]);
  }, []);

  const load = useCallback(async (id: string) => {
    if (operation.current) return;
    operation.current = true; setLoading(true); setError(null); setTableChecksRequired(false); setPendingDeletes([]);
    try {
      const params = new URL(window.location.href).searchParams;
      reopenRequestId.current ||= crypto.randomUUID();
      const next = id === 'version'
        ? await reopenAuthoringForm({ skill_id: params.get('skill_id') || '', version_id: params.get('version_id') || '', create_request_id: reopenRequestId.current })
        : await getAuthoringForm(id);
      if (next.authoring_flow === 'questions_v1' && !mounted.current) return;
      receiveSaved(next);
      if (next.recovery_reason) setError("保存的文件准备已失效，原稿仍保留；请重新核对文件并试跑。");
      const url = new URL(window.location.href); url.searchParams.set("draft_id", next.form_draft_id);
      url.searchParams.delete('skill_id'); url.searchParams.delete('version_id');
      window.history.replaceState(window.history.state, "", url);
      setLoadFailure(null);
      return next;
    } catch (err) {
      setLoadFailure({
        id, message: formError(err),
        code: err instanceof ApiRequestError ? err.error_code || err.detail || err.message : undefined,
      });
    }
    finally { operation.current = false; setLoading(false); }
  }, [receiveSaved]);

  useEffect(() => {
    if (initialized.current) return;
    initialized.current = true;
    const params = new URL(window.location.href).searchParams;
    if (params.get('skill_id') && params.get('version_id')) void load('version');
    else if (params.get('draft_id')) void load(params.get('draft_id')!);
    else if (params.get('mode') === 'workflow') {
      const initial = emptyWorkflowForm();
      current.current = initial; setForm(initial);
    }
  }, [load]);

  const failed = useCallback((err: unknown) => {
    setTableChecksRequired(hasTableChecksIssue(err));
    if (err instanceof ApiRequestError && err.status === 409 && (err.error_code || err.detail) === "form_revision_conflict") {
      setConflict(true); setError("服务器中的这份填写内容已变化。请保留本页原文，或选择重新加载服务器内容。");
    } else {
      if (err instanceof ApiRequestError && (err.status === 410 || ['form_prepare_required', 'form_review_required', 'form_catalog_changed', 'form_source_changed'].includes(err.error_code || err.detail || ''))) {
        setPrepared(null); setReviewed(false); setGenerationStale(true);
      }
      setPendingDeletes(pendingAssetDeletes(err));
      setError(formError(err));
    }
  }, []);

  // Never apply a late response to the text edited while the request was running.
  const saveSnapshot = useCallback(async (snapshot: AuthoringFormInput) => {
    if (saved.current && same(snapshot, saved.current.form)) return saved.current;
    requestId.current ||= crypto.randomUUID();
    const next = saved.current
      ? await updateAuthoringForm(saved.current.form_draft_id, { expected_revision: saved.current.revision, form: snapshot })
      : await createAuthoringForm({ create_request_id: requestId.current, form: snapshot,
        ...(isAbility(snapshot) && snapshot.authoring_questions ? {authoring_flow: 'questions_v1' as const} : {}) });
    if (!mounted.current) return next;
    // The server owns normalization (including nested plan/card defaults). Once
    // this exact input is acknowledged, edit that canonical value too; otherwise
    // dirty compares the submitted shape to the returned shape forever.
    // A later keystroke owns a different object and must never be replaced.
    if (current.current === snapshot) {
      current.current = next.form; setForm(next.form);
    }
    saved.current = next; setDraft(next);
    const url = new URL(window.location.href); url.searchParams.set("draft_id", next.form_draft_id);
    window.history.replaceState(window.history.state, "", url);
    return next;
  }, []);

  const save = useCallback(async () => {
    const intent = epoch.current;
    while (operation.current && mounted.current) await new Promise(resolve => setTimeout(resolve, 25));
    if (!mounted.current || intent !== epoch.current || conflict || currentLoadFailed) return;
    operation.current = true; setBusy(true); setError(null); setTableChecksRequired(false);
    try { return await saveSnapshot(current.current); }
    catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, currentLoadFailed, failed, saveSnapshot]);

  async function startRecordForm() {
    if (conflict || currentLoadFailed) return false;
    const sourceEpoch = epoch.current;
    if ((operation.current || !saved.current || !same(current.current, saved.current.form)) && !await save()) return false;
    const source = saved.current;
    if (!source || !mounted.current || sourceEpoch !== epoch.current) return false;
    const original = source.form;
    const canAdopt = isAbility(original) && original.creation_intent?.kind === 'checking'
      && original.authoring_entry?.route === null && !!original.authoring_entry.original_text.trim();
    const isAdopted = (draft: AuthoringFormDraft | undefined): draft is AuthoringFormDraft =>
      draft?.form_draft_id === source.form_draft_id && draft.revision === source.revision + 1
      && draft.state === 'editing' && draft.authoring_flow === 'questions_v1'
      && draft.questionnaire?.record_core_defaults === true && !!draft.form && isAbility(draft.form)
      && draft.form.processing === 'encounter' && draft.form.authoring_questions?.schema_version === 'authoring_questions/v3'
      && draft.form.authoring_questions.original_requirement === original.authoring_entry?.original_text;
    operation.current = true; setBusy(true); setError(null);
    try {
      let next: AuthoringFormDraft | undefined;
      if (canAdopt) {
        recordAdoption.current = true; setRecordAdopting(true);
        try {
          const adopted = await adoptRecordQuestionnaire(source.form_draft_id, source.revision);
          if (!isAdopted(adopted)) throw new Error('record_questionnaire_adoption_response_invalid');
          next = adopted;
        } catch (err) {
          if (!mounted.current || sourceEpoch !== epoch.current) return false;
          const inapplicable = err instanceof ApiRequestError && err.status === 422
            && err.error_code === 'record_questionnaire_adoption_not_applicable';
          if (!inapplicable || original.authoring_entry?.suggestion) {
            // The write may have committed before its response was lost.
            if (!(err instanceof ApiRequestError) || err.status < 400 || err.status >= 500 || err.error_code === 'form_revision_conflict') {
              const recovered = await getAuthoringForm(source.form_draft_id).catch(() => undefined);
              if (isAdopted(recovered)) next = recovered;
            }
            if (!next) throw err;
          }
        } finally {
          recordAdoption.current = false;
          if (mounted.current) setRecordAdopting(false);
        }
      }
      if (!mounted.current || sourceEpoch !== epoch.current) return false;
      if (!next) {
        // Manual entry and drafts outside the adoption contract use the original creation flow.
        const questionnaire: AbilityAuthoringFormInput = {...emptyForm, name: original.name, assets: original.assets,
          basis_file_ids: original.basis_file_ids, processing: 'encounter',
          authoring_questions: {schema_version: 'authoring_questions/v3',
            original_requirement: original.authoring_entry?.original_text || original.purpose}};
        const sourceKey = JSON.stringify([source.form_draft_id, questionnaire]);
        if (recordRequest.current?.source !== sourceKey) recordRequest.current = {source: sourceKey, requestId: crypto.randomUUID()};
        next = await createAuthoringForm({form: questionnaire, create_request_id: recordRequest.current.requestId, authoring_flow: 'questions_v1'});
      }
      if (!next || !mounted.current || sourceEpoch !== epoch.current) return false;
      receiveSaved(next); requestId.current = undefined;
      const url = new URL(window.location.href); url.searchParams.set('draft_id', next.form_draft_id);
      window.history.replaceState(window.history.state, '', url);
      return true;
    } catch (err) { if (mounted.current && sourceEpoch === epoch.current) failed(err); return false; }
    finally { operation.current = false; if (mounted.current) setBusy(false); }
  }

  async function startDescriptionForm() {
    if (conflict || currentLoadFailed) return false;
    const source = current.current;
    if (!isAbility(source)) return false;
    if (source.authoring_questions) return switchCreationRoute("single");
    if (source.creation_intent?.kind !== 'writing') return false;
    const sourceEpoch = epoch.current;
    if ((operation.current || !saved.current || !same(source, saved.current.form)) && !await save()) return false;
    return mounted.current && sourceEpoch === epoch.current;
  }

  async function confirmWritingShape(shape: AuthorShapeValue) {
    if (operation.current || conflict || currentLoadFailed || !isAbility(current.current) || current.current.creation_intent?.kind !== 'writing') return;
    const sourceEpoch = epoch.current;
    operation.current = true; setBusy(true); setError(null);
    try {
      const next = await saveSnapshot(current.current);
      if (!mounted.current || sourceEpoch !== epoch.current) return;
      const confirmed = await confirmAuthoringShape(next.form_draft_id, next.revision, shape);
      if (!mounted.current) return;
      saved.current = confirmed; setDraft(confirmed);
      if (sourceEpoch === epoch.current) { receiveSaved(confirmed); return confirmed; }
      // A late confirmation belongs to the saved snapshot, never to newer edits.
      if (isAbility(current.current)) {
        const {author_shape_confirmation: _stale, ...local} = current.current;
        current.current = local; setForm(local);
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; if (mounted.current) setBusy(false); }
  }

  const prepare = useCallback(async (options: Omit<PrepareAuthoringFormRequest, "expected_revision"> = {}) => {
    if (operation.current || conflict || currentLoadFailed) return;
    operation.current = true; setBusy(true); setError(null); setTableChecksRequired(false); setPendingDeletes([]); setReviewed(false); setGenerationStale(true);
    // Keep a failed checklist visible and retryable if the explicit retry cannot reach the server.
    if (!options.retry_checks) setPrepared(null);
    const sourceEpoch = epoch.current;
    try {
      const next = await saveSnapshot(current.current);
      // A new edit while saving must not trigger preparation of the old input.
      if (sourceEpoch !== epoch.current) return;
      const result = await prepareAuthoringForm(next.form_draft_id, { ...options, expected_revision: next.revision });
      if (sourceEpoch === epoch.current && result.source_revision === next.revision) { setPrepared(result); return result; }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, currentLoadFailed, failed, saveSnapshot]);

  // `using` lets a caller generate from what it just prepared (and confirmed) in the same click.
  const generate = useCallback(async (using?: { prepared: AuthoringFormPrepared; reviewed: boolean }) => {
    const prepared = using?.prepared ?? preparedState, reviewed = using?.reviewed ?? reviewedState;
    if (operation.current || conflict || currentLoadFailed || !prepared?.prepared_hash || !prepared.checks_review_hash
        || (prepared.checks_status !== "empty" && !reviewed) || prepared.issues.length) return;
    operation.current = true; setBusy(true); setError(null); setTableChecksRequired(false);
    const sourceEpoch = epoch.current;
    try {
      const next = await saveSnapshot(current.current);
      if (sourceEpoch !== epoch.current || next.revision !== prepared.source_revision) return;
      const result = await generateAuthoringForm(next.form_draft_id, {
        expected_revision: next.revision, prepared_hash: prepared.prepared_hash,
        checks_review_hash: prepared.checks_review_hash,
        review_mode: prepared.checks_status === "failed" ? "raw_only" : "organized",
      });
      if (sourceEpoch === epoch.current) {
        setGenerated(result); setGenerationAttempt(value => value + 1); setGenerationStale(false); setPreviewRunId(null);
        // Same draft the server now returns: this generation is both the current and the
        // newest applied one, so file removals/replacements target what it just wrote.
        const generation = { ...prepared, apply_result: result };
        saved.current = { ...next, state: "applied", generation, last_applied_generation: generation }; setDraft(saved.current);
        return result;
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, currentLoadFailed, preparedState, reviewedState, failed, saveSnapshot]);

  async function adoptAssistEdit(key: string, choice: "apply" | null, reviewAt: string, text?: string) {
    const source = saved.current;
    if (operation.current || conflict || !source || !same(source.form, current.current)) return;
    const sourceEpoch = epoch.current;
    operation.current = true; setBusy(true); setError(null);
    try {
      const result = await saveAuthoringAssistEdit(source.form_draft_id, key, choice, reviewAt, source.revision, text);
      if (mounted.current && sourceEpoch === epoch.current) {
        receiveSaved(result.draft);
        return result.assist;
      }
    } catch (err) { failed(err); }
    finally { operation.current = false; if (mounted.current) setBusy(false); }
  }

  async function switchCreationRoute(route: "single" | "batch") {
    if (operation.current || conflict || currentLoadFailed) return false;
    const sourceEpoch = epoch.current;
    operation.current = true; setBusy(true); setError(null);
    try {
      const source = await saveSnapshot(current.current);
      if (!mounted.current || sourceEpoch !== epoch.current) return false;
      const next = await switchAuthoringCreationRoute(source.form_draft_id, source.revision, route);
      if (!mounted.current || sourceEpoch !== epoch.current) return false;
      receiveSaved(next); requestId.current = undefined;
      const url = new URL(window.location.href);
      url.searchParams.set('draft_id', next.form_draft_id);
      url.searchParams.delete('authoring_step');
      window.history.replaceState(window.history.state, '', url);
      return true;
    } catch (err) { failed(err); return false; }
    finally { operation.current = false; if (mounted.current) setBusy(false); }
  }

  const switchMode = useCallback(async (mode: 'ability' | 'workflow') => {
    if (operation.current || conflict || currentLoadFailed || (current.current.mode || 'ability') === mode) return;
    operation.current = true; setBusy(true); setError(null); setTableChecksRequired(false); setPendingDeletes([]);
    const sourceEpoch = epoch.current;
    try {
      const previous = current.current;
      const next = await saveSnapshot(previous);
      if (sourceEpoch !== epoch.current) return;
      slots.current[previous.mode === 'workflow' ? 'workflow' : 'ability'] = { form: next.form, saved: next, requestId: requestId.current };
      const slot = slots.current[mode] || { form: mode === 'workflow' ? workflowFrom(previous) : { ...emptyForm,
        purpose: previous.authoring_entry?.original_text || previous.purpose, assets: previous.assets, basis_file_ids: previous.basis_file_ids,
        ...(previous.authoring_entry ? {authoring_entry: {...previous.authoring_entry, route: 'material' as const}} : {}) }, saved: null };
      saved.current = slot.saved; requestId.current = slot.requestId; current.current = slot.form; epoch.current += 1;
      setForm(slot.form); setDraft(slot.saved);
      const generation = slot.saved?.generation?.source_revision === slot.saved?.revision ? slot.saved?.generation : null;
      setPrepared(generation || null); setReviewed(false); setGenerated(generation?.apply_result || null); setPreviewRunId(generation?.preview_run_id || null); setGenerationStale(false);
      const url = new URL(window.location.href);
      if (slot.saved) url.searchParams.set('draft_id', slot.saved.form_draft_id); else url.searchParams.delete('draft_id');
      window.history.replaceState(window.history.state, '', url);
      return true;
    } catch (err) { failed(err); }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, currentLoadFailed, saveSnapshot, failed]);

  const recordPreview = useCallback(async (runId: string) => {
    const next = saved.current;
    if (!next || !isAbility(next.form) || !same(next.form, current.current)) return;
    const sourceEpoch = epoch.current;
    const updated = await updateAuthoringForm(next.form_draft_id, {
      expected_revision: next.revision, form: next.form, preview_run_id: runId,
    });
    if (sourceEpoch === epoch.current) { saved.current = updated; setDraft(updated); setPreviewRunId(runId); }
  }, []);

  const questionRequestIds = useRef(new Map<string, string>());
  function questionRequestId(key: string) {
    if (!questionRequestIds.current.has(key)) questionRequestIds.current.set(key, crypto.randomUUID());
    return questionRequestIds.current.get(key)!;
  }
  // All manual actions wait for the same save slot. Editing while waiting cancels
  // the intent; an older response can advance the saved revision but not replace local input.
  const questionAction = useCallback(async (fn: (next: AuthoringFormDraft) => Promise<AuthoringFormDraft>) => {
    const intentEpoch = epoch.current;
    while (operation.current && mounted.current) await new Promise(resolve => setTimeout(resolve, 25));
    if (!mounted.current || intentEpoch !== epoch.current || conflict || currentLoadFailed) return;
    operation.current = true; setBusy(true); setError(null); setTableChecksRequired(false);setQuestionErrorIds([]);
    try {
      const next = await saveSnapshot(current.current);
      if (!mounted.current || epoch.current !== intentEpoch) return;
      const result = await fn(next);
      if (!mounted.current) return;
      saved.current = result;
      if (epoch.current === intentEpoch) receiveSaved(result);
      else {
        const local = current.current;
        // Rebase only host-owned text/receipts. Newer local metadata remains the author's input.
        const rebased = {...result.form, ...Object.fromEntries(['name', 'processing', 'record_variant', 'focus_scope_label', 'assets', 'basis_file_ids']
          .filter(key => key in local).map(key => [key, local[key as keyof typeof local]]))} as AuthoringFormInput;
        current.current = rebased; setForm(rebased); setDraft(result);
      }
      return result;
    } catch (err) {
      if(err instanceof ApiRequestError&&err.raw_detail&&typeof err.raw_detail==='object'&&'question_ids' in err.raw_detail){
        const ids=(err.raw_detail as {question_ids:unknown}).question_ids;
        if(Array.isArray(ids))setQuestionErrorIds(ids.filter((id):id is string=>typeof id==='string'));
      }
      failed(err);
    }
    finally { operation.current = false; setBusy(false); }
  }, [conflict, currentLoadFailed, saveSnapshot, receiveSaved, failed]);

  function editQuestions(edits: QuestionnaireEdit[]) {
    return questionAction(next => updateAuthoringForm(next.form_draft_id, {expected_revision: next.revision, form: next.form,
      request_id: questionRequestId(JSON.stringify(['edit', next.form_draft_id, next.revision, edits])), questionnaire_edits: edits}));
  }
  function confirmQuestion(q: AuthoringQuestion) {
    return questionAction(next => {
      const latest = [...(next.questionnaire?.questions||[]),...(next.questionnaire?.core_questions||[]),...(next.questionnaire?.supplements||[])].find(item => item.question_id === q.question_id);
      // Confirmation is for the readback the author actually saw, never a newer one.
      if (!latest || latest.readback_hash !== q.readback_hash) throw new ApiRequestError(409, 'questionnaire_readback_changed', 'questionnaire_readback_changed');
      return confirmAuthoringQuestion(next.form_draft_id, q.question_id, {expected_revision: next.revision,
        request_id: questionRequestId(JSON.stringify(['confirm', next.form_draft_id, next.revision, q.question_id, q.readback_hash])),
        disposition: q.template_id.startsWith('scope.') ? 'scope_change' : q.answer.requested_disposition,
        answer_hash: q.answer_hash, readback_hash: q.readback_hash, source_hash: q.source_hash, target_before_hash: q.target_before_hash});
    });
  }
  function groupPayload(next: AuthoringFormDraft, group: QuestionGroup): ConfirmQuestionGroupRequest {
    const latest = next.questionnaire?.groups?.find(g=>g.group_id===group.group_id);
    if(!latest || latest.group_readback_hash!==group.group_readback_hash)throw new ApiRequestError(409,'questionnaire_readback_changed','questionnaire_readback_changed');
    return {expected_revision:next.revision,request_id:questionRequestId(JSON.stringify(['group',next.form_draft_id,next.revision,group.group_id,group.group_readback_hash])),
      family_id:group.family_id,group_members_hash:group.group_members_hash,group_readback_hash:group.group_readback_hash,
      decision_bundle_hash:group.decision_bundle_hash,targets_before_hash:group.targets_before_hash,displayed_coverage_hash:group.displayed_coverage_hash,
      acknowledges_displayed_scope:true,source_context_attestations:group.source_context_attestations};
  }
  function confirmQuestionGroup(group: QuestionGroup) {
    return questionAction(next=>confirmAuthoringQuestionGroup(next.form_draft_id,group.group_id,groupPayload(next,group)));
  }
  function confirmQuestionShape(shape: AuthorShapeValue, group?: QuestionGroup) {
    return questionAction(next => confirmAuthoringShape(next.form_draft_id, next.revision, shape, group ? {...groupPayload(next,group),
      request_id:questionRequestId(JSON.stringify(['shape',next.form_draft_id,next.revision,group.group_readback_hash,shape]))} : undefined));
  }
  function completeQuestions() {
    return questionAction(next => completeAuthoringQuestionnaire(next.form_draft_id, {expected_revision: next.revision,
      request_id: questionRequestId(JSON.stringify(['complete', next.form_draft_id, next.revision, next.questionnaire?.readback_hash])),
      readback_hash: next.questionnaire!.readback_hash}));
  }

  useEffect(() => {
    if (!dirty || busy || loading || error || conflict) return;
    const timer = setTimeout(() => void save(), 1500);
    return () => clearTimeout(timer);
  }, [form, dirty, busy, loading, error, conflict, save]);

  useAuthoringLeaveGuard(dirty);

  return { form, draft, prepared, reviewed, setReviewed, generated, generationAttempt, generationStale, previewRunId, generate, recordPreview, change, switchMode, switchCreationRoute, adoptAssistEdit, dirty, busy, loading, loadFailedId, loadErrorCode: loadFailure?.code, currentLoadFailed, error, tableChecksRequired, conflict, pendingDeletes, load, receiveSaved, save, prepare,
    editQuestions, confirmQuestion, confirmQuestionGroup, confirmQuestionShape, completeQuestions, questionErrorIds, recordAdopting, startRecordForm, startDescriptionForm, confirmWritingShape,
    getEditEpoch: () => epoch.current };
}

const strictLeaveChecks = new Set<() => boolean>();

export function useAuthoringLeaveGuard(dirty: boolean, checkLeave?: () => boolean) {
  // Native close/reload, internal links, the shared header task button and Back.
  useEffect(() => {
    if (!dirty) return;
    const message = "还有未保存的填写内容，离开会丢失这些修改。确定离开？";
    if (checkLeave) strictLeaveChecks.add(checkLeave);
    function canLeave() {
      // The active questionnaire owns the decision even if an editor's
      // older listener was installed before the workspace listener.
      const check = strictLeaveChecks.values().next().value;
      return check ? check() : window.confirm(message);
    }
    const before = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    const click = (event: MouseEvent) => {
      const link = (event.target as Element)?.closest?.("a[href]") as HTMLAnchorElement | null;
      const taskButton = (event.target as Element)?.closest?.('button[aria-label="新建任务"]');
      if (!link && !taskButton) return;
      if (link && (link.target === "_blank" || link.hasAttribute("download") || event.ctrlKey || event.metaKey ||
        (link.origin === window.location.origin && link.pathname === window.location.pathname && link.search === window.location.search))) return;
      if (!canLeave()) { event.preventDefault(); event.stopImmediatePropagation(); }
    };
    let returning = false;
    const back = (event: PopStateEvent) => {
      if (returning) { returning = false; event.stopImmediatePropagation(); return; }
      if (!canLeave()) { returning = true; event.stopImmediatePropagation(); window.history.go(1); }
    };
    window.addEventListener("beforeunload", before);
    document.addEventListener("click", click, true);
    window.addEventListener("popstate", back, true);
    return () => {
      if (checkLeave) strictLeaveChecks.delete(checkLeave);
      window.removeEventListener("beforeunload", before);
      document.removeEventListener("click", click, true);
      window.removeEventListener("popstate", back, true);
    };
  }, [dirty, checkLeave]);

}
