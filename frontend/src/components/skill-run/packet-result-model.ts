import {cleanSourceTitle, readerCitationNotice} from "@/lib/result-markdown";
import type {CheckItem, CheckItemsReportValue, PacketReaderReport} from './CheckItemsReport';
import {formatRecordFieldExcerpt, frozenRecordLabel} from '@/lib/record-field-labels';
import {resultObjectLabel} from '@/lib/result-reader-labels';
import {resultStatus, resultVisibility} from '@/lib/result-visibility';
import {isPlatformResultState} from '@/lib/run-result-status';
import {packetCategories, packetCategory, packetLabel, referenceLookupNotes, type PacketCategory} from './packet-result-presentation';

export function isLayeredReport(report: CheckItemsReportValue) {
  return report.evidence_policy === 'layered_evidence/v1' || !!report.coverage_snapshot?.packet_v2;
}

export function legacyCheckCategory(item: CheckItem): PacketCategory {
  if (item.origin === 'host_scope') return 'not_applicable';
  const status = resultStatus(item);
  if (status === 'out_of_scope') return 'not_applicable';
  return packetCategories.includes(status) ? status as PacketCategory : 'not_checked';
}

type CheckObject = {id: string; name: string; label: string; rowLabel?: string};
type Aspect = {id: string; label: string};
export type ReportItem = {
  item: CheckItem; itemIndex: number; category: PacketCategory;
  conclusionWord: string;
  object: CheckObject; aspect: Aspect; reason: string; recommendation: string; rawReason: string; sourceLabels: string[];
  reviewReasons: string[]; blockedOriginal: boolean;
  referenceNotes: ReturnType<typeof referenceLookupNotes>;
};
export type Finding = {items: ReportItem[]; name: string; aspect: Aspect; recommendation: string};

function tableObjectName(items: CheckItem[]) {
  const fields = items.flatMap(item => item.basis.flatMap(basis =>
    basis.role === 'object_original' && basis.fields ? [basis.fields] : []));
  for (const key of ['名称', '项目名称', '药品名称', '检验项目', '检查项目', '收费项目', '条目名称', '行标识']) {
    const names = new Set(fields.map(row => row[key]).flatMap(value =>
      typeof value === 'string' && value.trim() ? [value.trim()] : []));
    if (names.size === 1) return [...names][0];
  }
}

function objectsFor(report: PacketReaderReport, ids: string[]) {
  const frozen = new Map(report.coverage_snapshot?.objects?.map(o => [o.object_id, o]));
  const byObject = new Map<string, CheckItem[]>();
  for (const item of report.items) {
    const items = byObject.get(item.object_id);
    if (items) items.push(item);
    else byObject.set(item.object_id, [item]);
  }
  const objects = ids.map((id, index) => {
    const saved = frozen.get(id);
    const items = byObject.get(id) || [];
    const name = items.map(item => item.object_name?.trim()).find(value => value && value !== id) || saved?.name?.trim();
    const members = saved?.members || [];
    const fields = [...members.map(member => member.raw_fields), saved?.raw_fields].filter((value): value is Record<string, unknown> => !!value);
    const dates = [...members.flatMap(member => member.sources || []), ...(saved?.sources || [])].map(source => source.source_date);
    const evidencedRows = items.flatMap(item => item.basis.flatMap(basis =>
      basis.role === 'object_original' && Number.isSafeInteger(basis.row) && (basis.row ?? 0) > 0 ? [basis.row!] : []));
    const frozenRows = report.table_review_contract && ids.length === 1 ? report.table_ref?.row_indices || [] : [];
    const rows = [...new Set(evidencedRows.length ? evidencedRows
      : frozenRows.filter(row => Number.isSafeInteger(row) && row > 0))].sort((a, b) => a - b);
    const rowNames = rows.length > 1 && rows.at(-1)! - rows[0] + 1 === rows.length
      ? `${rows[0]} 至 ${rows.at(-1)}` : rows.join('、');
    const rowLabel = rows.length ? `第 ${rowNames} 行` : undefined;
    const readable = name && name !== id && !/^(?:对象\s*|记录\s+)\d+$/.test(resultObjectLabel(name, index + 1)) ? name : '';
    const projectedName = report.packet_presentation?.object_names[id];
    const displayName = projectedName || (report.table_review_contract ? tableObjectName(items) || readable || rowLabel : name === id ? '' : name);
    return {id, name: resultObjectLabel(displayName || '', index + 1),
      label: report.table_review_contract ? evidencedRows.length && displayName !== rowLabel ? `原表${rowLabel}` : '' : frozenRecordLabel(fields, dates), rowLabel};
  });
  const counts = new Map<string, number>();
  for (const object of objects) {
    const key = JSON.stringify([object.name, object.label]);
    counts.set(key, (counts.get(key) || 0) + 1);
  }
  return objects.map((object, index) => {
    const repeated = (counts.get(JSON.stringify([object.name, object.label])) || 0) > 1;
    const needsNumber = !object.label && object.name !== object.rowLabel || repeated;
    return {...object, label:needsNumber ? [object.label, `记录 ${index + 1}`].filter(Boolean).join(' · ') : object.label};
  });
}

// The trial text export retains its existing object-handle formatting.
export function objectDates(report: CheckItemsReportValue): Map<string, string> {
  const dates = new Map<string, string>();
  for (const object of report.coverage_snapshot?.objects || []) {
    for (const member of object.members || []) for (const source of member.sources || []) {
      const date = source.source_date?.match(/^\d{4}-\d{2}-\d{2}(?=$|[T\s])/)?.[0];
      if (date && Number.isFinite(Date.parse(date)) && (!dates.has(object.object_id) || date < dates.get(object.object_id)!)) dates.set(object.object_id, date);
    }
  }
  return dates;
}

export function objectHandleLabels(report: CheckItemsReportValue): Map<string, string> {
  const dates = objectDates(report), names = new Map<string, string>();
  for (const item of report.items) if (!names.get(item.object_id)) names.set(item.object_id, item.object_name?.trim() || '');
  for (const object of report.coverage_snapshot?.objects || []) if (!names.get(object.object_id)) names.set(object.object_id, object.name?.trim() || '');
  const seen = new Map<string, number>();
  return new Map([...names].map(([id, value]) => {
    const name = value || '未命名记录', date = dates.get(id)?.slice(5);
    const key = JSON.stringify([name, date]), number = (seen.get(key) || 0) + 1;
    seen.set(key, number);
    return [id, date ? `${name}（${date}${number > 1 ? `（${number}）` : ''}）` : name];
  }));
}

export function replaceObjectHandles(text: string, labels: Map<string, string>): string {
  return text.replace(/(rs_[0-9a-f]{6,})(?:\.{3}|…)?/g, (original, handle: string) => {
    const exact = labels.get(handle);
    if (exact !== undefined) return exact;
    let match: string | undefined;
    for (const [id, label] of labels) {
      if (!id.startsWith(handle)) continue;
      if (match !== undefined) return original;
      match = label;
    }
    return match ?? original;
  });
}

const EVIDENCE_RANGE = /(?<![A-Za-z0-9_])E\d{3,6}\s*(?:-|~|～|—|–|至|到)\s*E?\d{3,6}(?!\d)/g;
const EVIDENCE_REF = /(?<![A-Za-z0-9_])E\d{3,6}(?!\d)/g;
const EVIDENCE_MENTION = new RegExp(`${EVIDENCE_RANGE.source}|${EVIDENCE_REF.source}`, 'g');
// "依据规则E0172及E0173": rule handles the answer named in prose but did not cite.
const RULE_REFS = /规则\s*E\d{3,6}(?!\d)(?:\s*(?:及|和|与|、|，|,)\s*E\d{3,6}(?!\d))*/g;
const LABEL_CODE = /\b(issue|no_concern|manual_required|not_applicable|out_of_scope|not_checked)\b/g;

/** Request-local evidence numbers mapped to what the detail page shows for this item; the numbering follows its 依据原文 list. */
export function isSkillRule(basis: CheckItem['basis'][number], report: CheckItemsReportValue) {
  const marker = report.coverage_snapshot?.local_rule_snapshot?.skill_rule_basis;
  return basis.rule_origin === 'skill_check' || marker === 'author_check_quote/v1' || marker === 'author_check_quote/v2';
}

type EvidenceLabel = {base: string; ordinals: number[]};

function formatEvidenceLabel({base, ordinals}: EvidenceLabel): string {
  return ordinals.length ? `${base}（${ordinals.join('、')}）` : base;
}

export function packetRecordFieldExcerpt(basis: CheckItem['basis'][number], report: CheckItemsReportValue) {
  if (basis.role !== 'background' && basis.role !== 'object_original') return;
  const loc = basis.locator;
  if (loc?.kind !== 'snapshot_detail' || !loc.detail_id || !loc.version_id || loc.version_id !== report.encounter_ref?.version_id) return;
  const formatted = formatRecordFieldExcerpt(basis.quote || '');
  return formatted !== basis.quote && formatted ? formatted : undefined;
}

function evidenceLabels(item: CheckItem, unfinished: boolean, report: CheckItemsReportValue): EvidenceLabel[] {
  let number = 0;
  const labels = item.basis.map(basis => {
    if (unfinished || basis.role !== 'object_original') number++;
    if (basis.role === 'object_original') return '本条原文';
    if (basis.role === 'local_rule_original') return isSkillRule(basis, report) ? '技能规则原文' : '本院规则原文';
    if (basis.role === 'calculation' && basis.calculation_result) return '计算结果';
    const recordField = packetRecordFieldExcerpt(basis, report);
    if (recordField) return `病历原文第${number}条 · ${recordField.split('：', 1)[0]}`;
    const name = cleanSourceTitle(basis.document_name || "");
    if (basis.role === 'reference_original' && basis.reference_lookup) return referenceLookupLabel(basis.reference_lookup);
    if (basis.role === 'reference_original' && name) return `依据资料《${name}》`;
    const description = name || (basis.role === 'background' && typeof basis.quote === 'string' ? cleanSourceTitle(basis.quote.split('\n')[0]).slice(0, 24) : '');
    return [`依据原文第${number}条`, description].filter(Boolean).join(' · ');
  });
  const counts = new Map<string, number>();
  for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
  const seen = new Map<string, number>();
  return labels.map(base => {
    if (counts.get(base) === 1) return {base, ordinals: []};
    const ordinal = (seen.get(base) || 0) + 1;
    seen.set(base, ordinal);
    return {base, ordinals: [ordinal]};
  });
}

function reportEvidenceRefLabels(item: CheckItem, excerpts: EvidenceLabel[]): Map<string, string> {
  const byRef = new Map<string, Map<string, number[]>>();
  for (const [index, {wire_ref: ref}] of item.basis.entries()) {
    if (!ref) continue;
    const excerpt = excerpts[index];
    const byBase = byRef.get(ref) ?? new Map<string, number[]>();
    const base = /^(?:依据|病历)原文第/.test(excerpt.base) ? excerpt.base.split(' · ', 1)[0] : excerpt.base;
    const ordinals = byBase.get(base) ?? [];
    ordinals.push(...excerpt.ordinals);
    byBase.set(base, ordinals);
    byRef.set(ref, byBase);
  }
  return new Map([...byRef].map(([ref, labels]) => [
    ref, [...labels].map(([base, ordinals]) => formatEvidenceLabel({base, ordinals})).join('、'),
  ]));
}

/** A per-object standard: the package entry's own title plus the section read. */
export function referenceLookupLabel(meta: {title: string; section: string}) {
  return [cleanSourceTitle(meta.title) || '参考数据包', meta.section].filter(Boolean).join(' · ');
}

/** The exported citation labels for trial text exports. */
export function evidenceRefLabels(item: CheckItem): Map<string, string> {
  const listed = packetCategory(item) === 'not_checked' ? item.basis : item.basis.filter(b => b.role !== 'object_original');
  const labels = new Map<string, string>();
  for (const basis of item.basis) {
    if (!basis.wire_ref || labels.has(basis.wire_ref)) continue;
    const n = listed.indexOf(basis) + 1;
    labels.set(basis.wire_ref, basis.role === 'calculation' && basis.calculation_result ? '计算结果'
      : basis.role === 'object_original' ? '本条记录原文'
      : basis.role === 'local_rule_original' ? '作者规则'
        : basis.role === 'reference_original' && basis.reference_lookup ? referenceLookupLabel(basis.reference_lookup)
        : basis.role === 'reference_original' && basis.document_name?.trim() ? `依据资料《${basis.document_name.trim()}》`
          : n > 0 ? `依据原文第${n}条` : '（出处待核对）');
  }
  return labels;
}

function displayRuleRefs(text: string, refs: ReadonlyMap<string, string>): string {
  return text.replace(RULE_REFS, run => {
    const numbers = [...run.matchAll(EVIDENCE_REF)].map(match => match[0]);
    if (numbers.every(ref => refs.has(ref))) return run.replace(EVIDENCE_REF, ref => refs.get(ref)!);
    const present = numbers.flatMap(ref => refs.get(ref) ?? []);
    return [...present, '技能规则（此条依据未核实）'].join('、');
  });
}

/** Display-only, deterministic: saved reason/raw answers are never rewritten. Unmatched numbers are not guessed. */
export function displayProse(text: string, item: CheckItem, report: CheckItemsReportValue, handleLabels: Map<string, string>, referenceLabels?: ReadonlyMap<string, string>): string {
  if (!text) return text;
  const refs = referenceLabels ?? evidenceRefLabels(item);
  const prose = displayFindingProse(replaceObjectHandles(text, handleLabels));
  return displayRuleRefs(prose, refs)
    .replace(EVIDENCE_MENTION, (ref, offset, value) => {
      const prefix = value.slice(0, offset);
      if (/(?:编码|代码|标识|编号|型号|代号)\s*[:：]?\s*$/.test(prefix)
          && !/(?:证据|出处|依据)(?:编号|标识|代码)?\s*[:：]?\s*$/.test(prefix)) return ref;
      return refs.get(ref) ?? '（出处待核对）';
    })
    .replace(/(?:依据|根据|参见|另见|(?<![未可])见)(?:证据|出处)?\s*(?=（出处待核对）)/g, '')
    .replace(/背景资料\s*(?:依据|病历)原文第(\d+)条/g, '背景资料第$1条')
    .replace(/规则\s*((?:本院|技能)规则原文)/g, '$1')
    .replace(LABEL_CODE, code => packetLabel(report, code as CheckItem['conclusion_code']));
}

export function displayFindingProse(text: string) {
  return readerCitationNotice(text).replace(/^(\s*(?:【需人工】\s*)?)I\d+\s*[:：]\s*/gm, '$1').trim();
}

export function buildPacketResultModel(report: PacketReaderReport) {
  const snapshot = report.coverage_snapshot, target = report.preparation_coverage?.target_selection;
  const scopeDecisions = new Map(target?.schema_version === 'target-selection/v2'
    ? target.decisions?.filter(decision => decision.state === 'unknown').map(decision => [decision.object_id, decision])
    : []);
  const scopeUnconfirmed = (snapshot?.objects || []).flatMap(obj => {
    const decision = scopeDecisions.get(obj.object_id);
    if (!decision) return [];
    return (obj.members?.length ? obj.members : [obj]).map((row, index) => {
      const sources = row.sources || [];
      const raw = row.raw_fields?.content;
      return {id: `${obj.object_id}:${index}`, name: obj.name || '未识别来源条目',
        label: frozenRecordLabel(row.raw_fields ? [row.raw_fields] : [], sources.map(source => source.source_date)),
        original: typeof raw === 'string' ? raw : '', sources, reason: decision.reason};
    });
  });
  const excluded = new Set(target?.decisions?.filter(decision =>
    decision.state === 'excluded' || scopeDecisions.has(decision.object_id)).map(decision => decision.object_id));
  const items = report.items || [];
  const itemIds = new Set(items.map(item => item.object_id));
  const frozenIds = snapshot?.object_ids || snapshot?.objects?.map(object => object.object_id) || [];
  const ids = [...new Set([...frozenIds.filter(id => !excluded.has(id) && (!target || target.decisions || itemIds.has(id))), ...itemIds])];
  const objects = objectsFor({...report, items}, ids);
  const byId = new Map(objects.map(object => [object.id, object]));
  const handles = new Map(objects.map(object => [object.id, `${object.name}（${object.label}）`]));
  const itemAspects = new Map(items.map(item => [item.check_id, item.check_label]));
  const checks = new Map(snapshot?.checks?.map(check => [check.check_id, check.label]));
  const aspectIds = [...new Set([...(snapshot?.check_ids || checks.keys()), ...itemAspects.keys()])];
  const aspects = aspectIds.map((id, index) => ({id, label: checks.get(id) || itemAspects.get(id) || `检查方面 ${index + 1}`}));
  const aspectById = new Map(aspects.map(aspect => [aspect.id, aspect]));
  const layered = isLayeredReport(report), categoryOf = layered ? packetCategory : legacyCheckCategory;
  const entries = items.map((item, itemIndex): ReportItem => {
    const category = categoryOf(item);
    const code = item.conclusion_code === 'out_of_scope' ? 'out_of_scope' : category;
    const conclusionWord = packetLabel(report, code);
    const excerpts = evidenceLabels(item, category === 'not_checked', report);
    const sourceLabels = excerpts.map(formatEvidenceLabel);
    const referenceLabels = layered ? reportEvidenceRefLabels(item, excerpts) : evidenceRefLabels(item);
    const showText = (text: unknown) => typeof text !== 'string' ? '' :
      layered ? displayProse(text, item, report, handles, referenceLabels) : displayRuleRefs(text, referenceLabels);
    const blockedOriginal = [...(item.hard_failures || []), ...(item.rejected_citations || []).map(value => value.code)]
      .some(code => /evidence|citation|quote|source|basis|cross_object|unsent/.test(code));
    const raw = category === 'not_checked' && !blockedOriginal
      ? item.raw_answer?.reason ?? (item.origin === 'host_missing' ? '' : item.reason) : '';
    const reviewReasons = !layered && category === 'manual_required'
      ? [...new Set((item.review_reasons || []).filter(reason => typeof reason === 'string' && /[\u3400-\u9fff]/.test(reason)
          && reason.trim().replace(/。$/, '') !== '该项分析仍需人工核查')
          .map(reason => displayRuleRefs(readerCitationNotice(reason), referenceLabels)))] : [];
    const reason = showText(item.reason);
    const advice = showText(item.recommendation);
    const adviceWord = advice.replace(/^[\s。.!！；;：:【】]+|[\s。.!！；;：:【】]+$/g, '');
    return {item, itemIndex, category, conclusionWord, referenceNotes: referenceLookupNotes(item, report),
      object: byId.get(item.object_id)!, aspect: aspectById.get(item.check_id)!,
      sourceLabels, reviewReasons, blockedOriginal,
      reason: category === 'manual_required' ? reason.replace(/^\s*【需人工】\s*/, '') : reason,
      rawReason: showText(raw), recommendation: report.packet_presentation?.recommendations[itemIndex]
        ?? (isPlatformResultState(adviceWord) || [conclusionWord, item.conclusion].includes(adviceWord) ? '' : advice)};
  });
  const {counts} = resultVisibility(entries, report.display, entry => entry.category);
  const rows = new Map<string, Map<string, ReportItem>>();
  const findings = new Map<string, Finding>();
  for (const entry of entries) {
    const {object, aspect, category} = entry;
    const cells = rows.get(object.id) || new Map<string, ReportItem>();
    if (!cells.has(aspect.id)) cells.set(aspect.id, entry);
    rows.set(object.id, cells);
    if (category !== 'issue' && category !== 'manual_required') continue;
    const recommendation = (entry.recommendation || '').trim().replace(/\r\n/g, '\n');
    const key = JSON.stringify([category, object.name, aspect.id, recommendation]);
    const group = findings.get(key) || {name: object.name, aspect, recommendation, items: []};
    group.items.push(entry);
    findings.set(key, group);
  }
  const groups = [...findings.values()];
  const issues = groups.filter(group => group.items[0].category === 'issue');
  const manual = groups.filter(group => group.items[0].category === 'manual_required');
  const unfinished = [...rows.values()].flatMap(cells => [...cells.values()].filter(entry => entry.category === 'not_checked'));
  const missing = Math.max(0, (report.completion?.expected_pairs ?? 0) - entries.length,
    objects.length * aspects.length - [...rows.values()].reduce((sum, cells) => sum + cells.size, 0));
  const unfinishedCount = Math.max(unfinished.length + missing, report.completion?.uncompleted_pairs ?? 0,
    report.completion?.host_missing_pairs ?? 0);
  return {layered, objects, aspects, rows, entries, counts, issues, manual, unfinished, unfinishedCount, scopeUnconfirmed};
}

export function findingCount(groups: Finding[]) {
  const items = groups.flatMap(group => group.items);
  return {groups: groups.length, records: new Set(items.map(entry => entry.item.object_id)).size,
    grouped: items.length > groups.length};
}

export function evidenceWarningText(code: string): string | null {
  if (code === 'basis_extra_fields_ignored' || code === 'packet_duplicate_json_key_ignored') return null;
  const text: Record<string, string> = {
    object_original_basis_missing: '这条结论没有引用被检查记录本身的原文，请打开原文核对。',
    reference_original_basis_missing: '这条结论没有引用依据资料或作者规则的原文，判断标准请自行核对。',
    literal_claim_unverified: '有些说法没能在原文中找到对应文字，请结合原文核对。',
    literal_quote_unverified: '这段引文没能在原文中逐字找到，请打开原文核对。',
    quote_missing: '这段引文没能在原文中逐字找到，请打开原文核对。',
    evidence_bound_to_other_check: '这段依据原本用于其他方面的判断，请结合原文核对。',
    cross_check_reference: '本项使用了其他检查方面的依据，请结合原文核对。',
    background_role_normalized: '部分引用来自其他记录，已作为参考材料展示。',
  };
  return text[code] || '有些内容需要结合原文核对。';
}

export type PacketResultSummary = ReturnType<typeof reportSummary>;

export function reportSummary(report: CheckItemsReportValue, model: ReturnType<typeof buildPacketResultModel>, inProgress = false, authorUnverified = false) {
  const completion = report.result_completion;
  const processing = completion ? completion.state === 'processing' : inProgress;
  const complete = !processing && !model.unfinishedCount && (completion
    ? completion.state === 'complete' && completion.coverage_known : report.completion.status === 'complete');
  const excluded = model.entries.length > 0 && model.entries.every(entry => entry.category === 'not_applicable');
  const issues = findingCount(model.issues), manual = findingCount(model.manual);
  const withRecords = ({grouped, records}: ReturnType<typeof findingCount>) => grouped ? `（涉及 ${records} 条记录）` : '';
  const problemText = `发现 ${issues.groups} 个问题${withRecords(issues)}`;
  const manualText = `${manual.groups} 项${packetLabel(report, 'manual_required')}${withRecords(manual)}`;
  const empty = model.objects.length === 0 && (completion?.expected ?? report.completion?.expected_pairs) === 0;
  const applicable = model.entries.filter(entry => !['not_checked', 'not_applicable'].includes(entry.category));
  const missingReferenceCodes = ['literal_quote_unverified', 'quote_missing', 'reference_original_basis_missing'];
  const referenceWarning = applicable.flatMap(({item}) => item.evidence_warnings || [])
    .find(warning => missingReferenceCodes.includes(warning.code));
  const referenceGap = model.entries.some(entry => entry.referenceNotes.length) || !!referenceWarning || applicable.some(({item, category}) =>
    ['unverified', 'partial', 'blocked'].includes(item.basis_status.reference_original)
    || (category === 'issue' || category === 'manual_required') && item.basis_status.reference_original === 'not_found');
  const referenceReason = referenceGap ? '部分检查项的出处需要核对，请查看对应项。' : null;
  const authorReferenceReview = authorUnverified ? '部分内容未核实' : '';

  let heading = '已完成';
  let scopeReview: string | null = null;
  if (processing) heading = ['检查中', issues.groups && problemText, manual.groups && manualText].filter(Boolean).join('，');
  else if (issues.groups) heading = manual.groups ? `${problemText}，另有 ${manualText}` : problemText;
  else if (model.unfinishedCount || completion?.state === 'incomplete' || !completion && report.completion.status === 'not_completed')
    heading = manual.groups ? `检查未完成，已有 ${manualText}` : '检查未完成';
  else if (empty && complete) heading = model.scopeUnconfirmed.length ? '暂无已确认的检查对象' : '未找到符合条件的对象';
  else if (excluded && complete) heading = '本次检查均不涉及';
  else if (manual.groups && complete) heading = `${packetLabel(report, 'no_concern')}，${manualText}`;
  else if (model.counts.no_concern) {
    const scopeUnconfirmed = !complete || completion?.can_claim_clear === false;
    const clear = packetLabel(report, 'no_concern');
    heading = scopeUnconfirmed || model.scopeUnconfirmed.length || referenceGap || authorUnverified ? '已检查项中' + clear : clear;
    if (manual.groups) heading += `，${manualText}`;
    if (scopeUnconfirmed) scopeReview = completion?.scope_note || '尚未确认是否已覆盖全部检查范围。';
  } else if (manual.groups) heading = manualText;

  const detailNote = heading === '已完成' ? '这次没有记录检查结论' : '';
  const tableIssueTypes = report.table_review_contract ? [...new Set(model.issues.map(group => group.aspect.label))] : undefined;
  return {heading, complete, empty, excluded, processing, referenceReason, authorReferenceReview, scopeReview, detailNote, tableIssueTypes};
}
