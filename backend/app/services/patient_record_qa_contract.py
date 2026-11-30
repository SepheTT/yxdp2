"""One input contract for all patient-record callers; no identity/model arguments."""
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field
from app.services.patient_record_fact_schema import DIMENSIONS

ToolName = Literal['patient_record_overview', 'patient_record_list_records',
                   'patient_record_search', 'patient_record_read_original']


class ToolInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tool: ToolName
    binding_revision: int = Field(..., ge=1)
    qa_run_id: str | None = None
    category: str | None = None
    cursor: int = Field(0, ge=0)
    page_size: int = Field(100, ge=1, le=200)
    keywords: list[str] = Field(default_factory=list, max_length=24)
    include_other_text: bool = False
    source_ref: str | None = None
    page_no: int | None = Field(None, ge=1)
    unit_id: str | None = None
    record_document_id: str | None = None
    representation: Literal['full_text', 'table_text'] = 'full_text'
    continuation: str | None = None
    match_context: bool = False
    fields: list[str] = Field(default_factory=list, max_length=32)
    # Several names in one call (any may match), so a model need not query item by item.
    query: (Annotated[str, Field(max_length=200)]
            | Annotated[list[Annotated[str, Field(min_length=1, max_length=200)]], Field(min_length=1, max_length=24)]
            | None) = None
    detail: bool = False
    start_unit_id: str | None = None
    end_unit_id: str | None = None


class BindInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    encounter_id: str
    version_id: str
    revision: int = Field(0, ge=0)
    # Hospital medcase detail → chat: optional; absent keeps the mainline path.
    medcase_id: str | None = Field(None, min_length=1, max_length=40)


class QAExpand(BaseModel):
    terms: list[str]
    categories: list[str]


class QASelection(BaseModel):
    id: str
    decision: Literal['relevant', 'irrelevant', 'uncertain']


class QASelect(BaseModel):
    selections: list[QASelection]


class QACitation(BaseModel):
    model_config = ConfigDict(extra='forbid')
    source_ref: str
    start: int | None = None
    end: int | None = None
    excerpt: str


class QAFact(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: str
    citations: list[QACitation] = Field(min_length=1)
    candidate_ids: list[str] = Field(default_factory=list)
    corrected: bool = False
    uncertainty: str = ''


class QAFacts(BaseModel):
    facts: list[QAFact]
    clues: list[str] = Field(default_factory=list)


class QALiteralCitation(BaseModel):
    """Models copy text; only the server computes offsets inside receipts."""
    model_config = ConfigDict(extra='forbid')
    source_ref: str
    excerpt: str


class QALiteralFact(QAFact):
    citations: list[QALiteralCitation] = Field(min_length=1)


class QALiteralFacts(BaseModel):
    facts: list[QALiteralFact]
    clues: list[str] = Field(default_factory=list)


class QAOrganization(BaseModel):
    model_config = ConfigDict(extra='forbid')
    ordered_ids: list[str]
    selections: list[QASelection] = Field(default_factory=list)
    duplicate_groups: list[list[str]] = Field(default_factory=list)
    clues: list[str] = Field(default_factory=list)


class QAFollowup(BaseModel):
    terms: list[str]
    reason: str


class QAChecks(BaseModel):
    subject: bool
    time: bool
    value: bool
    unit: bool
    assertion: bool
    record_kind: bool


class QAVerdict(BaseModel):
    id: str
    status: Literal['supported', 'conflict', 'unsupported', 'unverifiable']
    checks: QAChecks
    reason: str


class QAVerify(BaseModel):
    verdicts: list[QAVerdict]
