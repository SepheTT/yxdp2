"""Author-owned entry data; no runtime acceptance or execution declaration."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_serializer

from app.schemas.author_shape import Key, Label

WRITING_FIELDS = ('creation_intent', 'record_reading_contract', 'writing_section_requirements',
                  'writing_section_source_priorities', 'writing_section_date_slices')
INVALID_WRITING_SOURCE_PRIORITIES = 'writing_section_source_priorities_invalid'
INVALID_WRITING_DATE_SLICES = 'writing_section_date_slices_invalid'
SourcePriorities = Annotated[list[Annotated[str, Field(strict=True)]], Field(strict=True)]
WritingSourcePriorities = Annotated[dict[Key, SourcePriorities], Field(strict=True, max_length=20)]
WritingDateSlices = Annotated[dict[Key, Annotated[list[dict], Field(strict=True, max_length=3)]],
    Field(strict=True, max_length=20)]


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


def normalize_writing_section_date_slices(raw, section_keys) -> dict[str, list[dict]]:
    """Author-declared row categories and day windows per chapter, checked against the host catalogue.

    Normalised before any hash: categories in catalogue order, so ticking the
    same boxes in another order never changes a confirmation.
    """
    from app.services.material_blocks.date_slice import MAX_PER_SECTION, check_declaration
    if raw is None:
        return {}
    if not isinstance(raw, dict) or not raw.keys() <= set(section_keys):
        raise ValueError(INVALID_WRITING_DATE_SLICES)
    if not raw:
        return {}
    from app.services.patient_record_snapshots import writing_slice_source_options
    catalog = [option['id'] for option in writing_slice_source_options()]
    checked = {}
    for key, items in raw.items():
        if not isinstance(items, list) or len(items) > MAX_PER_SECTION:
            raise ValueError(INVALID_WRITING_DATE_SLICES)
        try:
            checked[key] = [check_declaration(item, catalog) for item in items]
        except ValueError as exc:
            raise ValueError(INVALID_WRITING_DATE_SLICES) from exc
    return {key: items for key, items in checked.items() if items}


def writing_confirmation_inputs(form) -> dict:
    """Every writing declaration the author's shape confirmation is bound to.

    The one place that generation, validation and retention of a confirmation
    read them from, so none of the three can drift from the others.
    """
    return dict(writing_source_priorities=getattr(form, 'writing_section_source_priorities', None),
        writing_date_slices=getattr(form, 'writing_section_date_slices', None))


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
