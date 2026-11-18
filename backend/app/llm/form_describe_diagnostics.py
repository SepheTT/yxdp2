"""Bounded, credential-safe log projection for selected authoring failures."""
from __future__ import annotations

import hashlib
import json
import re

from pydantic import ValidationError

_LIMIT = 3000
_FIELDS = frozenset(('processing multi_step name sections purpose input checks steps output basis notes '
    'batch_plan object_kind grouping child_query summary_requirement unsupported_reason task_intent kind '
    'source_quotes clarification_question writing_sections title requirement').split())
_TARGET_FIELDS = frozenset(('status source_id field_values author_quote unsupported_conditions '
    'nonmatching_policy nonmatching_author_quote target_class class_name').split())


def _structure_only(raw: str) -> str:
    # Invalid JSON has no trustworthy field boundaries. Preserve punctuation
    # only, never author/model text or even partially read string values.
    return re.sub(r'\s+', ' ', ''.join(char if char in '{}[],:"' else ' ' for char in raw))


def _project(value, fields):
    if isinstance(value, dict):
        return {key: _project(item, fields) for key, item in value.items() if key in fields}
    if isinstance(value, list):
        return [_project(item, fields) for item in value]
    if value is None or isinstance(value, bool):
        return value
    # Free text can contain arbitrarily encoded credentials. Its type and
    # length diagnose the schema shape without trying to enumerate secrets.
    if isinstance(value, str):
        return dict(type='string', length=len(value))
    return dict(type='number', length=len(str(value)))


def _raw_arguments(receipt: dict, tool_name: str) -> tuple[str, str]:
    response = receipt.get('response') or {}
    choices = response.get('choices') or []
    message = choices[0].get('message', {}) if choices else {}
    for call in message.get('tool_calls') or []:
        function = call.get('function') or {}
        if function.get('name') == tool_name:
            raw = function.get('arguments')
            if isinstance(raw, (str, dict)):
                return raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False), 'tool_arguments'
            break
    content = message.get('content')
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), 'content'


def describe_failure_log(receipt: dict, source: dict, exc: Exception) -> dict:
    return _failure_log(receipt, source, exc, tool_name='submit_form_sections_v1', fields=_FIELDS)


def target_scope_failure_log(receipt: dict, source: dict, exc: Exception) -> dict:
    return _failure_log(receipt, source, exc, tool_name='submit_target_scope_v1', fields=_TARGET_FIELDS)


def _failure_log(receipt: dict, source: dict, exc: Exception, *, tool_name: str, fields: frozenset) -> dict:
    """Build a safe log value; caller ensures failure here cannot mask exc."""
    raw, raw_source = _raw_arguments(receipt, tool_name)
    source_id = str(source.get('source_id') or 'unknown')
    # The service supplies generated IDs. Hash any non-identifier metadata
    # rather than treating it as a new path for free text into the log.
    if not re.fullmatch(r'[A-Za-z0-9_:.-]{1,256}', source_id):
        source_id = 'sha256:' + hashlib.sha256(source_id.encode('utf-8', errors='replace')).hexdigest()
    value = dict(logical_call_id=receipt.get('logical_call_id', 'unavailable'),
        source_id=source_id,
        exception_type=type(exc).__name__, raw_source=raw_source,
        raw_length=len(raw), raw_sha256=hashlib.sha256(raw.encode('utf-8', errors='replace')).hexdigest())
    try:
        fragment = json.dumps(_project(json.loads(raw), fields), ensure_ascii=False, separators=(',', ':'))
        value['fragment_kind'] = 'redacted_structure'
    except json.JSONDecodeError as parse_error:
        fragment = _structure_only(raw)
        value.update(fragment_kind='structure_only',
            json_error=dict(pos=parse_error.pos, line=parse_error.lineno, column=parse_error.colno))
    value.update(safe_fragment=fragment[:_LIMIT], truncated=len(fragment) > _LIMIT)
    if isinstance(exc, ValidationError):
        errors = exc.errors(include_url=False, include_input=False, include_context=False)
        value.update(error_count=len(errors), errors=[dict(type=error['type'],
            loc=[part if isinstance(part, int) or part in fields else '<field>' for part in error['loc']])
            for error in errors[:20]])
    return value
