"""L7 presentation repair and item-local evidence review; never calls a model.

The existing receipt gate remains the authority for scope, frozen identity,
content hashes and model delivery. Matching ignores whitespace/Unicode spelling
only; numbers, negation and units are not guessed or converted.
"""
from copy import deepcopy
import json
import re
from fastapi import HTTPException
from app.services import patient_record_result_contract as gate
from app.services.material_blocks import medication_lookup, report_json


def _list(value):
    if isinstance(value, list):
        return value
    return [value] if isinstance(value, (dict, str)) and value else []


def _text(value):
    return value.strip() if isinstance(value, str) else ''


def _parse(content, repairs):
    def pairs(values):
        obj = {}
        for key, value in values:
            if key in obj:
                if obj[key] != value:
                    obj[key] = None  # Ambiguity affects this field, never choose a value.
                repairs.append(dict(path='report', rule='duplicate_json_key', action='normalize_conflicting_field'))
            else:
                obj[key] = value
        return obj
    decoder = json.JSONDecoder(object_pairs_hook=pairs)
    try:
        return decoder.decode(content)
    except json.JSONDecodeError:
        pass
    # Extra prose/fences are presentation. Do not complete a truncated object.
    position = content.find('{')
    if position >= 0:
        try:
            value, end = decoder.raw_decode(content, position)
            if content[end:].strip().startswith(('{', '[')):
                return None  # Two different reports need an actual model answer.
            repairs.append(dict(path='report', rule='extra_prose_removed', action='unwrap'))
            return value
        except json.JSONDecodeError:
            pass
    audit = {}
    value = report_json.repair(content, audit=audit)
    if audit:
        repairs.append(dict(path='report', rule='json_syntax_repaired', action='normalize', **audit))
    return value


def _contains(text, value):
    text, _ = gate._compact(text)
    value, _ = gate._compact(value)
    return bool(value) and gate._literal_field(value, text)


def _quote(text, value):
    if not _contains(text, value):
        return False
    normal, _ = gate._compact(text)
    wanted, _ = gate._compact(value)
    # A copied quote must not omit the immediately preceding denial.
    for match in re.finditer(re.escape(wanted), normal):
        prefix = normal[:match.start()]
        if not re.search(r'(?:未|无|不|否认|未使用|未见|排除)$', prefix):
            return True
    return False


def _supported(fact, ref):
    """Do not rebind a valid ID to a contradictory supplied assertion/value."""
    values = list(fact.get('raw_fields', {}).values())
    return all(_contains(ref['excerpt'], v) for v in values) and (
        not fact.get('assertion') or _quote(ref['excerpt'], fact['assertion']))


def _visible_records(conn, run_id, delivery):
    for source_ref, ranges in delivery.ranges.items():
        # Supplemental role validation is separate; never turn it into main record.
        if source_ref in delivery.supplement_receipts:
            continue
        for start, end in dict.fromkeys(ranges):
            claim = dict(source_ref=source_ref, subrange=dict(start=start, end=end))
            ref, reason = gate._record_ref(conn, run_id, claim)
            if ref and not reason and delivery.allows(source_ref, ref['start'], ref['end']):
                yield claim, ref


def _relocate(conn, run_id, fact, claim, delivery, candidates):
    """A delivered fact binding or a located quote is required, never nearest ID."""
    source_ref = claim.get('source_ref') if isinstance(claim, dict) else None
    hint = _text(claim.get('excerpt') or claim.get('content')) if isinstance(claim, dict) else _text(claim)
    hint = hint or _text(fact.get('assertion'))
    bound = delivery.facts.get(fact['fact_id'])
    bindings = bound.get('record_refs', []) if bound else []
    for candidate, ref in candidates:
        same_id = any(b.get('source_ref') == candidate['source_ref'] and (
            not b.get('subrange') or b['subrange']['start'] <= ref['start'] < ref['end'] <= b['subrange']['end']) for b in bindings)
        # Correct receipt plus a broken offset can use its full delivered window.
        located = (hint and _quote(ref['excerpt'], hint)) or (source_ref == candidate['source_ref'] and not hint)
        if (same_id or located) and _supported(fact, ref) and (not hint or _quote(ref['excerpt'], hint)):
            return candidate
    return None


def _placeholder(text, fact_ids, basis_ids):
    text = re.sub(r'\{\s*(fact|basis)\s*:\s*([^{}]+?)\s*\}',
                  lambda m: '{' + m[1] + ':' + m[2].strip() + '}', text)
    # Braces are ordinary punctuation unless they identify a host citation.
    def render(match):
        kind, ident = match[1], match[2]
        if ident in (fact_ids if kind == 'fact' else basis_ids):
            return match[0]
        # Keep the substantive text visible to the fact/prose check.
        return ident
    return gate.TOKEN.sub(render, text)


def _repair_ledger(rows, repairs, deliveries=()):
    known = {e["entry_id"]: e for p in deliveries if p.get("ok") is True for e in p.get("items", [])}
    repaired = []
    for n, raw in enumerate(rows):
        path = f'ledger[{n}]'
        if not isinstance(raw, dict) or not _text(raw.get('entry_id')):
            repairs.append(dict(path=path, rule='entry_id_required', action='omit_row'))
            continue
        row = {k: deepcopy(raw[k]) for k in ('entry_id', 'verdict', 'reason', 'category_code', 'dimensions', 'drug_classification') if k in raw}
        for key in ('verdict', 'reason', 'category_code'):
            if key in row:
                row[key] = _text(row[key])
        from app.services.material_blocks.scope import decision
        exempt = decision(row, known.get(row['entry_id'], {}))
        if exempt:
            # Host metadata is added again by the authoritative ledger gate.
            # Preserve the original model reason for the authoritative gate's
            # classification audit, rather than applying its explanation twice.
            fields = ('verdict', 'category_code') if 'drug_classification' in row else ('verdict', 'reason', 'category_code')
            row.update({k: exempt[k] for k in fields if k in exempt})
            if exempt['verdict'] in ('not_applicable', 'class_confirmation_required'):
                row.pop('dimensions', None)
            if exempt['verdict'] != 'not_applicable':
                row.pop('category_code', None)
            repairs.append(dict(path=path, rule='scope_decision', action=exempt['verdict']))
        if not row.get('verdict') and not row.get('dimensions'):
            host_category = known.get(row['entry_id'], {}).get('category_code')
            category = host_category or row.get('category_code')
            reason = row.get('reason', '')
            explicit_carrier = bool(re.search(r'(?:为|作为|用于|属|系|是).{0,8}(?:溶媒|载体)|^(?:溶媒|载体)(?:用药|药物|，|；|$)', reason)) and not re.search(r'非溶媒|不是.{0,4}(?:溶媒|载体)|不属于.{0,4}(?:溶媒|载体)', reason)
            if category in gate.NOT_APPLICABLE_CATEGORIES or explicit_carrier:
                row.update(verdict='not_applicable', category_code=category if category in gate.NOT_APPLICABLE_CATEGORIES else 'solvent_or_carrier',
                           reason=reason or '宿主已分类：' + str(category))
                row.pop('dimensions', None)
                repairs.append(dict(path=path + '.verdict', rule='required_field_missing', action='not_applicable_from_category'))
            else:
                row['verdict'] = 'not_checked'
        row.setdefault('verdict', 'not_checked')
        row.setdefault('reason', '模型未说明该项检查原因')
        if not row['reason']:
            row['reason'] = '模型未说明该项检查原因'
        if 'dimensions' in row:
            dims = row['dimensions'] if isinstance(row['dimensions'], dict) else {}
            clean = {}
            for key in gate.MEDICATION_CHECKS:
                if key not in dims:
                    continue
                value = dims[key]
                state = _text(value.get('verdict')) if isinstance(value, dict) else _text(value)
                reason = _text(value.get('reason')) if isinstance(value, dict) else ''
                missing = _text(value.get('basis_not_found')) if isinstance(value, dict) else ''
                if state not in ('checked', 'not_checked', 'not_applicable') and not re.fullmatch(r'issue:I[1-9][0-9]*', state):
                    repairs.append(dict(path=path + '.dimensions.' + key + '.verdict', rule='dimension_verdict_invalid', action='not_checked'))
                    state, reason = 'not_checked', '该维度结论写法不明，需补查'
                if missing:
                    if state.startswith('issue:'):
                        reason = (reason + '；' if reason else '') + '依据未核实：' + missing
                        missing = ''  # Issue warning retains the claim; never certify it.
                    else:
                        state = 'not_checked'
                        reason = reason or '该维度缺依据'
                clean[key] = dict(verdict=state, reason=reason or '模型未说明该维度检查原因')
                if missing:
                    clean[key]['basis_not_found'] = missing
            row['dimensions'] = clean
            row.pop('category_code', None)
            row['verdict'] = 'not_checked'  # Host summarises dimensions, never trusts summary.
        repaired.append(row)
    # Conflicting duplicate rows have no reliable choice; preserve the other drugs.
    grouped = {}
    for row in repaired:
        key = row['entry_id']
        if key in grouped and grouped[key] != row:
            grouped[key] = dict(entry_id=key, verdict='not_checked', reason='同一药品台账结论冲突，需补查')
            repairs.append(dict(path='ledger', rule='duplicate_entry_id', action='not_checked'))
        else:
            grouped.setdefault(key, row)
    return list(grouped.values())


def _number_issues(draft, numbering):
    for row in draft['ledger']:
        for value in [row, *row.get('dimensions', {}).values()]:
            state = value.get('verdict', '')
            if state.startswith('issue:'):
                ident = state[6:]
                if ident in numbering:
                    value['verdict'] = 'issue:' + numbering[ident]
                else:
                    value.update(verdict='not_checked', reason='对应问题未核实，需补查')
    for n, issue in enumerate(draft['issues']):
        issue.pop('issue_id', None)


def validate(conn, run_id, raw, registry, deliveries, delivery):
    """Repair display errors, retain safe items, and publish explicit omissions."""
    if delivery is None:
        return gate.validate_report(conn, run_id, raw, registry, medication_deliveries=deliveries)
    try:
        context, _, _ = gate.contexts.start_run_context(conn, run_id, lock=True)
    except (ValueError, TypeError, HTTPException):
        return gate.validate_report(conn, run_id, raw, registry, medication_deliveries=deliveries, model_delivery=delivery)
    repairs, dropped = [], []
    if isinstance(raw, str):
        raw = _parse(raw, repairs)
    raw = report_json.unwrap_single(raw)
    while isinstance(raw, dict) and len(raw) == 1 and isinstance(next(iter(raw.values())), dict):
        raw = next(iter(raw.values()))
        repairs.append(dict(path='report', rule='wrapped_output_unwrapped', action='unwrap'))
    if not isinstance(raw, dict) or not any(key in raw for key in ('facts', 'issues', 'ledger')):
        # No report content exists to repair. Runtime can ask for the actual report.
        return gate.validate_report(conn, run_id, raw, registry, medication_deliveries=deliveries, model_delivery=delivery)
    if raw.get('encounter_ref') and raw['encounter_ref'] != {k: context[k] for k in ('encounter_id', 'version_id')}:
        return gate.validate_report(conn, run_id, raw, registry, medication_deliveries=deliveries, model_delivery=delivery)
    draft = dict(encounter_ref={k: context[k] for k in ('encounter_id', 'version_id')},
                 **{key: _list(deepcopy(raw.get(key))) for key in ('facts', 'issues', 'notes', 'ledger', 'gaps')})
    for key in ('facts', 'issues', 'notes', 'ledger', 'gaps'):
        if key == 'notes' and key not in raw:
            continue  # Historical outputs remain valid without this additive field.
        if not isinstance(raw.get(key), list):
            repairs.append(dict(path=key, rule='array_normalized', action='normalize'))
    for n, _ in enumerate(set(raw) - set(draft)):
        repairs.append(dict(path=f'report.<extra_field[{n}]>', rule='additional_field_forbidden', action='omit_field'))
    aliases = {}
    occupied = {f.get('fact_id') for f in draft['facts'] if isinstance(f, dict) and isinstance(f.get('fact_id'), str)}
    for n, fact in enumerate(draft['facts']):
        if isinstance(fact, dict) and _text(fact.get('fact_id')) and not re.fullmatch(r'[\w-]+', fact['fact_id']):
            old = fact['fact_id']
            canonical = aliases.get(old, f'l7_fact_{n}')
            while canonical in occupied:
                canonical += '_'
            aliases.setdefault(old, canonical)
            occupied.add(canonical)
            fact['fact_id'] = aliases[old]
            repairs.append(dict(path=f'facts[{n}].fact_id', rule='fact_id_normalized', action='host_numbering'))
    for issue in draft['issues']:
        if isinstance(issue, dict):
            issue['fact_ids'] = [aliases.get(fid, fid) for fid in _list(issue.get('fact_ids')) if isinstance(fid, str)]
            for field in gate.ISSUE_FIELDS:
                if isinstance(issue.get(field), str):
                    issue[field] = re.sub(r'\{\s*fact\s*:\s*([^{}]+?)\s*\}',
                        lambda m: '{fact:' + aliases.get(m[1].strip(), m[1].strip()) + '}', issue[field])
    for note in draft['notes']:
        if isinstance(note, dict) and isinstance(note.get('fact_ids'), list):
            note['fact_ids'] = [aliases.get(fid, fid) if isinstance(fid, str) else fid for fid in note['fact_ids']]
    draft = medication_lookup.bind_delivered_facts(draft, delivery)
    candidates = None
    facts, seen = [], set()
    for n, item in enumerate(draft['facts']):
        path = f'facts[{n}]'
        if not isinstance(item, dict) or not _text(item.get('fact_id')):
            dropped.append(dict(path=path, reason='fact_shape_invalid'))
            continue
        fact = {k: deepcopy(item[k]) for k in ('fact_id', 'dimension', 'record_refs', 'raw_fields', 'assertion') if k in item}
        fid = fact['fact_id']
        if fid in seen:
            # Ambiguous duplicate facts cannot redirect an issue to a different source.
            prior = next(f for f in facts if f['fact_id'] == fid)
            if prior != fact:
                prior['record_refs'] = []
                dropped.append(dict(path=path, reason='duplicate_fact_id_conflict'))
            continue
        seen.add(fid)
        if not re.fullmatch(r'[\w-]+', fid):
            dropped.append(dict(path=path, reason='fact_shape_invalid'))
            continue
        fact['dimension'] = fact.get('dimension') if fact.get('dimension') in gate.DIMENSIONS else 'other'
        if 'raw_fields' in fact:
            fact['raw_fields'] = {k: v for k, v in (fact['raw_fields'].items() if isinstance(fact['raw_fields'], dict) else [])
                if isinstance(k, str) and re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_]*', k) and _text(v)}
        if not _text(fact.get('assertion')):
            fact.pop('assertion', None)
        refs = _list(fact.get('record_refs'))
        bound = delivery.facts.get(fid)
        if not refs and bound:
            refs = deepcopy(bound['record_refs'])
            repairs.append(dict(path=path + '.record_refs', rule='record_evidence_missing', action='delivered_fact_binding'))
        clean_refs, located_refs = [], []
        for claim in refs:
            if isinstance(claim, str):
                claim = dict(source_ref=claim)
            ref, reason = gate._record_ref(conn, run_id, claim)
            if ref and not reason and delivery.allows(ref['source_ref'], ref['start'], ref['end']):
                clean_refs.append(claim)
                located_refs.append(ref)
            elif not (isinstance(claim, dict) and str(claim.get('source_ref', '')).startswith('sup_')):
                if candidates is None:
                    candidates = list(_visible_records(conn, run_id, delivery))
                located = _relocate(conn, run_id, fact, claim, delivery, candidates)
                if located:
                    clean_refs.append(located)
                    located_refs.append(next(r for c, r in candidates if c == located))
                    repairs.append(dict(path=path + '.record_refs', rule=reason or 'ref_not_delivered_to_model', action='relocated_in_delivered_record'))
                else:
                    clean_refs.append(claim)  # Gate records the actual failure reason.
                    located_refs.append(None)
            else:
                clean_refs.append(claim)
                located_refs.append(None)
        if any(r and _supported(fact, r) for r in located_refs):
            for n, r in enumerate(located_refs):
                if r is None and not (isinstance(clean_refs[n], dict) and str(clean_refs[n].get('source_ref', '')).startswith('sup_')):
                    repairs.append(dict(path=path + '.record_refs', rule='unlocatable_extra_record_ref', action='omit_ref'))
            clean_refs = [c for c, r in zip(clean_refs, located_refs) if r or (
                isinstance(c, dict) and str(c.get('source_ref', '')).startswith('sup_'))]
        fact['record_refs'] = clean_refs
        facts.append(fact)
    draft['facts'] = facts
    issues, original_numbers = [], []
    for n, item in enumerate(draft['issues']):
        path = f'issues[{n}]'
        if not isinstance(item, dict) or not _text(item.get('problem')):
            dropped.append(dict(path=path, reason='issue_shape_invalid'))
            continue
        ids = list(dict.fromkeys(f for f in _list(item.get('fact_ids')) if _text(f)))
        texts = {k: _text(item.get(k)) for k in gate.ISSUE_FIELDS}
        # An omitted ID list can be recovered from the actual citation tokens.
        ids += [ident for text in texts.values() for kind, ident in re.findall(r'\{\s*(fact|basis)\s*:\s*([^{}]+?)\s*\}', text)
                if kind == 'fact' and ident.strip() not in ids]
        ids = list(dict.fromkeys(i.strip() for i in ids))
        refs = [dict(source_ref=c) if isinstance(c, str) else {k: c[k] for k in ('source_ref',) if k in c}
                for c in _list(item.get('basis_refs')) if isinstance(c, (dict, str))]
        basis_ids = [c.get('source_ref') for c in refs]
        texts['trigger'] = texts['trigger'] or '、'.join('{fact:' + fid + '}' for fid in ids)
        texts['reasoning'] = texts['reasoning'] or '请药师结合引用资料核对。'
        texts['recommendation'] = texts['recommendation'] or '请药师审核。'
        texts = {k: _placeholder(text, ids, basis_ids) for k, text in texts.items()}
        # Ordinary braces are text; only resolvable citation tokens are special.
        if any(not gate._issue_text(t, ids, basis_ids) for t in texts.values()):
            repairs.append(dict(path=path, rule='issue_invalid_placeholder_or_text', action='punctuation_normalized'))
            texts = {k: gate.TOKEN.sub(lambda m: '\x00' + m[0] + '\x00', t) for k, t in texts.items()}
            texts = {k: ''.join(p if p.startswith('{fact:') or p.startswith('{basis:') else p.replace('{', '').replace('}', '')
                               for p in t.split('\x00')) for k, t in texts.items()}
        issues.append(dict(**texts, fact_ids=ids, basis_refs=refs))
        original_numbers.append((f'I{n+1}', _text(item.get('issue_id'))))
    draft['issues'] = issues
    draft = medication_lookup.bind_delivered_facts(draft, delivery)
    diagnostics = gate.ledger_shape_diagnostics(draft['ledger'])
    repairs.extend(dict(**d, action='host_normalize') for d in diagnostics)
    draft['ledger'] = _repair_ledger(draft['ledger'], repairs, deliveries)
    initial_map = {pair[0]: f'I{n+1}' for n, pair in enumerate(original_numbers)}
    # A model's optional label cannot steal another issue's array identity.
    for n, (_, label) in enumerate(original_numbers):
        if label and label not in initial_map:
            initial_map[label] = f'I{n+1}'
    _number_issues(draft, initial_map)
    first = gate.validate_report(conn, run_id, draft, registry, medication_deliveries=deliveries, model_delivery=delivery)
    rejections = first['audit']['rejections']
    # Frozen run/encounter failures are report-level; never turn them into omissions.
    if any(r['path'] == 'report' for r in rejections):
        first['audit']['repairs'] = repairs
        return first
    removed_facts = {n for n, f in enumerate(first['output_object']['facts']) if f['record_evidence_status'] == 'blocked'}
    removed_ids = {draft['facts'][n]['fact_id'] for n in removed_facts}
    removed_issues = set()
    for n, issue in enumerate(first['output_object']['issues']):
        path = f'issues[{n}]'
        if issue['record_evidence_status'] == 'blocked' or set(issue['fact_ids']) & removed_ids:
            removed_issues.add(n)
        # Invalid/undelivered KB references do not prove the patient issue was
        # invented. Remove only the unusable citation, retain its warning status.
        good_refs = {r['source_ref'] for r in issue['basis_refs']}
        draft['issues'][n]['basis_refs'] = [r for r in draft['issues'][n]['basis_refs'] if r.get('source_ref') in good_refs]
        for field in gate.ISSUE_FIELDS:
            draft['issues'][n][field] = gate.TOKEN.sub(lambda m: m[0] if m[1] != 'basis' or m[2] in good_refs else '【依据未核实】', draft['issues'][n][field])
        # The lexical prose scan is not a clinical judge: calculations and
        # recommendations can legitimately introduce new words/numbers. Keep
        # its existing explicit unverified annotation, never use it as a gate.
    reduced = deepcopy(draft)
    reduced['facts'] = [f for n, f in enumerate(draft['facts']) if n not in removed_facts]
    numbering = {}
    reduced['issues'] = []
    for n, issue in enumerate(draft['issues']):
        if n not in removed_issues:
            numbering[f'I{n+1}'] = f'I{len(reduced["issues"])+1}'
            reduced['issues'].append(issue)
    _number_issues(reduced, numbering)
    # An invalid ledger reference affects only its own dimension.
    for row in reduced['ledger']:
        if row.get('category_code') and row.get('verdict') != 'not_applicable':
            row.pop('category_code')
    final = gate.validate_report(conn, run_id, reduced, registry, medication_deliveries=deliveries, model_delivery=delivery)
    report = final['output_object']
    for old, new in numbering.items():
        original = first['output_object']['issues'][int(old[1:])-1]
        if original['basis_status'] == 'unverified':
            report['issues'][int(new[1:])-1]['basis_status'] = 'unverified'
    if any(i['basis_status'] == 'unverified' for i in report['issues']):
        report['basis_status'] = final['audit']['basis_status'] = 'unverified'
    removed_count = len(removed_issues) + sum(r['path'].startswith('issues[') for r in dropped)
    local = [*dropped, *rejections]
    final['audit'].update(repairs=repairs, local_rejections=local, ledger_shape_diagnostics=diagnostics,
                          removed_issue_count=removed_count, removed_fact_count=len(removed_facts),
                          review_policy='l7_locatable_items')
    if local or repairs:
        final['audit']['warnings'].append('patient_record_items_repaired_or_omitted')
        final['warnings'].append('patient_record_items_repaired_or_omitted')
    if removed_count or removed_facts or dropped:
        report.update(removed_issue_count=removed_count, removed_fact_count=len(removed_facts))
        report['gaps'].append(dict(code='coverage_incomplete', fact_ids=[], detail=
            f'已删除 {removed_count} 项未核实问题及 {len(removed_facts)} 项无法定位的事实；其他结论保留，需补查。'))
        report['record_evidence_status'] = 'partial' if report['facts'] else 'not_found'
        final['audit']['record_evidence_status'] = report['record_evidence_status']
    final['output'] = gate.render_report(report)
    return final
