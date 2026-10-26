"""Exhaustive per-group pair records over the shared interaction package."""
import hashlib
from itertools import combinations
import json

from app.services import ddi_library
from app.services.check_runner.model import PairRecord


def _lookup(a, b, package, name_of, concurrent):
    names = (name_of(a), name_of(b)) if name_of is not None else (None, None)
    found = ddi_library.lookup(package, *names)
    if found['status'] in ('hit', 'same_ingredient', 'not_listed') and not concurrent(a, b):
        return dict(status='not_concurrent')
    return found


def pair_records(group, units, check, scope, package, *, name_of,
                 concurrent=lambda a, b: True) -> list[PairRecord]:
    """scope is resolved as {'mode': 'each'|'group', 'unit_ids': [target IDs]}.

    Group eligibility is decided by the caller; requires never filters its pairs.
    """
    if scope['mode'] not in ('each', 'group'):
        raise ValueError('check_runner_scope_invalid')
    members = set(group.unit_ids)
    targets = set(scope.get('unit_ids', ()))
    records = []
    for a, b in combinations((unit for unit in units if unit.unit_id in members), 2):
        if scope['mode'] == 'each' and not targets.intersection((a.unit_id, b.unit_id)):
            continue
        identity = json.dumps([group.group_id, check.check_id, *sorted((a.unit_id, b.unit_id))])
        # Short enough for the model to copy back, stable across runs and checks.
        pair_id = 'p' + hashlib.sha256(identity.encode('utf-8')).hexdigest()[:10]
        records.append(PairRecord(pair_id, group.group_id, check.check_id, a.unit_id, b.unit_id,
                                  source=package.source_label if package is not None else None,
                                  **_lookup(a, b, package, name_of, concurrent)))
    return records
