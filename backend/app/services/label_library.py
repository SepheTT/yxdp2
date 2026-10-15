"""Read-only label packages, ranked product lookup and source text delivery."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import RLock

from app.services.material_blocks.label_catalog import name_form, norm, route, route_matches_form


LEVEL_LABEL = {
    'hospital': '本院已确认说明书',
    'approval': '批准文号一致',
    'name_spec': '通用名和规格一致',
    'name': '通用名一致，规格未对上或未提供',
    'ingredient': '仅成分一致，非同一产品，仅供参考',
}

REASON_LABELS = {
    'no_drug_label': '没找到这个药的说明书',
    'label_package_unavailable': '说明书数据包未安装',
    'section_heading_missing': '说明书缺所需章节',
}


def _approval_number(value):
    number = re.sub(r'\s+', '', value).upper()
    return re.sub(r'^(国药准字|进口药品注册证号|医药产品注册证号|分装批准文号)[:：]?', '', number)


def _spec(value):
    value = norm(value)
    while re.search(r'\([^()]*\)', value):
        value = re.sub(r'\([^()]*\)', '', value)
    for source, target in (('微克', 'μg'), ('毫克', 'mg'), ('毫升', 'ml'), ('克', 'g'), ('ug', 'μg')):
        value = value.replace(source, target)
    return re.split(r'[*×]', value, maxsplit=1)[0]


def _table_rows(table):
    """The export's table shape is not fixed; never let an unknown shape degrade into characters."""
    def cells(row):
        return ' | '.join('' if cell is None else str(cell) for cell in row)
    if isinstance(table, dict):
        header = next((table[k] for k in ('header', 'headers', 'columns') if isinstance(table.get(k), list)), None)
        body = next((table[k] for k in ('rows', 'data', 'body', 'cells') if isinstance(table.get(k), list)), None)
        if body is not None:
            return ([cells(header)] if header else []) + _table_rows(body)
    elif isinstance(table, list):
        if all(isinstance(row, list) for row in table):
            return [cells(row) for row in table]
        if table and all(isinstance(row, dict) for row in table):
            keys = list(dict.fromkeys(key for row in table for key in row))
            return [cells(keys)] + [cells(row.get(key) for key in keys) for row in table]
    return [json.dumps(table, ensure_ascii=False)] if table else []


def format_section(value):
    """Number ordered items and expand each table row without summarizing."""
    if not isinstance(value, list):
        return value if isinstance(value, str) and value.strip() else ''
    lines = []
    for item in value:
        content = item.get('content') or ''
        rows = _table_rows(item.get('table_json'))
        text = '\n'.join(part for part in [content, *rows] if part.strip())
        if text:
            lines.append(f'{len(lines) + 1}. {text}')
    return '\n'.join(lines)


def format_title(title, level):
    return f'{title}〔{LEVEL_LABEL[level]}〕'


_packages = {}
_load_lock = RLock()


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        source = manifest['source']
        self.source_label = ' · '.join(filter(None, [source.get('database'), *source['websites'],
                                                    manifest['data_license'], self.version]))
        self._cache_key = None
        self._lookup_lock = RLock()
        self._names = None

    def close(self):
        with _load_lock:
            if _packages.get(self._cache_key) is self:
                del _packages[self._cache_key]
            self.conn.close()

    def by_approval(self, approval_number) -> list[dict]:
        """Return candidates only; matching and selection belong to the caller."""
        number = _approval_number(approval_number)
        rows = self.conn.execute('SELECT DISTINCT l.* FROM labels l JOIN approvals a '
                                 'ON a.label_id=l.label_id WHERE a.approval_number=? ORDER BY l.label_id',
                                 (number,))
        return [dict(row) for row in rows]

    def by_name(self, name) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            'SELECT * FROM labels WHERE generic_name=? ORDER BY label_id', (name,))]

    def section(self, label_id, section) -> list[dict] | str | None:
        """Return ordered items (decoded tables), or the full section text, or None."""
        rows = self.conn.execute('SELECT item_no,content,table_json FROM items '
                                 'WHERE label_id=? AND section=? ORDER BY item_no', (label_id, section))
        items = [dict(row) for row in rows]
        if items:
            for item in items:
                if item['table_json'] is not None:
                    item['table_json'] = json.loads(item['table_json'])
            return items
        row = self.conn.execute('SELECT text FROM sections WHERE label_id=? AND section=?',
                                (label_id, section)).fetchone()
        return row[0] if row is not None else None

    def _index(self):
        with self._lookup_lock:
            if self._names is not None:
                return
            names, ingredients = {}, {}
            products = {row['label_id']: dict(row) for row in self.conn.execute('SELECT * FROM labels ORDER BY label_id')}
            for product in products.values():
                base, form, _ = name_form(product['generic_name'])
                product['_form'] = form or product['dosage_form']
                names.setdefault(base, []).append(product)
            for row in self.conn.execute('SELECT li.label_id,i.name FROM label_ingredients li '
                                         'JOIN ingredients i ON i.ingredient_id=li.ingredient_id ORDER BY li.label_id,i.name'):
                name = norm(row['name'])
                if len(name) >= 2:
                    ingredients.setdefault(name, {})[row['label_id']] = products[row['label_id']]
            self._ingredients = ingredients
            self._names = names

    def find(self, row, sections) -> dict:
        """Choose one product at the first matching level, then deliver its sections."""
        sections = list(dict.fromkeys(sections))
        base, form, _ = name_form(row.get('name'))
        empty = dict(results=[], reason_codes=['no_drug_label'], selection={})
        if not base:
            return empty
        self._index()
        requested_route = route(row.get('route'))

        def allowed(product, ingredient_level=False):
            return (bool(form) and not ingredient_level) or route_matches_form(product['_form'], requested_route)

        exact = [product for product in self._names.get(base, []) if allowed(product)
                 and (not form or norm(form) == norm(product['_form']))]
        approval_ids = {p['label_id'] for p in self.by_approval(row['approval_number'])} if row.get('approval_number') else set()
        candidates = [p for p in exact if p['label_id'] in approval_ids]
        level = 'approval'
        if not candidates:
            spec = _spec(row.get('specification'))
            candidates = [p for p in exact if spec and any(_spec(r[0]) == spec for r in self.conn.execute(
                'SELECT specification FROM specs WHERE label_id=? ORDER BY ordinal', (p['label_id'],)))]
            level = 'name_spec'
        if not candidates:
            candidates, level = exact, 'name'
        if not candidates:
            # A different product: a stated dosage form still limits it to the same route.
            if form and not requested_route:
                requested_route = next((r for r in ('oral', 'iv') if route_matches_form(form, r)), None)
            matched = [name for name, products in self._ingredients.items()
                       if base.startswith(name) and any(allowed(p, True) for p in products.values())]
            longest = max(map(len, matched), default=0)
            candidates = list({p['label_id']: p for name in matched if len(name) == longest
                               for p in self._ingredients[name].values() if allowed(p, True)}.values())
            level = 'ingredient'
        if not candidates:
            return empty
        content = {p['label_id']: {section: format_section(self.section(p['label_id'], section))
                                 for section in sections} for p in candidates}

        def order(product):
            date = product['revised_at'] or product['approved_at'] or ''
            parts = [int(n) for n in re.findall(r'\d+', date)[:3]]
            date_key = tuple(-n for n in (parts + [0, 0, 0])[:3])
            return (-sum(bool(text) for text in content[product['label_id']].values()), date_key, product['label_id'])

        chosen = min(candidates, key=order)
        label_id = chosen['label_id']
        missing = [section for section, text in content[label_id].items() if not text]
        selection = dict(level=level, candidates=len(candidates), label_id=label_id,
                         package_version=self.version, missing_sections=missing)
        approvals = [dict(r) for r in self.conn.execute('SELECT * FROM approvals WHERE label_id=? ORDER BY ordinal', (label_id,))]
        # Prefer the supplied number's printed form; otherwise keep export order.
        if level == 'approval':
            normalized = _approval_number(row['approval_number'])
            approvals.sort(key=lambda a: a['approval_number'] != normalized)
        printed = (approvals[0]['original'] or approvals[0]['approval_number']) if approvals else '无文号'
        title = format_title(f"{chosen['generic_name']}（{chosen['manufacturer'] or '未提供'}，{printed}）", level)
        locator = dict(provider='package', level=level, label_id=label_id, candidates=len(candidates),
                       package_version=self.version, source=self.source_label)
        results = [dict(title=title, section=section, page_no=None, text=text,
                        source_ref=f'label:{self.version}:{label_id}#{section}', locator=dict(locator))
                   for section, text in content[label_id].items() if text]
        return dict(results=results, reason_codes=['section_heading_missing'] if missing else [], selection=selection)


def load(path=None) -> Package | None:
    path = path if path is not None else os.environ.get('CHECK_RUNNER_LABEL_PACKAGE')
    if not path:
        return None
    path = Path(path).resolve()
    with _load_lock:
        manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        cache_key = (path, manifest.get('sqlite_sha256'))
        if cache_key in _packages:
            return _packages[cache_key]
        digest = hashlib.sha256()
        try:
            with (path / 'labels.sqlite').open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
        except FileNotFoundError as exc:
            raise ValueError('label_package_hash_mismatch') from exc
        if digest.hexdigest() != manifest.get('sqlite_sha256'):
            raise ValueError('label_package_hash_mismatch')
        conn = sqlite3.connect((path / 'labels.sqlite').as_uri() + '?mode=ro',
                               uri=True, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            package = Package(conn, manifest)
        except Exception:
            conn.close()
            raise
        package._cache_key = cache_key
        _packages[cache_key] = package
        return package
