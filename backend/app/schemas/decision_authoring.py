"""Deterministic rule import, calculation and trial requests."""
from typing import Literal
from pydantic import Field, confloat
from app.schemas.decision import Closed, Decision, Fact


class RevisionRequest(Closed):
    expected_revision: int = Field(ge=0, strict=True)


class ImportDecisionRequest(RevisionRequest):
    package: dict
    confirmed_replace: bool = Field(default=False, strict=True)


class CalculateRequest(RevisionRequest):
    decision: Decision
    facts: dict[str, Fact]


class TrialVersionRequest(RevisionRequest):
    version_id: str = Field(min_length=8, max_length=64)


class TrialConditionsRequest(TrialVersionRequest):
    inputs: dict
    input_files: list[str] = Field(default_factory=list, max_length=32)


class RequestPackageFile(Closed):
    name: Literal['requirements.txt', 'author-notes.txt', 'standard-items.txt']
    content: str = Field(max_length=1048576)


class AuthorizedStandard(Closed):
    file_id: str = Field(min_length=1, max_length=64)
    sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    public_source: str = Field(pattern=r'^https?://[^\s]+$', max_length=2000)


class RequestPackageDownload(RevisionRequest):
    files: list[RequestPackageFile] = Field(default_factory=list, max_length=3)
    standards: list[AuthorizedStandard] = Field(default_factory=list, max_length=100)
    privacy_confirmed: Literal[True]


class TrialReviewRequest(TrialVersionRequest):
    action: Literal['complete', 'feedback']
    rule_id: str | None = Field(default=None, max_length=128)
    kind: Literal['source', 'standard', 'missed', 'other'] | None = None
    text: str = Field(default='', max_length=2000)


class TrialExampleRequest(TrialVersionRequest):
    label: str = Field(min_length=1, max_length=200)
    conclusion: str = Field(min_length=1, max_length=100)
    calculations: dict[str, confloat(strict=True, allow_inf_nan=False) | None] | None = None
    note: str = Field(default='', max_length=1000)


class AcceptExampleRequest(TrialVersionRequest):
    expected_rules_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
