"""Host-owned object reports and table compatibility projection."""
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
import re

from app.services.check_runner import ledger
from app.services.check_runner.model import (
    BasisItem, Cell, CheckItem, Group, LABELS, LEVEL_LABEL, PAIR_STATUS, PairRecord,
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
                  basis, basis_gaps, ddi_package):
    by_unit = {d.unit_id: d for d in decisions}
    unit_ids, basis_ids, pair_ids = ({u.unit_id for u in units}, {b.basis_id for b in basis},
                                    {p.pair_id for p in pairs if p.status == 'hit'})
    targets = {u.unit_id: u.text for u in units}
    targets[group.group_id] = group.label
    coverage = ledger.coverage(units, [group], decisions)
    rendered_cells = []
    for cell in cells:
        row = asdict(cell)
        # Source failures retain their explanation, but rejected IDs cannot become report references.
        for key, allowed in (('unit_ids', unit_ids), ('basis_ids', basis_ids), ('pair_ids', pair_ids)):
            row[key] = [ref for ref in row[key] if ref in allowed]
        row.update(target_label=targets[cell.target_id], code_label=LABELS[cell.code],
                   gap_label=GAP_LABELS[cell.gap] if cell.gap else '')
        rendered_cells.append(row)
    return dict(schema_version='check_runner/v1', kind='object', binding=deepcopy(binding),
        group=dict(group_id=group.group_id, label=group.label),
        units=[dict(unit_id=u.unit_id, text=u.text, source=deepcopy(u.source),
                    **{k: deepcopy(getattr(by_unit[u.unit_id], k)) for k in
                       ('scope_ids', 'reason_label', 'reason', 'status')}) for u in units],
        scopes=[asdict(s) for s in scopes],
        checks=[dict(check_id=c.check_id, label=c.label, scope_id=c.scope_id) for c in checks],
        cells=rendered_cells,
        pairs=[dict(**{k: v for k, v in asdict(p).items() if k != 'group_id'},
                    status_label=PAIR_STATUS[p.status], level_label=LEVEL_LABEL.get(p.level, '未分级')) for p in pairs],
        basis=[asdict(b) for b in basis], basis_gaps=deepcopy(basis_gaps), coverage=coverage,
        completion=ledger.completion(cells, coverage), verdict=ledger.group_verdict(cells), ddi_package=ddi_package)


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
    group = Group(value['group']['group_id'], value['group']['label'], tuple(u['unit_id'] for u in value['units']))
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
                or row['origin'] not in ('model', 'retry', 'host') or not isinstance(row['explanation'], str)
                or row['code'] == 'issue' and not any(row[k] for k in ('unit_ids', 'basis_ids', 'pair_ids'))):
            raise ValueError('check_runner_report_cell_invalid')
        keys.append(key)
        cells.append(Cell(**{k: row[k] for k in ('check_id', 'target_id', 'code', 'explanation', 'unit_ids', 'basis_ids', 'pair_ids', 'origin', 'gap')}))
    if set(keys) != set(expected):
        raise ValueError('check_runner_report_cells_incomplete')
    coverage = ledger.coverage(units, [group], decisions)
    if value['coverage'] != coverage or value['completion'] != ledger.completion(cells, coverage) or value['verdict'] != ledger.group_verdict(cells):
        raise ValueError('check_runner_report_accounting_invalid')


def validate_declaration(value, declaration):
    if (value['scopes'] != declaration['scopes'] or value['checks'] !=
            [{k: c[k] for k in ('check_id', 'label', 'scope_id')} for c in declaration['checks']]):
        raise ValueError('check_runner_report_contract_invalid')
    required = {c['check_id'] for c in declaration['checks'] if c['no_concern_requires_basis']}
    if any(c['code'] == 'no_concern' and c['check_id'] in required and not c['basis_ids'] for c in value['cells']):
        raise ValueError('check_runner_report_basis_required')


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
                       basis_text='\n'.join(basis[b] for b in c['basis_ids'])) for c in value['cells']],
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
