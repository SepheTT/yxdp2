"""Read-only package lookup and exhaustive per-group pair records."""
import hashlib
from itertools import combinations, product
import json
import os
from pathlib import Path
import sqlite3

from app.services.check_runner.model import PairRecord
from app.services.material_blocks.label_sections import core_drug_name


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        self.source_label = ' · '.join((manifest['source'], manifest['data_license'], self.version))
        self._ids = dict(conn.execute('SELECT name,ddinter_id FROM drugs'))

    def close(self):
        self.conn.close()

    def ingredients(self, name) -> list[str] | None:
        for candidate in (name, core_drug_name(name)):
            row = self.conn.execute('SELECT ingredients_json FROM zh_map WHERE zh_name=?',
                                    (candidate,)).fetchone()
            if row is not None:
                return json.loads(row[0])
        return None

    def _pair(self, a, b):
        if a not in self._ids or b not in self._ids:
            raise ValueError('ddi_map_ingredient_unknown')
        return self.conn.execute('SELECT level,mechanism FROM pairs WHERE a=? AND b=?',
                                 sorted((self._ids[a], self._ids[b]))).fetchone()


def load(path=None) -> Package | None:
    path = path if path is not None else os.environ.get('CHECK_RUNNER_DDI_PACKAGE')
    if not path:
        return None
    path = Path(path).resolve()
    manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
    for filename, key in (('ddi.sqlite', 'sqlite_sha256'), ('zh-map.csv', 'zh_map_sha256')):
        try:
            digest = hashlib.sha256((path / filename).read_bytes()).hexdigest()
        except FileNotFoundError as exc:
            raise ValueError('ddi_package_hash_mismatch') from exc
        if digest != manifest.get(key):
            raise ValueError('ddi_package_hash_mismatch')
    # Read-only; table batches call from worker threads, so the connection is not thread-bound.
    conn = sqlite3.connect((path / 'ddi.sqlite').as_uri() + '?mode=ro', uri=True, check_same_thread=False)
    try:
        return Package(conn, manifest)
    except Exception:
        conn.close()
        raise


def _lookup(a, b, package, name_of, concurrent):
    if package is None:
        return dict(status='db_unavailable')
    names = (name_of(a), name_of(b)) if name_of is not None else (None, None)
    if any(not isinstance(name, str) or not name.strip() for name in names):
        return dict(status='insufficient')
    left, right = (package.ingredients(name) for name in names)
    if left is None or right is None:
        return dict(status='unmapped')
    if not left or not right:
        return dict(status='out_of_library')
    if not concurrent(a, b):
        return dict(status='not_concurrent')
    shared = tuple(sorted(set(left).intersection(right)))
    strongest = None
    rank = {'Unknown': 0, 'Minor': 1, 'Moderate': 2, 'Major': 3}
    for first, second in product(left, right):
        if first == second:
            continue
        hit = package._pair(first, second)
        if hit is not None and (strongest is None or rank[hit[0]] > rank[strongest[0]]):
            strongest = hit
    if strongest is not None:
        return dict(status='hit', level=strongest[0], mechanism=strongest[1],
                    shared_ingredients=shared)
    return dict(status='same_ingredient' if shared else 'not_listed', shared_ingredients=shared)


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
