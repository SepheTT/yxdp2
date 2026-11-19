"""Author-owned entry data; no runtime acceptance or execution declaration."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_serializer

from app.schemas.author_shape import Key, Label

WRITING_FIELDS = ('creation_intent', 'record_reading_contract', 'writing_section_requirements',
                  'writing_section_source_priorities')
INVALID_WRITING_SOURCE_PRIORITIES = 'writing_section_source_priorities_invalid'
SourcePriorities = Annotated[list[Annotated[str, Field(strict=True)]], Field(strict=True)]
WritingSourcePriorities = Annotated[dict[Key, SourcePriorities], Field(strict=True, max_length=20)]


def _checked_source_priorities(value, allowed):
    if (not isinstance(value, list) or len(value) > len(allowed)
            or any(not isinstance(item, str) or item not in allowed for item in value)
            or len(value) != len(set(value))):
        raise ValueError(INVALID_WRITING_SOURCE_PRIORITIES)
    return list(value)


def normalize_writing_section_source_priorities(raw, section_keys) -> dict[str, list[str]]:
    """Validate the author-owned order against chapter keys and the host catalogue."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not raw.keys() <= set(section_keys):
        raise ValueError(INVALID_WRITING_SOURCE_PRIORITIES)
    if not raw:
        return {}
    from app.services.patient_record_snapshots import writing_source_options
    allowed = {option['id'] for option in writing_source_options()}
    checked = {key: _checked_source_priorities(sources, allowed) for key, sources in raw.items()}
    return {key: sources for key, sources in checked.items() if sources}


class CreationIntent(BaseModel):
    model_config = {'extra': 'forbid'}
    kind: Literal['checking', 'writing', 'clarify']


class TaskIntentSuggestion(CreationIntent):
    source_quotes: list[Annotated[str, Field(strict=True, min_length=1, max_length=16000)]] = Field(default_factory=list, max_length=20)
    clarification_question: str = Field(default='', strict=True, max_length=1000)


class WritingSectionSuggestion(BaseModel):
    model_config = {'extra': 'forbid'}
    title: Label
    requirement: str = Field(default='', strict=True, max_length=16000)
    source_quotes: list[Annotated[str, Field(strict=True, min_length=1, max_length=16000)]] = Field(default_factory=list, max_length=20)
    priority_sources: SourcePriorities | None = None

    @field_validator('priority_sources', mode='before')
    @classmethod
    def keep_valid_priority_suggestion(cls, value):
        # A bad optional suggestion must not invalidate an otherwise grounded chapter.
        if value is None:
            return None
        from app.services.patient_record_snapshots import writing_source_options
        try:
            return _checked_source_priorities(value, {option['id'] for option in writing_source_options()}) or None
        except ValueError:
            return None

    @model_serializer(mode='wrap')
    def omit_absent_priority_suggestion(self, handler):
        data = handler(self)
        if self.priority_sources is None:
            data.pop('priority_sources', None)
        return data


WritingRequirements = Annotated[dict[Key, Annotated[str, Field(strict=True, max_length=262144)]], Field(max_length=20)]


def projected_writing_output(shape, requirements: dict[str, str] | None) -> str:
    """One chapter table: output is only its deterministic textual projection."""
    if shape is None:
        return ''
    return '\n\n'.join(f'{index}. {section.title}\n{(requirements or {}).get(section.key, "")}'
        for index, section in enumerate(shape.sections, 1))
