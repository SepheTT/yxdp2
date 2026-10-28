"""Creation-assistant envelopes; rule content always uses the PR1 schema."""
from typing import Literal

from pydantic import Field

from app.schemas.decision import Closed, Decision, Fact
from app.schemas.authoring_form import DecisionQuestion


class RevisionRequest(Closed):
    expected_revision: int = Field(ge=0, strict=True)


class IdentifyOutput(Closed):
    has_fixed_rules: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=500)
    source_file_ids: list[str] = Field(default_factory=list, max_length=32)


class DraftRequest(RevisionRequest):
    source: Literal['attachment', 'library', 'text']
    file_ids: list[str] = Field(default_factory=list, max_length=16)
    text: str = Field(default='', max_length=24000)


class DraftOutput(Closed):
    decision: Decision
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)


class ChangeRequest(RevisionRequest):
    target_id: str = Field(min_length=1, max_length=128)
    instruction: str = Field(min_length=1, max_length=4000)
    question_id: str | None = Field(default=None, max_length=128)


class ChangeOutput(Closed):
    # A complete schema permits exact validation, but the host rejects changes
    # outside target_id. Nothing is written until the author accepts the diff.
    decision: Decision


class AnswerRequest(RevisionRequest):
    answer: str = Field(min_length=1, max_length=4000)


class CalculateRequest(RevisionRequest):
    decision: Decision
    facts: dict[str, Fact]
