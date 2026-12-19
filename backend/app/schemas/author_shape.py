"""What a result contains, as the author confirmed it; never how it is produced.

The execution contract (check_items, patient record report, text) keeps deciding
how a run executes. This shape only decides what the user is handed.
"""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

PENDING = '待人工判断'
NOT_CHECKED = '没查成'
RESERVED = (PENDING, NOT_CHECKED)
Label = Annotated[str, Field(strict=True, min_length=1, max_length=40)]
Key = Annotated[str, Field(strict=True, pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')]


class ShapeConclusion(BaseModel):
    model_config = {'extra': 'forbid'}
    label: Label = '结论'
    options: list[Label] = Field(min_length=1, max_length=12)

    @model_validator(mode='after')
    def check(self):
        if len(set(self.options)) != len(self.options) or set(self.options) & set(RESERVED):
            raise ValueError('author_shape_conclusion_options_invalid')
        return self


class ShapeField(BaseModel):
    model_config = {'extra': 'forbid'}
    key: Key
    label: Label
    type: Literal['choice', 'text', 'cited_text']
    options: list[Label] = Field(default_factory=list, max_length=30)
    multi: bool = False
    allow_empty: bool = True

    @model_validator(mode='after')
    def check(self):
        if self.type == 'choice':
            if not self.options or len(set(self.options)) != len(self.options) or set(self.options) & set(RESERVED):
                raise ValueError('author_shape_field_options_invalid')
        elif self.options or self.multi:
            raise ValueError('author_shape_field_options_invalid')
        return self


class ShapeSection(BaseModel):
    model_config = {'extra': 'forbid'}
    key: Key
    title: Label
    cited: bool = True


class AuthorShape(BaseModel):
    model_config = {'extra': 'forbid'}
    version: Literal[1] = 1
    kind: Literal['row', 'sections']
    conclusion: ShapeConclusion | None = None
    fields: list[ShapeField] = Field(default_factory=list, max_length=20)
    sections: list[ShapeSection] = Field(default_factory=list, max_length=20)
    show: Literal['problems_only', 'all'] = Field(default_factory=lambda data: 'all' if data.get('kind') == 'sections' else 'problems_only')

    @model_validator(mode='after')
    def check(self):
        if self.kind == 'row' and (self.sections or not (self.fields or self.conclusion)):
            raise ValueError('author_shape_row_invalid')
        if self.kind == 'sections' and (self.fields or not self.sections):
            raise ValueError('author_shape_sections_invalid')
        parts = self.fields or self.sections
        keys = [p.key for p in parts]
        labels = [getattr(p, 'label', None) or p.title for p in parts]
        if self.conclusion:
            labels.append(self.conclusion.label)
        if len(set(keys)) != len(keys) or len(set(labels)) != len(labels):
            raise ValueError('author_shape_duplicate_part')
        return self


class BatchReportRequirement(BaseModel):
    model_config = {'extra': 'forbid'}
    requirement: str = Field(default='', strict=True, max_length=262144)


class ShapeConfirmation(BaseModel):
    """The shape counts as confirmed only while both hashes still match the form."""
    model_config = {'extra': 'forbid'}
    shape_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    output_hash: str = Field(pattern=r'^[0-9a-f]{64}$')


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()


def shape_hash(shape: AuthorShape | dict) -> str:
    data = shape.model_dump() if isinstance(shape, AuthorShape) else AuthorShape.model_validate(shape).model_dump()
    return _digest(data)


def output_hash(output_text: str, batch_report=None, *, writing_source_priorities=None,
                writing_date_slices=None) -> str:
    # Without any of these the hash is the plain text's, exactly as before they existed.
    if batch_report is None and not writing_source_priorities and not writing_date_slices:
        return _digest(output_text or '')
    content = dict(output=output_text or '')
    if batch_report is not None:
        batch = BatchReportRequirement.model_validate(batch_report) if isinstance(batch_report, dict) else batch_report
        content['batch_report'] = batch.model_dump()
    if writing_source_priorities:
        content['writing_section_source_priorities'] = writing_source_priorities
    if writing_date_slices:
        content['writing_section_date_slices'] = writing_date_slices
    return _digest(content)


def confirmed_shape(shape, confirmation, output_text, batch_report=None, *, writing_source_priorities=None,
                    writing_date_slices=None) -> AuthorShape | None:
    """Return the shape only while the author's exact confirmed inputs match."""
    if shape is None or confirmation is None:
        return None
    shape = shape if isinstance(shape, AuthorShape) else AuthorShape.model_validate(shape)
    confirmation = (confirmation if isinstance(confirmation, ShapeConfirmation)
                    else ShapeConfirmation.model_validate(confirmation))
    expected = output_hash(output_text, batch_report, writing_source_priorities=writing_source_priorities,
        writing_date_slices=writing_date_slices)
    if confirmation.shape_hash != shape_hash(shape) or confirmation.output_hash != expected:
        return None
    return shape
