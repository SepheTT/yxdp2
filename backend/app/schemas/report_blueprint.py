"""Versioned display instructions for a saved check result."""
from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field, model_serializer, model_validator

from app.schemas.author_shape import _digest

SCHEMA = 'report_blueprint/v1'
Status = Literal['issue', 'manual_required', 'not_checked', 'no_concern', 'not_applicable', 'out_of_scope']
Name = Annotated[str, Field(strict=True, min_length=1, max_length=120)]
Identifier = Annotated[str, Field(strict=True, pattern=r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]


class Block(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    id: Identifier
    title: Name


class FixedText(Block):
    kind: Literal['text']
    text: str = Field(default='', max_length=12000)


class SourceColumn(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    key: Name
    title: Name


class SourceTable(Block):
    kind: Literal['source_table']
    source: Literal['table', 'structured', 'document']
    row_type: Identifier | None = None
    columns: list[SourceColumn] = Field(default_factory=list, max_length=40)

    @model_validator(mode='after')
    def same_source(self):
        if bool(self.row_type) != (self.source == 'structured'):
            raise ValueError('请选择一类原始资料。')
        if len({column.key for column in self.columns}) != len(self.columns):
            raise ValueError('同一个原始字段只能选一次。')
        return self


class CheckBlock(Block):
    check_ids: list[Identifier] = Field(default_factory=list, max_length=120)
    statuses: list[Status] = Field(default_factory=list, max_length=6)
    labels: dict[Status, Name] = Field(default_factory=dict)

    @model_validator(mode='after')
    def unique_choices(self):
        if len(set(self.check_ids)) != len(self.check_ids) or len(set(self.statuses)) != len(self.statuses):
            raise ValueError('同一个检查项或状态只能选一次。')
        return self


class JudgmentBinding(BaseModel):
    model_config = {'extra': 'forbid'}
    outline: Literal['single', 'batch']
    part_id: Identifier
    editor_id: Identifier


class Ledger(CheckBlock):
    kind: Literal['ledger']
    columns: list[Literal['object', 'check', 'status', 'conclusion', 'reason', 'recommendation', 'basis']] = Field(
        default_factory=lambda: ['object', 'check', 'status', 'conclusion', 'reason', 'recommendation', 'basis'],
        min_length=1, max_length=7)
    judgment_columns: list[SourceColumn] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def unique_columns(self):
        if len(set(self.columns)) != len(self.columns):
            raise ValueError('同一栏只能选一次。')
        if len({column.key for column in self.judgment_columns}) != len(self.judgment_columns):
            raise ValueError('同一个检查项只能添加一次。')
        return self


MetricMeasure = Literal['count', 'ratio', 'automatic']


class MetricGroup(BaseModel):
    model_config = {'extra': 'forbid', 'str_strip_whitespace': True}
    field: Name
    split: str | None = Field(default=None, min_length=1, max_length=12)


class MetricFilter(BaseModel):
    model_config = {'extra': 'forbid'}
    field: Name
    values: list[Name] = Field(min_length=1, max_length=100)


class MetricQuery(BaseModel):
    model_config = {'extra': 'forbid'}
    unit: Literal['object', 'item'] = 'item'
    group_by: list[MetricGroup] = Field(default_factory=list, max_length=3)
    measures: list[MetricMeasure] = Field(default_factory=lambda: ['count'], min_length=1, max_length=3)
    filters: list[MetricFilter] = Field(default_factory=list, max_length=12)
    numerator: list[MetricFilter] = Field(default_factory=list, max_length=2)
    denominator: list[MetricFilter] = Field(default_factory=list, max_length=2)
    sort_by: MetricMeasure | None = None
    descending: bool = True
    limit: int | None = Field(default=None, ge=1, le=1000)

    @model_validator(mode='after')
    def valid_measure(self):
        fields = [entry.field for entry in self.group_by]
        if len(fields) != len(set(fields)) or len(self.measures) != len(set(self.measures)):
            raise ValueError('同一个分组字段或统计结果只能选一次。')
        if self.sort_by and self.sort_by not in self.measures:
            raise ValueError('请选择表中已有的统计结果排序。')
        if any(entry.field not in ('check', 'status') for entry in [*self.numerator, *self.denominator]):
            raise ValueError('占比范围请选择检查项或结论。')
        return self


class Count(CheckBlock):
    kind: Literal['metric']
    query: MetricQuery | None = None


class CoverageNotes(BaseModel):
    model_config = {'extra': 'forbid'}

    search_terms: list[Name] = Field(min_length=1, max_length=20)
    not_found: Name
    missing_source: Name


class BatchOverview(Block):
    kind: Literal['overview', 'aspects', 'delivery']
    coverage_notes: CoverageNotes | None = None

    @model_serializer(mode='wrap')
    def omit_empty_notes(self, handler):
        data = handler(self)
        if self.coverage_notes is None:
            data.pop('coverage_notes', None)
        return data

    @model_validator(mode='after')
    def notes_require_delivery(self):
        if self.coverage_notes and self.kind != 'delivery':
            raise ValueError('覆盖说明只能添加在逐份结论中。')
        return self


class BatchVerdict(CheckBlock):
    kind: Literal['verdict']
    match: Literal['any', 'all'] = 'any'
    label: Name


class Prose(Block):
    kind: Literal['prose']
    requirement: str = Field(min_length=1, max_length=4000)


Part = Annotated[Union[FixedText, SourceTable, Ledger, Count, Prose, BatchOverview, BatchVerdict], Field(discriminator='kind')]


class Outline(BaseModel):
    model_config = {'extra': 'forbid'}
    parts: list[Part] = Field(max_length=24)
    template: Digest | None = None

    @model_validator(mode='after')
    def unique_ids(self):
        if len({part.id for part in self.parts}) != len(self.parts):
            raise ValueError('报告区块重复。')
        return self


class ReportBlueprint(BaseModel):
    model_config = {'extra': 'forbid'}
    schema_version: Literal['report_blueprint/v1'] = SCHEMA
    single: Outline
    batch: Outline

    @model_validator(mode='after')
    def validate_batch(self):
        if sum(isinstance(part, Prose) for part in self.batch.parts) > 1:
            raise ValueError('批量汇总最多添加一个文字段落。')
        if any(isinstance(part, (BatchOverview, BatchVerdict)) or isinstance(part, Count) and part.query
               for part in self.single.parts):
            raise ValueError('该选项只能用于批量汇总。')
        return self


def default_batch_parts(labels=None):
    from app.services.result_display import status_labels

    labels = status_labels(labels)
    return [
        BatchOverview(kind='overview', id='batch-overview', title='批量概况'),
        BatchOverview(kind='aspects', id='batch-aspects', title='按检查项汇总'),
        Ledger(kind='ledger', id='batch-issues', title='发现的问题', statuses=['issue']),
        Ledger(kind='ledger', id='batch-manual', title=labels['manual_required'], statuses=['manual_required']),
        Ledger(kind='ledger', id='batch-pending', title=labels['not_checked'] + '的检查项', statuses=['not_checked']),
        BatchOverview(kind='delivery', id='batch-delivery', title='逐份结论与限制'),
    ]


def default_blueprint():
    return ReportBlueprint(
        single=Outline(parts=[
            Count(kind='metric', id='counts', title='检查概况'),
            Ledger(kind='ledger', id='findings', title='检查结果'),
        ]),
        batch=Outline(parts=[]),
    )


def blueprint_hash(blueprint):
    return _digest(blueprint.model_dump(mode='json'))


def from_version(version):
    from app.core.database import loads_json

    schema = loads_json(version.get('output_schema') or version.get('output_schema_json'), {}) or {}
    raw = schema.get('report_blueprint')
    return ReportBlueprint.model_validate(raw) if raw is not None else None
