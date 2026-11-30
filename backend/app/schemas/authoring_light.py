"""Small, creation-only inputs. No host receipts or platform policy are writable."""
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field, model_serializer, model_validator

Text = Annotated[str, Field(strict=True, max_length=262144)]
Id = Annotated[str, Field(strict=True, min_length=1, max_length=200, pattern=r'^[A-Za-z0-9_.:-]+$')]
ReferenceSlot = Annotated[str, Field(strict=True, max_length=200, pattern=r'^[A-Za-z0-9_.:-]*$')]
CoreKey = Literal['C1', 'C2', 'C3', 'C4', 'C5', 'C6', 'C7', 'C8', 'C9', 'C10']
Topic = Literal['T1', 'T2', 'T3', 'T4', 'T5', 'T6', 'T7', 'T8']


class Input(BaseModel):
    model_config = {'extra': 'forbid'}


class CoreInput(Input):
    # An explicit reference, never inferred from prose or a matching aspect name.
    advanced_question_ids: list[Id] = Field(default_factory=list, max_length=100)


class Aspect(Input):
    id: Id
    label: Text = ''


class Core1(CoreInput):
    key: Literal['C1'] = 'C1'
    aspects: list[Aspect] = Field(default_factory=list, max_length=100)


class Core2(CoreInput):
    key: Literal['C2'] = 'C2'
    range: Text = ''
    unit: Text = ''
    note: Text = ''


class PackageChoice(Input):
    """Look each object up in a declared reference package; the adapter owns matching."""
    adapter: Annotated[str, Field(strict=True, min_length=1, max_length=100, pattern=r'^[A-Za-z0-9_.:-]+$')]
    sections: list[Annotated[str, Field(strict=True, min_length=1, max_length=100)]] = Field(default_factory=list, max_length=10)


class Basis(Input):
    aspect_id: Id
    mode: Literal['', 'reference', 'input', 'own', 'combined', 'package'] = ''
    parts: list[Literal['reference', 'input', 'own', 'package']] = Field(default_factory=list, max_length=4)
    file_ids: list[ReferenceSlot] = Field(default_factory=list, max_length=100)
    method: Text = ''
    note: Text = ''
    # Absent on every earlier standard, including its serialized form.
    package: PackageChoice | None = None

    @model_serializer(mode='wrap')
    def serialize(self, handler):
        value = handler(self)
        if value.get('package') is None:
            value.pop('package', None)
        return value


class Core3(CoreInput):
    key: Literal['C3'] = 'C3'
    standards: list[Basis] = Field(default_factory=list, max_length=100)


class Core4(CoreInput):
    key: Literal['C4'] = 'C4'
    facts: Text = ''
    overview: Literal['', 'limited', 'insufficient', 'unused'] = ''
    limit: Text = ''


class Core5(CoreInput):
    key: Literal['C5'] = 'C5'
    mode: Literal['', 'all', 'partial', 'none', 'other'] = ''
    aspect_ids: list[Id] = Field(default_factory=list, max_length=100)
    note: Text = ''


class BoundaryDifference(Input):
    id: Id
    kind: Literal['', 'outside', 'plan', 'crossing'] = ''
    mode: Literal['', 'exclude', 'include', 'background', 'conditional'] = ''
    note: Text = ''
    separate: bool = Field(default=False, strict=True)


class Core6(CoreInput):
    key: Literal['C6'] = 'C6'
    mode: Literal['', 'exclude', 'include', 'background', 'conditional', 'partial'] = ''
    note: Text = ''
    separate: bool = Field(default=False, strict=True)
    diffs: list[BoundaryDifference] = Field(default_factory=list, max_length=100)


class Core7(CoreInput):
    key: Literal['C7'] = 'C7'
    mode: Literal['', 'no', 'yes'] = ''
    evidence: Text = ''
    enough: Text = ''


class Core8(CoreInput):
    key: Literal['C8'] = 'C8'
    mode: Literal['', 'independent', 'combined', 'summary', 'vary'] = ''
    rule: Text = ''


class Conclusion(Input):
    id: Id
    word: Text = ''
    meaning: Text = ''


class Core10(CoreInput):
    key: Literal['C10'] = 'C10'
    labels: list[Conclusion] = Field(default_factory=list, max_length=30)
    limit: Text = ''


class GapRule(Input):
    mode: Literal['', 'continue', 'uncertain', 'conditional', 'excluded', 'other'] = ''
    label_id: str = Field(default='', strict=True, max_length=200)
    condition: Text = ''
    ref: Literal['', 'C2', 'C5', 'C6', 'C8'] = ''


class GapDifference(Input):
    id: Id
    gap: Text = ''
    aspect_ids: list[Id] = Field(default_factory=list, max_length=100)
    handling: GapRule = Field(default_factory=GapRule)


class Core9(CoreInput):
    key: Literal['C9'] = 'C9'
    # The common rule covers this explicit list, not future aspects.
    aspect_ids: list[Id] = Field(default_factory=list, max_length=100)
    common: GapRule = Field(default_factory=GapRule)
    diffs: list[GapDifference] = Field(default_factory=list, max_length=100)


CoreAnswer = Annotated[Union[Core1, Core2, Core3, Core4, Core5, Core6, Core7, Core8, Core9, Core10], Field(discriminator='key')]


class CoreSuggestion(Input):
    answer: CoreAnswer
    quote: str = Field(max_length=262144)
    evidence: dict[str, str] = Field(default_factory=dict, max_length=200)
    key: str | None = Field(default=None, max_length=3)

    @model_validator(mode='after')
    def consistent_key(self):
        if self.key is not None and self.key != self.answer.key:
            raise ValueError('suggestion_key_mismatch')
        return self
