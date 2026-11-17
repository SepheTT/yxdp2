import type {CheckItem, CheckItemsReportValue} from './CheckItemsReport';
import {packetAuthorWord, packetCategory, packetLabels, type PacketCategory} from './packet-result-presentation';

export type PendingCategory = 'issue' | 'manual_required' | 'not_checked';
export type PacketRecord = {item: CheckItem; date: string | null; tabLabel: string};
export type PacketRow = {key: string; checkId: string; checkLabel: string; category: PendingCategory; word: string; corresponding: string[]; records: PacketRecord[]};
export type PacketGroup = {key: string; name: string; objectCount: number; dateRange: string | null; rows: PacketRow[]; restCount: number};
export type PacketResultModel = {
  counts: Record<PacketCategory, number>;
  total: number; pending: number; objectCount: number; checkCount: number;
  groups: PacketGroup[];
};

const priority: Record<PendingCategory, number> = {issue: 0, manual_required: 1, not_checked: 2};

/** Only the frozen object snapshot supplies record dates; citation dates describe excerpts. */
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

/** Number each object once, so references and tabs agree across checks and categories. */
function objectDisplayLabels(report: CheckItemsReportValue, dates: Map<string, string>) {
  const names = new Map<string, string>();
  for (const item of report.items) {
    if (!names.has(item.object_id)) names.set(item.object_id, '');
    if (!names.get(item.object_id) && item.object_name?.trim()) names.set(item.object_id, item.object_name);
  }
  for (const object of report.coverage_snapshot?.objects || []) {
    if (!names.get(object.object_id)) names.set(object.object_id, object.name?.trim() ? object.name : '');
  }
  const labels = new Map<string, {name: string; dateLabel: string | null}>();
  const seenDates = new Map<string, number>();
  for (const [id, objectName] of names) {
    const name = objectName || '未命名记录', short = dates.get(id)?.slice(5);
    const key = JSON.stringify([name, short]);
    const n = short ? (seenDates.get(key) || 0) + 1 : 0;
    if (short) seenDates.set(key, n);
    labels.set(id, {name, dateLabel: short ? short + (n > 1 ? `（${n}）` : '') : null});
  }
  return labels;
}

export function objectHandleLabels(report: CheckItemsReportValue): Map<string, string> {
  return new Map([...objectDisplayLabels(report, objectDates(report))].map(([id, {name, dateLabel}]) =>
    [id, dateLabel ? `${name}（${dateLabel}）` : name]));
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
const LABEL_CODE = /\b(issue|no_concern|manual_required|not_applicable|out_of_scope|not_checked)\b/g;
const CODE_CATEGORY: Record<string, PacketCategory> = {issue: 'issue', no_concern: 'no_concern', manual_required: 'manual_required',
  not_applicable: 'not_applicable', out_of_scope: 'not_applicable', not_checked: 'not_checked'};

/** Request-local evidence numbers mapped to what the detail page shows for this item; the numbering follows its 依据原文 list. */
export function evidenceRefLabels(item: CheckItem): Map<string, string> {
  const listed = packetCategory(item) === 'not_checked' ? item.basis : item.basis.filter(b => b.role !== 'object_original');
  const labels = new Map<string, string>();
  for (const basis of item.basis) {
    if (!basis.wire_ref || labels.has(basis.wire_ref)) continue;
    const n = listed.indexOf(basis) + 1;
    labels.set(basis.wire_ref, basis.role === 'object_original' ? '本条记录原文'
      : basis.role === 'local_rule_original' ? '作者规则'
        : basis.role === 'reference_original' && basis.document_name?.trim() ? `依据资料《${basis.document_name.trim()}》`
          : n > 0 ? `依据原文第${n}条` : '其他材料');
  }
  return labels;
}

/** Display-only, deterministic: saved reason/raw answers are never rewritten. Unmatched numbers are not guessed. */
export function displayProse(text: string, item: CheckItem, report: CheckItemsReportValue, handleLabels: Map<string, string>): string {
  if (!text) return text;
  const refs = evidenceRefLabels(item);
  const aliases = report.coverage_snapshot?.packet_v2?.answer_contract?.label_aliases || {};
  return replaceObjectHandles(text, handleLabels)
    .replace(EVIDENCE_RANGE, '多条材料')
    .replace(EVIDENCE_REF, ref => refs.get(ref) ?? '其他材料')
    .replace(LABEL_CODE, code => {
      const words = Object.entries(aliases).filter(([, value]) => value === code).map(([word]) => word);
      return words.length === 1 ? words[0] : packetLabels[CODE_CATEGORY[code]];
    });
}

export function buildPacketResultModel(report: CheckItemsReportValue): PacketResultModel {
  const counts: Record<PacketCategory, number> = {issue: 0, manual_required: 0, not_checked: 0, no_concern: 0, not_applicable: 0};
  const dates = objectDates(report);
  const displayLabels = objectDisplayLabels(report, dates);
  const itemObjectCount = new Set(report.items.map(i => i.object_id)).size;
  const targetSelection = report.preparation_coverage?.target_selection, targetCounts = targetSelection?.counts;
  const validTargetCounts = targetCounts && (['candidate','included','excluded','unknown'] as const)
    .every(key => Number.isSafeInteger(targetCounts[key]) && targetCounts[key] >= 0)
    && targetCounts.candidate === targetCounts.included + targetCounts.excluded + targetCounts.unknown;
  const objectCount = targetSelection !== undefined
    ? validTargetCounts ? targetCounts.included + targetCounts.unknown : itemObjectCount
    : report.coverage_snapshot?.object_ids?.length ?? itemObjectCount;
  const groups = new Map<string, {group: PacketGroup; ids: Set<string>; dates: Set<string>; rows: Map<string, PacketRow>}>();
  const checkOrder = new Map((report.coverage_snapshot?.check_ids || []).map((id, index) => [id, index]));
  for (const item of report.items) {
    const category = packetCategory(item);
    counts[category]++;
    const name = item.object_name?.trim() ? item.object_name : '未命名记录';
    let entry = groups.get(name);
    if (!entry) {
      entry = {group: {key: name, name, objectCount: 0, dateRange: null, rows: [], restCount: 0}, ids: new Set(), dates: new Set(), rows: new Map()};
      groups.set(name, entry);
    }
    entry.ids.add(item.object_id);
    const date = dates.get(item.object_id) || null;
    if (date) entry.dates.add(date);
    if (category === 'no_concern' || category === 'not_applicable') { entry.group.restCount++; continue; }
    const key = `${name}|${item.check_id}|${category}`;
    let row = entry.rows.get(key);
    if (!row) {
      row = {key, checkId: item.check_id, checkLabel: item.check_label, category, ...packetAuthorWord(item, report), records: []};
      entry.rows.set(key, row);
    }
    row.records.push({item, date, tabLabel: ''});
  }
  const result: PacketGroup[] = [];
  for (const {group, ids, dates: groupDates, rows} of groups.values()) {
    if (!rows.size) continue;
    group.objectCount = ids.size;
    const sortedDates = [...groupDates].sort();
    group.dateRange = sortedDates.length > 1 ? `${sortedDates[0].slice(5)} 至 ${sortedDates.at(-1)!.slice(5)}` : sortedDates[0]?.slice(5) || null;
    group.rows = [...rows.values()].sort((a, b) => priority[a.category] - priority[b.category]
      || (checkOrder.get(a.checkId) ?? Infinity) - (checkOrder.get(b.checkId) ?? Infinity));
    for (const row of group.rows) {
      row.records.forEach((record, index) => {
        record.tabLabel = displayLabels.get(record.item.object_id)?.dateLabel || `记录 ${index + 1}`;
      });
      // Same category may have several author words. Do not pick one for the whole merged row.
      const words = row.records.map(r => packetAuthorWord(r.item, report));
      if (words.some(w => w.word !== row.word)) {
        row.word = packetLabels[row.category];
        row.corresponding = [...new Set(words.flatMap(w => w.corresponding.length ? w.corresponding : [w.word]))];
      }
    }
    result.push(group);
  }
  result.sort((a, b) => priority[a.rows[0].category] - priority[b.rows[0].category]);
  counts.not_checked = report.completion.uncompleted_pairs ?? counts.not_checked;
  return {counts, total: Object.values(counts).reduce((sum, n) => sum + n, 0), pending: counts.issue + counts.manual_required,
    objectCount,
    checkCount: report.coverage_snapshot?.check_ids?.length ?? new Set(report.items.map(i => i.check_id)).size, groups: result};
}

export function filterRows(model: PacketResultModel, category: PendingCategory | null): PacketGroup[] {
  return model.groups.map(group => ({...group, rows: group.rows.filter(row => category === null || row.category === category)})).filter(group => group.rows.length > 0);
}

export function evidenceWarningText(code: string): string | null {
  if (code === 'basis_extra_fields_ignored' || code === 'packet_duplicate_json_key_ignored') return null;
  const text: Record<string, string> = {
    object_original_basis_missing: '这条结论没有引用被检查记录本身的原文，请打开病历核对。',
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
