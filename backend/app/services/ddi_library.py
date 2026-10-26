"""Read-only drug-interaction package: verified loading and name-pair lookup."""
import hashlib
from itertools import combinations, product
import json
import os
from pathlib import Path
import re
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
# Release forms the shared order-name cleanup leaves behind ("…缓释胶囊" -> "…缓释").
_EXTRA_FORM_SUFFIX = re.compile(r'(?:吸入粉雾剂|吸入气雾剂|粉雾剂|粉吸入剂|吸入剂|乳胶剂|缓释|控释|肠溶|口崩|泡腾|微丸|软|溶液)+$')
# Strength and route words in front ("0.9%氯化钠", "10%浓氯化钠", "吸入用布地奈德").
_EXTRA_FORM_PREFIX = re.compile(r'^(?:[\d.]+%)?(?:浓)?(?:吸入用)?')
# Salt and acid parts of a Chinese ingredient name; the package maps the ingredient itself.
_SALT_PREFIX = re.compile(r'^(?:盐酸|氢溴酸|硫酸氢|硫酸|磷酸|马来酸|富马酸|枸橼酸|酒石酸|对甲苯磺酸|甲磺酸|'
                          r'苯磺酸|琥珀酸|乳酸|醋酸|硝酸|门冬氨酸|苹果酸)')
_SALT_SUFFIX = re.compile(r'(?:氨丁三醇|葡甲胺|二乙胺|二钠|钠|钾|钙|镁|锌|一水合物|水合物)$')
# Ester parts left once the salt is gone ("甲泼尼龙琥珀酸钠" -> "甲泼尼龙").
_ESTER_SUFFIX = re.compile(r'(?:琥珀酸|磷酸)$')
# A route-limited entry ("克林霉素（外用）") answers only for its exact name, never for the bare drug.
_ROUTE_QUALIFIED = re.compile(r'[（(](?:外用|眼用|鼻用|耳用|吸入|局部|经皮|透皮|阴道|直肠|口腔|静脉|肌内|皮下|冲管)')


def _strip_salt(name):
    stripped = _ESTER_SUFFIX.sub('', _SALT_SUFFIX.sub('', _SALT_PREFIX.sub('', name)))
    return stripped if len(stripped) >= 2 else name


def _form_key(name):
    bare = _EXTRA_FORM_PREFIX.sub('', core_drug_name(name))
    return _EXTRA_FORM_SUFFIX.sub('', bare) or bare


def _ingredient_key(name):
    return _strip_salt(_form_key(name))


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        self.data_license = manifest['data_license']
        self.source_label = ' · '.join((manifest['source'], manifest['data_license'], self.version))
        self._ids = dict(conn.execute('SELECT name,ddinter_id FROM drugs'))
        exact = {name: json.loads(value) for name, value in conn.execute('SELECT zh_name,ingredients_json FROM zh_map')}
        # A product name also answers for its bare ingredient name, unless products disagree.
        derived, clash = {}, set()
        for name, value in exact.items():
            if _ROUTE_QUALIFIED.search(name):
                continue
            key = _ingredient_key(name)
            if derived.setdefault(key, value) != value:
                clash.add(key)
        self._zh = {**{k: v for k, v in derived.items() if k not in clash}, **exact}

    def close(self):
        self.conn.close()

    def ingredients(self, name) -> list[str] | None:
        """Order name, then bare drug name, then the ingredient without its salt; a combination
        product maps only when every way of splitting its whole name into known ingredients agrees."""
        for candidate in dict.fromkeys((name, core_drug_name(name), _form_key(name), _ingredient_key(name))):
            if candidate in self._zh:
                return self._zh[candidate]
        found = {way for way in self._splits(_form_key(name), 0, {}) if len(way) > 1}
        return list(found.pop()) if len(found) == 1 else None

    def _splits(self, text, start, memo):
        if start == len(text):
            return {()}
        if start not in memo:
            memo[start] = set()
            for stop in range(start + 2, len(text) + 1):
                part = text[start:stop]
                value = self._zh.get(part) or self._zh.get(_strip_salt(part))
                if value and len(value) == 1:
                    memo[start] |= {tuple(sorted({value[0], *rest})) for rest in self._splits(text, stop, memo)}
        return memo[start]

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
        if package is not None:
            # Show what each name was matched to, so a wrong match is visible to the reader.
            matched = {name: package.ingredients(name) for name in names}
            for pair in pairs:
                pair.update({key + '_ingredients': matched[pair[key]] for key in ('a', 'b') if matched[pair[key]]})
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
