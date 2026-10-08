"""Eight raw-value contracts. Normalization is a separate, deterministic projection."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Dimension = Literal['basic_info','diagnosis','medication_order','lab_result','exam_report','vital_sign','procedure','billing']

class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

class BasicInfo(Strict):
    name: str
    value: str
    date: str | None = None

class Diagnosis(Strict):
    name: str
    code: str | None = None
    category: str | None = None
    assertion: str | None = None

class MedicationOrder(Strict):
    name: str
    assertion: str | None = None
    order_type: str | None = None
    start_time: str | None = None
    stop_time: str | None = None
    dose: str | None = None
    unit: str | None = None
    route: str | None = None
    frequency: str | None = None
    combination: str | None = None

class LabResult(Strict):
    name: str
    result: str
    unit: str | None = None
    reference_range: str | None = None
    abnormal_flag: str | None = None
    report_time: str | None = None
    sampling_time: str | None = None
    report_id: str | None = None

class ExamReport(Strict):
    name: str
    findings: str | None = None
    conclusion: str | None = None
    time: str | None = None
    report_id: str | None = None

class VitalSign(Strict):
    name: str
    value: str
    unit: str | None = None
    time: str | None = None

class Procedure(Strict):
    name: str
    assertion: str | None = None
    date: str | None = None
    details: str | None = None

class Billing(Strict):
    name: str
    code: str | None = None
    quantity: str | None = None
    unit: str | None = None
    unit_price: str | None = None
    amount: str | None = None
    date: str | None = None

SCHEMAS = dict(basic_info=BasicInfo, diagnosis=Diagnosis, medication_order=MedicationOrder,
               lab_result=LabResult, exam_report=ExamReport, vital_sign=VitalSign, procedure=Procedure,
               billing=Billing)
DIMENSIONS = tuple(SCHEMAS)

class SourceFragment(Strict):
    atom_id: str
    unit_id: str
    page_no: int | None
    locator: dict | None = None
    row_no: int | None = None
    excerpt: str
    field_spans: dict[str,str]

    @model_validator(mode='after')
    def source_kind(self):
        if self.page_no is None:
            from app.schemas.patient_record_snapshots import SourceLocator
            loc=SourceLocator.model_validate(self.locator)
            if loc.unit_id!=self.unit_id: raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        elif self.page_no<1 or self.locator is not None:
            raise ValueError('SOURCE_MEMBERSHIP_INVALID')
        return self

class FactCandidate(SourceFragment):
    atom_id: str
    unit_id: str
    page_no: int | None
    row_no: int | None = None
    dimension: Dimension
    excerpt: str
    fields: dict[str,str | None]
    field_spans: dict[str,str]
    additional_sources: list[SourceFragment] = Field(default_factory=list)
    field_columns: dict[str,list[int]] = Field(default_factory=dict)
    normalized: dict[str,str] = Field(default_factory=dict)
    uncertain: bool = False
    combination_unclear: bool = False

class Outcome(Strict):
    atom_id: str
    status: Literal['extracted','no_fact','needs_review','failed']

class CompactSource(Strict):
    ref: str

class CompactFact(Strict):
    ref: str
    dimension: Dimension
    fields: dict[str,str | None]
    additional_sources: list[CompactSource] = Field(default_factory=list)
    uncertain: bool = False
    combination_unclear: bool = False

class Extraction(Strict):
    facts: list[CompactFact]
    no_fact: list[str]
    needs_review: list[str]
    failed: list[str]

class TableSeries(Strict):
    dimension: Dimension
    columns: dict[str,int | list[int]]
    # Constants must be verbatim header text (e.g. a wide vital-sign column name).
    constants: dict[str,str] = Field(default_factory=dict)

class TableMap(Strict):
    series: list[TableSeries]
    ignored_columns: list[int] = Field(default_factory=list)
    semantic_columns: list[int] = Field(default_factory=list)


class TableSeriesResponse(TableSeries):
    # Wire input tolerates the observed misplaced header literal. The runtime
    # repairs against the actual header, then validates strict TableMap.
    columns: dict[str,int | str | list[int | str]]

class TableMapResponse(TableMap):
    series: list[TableSeriesResponse]
