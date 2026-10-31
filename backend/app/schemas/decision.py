"""Finite decision/v1 data, deliberately independent of platform runtimes.

References have no implicit namespace: an input or calculation is addressed by
its id; checks by ``id.hit``, ``id.hit_count``, ``id.unknown_count``. Within an
``each: events_id`` / ``of: events_id`` scope, ``events_id.field_id`` addresses
that event's scalar fact (or an elapsed calculation's per-event value by id).
A top-level numeric choice exposes ``input_id.value`` for its selected score;
``input_id`` itself always identifies the selected option.
No indexes, nested paths, interpolation or executable expressions are allowed.
Display metadata is retained and hashed but never interpreted as business logic.
"""
from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

Key = Annotated[str, Field(strict=True, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,63}$')]
Text = Annotated[str, Field(strict=True, min_length=1)]
Number = Union[Annotated[int, Field(strict=True)], Annotated[float, Field(strict=True, allow_inf_nan=False)]]
Status = Literal['value', 'absent', 'incomplete', 'unreadable', 'conflict']


class Closed(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


class Basis(Closed):
    author_text: Text | None = None
    quote: Text | None = None


class Display(Closed):
    id: Key
    label: Text
    group: Text | None = None
    basis: Basis | None = None


class Option(Display):
    value: JsonValue = None


class Domain(Closed):
    min: Number | None = None
    max: Number | None = None
    integer: bool = Field(default=False, strict=True)

    @model_validator(mode='after')
    def ordered(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError('数值范围的最小值不能大于最大值')
        return self


class Missing(Closed):
    action: Literal['unknown', 'use_value'] = 'unknown'
    statuses: list[Literal['absent', 'incomplete']] = Field(default_factory=list)
    value: JsonValue = None
    basis: Basis | None = None

    @model_validator(mode='after')
    def explicit_default(self):
        if self.action == 'use_value':
            if not self.statuses or self.value is None or self.basis is None:
                raise ValueError('按缺资料默认值处理时，必须写明缺失状态、默认值和依据')
            if not (self.basis.author_text or self.basis.quote):
                raise ValueError('缺资料默认值的依据不能为空')
        elif self.statuses or self.value is not None or self.basis is not None:
            raise ValueError('未知处理不能同时声明默认值')
        return self


class ScalarInput(Display):
    instruction: Text
    # Plain-language note for people (run form, result page); instruction is for the model.
    help: Text | None = None
    source: Literal['material', 'user_field'] = 'material'
    binding: Text | None = None
    type: Literal['choice', 'boolean', 'number', 'datetime', 'text']
    max_length: int | None = Field(default=None, strict=True, ge=1, le=500)
    ui_section: Literal['evaluation', 'costs'] | None = None
    options: list[Option] = Field(default_factory=list)
    unit: Text | None = None
    domain: Domain | None = None
    meaning: Text | None = None
    precision: Literal['day', 'hour', 'minute', 'second'] | None = None
    evidence: Literal['required', 'user_value'] = 'required'
    missing: Missing = Field(default_factory=Missing)

    @model_validator(mode='after')
    def shape(self):
        if self.type == 'text':
            if self.source != 'user_field':
                raise ValueError('文字输入只能由使用者填写')
            if self.missing.action != 'unknown':
                raise ValueError('文字输入不能采用缺失默认值或默认得分')
            if self.max_length is None:
                self.max_length = 500
        elif self.max_length is not None:
            raise ValueError('只有文字输入可以声明文字长度上限')
        if self.type == 'choice' and not self.options:
            raise ValueError('选项输入必须列出可选值')
        if self.type != 'choice' and self.options:
            raise ValueError('只有选项输入可以列选项')
        if self.type != 'number' and (self.domain is not None or self.unit is not None):
            raise ValueError('只有数值输入可以声明数值范围和单位')
        if self.type == 'datetime' and (not self.meaning or not self.precision):
            raise ValueError('时间输入必须写明时间含义和精度')
        if self.type != 'datetime' and (self.meaning or self.precision):
            raise ValueError('只有时间输入可以声明时间含义和精度')
        return self


class EventsInput(Display):
    instruction: Text
    help: Text | None = None
    source: Literal['material', 'user_field'] = 'material'
    binding: Text | None = None
    type: Literal['events']
    items: list[ScalarInput] = Field(min_length=1)
    evidence: Literal['required', 'user_value'] = 'required'
    missing: Missing = Field(default_factory=Missing)


Input = Annotated[Union[ScalarInput, EventsInput], Field(discriminator='type')]


class Ref(Closed):
    ref: Text


class Value(Closed):
    literal: JsonValue

    @model_validator(mode='after')
    def non_null(self):
        if self.literal is None:
            raise ValueError('条件常数不能为空；资料缺失请使用状态判断')
        return self


Operand = Union[Ref, Value]


class All(Closed):
    all: list['Condition'] = Field(min_length=1)


class AnyOf(Closed):
    any: list['Condition'] = Field(min_length=1)


class Not(Closed):
    not_: 'Condition' = Field(alias='not')


class Compare(Closed):
    op: Literal['eq', 'ne', 'lt', 'lte', 'gt', 'gte', 'in']
    left: Operand
    right: Operand


class StateIs(Closed):
    state_is: Text
    status: Status


Condition = Union[All, AnyOf, Not, Compare, StateIs]
for _cls in (All, AnyOf, Not):
    _cls.model_rebuild()


class SelectRow(Display):
    when: Condition
    value: Union[Number, Ref]


class Select(Display):
    op: Literal['select']
    mode: Literal['disjoint', 'first_match']
    rows: list[SelectRow] = Field(min_length=1)
    unit: Text | None = None


class Term(Closed):
    ref: Text | None = None
    literal: Number | None = None
    weight: Number = 1

    @model_validator(mode='after')
    def one_operand(self):
        if (self.ref is None) == (self.literal is None):
            raise ValueError('求和项必须且只能写引用或常数中的一个')
        return self


class Sum(Display):
    op: Literal['sum']
    terms: list[Term] = Field(min_length=1)
    init: Number = 0
    min: Number | None = None
    max: Number | None = None
    unit: Text | None = None

    @model_validator(mode='after')
    def bounds(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError('计算下限不能大于上限')
        return self


class Ratio(Display):
    op: Literal['ratio']
    numerator: Operand
    denominator: Operand
    scale: Number = 1
    min: Number | None = None
    max: Number | None = None
    round: int | None = Field(default=None, strict=True, ge=0)
    unit: Text | None = None

    @model_validator(mode='after')
    def bounds(self):
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError('计算下限不能大于上限')
        return self


class Elapsed(Display):
    op: Literal['elapsed']
    from_: Operand = Field(alias='from')
    to: Operand
    unit: Literal['minutes', 'hours', 'days']
    each: Key | None = None


class Count(Display):
    op: Literal['count']
    of: Key | None = None
    refs: list[Text] | None = None
    where: Condition | None = None

    @model_validator(mode='after')
    def count_target(self):
        if (self.of is None) == (self.refs is None) or self.refs == []:
            raise ValueError('计数必须选择一个事件列表或一组是否引用')
        if self.refs is not None and self.where is not None:
            raise ValueError('引用计数不能另写事件筛选条件')
        return self


Calculation = Annotated[Union[Select, Sum, Ratio, Elapsed, Count], Field(discriminator='op')]


class Check(Display):
    category: Text | None = None
    each: Key | None = None
    when: Condition


class Manual(Display):
    when: Condition
    reason: Text


class ConclusionRow(Display):
    when: Condition
    result: Key


class Conclusion(Closed):
    label: Text
    options: list[Option] = Field(min_length=1)
    mode: Literal['disjoint', 'first_match']
    rows: list[ConclusionRow] = Field(min_length=1)
    unmatched: Literal['manual'] = 'manual'


class Decision(Closed):
    schema_version: Literal['decision/v1']
    title: Text
    inputs: list[Input] = Field(min_length=1)
    calculations: list[Calculation] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    manual: list[Manual] = Field(default_factory=list)
    conclusion: Conclusion


class Fact(Closed):
    status: Status
    value: JsonValue = None
    sources: list[JsonValue] = Field(default_factory=list)
