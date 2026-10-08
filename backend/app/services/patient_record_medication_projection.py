"""Deterministic offline view. No database, config, model or runtime dependencies.

Input: frozen metadata, medication facts with sources, physical order-sheet rows.
Catalog is supplied as data. Unknown names are never inferred to be non-drugs.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

from app.services.patient_record_medication_vocabulary import ROUTE, FREQ, DOSAGE_FORM_SUFFIXES, strip_name_notes, normalize_width

from app.services import patient_record_terminology as terms


def lexical_patterns(vocabulary):
    if vocabulary is None:
        return ROUTE, FREQ
    route, frequency = terms.patterns(vocabulary)
    # Retain M4 lexical tokens absent from the semantic seed as unknown raw.
    return (r'(?:' + route + '|' + ROUTE + r'(?![A-Za-z0-9_]))', frequency)


PROJECTION_VERSION = 'medication_projection/7-order'
FIELDS = ('name', 'dose', 'unit', 'route', 'frequency', 'start_time', 'stop_time',
          'order_type', 'source_role', 'administration_note', 'recorded_execution_time')
PAIRS = {'┓': '┛', '┐': '┘', '┌': '└'}
MARKS = '┓┛┐┘┌└│┃'
UNIT = r'(?:mg/kg(?:[·/]min)?|ug/kg(?:[·/]min)?|μg/kg(?:[·/]min)?|ml/h|mL/h|mmol|mg|μg|ug|mcg|ml|mL|g|u|U|IU|片|粒|支|袋|滴)'
DOSE = re.compile(r'(?<![\w.])(?P<dose>\d+(?:\.\d+)?)\s*(?P<unit>' + UNIT + r')(?![a-zA-Z/])')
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
    return re.sub(r'\s+', '', normalize_width(value)).lower()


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


def classify(parsed, catalog, fields=None, vocabulary=None):
    route_pattern, _ = lexical_patterns(vocabulary)
    name = parsed['name']
    candidate = compact(strip_name_notes(name)[0])
    candidate = re.sub(r'^\d+(?:\.\d+)?%', '', candidate)
    canonical = catalog['entries'].get(candidate)
    form = any(candidate.endswith(s) and len(candidate) > len(s) for s in DOSAGE_FORM_SUFFIXES) or bool(INJECTION_FORM.fullmatch(candidate))
    # Only parsed tokens or explicit cells from THIS row: no facts or shared-group usage.
    local = {k: (fields or {}).get(k) or parsed.get(k) for k in ('dose', 'unit', 'route')}
    local_usage = all(local.values()) and all(re.fullmatch(pattern, normalize_width(local[k]), re.I)
        for k, pattern in (('dose', r'\d+(?:\.\d+)?'), ('unit', UNIT), ('route', route_pattern)))
    grammar = form and local_usage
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
    if (candidate and not mentions and not form and local_usage and not any(c in candidate for c in '()[]{}')
            and not parsed.get('issues')):
        # Evidence for a medication-shaped row, not enough to classify a drug.
        # Never use neighbouring group values or facts to qualify this gap.
        return 'undetermined', None, 'catalog_gap'
    return 'undetermined', None, 'unexplained_name_remainder' if mentions else 'catalog_not_recognised'


def parse_cell(raw, vocabulary=None):
    """Tokenise suffix, preserving original strings; do not repair numeric noise."""
    route_pattern, frequency_pattern = lexical_patterns(vocabulary)
    clean = re.sub('[' + MARKS + ']', ' ', raw)
    # The caller supplies ONE physical cell. Join Chinese word wrapping inside
    # that cell only; ASCII/numeric breaks remain whitespace, never OCR repair.
    clean = re.sub(r'(?<=[\u4e00-\u9fff])[ \t]*\r?\n[ \t]*(?=[\u4e00-\u9fff])', '', clean)
    original_clean = re.sub(r'\s+', ' ', clean).strip()
    if vocabulary is not None:
        # Keep offsets and original width/wrapping for raw token slices.
        original_clean = re.sub('[' + MARKS + ']', ' ', raw)
    clean = normalize_width(original_clean)
    result = {k: None for k in ('dose', 'unit', 'route', 'frequency', 'administration_note')}
    raw_values, issues = {}, []
    match = DOSE.search(clean)
    suffix = ''
    if match:
        name = original_clean[:match.start()].strip()
        result.update(dose=match['dose'], unit=match['unit'])
        raw_values.update(dose_raw=match.group(), unit_raw=match['unit'])
        suffix = clean[match.end():].strip()
    else:
        # Usage-only continuation or a drug with no dose; never consume part of its name.
        boundary = r'\b' if vocabulary is None else ''
        m = re.search(r'\s+(?=' + route_pattern + boundary + r'|' + frequency_pattern + boundary + r')', clean, re.I)
        name, suffix = (original_clean[:m.start()].strip(), clean[m.end():]) if m else (original_clean, '')
        if re.fullmatch(r'(?:' + route_pattern + '|' + frequency_pattern + r')(?:\s+.*)?', clean, re.I):
            name, suffix = '', clean
        if re.search(r'\d\s+(?:m\s+g|m\s+l)|\d\.\d+\s+\d', clean, re.I):
            issues.append('dose_unit_noise')
    remainder = suffix
    for field, pattern in (('route', route_pattern), ('frequency', frequency_pattern), ('administration_note', r'造影用|皮试')):
        matches = list(re.finditer(r'(?<!\w)(' + pattern + r')(?!\w)', remainder, re.I))
        # Chinese tokens don't have word boundaries around a following dose/name.
        if not matches:
            matches = [m for m in re.finditer('(' + pattern + ')', remainder, re.I)
                       if not m.group().isascii() or
                       ((m.start() == 0 or not remainder[m.start()-1].isalpha()) and
                        (m.end() == len(remainder) or not remainder[m.end()].isalpha()))]
        if len(matches) == 1:
            token = matches[0].group()
            raw_values[field + '_raw'] = token
            result[field] = re.sub(r'\s+', ' ', token).strip()
            remainder = remainder[:matches[0].start()] + ' ' + remainder[matches[0].end():]
        elif len(matches) > 1:
            issues.append('conflicting_sources')
            if vocabulary is not None:
                raw_values[field + '_raw'] = raw
    if remainder.strip():
        issues.append('unparsed_administration_suffix')
        if vocabulary is not None:
            raw_values['usage_remainder_raw'] = remainder.strip()
            # An unresolved adjunct may qualify a frequency (e.g. pain/PRN).
            # Do not publish a successful substring from that same suffix.
            if result.get('frequency'):
                raw_values['frequency_raw'] = suffix
            if not result.get('route'):
                raw_values['route_raw'] = remainder.strip()
    if vocabulary is not None:
        # Preserve the existing name/classification grammar while token spans
        # keep their unmodified cell offsets and name_raw keeps the full cell.
        name = re.sub(r'(?<=[\u4e00-\u9fff])[ \t]*\r?\n[ \t]*(?=[\u4e00-\u9fff])', '', name)
        name = re.sub(r'\s+', ' ', name).strip()
    name_for_matching, name_notes = strip_name_notes(name)
    result.update(name=name, name_for_matching=name_for_matching, name_notes=name_notes,
                  **raw_values, name_raw=raw, issues=issues)
    if vocabulary is not None:
        # Locate each token in the unmodified physical cell, never joined cells.
        for field, pattern in (('route', route_pattern), ('frequency', frequency_pattern)):
            matches=list(re.finditer(pattern, raw, re.I))
            matches=[m for m in matches if m.start()==0 or not raw[m.start()-1].isascii() or not raw[m.start()-1].isalnum()]
            if len(matches)==1 and result.get(field) and not remainder.strip():
                result[field+'_raw']=matches[0].group()
    return result


def row_key(row):
    return (row.get('document_id'), row.get('unit_id'), row.get('page_no'), row.get('row_no'))


def source_for(snapshot, row, field=None):
    return {**{k: snapshot.get(k) for k in ('version_id', 'parse_run_id', 'generation_id')},
            **{k: row.get(k) for k in ('document_id', 'document_type', 'page_no', 'unit_id', 'table_id', 'row_no', 'source_hash')},
            'cell_columns': row.get('field_columns', {}).get(field, [2]),
            'excerpt': row.get('name_raw', '') if field not in row.get('fields', {}) else row['fields'][field],
            'can_highlight': False, 'location_precision': 'page_row_cell'}


def _clear_page_group_boundaries(snapshot, rows):
    """Prove the narrow last-row opener / next-page first-row closer grammar.

    Page adjacency alone is not evidence. Both native tables must belong to
    exactly the same order document and have the same recognised column layout.
    Missing metadata, intervening rows, defects or mismatched brackets abstain.
    Returns row identities, without editing frozen rows or explicit flags.
    """
    units = {u['unit_id']: u for u in snapshot.get('units', [])}
    owners = {}
    for d in snapshot.get('documents', []):
        for uid in d.get('unit_ids', []):
            owners.setdefault(uid, []).append(d)

    def layout(row):
        u = units.get(row['unit_id'], {})
        docs = owners.get(row['unit_id'], [])
        if (len(docs) != 1 or docs[0].get('document_id') != row.get('document_id')
                or '医嘱单' not in docs[0].get('document_type', '') or u.get('unit_type') != 'table'
                or u.get('page_no') != row['page_no'] or row.get('structure_defect') or u.get('structure_defect')):
            return None
        grid = (u.get('table_ref') or {}).get('raw_structure', {}).get('rows') or u.get('table_rows', [])
        for r in grid:
            if any(isinstance(c, dict) and (c.get('row_span', 1) != 1 or c.get('col_span', 1) != 1) for c in r):
                continue
            cells = [str(c.get('text') or '') if isinstance(c, dict) else str(c or '') for c in r]
            if any('医嘱内容' in c for c in cells):
                return tuple(compact(c) for c in cells) if len(cells) in (6, 7, 9, 10) and len(row.get('cells', [])) == len(cells) else None
        return None

    proven = set()
    for previous, current in zip(rows, rows[1:]):
        opens = [c for c in previous.get('name_raw', '') if c in PAIRS]
        closes = [c for c in current.get('name_raw', '') if c in PAIRS.values()]
        if (previous.get('document_id') != current.get('document_id') or current['page_no'] != previous['page_no'] + 1
                or len(opens) != 1 or closes != [PAIRS[opens[0]]]
                or any(c in previous.get('name_raw', '') for c in PAIRS.values())
                or any(c in current.get('name_raw', '') for c in PAIRS)):
            continue
        a, b = layout(previous), layout(current)
        if a and a == b and previous.get('order_type') == current.get('order_type'):
            proven.add(row_key(current))
    return proven


def project_medications(snapshot, catalog):
    """Return a new view without mutating inputs; scan full documents before output."""
    snapshot = copy.deepcopy(snapshot)
    vocabulary = terms.restore(snapshot.get('terminology_context'))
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
    page_boundaries = _clear_page_group_boundaries(snapshot, rows)

    def continues(row):
        return row.get('continues_group') or row_key(row) in page_boundaries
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
        def eligible_member(i):
            return i['classification'] == 'drug' or (
                i['classification'] == 'undetermined' and i['classification_reason'] == 'catalog_gap')

        valid = closed and all(eligible_member(i) and not r.get('structure_defect') and 'group_scope_ambiguous' not in i['issues'] for i, r in active)
        # Explicit bracket is a shared-usage grammar; no adjacent-row/time inference.
        starts = {compact(i.get('start_time')) for i in members}
        stops = {compact(i.get('stop_time')) for i in members}
        if len(starts) > 1 or len(stops) > 1:
            issue(members, 'group_scope_ambiguous')
            valid = False
        if any(r['page_no'] != prior['page_no'] and not continues(r)
               for (_, prior), (_, r) in zip(active, active[1:])):
            issue(members, 'group_scope_ambiguous')
            valid = False
        if any(any(c in i['issues'] for c in ('unparsed_administration_suffix', 'dose_unit_noise', 'source_structure_defect')) for i in members):
            issue(members, 'group_scope_ambiguous')
            valid = False
        if not all(eligible_member(i) for i in members):
            issue(members, 'group_scope_ambiguous')
        conflicts = {f for f in ('route', 'frequency') if len({compact(i[f]) for i in members if i.get(f)}) > 1}
        if conflicts:
            issue(members, 'conflicting_sources')
            valid = False
        if valid and not any('conflicting_sources' in i['issues'] for i in members):
            shared, shared_row = active[-1]
            # Brackets express shared usage independently of catalog coverage.
            # Keep classification unchanged and warn only on inherited fields.
            inherited_issue = {'issue': 'inherited_from_unresolved_member'} if any(
                i['classification'] == 'undetermined' for i in members) else {}
            for i, row in active[:-1]:
                for field in ('route', 'frequency'):
                    if not i.get(field) and shared.get(field):
                        i[field] = shared[field]
                        i[field + '_raw'] = shared.get(field + '_raw', shared[field])
                        i['field_quality'][field] = 'explicit_inheritance'
                        i['field_sources'][field] = [source_for(snapshot, row, field)] + [
                            {**s, 'inherited_from': shared['item_id'], 'rule': 'explicit_bracket_usage', 'group_id': shared['group_id'], **inherited_issue}
                            for s in shared['field_sources'][field]]
                        if inherited_issue:
                            issue([i], inherited_issue['issue'])
        active = []

    for row in rows:
        raw = row.get('name_raw', '')
        if not raw.strip() and not any(str(c or '').strip() for c in row.get('cells', [])):
            continue
        if active and last_row and (row['document_id'] != last_row['document_id'] or
                (row['page_no'] != last_row['page_no'] and not continues(row)) or
                (row['page_no'] == last_row['page_no'] and row['unit_id'] != last_row['unit_id'] and not row.get('continues_group'))):
            finish(False)
        parsed = parse_cell(raw, vocabulary)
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
        classification, canonical, reason = classify(parsed, catalog, row.get('fields'), vocabulary)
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
        if item['name_notes'] and compact(item['name']) not in catalog['entries']:
            # The base can match, but opaque brand/purpose notes are not verified
            # drug aliases. Keep this name-specific uncertainty visible.
            issue([item], 'name_annotation_unverified')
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
        # A physical row in this encounter's order sheet records an order;
        # it does not establish actual administration. Keep the structural basis.
        for field in ('assertion', 'encounter_scope'):
            item['field_sources'][field] = [{**source_for(snapshot, row),
                'rule': 'encounter_order_sheet_default', 'basis': '当前就诊医嘱单的物理行，表示记录医嘱，不表示已执行'}]
            item['field_quality'][field] = 'structural_default'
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
    return terms.attach_items(output, vocabulary, snapshot)


# Source types retain independent semantics and never inherit orders.
COMPLETE_PROJECTION_VERSION = 'medication_projection/6'
EXTENDED_ROUTE = ROUTE
EXTENDED_UNIT = r'(?:mg/kg[·/]min|ug/kg[·/]min|μg/kg[·/]min|mg/kg|ug/kg|μg/kg|ml/h|mL/h|毫克|毫升|mmol|mg|μg|ug|mcg|ml|mL|g|IU|u|U|%|片|粒|支|袋|滴)'
EXTENDED_DOSE = re.compile(r'(?<![\d.])(?P<dose>\d+(?:\.\d+)?)\s*(?P<unit>' + EXTENDED_UNIT + r')(?![a-zA-Z/])')
NOISY_DOSE = re.compile(r'\d+(?:\.\d+)?(?:\s+\d+)?\s*(?:m\s+g|m\s+l|[muμ]g/mg|[muμ]g/k\s+g)(?:[^，。;；\n]*)', re.I)
SEMANTIC_FIELDS = FIELDS + ('assertion', 'encounter_scope', 'anaesthesia_region', 'event_time_raw',
                          'administration_time', 'quantity_raw', 'specification_raw')


def order_rows_from_transcription(snapshot):
    """Enumerate every nonempty native data row, including unsupported templates."""
    rows, limitations = [], []
    for d in snapshot.get('documents', []):
        if '医嘱单' not in d.get('document_type', ''):
            continue
        for u in sorted((u for u in snapshot.get('units', []) if u['unit_id'] in d.get('unit_ids', [])),
                        key=lambda u: (u['page_no'], u.get('order_index', 0), u['unit_id'])):
            if u['unit_type'] != 'table':
                continue
            native = (u.get('table_ref') or {}).get('raw_structure', {}).get('rows')
            grid = [[{'text': text or '', 'col_span': 1, 'row_span': 1} for text in r] for r in native] if native else u.get('table_rows', [])
            header = next((i for i, r in enumerate(grid) if any('医嘱内容' in c.get('text', '') for c in r)), None)
            if header is None:
                limitations.append({'code': 'unrecognised_order_table', 'page_no': u['page_no'], 'unit_id': u['unit_id']})
            start = header + 1 if header is not None else 0
            for n, r in enumerate(grid[start:], start):
                cells, malformed = [], False
                for c in r:
                    cells.append(c.get('text') or '')
                    span = c.get('col_span', 1)
                    malformed |= span != 1 or c.get('row_span', 1) != 1
                    cells.extend([''] * (span - 1))
                if not any(c.strip() for c in cells):
                    continue
                known = header is not None and len(cells) in (6, 7, 9, 10) and not malformed
                fields, columns = {}, {}
                if known:
                    fields['start_time'] = ' '.join(cells[:2]).strip() or None
                    columns['start_time'] = [0, 1]
                    if '长期' in d['document_type']:
                        fields['stop_time'] = ' '.join(cells[5:7]).strip() or None
                        columns['stop_time'] = [5, 6]
                    else:
                        fields['recorded_execution_time'] = cells[4] or None
                        columns['recorded_execution_time'] = [4]
                rows.append(dict(document_id=d['document_id'], document_type=d['document_type'], page_no=u['page_no'],
                    unit_id=u['unit_id'], table_id=(u.get('content') or {}).get('table_id', u['unit_id']), row_no=n,
                    physical_row=n-start+1, order_index=u.get('order_index', 0), cells=cells,
                    name_raw=cells[2] if known else ' | '.join(cells), fields=fields, field_columns=columns,
                    source_role='order', order_type='long_term' if '长期' in d['document_type'] else 'temporary' if '临时' in d['document_type'] else 'unknown',
                    structure_defect=bool(u.get('structure_defect') or not known), scan_origin=bool(u.get('table_scan_origin') or u.get('scan_origin')),
                    source_hash=hashlib.sha256(json.dumps(r, ensure_ascii=False, sort_keys=True).encode()).hexdigest()))
    return rows, limitations


def _name_pattern(catalog):
    # Longest, non-overlapping lexical candidates. A mention is never an order.
    return re.compile('|'.join(re.escape(k) for k in sorted(catalog['entries'], key=lambda x: (-len(x), x)) if len(k) >= 2) or r'(?!)')


def _mentions(text, pattern):
    offsets = [n for n, c in enumerate(text) if not c.isspace()]
    cleaned = normalize_width(''.join(text[n] for n in offsets)).lower()
    end = 0
    for m in pattern.finditer(cleaned):
        if m.start() < end:
            continue
        a, b = m.span()
        # Retain explicit dosage-form and manufacturer text, not a canonical alias.
        suffix = re.match(r'(?:' + '|'.join(DOSAGE_FORM_SUFFIXES) + r')?(?:[（(][^（）()\n]{1,16}[）)])?', cleaned[b:])
        b += len(suffix.group()) if suffix else 0
        prefix = re.search(r'\d+(?:\.\d+)?%$', cleaned[:a])
        if prefix:
            a = prefix.start()
        end = b
        yield offsets[a], offsets[b - 1] + 1, m.group()


def _discharge_lists(raw, kind, before, catalog, fact_names, vocabulary=None):
    """Explicit route + 、 list in discharge instructions, bounded to a sentence.

    At least one member must already have catalogue/local-fact name evidence.
    Other bare names come from the explicit medication directive, not an alias
    or a guessed fact. Purpose clauses and administrative lists are not names.
    """
    result = {}
    route_pattern, _ = lexical_patterns(vocabulary)
    for route in re.finditer(route_pattern, raw, re.I):
        prefix = raw[:route.start()]
        if prefix and re.search(r'[\u4e00-\u9fff]$', prefix) and not re.search(r'(?:继续|建议|给予|予)$', prefix):
            continue
        left = max(raw.rfind(c, 0, route.start()) for c in '。；;') + 1
        ends = [raw.find(c, route.end()) for c in '。；;']
        right = min((n + 1 for n in ends if n >= 0), default=len(raw))
        if _semantics(raw[left:right], kind, before + '\n' + raw[:left]) != ('discharge_medication', 'recommended', 'current'):
            continue
        tail = raw[route.end():right]
        stop = re.search(r'促进|治疗|改善|用于|[，,。；;]', tail)
        end = route.end() + (stop.start() if stop else len(tail))
        body = raw[route.end():end]
        if '、' not in body:
            continue
        members, cursor = [], route.end()
        for part in body.split('、'):
            start = cursor + len(part) - len(part.lstrip())
            part_end = cursor + len(part.rstrip())
            dose = EXTENDED_DOSE.search(raw[start:part_end])
            name_end = start + dose.start() if dose else part_end
            name_end = len(raw[:name_end].rstrip())
            name = raw[start:name_end]
            if (not re.fullmatch(r'[\u4e00-\u9fffA-Za-z0-9%·（）()\-]{2,40}', name)
                    or re.search(r'复查|定期|检查|随诊|注意|护理|继续|康复', name)):
                members = []
                break
            members.append((start, name_end, compact(name), part_end))
            cursor += len(part) + 1
        if len(members) < 2 or not any(k in catalog['entries'] or k in fact_names for _, _, k, _ in members):
            continue
        for a, b, lexical, usage_end in members:
            result[(a, b)] = dict(lexical=lexical, left=left, right=right, usage_end=usage_end,
                                  route=route.group(), route_start=route.start(), route_end=route.end())
    return result


def _span_source(snapshot, d, u, text, a, b, row_no=None, columns=None):
    return {**{k: snapshot.get(k) for k in ('version_id', 'parse_run_id', 'generation_id')},
        'document_id': d.get('document_id'), 'document_type': d.get('document_type'), 'document_title': d.get('title', d.get('document_type')),
        'page_no': u['page_no'], 'unit_id': u['unit_id'], 'table_id': u['unit_id'] if u['unit_type'] == 'table' else None,
        'row_no': row_no, 'cell_columns': columns or [], 'char_start': a, 'char_end': b,
        'source_hash': hashlib.sha256(text.encode()).hexdigest(), 'excerpt': text[a:b],
        'coordinates': None, 'can_highlight': False, 'location_precision': 'page_row_cell' if row_no is not None else 'page_unit_char',
        'citation_eligible': False}


def _usage(text, vocabulary=None):
    """No whitespace/number repair; ambiguous values remain raw and null."""
    route_pattern, frequency_pattern = lexical_patterns(vocabulary)
    result = dict(dose=None, unit=None, route=None, frequency=None, dose_raw=None, unit_raw=None,
                  route_raw=None, frequency_raw=None, dose_kind='unknown', issues=[])
    noisy = NOISY_DOSE.search(text)
    doses = list(EXTENDED_DOSE.finditer(text))
    if noisy:
        result['dose_raw'] = noisy.group()
        result['issues'].append('dose_unit_noise')
    elif len(doses) == 1:
        m = doses[0]
        result.update(dose=m['dose'], unit=m['unit'], dose_raw=m.group(), unit_raw=m['unit'])
        result['dose_kind'] = ('concentration' if m['unit'] == '%' else 'per_kg_rate' if '/kg' in m['unit'] and 'min' in m['unit'] else
            'per_kg' if '/kg' in m['unit'] else 'infusion_rate' if '/h' in m['unit'] else 'single_dose')
        remainder = text[:m.start()] + text[m.end():]
        if vocabulary is not None:
            # Frequency numerals are timing, not a second dose.
            remainder = re.sub(frequency_pattern, '', remainder, flags=re.I)
        if re.search(r'\d|(?:mg|ug|μg|/kg|·min)', remainder, re.I):
            result.update(dose=None, unit=None, dose_raw=text, unit_raw=None, dose_kind='unknown')
            result['issues'].append('ambiguous_multiple_doses')
    elif len(doses) > 1:
        result.update(dose_raw=text, issues=['ambiguous_multiple_doses'])
    elif re.search(r'\d', text):
        result.update(dose_raw=text, issues=['unparsed_dose'])
    for f, regex in (('route', route_pattern), ('frequency', frequency_pattern)):
        matches = list(re.finditer(regex, text, re.I))
        # ASCII routes require a token boundary; Chinese routes don't.
        matches = [m for m in matches if not m.group().isascii() or
                   ((m.start() == 0 or not text[m.start()-1].isalpha()) and (m.end() == len(text) or not text[m.end()].isalpha()))]
        if len(matches) == 1:
            result[f] = result[f + '_raw'] = matches[0].group()
        elif len(matches) > 1:
            result['issues'].append('ambiguous_' + f)
            if vocabulary is not None:
                result[f + '_raw'] = text
    if vocabulary is not None and result.get('frequency'):
        rest = EXTENDED_DOSE.sub('', text)
        rest = re.sub(route_pattern, '', rest, flags=re.I)
        rest = re.sub(frequency_pattern, '', rest, flags=re.I)
        if rest.strip(' \t\r\n，。;；、,：:'):
            # Unparsed conditions in this usage span are retained for matching;
            # the naked timing token cannot alone authorize daily arithmetic.
            result['frequency_raw'] = text
    return result


def _semantics(text, kind, before, anesthesia=False):
    consent = '同意' in kind
    context = before + text
    scope_markers = list(re.finditer(r'既往|院前|入院前|外院|当地医院|入院后|住院期间|本次住院', context))
    prior = bool(scope_markers and scope_markers[-1].group() not in ('入院后', '住院期间', '本次住院'))
    negated = bool(re.search(r'未(?:予|用|使用|给予)|否认.{0,8}(?:用药|服药)|停用', text))
    headers = list(re.finditer(r'(?:诊疗计划|诊疗目标|诊疗经过|治疗经过|出院医嘱|出院带药|出院用药|现病史|既往史|辅助检查)[：:]', context))
    section = headers[-1].group() if headers else ''
    planned = bool(re.search(r'拟|计划|必要时|建议', text) or section.startswith(('诊疗计划', '诊疗目标')))
    discharge = '出院记录' in kind and section.startswith(('出院医嘱', '出院带药', '出院用药'))
    assertion = 'consented' if consent else 'negated' if negated else 'recommended' if discharge else 'planned' if planned else 'recorded' if anesthesia or re.search(r'给予|予|使用|治疗|口服|静点|注射|外用|继续', text) else 'unknown'
    return ('discharge_medication' if discharge else 'administration_record' if anesthesia else 'narrative_mention',
            assertion, 'prior' if prior else 'current' if assertion in ('recorded', 'recommended', 'planned', 'consented') else 'unknown')


def _new_item(snapshot, d, u, text, a, b, name, canonical, usage, role, assertion, scope, region=None, event=None, row=None, columns=None):
    source = _span_source(snapshot, d, u, text, a, b, row, columns)
    issues = usage.pop('issues')
    if u.get('scan_origin') or u.get('table_scan_origin'):
        issues.append('scan_origin_needs_review')
    if u.get('structure_defect'):
        issues.append('source_structure_defect')
    if scope in ('prior', 'unknown'):
        issues.append('prior_or_unknown_scope')
    if assertion == 'unknown':
        issues.append('assertion_unknown')
    item = {**{f: None for f in SEMANTIC_FIELDS}, **usage, 'item_id': identity([snapshot['version_id'], snapshot.get('generation_id'), u['unit_id'], row, a, b, role]),
        'name_raw': text[a:b], 'name': name, 'canonical_name': canonical, 'drug_code': None, 'classification': 'drug',
        'classification_reason': 'catalog_mention_in_source_partition', 'source_role': role, 'assertion': assertion,
        'encounter_scope': scope, 'order_type': 'discharge' if role == 'discharge_medication' else None,
        'administration_time': None, 'event_time_raw': event, 'anaesthesia_region': region,
        'group_id': None, 'group_member_index': None, 'group_raw': '', 'fact_refs': [], 'fact_quality': [],
        'derived_from': 'transcription', 'sources': [source], 'field_sources': {}, 'field_quality': {}, 'issues': issues,
        'original_fact_fields': [], 'quality': 'needs_review' if issues else 'parsed'}
    item['name_for_matching'], item['name_notes'] = strip_name_notes(name)
    for f in SEMANTIC_FIELDS:
        if item.get(f) is not None:
            item['field_sources'][f] = [source]
            item['field_quality'][f] = 'explicit_value'
    for f in ('dose', 'unit', 'route', 'frequency'):
        if item.get(f) is None:
            item['field_quality'][f] = 'missing'
            item['issues'].append('missing_field:' + f)
    return item


def _retain_unclassified_spans(snapshot, output, owners, order_unit_ids):
    """Every nonempty text range has a decision, including unrecognised input.

    Retaining an unresolved span is NOT drug extraction and cannot earn recall.
    Validate against the original full_text hash so event-cell local offsets
    cannot accidentally claim that unrelated full_text was handled.
    """
    output['span_decisions'] = []
    before = {}
    all_items = [i for bucket in ('items', 'excluded_items', 'unresolved_items') for i in output[bucket]]
    for u in sorted(snapshot.get('units', []), key=lambda x: (x['page_no'], x.get('order_index', 0), x['unit_id'])):
        text = u.get('full_text') or ''
        docs = owners.get(u['unit_id'], [])
        d = docs[0] if len(docs) == 1 else {'document_id': None, 'document_type': '未识别文书'}
        kind = d.get('document_type', '')
        preceding = before.get(d.get('document_id'), '')
        if len(docs) == 1:
            before[d['document_id']] = preceding + '\n' + text
        if u['unit_id'] in order_unit_ids:
            continue  # physical nonempty rows are audited by row_decisions
        source_hash = hashlib.sha256(text.encode()).hexdigest()
        covered = [False] * len(text)
        for i in all_items:
            for s in i['sources']:
                a, b = s.get('char_start'), s.get('char_end')
                if (s.get('unit_id') == u['unit_id'] and s.get('source_hash') == source_hash and
                        isinstance(a, int) and isinstance(b, int) and 0 <= a < b <= len(text)):
                    covered[a:b] = [True] * (b-a)
                    output['span_decisions'].append(dict(unit_id=u['unit_id'], page_no=u['page_no'],
                        char_start=a, char_end=b, status='represented', reason=i['classification_reason'], item_ids=[i['item_id']]))
        for segment in re.finditer(r'[^\n。；;]+[。；;]?|[。；;]' , text):
            start, end = segment.span()
            a = start
            while a < end:
                if covered[a] or text[a].isspace():
                    a += 1
                    continue
                b = a + 1
                while b < end and not covered[b]:
                    b += 1
                role, _, _ = _semantics(text[a:b], kind, preceding + text[:a], kind in ('麻醉记录', '麻醉小结'))
                role = 'order' if '医嘱单' in kind else 'billing' if kind == '费用清单' else role
                s = _span_source(snapshot, d, u, text, a, b)
                iid = identity([snapshot.get('generation_id'), u['unit_id'], a, b, 'unclassified_span'])
                i = dict(item_id=iid, name=None, name_raw=None, classification='undetermined',
                    classification_reason='unclassified_source_span', source_role=role,
                    assertion='unknown', encounter_scope='unknown', sources=[s], field_sources={}, field_quality={},
                    fact_refs=[], fact_quality=[], original_fact_fields=[], derived_from='transcription',
                    issues=['unclassified_source_span'], quality='needs_review', group_id=None)
                output['unresolved_items'].append(i)
                output['span_decisions'].append(dict(unit_id=u['unit_id'], page_no=u['page_no'],
                    char_start=a, char_end=b, status='unresolved', reason='unclassified_source_span', item_ids=[iid]))
                a = b


def project_complete_medications(snapshot, catalog):
    if snapshot.get('source_kind')=='mda_medcase':
        from app.services.patient_record_his_mapping import project_medications as project_his
        return project_his(snapshot,catalog)
    """All-source view of one immutable generation. No DB, model, sum or merge."""
    snapshot = copy.deepcopy(snapshot)
    vocabulary = terms.restore(snapshot.get('terminology_context'))
    route_pattern, _ = lexical_patterns(vocabulary)
    units = snapshot.get('units', [])
    if len({u['unit_id'] for u in units}) != len(units):
        raise ValueError('duplicate_transcription_unit_identity')
    for u in units:
        if u.get('parse_run_id') and u['parse_run_id'] != snapshot.get('parse_run_id'):
            raise ValueError('transcription_parse_run_mismatch')
        if u['page_no'] < 1 or (snapshot.get('page_count') and u['page_no'] > snapshot['page_count']):
            raise ValueError('transcription_page_scope_mismatch')
    if 'rows' not in snapshot:
        snapshot['rows'], extra = order_rows_from_transcription(snapshot)
        snapshot.setdefault('limitations', []).extend(extra)
    # The order state machine owns only order facts; all remaining fact sources
    # are independently retained below rather than being promoted to execution.
    order_unit_ids = {r['unit_id'] for r in snapshot['rows']}
    for f in snapshot.get('facts', []):
        if f.get('generation_id') != snapshot.get('generation_id'):
            raise ValueError('fact_generation_mismatch')
        for s in f.get('sources', []):
            for k in ('version_id', 'parse_run_id', 'generation_id'):
                if s.get(k) and s[k] != snapshot.get(k):
                    raise ValueError('source_snapshot_identity_mismatch')
    order_snapshot = copy.deepcopy(snapshot)
    order_snapshot['facts'] = [dict(f, sources=[s for s in f['sources'] if s.get('unit_id') in order_unit_ids])
                               for f in snapshot.get('facts', []) if any(s.get('unit_id') in order_unit_ids for s in f['sources'])]
    order_snapshot.pop('exported_at', None)
    output = project_medications(order_snapshot, catalog)
    output['projection_version'] = COMPLETE_PROJECTION_VERSION
    output['limitations'] = [x for x in output['limitations'] if x['code'] != 'offline_order_sheets_only_other_sources_not_validated']
    pattern = _name_pattern(catalog)
    owners = {}
    for d in snapshot.get('documents', []):
        for uid in d.get('unit_ids', []):
            owners.setdefault(uid, []).append(d)
    output['unit_decisions'] = []
    document_before = {}
    document_headers = {}
    for u in sorted(snapshot.get('units', []), key=lambda x: (x['page_no'], x.get('order_index', 0), x['unit_id'])):
        docs = owners.get(u['unit_id'], [])
        d = docs[0] if len(docs) == 1 else {'document_id': None, 'document_type': '未识别文书'}
        kind = d.get('document_type', '')
        text = u.get('full_text') or ''
        before = document_before.get(d.get('document_id'), '')
        header_sources = document_headers.setdefault(d.get('document_id'), [])
        for h in re.finditer(r'(?:诊疗计划|诊疗目标|诊疗经过|治疗经过|出院医嘱|出院带药|出院用药|现病史|既往史|辅助检查)[：:]', text):
            header_sources.append(_span_source(snapshot, d, u, text, h.start(), h.end()))
        if len(docs) == 1:
            document_before[d['document_id']] = before + '\n' + text
        decision = dict(unit_id=u['unit_id'], document_id=d.get('document_id'), page_no=u['page_no'],
                        read=bool(text.strip()), method='catalogue_source_screen', item_ids=[], status='read')
        output['unit_decisions'].append(decision)
        if u['unit_id'] in order_unit_ids:
            decision['method'] = 'physical_order_rows'
            decision['item_ids'] = [i['item_id'] for bucket in ('items', 'excluded_items', 'unresolved_items') for i in output[bucket]
                                    if any(s.get('unit_id') == u['unit_id'] for s in i['sources'])]
            continue
        if not text.strip():
            decision['status'] = 'unread'
            continue
        if len(docs) != 1:
            decision['status'] = 'unrecognised_document'
        if kind == '费用清单':
            grid = (u.get('table_ref') or {}).get('raw_structure', {}).get('rows') or []
            header = next((n for n, r in enumerate(grid) if any('名称' in str(c) for c in r) and any('数量' in str(c) for c in r)), None)
            if header is None:
                decision['status'] = 'unsupported_billing_table'
                output['limitations'].append({'code': 'unrecognised_billing_table', 'page_no': u['page_no'], 'unit_id': u['unit_id']})
                continue
            name_col = next(n for n, c in enumerate(grid[header]) if '名称' in str(c))
            cols = {f: next((n for n, c in enumerate(grid[header]) if label in str(c)), None)
                    for f, label in (('quantity_raw', '数量'), ('specification_raw', '规格'), ('amount_raw', '金额'))}
            decision['method'] = 'billing_rows'
            for n, cells in enumerate(grid[header+1:], header+1):
                if not any(str(c or '').strip() for c in cells):
                    continue
                raw = str(cells[name_col] or '') if len(cells) > name_col else ''
                parsed = parse_cell(raw, vocabulary)
                category, canonical, reason = classify(parsed, catalog, vocabulary=vocabulary)
                # Name may include a printed pack annotation. Keep it unresolved
                # if the complete name has no catalogue/accepted form proof.
                usage = _usage('', vocabulary)
                i = _new_item(snapshot, d, u, raw, 0, len(raw), raw, canonical, usage, 'billing', 'billed', 'current', row=n, columns=[name_col])
                i['classification'], i['classification_reason'] = category, reason
                for f, col in cols.items():
                    i[f] = str(cells[col]) if col is not None and col < len(cells) and cells[col] is not None else None
                    if i[f] is not None:
                        i['field_sources'][f] = [_span_source(snapshot, d, u, str(cells[col]), 0, len(str(cells[col])), n, [col])]
                i['issues'] = [] if category == 'drug' else ['non_drug_or_unknown']
                i['quality'] = 'parsed' if category == 'drug' else 'needs_review'
                output[{'drug': 'items', 'non_drug': 'excluded_items', 'undetermined': 'unresolved_items'}[category]].append(i)
                decision['item_ids'].append(i['item_id'])
            continue
        # Anaesthesia text comes from the frozen native table, never its OCR
        # alternate. Event cells are separately bounded to avoid time borrowing.
        anesthesia = kind in ('麻醉记录', '麻醉小结')
        segments = []
        if anesthesia and u['unit_type'] == 'table' and ('麻前用药' in text or '麻醉中用药' in compact(text)):
            grid = (u.get('table_ref') or {}).get('raw_structure', {}).get('rows') or []
            # Read medication panel from native full_text (grid fragments can
            # split decimal/unit characters). Events use bounded original cells.
            end = re.search(r'时\s*间\s*\d{1,2}:\d{2}', text)
            panel = text[:end.start()] if end else text
            segments.append((panel, 0, None, None, 'panel'))
            for n, cells in enumerate(grid):
                for col, cell in enumerate(cells):
                    raw = str(cell or '')
                    if re.match(r'^\s*\d+\s+\d{1,2}:\d{2}', raw):
                        segments.append((raw, None, n, [col], 'event'))
        else:
            segments = [(text, 0, None, None, 'text')]
        for raw, offset, row, columns, zone in segments:
            mentions = list(_mentions(raw, pattern))
            local_fact_names = {compact(f['payload']['fields'].get('name')) for f in snapshot.get('facts', [])
                                if any(s.get('unit_id') == u['unit_id'] for s in f.get('sources', []))}
            lists = _discharge_lists(raw, kind, before, catalog, local_fact_names, vocabulary) if not anesthesia else {}
            if lists:
                # Replace catalogue spans inside the list, preserving every
                # separate occurrence and leaving other sentences untouched.
                mentions = [m for m in mentions if not any(a <= m[0] < b for a, b in lists)]
                mentions.extend((a, b, x['lexical']) for (a, b), x in lists.items())
                mentions.sort()
            for n, (a, b, lexical) in enumerate(mentions):
                # Narrative context stops at sentence boundaries. Panel lines
                # and event cells stop at their own explicit boundaries.
                left = max(raw.rfind('。', 0, a), raw.rfind('；', 0, a), raw.rfind(';', 0, a)) + 1
                if zone == 'panel':
                    left = raw.rfind('\n', 0, a) + 1
                right_candidates = [x for x in (raw.find('。', b), raw.find('；', b), raw.find(';', b),
                    raw.find('\n', b) if zone == 'panel' else -1, mentions[n+1][0] if n+1 < len(mentions) else -1) if x >= 0]
                right = min(right_candidates) if right_candidates else len(raw)
                listed = lists.get((a, b))
                if listed:
                    left, right = listed['left'], listed['right']
                context = raw[left:right]
                panel_or_event = anesthesia and zone in ('panel', 'event')
                role, assertion, scope = _semantics(context, kind, before + '\n' + raw[:a], panel_or_event)
                if anesthesia:
                    role = 'administration_record'
                if '同意' in kind:
                    assertion = 'consented'
                # Unrecognised document/other administrative pages are screened,
                # but a word-list hit alone cannot become clinical medication.
                clinical = anesthesia or any(k in kind for k in ('病程', '查房', '手术记录', '入院记录', '出院记录', '讨论', '同意'))
                if not clinical:
                    assertion, scope = 'unknown', 'unknown'
                region, event = None, None
                if anesthesia:
                    region = 'event' if zone == 'event' else 'fluid' if '生理盐水' in raw[a:b] else 'pre_anaesthetic' if '麻前用药' in context or a < raw.find('麻前用药') else 'intra_anaesthetic'
                    if zone == 'event' or (zone == 'text' and re.search(r'\d{1,2}:\d{2}', context)):
                        time = re.search(r'\d{1,2}:\d{2}', context)
                        event = time.group() if time else None
                        region = 'event'
                # Route can precede name; dose may only follow this name. No
                # borrowing the dose of a preceding drug in a narrative sentence.
                usage_text = raw[b:listed['usage_end'] if listed else right]
                usage = _usage(usage_text, vocabulary)
                prior_route = list(re.finditer(route_pattern, raw[left:a], re.I))
                if listed and not usage['route']:
                    usage['route'] = usage['route_raw'] = listed['route']
                elif not usage['route'] and prior_route:
                    usage['route'] = usage['route_raw'] = prior_route[-1].group()
                if anesthesia and assertion == 'unknown' and (usage['dose'] or usage['route'] or event or 'dose_unit_noise' in usage['issues']) and not re.search(r'测定|检查结果|化验', context):
                    assertion, scope = 'recorded', 'current'
                if anesthesia and not panel_or_event and not usage['dose'] and not usage['route'] and not event and 'dose_unit_noise' not in usage['issues'] and not re.search(r'给予|予|使用|注射|口服|静点', context):
                    assertion, scope = 'unknown', 'unknown'
                i = _new_item(snapshot, d, u, raw, left, right, raw[a:b], catalog['entries'].get(lexical), usage,
                              role, assertion, scope, region, event, row, columns)
                if listed:
                    i['classification_reason'] = 'explicit_discharge_medication_list'
                    i['derived_from'] = 'transcript'
                    i['sources'][0].update(mention_char_start=a, mention_char_end=b)
                    i['field_sources']['name'] = [_span_source(snapshot, d, u, raw, a, b, row, columns)]
                    if i['route'] == listed['route']:
                        i['field_sources']['route'] = [{**_span_source(snapshot, d, u, raw, listed['route_start'], listed['route_end'], row, columns),
                                                       'rule': 'same_sentence_discharge_list_route'}]
                        i['field_quality']['route'] = 'explicit_inheritance'
                if header_sources:
                    for f in ('source_role', 'assertion', 'encounter_scope'):
                        i['field_sources'][f].append(header_sources[-1])
                        if header_sources[-1] not in i['sources']:
                            i['sources'].append(header_sources[-1])
                if not clinical or assertion == 'unknown':
                    i['classification'] = 'undetermined'
                    output['unresolved_items'].append(i)
                else:
                    output['items'].append(i)
                # Distinct lexical occurrences within one sentence retain IDs.
                i['item_id'] = identity([snapshot['version_id'], snapshot.get('generation_id'), u['unit_id'], zone, row, columns, a, b])
                i['mention_char_start'], i['mention_char_end'] = a, b
                decision['item_ids'].append(i['item_id'])
    # Retain fact sources, original quality and numeric transcription conflicts.
    # Association is provenance/navigation only; no fact value fills a missing field.
    all_items = [i for bucket in ('items', 'excluded_items', 'unresolved_items') for i in output[bucket]]
    returned_sources = {s.get('source_id') for i in all_items for s in i['sources'] if s.get('source_id')}
    for f in snapshot.get('facts', []):
        for s in f.get('sources', []):
            if s.get('source_id') and s['source_id'] in returned_sources:
                continue
            fields = f['payload']['fields']
            candidates = [i for i in all_items if i.get('source_role') != 'order' and i.get('name') and
                          any(r.get('unit_id') == s.get('unit_id') and (s.get('row_no') is None or r.get('row_no') in (None, s['row_no'])) for r in i['sources']) and
                          (compact(fields.get('name')) == compact(i['name']) or compact(fields.get('name')) == compact(i.get('canonical_name')))]
            if len(candidates) == 1:
                i = candidates[0]
                i['sources'].append(copy.deepcopy(s)); i['original_fact_fields'].append(fields)
                i['fact_refs'].append({k: f[k] for k in ('generation_id', 'occurrence_id', 'fact_id')})
                i['fact_quality'].append(f['quality']); i['derived_from'] = 'transcription_and_facts'
                noisy = NOISY_DOSE.search(str(fields.get('dose', '')) + str(fields.get('unit', '')))
                if noisy:
                    i.update(dose=None, unit=None, dose_raw=noisy.group(), dose_kind='unknown')
                    i['field_sources'].pop('dose', None); i['field_sources'].pop('unit', None)
                    i['field_quality'].update(dose='conflict', unit='conflict')
                    i['issues'].extend(['dose_unit_noise', 'conflicting_sources'])
                for field in ('dose', 'unit', 'route'):
                    if fields.get(field) and i.get(field) and compact(fields[field]) != compact(i[field]):
                        i['issues'].append('conflicting_sources')
            else:
                i = {'item_id': identity([snapshot.get('generation_id'), f['occurrence_id'], s.get('source_id'), s]),
                    'name': None, 'name_raw': fields.get('name'), 'dose': None, 'unit': None,
                    'classification': 'undetermined', 'classification_reason': 'fact_source_not_uniquely_resolved',
                    'source_role': 'order' if s.get('unit_id') in order_unit_ids else 'billing' if s.get('document_type') == '费用清单' else 'narrative_mention',
                    'assertion': 'unknown', 'encounter_scope': 'unknown', 'derived_from': 'facts', 'original_fact_fields': [fields],
                    'fact_refs': [{k: f[k] for k in ('generation_id', 'occurrence_id', 'fact_id')}], 'fact_quality': [f['quality']],
                    'sources': [copy.deepcopy(s)], 'field_sources': {}, 'field_quality': {}, 'issues': ['fact_source_not_uniquely_resolved'], 'quality': 'needs_review'}
                output['unresolved_items'].append(i)
                all_items.append(i)
            if s.get('source_id'):
                returned_sources.add(s['source_id'])
    _retain_unclassified_spans(snapshot, output, owners, order_unit_ids)
    output['partitions'], output['issues'] = {}, []
    for bucket in ('items', 'excluded_items', 'unresolved_items'):
        for i in output[bucket]:
            i['issues'] = list(dict.fromkeys(i['issues']))
            i['quality'] = 'needs_review' if i['issues'] or 'needs_review' in i.get('fact_quality', []) else 'parsed'
            partition = 'prior' if i.get('encounter_scope') == 'prior' else i.get('assertion') if i.get('assertion') in ('planned', 'negated', 'consented') else i.get('source_role', 'unknown')
            output['partitions'].setdefault(partition, []).append(i['item_id'])
            output['issues'].extend({'item_id': i['item_id'], 'code': c} for c in i['issues'])
    return terms.attach_items(output, vocabulary, snapshot)
