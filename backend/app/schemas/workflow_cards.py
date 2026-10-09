"""Bounded authoring input, never a graph or frozen dependency manifest."""
from typing import Annotated, Literal, Union
from pydantic import BaseModel, Field, StrictBool, StrictInt, field_validator
from app.core.general_authoring_limits import AUTHORING_MAX_MESSAGE_CHARS
from app.services.general_workflow_v2_registry import MAX_TOP_LEVEL_NODES, MAX_VALUE_PATH_DEPTH, START_FIELD_TYPES, NODE_SPECS

MAX_START_FIELDS = NODE_SPECS['start_input'].limits['max_fields']
MAX_OUTPUT_FIELDS = NODE_SPECS['output'].limits['max_fields']
MAX_SKILL_INPUTS = NODE_SPECS['skill'].config_schema['fields']['input_mapping']['max_items']
MAX_COLLECT_SOURCES = NODE_SPECS['merge'].limits['max_inputs']

Key = Annotated[str, Field(min_length=1, max_length=64, pattern=r'^[A-Za-z][A-Za-z0-9_]*$')]
Label = Annotated[str, Field(min_length=1, max_length=AUTHORING_MAX_MESSAGE_CHARS)]
Text = Annotated[str, Field(max_length=AUTHORING_MAX_MESSAGE_CHARS)]
Identity = Annotated[str, Field(min_length=1, max_length=160, pattern=r'^\S+$')]
Path = Annotated[list[Union[Key, Annotated[StrictInt, Field(ge=0)]]], Field(max_length=MAX_VALUE_PATH_DEPTH)]

class Closed(BaseModel):
    model_config = {'extra': 'forbid'}

class StartRef(Closed):
    scope: Literal['start']
    output_key: Key
    path: Path = Field(default_factory=list)

class StepRef(Closed):
    scope: Literal['step']
    step_id: Key
    output_key: Key
    path: Path = Field(default_factory=list)

class IterationRef(Closed):
    scope: Literal['iteration']
    output_key: Literal['item', 'index']
    path: Path = Field(default_factory=list)

class CollectRef(Closed):
    scope: Literal['collect']
    output_key: Literal['values']
    path: Path = Field(default_factory=list)

CardValueRef = Annotated[Union[StartRef, StepRef, IterationRef, CollectRef], Field(discriminator='scope')]

class StartFieldSelection(Closed):
    key: Key
    label: Label
    type: str
    required: StrictBool
    options: list[Label] = Field(default_factory=list, max_length=20)

    @field_validator('type')
    @classmethod
    def allowed_type(cls, value):
        if value not in START_FIELD_TYPES:
            raise ValueError('workflow_input_invalid')
        return value

class SkillRef(Closed):
    skill_id: Identity
    skill_version_id: Identity

class CardInput(Closed):
    source: CardValueRef
    encoding: Literal['native', 'json_text']
    transform: Literal['read_file_text'] | None = None

class Handoff(Closed):
    key: Key
    label: Label
    source: CardValueRef

class CollectSource(Closed):
    key: Key
    source: CardValueRef

class WorkflowCard(Closed):
    step_id: Key
    description: Text = ''
    skill_ref: SkillRef | None = None
    handling: Literal['each', 'all'] | None = None
    items_source: CardValueRef | None = None
    inputs: dict[Key, CardInput] = Field(default_factory=dict, max_length=MAX_SKILL_INPUTS)
    handoff_text: Text = ''
    handoff: list[Handoff] = Field(default_factory=list, max_length=MAX_OUTPUT_FIELDS)
    collect_sources: list[CollectSource] = Field(default_factory=list, max_length=MAX_COLLECT_SOURCES)

class OutputField(Closed):
    key: Key
    label: Label
    source: CardValueRef
    primary: StrictBool
    nullable: StrictBool

class WorkflowCards(Closed):
    schema_version: Literal['workflow_cards/v1']
    form_revision: Annotated[StrictInt, Field(ge=0)]
    start_fields: list[StartFieldSelection] = Field(default_factory=list, max_length=MAX_START_FIELDS)
    steps: list[WorkflowCard] = Field(default_factory=list, max_length=MAX_TOP_LEVEL_NODES)
    output_fields: list[OutputField] = Field(default_factory=list, max_length=MAX_OUTPUT_FIELDS)
