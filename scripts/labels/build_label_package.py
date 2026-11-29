"""Build a versioned, read-only label package from JSON, JSONL, or XLSX."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import unicodedata


SECTION_FIELDS = (
    '成份', '性状', '作用类别', '适应症', '规格', '用法用量', '不良反应', '禁忌',
    '警告', '注意事项', '孕妇及哺乳期妇女用药', '儿童用药', '老年用药',
    '特殊人群用药_其他', '药物相互作用', '药物过量', '临床试验', '临床研究',
    '临床药理', '药理毒理', '非临床毒理', '药代动力学', '药物滥用和依赖性',
    '药学研究', '贮藏', '包装', '有效期', '执行标准',
)
IDENTITY_FIELDS = ('通用名称', '商品名称', '英文名称', '企业名称', '持有人名称',
                   '剂型', '来源URL', '抓取时间', '核准日期', '说明书修订日期')
CLASS_FIELDS = ('一级分类', '二级分类', '三级分类', '成分')
BARE_APPROVAL_PREFIXES = frozenset({'H', 'Z', 'S', 'B', 'J', 'X', 'HC', 'HJ', 'SJ', 'ZJ', 'SC', 'ZC'})
APPROVAL_LIST_SEPARATOR = re.compile(r'[\s,、/]*(?:[及和与]\s*)?(?:\(\d+\)\s*)?')
OTHER_IDENTIFIER = r'注册标准|执行标准|标准号|标准编号|批号|批件号|备案号|受理号|许可证号|医疗器械注册'


def _version(main):
    merged_ids = main.get('合并来源记录ID')
    if merged_ids is not None and not isinstance(merged_ids, str):
        merged_ids = json.dumps(merged_ids, ensure_ascii=False)
    return (main.get('版本组'), {'是': 1, '否': 0}.get(main.get('是否主版本')),
            merged_ids)


def _export_records(source, source_info):
    """Read the existing nested export without interpreting its source text."""
    with source.open(encoding='utf-8-sig') as stream:
        if source.suffix.lower() == '.jsonl':
            # Per-record JSONL has no export envelope, so its database name remains unknown.
            records = (json.loads(line) for line in stream if line.strip())
        else:
            export = json.load(stream)
            source_info['database'] = export.get('meta', {}).get('db')
            records = export['说明书']
        for record in records:
            main = record['主表']
            website, record_id = main['来源网站'], str(main['记录ID'])
            if not website or not record_id:
                raise ValueError('label_source_invalid')
            conclusion = (record.get('质检') or {}).get('结论') or '未提供'
            categories = record.get('分类路径') or []
            yield dict(
                website=website, label_id=website + ':' + record_id, record_id=record_id,
                qc_result=conclusion, identity=[main.get(key) for key in IDENTITY_FIELDS],
                version=_version(main),
                sections=[(key, main[key]) for key in SECTION_FIELDS
                          if isinstance(main.get(key), str) and main[key].strip()],
                items=[(item['字段名'], item['条目序号'], item.get('内容'), item.get('表格JSON'))
                       for item in record.get('章节条目', []) if item['字段名'] in SECTION_FIELDS],
                specs=[(spec['序号'], spec.get('规格')) for spec in record.get('规格列表', [])],
                approvals=[(approval['序号'], approval.get('规格'), approval.get('文号类型'),
                            approval['批准文号'], approval.get('原文'))
                           for approval in record.get('批准文号列表', [])],
                ingredients=[(path['成分ID'], path.get('成分名称'), path.get('英文名称'))
                             for path in categories if path.get('成分ID')],
                categories=[(path.get('一级分类'), path.get('二级分类'), path.get('三级分类'),
                             path.get('成分ID')) for path in categories],
            )


def _cell(value):
    return str(value) if value is not None and str(value).strip() else None


def _excel_approvals(text):
    from app.services.label_approval import APPROVAL_PREFIX

    # A printed prefix can follow a specification unit or the previous number directly.
    tokens = re.compile(
        rf'(?:(?P<kind>{APPROVAL_PREFIX})[\]】》\s:]*|(?<![A-Z0-9]))'
        r'(?P<value>(?P<letters>[A-Z]{1,2})\s*[0-9]{8})(?![A-Z0-9])', re.I)
    seen = set()
    for clause in re.split(r'[;。]+', unicodedata.normalize('NFKC', text or '')):
        end, approvals = 0, True
        for match in tokens.finditer(clause):
            kind, value, letters = match.group('kind', 'value', 'letters')
            context = clause[end:match.start()]
            end = match.end()
            if kind:
                approvals = not re.search(OTHER_IDENTIFIER, context)
            elif not APPROVAL_LIST_SEPARATOR.fullmatch(context):
                approvals = bool(re.fullmatch(r'[\s,、]*(?:【|\[)?(?:药品)?批准文号[】\]\s:]*', context))
            if not kind and re.match(rf'\s*[(\[【](?:{OTHER_IDENTIFIER})', clause[end:]):
                approvals = False
            if not approvals or (not kind and letters.upper() not in BARE_APPROVAL_PREFIXES):
                continue
            normalized = _approval_number(value, kind)
            if normalized not in seen:
                seen.add(normalized)
                yield len(seen), None, kind, value, (kind or '') + value


def _excel_records(sources):
    from openpyxl import load_workbook
    from app.services.material_blocks.label_catalog import name_form

    required = {'来源网站', '记录ID', '通用名称', '批准文号', '是否主版本', '版本组', 'QC状态'}
    for source in sources:
        workbook = load_workbook(source, read_only=True, data_only=True)
        try:
            sheet = workbook['说明书']
            rows = iter(sheet.values)
            columns = next(rows, ())
            if not required.issubset(columns) or len(set(columns)) != len(columns):
                raise ValueError(f'label_excel_header_invalid:{source.name}')
            for line, values in enumerate(rows, 2):
                row = dict(zip(columns, values))
                if all(value is None for value in values):
                    continue
                website, record_id, name = (_cell(row[key]) for key in ('来源网站', '记录ID', '通用名称'))
                if not all((website, record_id, name)) or row['是否主版本'] not in ('是', '否'):
                    raise ValueError(f'label_excel_row_invalid:{source.name}:{line}')
                row['剂型'] = _cell(row.get('剂型')) or name_form(name)[1]
                levels = tuple(_cell(row.get(key)) for key in CLASS_FIELDS)
                ingredient = levels[-1]
                sections = [(key, row[key]) for key in (*SECTION_FIELDS, '批准文号')
                            if isinstance(row.get(key), str) and row[key].strip()]
                if any(levels):
                    sections.append(('分类路径', '\n'.join(f'{key}：{value}'
                                                          for key, value in zip(CLASS_FIELDS, levels) if value)))
                spec = _cell(row.get('规格'))
                yield dict(
                    website=website, label_id=f'{website}:{record_id}', record_id=record_id,
                    qc_result=_cell(row['QC状态']) or '未提供',
                    identity=[_cell(row.get(key)) for key in IDENTITY_FIELDS],
                    version=_version(row), sections=sections, items=[],
                    specs=[(1, spec)] if spec else [],
                    approvals=_excel_approvals(_cell(row['批准文号'])),
                    ingredients=[(ingredient, ingredient, None)] if ingredient else [],
                    categories=[(*levels[:3], ingredient)] if any(levels) else [],
                )
        finally:
            workbook.close()


def _approval_number(value, approval_type):
    value = re.sub(r'\s+', '', value).upper()
    # The export supplies the prefix separately; also accept the common printed forms.
    for prefix in (approval_type, '国药准字', '进口药品注册证号', '医药产品注册证号', '分装批准文号'):
        if prefix:
            prefix = re.sub(r'\s+', '', prefix).upper()
            if value.startswith(prefix):
                value = value[len(prefix):].lstrip(':：')
    return value


def _sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def build(source, out, *, package_version):
    sources = [Path(p) for p in source] if isinstance(source, (tuple, list)) else [Path(source)]
    if len(sources) == 1 and sources[0].is_dir():
        sources = sorted(p for p in sources[0].iterdir() if p.suffix.lower() == '.xlsx' and not p.name.startswith('~$'))
    excel = bool(sources) and all(p.suffix.lower() == '.xlsx' for p in sources)
    if not excel and len(sources) != 1:
        raise ValueError('label_input_requires_json_jsonl_or_xlsx')
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    database = out / 'labels.sqlite'
    if database.exists():
        raise FileExistsError(database)
    source_info = dict(database=None, websites=[])
    if excel:
        input_files = [{'name': p.name, 'sha256': _sha256(p)} for p in sources]
        source_info.update(format='xlsx', files=input_files,
            description='药师审核宽表。含原表正文及分类列，缺原始 JSON、章节条目、结构化表格和规格清单。'
                        '规格原栏单独保留，不推断批准文号与规格的对应关系。'
                        '批准文号原栏保留，仅明确识别的号码进入精确查找索引。')
        input_sha256 = hashlib.sha256(json.dumps(input_files, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        records = _excel_records(sources)
    else:
        input_sha256 = _sha256(sources[0])
        records = _export_records(sources[0], source_info)
    skipped, websites, seen = Counter(), set(), set()
    # Stage on the same filesystem. No partial package survives a failed build.
    with tempfile.TemporaryDirectory(prefix='.label-build-', dir=out) as staging:
        staging = Path(staging)
        conn = sqlite3.connect(staging / 'labels.sqlite')
        try:
            with conn:
                conn.executescript('''
                    CREATE TABLE labels (
                        label_id TEXT PRIMARY KEY, website TEXT NOT NULL, record_id TEXT NOT NULL,
                        generic_name TEXT, trade_name TEXT, english_name TEXT, manufacturer TEXT,
                        holder TEXT, dosage_form TEXT, source_url TEXT, fetched_at TEXT,
                        approved_at TEXT, revised_at TEXT, qc_result TEXT NOT NULL,
                        version_group TEXT, is_primary INTEGER, merged_record_ids TEXT);
                    CREATE TABLE sections (label_id TEXT, section TEXT, text TEXT,
                                           PRIMARY KEY(label_id,section));
                    CREATE TABLE items (label_id TEXT, section TEXT, item_no INTEGER,
                                        content TEXT, table_json TEXT,
                                        PRIMARY KEY(label_id,section,item_no));
                    CREATE TABLE specs (label_id TEXT, ordinal INTEGER, specification TEXT,
                                        PRIMARY KEY(label_id,ordinal));
                    CREATE TABLE approvals (label_id TEXT, ordinal INTEGER, specification TEXT,
                                            approval_type TEXT, approval_number TEXT, original TEXT,
                                            PRIMARY KEY(label_id,ordinal));
                    CREATE TABLE ingredients (ingredient_id TEXT PRIMARY KEY, name TEXT, english_name TEXT);
                    CREATE TABLE label_ingredients (label_id TEXT, ingredient_id TEXT,
                                                    PRIMARY KEY(label_id,ingredient_id));
                    CREATE TABLE label_categories (label_id TEXT, level_one TEXT, level_two TEXT,
                                                   level_three TEXT, ingredient_id TEXT);
                    CREATE INDEX labels_name ON labels(generic_name);
                    CREATE INDEX approvals_number ON approvals(approval_number);
                ''')
                for record in records:
                    label_id = record['label_id']
                    if label_id in seen:
                        raise ValueError('label_duplicate_id')
                    seen.add(label_id)
                    websites.add(record['website'])
                    if record['qc_result'] not in ('通过', '已修正'):
                        skipped[record['qc_result']] += 1
                        continue
                    conn.execute('INSERT INTO labels VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                 [label_id, record['website'], record['record_id'],
                                  *record['identity'], record['qc_result'], *record['version']])
                    conn.executemany('INSERT INTO sections VALUES (?,?,?)',
                                     [(label_id, *section) for section in record['sections']])
                    conn.executemany('INSERT INTO items VALUES (?,?,?,?,?)',
                                     [(label_id, section, number, content,
                                       json.dumps(table, ensure_ascii=False, sort_keys=True)
                                       if table is not None else None)
                                      for section, number, content, table in record['items']])
                    conn.executemany('INSERT INTO specs VALUES (?,?,?)',
                                     [(label_id, *spec) for spec in record['specs']])
                    conn.executemany('INSERT INTO approvals VALUES (?,?,?,?,?,?)',
                                     [(label_id, number, spec, kind, _approval_number(value, kind), original)
                                      for number, spec, kind, value, original in record['approvals']])
                    for ingredient_id, name, english_name in record['ingredients']:
                        conn.execute('INSERT INTO ingredients VALUES (?,?,?) '
                                     'ON CONFLICT(ingredient_id) DO UPDATE SET '
                                     'name=COALESCE(ingredients.name,excluded.name), '
                                     'english_name=COALESCE(ingredients.english_name,excluded.english_name)',
                                     (ingredient_id, name, english_name))
                        conn.execute('INSERT OR IGNORE INTO label_ingredients VALUES (?,?)',
                                     (label_id, ingredient_id))
                    conn.executemany('INSERT INTO label_categories VALUES (?,?,?,?,?)',
                                     [(label_id, *category) for category in record['categories']])
                counts = {table: conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                          for table in ('labels', 'sections', 'items', 'approvals', 'ingredients')}
                if excel:
                    counts.update(
                        primary_labels=conn.execute('SELECT COUNT(*) FROM labels WHERE is_primary=1').fetchone()[0],
                        approval_numbers=conn.execute('SELECT COUNT(DISTINCT approval_number) FROM approvals').fetchone()[0],
                        generic_names=conn.execute('SELECT COUNT(DISTINCT generic_name) FROM labels').fetchone()[0],
                        classified_labels=conn.execute('SELECT COUNT(DISTINCT label_id) FROM label_categories '
                            'WHERE COALESCE(level_one,level_two,level_three) IS NOT NULL').fetchone()[0],
                        nonempty_sections=dict(conn.execute('SELECT section,COUNT(*) FROM sections GROUP BY section')),
                    )
        finally:
            conn.close()
        source_info['websites'] = sorted(websites)
        counts['skipped_by_qc'] = dict(sorted(skipped.items()))
        manifest = dict(schema='label_package/v1', package_version=package_version,
                        source=source_info, data_license='未确认（待商务确认）',
                        built_at=datetime.now(timezone.utc).isoformat(), input_sha256=input_sha256,
                        sqlite_sha256=_sha256(staging / 'labels.sqlite'), counts=counts)
        (staging / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                              encoding='utf-8')
        if database.exists():
            raise FileExistsError(database)
        os.rename(staging / 'labels.sqlite', database)
        os.replace(staging / 'manifest.json', out / 'manifest.json')
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, nargs='+', type=Path,
                        help='one JSON/JSONL export, XLSX files, or one directory of XLSX files')
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--package-version', required=True)
    args = parser.parse_args()
    manifest = build(args.source, args.out, package_version=args.package_version)
    print(json.dumps(manifest['counts'], ensure_ascii=False))


if __name__ == '__main__':
    # With python -I, use this checkout's trusted application code, never the
    # environment's editable checkout or a module relative to the input files.
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
    main()
