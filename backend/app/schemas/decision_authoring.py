"""Creation-assistant envelopes; rule content always uses the PR1 schema."""
from typing import Literal, Union

from pydantic import Field, confloat, model_validator

from app.schemas.decision_authoring_normalization import normalize_output, drafting_json_schema

from app.schemas.decision import (Closed, Decision, Fact, Key, Text, Number, Input, Basis,
    Calculation, Check, Sum, Conclusion, Manual, SelectRow, ConclusionRow)
from app.schemas.authoring_form import DecisionQuestion


class RevisionRequest(Closed):
    expected_revision: int = Field(ge=0, strict=True)


class IdentifyRequest(RevisionRequest):
    # The author's own answer: this skill needs no rule table (judged as described).
    not_needed: bool = False


class IdentifyOutput(Closed):
    has_fixed_rules: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=500)
    source_file_ids: list[str] = Field(default_factory=list, max_length=32)


class DraftRequest(RevisionRequest):
    source: Literal['attachment', 'library', 'text']
    file_ids: list[str] = Field(default_factory=list, max_length=16)
    text: str = Field(default='', max_length=24000)
    retry_failed: bool = False


class RuleOutput(Closed):
    @classmethod
    def model_json_schema(cls, **kwargs):
        return drafting_json_schema(super().model_json_schema(**kwargs))

    @model_validator(mode='before')
    @classmethod
    def normalize_shape(cls, value):
        return normalize_output(value)


class DraftOutput(Closed):
    decision: Decision
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)


class OutlineItem(Closed):
    name: Text
    start_line: int = Field(ge=1)
    end_line: int = Field(ge=1)
    quote: Text


class OutlineSection(Closed):
    prefix: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,23}_$')
    name: Text
    max_score: Number | None = Field(default=None, description='标准明示的章节满分；必须提取，原文未说明时为 null，不猜测')
    max_deduction: Number | None = Field(default=None, gt=0, description='每章最多扣分的正数额度N；与正向满分区分，宿主生成min=-N')
    basis: Basis | None = None
    items: list[OutlineItem] = Field(min_length=1, max_length=256)


class GlobalMissingPolicy(Closed):
    action: Literal['minimum', 'manual']
    author_text: Text


class OutlineOutput(RuleOutput):
    title: Text
    missing_policy: GlobalMissingPolicy | None = None
    sections: list[OutlineSection] = Field(min_length=1, max_length=64)
    # Shared facts (e.g. admission time) and shared user fields live here.
    inputs: list[Input] = Field(default_factory=list)
    total: Sum
    conclusion: Conclusion
    manual: list[Manual] = Field(default_factory=list)
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)


class PartOutput(RuleOutput):
    item_names: list[str] = Field(min_length=1)
    inputs: list[Input] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)
    subtotal: Sum
    questions: list[DecisionQuestion] = Field(default_factory=list, max_length=256)


class ChangeRequest(RevisionRequest):
    target_id: str = Field(min_length=1, max_length=128)
    instruction: str = Field(min_length=1, max_length=4000)
    question_id: str | None = Field(default=None, max_length=128)


class ChangeOutput(RuleOutput):
    # Return only the selected node; the host retains all other rules.
    node: Union[Input, Calculation, Check, Manual, Conclusion, SelectRow, ConclusionRow]
    remove_manual: list[str] = Field(default_factory=list)


class AnswerRequest(RevisionRequest):
    answer: str = Field(min_length=1, max_length=4000)


class CalculateRequest(RevisionRequest):
    decision: Decision
    facts: dict[str, Fact]


class TrialVersionRequest(RevisionRequest):
    version_id: str = Field(min_length=8, max_length=64)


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
