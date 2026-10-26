"""Build a versioned, standalone read-only package from a nested export."""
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


def _export_records(source, source_info):
    """Export-format adapter; keep source field names and section selection here."""
    section_fields = (
        '成份', '性状', '作用类别', '适应症', '规格', '用法用量', '不良反应', '禁忌',
        '警告', '注意事项', '孕妇及哺乳期妇女用药', '儿童用药', '老年用药',
        '特殊人群用药_其他', '药物相互作用', '药物过量', '临床试验', '临床研究',
        '临床药理', '药理毒理', '非临床毒理', '药代动力学', '药物滥用和依赖性',
        '药学研究', '贮藏', '包装', '有效期', '执行标准',
    )
    identity_fields = ('通用名称', '商品名称', '英文名称', '企业名称', '持有人名称',
                       '剂型', '来源URL', '抓取时间', '核准日期', '说明书修订日期')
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
                qc_result=conclusion, identity=[main.get(key) for key in identity_fields],
                sections=[(key, main[key]) for key in section_fields
                          if isinstance(main.get(key), str) and main[key].strip()],
                items=[(item['字段名'], item['条目序号'], item.get('内容'), item.get('表格JSON'))
                       for item in record.get('章节条目', []) if item['字段名'] in section_fields],
                specs=[(spec['序号'], spec.get('规格')) for spec in record.get('规格列表', [])],
                approvals=[(approval['序号'], approval.get('规格'), approval.get('文号类型'),
                            approval['批准文号'], approval.get('原文'))
                           for approval in record.get('批准文号列表', [])],
                ingredients=[(path['成分ID'], path.get('成分名称'), path.get('英文名称'))
                             for path in categories if path.get('成分ID')],
                categories=[(path.get('一级分类'), path.get('二级分类'), path.get('三级分类'),
                             path.get('成分ID')) for path in categories],
            )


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
    source, out = Path(source), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    database = out / 'labels.sqlite'
    if database.exists():
        raise FileExistsError(database)
    source_info = dict(database=None, websites=[])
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
                        approved_at TEXT, revised_at TEXT, qc_result TEXT NOT NULL);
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
                for record in _export_records(source, source_info):
                    label_id = record['label_id']
                    if label_id in seen:
                        raise ValueError('label_duplicate_id')
                    seen.add(label_id)
                    websites.add(record['website'])
                    if record['qc_result'] not in ('通过', '已修正'):
                        skipped[record['qc_result']] += 1
                        continue
                    conn.execute('INSERT INTO labels VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                 [label_id, record['website'], record['record_id'],
                                  *record['identity'], record['qc_result']])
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
        finally:
            conn.close()
        source_info['websites'] = sorted(websites)
        counts['skipped_by_qc'] = dict(sorted(skipped.items()))
        manifest = dict(schema='label_package/v1', package_version=package_version,
                        source=source_info, data_license='未确认（待商务确认）',
                        built_at=datetime.now(timezone.utc).isoformat(), input_sha256=_sha256(source),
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
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--package-version', required=True)
    args = parser.parse_args()
    manifest = build(args.source, args.out, package_version=args.package_version)
    print(json.dumps(manifest['counts'], ensure_ascii=False))


if __name__ == '__main__':
    main()
