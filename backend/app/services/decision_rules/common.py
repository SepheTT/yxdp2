"""Pure shared representation helpers; never imports platform configuration."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from decimal import Context, localcontext
from functools import wraps

from app.schemas.decision import Decision

MAX_INPUTS = 64  # includes event child fields
MAX_ROWS = 256   # across all tables
MAX_COMBINATIONS = 4096
MAX_NODES = 4096
MAX_DEPTH = 40
EXECUTOR_VERSION = 'decision-executor/1.3.0'


def deterministic_decimal(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with localcontext(Context(prec=80)):
            return fn(*args, **kwargs)
    return wrapped


def data(decision):
    if isinstance(decision, Decision):
        decision = decision.model_dump(mode='json', by_alias=True, exclude_none=True)
    model = Decision.model_validate(decision)
    from app.schemas.decision_choice import canonical_choices
    return canonical_choices(model.model_dump(mode='json', by_alias=True, exclude_none=True))


def rules_hash(decision):
    """Hash validated, default-expanded JSON; preserve array/row order."""
    payload = json.dumps(data(decision), ensure_ascii=False, sort_keys=True,
                         separators=(',', ':'), allow_nan=False)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def references(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if key in ('ref', 'state_is', 'each', 'of') and isinstance(child, str):
                yield child
            elif key == 'refs':
                yield from child
            elif key not in ('literal', 'basis', 'options', 'missing'):
                yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def complexity(value, depth=0):
    if depth > MAX_DEPTH:
        return MAX_NODES + 1
    if isinstance(value, dict):
        return 1 + sum(complexity(v, depth + 1) for v in value.values())
    if isinstance(value, list):
        return 1 + sum(complexity(v, depth + 1) for v in value)
    return 1


def definitions(d):
    return {x['id']: x for section in ('inputs', 'calculations', 'checks') for x in d[section]}


def dependency_order(d):
    nodes = definitions(d)
    order, visited, active = [], set(), set()

    def visit(key):
        if key in active:
            raise ValueError(key)
        if key in visited:
            return
        active.add(key)
        for ref in references(nodes[key]):
            dep = ref.split('.')[0]
            if dep in nodes and dep != key:
                visit(dep)
            elif dep == key:
                raise ValueError(key)
        active.remove(key)
        visited.add(key)
        order.append(key)

    for key in nodes:
        visit(key)
    return order


def option_values(node):
    return [o['id'] for o in node.get('options', [])]


def parse_datetime(value):
    """Require full calendar date + hour:minute; never fill missing date parts.

    Naive datetimes are a shared wall-clock convention, never machine local time.
    Aware datetimes are converted to UTC. Mixing conventions is unknown.
    """
    if not isinstance(value, str) or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:\d{2})?', value):
        return None
    try:
        result = datetime.fromisoformat(value.replace('Z', '+00:00'))
        return result.astimezone(timezone.utc) if result.tzinfo else result
    except ValueError:
        return None

