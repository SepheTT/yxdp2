"""Immutable PR2 host facts; no persistence DTO, model authority or row values."""
from typing import Literal
from pydantic import Field, model_validator
from app.schemas.authoring_annotations import ValueModel, RequiredInformation, RuleCheck

DependencyStatus = Literal['present', 'missing', 'ambiguous', 'unknown', 'not_applicable']


class HeaderCell(ValueModel):
    coordinate: str
    anchor: str
    text: str  # Original, untruncated spelling, including whitespace.
    formula: bool


class SampleColumn(ValueModel):
    column: str
    levels: tuple[HeaderCell, ...]


class SampleSelection(ValueModel):
    file_id: str = Field(min_length=1)
    role: Literal['input_sample', 'reference', 'other']
    sheet: str | None = None
    header_rows: tuple[int, ...] = ()  # Empty means not confirmed, never inferred.


class SampleStructure(ValueModel):
    status: Literal['confirmed', 'not_selected', 'not_input_sample', 'unconfirmed',
                    'unsupported', 'denied', 'read_failed', 'invalid_selection', 'empty']
    selection: SampleSelection | None = None
    file_hash: str | None = None
    sheet: str | None = None
    header_rows: tuple[int, ...] = ()
    columns: tuple[SampleColumn, ...] = ()
    owner_ref: str = 'table_review_entry_service.inspect_table'


class InputFieldFact(ValueModel):
    key: str
    label: str
    type: str
    required: bool


class ColumnRequirement(ValueModel):
    key: str = Field(min_length=1)
    label: str = Field(min_length=1)


class InputContractFact(ValueModel):
    # Supplied by the selected form/card's actual owner, never built by a model.
    processing_kind: Literal['material', 'table', 'encounter', 'document', 'workflow']
    status: Literal['verified', 'unknown']
    owner_ref: str = Field(min_length=1)
    fields: tuple[InputFieldFact, ...] = ()
    required_columns: tuple[ColumnRequirement, ...] = ()
    validator_checks: tuple[RuleCheck, ...] = ()

    @model_validator(mode='after')
    def unique_columns(self):
        if len({f.key for f in self.required_columns}) != len(self.required_columns):
            raise ValueError('duplicate contract column key')
        return self


class ColumnBinding(ValueModel):
    key: str = Field(min_length=1)
    label: str | None = Field(default=None, min_length=1)  # Confirmed owner label, not a model synonym.
    column: str = Field(pattern=r'^[A-Z]{1,3}$')


class ConfirmedMapping(ValueModel):
    file_id: str
    file_hash: str
    sheet: str
    header_rows: tuple[int, ...]
    owner_ref: str = Field(min_length=1)
    bindings: tuple[ColumnBinding, ...]

    @model_validator(mode='after')
    def unique_keys(self):
        if len({b.key for b in self.bindings}) != len(self.bindings):
            raise ValueError('duplicate mapping key')
        return self


class DependencyComparison(ValueModel):
    label: str
    layer: Literal['contract_required', 'model_information']
    status: DependencyStatus
    required: ColumnRequirement | None = None
    model_information: RequiredInformation | None = None
    columns: tuple[str, ...] = ()
    source: Literal['confirmed_mapping', 'exact_name', 'none']
    alias_candidates: tuple[str, ...] = ()  # Suggestions only; never present.
    message: str
    kind: Literal['suggestion'] = 'suggestion'


class DependencyProjection(ValueModel):
    sample: SampleStructure
    contract: InputContractFact
    mapping: ConfirmedMapping | None
    comparisons: tuple[DependencyComparison, ...]
    dependency_hash: str
    values_status: Literal['not_checked'] = 'not_checked'
    # Only actual owner diagnostics may be passed to PR1's fixed-rule projector.
    validator_checks: tuple[RuleCheck, ...] = ()
