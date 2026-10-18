"""Generic check runner (check_runner/v1)."""
from typing import Literal

from pydantic import BaseModel, Field, model_validator


def _safe_call(call, warnings, name, empty):
    from copy import deepcopy
    from app.llm.client import LLMCallCancelled
    from app.llm.provider_quota import ProviderQuotaExhausted
    from app.services.general_run_lifecycle_service import GeneralRunCancelled
    from app.services.general_workflow_v2_executors import RunCancelled

    def invoke(*args, **kwargs):
        try:
            return call(*args, **kwargs)
        except (LLMCallCancelled, ProviderQuotaExhausted, GeneralRunCancelled, RunCancelled):
            raise
        except Exception as exc:
            if isinstance(exc, ValueError) and str(exc) == 'CANCELLED':
                raise
            # Exception messages may contain provider internals; persist only a stable code.
            warning = f'check_runner_{name}_error'
            if warning not in warnings: warnings.append(warning)
            if str(exc) in ('label_package_hash_mismatch', 'ddi_package_hash_mismatch') and str(exc) not in warnings:
                warnings.append(str(exc))
            return deepcopy(empty)
    return invoke


def _tool_inputs(unit, name, bindings):
    from app.services.check_runner.tools import REGISTRY
    selected = bindings.get(name, {})
    return {key: str(unit.fields[selected[key]]) for key, _, _ in REGISTRY[name].inputs
            if key in selected and unit.fields.get(selected[key]) is not None
            and str(unit.fields[selected[key]]).strip()}


def _basis_providers(host_conn, *, run_id, actor, registry, units, bindings, warnings):
    # Task 1.5b owns these entry points; imports stay local until the branches are combined.
    from app.services.check_runner import labels
    from app.services import label_library
    rows = [labels.row(_tool_inputs(unit, 'drug_label', bindings)) for unit in units]
    package = _safe_call(label_library.load, warnings, 'label_package', None)()
    # A failing hospital catalogue must not also take the package fallback down.
    hospital = _safe_call(labels.hospital_reader, warnings, 'hospital_labels', None)(
        host_conn, run_id=run_id, actor=actor, registry=registry, rows=rows)
    return {'drug_label': labels.provider(hospital=hospital, package=package)}


def run_table_object(host_conn, *, run_id, version_meta, obj, user_id, emit, deps=None):
    from copy import deepcopy
    import json
    from app.services import ddi_library
    from app.services.check_runner import basis, cells, contract, ddi, items, ledger, report, scope
    from app.services.check_runner.model import CheckItem, Group, Scope, Unit
    from app.services.common_result_exit_service import submit_result

    deps = deps or {}
    declaration = contract.declaration(version_meta)
    if declaration is None:
        raise ValueError('check_runner_declaration_required')
    config = version_meta.get('skill_config') or version_meta.get('skill_config_json') or {}
    if isinstance(config, str): config = json.loads(config)
    bindings = contract.validate_tool_bindings(config.get('tool_bindings', {}))
    # Runtime table preparation freezes the user's confirmed module-column selection.
    if obj.get('tool_inputs') is not None:
        bindings = contract.validate_tool_bindings(obj['tool_inputs'])
    warnings = []
    group = Group('g1', str(obj.get('group_key') or '组1'), tuple(f'u{i+1}' for i in range(len(obj['rows']))))
    units = []
    for unit_id, row in zip(group.unit_ids, obj['rows']):
        fields = deepcopy(row.get('fields', {}))
        text = row.get('original_text') or '；'.join(f'{k}：{v}' for k, v in fields.items())
        source = dict(file_id=obj['file_id'], file_hash=obj['file_hash'], sheet=obj['sheet'], row=row['row'])
        units.append(Unit(unit_id, group.group_id, text, fields, source))
    scopes = [Scope(**s) for s in declaration['scopes']]
    checks = [CheckItem(**{k: c[k] for k in ('check_id', 'label', 'instruction', 'scope_id', 'tools', 'no_concern_requires_basis')})
              for c in declaration['checks']]
    context = dict(source_kind='general_run', source_id=run_id, general_run_id=run_id, run_id=run_id)
    should_continue = deps.get('should_continue')
    def check():
        if should_continue is not None and should_continue() is False:
            from app.llm.client import LLMCallCancelled
            raise LLMCallCancelled('CANCELLED')
    # The model reads the author's whole text (incl. notes and corrections), not only the check quotes.
    rule_text = deps.get('rule_text') or '\n'.join(dict.fromkeys(c['source_quote'] for c in declaration['checks']))
    check()
    split_stats = None
    if items.extraction(bindings)[0] is not None:
        emit('check_runner_items', 'running', '正在识别条目')
        prepared = deps.get('_prepared_items')
        if prepared is None:
            item_call = deps.get('items_call') or items.model_call(host_conn, source_context=context, should_continue=should_continue)
            prepared = items.prepare(group, units, bindings, call=item_call, warnings=warnings)
        group, units, bindings, split_stats = prepared
        from dataclasses import replace
        units = [replace(u, unit_id=f'u{i+1}', group_id='g1') for i, u in enumerate(units)]
        group = replace(group, group_id='g1', unit_ids=tuple(u.unit_id for u in units))
        if split_stats and split_stats['reason'] and split_stats['reason'] not in warnings:
            warnings.append(split_stats['reason'])
        check()
    emit('check_runner_scope', 'running', '正在判断范围')
    scope_call = deps.get('scope_call') or scope.model_call(host_conn, source_context=context, should_continue=should_continue)
    decisions = scope.resolve(units, scopes, rule_text, call=scope_call, groups=[group])
    expected = ledger.expected_cells(checks, scopes, units, [group], decisions)
    basis_items, basis_gaps, pairs, package, accepted = [], {}, [], None, {}
    supplement_stats = dict(triggered_cells=0, added_basis=0, changed_cells=0, rejudge_failed_calls=0,
                            ref_followed=0, ref_added=0)
    registry = None
    if expected:
        check()
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        registry = deps.get('registry') or HostReceiptRegistry(request_id=run_id, scope=SCOPE_SKILL_KB, run_id=run_id)
        enabled_tools = {t for c in checks if any(k[0] == c.check_id for k in expected) for t in c.tools}
        if 'drug_interaction_db' in enabled_tools:
            package = deps['ddi_package'] if 'ddi_package' in deps else _safe_call(
                deps.get('load_ddi_package', ddi_library.load), warnings, 'ddi_package', None)()
            by_scope = {s.scope_id: s for s in scopes}
            name_of = lambda u: _tool_inputs(u, 'drug_interaction_db', bindings).get('name')
            for c in checks:
                targets = [target for check_id, target in expected if check_id == c.check_id]
                if 'drug_interaction_db' in c.tools and targets:
                    pairs.extend(ddi.pair_records(group, units, c,
                        dict(mode=by_scope[c.scope_id].mode, unit_ids=targets), package, name_of=name_of))
        emit('check_runner_basis', 'running', '正在准备依据')
        if 'providers' in deps:
            providers = deps['providers']
        elif 'drug_label' in enabled_tools:
            providers = _safe_call(_basis_providers, warnings, 'providers', {})(host_conn,
                run_id=run_id, actor=user_id, registry=registry, units=units, bindings=bindings, warnings=warnings)
        else:
            providers = {}
        if 'kb_search' in deps:
            kb_search = deps['kb_search']
        else:
            from app.services.tool_runtime.search_skill_kb_tool import _resolve_bound_doc_ids
            def build_search():
                ids = _resolve_bound_doc_ids(host_conn, skill_id=version_meta['skill_id'], user_id=user_id,
                                            is_admin=deps.get('is_admin', False), kb_scope=deps.get('kb_scope'))
                return basis.build_kb_search(host_conn, run_id=run_id, actor=user_id,
                    skill_id=version_meta['skill_id'], bound_doc_ids=ids, registry=registry)
            kb_search = _safe_call(build_search, warnings, 'kb_search', None)() or (lambda query, limit: [])
        providers = {name: _safe_call(call, warnings, name, {'results': [], 'reason_codes': ['module_error']})
                     for name, call in providers.items()}
        kb_search = _safe_call(kb_search, warnings, 'kb_search', [])
        basis_items, basis_gaps = basis.collect(targets=expected, units=units, groups=[group], check_items=checks,
            tool_bindings=bindings, tool_options=config.get('tool_options', {}), providers=providers,
            kb_search=kb_search, warnings=warnings)
        check()
        emit('check_runner_cells', 'running', '正在逐项检查')
        cell_call = deps.get('cells_call') or cells.model_call(host_conn, source_context=context, should_continue=should_continue)
        accepted = cells.run_group(group, units, checks, scopes, decisions, expected, basis_items, pairs, rule_text,
            call=cell_call, kb_search=kb_search, supplement_stats=supplement_stats,
            basis_gaps=basis_gaps, warnings=warnings, result_scope=declaration['result_scope'],
            display=declaration['display'])
    if deps.get('revalidate') is not None and deps['revalidate']() != obj:
        raise ValueError('check_runner_input_changed')
    binding = report.binding_for(run_id=run_id, version_id=version_meta['skill_version_id'], obj=obj)
    value = report.object_report(binding=binding, group=group, units=units, scopes=scopes, checks=checks,
        decisions=decisions, cells=list(accepted.values()), pairs=pairs, basis=basis_items, basis_gaps=basis_gaps,
        ddi_package=package.version if package is not None else None, supplement_stats=supplement_stats,
        item_split=split_stats, result_scope=declaration['result_scope'], display=declaration['display'])
    report.validate_report(value, binding=binding)
    check()
    trace = {}
    if registry is not None:
        from app.services.knowledge_source_projection_service import project_receipt_refs_with_usage
        used = {key for cell in value['cells'] for key in cell['basis_ids']}
        trace['knowledge_grounding'] = project_receipt_refs_with_usage(registry,
            [b['source_ref'] for b in value['basis'] if b['basis_id'] in used], usage='formal_evidence')
    result = submit_result(dict(status='success', output_object=value, warnings=warnings, trace=trace,
        **({'knowledge_grounding': trace['knowledge_grounding']} if trace else {})), version=version_meta,
        original_input=deps.get('original_input', obj), run_id=run_id,
        check_runner_binding=binding, check_runner_object=obj)
    emit('check_runner_complete', result['status'], '检查结果已保存')
    return result


def _host_object(conn, run_id, user_input, binding):
    from app.core.database import fetch_one, loads_json
    from app.services.check_items_contract import table_host_input
    obj = table_host_input(conn, run_id, user_input, binding)
    if binding is not None:
        parent = fetch_one(conn, 'SELECT inputs_json FROM general_runs WHERE run_id=%s', (binding['parent_run_id'],))
        marker = loads_json(parent['inputs_json'], {}).get('_table_review', {})
        mapping = loads_json(marker.get('inputs', {}).get('mapping'), {})
        if mapping.get('tool_inputs') is not None:
            obj = {**obj, 'tool_inputs': mapping['tool_inputs']}
    return obj


class TableMapping(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    sheet: str = Field(min_length=1)
    header_rows: list[int]
    data_start_row: int
    column_mapping: dict[str, str]
    mapping_version: Literal['user-table-coordinates/v1'] = 'user-table-coordinates/v1'
    group_key_field: str | None = None
    group_continuation: Literal['previous'] | None = None
    supply_days_mapping: dict[str, str] | None = None
    tool_inputs: dict[str, dict[str, str | dict[str, str]]] | None = None


class TrialOptions(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    stage: Literal['list', 'fill']
    limit: int = Field(default=5, ge=1, le=10)
    mapping: TableMapping
    file_id: str = Field(min_length=1)
    list_run_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode='after')
    def list_reference(self):
        if self.stage == 'fill' and self.list_run_id is None:
            raise ValueError('check_runner_trial_list_required')
        if self.stage == 'list' and self.list_run_id is not None:
            raise ValueError('check_runner_trial_list_invalid')
        return self


def trial_inputs(version, inputs, options):
    """The preview host supplies required text; resource inputs keep their own gates."""
    from app.core.database import loads_json
    from app.services.check_runner.contract import declaration
    if declaration(version) is None:
        raise ValueError('check_runner_trial_version_required')
    TrialOptions.model_validate(options)
    schema = version.get('input_schema') or loads_json(version.get('input_schema_json'), {})
    result = dict(inputs)
    for field in schema.get('fields', []):
        if (field.get('required') and field.get('type') in ('text', 'textarea', 'string', 'long_text')
                and not str(result.get(field['key']) or '').strip()):
            result[field['key']] = '试做：整表样例'
    return result


def _trial_host(conn, run_id, version_meta):
    from app.core.database import fetch_one, loads_json
    from app.services.check_runner.contract import declaration
    row = fetch_one(conn, 'SELECT * FROM general_runs WHERE run_id=%s', (run_id,))
    if not row or row.get('run_purpose') != 'studio_eval':
        return None
    options = loads_json(row.get('options_json'), {})
    if 'check_runner_trial' not in options:
        return None
    saved = fetch_one(conn, 'SELECT * FROM skill_versions WHERE skill_id=%s AND skill_version_id=%s',
        (row['skill_id'], row['skill_version_id']))
    if (not saved or any(row[k] != version_meta.get(k) or saved.get(k) != row[k]
                         for k in ('skill_id', 'skill_version_id'))
            or declaration(saved) is None or declaration(saved) != declaration(version_meta)):
        raise ValueError('check_runner_trial_version_required')
    selected = TrialOptions.model_validate(options['check_runner_trial'])
    frozen = loads_json(row.get('skill_version_snapshot_json'), {})
    if frozen.get('_check_runner_contract') != declaration(saved):
        raise ValueError('清单已过期，请重新列清单' if selected.stage == 'fill' else 'check_runner_trial_version_changed')
    inputs = loads_json(row.get('inputs_json'), {})
    if (options.get('_table_object_binding') is not None or inputs.get('_table_object_binding') is not None
            or inputs.get('_table_review') is not None
            or fetch_one(conn, 'SELECT run_id FROM encounter_run_bindings WHERE run_id=%s', (run_id,))):
        raise ValueError('check_runner_trial_object_bound')
    return row, saved, selected


def resolve_trial(conn, run_id, version_meta, runtime_options):
    """Requests cannot self-assert purpose, version, actor or trial options."""
    if not isinstance(runtime_options, dict) or 'check_runner_trial' not in runtime_options:
        return None
    host = _trial_host(conn, run_id, version_meta)
    return host[2] if host is not None else None


def _trial_digest(value):
    import hashlib
    import json
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()


def _trial_material(conn, row, version, options, *, expected_hash=None):
    import hashlib
    from app.services.table_review_entry_service import file_path
    from app.services.table_prescription_material import prepare_table_prescriptions
    from app.services.check_runner.contract import declaration
    from app.services.check_runner.tools import REGISTRY
    declared = declaration(version)
    enabled = {name for check in declared['checks'] for name in check['tools']}
    definitions = [dict(tool=name, inputs=[dict(key=k, required=required) for k, _, required in REGISTRY[name].inputs])
                   for name in sorted(enabled)]
    path = file_path(conn, options.file_id, row['user_id'], bool(row.get('caller_is_admin')))
    if expected_hash is not None and hashlib.sha256(path.read_bytes()).hexdigest() != expected_hash:
        raise ValueError('清单已过期，请重新列清单')
    material = prepare_table_prescriptions(path, file_id=options.file_id,
        tool_definitions=definitions, **options.mapping.model_dump())
    return material


def _trial_projection(material):
    from copy import deepcopy
    from app.services.check_runner.model import Group, Unit
    groups, units, objects = [], [], {}
    for obj in material['objects']:
        group_id = None if any(g.get('reason') == 'group_key_missing' for g in obj['gaps']) else f'g{len(groups)+1}'
        ids = []
        for row in obj['rows']:
            unit_id = f'u{len(units)+1}'; ids.append(unit_id)
            units.append(Unit(unit_id, group_id, '；'.join(f'{k}：{v}' for k, v in row['fields'].items()),
                deepcopy(row['fields']), dict(file_id=material['file_id'], file_hash=material['file_hash'],
                                            sheet=material['sheet'], row=row['row'])))
        if group_id is not None:
            groups.append(Group(group_id, obj.get('group_key') or f'组{len(groups)+1}', tuple(ids)))
            objects[group_id] = dict(deepcopy(obj), file_id=material['file_id'], file_hash=material['file_hash'],
                sheet=material['sheet'], **({'tool_inputs': material['tool_inputs']} if 'tool_inputs' in material else {}))
    # Source order remains stable even when repeated keys are gathered into one group.
    units.sort(key=lambda unit: unit.source['row'])
    return groups, units, objects


def _trial_floor(value):
    from app.services.check_runner import report
    floors = [report.evidence_floor(obj) for obj in value['objects']]
    return dict(schema_version='evidence_floor/v1', findings=[f for floor in floors for f in floor['findings']],
                needs_manual=bool(value['coverage']['scope_pending']) or any(f['needs_manual'] for f in floors))


def validate_trial_submission(result, *, version, run_id=None, original_input=None, check_input=False):
    from app.services.common_result_exit_service import verify_submission
    from app.services.check_runner import contract, report
    trace = result.get('trace') or {}; trace = trace.get('agent_trace', trace)
    receipt = trace.get('result_submission') or {}
    expected_run = run_id if run_id is not None else receipt.get('run_id')
    if (contract.declaration(version) is None or not expected_run or not verify_submission(result,
            run_id=expected_run, version_id=version.get('skill_version_id'), original_input=original_input, check_input=check_input)):
        raise ValueError('check_runner_trial_host_submission_required')
    value = result['output_object']
    if value.get('schema_version') != 'check_runner/v1' or value.get('kind') != 'trial' or value.get('stage') not in ('list', 'fill'):
        raise ValueError('check_runner_trial_report_invalid')
    for obj in value['objects']:
        if obj['binding']['run_id'] != expected_run or obj['binding']['skill_version_id'] != version['skill_version_id']:
            raise ValueError('check_runner_trial_report_invalid')
        report.validate_report(obj, binding=obj['binding'])
        report.validate_declaration(obj, contract.declaration(version))
    if (result.get('status') == 'success' and (value['coverage']['scope_pending']
            or any(obj['completion']['technical_incomplete'] for obj in value['objects']))):
        raise ValueError('check_runner_execution_status_invalid')
    if trace.get('evidence_floor') != _trial_floor(value):
        raise ValueError('check_runner_trial_floor_invalid')
    return result


def run_trial(host_conn, *, run_id, version_meta, options: TrialOptions, emit, deps=None):
    from copy import deepcopy
    from dataclasses import asdict
    import json
    from app.core.database import fetch_one, loads_json
    from app.services.check_runner import contract, items, ledger, scope
    from app.services.check_runner.model import CheckItem, Group, Scope, ScopeDecision, Unit
    from app.services.common_result_exit_service import seal_submission
    from app.services.general_task_service import _build_system_prompt
    host = _trial_host(host_conn, run_id, version_meta)
    if host is None:
        raise ValueError('check_runner_trial_host_required')
    row, version, options = host  # Always use the persisted options and exact Version.
    deps = deps or {}
    def check():
        if deps.get('should_continue') is not None and deps['should_continue']() is False:
            from app.llm.client import LLMCallCancelled
            raise LLMCallCancelled('CANCELLED')
    check()
    declared = contract.declaration(version)
    rule_text = _build_system_prompt(version, conn=host_conn, available_tools=frozenset())
    identity = dict(file_id=options.file_id,
        mapping_hash=_trial_digest(options.mapping.model_dump()),
        scope_decl_hash=_trial_digest(dict(declaration=declared, rule_text=rule_text)))
    previous, saved = None, {}
    if options.stage == 'fill':
        previous = fetch_one(host_conn, 'SELECT * FROM general_runs WHERE run_id=%s', (options.list_run_id,))
        saved = loads_json((previous or {}).get('output_object_json'), {})
        if (not previous or previous.get('run_purpose') != 'studio_eval' or previous.get('status') != 'success'
                or any(previous.get(k) != row[k] for k in ('user_id', 'skill_id', 'skill_version_id'))
                or saved.get('kind') != 'trial' or saved.get('stage') != 'list'
                or any(saved.get('material', {}).get(k) != v for k, v in identity.items())):
            raise ValueError('清单已过期，请重新列清单')
        validate_trial_submission(dict(output_object=saved, output=previous.get('output'), trace=loads_json(previous.get('trace_json'), {})),
            version=version, run_id=options.list_run_id)
    material = _trial_material(host_conn, row, version, options, expected_hash=saved.get('material', {}).get('file_hash'))
    identity['file_hash'] = material['file_hash']
    groups, units, objects = _trial_projection(material)
    raw_units = units
    split_prepared, split_stats, warnings = {}, {}, []
    config = loads_json(version.get('skill_config') or version.get('skill_config_json'), {})
    bindings = contract.validate_tool_bindings(material.get('tool_inputs', config.get('tool_bindings', {})))
    if items.extraction(bindings)[0] is not None:
        context = dict(source_kind='general_run', source_id=run_id, general_run_id=run_id, run_id=run_id)
        item_call = deps.get('items_call') or items.model_call(host_conn, source_context=context, should_continue=deps.get('should_continue'))
        expanded_groups, expanded_units = [], [u for u in units if u.group_id is None]
        for group in groups:
            check()
            members = [u for u in raw_units if u.unit_id in group.unit_ids]
            if options.stage == 'list':
                prepared = items.prepare(group, members, bindings, call=item_call, warnings=warnings)
            else:
                # The sealed list is the reviewed snapshot: never extract again during fill.
                saved_group = next(g for g in saved['groups'] if g['group_id'] == group.group_id)
                current_group = Group(**{**saved_group, 'unit_ids': tuple(saved_group['unit_ids'])})
                current_units = [Unit(**{k: u[k] for k in ('unit_id', 'group_id', 'text', 'fields', 'source')})
                                 for u in saved['units'] if u['group_id'] == group.group_id]
                stats = saved['item_split'][group.group_id]
                resolved = items.runtime_bindings(members, bindings) if stats['accepted'] else {
                    m: {k: items.binding_column(v) for k, v in inputs.items()} for m, inputs in bindings.items()}
                prepared = current_group, current_units, resolved, stats
                if stats['reason']:
                    warnings.append(stats['reason'])
            split_prepared[group.group_id] = prepared
            split_stats[group.group_id] = prepared[3]
            expanded_groups.append(prepared[0]); expanded_units.extend(prepared[1])
        groups, units = expanded_groups, sorted(expanded_units, key=lambda u: u.source['row'])
    scopes = [Scope(**s) for s in declared['scopes']]
    checks = [CheckItem(**{k: c[k] for k in ('check_id', 'label', 'instruction', 'scope_id', 'tools', 'no_concern_requires_basis')})
              for c in declared['checks']]
    emit('check_runner_scope', 'running', '正在判断范围')
    if options.stage == 'list':
        context = dict(source_kind='general_run', source_id=run_id, general_run_id=run_id, run_id=run_id)
        call = deps.get('scope_call') or scope.model_call(host_conn, source_context=context, should_continue=deps.get('should_continue'))
        decisions = scope.resolve(units, scopes, rule_text, call=call, groups=groups)
    else:
        if saved.get('material') != identity:
            raise ValueError('清单已过期，请重新列清单')
        if [(u['unit_id'], u['source'], u['group_id']) for u in saved['units']] != [(u.unit_id, u.source, u.group_id) for u in units]:
            raise ValueError('清单已过期，请重新列清单')
        decisions = [ScopeDecision(**{k: u[k] for k in ('unit_id', 'scope_ids', 'reason_label', 'reason', 'status', 'origin')}) for u in saved['units']]
    check()
    expected = ledger.expected_cells(checks, scopes, units, groups, decisions)
    by_unit = {d.unit_id: d for d in decisions}
    reports, failed = [], False
    if options.stage == 'fill':
        selected = [g for g in groups if any(target == g.group_id or target in g.unit_ids for _, target in expected)][:options.limit]
        for group in selected:
            check()
            obj = objects[group.group_id]
            local = {f'u{i+1}': by_unit[uid] for i, uid in enumerate(group.unit_ids)}
            def saved_scope(messages, tool):
                return {'decisions': [dict(unit_id=uid, scope_ids=d.scope_ids, reason_label=d.reason_label, reason=d.reason)
                                      for uid, d in local.items() if d.status == 'decided']}
            def revalidate():
                current = _trial_material(host_conn, row, version, options, expected_hash=material['file_hash'])
                if current != material:
                    raise ValueError('清单已过期，请重新列清单')
                return deepcopy(obj)
            result = run_table_object(host_conn, run_id=run_id, version_meta=version, obj=obj,
                user_id=row['user_id'], emit=emit, deps={**deps, 'scope_call': saved_scope, 'rule_text': rule_text,
                    'is_admin': bool(row.get('caller_is_admin')), 'revalidate': revalidate,
                    '_prepared_items': split_prepared.get(group.group_id),
                    'original_input': loads_json(row.get('inputs_json'), {})})
            reports.append(result['output_object']); warnings.extend(result.get('warnings', []))
            failed = failed or result['status'] != 'success'
    value = dict(schema_version='check_runner/v1', kind='trial', stage=options.stage,
        coverage=ledger.coverage(units, groups, decisions), groups=[asdict(g) for g in groups],
        units=[dict(**asdict(u), **{k: v for k, v in asdict(by_unit[u.unit_id]).items() if k != 'unit_id'}) for u in units],
        objects=reports, material=identity, list_run_id=run_id if options.stage == 'list' else options.list_run_id)
    if split_stats:
        value['item_split'] = split_stats
    check()
    if _trial_material(host_conn, row, version, options, expected_hash=material['file_hash']) != material:
        raise ValueError('清单已过期，请重新列清单')
    result = dict(status='failed' if failed or value['coverage']['scope_pending'] else 'success',
        output_object=value, output=json.dumps(value, ensure_ascii=False), warnings=list(dict.fromkeys(warnings)),
        check_runner_report_active=True, evidence_floor_active=True, trace={'evidence_floor': _trial_floor(value)})
    result['verification_status'] = 'needs_manual' if result['trace']['evidence_floor']['needs_manual'] else 'verified'
    if result['status'] == 'failed': result['error_stage'] = 'check_runner_incomplete'
    return seal_submission(result, run_id=run_id, version=version, original_input=loads_json(row.get('inputs_json'), {}))
