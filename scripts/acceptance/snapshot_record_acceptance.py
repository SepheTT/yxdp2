"""Read-only evidence snapshot. Never runs a model or writes an acceptance record.

Input: the administrator's freshly exported /skills/runtime-capability-catalog
response from this exact checkout. Output contains code metadata only.
"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]


def snapshot(catalog):
    catalog = catalog.get('data', catalog)
    service = ROOT / 'backend/app/services/runtime_capability_catalog_service.py'
    tree = ast.parse(service.read_text())
    declaration = next(n.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'dependency_paths' for t in n.targets))
    paths = ast.literal_eval(declaration)
    dependencies = {name: hashlib.sha256((service.parent / name).read_bytes()).hexdigest() for name in paths}
    entries = []
    for entry in catalog['entries']:
        if entry['id'] not in ('template.check_one_record', 'input.encounter', 'input.list<encounter>'):
            continue
        entries.append(dict(entry_ref={k: entry[k] for k in ('id', 'version', 'variant') if k in entry},
            bindings=[dict(binding_ref=b['id'], implementation_hash=b['implementation_hash']) for b in entry['bindings']]))
    if len([e for e in entries if e['entry_ref']['id'] == 'template.check_one_record']) != 2:
        raise ValueError('export an administrator catalog containing both record variants')
    if not all(any(e['entry_ref']['id'] == identity for e in entries) for identity in ('input.encounter', 'input.list<encounter>')):
        raise ValueError('record input bindings missing from catalog snapshot')
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    return dict(schema_version='record_acceptance_snapshot/v1', code_revision=revision,
        catalog_revision=catalog['catalog_revision'], dependencies=dependencies, entries=entries,
        purpose='Evidence metadata only; no acceptance verdict or approval is generated.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--catalog', type=Path, required=True)
    args = parser.parse_args()
    if args.catalog.name.startswith('.env') or 'secrets' in args.catalog.parts:
        parser.error('forbidden input path')
    print(json.dumps(snapshot(json.loads(args.catalog.read_text())), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
