"""Deterministic three-valued interpreter. No I/O, eval, config or platform imports."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext, DecimalException

from pydantic import ValidationError

from app.schemas.decision import Fact
from .common import (EXECUTOR_VERSION, data, definitions, dependency_order,
                     deterministic_decimal, parse_datetime, rules_hash)

STATUS_REASON = {'absent': '确认没有资料', 'incomplete': '资料还没查完',
                 'unreadable': '原文看不清', 'conflict': '原文相互矛盾'}


@dataclass(frozen=True)
class Cell:
    value: object = None
    reasons: tuple = ()

    @property
    def known(self):
        return not self.reasons


def unknown(*reasons):
    return Cell(None, tuple(dict.fromkeys(reasons)))


def merge(cells):
    return tuple(dict.fromkeys(r for cell in cells for r in cell.reasons))


def json_value(value):
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        result = float(value)
        return result if math.isfinite(result) else None
    if isinstance(value, list):
        return [json_value(v) for v in value]
    if isinstance(value, dict):
        return {k: json_value(v) for k, v in value.items()}
    return value


class _Engine:
    def __init__(self, decision, facts):
        self.d = decision
        self.facts = facts
        self.nodes = definitions(decision)
        self.values, self.checks, self.trace = {}, {}, []
        self.owner, self.row_id, self.event_index = None, None, None

    def log(self, step, **fields):
        fields.setdefault('node_id', self.owner)
        if self.row_id is not None:
            fields.setdefault('row_id', self.row_id)
        if self.event_index is not None:
            fields.setdefault('event_index', self.event_index)
        self.trace.append(json_value(dict(step=step, **fields)))

    def resolve_fact(self, ref, node, raw):
        try:
            fact = Fact.model_validate(raw)
        except (ValidationError, TypeError):
            result = unknown(f'{node["label"]}：资料格式不正确')
            self.log('input', id=ref, status='invalid', result=None, reasons=list(result.reasons))
            return result
        if fact.status != 'value':
            missing = node['missing']
            reason = f'{node["label"]}：{STATUS_REASON[fact.status]}'
            if missing['action'] == 'use_value' and fact.status in missing['statuses']:
                value = self.typed(node, missing['value'])
                self.log('default', id=ref, status=fact.status, result=value.value,
                         reason=reason, notice='证据不足', basis=missing['basis'], sources=fact.sources, reasons=list(value.reasons))
                return value
            self.log('input', id=ref, status=fact.status, result=None, reasons=[reason], sources=fact.sources)
            return unknown(reason)
        cell = self.typed(node, fact.value)
        self.log('input', id=ref, status=fact.status, operands=[fact.value], result=cell.value,
                 reasons=list(cell.reasons), sources=fact.sources)
        return cell

    def typed(self, node, value):
        kind = node['type']
        valid = False
        if kind == 'number':
            valid = isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)
            if valid:
                try:
                    value = Decimal(str(value))
                    dom = node.get('domain', {})
                    valid = (value.is_finite() and (not dom.get('integer') or value % 1 == 0)
                        and (dom.get('min') is None or value >= Decimal(str(dom['min'])))
                        and (dom.get('max') is None or value <= Decimal(str(dom['max']))))
                except InvalidOperation:
                    valid = False
        elif kind == 'boolean':
            valid = isinstance(value, bool)
        elif kind == 'text':
            valid = isinstance(value, str) and bool(value.strip()) and len(value) <= node['max_length']
        elif kind == 'choice':
            from app.schemas.decision_choice import choice_id
            try:
                value = choice_id(node, value)
                valid = True
            except ValueError as exc:
                return unknown(f'{node["label"]}：{exc}')
        elif kind == 'datetime':
            valid = (node['precision'] in ('minute', 'second') and parse_datetime(value) is not None
                     and (node['precision'] != 'second' or re.match(r'.*[T ]\d{2}:\d{2}:\d{2}', value) is not None))
        elif kind == 'events':
            valid = isinstance(value, list)
        return Cell(value) if valid else unknown(f'{node["label"]}：值、范围或时间精度不符合声明')

    def operand(self, operand, context=None):
        if 'literal' in operand:
            def decimal_values(value):
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    return Decimal(str(value))
                return [decimal_values(v) for v in value] if isinstance(value, list) else value
            return Cell(decimal_values(operand['literal']))
        return self.ref(operand['ref'], context)

    def ref(self, ref, context=None):
        root, *path = ref.split('.')
        if context and root == context['each'] and path:
            # An unreadable/conflicting whole event makes all its subfields unknown.
            event = context['event']
            if not event.known:
                return event
            node = next(x for x in self.nodes[root]['items'] if x['id'] == path[0])
            raw = event.value.get(path[0], dict(status='incomplete'))
            return self.resolve_fact(ref, node, raw)
        if root in self.checks:
            check = self.checks[root]
            field = path[0]
            if field == 'hit_count' and check['unknown_count'] != 0:
                return unknown(*check['reasons'])
            value = check[field]
            return Cell(Decimal(value) if isinstance(value, int) and not isinstance(value, bool) else value) if value is not None else unknown(*check['reasons'])
        cell = self.values[root]
        if path == ['value'] and self.nodes[root].get('type') == 'choice':
            if not cell.known:
                return cell
            score = next(o['value'] for o in self.nodes[root]['options'] if o['id'] == cell.value)
            return Cell(Decimal(str(score)))
        if self.nodes[root].get('each') and context:
            return cell.value[context['index']] if cell.known else cell
        return cell

    def condition(self, c, context=None):
        self.event_index = context['index'] if context else None
        if 'all' in c or 'any' in c:
            op = 'all' if 'all' in c else 'any'
            cells = [self.condition(x, context) for x in c[op]]
            decisive = False if op == 'all' else True
            if any(x.known and x.value is decisive for x in cells):
                cell = Cell(decisive)
            elif any(not x.known for x in cells):
                cell = unknown(*merge(cells))
            else:
                cell = Cell(not decisive)
            self.log(op, operands=[x.value for x in cells], result=cell.value, reasons=list(cell.reasons))
            return cell
        if 'not' in c:
            a = self.condition(c['not'], context)
            result = Cell(not a.value) if a.known else a
            self.log('not', operands=[a.value], result=result.value, reasons=list(result.reasons))
            return result
        if 'state_is' in c:
            ref = c['state_is']
            root, *path = ref.split('.')
            raw = self.facts.get(root, dict(status='incomplete'))
            if path and context:
                event = context['event']
                if not event.known:
                    return event
                raw = event.value.get(path[0], dict(status='incomplete'))
            try:
                fact = Fact.model_validate(raw)
                status = fact.status
                node = self.nodes[root]
                if path and context and node.get('type') == 'events':
                    node = next(n for n in node['items'] if n['id'] == path[0])
                if node.get('type') == 'text' and status == 'value':
                    if isinstance(fact.value, str) and not fact.value.strip():
                        status = 'incomplete'
                    elif not self.typed(node, fact.value).known:
                        result = unknown(f'{ref}：文字类型或长度不符合声明')
                        self.log('state_is', id=ref, operands=['invalid', c['status']], result=None, reasons=list(result.reasons))
                        return result
                result = Cell(status == c['status'])
            except (ValidationError, TypeError):
                result, status = unknown(f'{ref}：资料格式不正确'), 'invalid'
            self.log('state_is', id=ref, operands=[status, c['status']], result=result.value, reasons=list(result.reasons))
            return result
        a, b = self.operand(c['left'], context), self.operand(c['right'], context)
        if not a.known or not b.known:
            result = unknown(*merge([a, b]))
        else:
            left, right, op = a.value, b.value, c['op']
            eq = lambda x, y: (isinstance(x, bool) == isinstance(y, bool)) and x == y
            try:
                if op == 'eq':
                    value = eq(left, right)
                elif op == 'ne':
                    value = not eq(left, right)
                elif op == 'in':
                    value = any(eq(left, v) for v in right)
                else:
                    value = {'lt': lambda: left < right, 'lte': lambda: left <= right,
                             'gt': lambda: left > right, 'gte': lambda: left >= right}[op]()
                result = Cell(value)
            except (TypeError, ValueError, InvalidOperation):
                result = unknown('比较值的类型不兼容')
        self.log('compare', op=c['op'], left=c['left'], right=c['right'], operands=[a.value, b.value], result=result.value, reasons=list(result.reasons))
        return result

    def table(self, table, value_key):
        matches, pending = [], []
        for row in table['rows']:
            self.row_id = row['id']
            cell = self.condition(row['when'])
            self.log('row', id=row['id'], operands=[cell.value], result=cell.value, reasons=list(cell.reasons))
            if not cell.known:
                pending.append(cell)
                if table['mode'] == 'first_match':
                    return unknown(f'“{row["label"]}”还没核清，不能跳过采用后面的标准', *cell.reasons)
            elif cell.value:
                matches.append(row)
                if table['mode'] == 'first_match':
                    break
        if pending:
            return unknown('还有可能适用的条件没核清', *merge(pending))
        if len(matches) != 1:
            return unknown('没有符合的标准，待人工判断' if not matches else '同时符合多条互斥标准，待人工判断')
        row = matches[0]
        value = row[value_key]
        result = self.ref(value['ref']) if isinstance(value, dict) else Cell(Decimal(str(value)) if value_key == 'value' else value)
        self.log('selected', id=table.get('id', 'conclusion'), row_id=row['id'],
                 **({'selected_ref': value['ref']} if isinstance(value, dict) else {}),
                 result=result.value, reasons=list(result.reasons))
        return result

    def events(self, each):
        cell = self.values[each]
        if not cell.known:
            return cell, []
        contexts = []
        for index, raw in enumerate(cell.value):
            try:
                fact = Fact.model_validate(raw)
                if fact.status != 'value':
                    event = unknown(f'{self.nodes[each]["label"]}第 {index + 1} 次：{STATUS_REASON[fact.status]}')
                elif not isinstance(fact.value, dict):
                    event = unknown(f'{each}第 {index + 1} 次事件字段格式不正确')
                else:
                    expected = {x['id'] for x in self.nodes[each]['items']}
                    if set(fact.value) - expected:
                        event = unknown(f'{each}第 {index + 1} 次事件含未声明字段')
                    else:
                        event = Cell(fact.value)
            except (ValidationError, TypeError):
                event = unknown(f'{each}第 {index + 1} 次事件格式不正确')
            contexts.append(dict(each=each, index=index, event=event))
        return cell, contexts

    def elapsed(self, node, context=None):
        self.event_index = context['index'] if context else None
        a, b = self.operand(node['from'], context), self.operand(node['to'], context)
        start, end = parse_datetime(a.value), parse_datetime(b.value)
        if not a.known or not b.known:
            result = unknown(*merge([a, b]))
        elif start is None or end is None or bool(start.tzinfo) != bool(end.tzinfo):
            result = unknown(f'{node["label"]}：日期时间精度不足或时区约定不一致')
        else:
            delta = end - start
            seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
            result = Cell(seconds / {'minutes': 60, 'hours': 3600, 'days': 86400}[node['unit']])
        self.log('elapsed', id=node['id'], operands=[a.value, b.value], unit=node['unit'], result=result.value, reasons=list(result.reasons))
        return result

    def calculate(self, node):
        op = node['op']
        if op == 'select':
            result = self.table(node, 'value')
        elif op == 'sum':
            cells = [self.operand(t) for t in node['terms']]
            # Zero weight still validates its operand; no silent coverage shortcut.
            if any(not c.known for c in cells):
                result = unknown(*merge(cells))
            else:
                try:
                    total = Decimal(str(node['init'])) + sum(c.value * Decimal(str(t['weight'])) for c, t in zip(cells, node['terms']))
                    if 'min' in node:
                        total = max(total, Decimal(str(node['min'])))
                    if 'max' in node:
                        total = min(total, Decimal(str(node['max'])))
                    result = Cell(total) if total.is_finite() else unknown('计算结果超出有限数值范围')
                except (TypeError, InvalidOperation):
                    result = unknown('求和资料不全或不是数值')
            self.log('sum', id=node['id'], operands=[dict(ref=t.get('ref'), value=c.value, weight=t['weight']) for c, t in zip(cells, node['terms'])],
                     init=node['init'], min=node.get('min'), max=node.get('max'), result=result.value, reasons=list(result.reasons))
        elif op == 'ratio':
            a, b = self.operand(node['numerator']), self.operand(node['denominator'])
            scale = Decimal(str(node['scale']))
            raw = clipped = None
            reasons = list(merge([a, b]))
            for name, cell in (('numerator', a), ('denominator', b)):
                label = '分子' if name == 'numerator' else '分母'
                if not cell.known:
                    reasons.append(f'{node["label"]}：{label}资料不足')
                elif not isinstance(cell.value, Decimal) or not cell.value.is_finite():
                    reasons.append(f'{node["label"]}：{label}不是数值')
            if b.known and b.value == Decimal(0):
                reasons.append(f'{node["label"]}：分母为 0')
            if reasons:
                result = unknown(*reasons)
            else:
                try:
                    raw = a.value / b.value * scale
                    clipped = raw
                    if 'min' in node:
                        clipped = max(clipped, Decimal(str(node['min'])))
                    if 'max' in node:
                        clipped = min(clipped, Decimal(str(node['max'])))
                    value = clipped
                    digits = node.get('round')
                    # Do not pad zeros (or allocate an enormous exponent) when
                    # the value already has no more than the requested places.
                    if digits is not None and value.as_tuple().exponent < -digits:
                        with localcontext() as ctx:
                            ctx.prec = max(ctx.prec, len(value.as_tuple().digits) + 1)
                            value = value.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP)
                    result = Cell(value) if value.is_finite() else unknown('计算结果超出有限数值范围')
                except DecimalException:
                    result = unknown(f'{node["label"]}：按比例计算结果超出有限数值范围')
            self.log('ratio', id=node['id'], operands=[a.value, b.value],
                     numerator=a.value, denominator=b.value, scale=scale,
                     raw_result=raw, min=node.get('min'), max=node.get('max'),
                     clipped_result=clipped, round=node.get('round'),
                     result=result.value, reasons=list(result.reasons))
        elif op == 'elapsed':
            if node.get('each'):
                source, contexts = self.events(node['each'])
                result = Cell([self.elapsed(node, ctx) for ctx in contexts]) if source.known else source
            else:
                result = self.elapsed(node)
        else:  # count
            if node.get('of'):
                source, contexts = self.events(node['of'])
                cells = [self.condition(node['where'], ctx) if node.get('where') else
                         (Cell(True) if ctx['event'].known else ctx['event']) for ctx in contexts]
                if not source.known:
                    cells = [source]
            else:
                cells = [self.ref(ref) for ref in node['refs']]
            result = unknown(*merge(cells)) if any(not c.known for c in cells) else Cell(Decimal(sum(bool(c.value) for c in cells)))
            self.event_index = None
            self.log('count', id=node['id'], operands=[c.value for c in cells], result=result.value, reasons=list(result.reasons))
        self.values[node['id']] = result

    def check(self, node):
        if node.get('each'):
            source, contexts = self.events(node['each'])
            cells = [self.condition(node['when'], ctx) for ctx in contexts] if source.known else [source]
        else:
            source, cells = Cell(True), [self.condition(node['when'])]
        count = sum(c.known and c.value is True for c in cells)
        n_unknown = sum(not c.known for c in cells) if source.known else None
        hit = True if count else (None if n_unknown != 0 else False)
        result = dict(hit=hit, hit_count=count, unknown_count=n_unknown, reasons=list(merge(cells)))
        self.checks[node['id']] = result
        self.event_index = None
        self.log('check', id=node['id'], operands=[c.value for c in cells], result=result)

    def run(self):
        for key in dependency_order(self.d):
            self.owner, self.row_id, self.event_index = key, None, None
            node = self.nodes[key]
            if 'type' in node:
                self.values[key] = self.resolve_fact(key, node, self.facts.get(key, dict(status='incomplete')))
            elif 'op' in node:
                self.calculate(node)
            else:
                self.check(node)
        manual = []
        for rule in self.d['manual']:
            self.owner, self.row_id, self.event_index = rule['id'], None, None
            cell = self.condition(rule['when'])
            if not cell.known or cell.value:
                manual.append(rule['reason'] if cell.known else f'{rule["label"]}还没核清：' + '；'.join(cell.reasons))
            self.log('manual', id=rule['id'], operands=[cell.value], result=cell.value, reasons=list(cell.reasons))
        self.owner, self.row_id, self.event_index = 'conclusion', None, None
        selection = self.table(self.d['conclusion'], 'result')
        reasons = list(dict.fromkeys(manual + list(selection.reasons)))
        if reasons:
            conclusion = dict(id='manual', label='待人工判断', reasons=reasons)
        else:
            option = next(o for o in self.d['conclusion']['options'] if o['id'] == selection.value)
            conclusion = dict(id=option['id'], label=option['label'], reasons=[])
        calculations, details = {}, {}
        for c in self.d['calculations']:
            cell = self.values[c['id']]
            if cell.known and isinstance(cell.value, list):
                calculations[c['id']] = [json_value(v.value) for v in cell.value]
                why = list(merge(cell.value))
            else:
                calculations[c['id']] = json_value(cell.value)
                why = list(cell.reasons)
            details[c['id']] = dict(status='unknown' if why else 'value', reasons=why)
        self.log('conclusion', result=conclusion)
        return dict(conclusion=conclusion, calculations=calculations, calculation_details=details,
                    checks=self.checks, trace=self.trace, rules_hash=rules_hash(self.d), executor_version=EXECUTOR_VERSION)


@deterministic_decimal
def execute(decision, facts):
    """Invalid rules raise ValueError(report); uncertain facts produce manual.

    Event fact shape: input Fact.value is a list of event Facts; each event's
    value maps scalar child ids to Facts. Missing keys mean incomplete, never
    absent. Evidence is carried through trace; source verification belongs to PR3.
    """
    from .validator import validate
    report = validate(decision)
    if not report['valid']:
        raise ValueError(report)
    d = data(decision)
    if not isinstance(facts, dict) or set(facts) - {n['id'] for n in d['inputs']}:
        raise ValueError('资料必须按输入 id 提交，不能包含未声明的输入')
    return _Engine(d, facts).run()
