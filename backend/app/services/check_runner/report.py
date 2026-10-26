"""Host-owned object reports and table compatibility projection."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import re

from app.services.check_runner import ledger
from app.services.check_runner.model import (
    BasisItem, CALL_FAILURE_REASONS, Cell, CheckItem, Group, LABELS, LEVEL_LABEL, PAIR_STATUS, PairRecord,
    Scope, ScopeDecision, Unit,
)

GAP_LABELS = {
    'not_submitted': '未提交', 'invalid_submission': '提交不合格', 'call_failed': '调用失败',
    'source_unresolved': '出处未对上', 'basis_required': '缺少要求的依据',
    'basis_claim_unsupported': '资料内容未获依据支持',
}


def binding_for(*, run_id, version_id, obj):
    digest = hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), default=str).encode()).hexdigest()
    return dict(run_id=run_id, skill_version_id=version_id,
        table_ref={k: deepcopy(obj[k]) for k in ('item_key', 'file_id', 'file_hash', 'sheet', 'row_indices')},
        input_hash=digest)


def object_report(*, binding, group, units, scopes, checks, decisions, cells, pairs,
                  basis, basis_gaps, ddi_package, supplement_stats=None, item_split=None, result_scope='issues', display=None):
    by_unit = {d.unit_id: d for d in decisions}
    unit_ids, basis_ids, pair_ids = ({u.unit_id for u in units}, {b.basis_id for b in basis},
                                    {p.pair_id for p in pairs if p.status == 'hit'})
    targets = {u.unit_id: u.text for u in units}
    targets[group.group_id] = group.label
    coverage = ledger.coverage(units, [group], decisions)
    completion = ledger.completion(cells, coverage)
    if supplement_stats is not None:
        completion['supplement'] = deepcopy(supplement_stats)
    if item_split is not None:
        completion['item_split'] = deepcopy(item_split)
    rendered_cells = []
    for cell in cells:
        row = asdict(cell)
        # Source failures retain their explanation, but rejected IDs cannot become report references.
        for key, allowed in (('unit_ids', unit_ids), ('basis_ids', basis_ids), ('pair_ids', pair_ids)):
            row[key] = [ref for ref in row[key] if ref in allowed]
        row.update(target_label=targets[cell.target_id], code_label=LABELS[cell.code],
                   gap_label=GAP_LABELS[cell.gap] if cell.gap else '')
        rendered_cells.append(row)
    from app.services.result_display import display_for
    return dict(schema_version='check_runner/v1', kind='object', result_scope=result_scope, display=display_for({'display':display}), binding=deepcopy(binding),
        group=dict(group_id=group.group_id, label=group.label, **({'context': group.context} if group.context else {})),
        units=[dict(unit_id=u.unit_id, text=u.text, source=deepcopy(u.source),
                    **{k: deepcopy(getattr(by_unit[u.unit_id], k)) for k in
                       ('scope_ids', 'reason_label', 'reason', 'status')}) for u in units],
        scopes=[asdict(s) for s in scopes],
        checks=[dict(check_id=c.check_id, label=c.label, scope_id=c.scope_id) for c in checks],
        pair_modules=['drug_interaction_db'] if any('drug_interaction_db' in c.tools for c in checks) else [],
        cells=rendered_cells,
        pairs=[dict(**{k: v for k, v in asdict(p).items() if k != 'group_id'},
                    status_label=PAIR_STATUS[p.status], level_label=LEVEL_LABEL.get(p.level, '未分级')) for p in pairs],
        basis=[asdict(b) for b in basis], basis_gaps=deepcopy(basis_gaps),
        basis_gap_details=basis_gap_details({'basis_gaps': basis_gaps}), coverage=coverage,
        completion=completion, verdict=ledger.group_verdict(cells), ddi_package=ddi_package)


def basis_gap_details(value):
    from app.services.label_library import REASON_LABELS
    from app.services.material_blocks.label_catalog import REASONS
    from app.services.check_runner.tools import REGISTRY
    labels = {**REASONS, **REASON_LABELS, 'module_error': '资料模块出错'}
    return [dict(module=name, module_label=REGISTRY[name].label if name in REGISTRY else name,
                 unit_id=unit_id, reason_code=code, reason_label=labels.get(code, '其他原因'))
            for name, units in value.get('basis_gaps', {}).get('module_missing', {}).items()
            for unit_id, codes in units.items() for code in codes]


def source_matches(value, unit, frozen_refs=None):
    ref = value['binding']['table_ref']
    source = unit.get('source') or {}
    return (all(source.get(k) == ref[k] for k in ('file_id', 'file_hash', 'sheet'))
            and type(source.get('row')) is int and source['row'] in ref['row_indices']
            and (frozen_refs is None or any(
                all(r.get(k) == source.get(k) for k in ('file_id', 'file_hash', 'sheet'))
                and re.fullmatch(r'[A-Z]+([1-9][0-9]*)', r.get('coordinate', ''))
                and int(re.search(r'[0-9]+$', r['coordinate'])[0]) == source['row']
                for r in frozen_refs.values())))


def visible_cells(value):
    cells = value.get('cells') or []
    from app.services.result_display import partition_items
    return partition_items(cells, value.get('display'))[0]


def clear_count(value):
    return len(value.get('cells') or []) - len(visible_cells(value))


def table_summary(projection):
    """Count frozen rows once; unknown scope never invents an expected cell."""
    rows = dict(total=0, included=0, reference=0, unassigned=0, scope_pending=0, unchecked=0)
    counts = dict.fromkeys(LABELS, 0)
    pending = dict(objects=0, rows=0)
    pair_counts = dict.fromkeys(PAIR_STATUS, 0)
    details, cells, sources = [], [], []
    zero = unresolved = technical = cleared = 0
    missing = manual = total = 0
    for item in projection['items']:
        value = (item.get('result') or {}).get('check_runner_report') or {}
        state = item.get('execution_status') or item.get('status')
        waiting = not value or state in ('pending', 'queued', 'running')
        units_by_row = {}
        for unit in value.get('units', []):
            units_by_row.setdefault(unit.get('source', {}).get('row'), []).append(unit)
        unassigned = {g.get('row') for g in item.get('gaps', []) if g.get('reason') == 'group_key_missing'}
        unknown_rows = 0
        for row in item['row_indices']:
            units = units_by_row.get(row, [])
            reason = ''
            if row in unassigned:
                category, reason = 'unassigned', '缺少分组号'
            elif waiting:
                category, reason = 'unchecked', item.get('safe_reason') or '尚未取得报告'
                unknown_rows += 1
            elif not units or any(u.get('status') == 'pending' for u in units):
                category, reason = 'scope_pending', '范围尚未判定'
                unknown_rows += 1
            elif any(u.get('scope_ids') for u in units):
                category = 'included'
            else:
                category, reason = 'reference', '；'.join(dict.fromkeys(u.get('reason', '') for u in units))
            rows['total'] += 1; rows[category] += 1
            details.append(dict(item_index=item['item_index'], row=row, category=category, reason=reason))
        if unknown_rows:
            pending['objects'] += 1; pending['rows'] += unknown_rows
        if not value:
            continue
        if not value.get('cells') and not unknown_rows and not waiting:
            zero += 1
        checks = {c['check_id']: c['label'] for c in value['checks']}
        cleared += clear_count(value)
        for cell in value.get('cells', []):
            total += 1
            counts[cell['code']] += 1
            is_technical = cell['code'] == 'not_checked' or cell.get('gap') in ledger.TECHNICAL_GAPS
            technical += is_technical
            missing += is_technical
            manual += cell['code'] == 'manual_required' and not is_technical
            unresolved += cell.get('gap') == 'source_unresolved'
            # This internal completion ledger retains the execution protocol's coverage.
            from app.services.result_display import DEFAULT_SHOWN
            if value.get('result_scope') == 'issues' and cell['code'] not in DEFAULT_SHOWN:
                continue
            cells.append(dict(object_id=str(item['item_index']), check_id=cell['check_id'],
                target_id=cell['target_id'], label=checks[cell['check_id']],
                status='not_checked' if is_technical else 'manual_required' if cell['code'] == 'manual_required' else 'done',
                reason=cell.get('explanation') or cell.get('gap_label') or ''))
        for pair in value.get('pairs', []):
            pair_counts[pair['status']] += 1
            if pair.get('source') and pair['source'] not in sources:
                sources.append(pair['source'])
    judged = sum(counts[c] for c in ('issue', 'no_concern', 'not_applicable', 'out_of_scope'))
    # Needs-manual is a delivered business conclusion, not a coverage gap (same rule as ledger.completion).
    gaps = bool(pending['objects'] or rows['unassigned'] or missing or pair_counts['db_unavailable'])
    return dict(rows=rows, row_details=details, pending_scope=pending, zero_cell_objects=zero,
        cells=dict(expected=total, judged=judged, manual_required=manual,
                   not_checked=missing, technical_incomplete=technical, counts=counts),
        # Counted-only cells under the display policy, whatever the execution scope.
        items=cells, clear_count=cleared, source_unresolved=unresolved,
        pairs=dict(total=sum(pair_counts.values()), counts=pair_counts, sources=sources),
        status='partial' if gaps and total else 'not_completed' if gaps else 'complete')


def _unique(rows, key):
    values = [r[key] for r in rows]
    if any(not isinstance(v, str) or not v for v in values) or len(values) != len(set(values)):
        raise ValueError('check_runner_report_ids_invalid')
    return set(values)


def validate_report(value, *, binding):
    try:
        _validate(value, binding)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError('check_runner_report_invalid') from exc
    return value


def _validate(value, binding):
    if value.get('result_scope', 'all') not in ('issues', 'all'):
        raise ValueError('check_runner_report_scope_invalid')
    if value['schema_version'] != 'check_runner/v1' or value['kind'] != 'object' or value['binding'] != binding:
        raise ValueError('check_runner_report_binding_invalid')
    if (set(binding) != {'run_id', 'skill_version_id', 'table_ref', 'input_hash'}
            or any(not isinstance(binding[k], str) or not binding[k] for k in ('run_id', 'skill_version_id', 'input_hash'))
            or not re.fullmatch(r'[0-9a-f]{64}', binding['input_hash'])
            or set(binding['table_ref']) != {'item_key', 'file_id', 'file_hash', 'sheet', 'row_indices'}
            or any(not isinstance(binding['table_ref'][k], str) or not binding['table_ref'][k]
                   for k in ('item_key', 'file_id', 'file_hash', 'sheet'))
            or not binding['table_ref']['row_indices']
            or any(type(n) is not int or n < 1 for n in binding['table_ref']['row_indices'])
            or len(set(binding['table_ref']['row_indices'])) != len(binding['table_ref']['row_indices'])):
        raise ValueError('check_runner_report_binding_invalid')
    for key in ('units', 'scopes', 'checks', 'cells', 'pairs', 'basis'):
        if not isinstance(value[key], list) or any(not isinstance(r, dict) for r in value[key]):
            raise ValueError('check_runner_report_invalid')
    if not isinstance(value['basis_gaps'], dict) or value['ddi_package'] is not None and not isinstance(value['ddi_package'], str):
        raise ValueError('check_runner_report_invalid')
    unit_ids = _unique(value['units'], 'unit_id')
    scope_ids = _unique(value['scopes'], 'scope_id')
    check_ids = _unique(value['checks'], 'check_id')
    basis_ids = _unique(value['basis'], 'basis_id')
    _unique(value['pairs'], 'pair_id')
    if not scope_ids or not check_ids:
        raise ValueError('check_runner_report_invalid')
    group = Group(value['group']['group_id'], value['group']['label'], tuple(u['unit_id'] for u in value['units']),
                  value['group'].get('context', ''))
    if not isinstance(group.context, str):
        raise ValueError('check_runner_report_group_invalid')
    if not group.group_id or group.group_id in unit_ids or not isinstance(group.label, str):
        raise ValueError('check_runner_report_group_invalid')
    scopes = [Scope(**s) for s in value['scopes']]
    ledger.validate_scopes(scopes)
    each_ids = {s.scope_id for s in scopes if s.mode == 'each'}
    units, decisions = [], []
    for row in value['units']:
        if (row['status'] not in ('decided', 'pending') or not isinstance(row['scope_ids'], list)
                or not set(row['scope_ids']) <= each_ids
                or len(set(row['scope_ids'])) != len(row['scope_ids'])
                or row['status'] == 'pending' and row['scope_ids']
                or not all(isinstance(row[k], str) for k in ('text', 'reason_label', 'reason'))
                or not row['reason_label'] or not isinstance(row['source'], dict)):
            raise ValueError('check_runner_report_unit_invalid')
        units.append(Unit(row['unit_id'], group.group_id, row['text'], {}, row['source']))
        source = row['source']
        if 'item_index' in source or 'quote' in source:
            if (type(source.get('item_index')) is not int or source['item_index'] < 1
                    or source.get('quote') != row['text'] or not row['text'].strip()
                    or row['text'] not in group.context):
                raise ValueError('check_runner_report_unit_invalid')
        decisions.append(ScopeDecision(**{k: row[k] for k in ('unit_id', 'scope_ids', 'reason_label', 'reason', 'status')}))
    checks = []
    for row in value['checks']:
        if row['scope_id'] not in scope_ids or not isinstance(row['label'], str) or not row['label']:
            raise ValueError('check_runner_report_check_invalid')
        checks.append(CheckItem(row['check_id'], row['label'], '', row['scope_id']))
    for row in value['basis']:
        BasisItem(**row)
        if row['kind'] not in ('label', 'guideline') or any(not isinstance(row[k], str) or not row[k] for k in ('text', 'source_ref', 'title')) or not isinstance(row['locator'], dict):
            raise ValueError('check_runner_report_basis_invalid')
    hit_ids = set()
    for row in value['pairs']:
        if (row['check_id'] not in check_ids or row['unit_a'] not in unit_ids or row['unit_b'] not in unit_ids
                or row['unit_a'] == row['unit_b'] or row['status'] not in PAIR_STATUS
                or row['status_label'] != PAIR_STATUS[row['status']]
                or row['level'] is not None and row['level'] not in LEVEL_LABEL
                or row['level_label'] != LEVEL_LABEL.get(row['level'], '未分级')):
            raise ValueError('check_runner_report_pair_invalid')
        PairRecord(group_id=group.group_id, **{k: v for k, v in row.items() if k not in ('status_label', 'level_label')})
        if row['status'] == 'hit': hit_ids.add(row['pair_id'])
    expected = ledger.expected_cells(checks, scopes, units, [group], decisions)
    keys, cells = [], []
    target_labels = {u.unit_id: u.text for u in units}; target_labels[group.group_id] = group.label
    for row in value['cells']:
        key = (row['check_id'], row['target_id'])
        if key not in expected or key in keys or row['code'] not in LABELS or row['gap'] not in (*GAP_LABELS, None):
            raise ValueError('check_runner_report_cell_invalid')
        for field, allowed in (('unit_ids', unit_ids), ('basis_ids', basis_ids), ('pair_ids', hit_ids)):
            if not isinstance(row[field], list) or any(not isinstance(v, str) or v not in allowed for v in row[field]):
                raise ValueError('check_runner_report_reference_invalid')
        if (row['code_label'] != LABELS[row['code']]
                or row['gap_label'] != (GAP_LABELS[row['gap']] if row['gap'] else '')
                or row['target_label'] != target_labels[row['target_id']]
                or row['origin'] not in ('model', 'retry', 'host', 'supplement') or not isinstance(row['explanation'], str)
                or row.get('need') is not None and not isinstance(row['need'], str)
                or row['code'] == 'issue' and not any(row[k] for k in ('unit_ids', 'basis_ids', 'pair_ids'))):
            raise ValueError('check_runner_report_cell_invalid')
        keys.append(key)
        reason = row.get('failure_reason')
        if reason is not None and (
                not isinstance(reason, str) or reason not in CALL_FAILURE_REASONS
                or not (row['gap'] == 'call_failed' and row['code'] == 'not_checked' and row['origin'] == 'host'
                        or row['code'] == 'manual_required' and not row['gap']
                        and value['completion'].get('supplement', {}).get('rejudge_failed_calls'))):
            raise ValueError('check_runner_report_failure_reason_invalid')
        cells.append(Cell(**{k: row[k] for k in ('check_id', 'target_id', 'code', 'explanation', 'unit_ids', 'basis_ids', 'pair_ids', 'origin', 'gap')},
                          failure_reason=reason))
    if set(keys) != set(expected):
        raise ValueError('check_runner_report_cells_incomplete')
    coverage = ledger.coverage(units, [group], decisions)
    completion = ledger.completion(cells, coverage)
    if 'supplement' in value['completion']:
        stats = value['completion']['supplement']
        required = {'triggered_cells', 'added_basis', 'changed_cells', 'rejudge_failed_calls'}
        if (not isinstance(stats, dict) or set(stats) not in (
                required, required | {'ref_followed', 'ref_added'})
                or any(type(v) is not int or v < 0 for v in stats.values())
                or stats.get('ref_added', 0) > stats['added_basis']
                or stats.get('ref_added', 0) > stats.get('ref_followed', 0) * 6
                or stats.get('ref_followed', 0) and not stats['triggered_cells']
                or stats['changed_cells'] != sum(c.origin == 'supplement' and c.code != 'manual_required' for c in cells)
                or sum(c.origin == 'supplement' for c in cells) > stats['triggered_cells']
                or stats['triggered_cells'] > len(cells) or stats['added_basis'] > len(basis_ids)
                or stats['rejudge_failed_calls'] > 1
                or stats['rejudge_failed_calls'] and (
                    not stats['triggered_cells'] or not stats['added_basis'] or any(c.origin == 'supplement' for c in cells))
                or not stats['triggered_cells'] and stats['added_basis']
                or not stats['added_basis'] and any(c.origin == 'supplement' for c in cells)):
            raise ValueError('check_runner_report_accounting_invalid')
        completion['supplement'] = stats
    if 'item_split' in value['completion']:
        stats = value['completion']['item_split']
        if (not isinstance(stats, dict) or set(stats) != {'column', 'accepted', 'discarded', 'reason'}
                or not isinstance(stats['column'], str) or not stats['column'].strip()
                or any(type(stats[k]) is not int or stats[k] < 0 for k in ('accepted', 'discarded'))
                or stats['accepted'] > 30
                or stats['accepted'] != sum('item_index' in u.source for u in units)
                or stats['reason'] not in (None, 'item_split_failed', 'item_split_empty')
                or bool(stats['accepted']) != (stats['reason'] is None)):
            raise ValueError('check_runner_report_accounting_invalid')
        completion['item_split'] = stats
    if value['coverage'] != coverage or value['completion'] != completion or value['verdict'] != ledger.group_verdict(cells):
        raise ValueError('check_runner_report_accounting_invalid')


def validate_declaration(value, declaration):
    if (value['scopes'] != declaration['scopes'] or value['checks'] !=
            [{k: c[k] for k in ('check_id', 'label', 'scope_id')} for c in declaration['checks']]):
        raise ValueError('check_runner_report_contract_invalid')
    # Reports saved before result_scope existed retain the old contract semantics.
    if 'result_scope' in value and value['result_scope'] != declaration.get('result_scope', 'issues'):
        raise ValueError('check_runner_report_contract_invalid')
    required = {c['check_id'] for c in declaration['checks'] if c['no_concern_requires_basis']}
    if value.get('result_scope') != 'issues' and any(
            c['code'] == 'no_concern' and c['check_id'] in required and not c['basis_ids'] for c in value['cells']):
        raise ValueError('check_runner_report_basis_required')


def chat_text(value, limit=2000):
    """Plain reading text of a saved object report for a chat message.

    The run output stays the report JSON (the host contract); Chat stores this
    text instead so history, copy and replay never surface raw JSON. The
    structured report itself travels in the tool result's ``output_object``.
    """
    cells = visible_cells(value)
    checks = {c.get('check_id'): c.get('label') for c in value.get('checks') or []}
    counts = {}
    for cell in cells:
        label = cell.get('code_label') or LABELS.get(cell.get('code'), '')
        counts[label] = counts.get(label, 0) + 1
    head = f"检查结论：{value.get('verdict') or '未给出'}"
    if counts:
        head += f"（共 {len(cells)} 项：" + '，'.join(f'{k} {n} 项' for k, n in counts.items()) + '）'
    lines = [head]
    # Counted-only items still get their count, whatever the execution scope.
    if clear_count(value):
        lines.append(f'其余 {clear_count(value)} 项未见问题')
    if (value.get('completion') or {}).get('technical_incomplete'):
        lines.append('部分检查未完成，请核对核查清单。')
    several = len({c.get('target_id') for c in cells}) > 1
    for cell in cells:
        target = str(cell.get('target_label') or '')
        target = f"（{target[:30]}{'…' if len(target) > 30 else ''}）" if several and target else ''
        gap = f"（{cell['gap_label']}）" if cell.get('gap_label') else ''
        lines.append(f"- {checks.get(cell.get('check_id'), '')}{target}：{cell.get('code_label', '')}{gap}。"
                     f"{cell.get('explanation') or ''}")
    text = '\n'.join(lines)
    return text if len(text) <= limit else text[:limit - 1] + '…'


def evidence_floor(value):
    return dict(schema_version='evidence_floor/v1', findings=[],
                needs_manual=value['verdict'] == '需人工' or value['completion']['technical_incomplete'])


def project_for_table(value, fmt):
    validate_report(value, binding=value['binding'])
    item_key = value['binding']['table_ref']['item_key']
    if fmt.get('item_key', item_key) != item_key:
        raise ValueError('check_runner_table_projection_identity_invalid')
    mapping = {}
    for label, raw in fmt['verdict_map'].items():
        mapping.setdefault(raw, label)
    def verdict(code):
        raw = ledger.group_verdict([Cell('', '', code)])
        if raw not in mapping: raise ValueError('check_runner_verdict_map_invalid')
        return mapping[raw]
    checks = {c['check_id']: c['label'] for c in value['checks']}
    basis = {b['basis_id']: b['text'] for b in value['basis']}
    if value['verdict'] not in mapping: raise ValueError('check_runner_verdict_map_invalid')
    return dict(item_key=item_key, child_run_id=value['binding']['run_id'], verdict=mapping[value['verdict']],
        findings=[dict(check_label=checks[c['check_id']], verdict=verdict(c['code']), reason=c['explanation'],
                       basis_text='\n'.join(basis[b] for b in c['basis_ids'])) for c in visible_cells(value)],
        check_runner_report=deepcopy(value))


def validate_submission(result, *, version, run_id=None, original_input=None, check_input=False):
    from app.services.check_runner.contract import declaration
    from app.services.common_result_exit_service import verify_submission
    value = result.get('output_object')
    if not isinstance(value, dict): raise ValueError('check_runner_report_required')
    binding = value.get('binding') or {}
    expected_run = run_id if run_id is not None else binding.get('run_id')
    if (binding.get('run_id') != expected_run or binding.get('skill_version_id') != version.get('skill_version_id')
            or not verify_submission(result, run_id=expected_run, version_id=version.get('skill_version_id'),
                original_input=original_input, check_input=check_input)):
        raise ValueError('check_runner_host_submission_required')
    validate_report(value, binding=binding)
    declared = declaration(version)
    if declared is None: raise ValueError('check_runner_declaration_required')
    validate_declaration(value, declared)
    trace = result.get('trace') or {}; trace = trace.get('agent_trace', trace)
    if trace.get('evidence_floor') != evidence_floor(value):
        raise ValueError('check_runner_report_floor_invalid')
    if value['completion']['technical_incomplete'] and result.get('status') == 'success':
        raise ValueError('check_runner_execution_status_invalid')
