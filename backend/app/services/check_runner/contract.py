"""Declarations for scoped checks; runtime results have a separate lifecycle."""
from copy import deepcopy
import json
import os

from pydantic import BaseModel, Field, StrictBool, field_validator
from typing import Literal

from app.services.check_runner.ledger import validate_scopes
from app.services.check_runner.model import Scope, ToolBindings, binding_column
from app.services.check_runner.tools import REGISTRY

SCHEMA = 'check_runner/v1'
MARKER = {'version': 1}
# Per-check fields that only the scoped contract understands.
SCOPE_KEYS = ('scope_id', 'scope_text', 'scope_mode', 'requires', 'tools')


def authoring_enabled():
    """New table skills compile to the item ledger; the checker is an explicit opt-in fallback."""
    return os.environ.get('CHECK_RUNNER_AUTHORING', '0') == '1'


def legacy_checks(checks):
    return [{k: v for k, v in c.items() if k not in SCOPE_KEYS} for c in checks or []]


def is_marker(value):
    return isinstance(value, dict) and set(value) == {'version'} and type(value['version']) is int and value['version'] == 1


class CheckRunnerMarker(BaseModel):
    model_config = {'extra': 'forbid'}
    version: Literal[1]

    @field_validator('version', mode='before')
    @classmethod
    def validate_version(cls, value):
        if type(value) is not int or value != 1:
            raise ValueError('check_runner_marker_mismatch')
        return value


class ScopeDeclaration(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    scope_id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.-]{0,99}$')
    text: str = Field(min_length=1)
    mode: Literal['each', 'group']
    requires: str | None = None


class CheckDeclaration(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    check_id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_.-]{0,99}$')
    label: str = Field(min_length=1)
    instruction: str = Field(min_length=1)
    source_quote: str = Field(min_length=1)
    scope_id: str
    tools: list[str] = Field(default_factory=list)
    no_concern_requires_basis: StrictBool = False


from app.services.result_display import ResultDisplay


class CheckRunnerContract(BaseModel):
    model_config = {'extra': 'forbid', 'strict': True}
    schema_version: Literal['check_runner/v1']
    kind: Literal['check_runner_report']
    description: str = '逐项检查结果和依据'
    required_keys: list[str] = Field(default_factory=list, max_length=0)
    result_scope: Literal['issues', 'all'] = 'issues'
    display: ResultDisplay = Field(default_factory=ResultDisplay)
    scopes: list[ScopeDeclaration] = Field(min_length=1, max_length=100)
    checks: list[CheckDeclaration] = Field(min_length=1, max_length=100)
    export_formats: list[Literal['xlsx']] = Field(default_factory=lambda: ['xlsx'])


def validate_tools(tools):
    if (not isinstance(tools, list) or any(not isinstance(n, str) or n not in REGISTRY for n in tools)
            or len(tools) != len(set(tools))):
        raise ValueError('check_runner_tools_invalid')
    return tools


def validate_tool_bindings(bindings: ToolBindings):
    if not isinstance(bindings, dict):
        raise ValueError('check_runner_tool_bindings_invalid')
    extraction_columns = set()
    for name, inputs in bindings.items():
        if name not in REGISTRY or not isinstance(inputs, dict):
            raise ValueError('check_runner_tool_bindings_invalid')
        allowed = {key for key, _, _ in REGISTRY[name].inputs}
        if any(key not in allowed for key in inputs):
            raise ValueError('check_runner_tool_bindings_invalid')
        for value in inputs.values():
            column = binding_column(value)
            if isinstance(value, dict):
                extraction_columns.add(column)
    if len(extraction_columns) > 1:
        raise ValueError('check_runner_item_split_columns_conflict')
    return deepcopy(bindings)


def validate_contract(contract, *, source_text=None, tool_bindings=None):
    result = CheckRunnerContract.model_validate(contract).model_dump()
    scopes = [Scope(**s) for s in result['scopes']]
    validate_scopes(scopes)
    if any(not s.text.strip() for s in scopes):
        raise ValueError('check_runner_scope_invalid')
    scope_ids = {s.scope_id for s in scopes}
    ids = set()
    for check in result['checks']:
        if (check['check_id'] in ids or check['scope_id'] not in scope_ids
                or any(not check[k].strip() for k in ('label', 'instruction', 'source_quote'))):
            raise ValueError('check_runner_check_invalid')
        ids.add(check['check_id'])
        validate_tools(check['tools'])
        if source_text is not None and check['source_quote'] not in source_text:
            raise ValueError('check_runner_source_quote_invalid')
    if tool_bindings is not None:
        validate_tool_bindings(tool_bindings)
    if result['export_formats'] != ['xlsx']:
        raise ValueError('check_runner_export_invalid')
    return result


def declaration(version):
    def load(key):
        value = version.get(key) or version.get(key + '_json') or {}
        return json.loads(value) if isinstance(value, str) else value
    config, output = load('skill_config'), load('output_schema')
    contract = output.get('result_contract') or {}
    marker = config.get('check_runner')
    if marker is None and contract.get('schema_version') != SCHEMA and contract.get('kind') != 'check_runner_report':
        return None
    if not is_marker(marker) or contract.get('schema_version') != SCHEMA:
        raise ValueError('check_runner_marker_mismatch')
    if (version.get('runtime_mode') != 'deep_agent' or version.get('execution_protocol') != 'tool_runtime_v1'
            or version.get('evidence_required', load('authoring_meta').get('evidence_required')) is not True):
        raise ValueError('check_runner_requires_evidence_tool_runtime')
    if any(f.get('type') == 'encounter' for f in load('input_schema').get('fields', [])):
        raise ValueError('check_runner_input_invalid')
    if any(k in config for k in ('table_review_contract', 'record_reading_contract', 'packet_execution', 'object_scope')):
        raise ValueError('check_runner_marker_mismatch')
    return validate_contract(contract, tool_bindings=config.get('tool_bindings'))
