"""Read-only drug-interaction package: verified loading and name-pair lookup."""
import hashlib
from itertools import combinations, product
import json
import os
from pathlib import Path
import sqlite3

from app.services.material_blocks.label_sections import core_drug_name


# What each pair status means to a reader; only 'hit' and 'not_listed' are checked answers.
STATUS_NOTES = {
    'hit': '库中列有相互作用',
    'not_listed': '两药均已收录，库中未列出相互作用',
    'same_ingredient': '两药含相同成分，库中未列出其他相互作用',
    'unmapped': '药名未映射到库，未能核对',
    'out_of_library': '库中没有该药成分，未能核对',
    'insufficient': '药名为空，未能核对',
    'db_unavailable': '相互作用库不可用，未能核对',
}
_RANK = {'Unknown': 0, 'Minor': 1, 'Moderate': 2, 'Major': 3}


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        self.data_license = manifest['data_license']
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


def lookup(package, name_a, name_b) -> dict:
    """Classify one name pair; a name the package cannot map is never 'no interaction'."""
    if package is None:
        return dict(status='db_unavailable')
    if any(not isinstance(name, str) or not name.strip() for name in (name_a, name_b)):
        return dict(status='insufficient')
    left, right = package.ingredients(name_a), package.ingredients(name_b)
    if left is None or right is None:
        return dict(status='unmapped')
    if not left or not right:
        return dict(status='out_of_library')
    shared = tuple(sorted(set(left).intersection(right)))
    strongest = None
    for first, second in product(left, right):
        if first == second:
            continue
        hit = package._pair(first, second)
        if hit is not None and (strongest is None or _RANK[hit[0]] > _RANK[strongest[0]]):
            strongest = hit
    if strongest is not None:
        return dict(status='hit', level=strongest[0], mechanism=strongest[1], shared_ingredients=shared)
    return dict(status='same_ingredient' if shared else 'not_listed', shared_ingredients=shared)


def pair_status(names) -> dict:
    """Every pair of the given names against the installed package, or why it could not be read."""
    names = list(dict.fromkeys(str(name).strip() for name in names if str(name).strip()))
    reason_codes, package = [], None
    try:
        package = load()
        if package is None:
            reason_codes.append('ddi_package_not_installed')
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as exc:
        reason_codes.append('ddi_package_hash_mismatch' if str(exc) == 'ddi_package_hash_mismatch'
                            else 'ddi_package_unavailable')
    try:
        pairs = [dict(a=a, b=b, **lookup(package, a, b)) for a, b in combinations(names, 2)]
        info = (dict(package_version=package.version, data_license=package.data_license,
                     source=package.source_label) if package is not None else None)
    finally:
        if package is not None:
            package.close()
    for pair in pairs:
        pair['note'] = STATUS_NOTES[pair['status']]
        if 'shared_ingredients' in pair:
            pair['shared_ingredients'] = list(pair['shared_ingredients'])
    return dict(package=info, reason_codes=reason_codes, pairs=pairs)
