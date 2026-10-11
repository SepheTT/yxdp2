"""Author-declared version originals for the ordinary check-items loop.

No inferred rules, rule asset registry or PDF identities. A declaration permits
preparation; only the existing transport observer permits citing sent bytes.
"""
from copy import deepcopy
import hashlib
import json
import re
from pathlib import Path, PurePosixPath

ROLE = 'local_rule_original'


def _config(version):
    from app.services.material_blocks.skill_input import config
    return config(version or {})


def validate_rule_shape(rules):
    if not isinstance(rules, list) or len(rules) > 100:
        raise ValueError('local_rules_invalid')
    seen = set()
    total = 0
    for r in rules:
        if (not isinstance(r, dict) or set(r) != {'rule_id','label','text','check_ids','source_locator'}
                or not isinstance(r['rule_id'], str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,99}', r['rule_id'])
                or r['rule_id'] in seen or any(not isinstance(r[k], str) or not r[k].strip() for k in ('label','text'))
                or not isinstance(r['check_ids'], list) or not r['check_ids']
                or any(not isinstance(c, str) for c in r['check_ids'])
                or len(set(r['check_ids'])) != len(r['check_ids'])):
            raise ValueError('local_rule_invalid')
        seen.add(r['rule_id'])
        total += len(r['text'])
        loc = r['source_locator']
        if (not isinstance(loc, dict) or set(loc) != {'path','start','end','text_hash'}
                or not isinstance(loc['path'], str) or not loc['path']
                or type(loc['start']) is not int or type(loc['end']) is not int
                or not 0 <= loc['start'] < loc['end']
                or loc['end']-loc['start'] != len(r['text'])
                or loc['text_hash'] != hashlib.sha256(r['text'].encode()).hexdigest()):
            raise ValueError('local_rule_original_invalid')
        path = PurePosixPath(loc['path'])
        if (path.is_absolute() or '\\' in loc['path'] or any(p.startswith('.') or p == 'secrets' for p in path.parts)
                or (loc['path'] != 'logic_notes' and not (loc['path'] == 'SKILL.md'
                    or (path.parts[0] in ('references','rules') and path.suffix in ('.md','.txt'))))):
            raise ValueError('local_rule_source_invalid')
    # These originals are deliberately small and fit in the stable first input.
    if total > 20000:
        raise ValueError('local_rules_capacity_exceeded')
    return deepcopy(rules)


def bind_rule_checks(contract, rules):
    """Host policy metadata only on opt-in checks; old contracts stay identical."""
    rules = validate_rule_shape(rules)
    checks = {c['check_id']: c for c in contract['checks']} if contract else {}
    if rules and not contract:
        raise ValueError('local_rules_require_check_items')
    if any(not set(r['check_ids']) <= checks.keys() for r in rules):
        raise ValueError('local_rule_check_association_invalid')
    for c in checks.values():
        ids = [r['rule_id'] for r in rules if c['check_id'] in r['check_ids']]
        if 'no_concern_allows_local_rule' in c and type(c['no_concern_allows_local_rule']) is not bool:
            raise ValueError('no_concern_allows_local_rule_invalid')
        if c.get('no_concern_allows_local_rule') is True and not ids:
            raise ValueError('no_concern_local_rule_declaration_required')
        if ids:
            c['_local_rule_ids'] = ids
    if rules:
        contract['local_rules'] = rules
    return contract


def validate_rule_declaration(version):
    from app.services.check_items_contract import declaration
    if 'packet_execution' in _config(version):
        return []  # Stopped packet metadata is owned by its existing validator.
    rules = validate_rule_shape(_config(version).get('local_rules', []))
    raw = version.get('output_schema') or version.get('output_schema_json') or {}
    raw = json.loads(raw) if isinstance(raw, str) else raw
    flags = any('no_concern_allows_local_rule' in c for c in (raw.get('result_contract') or {}).get('checks', []))
    if not rules and not flags:
        return rules
    # Declaration validates opt-in flags even when there are no rules.
    declaration(version)
    for r in rules:
        loc = r['source_locator']
        if loc['path'] == 'logic_notes':
            original = version.get('logic_notes')
        else:
            original = next((f.get('content') for f in version.get('bundle_files', []) if f.get('path') == loc['path']), None)
            if original is None and version.get('bundle_root_path'):
                root = Path(version['bundle_root_path']).resolve()
                path = (root / loc['path']).resolve()
                if not path.is_relative_to(root):
                    raise ValueError('local_rule_source_invalid')
                original = path.read_text() if path.is_file() else None
        if not isinstance(original, str) or original[loc['start']:loc['end']] != r['text']:
            raise ValueError('local_rule_source_mismatch')
    return rules


def deliver_rule_windows(accumulator, version):
    rules = validate_rule_declaration(version)
    if not rules:
        return None
    from app.services.check_items_contract import digest
    registry = accumulator.registry
    if registry is None or registry.run_id != accumulator.run_id or not registry.windowed_delivery:
        raise ValueError('local_rule_registry_invalid')
    version_id = version.get('skill_version_id')
    if not version_id or accumulator.item_snapshot['skill_version_id'] != version_id:
        raise ValueError('local_rule_version_invalid')
    originals = []
    snapshot = dict(skill_version_id=version_id, rules=deepcopy(rules))
    for r in rules:
        ref = 'rule_'+digest([accumulator.run_id, version_id, r])
        source = dict(source_ref=ref, source_kind='skill_rule', source_role='local_rule',
            runtime_owner='tool_runtime', origin_run_id=accumulator.run_id, general_run_id=accumulator.run_id,
            rule_id=r['rule_id'], skill_version_id=version_id, text_hash=r['source_locator']['text_hash'],
            check_ids=deepcopy(r['check_ids']), source_locator=deepcopy(r['source_locator']),
            document_name=r['label'], start=0)
        registry.prepare_window(ref,start=0,end=len(r['text']),text=r['text'],source=source)
        registry.return_window(ref)
        originals.append(dict(source=source,text=r['text']))
    registry.local_rule_snapshot = snapshot
    accumulator.item_snapshot['local_rule_snapshot'] = deepcopy(snapshot)
    accumulator.item_snapshot['snapshot_hash'] = digest({k:v for k,v in accumulator.item_snapshot.items() if k != 'snapshot_hash'})
    return dict(role='user',content=json.dumps(dict(local_rule_originals=originals,
        notice='以下仅为技能作者明确声明的本院规则原文，按check_ids适用，与指南分开。本院规则不能证明患者事实；basis只传source_ref与逐字quote，不传PDF页码。'),ensure_ascii=False))


def authorize_rule_source(source, ref, *, registry, run_id):
    from app.services.check_items_contract import digest, ItemIdentityError
    frozen = getattr(registry, 'local_rule_snapshot', {})
    r = next((r for r in frozen.get('rules', []) if r['rule_id'] == source.get('rule_id')), None)
    window = registry.delivery_windows.get(ref)
    if (r is None or not window or source.get('skill_version_id') != frozen.get('skill_version_id')
            or ref != 'rule_'+digest([run_id, frozen.get('skill_version_id'), r])
            or source.get('source_kind') != 'skill_rule' or source.get('source_role') != 'local_rule'
            or source.get('runtime_owner') != 'tool_runtime' or source.get('general_run_id') != run_id
            or source.get('origin_run_id') != run_id or source.get('check_ids') != r['check_ids']
            or source.get('source_locator') != r['source_locator'] or source.get('text_hash') != r['source_locator']['text_hash']
            or source.get('document_name') != r['label'] or source.get('start') != 0
            or any(k in source for k in ('page_no','document_id','original_page_url'))
            or window['text'] != r['text']):
        raise ItemIdentityError('local_rule_source_identity_invalid')
    return None


def restore_rule_snapshot(registry, snapshot):
    """Called only after the saved child seal and delivery HMAC were verified."""
    if snapshot is not None:
        rules = validate_rule_shape(snapshot['rules'])
        registry.local_rule_snapshot = dict(skill_version_id=snapshot['skill_version_id'],rules=rules)
