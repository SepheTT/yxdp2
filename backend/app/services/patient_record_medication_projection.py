"""Deterministic offline view. No database, config, model or runtime dependencies.

Input: frozen metadata, medication facts with sources, physical order-sheet rows.
Catalog is supplied as data. Unknown names are never inferred to be non-drugs.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

PROJECTION_VERSION = 'medication_projection/2'
FIELDS = ('name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
          'order_type', 'source_role', 'administration_note', 'recorded_execution_time')
PAIRS = {'┓': '┛', '┐': '┘', '┌': '└'}
MARKS = '┓┛┐┘┌└│┃'
ROUTE = r'(?:iv\s*drip|静脉滴注|静滴|静脉注射|口服|肌内注射|皮下注射|iv|im|po|ih|sc)'
FREQ = r'(?:术前\s*\d+\s*(?:min|分钟|h|小时)|术前|qd|bid|tid|qid|qod|qn|prn|st|q\d+h)'
UNIT = r'(?:mg/kg(?:[·/]min)?|ug/kg(?:[·/]min)?|μg/kg(?:[·/]min)?|ml/h|mL/h|mmol|mg|μg|ug|mcg|ml|mL|g|u|U|IU|片|粒|支|袋|滴)'
DOSE = re.compile(r'(?<![\w.])(?P<dose>\d+(?:\.\d+)?)\s*(?P<unit>' + UNIT + r')(?![a-zA-Z/])')
# Closed, reviewable form list; vocabulary evidence is in evaluation/medication/PROTOCOL.md.
# 注射剂 is explicitly user-approved; the other suffixes occur in the existing catalog.
DOSAGE_FORM_SUFFIXES = ('注射液', '注射剂', '片', '胶囊', '颗粒', '口服液',
                       '口服溶液', '混悬液', '乳膏', '软膏', '气雾剂', '栓',
                       '滴眼液', '溶液', '滴剂')
# 注射用… is a prefix form. Allow an opaque terminal brand annotation, never an alias.
INJECTION_FORM = re.compile(r'注射用[\u4e00-\u9fffA-Za-z0-9·-]+(?:\([\u4e00-\u9fffA-Za-z0-9·-]+\)|（[\u4e00-\u9fffA-Za-z0-9·-]+）)?')
SURGERY_ARRANGEMENT = re.compile(r'(?:拟定于.+?下行|拟行).+?术')
NON_DRUG = (
    ('nursing', r'.*(?:护理常规|级护理|监护(?:\[.*\])?|脉氧监测(?:.*)?|备皮)$'),
    ('diet', r'(?:普通饮食|.*禁(?:饮)?食.*|.*流质.*)'),
    ('discharge', r'(?:拟明日出院|[-—\s]*今日出院[-—\s]*)'),
    ('procedure', r'(?:拟定于\[.*\].*术\]?|.*科会诊)'),
    ('test', r'(?:CRP(?:[（(].*[）)])?|血常规、CRP|血沉\d*|细胞形态|.*(?:检查.*|测定.*|检测.*|分析.*|计数.*|抗体.*|病毒DNA.*|检验.*|培养及鉴定.*|基因测序.*)|(?:常规|离子)生化|血型组合.*|尿蛋白比肌酐)'),
)


def compact(value):
    return re.sub(r'\s+', '', str(value or '')).lower()


def identity(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:24]


def catalog_from_text(names, aliases):
    """No I/O: caller supplies the two existing catalog resources verbatim."""
    entries = {compact(n): n.strip() for n in names.splitlines() if n.strip() and not n.lstrip().startswith('#')}
    for line in aliases.splitlines():
        if line.strip() and not line.lstrip().startswith('#') and '|' in line:
            alias, canonical = line.split('|', 1)
            entries.setdefault(compact(alias), canonical.strip())
            entries.setdefault(compact(canonical), canonical.strip())
    return {'entries': entries, 'ref': {'names_sha256': hashlib.sha256(names.encode()).hexdigest(),
                                      'aliases_sha256': hashlib.sha256(aliases.encode()).hexdigest()}}


def classify(parsed, catalog, fields=None):
    name = parsed['name']
    candidate = compact(name)
    # Only explicit procurement/manufacturer annotations and concentration prefixes.
    candidate = re.sub(r'[（(](?:国采|集采|科伦|辰欣|石药)[）)]', '', candidate)
    candidate = re.sub(r'^\d+(?:\.\d+)?%', '', candidate)
    canonical = catalog['entries'].get(candidate)
    form = any(candidate.endswith(s) and len(candidate) > len(s) for s in DOSAGE_FORM_SUFFIXES) or bool(INJECTION_FORM.fullmatch(candidate))
    # Only parsed tokens or explicit cells from THIS row: no facts or shared-group usage.
    local = {k: (fields or {}).get(k) or parsed.get(k) for k in ('dose', 'unit', 'route')}
    grammar = form and all(local.values()) and all(re.fullmatch(pattern, str(local[k]), re.I)
        for k, pattern in (('dose', r'\d+(?:\.\d+)?'), ('unit', UNIT), ('route', ROUTE)))
    surgery = bool(SURGERY_ARRANGEMENT.search(compact(parsed['name_raw'])))
    category = 'surgery_arrangement' if surgery else next((k for k, p in NON_DRUG if re.fullmatch(p, name, re.I)), None)
    # A known drug with unexplained remaining text must not become a non-drug.
    mentions = any(k and k in candidate for k in catalog['entries'])
    if category and (canonical or grammar or (surgery and any(k and k in compact(parsed['name_raw']) for k in catalog['entries']))):
        return 'undetermined', None, 'drug_non_drug_conflict'
    if canonical:
        return 'drug', canonical, 'catalog_exact_or_restricted_alias'
    if grammar:
        return 'drug', None, 'order_grammar'
    if category and not mentions:
        return 'non_drug', None, category
    return 'undetermined', None, 'unexplained_name_remainder' if mentions else 'catalog_not_recognised'


def parse_cell(raw):
    """Tokenise suffix, preserving original strings; do not repair numeric noise."""
    clean = re.sub('[' + MARKS + ']', ' ', raw)
    clean = re.sub(r'\s+', ' ', clean).strip()
    result = {k: None for k in ('dose', 'unit', 'route', 'frequency', 'administration_note')}
    raw_values, issues = {}, []
    match = DOSE.search(clean)
    suffix = ''
    if match:
        name = clean[:match.start()].strip()
        result.update(dose=match['dose'], unit=match['unit'])
        raw_values.update(dose_raw=match.group(), unit_raw=match['unit'])
        suffix = clean[match.end():].strip()
    else:
        # Usage-only continuation or a drug with no dose; never consume part of its name.
        m = re.search(r'\s+(?=' + ROUTE + r'\b|' + FREQ + r'\b)', clean, re.I)
        name, suffix = (clean[:m.start()].strip(), clean[m.end():]) if m else (clean, '')
        if re.fullmatch(r'(?:' + ROUTE + '|' + FREQ + r')(?:\s+.*)?', clean, re.I):
            name, suffix = '', clean
        if re.search(r'\d\s+(?:m\s+g|m\s+l)|\d\.\d+\s+\d', clean, re.I):
            issues.append('dose_unit_noise')
    remainder = suffix
    for field, pattern in (('route', ROUTE), ('frequency', FREQ), ('administration_note', r'造影用|皮试')):
        matches = list(re.finditer(r'(?<!\w)(' + pattern + r')(?!\w)', remainder, re.I))
        # Chinese tokens don't have word boundaries around a following dose/name.
        if not matches and field in ('frequency', 'administration_note'):
            matches = list(re.finditer('(' + pattern + ')', remainder, re.I))
        if len(matches) == 1:
            token = matches[0].group()
            raw_values[field + '_raw'] = token
            result[field] = re.sub(r'\s+', ' ', token).strip()
            remainder = remainder[:matches[0].start()] + ' ' + remainder[matches[0].end():]
        elif len(matches) > 1:
            issues.append('conflicting_sources')
    if remainder.strip():
        issues.append('unparsed_administration_suffix')
    result.update(name=name, **raw_values, name_raw=raw, issues=issues)
    return result


def row_key(row):
    return (row.get('document_id'), row.get('unit_id'), row.get('page_no'), row.get('row_no'))


def source_for(snapshot, row, field=None):
    return {**{k: snapshot.get(k) for k in ('version_id', 'parse_run_id', 'generation_id')},
            **{k: row.get(k) for k in ('document_id', 'document_type', 'page_no', 'unit_id', 'table_id', 'row_no', 'source_hash')},
            'cell_columns': row.get('field_columns', {}).get(field, [2]),
            'excerpt': row.get('name_raw', '') if field not in row.get('fields', {}) else row['fields'][field],
            'can_highlight': False, 'location_precision': 'page_row_cell'}


def project_medications(snapshot, catalog):
    """Return a new view without mutating inputs; scan full documents before output."""
    snapshot = copy.deepcopy(snapshot)
    output = {k: snapshot.get(k) for k in ('encounter_id', 'version_id', 'parse_run_id', 'structure_id', 'generation_id', 'file_sha256')}
    output.update(schema_version=1, projection_version=PROJECTION_VERSION, catalog_ref=catalog['ref'],
                  list_id=identity([snapshot, PROJECTION_VERSION, catalog['ref']]), items=[], excluded_items=[],
                  unresolved_items=[], row_decisions=[], issues=[], partitions={}, limitations=snapshot.get('limitations', []) + [{'code': 'offline_order_sheets_only_other_sources_not_validated'}])
    by_row = {}
    for fact in snapshot.get('facts', []):
        if fact.get('generation_id') != snapshot.get('generation_id'):
            raise ValueError('fact_generation_mismatch')
        for source in fact.get('sources', []):
            for k in ('version_id', 'parse_run_id'):
                if source.get(k) and source[k] != snapshot.get(k):
                    raise ValueError('source_snapshot_identity_mismatch')
            by_row.setdefault(row_key(source), []).append(fact)
    rows = sorted(snapshot.get('rows', []), key=lambda r: (r.get('document_id', ''), r['page_no'], r.get('order_index', 0), r.get('unit_id', ''), r['row_no']))
    if len({row_key(r) for r in rows}) != len(rows):
        raise ValueError('duplicate_input_row_identity')
    represented = set()
    active, last_row = [], None

    def issue(items, code):
        for item in items:
            if code not in item['issues']:
                item['issues'].append(code)

    def finish(closed):
        nonlocal active
        if not active:
            return
        members = [i for i, _ in active]
        if not closed:
            issue(members, 'group_unclosed')
        valid = closed and all(i['classification'] == 'drug' and not r.get('structure_defect') and 'group_scope_ambiguous' not in i['issues'] for i, r in active)
        # Explicit bracket is a shared-usage grammar; no adjacent-row/time inference.
        starts = {compact(i.get('start_time')) for i in members}
        stops = {compact(i.get('stop_time')) for i in members}
        if len(starts) > 1 or len(stops) > 1:
            issue(members, 'group_scope_ambiguous')
            valid = False
        if len({r['page_no'] for _, r in active}) > 1 and not all(r.get('continues_group') for _, r in active[1:]):
            issue(members, 'group_scope_ambiguous')
            valid = False
        if any(any(c in i['issues'] for c in ('unparsed_administration_suffix', 'dose_unit_noise', 'source_structure_defect')) for i in members):
            issue(members, 'group_scope_ambiguous')
            valid = False
        if not all(i['classification'] == 'drug' for i in members):
            issue(members, 'group_scope_ambiguous')
        conflicts = {f for f in ('route', 'frequency') if len({compact(i[f]) for i in members if i.get(f)}) > 1}
        if conflicts:
            issue(members, 'conflicting_sources')
            valid = False
        if valid and not any('conflicting_sources' in i['issues'] for i in members):
            shared, shared_row = active[-1]
            for i, row in active[:-1]:
                for field in ('route', 'frequency'):
                    if not i.get(field) and shared.get(field):
                        i[field] = shared[field]
                        i[field + '_raw'] = shared.get(field + '_raw', shared[field])
                        i['field_quality'][field] = 'explicit_inheritance'
                        i['field_sources'][field] = [source_for(snapshot, row, field)] + [
                            {**s, 'inherited_from': shared['item_id'], 'rule': 'explicit_bracket_usage', 'group_id': shared['group_id']}
                            for s in shared['field_sources'][field]]
        active = []

    for row in rows:
        raw = row.get('name_raw', '')
        if not raw.strip() and not any(str(c or '').strip() for c in row.get('cells', [])):
            continue
        if active and last_row and (row['document_id'] != last_row['document_id'] or
                (row['page_no'] != last_row['page_no'] and not row.get('continues_group')) or
                (row['page_no'] == last_row['page_no'] and row['unit_id'] != last_row['unit_id'] and not row.get('continues_group'))):
            finish(False)
        parsed = parse_cell(raw)
        refs = by_row.get(row_key(row), [])
        # Only explicit connector + no new drug/name/time permits continuation.
        if (active and not parsed['name'] and any(c in raw for c in MARKS)
                and not any(row.get('fields', {}).get(f) for f in ('start_time', 'stop_time'))
                and not parsed['issues']):
            previous = active[-1][0]
            for field in ('dose', 'unit', 'route', 'frequency'):
                if parsed.get(field):
                    if previous.get(field) and compact(previous[field]) != compact(parsed[field]):
                        issue([previous], 'conflicting_sources')
                        previous['field_quality'][field] = 'conflict'
                    else:
                        previous[field] = parsed[field]
                        previous[field + '_raw'] = parsed.get(field + '_raw', parsed[field])
                        previous['field_sources'][field] = [source_for(snapshot, row, field)]
                        previous['field_quality'][field] = 'explicit_continuation'
            previous['sources'].append(source_for(snapshot, row))
            previous['sources'].extend(s for f in refs for s in f['sources'])
            previous['fact_refs'].extend({k: f[k] for k in ('generation_id', 'occurrence_id', 'fact_id')} for f in refs)
            previous['fact_quality'].extend(f['quality'] for f in refs)
            represented.add(row_key(row))
            output['row_decisions'].append({'row_key': list(row_key(row)), 'page_no': row['page_no'], 'row_no': row['row_no'],
                'classification': previous['classification'], 'reason': 'explicit_continuation', 'item_ids': [previous['item_id']]})
            previous['group_raw'] += ''.join(c for c in raw if c in MARKS)
            closes = [c for c in raw if c in PAIRS.values()]
            if closes:
                correct_pair = len(closes) == 1 and closes[0] == PAIRS[active[0][0]['_open']]
                if not correct_pair:
                    issue([i for i, _ in active], 'group_scope_ambiguous')
                finish(correct_pair)
            last_row = row
            continue
        classification, canonical, reason = classify(parsed, catalog, row.get('fields'))
        represented.update(row_key(s) for f in refs for s in f['sources'] if row_key(s) == row_key(row))
        item = {**parsed, 'raw_cells': row.get('cells', []), 'item_id': identity([output['list_id'], row_key(row)]), 'canonical_name': canonical,
                'drug_code': None, 'classification': classification, 'classification_reason': reason,
                'derived_from': 'transcription_and_facts' if refs else 'transcription',
                'fact_refs': [{k: f[k] for k in ('generation_id', 'occurrence_id', 'fact_id')} for f in refs],
                'fact_quality': [f['quality'] for f in refs], 'sources': [source_for(snapshot, row)] + [s for f in refs for s in f['sources']],
                'field_sources': {}, 'field_quality': {}, 'group_id': None, 'group_member_index': None,
                'group_raw': ''.join(c for c in raw if c in MARKS), 'order_type': row.get('order_type', 'unknown'),
                'source_role': row.get('source_role', 'order'), 'encounter_scope': 'current', 'assertion': 'recorded_order'}
        if reason == 'order_grammar':
            issue([item], 'catalog_unmatched')
        for field, value in row.get('fields', {}).items():
            if value:
                if item.get(field) and compact(item[field]) != compact(value):
                    issue([item], 'conflicting_sources')
                item[field] = value
                item[field + '_raw'] = value
        # Preserve fact fields/quality and expose disagreement; never borrow another source's value.
        item['original_fact_fields'] = [f['payload']['fields'] for f in refs]
        for f in refs:
            for field, value in f['payload']['fields'].items():
                if field in FIELDS and field != 'name' and value and item.get(field) and compact(value) != compact(item[field]):
                    # Chinese order-type literals represent the same declared partition.
                    if field == 'order_type' and value in ('长期', '临时'):
                        continue
                    issue([item], 'conflicting_sources')
        if row.get('structure_defect'):
            issue([item], 'source_structure_defect')
        if row.get('scan_origin'):
            issue([item], 'scan_origin_needs_review')
        item['dose_kind'] = ('per_kg_rate' if '/kg' in (item.get('unit') or '') and 'min' in item['unit'] else
                             'per_kg' if '/kg' in (item.get('unit') or '') else
                             'infusion_rate' if '/h' in (item.get('unit') or '') else
                             'single_dose' if item.get('dose') else 'unknown')
        for field in ('start_time', 'stop_time'):
            value = item.get(field)
            item[field + '_precision'] = 'minute' if value and re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', value) else 'unknown' if value else None
            if value and item[field + '_precision'] == 'unknown':
                issue([item], 'unparsed_time:' + field)
        for field in FIELDS:
            if item.get(field) is not None:
                item['field_sources'][field] = [source_for(snapshot, row, field)]
                item['field_quality'][field] = 'explicit_value'
        openers = [c for c in raw if c in PAIRS]
        closers = [c for c in raw if c in PAIRS.values()]
        if openers:
            if active:
                issue([i for i, _ in active] + [item], 'group_scope_ambiguous')
                finish(False)
            active = [(item, row)]
            item['group_id'] = identity([row_key(row), openers[0]])
            item['_open'] = openers[0]
            item['group_member_index'] = 0
            if len(openers) != 1 or closers:
                issue([item], 'group_scope_ambiguous')
        elif active:
            # Every intervening physical data row is scanned, even unresolved/non-drug rows.
            item['group_id'] = active[0][0]['group_id']
            item['group_member_index'] = len(active)
            active.append((item, row))
        elif closers or any(c in raw for c in '│┃'):
            issue([item], 'group_scope_ambiguous')
        if closers and active:
            if len(closers) != 1 or PAIRS[active[0][0]['_open']] != closers[0]:
                issue([i for i, _ in active], 'group_scope_ambiguous')
                finish(False)
            else:
                finish(True)
        target = {'drug': 'items', 'non_drug': 'excluded_items', 'undetermined': 'unresolved_items'}[classification]
        output[target].append(item)
        output['row_decisions'].append({'row_key': list(row_key(row)), 'page_no': row['page_no'], 'row_no': row['row_no'],
                                       'classification': classification, 'reason': reason, 'item_ids': [item['item_id']]})
        last_row = row
    finish(False)
    # Preserve every source outside the handled sheets; this prototype makes no completeness claim there.
    for f in snapshot.get('facts', []):
        for s in f['sources']:
            if row_key(s) in represented:
                continue
            output['unresolved_items'].append({'item_id': identity([f['occurrence_id'], s.get('source_id')]),
                'name_raw': f['payload']['fields'].get('name'), 'classification': 'undetermined',
                'classification_reason': 'outside_prototype_order_sheet_scope', 'original_fact_fields': [f['payload']['fields']],
                'source_role': 'administration_record' if s.get('document_type') in ('麻醉记录', '麻醉小结') else 'billing' if s.get('document_type') == '费用清单' else 'consent_or_plan' if s.get('document_type') in ('知情同意书', '术前讨论') else 'narrative_mention', 'fact_quality': [f['quality']], 'fact_refs': [{k: f[k] for k in ('generation_id', 'occurrence_id', 'fact_id')}],
                'sources': [s], 'field_sources': {}, 'issues': ['outside_prototype_order_sheet_scope']})
    for bucket in ('items', 'excluded_items', 'unresolved_items'):
        for i in output[bucket]:
            i.pop('_open', None)
            if bucket != 'excluded_items' and i.get('source_role') == 'order':
                for field in ('dose', 'unit', 'route', 'frequency', 'start_time'):
                    if not i.get(field):
                        i['field_quality'][field] = 'missing'
                        issue([i], 'missing_field:' + field)
            i['quality'] = 'needs_review' if i['issues'] or 'needs_review' in i['fact_quality'] else 'parsed'
            output['partitions'].setdefault(i['source_role'], []).append(i['item_id'])
            output['issues'].extend({'item_id': i['item_id'], 'code': code} for code in i['issues'])
    output['coverage'] = {'status': 'partial', 'order_nonempty_rows': len(output['row_decisions']),
                          'order_drug_members': len(output['items']), 'non_drug_rows': len(output['excluded_items']),
                          'undetermined_order_rows': sum(r['classification'] == 'undetermined' for r in output['row_decisions']),
                          'failed_pages': snapshot.get('failed_pages', [])}
    return output
