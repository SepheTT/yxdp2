"""Author-owned entry data; no runtime acceptance or execution declaration."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from app.schemas.author_shape import Key, Label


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


WritingRequirements = Annotated[dict[Key, Annotated[str, Field(strict=True, max_length=262144)]], Field(max_length=20)]


def projected_writing_output(shape, requirements: dict[str, str] | None) -> str:
    """One chapter table: output is only its deterministic textual projection."""
    if shape is None:
        return ''
    return '\n\n'.join(f'{index}. {section.title}\n{(requirements or {}).get(section.key, "")}'
        for index, section in enumerate(shape.sections, 1))
