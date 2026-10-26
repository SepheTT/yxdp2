"""Generate a DDInter zh-map and review report from an explicit label package.

TXT: one name per line. CSV: zh_name (or name), optional approval_number and
specification. All inputs are UTF-8 (BOM accepted). No configured package fallback.
"""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys


# Direct CLI execution must use this checkout, including from another cwd.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'backend'))
from app.services import label_library


FIELDS = ('zh_name', 'ingredients_en', 'confirmed_by', 'note')
SALT_SUFFIXES = (
    'hydrochloride', 'hydrobromide', 'sulfate', 'sulphate', 'phosphate',
    'acetate', 'citrate', 'tartrate', 'maleate', 'fumarate', 'mesylate',
    'besylate', 'sodium', 'potassium', 'calcium', 'magnesium',
)
STATUS_LABELS = {
    'automatic': '自动生成', 'manual': '手工优先',
    'no_label': '无说明书', 'ingredient_only': '仅成分一致',
    'missing_english': '成分无英文名', 'ddi_missing': 'DDInter 无此成分',
}


def read_names(path):
    path = Path(path)
    with path.open(encoding='utf-8-sig', newline='') as stream:
        if path.suffix.lower() == '.csv':
            reader = csv.DictReader(stream)
            key = next((key for key in ('zh_name', 'name') if key in (reader.fieldnames or [])), None)
            if key is None:
                raise ValueError('names_csv_requires_zh_name_or_name')
            rows = [dict(name=(row.get(key) or '').strip(),
                         approval_number=(row.get('approval_number') or '').strip(),
                         specification=(row.get('specification') or '').strip()) for row in reader]
        else:
            rows = [dict(name=line.strip(), approval_number='', specification='') for line in stream]
    names = {}
    for row in rows:
        name = row['name']
        if not name:
            continue
        if name in names and names[name] != row:
            raise ValueError('names_conflicting_identity: ' + name)
        names[name] = row
    return list(names.values())


def read_manual(path, ddi_names):
    mappings = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if not set(FIELDS).issubset(reader.fieldnames or []):
            raise ValueError('ddi_map_invalid')
        for row in reader:
            if not (row.get('confirmed_by') or '').strip():
                raise ValueError('ddi_map_unconfirmed')
            try:
                ingredients = json.loads(row['ingredients_en'])
            except (ValueError, TypeError) as exc:
                raise ValueError('ddi_map_invalid') from exc
            name = row.get('zh_name') or ''
            if (not name.strip() or name != name.strip() or name in mappings
                    or not isinstance(ingredients, list)
                    or any(not isinstance(value, str) or value not in ddi_names for value in ingredients)):
                raise ValueError('ddi_map_invalid')
            mappings[name] = {key: row.get(key) or '' for key in FIELDS}
    return mappings


def match_english(english, ddi_index):
    key = english.strip().casefold()
    if key in ddi_index:
        return ddi_index[key], None
    for suffix in SALT_SUFFIXES:
        if key.endswith(' ' + suffix):
            match = ddi_index.get(key[:-len(suffix) - 1])
            if match:
                return match, suffix
    return None, None


def automatic_mapping(package, row, ddi_index):
    selection = package.find(row, [])['selection']
    level, label_id = selection.get('level'), selection.get('label_id')
    detail = dict(name=row['name'], label_id=label_id or '', level=level or '',
                  ingredients=[], conversions=[], detail='')
    if not label_id:
        return 'no_label', detail
    if level not in ('approval', 'name_spec', 'name'):
        return 'ingredient_only', detail
    ingredients = list(package.conn.execute(
        'SELECT i.name,i.english_name FROM label_ingredients li '
        'JOIN ingredients i ON i.ingredient_id=li.ingredient_id '
        'WHERE li.label_id=? ORDER BY i.ingredient_id', (label_id,)))
    if not ingredients or any(not (item['english_name'] or '').strip() for item in ingredients):
        detail['detail'] = '、'.join(item['name'] or '未命名成分' for item in ingredients
                                  if not (item['english_name'] or '').strip()) or '无成分记录'
        return 'missing_english', detail
    missing = []
    for item in ingredients:
        english = item['english_name'].strip()
        match, suffix = match_english(english, ddi_index)
        if match is None:
            missing.append(english)
            continue
        if match not in detail['ingredients']:
            detail['ingredients'].append(match)
        detail['conversions'].append(dict(english=english, target=match, suffix=suffix))
    if missing:
        detail['detail'] = '、'.join(missing)
        return 'ddi_missing', detail
    return 'automatic', detail


def cell(value):
    return str(value).replace('|', '\\|').replace('\r', ' ').replace('\n', ' ')


def render_report(package, names, manual, records):
    counts = Counter(record['status'] for record in records)
    attempts = Counter(record['auto_status'] for record in records)
    used = sorted({conversion['suffix'] for record in records for conversion in record['conversions']
                   if conversion['suffix']})
    lines = ['# 说明书库 → DDInter 药名对照报告', '',
             f'说明书包版本：{cell(package.version)}', f'说明书 SQLite SHA256：{package.sqlite_sha256}',
             '', '规则：只采用 approval / name_spec / name；仅成分一致待人工。',
             '英文名先忽略大小写精确匹配，再去一个盐名后缀重试；复方须全部成分匹配。',
             '同级多个说明书沿用 Package.find 的日期及编号排序，不合并不同产品成分。',
             '手工对照完整保留；未解决的药名不输出空数组（空数组表示人工确认无覆盖）。',
             'CSV 药名列：zh_name 或 name；可选 approval_number、specification。',
             '', '盐名后缀表：' + ', '.join(SALT_SUFFIXES),
             '使用的盐名后缀：' + (', '.join(used) or '无'), '',
             '| 项目 | 数量 |', '| --- | ---: |', f'| 去重药名 | {len(names)} |',
             f'| 保留手工行（含清单外） | {len(manual)} |']
    lines += [f'| {label} | {counts[status]} |' for status, label in STATUS_LABELS.items()]
    lines += ['', '自动尝试单独计数（含最终采用手工对照的药名）：', '',
              '| 项目 | 数量 |', '| --- | ---: |']
    lines += [f'| 自动尝试：{label} | {attempts[status]} |'
              for status, label in STATUS_LABELS.items() if status != 'manual']
    lines += ['', '## 逐项结果', '', '| 药名 | 结果 | 说明书编号 | 匹配等级 | 成分 / 原因 |',
              '| --- | --- | --- | --- | --- |']
    for record in records:
        detail = record['detail'] or json.dumps(record['ingredients'], ensure_ascii=False)
        if record['status'] == 'manual':
            detail = ('手工：' + manual[record['name']]['ingredients_en'] + '；自动：'
                      + (json.dumps(record['ingredients'], ensure_ascii=False)
                         if record['auto_status'] == 'automatic'
                         else STATUS_LABELS[record['auto_status']] + ' ' + record['detail']))
        lines.append('| ' + ' | '.join(map(cell, [record['name'], STATUS_LABELS[record['status']],
                                                record['label_id'], record['level'], detail])) + ' |')
    for status in ('no_label', 'ingredient_only', 'missing_english', 'ddi_missing'):
        pending = [r['name'] for r in records if r['status'] == status]
        lines += ['', '## 待人工：' + STATUS_LABELS[status], '']
        lines += ['- ' + cell(name) for name in pending] or ['无']
    lines += ['', '## 英文名匹配依据（含手工行的自动候选）', '',
              '| 药名 | 说明书编号 | 英文成分 → DDInter | 去除后缀 |', '| --- | --- | --- | --- |']
    for record in records:
        for conversion in record['conversions']:
            lines.append('| ' + ' | '.join(map(cell, [record['name'], record['label_id'],
                         conversion['english'] + ' → ' + conversion['target'],
                         conversion['suffix'] or '无（精确匹配）'])) + ' |')
    lines += ['', '## 手工与自动不同', '', '| 药名 | 手工 | 自动候选 |', '| --- | --- | --- |']
    differences = [r for r in records if r['status'] == 'manual' and r['auto_status'] == 'automatic'
                   and set(json.loads(manual[r['name']]['ingredients_en'])) != set(r['ingredients'])]
    for record in differences:
        lines.append('| ' + ' | '.join(map(cell, [record['name'], manual[record['name']]['ingredients_en'],
                                                 json.dumps(record['ingredients'], ensure_ascii=False)])) + ' |')
    if not differences:
        lines.append('无')
    return '\n'.join(lines) + '\n'


def build(names, label_package, ddi_snapshot, manual_map, out, report):
    names, label_package, ddi_snapshot, manual_map, out, report = map(
        Path, (names, label_package, ddi_snapshot, manual_map, out, report))
    inputs = {path.resolve() for path in (names, ddi_snapshot, manual_map,
                                         label_package / 'manifest.json', label_package / 'labels.sqlite')}
    if out.resolve() == report.resolve() or any(path.resolve() in inputs for path in (out, report)):
        raise ValueError('output_overlaps_input')
    snapshot = json.loads(ddi_snapshot.read_text(encoding='utf-8-sig'))
    ddi_index = {}
    for drug in snapshot['drugs']:
        name = drug['name']
        key = name.casefold()
        if key in ddi_index and ddi_index[key] != name:
            raise ValueError('ddi_name_case_ambiguous')
        ddi_index[key] = name
    name_rows = read_names(names)
    manual = read_manual(manual_map, set(ddi_index.values()))
    package = label_library.load(label_package)
    try:
        mappings, records = dict(manual), []
        for row in name_rows:
            status, detail = automatic_mapping(package, row, ddi_index)
            detail.update(status='manual' if row['name'] in manual else status, auto_status=status)
            records.append(detail)
            if status == 'automatic' and row['name'] not in manual:
                mappings[row['name']] = dict(
                    zh_name=row['name'], ingredients_en=json.dumps(detail['ingredients'], ensure_ascii=False),
                    confirmed_by='自动：说明书库 ' + package.version,
                    note=detail['level'] + '（' + label_library.LEVEL_LABEL[detail['level']]
                         + '）；说明书编号：' + detail['label_id'])
        report_text = render_report(package, name_rows, manual, records)
        with out.open('w', encoding='utf-8', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(mappings.values())
        report.write_text(report_text, encoding='utf-8')
    finally:
        package.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('names', 'label-package', 'ddi-snapshot', 'manual-map', 'out', 'report'):
        parser.add_argument('--' + name, required=True, type=Path)
    args = parser.parse_args()
    build(args.names, args.label_package, args.ddi_snapshot, args.manual_map, args.out, args.report)


if __name__ == '__main__':
    main()
