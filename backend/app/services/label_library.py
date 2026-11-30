"""Read-only label packages, ranked product lookup and source text delivery."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import RLock

from app.services.label_approval import approval_authority, approval_number as normalize_approval_number
from app.services.material_blocks.label_catalog import (
    canonical_form, name_family, name_form, name_variants, norm, route, route_matches_form,
    name_matching_key, unresolved_name_notes, variant_form_matches,
)
from app.services.label_specification import specifications_match


LEVEL_LABEL = {
    'hospital': '本院已确认说明书',
    'approval': '批准文号一致',
    'name_spec': '通用名和规格一致',
    'name': '通用名一致，规格未对上或未提供',
    'name_variant': '去除名称前导规格后匹配，仅供类别核对',
    'form_variant': '注射剂型写法不同，仅供类别核对',
    'ingredient': '仅成分一致，非同一产品，仅供参考',
}
VARIANT_LEVELS = frozenset(('name_variant', 'form_variant'))

REASON_LABELS = {
    'no_drug_label': '没找到这个药的说明书',
    'label_package_unavailable': '说明书数据包未安装',
    'section_heading_missing': '说明书缺所需章节',
}

QA_SECTION_RULES = (
    (('合用', '一起', '同服', '相互作用'), '药物相互作用'),
    (('剂量', '用量', '用法', '怎么吃', '怎么用', '如何用', '服用', '一次', '每日'), '用法用量'),
    (('孕', '哺乳'), '孕妇及哺乳期妇女用药'),
    (('儿童', '小儿'), '儿童用药'),
    (('老年', '老人'), '老年用药'),
    (('禁忌', '禁用', '不能用'), '禁忌'),
    (('副作用', '不良反应'), '不良反应'),
    (('适应症', '治什么', '用于'), '适应症'),
    (('注意',), '注意事项'),
)
QA_DEFAULT_SECTIONS = ('适应症', '用法用量', '禁忌', '药物相互作用')


def section_references(text):
    """Sections a label section defers to, e.g. "请参见【用法用量】"."""
    return list(dict.fromkeys(re.findall(r'(?:参见|详见|参阅|见)\s*【([^】]{2,20})】', text or '')))


def qa_sections(question):
    return [section for words, section in QA_SECTION_RULES if any(w in question for w in words)] or list(QA_DEFAULT_SECTIONS)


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


# Browse presentation only; matching and QA section selection do not use this order.
BROWSE_SECTION_ORDER = (
    ('警告',), ('药品名称',), ('成份', '成分'), ('性状',), ('作用类别',),
    ('适应症', '适应证', '功能主治'), ('规格',), ('用法用量',), ('不良反应',),
    ('禁忌',), ('注意事项',), ('孕妇及哺乳期妇女用药',), ('儿童用药',),
    ('老年用药',), ('特殊人群用药_其他',), ('药物相互作用',), ('药物过量',),
    ('临床试验', '临床研究'), ('临床药理',), ('药理毒理',), ('非临床毒理',),
    ('药代动力学',), ('药物滥用和依赖性',), ('药学研究',), ('贮藏',),
    ('包装',), ('有效期',), ('执行标准',), ('批准文号',), ('上市许可持有人',),
    ('生产企业',), ('核准日期',), ('修改日期',),
)
_SECTION_ALIASES = {name: group for group in BROWSE_SECTION_ORDER for name in group}


def section_aliases(name):
    """Every spelling of one label heading (成份/成分); an unknown name stands alone."""
    return _SECTION_ALIASES.get(name, (name,))


def variant_sections(sections):
    """A different strength or formulation cannot supply product directions."""
    return [section for section in (sections or ()) if section in
            ('成份', '成分', '药理毒理', '分类路径', '作用类别')]


def _browse_table(table):
    """Restore known export table shapes as cells; preserve unknown JSON verbatim."""
    def cell(value):
        if value is None:
            return ''
        return json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)

    if isinstance(table, dict):
        header = next((table[k] for k in ('header', 'headers', 'columns') if isinstance(table.get(k), list)), None)
        body = next((table[k] for k in ('rows', 'data', 'body', 'cells') if isinstance(table.get(k), list)), None)
        if body is not None:
            return ([[cell(c) for c in header]] if header else []) + _browse_table(body)
    elif isinstance(table, list):
        if all(isinstance(row, list) for row in table):
            return [[cell(c) for c in row] for row in table]
        if table and all(isinstance(row, dict) for row in table):
            keys = list(dict.fromkeys(key for row in table for key in row))
            return [keys] + [[cell(row.get(key)) for key in keys] for row in table]
    return [[cell(table)]] if table is not None else []


class Package:
    def __init__(self, conn, manifest):
        self.conn = conn
        self.version = manifest['package_version']
        self.sqlite_sha256 = manifest['sqlite_sha256']
        self.data_license = manifest['data_license']
        source = manifest['source']
        self.source_label = ' · '.join(filter(None, [source.get('database'), *source['websites'],
                                                    manifest['data_license'], self.version]))
        self._cache_key = None
        self._lookup_lock = RLock()
        self._lookup_indexes = {}

    def close(self):
        with _load_lock:
            if _packages.get(self._cache_key) is self:
                del _packages[self._cache_key]
            self.conn.close()

    def by_approval(self, approval_number) -> list[dict]:
        """Return candidates only; matching and selection belong to the caller."""
        number = normalize_approval_number(approval_number)
        rows = self.conn.execute('SELECT DISTINCT l.* FROM labels l JOIN approvals a '
                                 'ON a.label_id=l.label_id WHERE a.approval_number=? ORDER BY l.label_id',
                                 (number,))
        return [dict(row) for row in rows]

    def by_name(self, name) -> list[dict]:
        return [dict(row) for row in self.conn.execute(
            'SELECT * FROM labels WHERE generic_name=? ORDER BY label_id', (name,))]

    def package_info(self):
        return dict(available=True, package_version=self.version, data_license=self.data_license,
                    source_label=self.source_label,
                    label_count=self.conn.execute('SELECT COUNT(*) FROM labels').fetchone()[0])

    def _browse_metadata(self, product):
        label_id = product['label_id']
        return dict(product,
                    specs=[row[0] for row in self.conn.execute(
                        'SELECT specification FROM specs WHERE label_id=? ORDER BY ordinal', (label_id,))],
                    approvals=[row[0] for row in self.conn.execute(
                        "SELECT COALESCE(NULLIF(original,''),approval_number) FROM approvals "
                        'WHERE label_id=? ORDER BY ordinal', (label_id,))])

    def browse_labels(self, q='', limit=20, offset=0):
        """Literal substring search, independent from product identity matching."""
        q = q.strip()
        where, params = '', []
        if q:
            pattern = '%' + q.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            approval = normalize_approval_number(q)
            approval_pattern = '%' + approval.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
            where = """ WHERE (l.generic_name LIKE ? ESCAPE '\\' OR l.trade_name LIKE ? ESCAPE '\\'
                OR l.english_name LIKE ? ESCAPE '\\'
                OR EXISTS (SELECT 1 FROM label_ingredients li JOIN ingredients i
                    ON i.ingredient_id=li.ingredient_id WHERE li.label_id=l.label_id
                    AND (i.name LIKE ? ESCAPE '\\' OR i.english_name LIKE ? ESCAPE '\\'))
                OR EXISTS (SELECT 1 FROM approvals a WHERE a.label_id=l.label_id
                    AND (a.approval_number LIKE ? ESCAPE '\\' OR a.original LIKE ? ESCAPE '\\'
                        OR (? <> '' AND a.approval_number LIKE ? ESCAPE '\\'))))"""
            params = [pattern] * 7 + [approval, approval_pattern]
        total = self.conn.execute('SELECT COUNT(*) FROM labels l' + where, params).fetchone()[0]
        rows = self.conn.execute(
            'SELECT l.label_id,l.generic_name,l.trade_name,l.manufacturer FROM labels l' + where
            + ' ORDER BY l.generic_name COLLATE NOCASE,l.label_id LIMIT ? OFFSET ?', [*params, limit, offset])
        return dict(items=[self._browse_metadata(dict(row)) for row in rows], total=total,
                    limit=limit, offset=offset, package_version=self.version)

    def browse_detail(self, label_id):
        row = self.conn.execute('SELECT * FROM labels WHERE label_id=?', (label_id,)).fetchone()
        if row is None:
            return None
        product = self._browse_metadata(dict(row))
        product['ingredients'] = [dict(row) for row in self.conn.execute(
            'SELECT i.name,i.english_name FROM label_ingredients li JOIN ingredients i '
            'ON i.ingredient_id=li.ingredient_id WHERE li.label_id=? ORDER BY li.rowid', (label_id,))]
        # Preserve insertion order for unknown headings. Item-only headings follow
        # headings in sections, in their own first-insertion order.
        names = list(dict.fromkeys(
            [row[0] for row in self.conn.execute(
                'SELECT section FROM sections WHERE label_id=? ORDER BY rowid', (label_id,))]
            + [row[0] for row in self.conn.execute(
                'SELECT section FROM items WHERE label_id=? ORDER BY rowid', (label_id,))]))
        ranks = {name: rank for rank, group in enumerate(BROWSE_SECTION_ORDER) for name in group}
        names.sort(key=lambda name: ranks.get(name, len(BROWSE_SECTION_ORDER)))
        sections = []
        for name in names:
            value = self.section(label_id, name)
            sections.append(dict(section=name, text=value if isinstance(value, str) else None,
                                 items=[dict(item_no=item['item_no'], content=item['content'],
                                             table_rows=_browse_table(item.get('table_json')))
                                        for item in value] if isinstance(value, list) else []))
        # Older packages have no display-only metadata table.
        if self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='label_source_metadata'").fetchone():
            metadata = self.conn.execute(
                'SELECT source_category,classification_tree_reference,specification_variants_json '
                'FROM label_source_metadata WHERE label_id=?', (label_id,)).fetchone()
            if metadata:
                category, reference, variants = metadata
                product['source_metadata'] = dict(source_category=category, classification_tree_reference=reference,
                                                  specification_variants=json.loads(variants) if variants else [])
        return dict(product, sections=sections, package_version=self.version)

    def vocabulary(self):
        """Names locate candidates; they do not confirm a product identity."""
        with self._lookup_lock:
            if not hasattr(self, '_vocabulary'):
                names = {}
                for row in self.conn.execute('SELECT generic_name,trade_name FROM labels ORDER BY label_id'):
                    for name in row:
                        if name and len(name.strip()) >= 2:
                            names.setdefault(name.strip(), set()).add(row['generic_name'])
                for row in self.conn.execute('SELECT name FROM ingredients ORDER BY ingredient_id'):
                    if row['name'] and len(row['name'].strip()) >= 2:
                        names.setdefault(row['name'].strip(), set()).add(row['name'].strip())
                self._vocabulary = names
            return self._vocabulary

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
        strategy = name_matching_key()
        with self._lookup_lock:
            if strategy in self._lookup_indexes:
                return self._lookup_indexes[strategy]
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
            self._lookup_indexes[strategy] = (names, ingredients)
            return names, ingredients

    def find(self, row, sections, *, exact_approval=False, allow_variants=False) -> dict:
        """Choose one product at the first matching level, then deliver its sections."""
        sections = list(dict.fromkeys(sections))
        base, form, notes = name_form(row.get('name'))
        empty = dict(results=[], reason_codes=['no_drug_label'], selection={})
        if not base:
            return empty
        indexed_names, indexed_ingredients = self._index()
        requested_route = route(row.get('route'))

        def allowed(product, ingredient_level=False):
            return (bool(form) and not ingredient_level) or route_matches_form(product['_form'], requested_route)

        names = [base] if base != name_family(base) else [n for n in indexed_names if name_family(n) == base]
        exact = [product for name in names for product in indexed_names.get(name, []) if allowed(product)
                 and (not form or norm(form) == norm(product['_form']))]
        approval_ids = {p['label_id'] for p in self.by_approval(row['approval_number'])} if row.get('approval_number') else set()
        candidates = [p for p in exact if p['label_id'] in approval_ids]
        level = 'approval'
        if candidates:
            number = row['approval_number']
            wanted = approval_authority(number)
            matched = {p['label_id'] for p in candidates}
            authorities = {}
            for entry in self.conn.execute('SELECT label_id,approval_type,original FROM approvals WHERE approval_number=?',
                                           (normalize_approval_number(number),)):
                if entry['label_id'] in matched:
                    kind = approval_authority(entry['approval_type']) or approval_authority(entry['original'])
                    if kind:
                        authorities.setdefault(entry['label_id'], set()).add(kind)
            known = set().union(*authorities.values())
            if wanted and known - {wanted}:
                candidates = [p for p in candidates if wanted in authorities.get(p['label_id'], set())]
            elif not wanted and len(known) > 1:
                return dict(results=[], reason_codes=['needs_product_confirmation'], selection={})
        if exact_approval and not candidates:
            return empty
        if not candidates:
            spec = row.get('specification')
            candidates = [p for p in exact if spec and specifications_match(spec, [r[0] for r in self.conn.execute(
                'SELECT specification FROM specs WHERE label_id=? ORDER BY ordinal', (p['label_id'],))])]
            level = 'name_spec'
        if not candidates:
            candidates, level = exact, 'name'
        if (base == name_family(base) and
                len({name_form(p['generic_name'])[0] for p in candidates}) > 1):
            return dict(results=[], reason_codes=['needs_product_confirmation'], selection={})
        explicit_form = canonical_form(row.get('dosage_form'))
        if (not candidates and allow_variants and not unresolved_name_notes(notes)
                and not (row.get('approval_number') or row.get('ingredient_qualifier'))
                and (not explicit_form or not form or norm(explicit_form) == norm(form))):
            variant_route = row.get('route_raw') or row.get('route')
            for variant_level, stem, variant_form in name_variants(base, form or explicit_form):
                candidates = [p for p in indexed_names.get(stem, [])
                              if not unresolved_name_notes(name_form(p['generic_name'])[2])
                              and variant_form_matches(variant_form, p['_form'], variant_route)]
                if candidates:
                    level = variant_level
                    break
        if not candidates:
            # A different product: a stated dosage form still limits it to the same route.
            if form and not requested_route:
                requested_route = next((r for r in ('oral', 'iv') if route_matches_form(form, r)), None)
            matched = [name for name, products in indexed_ingredients.items()
                       if base.startswith(name) and any(allowed(p, True) for p in products.values())]
            longest = max(map(len, matched), default=0)
            candidates = list({p['label_id']: p for name in matched if len(name) == longest
                               for p in indexed_ingredients[name].values() if allowed(p, True)}.values())
            level = 'ingredient'
        if not candidates:
            return empty
        def version_rank(product):
            # Older packages have no marker. Keep their existing tie breakers.
            return {1: 0, None: 1, 0: 2}[product.get('is_primary')]

        best_rank = min(map(version_rank, candidates))
        preferred = [p for p in candidates if version_rank(p) == best_rank]
        readable = set(variant_sections(sections)) if level in VARIANT_LEVELS else set(sections)
        content = {p['label_id']: {section: next((text for text in (format_section(self.section(p['label_id'], alias))
                                                                    for alias in section_aliases(section)) if text), '')
                                    if section in readable else ''
                                 for section in sections} for p in preferred}

        def order(product):
            date = product['revised_at'] or product['approved_at'] or ''
            parts = [int(n) for n in re.findall(r'\d+', date)[:3]]
            date_key = tuple(-n for n in (parts + [0, 0, 0])[:3])
            return (-sum(bool(text) for text in content[product['label_id']].values()), date_key, product['label_id'])

        chosen = min(preferred, key=order)
        label_id = chosen['label_id']
        missing = [section for section, text in content[label_id].items() if not text]
        selection = dict(level=level, candidates=len(candidates), label_id=label_id,
                         package_version=self.version, missing_sections=missing)
        approvals = [dict(r) for r in self.conn.execute('SELECT * FROM approvals WHERE label_id=? ORDER BY ordinal', (label_id,))]
        # Prefer the supplied number's printed form; otherwise keep export order.
        if level == 'approval':
            normalized = normalize_approval_number(row['approval_number'])
            approvals.sort(key=lambda a: a['approval_number'] != normalized)
        printed = (approvals[0]['original'] or approvals[0]['approval_number']) if approvals else '无文号'
        title = format_title(f"{chosen['generic_name']}（{chosen['manufacturer'] or '未提供'}，{printed}）", level)
        locator = dict(provider='package', level=level, label_id=label_id, candidates=len(candidates),
                       package_version=self.version, source=self.source_label)
        if chosen.get('is_primary') is not None:
            primary = bool(chosen['is_primary'])
            version = dict(is_primary=primary, version_group=chosen['version_group'],
                           record_id=chosen['record_id'], source_url=chosen['source_url'])
            selection['label_version'] = locator['label_version'] = version
            title += '〔主版本〕' if primary else '〔非主版本〕'
        results = [dict(title=title, section=section, page_no=None, text=text,
                        source_ref=f'label:{self.version}:{label_id}#{section}', locator=dict(locator))
                   for section, text in content[label_id].items() if text]
        return dict(results=results, reason_codes=['section_heading_missing'] if missing else [], selection=selection)


def load(path=None) -> Package | None:
    path = path if path is not None else (os.environ.get('LABEL_LIBRARY_PACKAGE') or os.environ.get('CHECK_RUNNER_LABEL_PACKAGE'))
    if not path:
        return None
    path = Path(path).resolve()
    with _load_lock:
        manifest = json.loads((path / 'manifest.json').read_text(encoding='utf-8'))
        database = path / 'labels.sqlite'
        try:
            stat = database.stat()
        except FileNotFoundError as exc:
            raise ValueError('label_package_hash_mismatch') from exc
        # Reuse verification only while both the bytes' file identity and the
        # manifest are unchanged, including a version/license-only upgrade.
        cache_key = (path, json.dumps(manifest, sort_keys=True),
                     stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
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
        # The standalone file is the hashed authority; never read unverified
        # WAL/journal sidecars as additional package content.
        conn = sqlite3.connect((path / 'labels.sqlite').as_uri() + '?mode=ro&immutable=1',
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
