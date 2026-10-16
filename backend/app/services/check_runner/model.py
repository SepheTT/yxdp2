"""Shared data structures for the generic check runner."""
from dataclasses import dataclass, field
from typing import Literal

from app.services.check_items_contract import CODES, LABELS

CALL_FAILURE_REASONS = frozenset({'timeout', 'provider_error', 'tool_output_invalid', 'unknown'})
# Codes a model may submit for a cell. not_checked is the host's mark for cells it could not get
# judged, and out_of_scope comes from the scope step, never from a cell submission.
MODEL_CODES = ('issue', 'no_concern', 'manual_required', 'not_applicable')


@dataclass(frozen=True)
class Unit:
    unit_id: str
    group_id: str | None
    text: str
    fields: dict
    source: dict


@dataclass(frozen=True)
class ToolSpec:
    name: str
    label: str
    purpose: str
    inputs: tuple[tuple[str, str, bool], ...]
    default_options: dict


ToolInputBinding = str | dict[str, str]
ToolBindings = dict[str, dict[str, ToolInputBinding]]


def binding_column(value):
    """Return the source column, accepting only the two public binding forms."""
    if isinstance(value, dict) and set(value) == {'extract_from'}:
        value = value['extract_from']
    if not isinstance(value, str) or not value.strip():
        raise ValueError('check_runner_tool_bindings_invalid')
    return value


@dataclass(frozen=True)
class Group:
    group_id: str
    label: str
    unit_ids: tuple[str, ...]
    context: str = ''


@dataclass(frozen=True)
class Scope:
    scope_id: str
    text: str
    mode: Literal['each', 'group']
    requires: str | None = None  # 仅 group：依赖的 each 范围编号


@dataclass(frozen=True)
class CheckItem:
    check_id: str
    label: str
    instruction: str
    scope_id: str
    tools: tuple[str, ...] = ()
    no_concern_requires_basis: bool = False


@dataclass
class ScopeDecision:
    unit_id: str
    scope_ids: list[str]
    reason_label: str
    reason: str
    status: Literal['decided', 'pending'] = 'decided'
    origin: Literal['model', 'retry', 'host'] = 'model'


@dataclass
class Cell:
    check_id: str
    target_id: str
    code: str
    explanation: str = ''
    unit_ids: list[str] = field(default_factory=list)
    basis_ids: list[str] = field(default_factory=list)
    pair_ids: list[str] = field(default_factory=list)
    origin: Literal['model', 'retry', 'host', 'supplement'] = 'model'
    gap: str | None = None
    need: str | None = None
    failure_reason: str | None = None  # Host-owned controlled code; never exception text.


PAIR_STATUS = {
    'hit': '命中', 'not_listed': '已查未收录', 'unmapped': '名称未映射',
    'out_of_library': '库内无此条目', 'same_ingredient': '组成相同',
    'not_concurrent': '不在同一时段', 'insufficient': '信息不足',
    'db_unavailable': '对照库未接入',
}
LEVEL_LABEL = {'Major': '严重', 'Moderate': '中度', 'Minor': '轻微', 'Unknown': '未分级'}


@dataclass(frozen=True)
class PairRecord:
    pair_id: str
    group_id: str
    check_id: str
    unit_a: str
    unit_b: str
    status: str
    level: str | None = None
    mechanism: str | None = None
    shared_ingredients: tuple[str, ...] = ()
    source: str | None = None


@dataclass(frozen=True)
class BasisItem:
    basis_id: str
    kind: Literal['label', 'guideline']
    title: str
    section: str | None
    page_no: int | None
    text: str
    source_ref: str
    locator: dict
