"""Author choices and their binding to the existing MDA calculation adapter."""
import hashlib
import re
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from app.services import authoring_runtime_bridge as bridge
from app.services.fixed_calculation import NUMBER
from app.services.packet_fixed_calculation import ORDER_TYPES


SUPPORTED_FACTS = '所有检查仅使用已选原始医嘱、由它们算出的结果，以及计算口径明确允许使用的出院日期。'


class Choice(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}


class Match(Choice):
    name: str = Field(min_length=1, max_length=100)
    mode: Literal['contains', 'eq'] = 'contains'
    route: str = Field(default='', max_length=100)


class Include(Match):
    group: str = Field(min_length=1, max_length=100)
    form: str = Field(min_length=1, max_length=100)


class DailyDose(Choice):
    aspect: str
    unit: str = Field(min_length=1, max_length=32)
    frequencies: dict[str, str] = Field(min_length=1, max_length=30)

    @field_validator('frequencies', mode='before')
    @classmethod
    def parse_frequencies(cls, value):
        if not isinstance(value, str):
            return value  # Existing saved choices use a mapping.
        frequencies, first_line, errors = {}, {}, []
        for index, line in enumerate(value.splitlines(), 1):
            if not line.strip():
                continue
            parts = [part.strip() for part in re.split('[=＝]', line)]
            if len(parts) != 2 or not parts[0] or not NUMBER.fullmatch(parts[1]) or Decimal(parts[1]) < 0:
                errors.append(f'第 {index} 行应填写“频次=非负次数”')
                continue
            frequency, count = parts
            if frequency in first_line:
                errors.append(f'第 {index} 行与第 {first_line[frequency]} 行频次重复，请保留有效的一行')
                continue
            first_line[frequency] = index
            frequencies[frequency] = count
        if errors:
            bridge.fail('workspace_calculation_frequency_invalid', '。'.join(errors) + '。', 422)
        if not frequencies or len(frequencies) > 30:
            bridge.fail('workspace_calculation_frequency_invalid', '请填写 1 到 30 行频次，每行填写“频次=次数”。', 422)
        return frequencies


class Choices(Choice):
    source_id: str
    sample_version_id: UUID
    include: list[Include] = Field(min_length=1, max_length=40)
    exclude: list[Match] = Field(default_factory=list, max_length=40)
    comparison: list[Include] = Field(default_factory=list, max_length=40)
    comparison_aspect: str | None = None
    unmatched: Literal['exclude', 'pending']
    start: Literal['same_day', 'next_day']
    temporary: Literal['execution', 'start']
    immediate_frequency: list[str] = Field(default_factory=list, max_length=10)
    include_end: bool
    use_discharge: bool
    gap_days: int = Field(ge=0, le=366)
    same_day: Literal['count_each', 'one_per_date']
    daily_dose: DailyDose | None = None
    day_count_aspects: list[str] = Field(default_factory=list, max_length=30)


class ComparisonMaterial(Choice):
    adapter_key: Literal['record-checking']
    material_id: str
    material_revision: str
    source_revision: str | None = None
    source_kind: Literal['mda_medcase'] | None = None


class Preview(Choice):
    choices: Choices
    comparison_material: ComparisonMaterial | None = None


class Confirmation(Preview):
    preview_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    label_categories: dict[str, Literal['no_concern', 'issue', 'manual_required']]


def eligible(source):
    return (source.get('name_field') in ('drug_name', 'treatment_name')
            and source.get('source_kind', 'mda_medcase') == 'mda_medcase'
            and source.get('target_supported', True) and not source.get('raw_projection')
            and bool(source['data_types']) and set(source['data_types']) <= ORDER_TYPES)


def requested(checkpoint):
    return (checkpoint.get('declarations') or {}).get('object_unit') == 'calculation_segment'


def undelivered_background(checkpoint):
    requirement = bridge.core_answers(checkpoint)['C4']
    gaps = []
    if requirement['facts'].strip() != SUPPORTED_FACTS:
        gaps.append(dict(label='已确认使用的记录', text=requirement['facts']))
    if requirement['overview'] != 'unused':
        gaps.append(dict(label='已确认使用的概括性说明', text=requirement['limit']))
    return gaps


def require_supported_background(checkpoint):
    if gaps := undelivered_background(checkpoint):
        bridge.fail('workspace_calculation_background_unavailable',
                    '本次无法交付这些已确认的背景资料。请修改并重新确认判断所用资料。', 422, requirements=gaps)


def make_confirmation(checkpoint, caps, choices, labels):
    sources = bridge.source_map(caps)
    source = sources.get(choices.source_id)
    if not requested(checkpoint) or source is None or not eligible(source):
        bridge.fail('workspace_calculation_source_invalid', '请选择可逐行读取的院内原始医嘱。', 422)
    require_supported_background(checkpoint)
    confirmation = bridge.propose(checkpoint, caps, source_id=choices.source_id)['confirmation']
    confirmation.update(object_unit='calculation_segment', background_source_ids=[], columns=[],
                        label_categories=labels)
    confirmation['target'].update(mode='all', sample_version_ids=[str(choices.sample_version_id)])
    confirmation['calculation_plan'] = compile_choices(checkpoint, choices, source['name_field'])
    return confirmation


def compile_choices(checkpoint, choices, name_field):
    answers = bridge.core_answers(checkpoint)
    check_ids = {a['id']: bridge.stable_id('check', a['id']) for a in answers['C1']['aspects']}
    selected = set(choices.day_count_aspects)
    if choices.daily_dose:
        selected.add(choices.daily_dose.aspect)
    if choices.comparison:
        selected.add(choices.comparison_aspect)
    if not selected <= check_ids.keys() or bool(choices.comparison) != bool(choices.comparison_aspect):
        bridge.fail('workspace_calculation_check_invalid', '请选择哪些检查需要使用这项计算。', 422)
    original = checkpoint['body_text']
    quotes = checkpoint['declarations']['calculation_quotes']
    for requested, key, message in (
            (choices.daily_dose, 'dose', '请先在检查要求中确认怎么算每日剂量。'),
            (choices.comparison, 'comparison', '请先在检查要求中引用对照范围的原话。'),
            (choices.use_discharge, 'missing', '请先在检查要求中引用允许用出院日期的原话。')):
        if requested and key not in quotes:
            bridge.fail('workspace_calculation_quote_required', message, 422)
    rules = {}
    for role, quote in quotes.items():
        start = original.rfind(quote)
        if start < 0:
            bridge.fail('workspace_requirement_quote_changed', '计算口径原话已改动，请重新确认。')
        rules[role] = dict(quote=quote, source_locator=dict(path=bridge.RULES_PATH, start=start,
            end=start+len(quote), text_hash=hashlib.sha256(quote.encode()).hexdigest()))
    fields = {
        'name': dict(source_field=name_field, type='text'),
        'route': dict(source_field='route', type='text'),
        'order_kind': dict(source_field='data_source', type='text'),
        'frequency': dict(source_field='frequency', type='text'),
        'start': dict(source_field='order_start_date', type='date', role='start', calendar_day=True),
        'end': dict(source_field='order_end_date', type='date', role='end', calendar_day=True),
        'execution': dict(source_field='execution_date', type='date', role='execution', calendar_day=True),
    }
    if choices.daily_dose:
        fields.update(dose=dict(source_field='dose_number', type='decimal'),
                      unit=dict(source_field='dose_unit', type='unit'),
                      coefficient=dict(source_field='frequency', type='coefficient'))
    sources = [dict(id='orders', source_scope_ref='calculation-orders', fields=fields)]
    interval = dict(start='start', end='end', start_offset_days=int(choices.start == 'next_day'),
                    include_end=choices.include_end)
    if choices.use_discharge:
        sources.append(dict(id='endpoints', source_scope_ref='calculation-endpoint',
                            fields=dict(discharge=dict(source_field='discharge_date', type='date', role='fallback'))))
        interval['missing_end'] = dict(field='discharge', source_ref='endpoints')
    short = choices.temporary
    exceptions = [dict(when=dict(field='order_kind', op='eq', value='TEMPORARY_ORDER'),
                       interval=dict(start=short, end=short, start_offset_days=0, include_end=True))]
    if choices.immediate_frequency and choices.start == 'next_day':
        exceptions.append(dict(when=[
            dict(field='order_kind', op='eq', value='LONGTERM_ORDER'),
            dict(field='frequency', op='in', value=choices.immediate_frequency),
        ], interval=dict(interval, start_offset_days=0)))
    steps, deliveries = [], []

    def step(id, op, inputs, params, quote_roles):
        steps.append(dict(id=id, op=op, input_refs=inputs, params=params, author_rule_refs=quote_roles))

    def series(prefix, includes, unmatched, selection_rules):
        selection = []
        for index, rule in enumerate([*includes, *choices.exclude]):
            conditions = [dict(field='name', op=rule.mode, value=rule.name)]
            if rule.route:
                conditions.append(dict(field='route', op='eq', value=rule.route))
            include = index < len(includes)
            selection.append(dict(id=f'match-{index}', all_of=conditions, decision='include' if include else 'exclude',
                                  values=dict(variety=rule.group, form=rule.form) if include else {}))
        step(prefix+'-rows', 'select', ['orders'], dict(rules=selection, unmatched=unmatched), selection_rules)
        step(prefix+'-days', 'expand_interval', [prefix+'-rows', *(['endpoints'] if choices.use_discharge else [])],
             dict(interval, exceptions=exceptions), ['time', *(['missing'] if 'missing' in rules else [])])
        step(prefix, 'group_segments', [prefix+'-days'], dict(group_by=['variety', 'form'],
             same_day=choices.same_day, allowed_gap_days=choices.gap_days), ['group'])

    series('segments', choices.include, choices.unmatched, ['scope'])
    deliveries.append(dict(step_id='segments', projection='segments', check_ids=list(check_ids.values()),
                           object_source=True))
    if choices.comparison:
        series('comparison', choices.comparison, 'exclude', ['scope', 'comparison'])
        deliveries.append(dict(step_id='comparison', projection='segments',
                               check_ids=[check_ids[choices.comparison_aspect]]))
    if choices.day_count_aspects:
        step('days-count', 'sum_compare', ['segments'], dict(items=[
            dict(id='days', input_ref='segments', op='count_dates')]), ['group'])
        deliveries.append(dict(step_id='days-count', projection='summary',
                               check_ids=[check_ids[key] for key in choices.day_count_aspects]))
    if dose := choices.daily_dose:
        step('dose-by-day', 'sum_compare', ['segments'], dict(items=[dict(id='dose', input_ref='segments',
             op='sum_daily', value_field='dose', unit_field='unit', unit=dose.unit,
             coefficient_field='coefficient', coefficients=dose.frequencies)]), ['dose'])
        deliveries.append(dict(step_id='dose-by-day', projection='summary', check_ids=[check_ids[dose.aspect]]))
    from app.services.fixed_calculation import CalculationPlan
    from pydantic import ValidationError
    try:
        return CalculationPlan.model_validate(dict(schema_version='fixed_calculation/v1', confirmed=True,
            sources=sources, author_rules=rules, steps=steps, deliveries=deliveries)).model_dump(mode='json')
    except ValidationError:
        bridge.fail('workspace_calculation_options_invalid', '有些计算选择无法组合，请核对范围、频次和分段设置。', 422)


def source_scope(source, *, label, locator):
    return dict(id=label, record_source='source_rows', data_types=source,
                unresolved_policy='retain_as_unknown', member_identity_fields=['detail_id'],
                association_fields=['detail_id'], source_locator=locator)



def material_preview(conn, checkpoint, caps, confirmation, *, material=None, user_id, is_admin):
    from app.services import patient_record_access as access, patient_record_run_context as contexts
    from app.services.patient_record_runtime_source import snapshot_material
    from app.services.patient_record_snapshots import enumerate_source_rows, validate_bridge_source_scope
    from app.services.packet_fixed_calculation import prepare

    source = bridge.source_map(caps)[confirmation['target']['source_id']]
    compiled = bridge.compile_bridge(checkpoint, confirmation, caps, name=checkpoint['body']['purpose'],
                                     reference_scopes=None)
    spec = compiled['candidate']['skill_spec']
    result = spec['output_schema']['result_contract']
    version_id = material['material_revision'] if material else confirmation['target']['sample_version_ids'][0]
    user = contexts.load_user(conn, user_id)
    encounter_id = (material['material_id'] if material else
                    access.version(conn, version_id, user, lock=True, shared_lock=True)['encounter_id'])
    version, parse = contexts.authorized_version(conn, encounter_id, version_id, user, lock=True)
    if version['source_kind'] != 'mda_medcase' or not eligible(source):
        bridge.fail('workspace_calculation_source_invalid', '请选择可逐行读取的院内原始医嘱。', 422)
    binding = dict(adapter_key='record-checking', material_id=str(encounter_id),
                   material_revision=str(version_id), source_revision=str(parse['parse_run_id']),
                   source_kind=version['source_kind'])
    if material is not None and binding != material:
        bridge.fail('workspace_calculation_preview_changed', '对照病历或解析版本已经变化，请重新试算。')
    snapshot, directory = snapshot_material(conn, version)
    validate_bridge_source_scope(snapshot, version)
    rows = enumerate_source_rows(snapshot, directory, result['source_rows'])
    if not rows['complete']:
        bridge.fail('bridge_source_incomplete', '原始记录尚未完整读取，请核对材料。')
    fixed = prepare(rows, snapshot, dict(fact_preparation=spec['material_plan']['fact_preparation'],
        source_rows=result['source_rows'], checks=result['checks'], run_id=None, skill_id=None,
        skill_version_id=None), lambda: None)
    return dict(binding=binding, identity=rows['identity'], fixed=fixed)


def compare_segments(before, after):
    """Compare through stable members and shared days, within one material."""
    groups = [{item['unit_id']: item for item in side} for side in (before, after)]
    calculations = [{uid: item['reader_parts']['calculation'] for uid, item in group.items()
                     if (item.get('reader_parts') or {}).get('calculation')} for group in groups]
    materials = [{value['material'] for value in side.values()} for side in calculations]
    if all(materials) and materials[0] != materials[1]:
        return [dict(key='calculation-materials', rows=[dict(before=list(groups[0]), after=list(groups[1]),
                     changed=True, relation='different_material')])]

    parents = {(side, uid): (side, uid) for side, group in enumerate(groups) for uid in group}

    def root(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    def join(left, right):
        parents[root((1, right))] = root((0, left))

    for uid in groups[0].keys() & groups[1].keys():
        join(uid, uid)
    indexed = {}
    for uid, item in calculations[1].items():
        for output in item['outputs']:
            for member in item['members']:
                key = (item['check_id'], output['step_id'], member)
                indexed.setdefault(key, set()).add(uid)
    for uid, item in calculations[0].items():
        dates = item['dates']
        for output in item['outputs']:
            for member in item['members']:
                for candidate in sorted(indexed.get((item['check_id'], output['step_id'], member), ())):
                    other = calculations[1][candidate]['dates']
                    if dates is None or other is None or set(dates).intersection(other):
                        join(uid, candidate)
    components = {}
    for side, uid in parents:
        components.setdefault(root((side, uid)), [[], []])[side].append(uid)
    rows = []
    for left, right in components.values():
        if len(left) == len(right) == 1:
            old, new = groups[0][left[0]], groups[1][right[0]]
            if old['reader_parts'] == new['reader_parts'] and old['source_ids'] == new['source_ids']:
                continue
        unknown = any(calculations[side].get(uid, {}).get('dates') is None
                      for side, ids in enumerate((left, right)) for uid in ids if uid in calculations[side])
        rows.append(dict(before=left, after=right, changed=True, dates_unknown=unknown))
    return [dict(key='calculation-segments', rows=rows)]
