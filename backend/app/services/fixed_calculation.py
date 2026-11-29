"""Closed, source-bound calculation steps over frozen, authorized row sets."""
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
import re
from typing import Annotated, Literal, NamedTuple

from pydantic import Field, model_validator

from app.services.per_check_packet_contract import ContentModel, RuleLocator, digest

VERSION = 'fixed_calculation/v1'
RECEIPT_VERSION = 'calculation_receipt/v1'
MAX_DAYS_PER_ROW = 3660
MAX_DAYS_PER_RUN = 50000
DATE_COUNT_UNIT = '天'
Identifier = Annotated[str, Field(pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.:-]{0,95}$')]
LiteralValue = str | int | bool
DateRole = Literal['start', 'end', 'execution', 'fallback']
DATE = re.compile(
    r'([0-9]{4})([-./])([0-9]{2})\2([0-9]{2})(?:[ T]([0-9]{2}):([0-9]{2})(?::([0-9]{2}))?)?'
)
NUMBER = re.compile(r'[+-]?[0-9]{1,64}(?:\.[0-9]{1,32})?')


class FieldSlot(ContentModel):
    source_field: str = Field(min_length=1, max_length=128)
    type: Literal['text', 'date', 'decimal', 'unit', 'coefficient']
    role: DateRole | None = None
    calendar_day: bool = False

    @model_validator(mode='after')
    def date_role(self):
        if (self.type == 'date') != (self.role is not None) or self.calendar_day and self.type != 'date':
            raise ValueError('fixed_calculation_date_role_invalid')
        return self


class SourceSlot(ContentModel):
    id: Identifier
    source_scope_ref: Identifier
    fields: dict[Identifier, FieldSlot] = Field(min_length=1, max_length=64)


class AuthorRule(ContentModel):
    quote: str = Field(min_length=1, max_length=1000)
    source_locator: RuleLocator

    @model_validator(mode='after')
    def literal(self):
        locator = self.source_locator
        if locator.end - locator.start != len(self.quote) or sha256(self.quote.encode()).hexdigest() != locator.text_hash:
            raise ValueError('fixed_calculation_author_quote_mismatch')
        return self


class Condition(ContentModel):
    field: Identifier
    op: Literal['eq', 'in', 'contains']
    value: LiteralValue | list[LiteralValue]

    @model_validator(mode='after')
    def operands(self):
        if self.op == 'in':
            if not isinstance(self.value, list) or not self.value or len(self.value) > 128:
                raise ValueError('fixed_calculation_condition_invalid')
        elif isinstance(self.value, list) or self.op == 'contains' and (
                not isinstance(self.value, str) or not self.value.strip()):
            raise ValueError('fixed_calculation_condition_invalid')
        return self


class SelectionRule(ContentModel):
    id: Identifier
    all_of: list[Condition] = Field(min_length=1, max_length=2)
    decision: Literal['include', 'exclude']
    values: dict[Identifier, LiteralValue] = Field(default_factory=dict)

    @model_validator(mode='after')
    def field_group(self):
        if (len({term.field for term in self.all_of}) != len(self.all_of)
                or self.decision == 'exclude' and self.values):
            raise ValueError('fixed_calculation_rule_invalid')
        return self


class SelectParams(ContentModel):
    rules: list[SelectionRule] = Field(min_length=1, max_length=128)
    unmatched: Literal['exclude', 'pending']
    equivalences: dict[Identifier, dict[str, str]] = Field(default_factory=dict)
    variant_hints: dict[Identifier, dict[str, str]] = Field(default_factory=dict)


class Fallback(ContentModel):
    field: Identifier
    source_ref: Identifier | None = None
    when: Condition | None = None


class Interval(ContentModel):
    start: Identifier
    end: Identifier
    start_offset_days: int = Field(ge=-MAX_DAYS_PER_ROW, le=MAX_DAYS_PER_ROW)
    include_end: bool
    missing_end: Fallback | None = None


class IntervalException(ContentModel):
    when: Condition | Annotated[list[Condition], Field(min_length=2, max_length=12)]
    interval: Interval

    @property
    def conditions(self):
        return self.when if isinstance(self.when, list) else [self.when]


class ExpandParams(Interval):
    exceptions: list[IntervalException] = Field(default_factory=list, max_length=32)


class SegmentParams(ContentModel):
    group_by: list[Identifier] = Field(min_length=1, max_length=12)
    same_day: Literal['count_each', 'one_per_date']
    allowed_gap_days: int = Field(default=0, ge=0, le=MAX_DAYS_PER_ROW)


class Aggregate(ContentModel):
    id: Identifier
    input_ref: Identifier
    op: Literal['sum', 'sum_daily', 'count_dates']
    value_field: Identifier | None = None
    unit_field: Identifier | None = None
    unit: str | None = Field(default=None, min_length=1, max_length=64)
    coefficient_field: Identifier | None = None
    coefficients: dict[str, str] = Field(default_factory=dict)
    count_zero: bool = False

    @model_validator(mode='after')
    def operands(self):
        if self.op == 'count_dates':
            if (self.unit not in (None, DATE_COUNT_UNIT)
                    or any((self.value_field, self.unit_field, self.coefficient_field, self.coefficients))):
                raise ValueError('fixed_calculation_aggregate_invalid')
        elif not self.value_field or not self.unit or not self.unit_field:
            raise ValueError('fixed_calculation_aggregate_invalid')
        if self.op == 'sum_daily':
            if self.coefficient_field is None or any(_number(v) < 0 for v in self.coefficients.values()):
                raise ValueError('fixed_calculation_coefficient_invalid')
        elif self.coefficient_field or self.coefficients:
            raise ValueError('fixed_calculation_coefficient_invalid')
        return self


class Comparison(ContentModel):
    id: Identifier
    left: Identifier
    right: Identifier


class SumParams(ContentModel):
    group_by: list[Identifier] = Field(default_factory=list, max_length=12)
    items: list[Aggregate] = Field(min_length=1, max_length=32)
    compare: list[Comparison] = Field(default_factory=list, max_length=32)


class Step(ContentModel):
    id: Identifier
    op: Literal['select', 'expand_interval', 'group_segments', 'sum_compare']
    input_refs: list[Identifier] = Field(min_length=1, max_length=32)
    author_rule_refs: list[Identifier] = Field(min_length=1, max_length=32)


class SelectStep(Step):
    op: Literal['select']
    params: SelectParams


class ExpandStep(Step):
    op: Literal['expand_interval']
    params: ExpandParams


class SegmentStep(Step):
    op: Literal['group_segments']
    params: SegmentParams


class SumStep(Step):
    op: Literal['sum_compare']
    params: SumParams


class Delivery(ContentModel):
    step_id: Identifier
    projection: Literal['rows', 'days', 'segments', 'summary']
    check_ids: list[Identifier] = Field(min_length=1, max_length=64)
    object_source: bool = False


class CalculationPlan(ContentModel):
    schema_version: Literal['fixed_calculation/v1']
    confirmed: Literal[True]
    sources: list[SourceSlot] = Field(min_length=1, max_length=16)
    author_rules: dict[Identifier, AuthorRule] = Field(min_length=1, max_length=64)
    steps: list[Annotated[SelectStep | ExpandStep | SegmentStep | SumStep, Field(discriminator='op')]] = Field(
        min_length=1, max_length=48)
    deliveries: list[Delivery] = Field(min_length=1, max_length=48)

    @model_validator(mode='after')
    def graph(self):
        shapes = {source.id: ('rows', source.fields) for source in self.sources}
        if len(shapes) != len(self.sources):
            raise ValueError('fixed_calculation_duplicate_source')
        source_ids = set(shapes)
        multi_item_summaries = set()
        for step in self.steps:
            if (step.id in shapes or not set(step.input_refs) <= set(shapes)
                    or not set(step.author_rule_refs) <= set(self.author_rules)
                    or len(set(step.input_refs)) != len(step.input_refs)
                    or len(set(step.author_rule_refs)) != len(step.author_rule_refs)):
                raise ValueError('fixed_calculation_step_binding_invalid')
            shapes[step.id] = _validate_step(step, shapes, source_ids)
            if isinstance(step, SumStep) and len(step.params.items) > 1:
                multi_item_summaries.add(step.id)
        outputs = set(shapes) - source_ids
        if (len({item.step_id for item in self.deliveries}) != len(self.deliveries)
                or sum(item.object_source for item in self.deliveries) > 1
                or any(item.step_id not in outputs or shapes[item.step_id][0] != item.projection
                       or item.object_source and item.projection != 'segments'
                       or item.step_id in multi_item_summaries and len(item.check_ids) > 1
                       or len(set(item.check_ids)) != len(item.check_ids) for item in self.deliveries)):
            raise ValueError('fixed_calculation_delivery_binding_invalid')
        return self


def _fields(fields, names, types):
    if any(name not in fields or fields[name].type not in types for name in names):
        raise ValueError('fixed_calculation_field_binding_invalid')


def _validate_step(step, shapes, source_ids):
    params = step.params
    kind, fields = shapes[step.input_refs[0]][:2]
    targets = {'select': ('rows', 'rows'), 'expand_interval': ('rows', 'days'),
               'group_segments': ('days', 'segments')}
    if step.op in targets:
        expected, output = targets[step.op]
        if kind != expected or step.op != 'expand_interval' and len(step.input_refs) != 1:
            raise ValueError('fixed_calculation_input_type_invalid')
    if isinstance(params, SelectParams):
        if len({rule.id for rule in params.rules}) != len(params.rules):
            raise ValueError('fixed_calculation_duplicate_rule')
        _fields(fields, [term.field for rule in params.rules for term in rule.all_of], {'text'})
        _fields(fields, [*params.equivalences, *params.variant_hints], {'text'})
        if any(not k or not v for table in [*params.equivalences.values(), *params.variant_hints.values()]
               for k, v in table.items()):
            raise ValueError('fixed_calculation_equivalence_invalid')
        derived = {name: FieldSlot(source_field=name, type='text')
                   for rule in params.rules for name in rule.values}
        if set(derived) & set(fields):
            raise ValueError('fixed_calculation_derived_field_conflict')
        return output, {**fields, **derived}
    if isinstance(params, ExpandParams):
        _fields(fields, [term.field for rule in params.exceptions for term in rule.conditions], {'text'})
        alternatives = set()
        for interval in [params, *(rule.interval for rule in params.exceptions)]:
            _fields(fields, (interval.start, interval.end), {'date'})
            start, end = fields[interval.start].role, fields[interval.end].role
            if not (interval.start == interval.end and start in ('start', 'execution')
                    or start == 'start' and end == 'end'):
                raise ValueError('fixed_calculation_date_role_invalid')
            fallback = interval.missing_end
            if fallback is not None:
                if fallback.source_ref is not None and fallback.source_ref not in source_ids:
                    raise ValueError('fixed_calculation_fallback_binding_invalid')
                if fallback.source_ref:
                    alternatives.add(fallback.source_ref)
                route = shapes[fallback.source_ref][1] if fallback.source_ref else fields
                _fields(route, [fallback.field], {'date'})
                if route[fallback.field].role != 'fallback':
                    raise ValueError('fixed_calculation_date_role_invalid')
                if fallback.when:
                    _fields(fields, [fallback.when.field], {'text'})
        if alternatives != set(step.input_refs[1:]):
            raise ValueError('fixed_calculation_fallback_binding_invalid')
        return output, fields
    if isinstance(params, SegmentParams):
        _fields(fields, params.group_by, {'text'})
        if len(set(params.group_by)) != len(params.group_by):
            raise ValueError('fixed_calculation_duplicate_group_field')
        return output, fields, params.group_by
    return _validate_summary(params, shapes, step.input_refs)


def _summary_grain(item, shapes):
    # Segment identities belong to the exact segmentation step. Group-only
    # inputs have no segment identity that can be joined to them.
    return item.input_ref if shapes[item.input_ref][0] == 'segments' else None


def _validate_summary(params, shapes, refs):
    items = {item.id: item for item in params.items}
    if (len(set(params.group_by)) != len(params.group_by) or len(items) != len(params.items)
            or set(items) & {compare.id for compare in params.compare}
            or len({compare.id for compare in params.compare}) != len(params.compare)
            or {item.input_ref for item in items.values()} != set(refs)):
        raise ValueError('fixed_calculation_summary_binding_invalid')
    for item in items.values():
        kind, fields = shapes[item.input_ref][:2]
        allowed = ('rows',) if item.op == 'sum' else ('days', 'segments')
        if kind not in allowed:
            raise ValueError('fixed_calculation_input_type_invalid')
        _fields(fields, params.group_by, {'text'})
        if kind == 'segments' and not set(params.group_by) <= set(shapes[item.input_ref][2]):
            raise ValueError('fixed_calculation_segment_group_invalid')
        if item.value_field:
            _fields(fields, [item.value_field], {'decimal'})
            _fields(fields, [item.unit_field], {'unit'})
        if item.coefficient_field:
            _fields(fields, [item.coefficient_field], {'coefficient'})
    for compare in params.compare:
        if compare.left not in items or compare.right not in items:
            raise ValueError('fixed_calculation_summary_binding_invalid')
        left, right = items[compare.left], items[compare.right]
        date_count = left.op == 'count_dates'
        if date_count != (right.op == 'count_dates') or not date_count and left.unit != right.unit:
            raise ValueError('fixed_calculation_comparison_unit_invalid')
        if _summary_grain(left, shapes) != _summary_grain(right, shapes):
            raise ValueError('fixed_calculation_comparison_grain_invalid')
    return 'summary', {}


class FrozenField(ContentModel):
    """A located literal, or an unlocated value used only to detect presence."""
    value: str | int | bool | None = None
    locations: list[dict] = Field(default_factory=list)


class FrozenRow(ContentModel):
    row_id: str = Field(min_length=1)
    fields: dict[Identifier, FrozenField]


class FrozenSource(ContentModel):
    """The adapter binds material identity and version independently of the row scope."""

    version: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    material_id: str | None = Field(default=None, min_length=1)
    complete: bool
    gaps: list[str] = Field(default_factory=list)
    rows: list[FrozenRow]


class Execution(NamedTuple):
    outputs: dict
    issues: list
    receipt: dict


def _number(value):
    # Bounded lexemes keep operations exact within the private decimal context
    # and prevent tiny exponent inputs from creating enormous serialized values.
    if type(value) not in (str, int) or not NUMBER.fullmatch(str(value)):
        raise ValueError('fixed_calculation_numeric_literal_invalid')
    from app.services.packet_fact_preparation import numeric
    return numeric(value)


def _decimal(value):
    return format(value.normalize(), 'f') if value else '0'


def _calendar(value, slot):
    match = DATE.fullmatch(value) if isinstance(value, str) else None
    if match is None or match[5] is not None and not slot.calendar_day:
        return None
    parts = [int(match[i] or 0) for i in (1, 3, 4, 5, 6, 7)]
    try:
        return datetime(*parts).date()
    except ValueError:
        return None


def _witnesses(*groups):
    found = {digest(ref): ref for group in groups for ref in group}
    return [found[key] for key in sorted(found)]


def _rows(*groups):
    return sorted({rid for group in groups for rid in group})


def _take(row, field):
    return row['values'].get(field), row['field_evidence'].get(field, [])


def _condition(row, term, aliases=None):
    value, evidence = _take(row, term.field)
    if value is None or value == '':
        return None, evidence
    if aliases and isinstance(value, str):
        value = aliases[value] if value in aliases else ''.join(aliases.get(char, char) for char in value)
    if term.op == 'contains':
        return isinstance(value, str) and term.value in value, evidence
    values = term.value if term.op == 'in' else [term.value]
    return any(type(value) is type(literal) and value == literal for literal in values), evidence


def _match(row, conditions, tables):
    checks = [_condition(row, term, tables.get(term.field)) for term in conditions]
    flags = [value for value, _ in checks]
    matched = False if False in flags else None if None in flags else True
    return matched, _witnesses(*(evidence for _, evidence in checks))


def _issue(code, row, **values):
    return {'code': code, 'row_ids': row['row_ids'], **values}


def _select(rows, params, checkpoint):
    selected, decisions, issues = [], [], []
    hints = {**params.equivalences,
             **{key: {**table, **params.equivalences.get(key, {})} for key, table in params.variant_hints.items()}}
    for row in rows:
        checkpoint()
        tests = [(rule, *_match(row, rule.all_of, params.equivalences)) for rule in params.rules]
        matched = [rule for rule, state, _ in tests if state is True]
        classifications = {digest([rule.decision, rule.values]) for rule in matched}
        unknown = any(state is None and digest([rule.decision, rule.values]) not in classifications
                      for rule, state, _ in tests)
        evidence = _witnesses(*(refs for _, _, refs in tests))
        variant = (not matched and bool(params.variant_hints)
                   and any(_match(row, rule.all_of, hints)[0] is True for rule in params.rules))
        if len(classifications) > 1:
            reason = 'conflicting_selection_rules'
        elif unknown:
            reason = 'selection_field_missing'
        elif variant:
            reason = 'unconfirmed_equivalence'
        elif not matched and params.unmatched == 'pending':
            reason = 'unconfirmed_scope'
        else:
            reason = None
        decision = 'pending' if reason else matched[0].decision if matched else 'exclude'
        decisions.append(dict(row_id=row['row_id'], decision=decision,
                              matched_rules=[rule.id for rule in matched], evidence=evidence))
        if decision == 'exclude':
            continue
        gaps = list(row['gaps'])
        if reason:
            gaps.append(_issue(reason, row))
            issues.append(gaps[-1])
        derived = matched[0].values if decision == 'include' else {}
        selected.append(dict(row, status=decision, values={**row['values'], **derived}, gaps=gaps,
                             evidence=_witnesses(row['evidence'], evidence),
                             field_evidence={**row['field_evidence'], **{key: evidence for key in derived}}))
    return selected, decisions, issues


def _fallback(row, rule, slots, frozen, compiled, checkpoint):
    if rule.when:
        enabled, condition_evidence = _condition(row, rule.when)
        if enabled is not True:
            return None, condition_evidence, [] if enabled is False else [_issue('fallback_condition_unknown', row)]
    else:
        condition_evidence = []
    if not rule.source_ref:
        value, evidence = _take(row, rule.field)
        return _calendar(value, slots[rule.field]), _witnesses(condition_evidence, evidence), []
    source, fields = frozen[rule.source_ref]
    primary, _ = frozen[row['source_id']]
    if primary.material_id is None or (primary.material_id, primary.version) != (source.material_id, source.version):
        return None, condition_evidence, [_issue('fallback_source_identity_mismatch', row, source_ref=rule.source_ref)]
    candidates = []
    for alternative in compiled[rule.source_ref]:
        checkpoint()
        value, refs = _take(alternative, rule.field)
        candidates.append((_calendar(value, fields[rule.field]), refs))
    values = {value for value, _ in candidates}
    evidence = _witnesses(condition_evidence, *(refs for _, refs in candidates))
    if not source.complete or source.gaps or len(values) != 1 or None in values:
        return None, evidence, [_issue('fallback_source_not_unique', row, source_ref=rule.source_ref)]
    return values.pop(), evidence, []


def _expand(rows, params, slots, frozen, compiled, remaining, checkpoint):
    expanded, issues = [], []
    for row in rows:
        checkpoint()
        gaps = list(row['gaps'])
        evidence = row['evidence']
        interval = params
        if not gaps:
            matches = []
            can_resolve = True
            for exception in params.exceptions:
                result, refs = _match(row, exception.conditions, {})
                evidence = _witnesses(evidence, refs)
                can_resolve &= result is not None
                if result is True:
                    matches.append(exception.interval)
            if not can_resolve or len({digest(item.model_dump()) for item in matches}) > 1:
                gaps.append(_issue('interval_exception_unresolved', row))
            elif matches:
                interval = matches[0]
        dates = None
        if not gaps:
            start_value, start_evidence = _take(row, interval.start)
            end_value, end_evidence = _take(row, interval.end)
            first = _calendar(start_value, slots[interval.start])
            last = _calendar(end_value, slots[interval.end])
            evidence = _witnesses(evidence, start_evidence, end_evidence)
            if (end_value in (None, '') and interval.end not in row['unverified_fields']
                    and interval.missing_end is not None):
                last, refs, extra_gaps = _fallback(row, interval.missing_end, slots, frozen, compiled, checkpoint)
                evidence = _witnesses(evidence, refs)
                gaps.extend(extra_gaps)
            if first is None:
                gaps.append(_issue('start_date_invalid', row, field=interval.start))
            if last is None:
                gaps.append(_issue('end_date_invalid', row, field=interval.end))
            if first is not None and last is not None:
                if last < first:
                    gaps.append(_issue('reversed_interval', row))
                else:
                    try:
                        shifted = first + timedelta(days=interval.start_offset_days)
                        count = max(0, (last - shifted).days + int(interval.include_end))
                        if count > min(MAX_DAYS_PER_ROW, remaining):
                            gaps.append(_issue('calendar_capacity_exceeded', row))
                        else:
                            dates = [(shifted + timedelta(days=offset)).isoformat() for offset in range(count)]
                            remaining -= count
                    except OverflowError:
                        gaps.append(_issue('calendar_offset_out_of_bounds', row))
        issues.extend(gap for gap in gaps if gap not in row['gaps'])
        expanded.append(dict(row, dates=dates, row_ids=_rows(row['row_ids'], [ref['row_id'] for ref in evidence]),
                             evidence=evidence, gaps=gaps))
    return expanded, issues, remaining


def _group(row, names):
    return {name: row['values'].get(name) for name in names}


def _group_evidence(row, names):
    return _witnesses(row['evidence'], *(_take(row, name)[1] for name in names))


def _day_gap(previous, following, reason):
    previous, following = map(date.fromisoformat, (previous, following))
    return dict(reason=reason, start=(previous + timedelta(days=1)).isoformat(),
                end=(following - timedelta(days=1)).isoformat(), days=(following - previous).days - 1)


def _segment(groups, params, checkpoint):
    sections, outputs, issues = defaultdict(lambda: defaultdict(list)), [], []
    for row in groups:
        checkpoint()
        group = _group(row, params.group_by)
        evidence = _group_evidence(row, params.group_by)
        gaps = list(row['gaps'])
        if any(v is None or v == '' for v in group.values()):
            if not gaps:
                gaps.append(_issue('group_field_missing', row))
                issues.append(gaps[-1])
        if gaps or not row['dates']:
            outputs.append(dict(group=group, dates=None if gaps else [], daily_members={},
                                member_ids=[row['row_id']], row_ids=row['row_ids'], gaps=gaps, evidence=evidence))
            continue
        key = digest(group)
        for day in row['dates']:
            sections[key][day].append(dict(row, evidence=evidence, group=group))
    for by_day in sections.values():
        spans = []
        for day in sorted(by_day):
            checkpoint()
            if not spans or (date.fromisoformat(day) - date.fromisoformat(spans[-1][-1])).days > params.allowed_gap_days + 1:
                spans.append([])
            spans[-1].append(day)
        for index, days in enumerate(spans):
            daily = {day: _rows([row['row_id'] for row in by_day[day]]) for day in days}
            members = {row['row_id']: row for day in days for row in by_day[day]}
            counts = {day: len(daily[day]) if params.same_day == 'count_each' else 1 for day in days}
            gaps = [_day_gap(before, after, 'allowed_gap') for before, after in zip(days, days[1:])
                    if (date.fromisoformat(after) - date.fromisoformat(before)).days > 1]
            if index + 1 < len(spans):
                gaps.append(_day_gap(days[-1], spans[index + 1][0], 'segment_break'))
            outputs.append(dict(group=by_day[days[0]][0]['group'], start=days[0], end=days[-1], dates=days,
                                daily_members=daily, member_ids=sorted(members), occurrences_by_date=counts,
                                occurrences=sum(counts.values()), row_ids=_rows(*(row['row_ids'] for row in members.values())),
                                gaps=[], discontinuities=gaps,
                                evidence=_witnesses(*(row['evidence'] for row in members.values()))))
    return outputs, issues


def _aggregate(item, occurrences, *, complete, checkpoint):
    uses_dates = item.op != 'sum'
    dates, amount, gaps, by_day = set(), Decimal(0), [], defaultdict(Decimal)
    row_ids = _rows(*(row['row_ids'] for row, _ in occurrences))
    evidence = []
    for row, days in occurrences:
        checkpoint()
        evidence.extend(row['evidence'])
        if row['gaps']:
            gaps.append(_issue('aggregate_dependency_incomplete', row, item_id=item.id))
            continue
        if uses_dates:
            dates.update(days)
        if item.op == 'count_dates':
            continue
        value, refs = _take(row, item.value_field)
        unit, unit_refs = _take(row, item.unit_field)
        evidence.extend([*refs, *unit_refs])
        verified = True
        if unit != item.unit:
            gaps.append(_issue('unit_missing_or_mismatched', row, item_id=item.id, field=item.unit_field))
            verified = False
        try:
            number = _number(value)
        except ValueError:
            gaps.append(_issue('number_missing_or_invalid', row, item_id=item.id, field=item.value_field))
            verified = False
        if item.op == 'sum_daily':
            coefficient, refs = _take(row, item.coefficient_field)
            evidence.extend(refs)
            try:
                factor = _number(item.coefficients.get(coefficient) if item.coefficients else coefficient)
                if factor < 0:
                    raise ValueError('negative_coefficient')
            except ValueError:
                gaps.append(_issue('coefficient_missing_or_invalid', row, item_id=item.id, field=item.coefficient_field))
                verified = False
            if verified:
                for day in days:
                    by_day[day] += number * factor
        elif verified:
            amount += number
    empty = not (dates if uses_dates else occurrences)
    if not complete or empty and not item.count_zero:
        gaps.append(dict(code='aggregate_scope_incomplete', item_id=item.id, row_ids=row_ids))
    result = dict(row_ids=row_ids, evidence=_witnesses(evidence), gaps=gaps)
    result['unit'] = DATE_COUNT_UNIT if item.op == 'count_dates' else item.unit
    if not gaps:
        if item.op == 'sum_daily':
            result['by_day'] = {day: _decimal(by_day[day]) for day in sorted(by_day)}
            amount = sum(by_day.values(), Decimal(0))
        elif item.op == 'count_dates':
            amount = Decimal(len(dates))
        result['value'] = _decimal(amount)
    return result


def _sum_compare(params, outputs, contexts, member_indexes, complete, checkpoint):
    buckets = defaultdict(lambda: defaultdict(list))
    keys, items_by_grain = {}, defaultdict(list)
    populated_grains = set()
    for item in params.items:
        grain = _summary_grain(item, contexts)
        items_by_grain[grain].append(item)
        group_fields = contexts[grain][2] if grain is not None else params.group_by
        for entry in outputs[item.input_ref]:
            checkpoint()
            segment_key = None
            if grain is not None:
                row_by_id = member_indexes[grain]
                days_by_member = defaultdict(list)
                for day, members in entry['daily_members'].items():
                    for rid in members:
                        days_by_member[rid].append(day)
                members = [(dict(row_by_id[rid], gaps=entry['gaps']), days_by_member[rid])
                           for rid in entry['member_ids']]
                group = {name: entry['group'][name] for name in params.group_by}
                segment_key = entry['output_id']
            else:
                members = [(entry, entry.get('dates'))]
                group = _group(entry, params.group_by)
            if any(value is None or value == '' for value in group.values()):
                segment_key = segment_key or digest(entry['row_ids'])
                members = [(dict(row, gaps=[*row['gaps'], _issue('group_field_missing', row)]), days)
                           for row, days in members]
            key = (grain, digest([group, segment_key]))
            keys.setdefault(key, (group, segment_key))
            populated_grains.add(grain)
            buckets[key][item.id].extend((dict(row, evidence=_group_evidence(row, group_fields)), days)
                                         for row, days in members)
        if grain is None and not params.group_by:
            keys.setdefault((grain, digest([{}, None])), ({}, None))
            populated_grains.add(grain)
    for grain, items in items_by_grain.items():
        if grain not in populated_grains and any(not complete[item.input_ref] for item in items):
            # Unknown coverage has no verified group or segment to name.
            keys[(grain, digest([{}, None]))] = ({}, None)
    results = []
    for key, (group, segment_key) in keys.items():
        checkpoint()
        grain, _ = key
        items = {item.id: _aggregate(item, buckets[key][item.id],
                                    complete=complete[item.input_ref], checkpoint=checkpoint)
                 for item in items_by_grain[grain]}
        comparisons = {}
        for spec in params.compare:
            if spec.left not in items:
                continue
            left, right = items[spec.left], items[spec.right]
            refs = _rows(left['row_ids'], right['row_ids'])
            comparison = dict(row_ids=refs, evidence=_witnesses(left['evidence'], right['evidence']), gaps=[])
            if 'value' in left and 'value' in right:
                delta = Decimal(left['value']) - Decimal(right['value'])
                comparison.update(difference=_decimal(delta), relation='gt' if delta > 0 else 'lt' if delta < 0 else 'eq')
            else:
                comparison['gaps'].append(dict(code='comparison_dependency_incomplete', comparison_id=spec.id, row_ids=refs))
            comparisons[spec.id] = comparison
        values = [*items.values(), *comparisons.values()]
        result = dict(group=group, items=items, comparisons=comparisons,
                      row_ids=_rows(*(value['row_ids'] for value in values)),
                      evidence=_witnesses(*(value['evidence'] for value in values)),
                      gaps=[gap for value in values for gap in value['gaps']])
        if segment_key is not None:
            result['segment_output_id'] = segment_key
        if grain is None:
            # Dependency rows include witnesses such as fallback dates. Only
            # operands identify the members whose quantities or days were summed.
            member_days = defaultdict(set)
            for occurrences in buckets[key].values():
                for row, days in occurrences:
                    member_days[row['row_id']].update(days or ())
            result['member_ids'] = sorted(member_days)
            result['daily_members'] = {}
            for member, days in member_days.items():
                for day in sorted(days):
                    result['daily_members'].setdefault(day, []).append(member)
        results.append(result)
    return results


def _compile_inputs(plan, sources, checkpoint):
    if set(s.id for s in plan.sources) != set(sources):
        raise ValueError('fixed_calculation_source_binding_invalid')
    outputs, frozen, complete = {}, {}, {}
    for slot in plan.sources:
        source = FrozenSource.model_validate(sources[slot.id])
        complete[slot.id] = source.complete and not source.gaps
        rows = {}
        for row in sorted(source.rows, key=lambda item: item.row_id):
            checkpoint()
            if not set(row.fields) <= set(slot.fields):
                raise ValueError('fixed_calculation_source_field_invalid')
            values, field_evidence, unverified_fields = {}, {}, []
            for alias, field in sorted(row.fields.items()):
                if field.value is None:
                    continue
                if not field.locations:
                    if field.value != '':
                        unverified_fields.append(alias)
                    continue
                values[alias] = field.value
                field_evidence[alias] = [dict(row_id=row.row_id, source_id=slot.id, field=alias,
                                              literal=field.value, location=loc)
                                         for loc in sorted(field.locations, key=digest)]
            raw = dict(row_id=row.row_id, row_ids=[row.row_id], source_id=slot.id,
                       values=values, unverified_fields=unverified_fields,
                       field_evidence=field_evidence, evidence=[], gaps=[])
            if row.row_id in rows and raw != rows[row.row_id]:
                raise ValueError('fixed_calculation_source_identity_conflict')
            rows[row.row_id] = raw
        frozen[slot.id] = (source, slot.fields)
        outputs[slot.id] = list(rows.values())
    return outputs, frozen, complete


def execute(plan, sources, *, checkpoint=lambda: None):
    """Recompute outputs and receipt using only frozen input fields and evidence."""
    plan = CalculationPlan.model_validate(plan)
    outputs, frozen, complete = _compile_inputs(plan, sources, checkpoint)
    raw_inputs = dict(outputs)
    source_ids = set(frozen)
    contexts = {sid: ('rows', fields) for sid, (_, fields) in frozen.items()}
    member_indexes, steps, issues = {}, {}, []
    remaining = MAX_DAYS_PER_RUN
    with localcontext() as ctx:
        # Two bounded operands, plus all admitted members and exact subtraction.
        ctx.prec = 256
        for step in plan.steps:
            checkpoint()
            contexts[step.id] = _validate_step(step, contexts, source_ids)
            ref = step.input_refs[0]
            # An optional endpoint source affects only rows that actually fall back.
            completeness_refs = [ref] if step.op == 'expand_interval' else step.input_refs
            complete[step.id] = all(complete[sid] for sid in completeness_refs)
            rows = outputs[ref]
            decisions, gaps = [], []
            if step.op == 'select':
                result, decisions, gaps = _select(rows, step.params, checkpoint)
            elif step.op == 'expand_interval':
                result, gaps, remaining = _expand(rows, step.params, contexts[ref][1], frozen, outputs,
                                                  remaining, checkpoint)
            elif step.op == 'group_segments':
                result, gaps = _segment(rows, step.params, checkpoint)
                member_indexes[step.id] = {row['row_id']: row for row in rows}
            else:
                result = _sum_compare(step.params, outputs, contexts, member_indexes, complete, checkpoint)
                gaps = [gap for entry in result for gap in entry['gaps']]
            for entry in result:
                entry['output_id'] = digest([step.id, entry])
            outputs[step.id] = result
            steps[step.id] = dict(input_refs=step.input_refs, output_ids=[entry['output_id'] for entry in result],
                                  decisions=decisions, issues=gaps, scope_complete=complete[step.id])
            issues.extend(dict(gap, step_id=step.id) for gap in gaps)
    bindings = [item.model_dump() for item in plan.deliveries]
    checks_by_step = {}
    for delivery in plan.deliveries:
        todo = [delivery.step_id]
        while todo:
            step_id = todo.pop()
            if not set(delivery.check_ids) <= checks_by_step.setdefault(step_id, set()):
                checks_by_step[step_id].update(delivery.check_ids)
                todo.extend(steps.get(step_id, {}).get('input_refs', []))
    for issue in issues:
        issue['check_ids'] = sorted(checks_by_step.get(issue['step_id'], ()))
    outputs = {step.id: outputs[step.id] for step in plan.steps}
    receipt = dict(schema_version=RECEIPT_VERSION, plan_hash=digest(plan.model_dump()),
                   sources={sid: dict(version=source.version, scope=source.scope, material_id=source.material_id,
                                      complete=source.complete,
                                      gaps=source.gaps, source_hash=digest(source.model_dump(exclude={'rows'}) | {'rows': raw_inputs[sid]}))
                            for sid, (source, _) in frozen.items()},
                   steps=steps, deliveries=bindings, output_hash=digest(outputs), issues=issues)
    receipt['receipt_hash'] = digest(receipt)
    return Execution(outputs, issues, receipt)
