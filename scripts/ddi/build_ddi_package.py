"""Build a standalone lookup package from an explicit snapshot and confirmed map."""
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3


SOURCE = 'DDInter 2.0（OpenMRS 整理版 pbiondich/openmrs-ddi-knowledge-base@7e2bd2c）'
PACKAGE_VERSION = 'ddinter2-openmrs-20261015+map1'


def build(kb_json, zh_map, out, package_version=PACKAGE_VERSION):
    """ingredients_en is a JSON string array; [] explicitly confirms no coverage."""
    kb_json, zh_map, out = Path(kb_json), Path(zh_map), Path(out)
    source_bytes, map_bytes = kb_json.read_bytes(), zh_map.read_bytes()
    data = json.loads(source_bytes)
    names = {drug['name'] for drug in data['drugs']}
    mappings = []
    with io.StringIO(map_bytes.decode('utf-8-sig'), newline='') as stream:
        reader = csv.DictReader(stream)
        if not {'zh_name', 'ingredients_en', 'confirmed_by', 'note'}.issubset(reader.fieldnames or []):
            raise ValueError('ddi_map_invalid')
        for row in reader:
            if not (row.get('confirmed_by') or '').strip():
                raise ValueError('ddi_map_unconfirmed')
            try:
                ingredients = json.loads(row['ingredients_en'])
            except (TypeError, ValueError) as exc:
                raise ValueError('ddi_map_invalid') from exc
            if (not (row.get('zh_name') or '').strip() or not isinstance(ingredients, list)
                    or any(not isinstance(value, str) or not value for value in ingredients)):
                raise ValueError('ddi_map_invalid')
            if any(value not in names for value in ingredients):
                raise ValueError('ddi_map_ingredient_unknown')
            mappings.append((row['zh_name'], json.dumps(ingredients, ensure_ascii=False)))

    out.mkdir(parents=True, exist_ok=False)
    conn = sqlite3.connect(out / 'ddi.sqlite')
    try:
        with conn:
            conn.executescript('''
                CREATE TABLE drugs (ddinter_id TEXT PRIMARY KEY, name TEXT NOT NULL,
                                    rxcui TEXT, atc_json TEXT NOT NULL);
                CREATE TABLE pairs (a TEXT, b TEXT, level TEXT NOT NULL, mechanism TEXT,
                                    PRIMARY KEY(a,b), CHECK(a < b));
                CREATE TABLE zh_map (zh_name TEXT PRIMARY KEY, ingredients_json TEXT NOT NULL);
            ''')
            conn.executemany('INSERT INTO drugs VALUES (?,?,?,?)',
                             [(str(drug['id']), drug['name'], drug.get('rxcui'),
                               json.dumps(drug.get('atc', []), ensure_ascii=False))
                              for drug in data['drugs']])
            known_ids = {str(drug['id']) for drug in data['drugs']}
            pairs, skipped_self_pairs = [], 0
            for a, b, level, group_id in data['interactions']:
                a, b = sorted((str(a), str(b)))
                if a == b and a in known_ids:
                    # A drug paired with itself carries no pair meaning; count it, never fail the build.
                    skipped_self_pairs += 1
                    continue
                if (a not in known_ids or b not in known_ids
                        or level not in ('Major', 'Moderate', 'Minor', 'Unknown')):
                    raise ValueError('ddi_pair_invalid')
                mechanism = data['mechanisms'].get(str(group_id), {}).get('text')
                pairs.append((a, b, level, mechanism))
            conn.executemany('INSERT INTO pairs VALUES (?,?,?,?)', pairs)
            conn.executemany('INSERT INTO zh_map VALUES (?,?)', mappings)
    finally:
        conn.close()
    # Keep the exact confirmed source alongside the database for package verification.
    (out / 'zh-map.csv').write_bytes(map_bytes)
    manifest = dict(source=SOURCE, data_license='CC BY-NC-SA 4.0', packaging_license='MPL 2.0',
                    citation='Xiong G, et al. NAR 2025;53(D1):D1356-D1364',
                    package_version=package_version, skipped_self_pairs=skipped_self_pairs,
                    source_sha256=hashlib.sha256(source_bytes).hexdigest(),
                    sqlite_sha256=hashlib.sha256((out / 'ddi.sqlite').read_bytes()).hexdigest(),
                    zh_map_sha256=hashlib.sha256(map_bytes).hexdigest(),
                    built_at=datetime.now(timezone.utc).isoformat())
    (out / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n',
                                     encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kb-json', required=True, type=Path)
    parser.add_argument('--zh-map', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--package-version', default=PACKAGE_VERSION)
    args = parser.parse_args()
    build(args.kb_json, args.zh_map, args.out, args.package_version)


if __name__ == '__main__':
    main()
