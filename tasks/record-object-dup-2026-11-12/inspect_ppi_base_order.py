"""Local SELECT-only investigation. No application startup or model execution.

Run from repository root with the main checkout's venv Python. All exported
evidence uses encounter/version/run/detail identifiers, never patient identity.
"""
from collections import Counter
from copy import deepcopy
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
MAIN = Path('/Users/ryan/Documents/dev/vscodeprjs/yxdp2')
sys.path.insert(0, str(ROOT / 'backend'))
SKILL = 'd4898708-9617-402f-8d56-159197c6c4ce'
VERSION = '08357c6f-e9ef-4354-abc0-7ccac21f484d'
BATCH = '47d24f99-2fc2-40e1-b3c3-0326cbfc06d0'


def decoded(value):
    return json.loads(value) if isinstance(value, str) else value


@contextmanager
def database():
    values = {}
    for root in (MAIN, ROOT):
        for name in ('.env', 'backend/.env'):
            path = root / name
            if path.exists():
                values.update(dotenv_values(path))
    dsn = os.environ.get('PG_DSN') or values.get('PG_DSN')
    if not dsn or conninfo_to_dict(dsn).get('host') not in ('127.0.0.1', 'localhost', '::1'):
        raise RuntimeError('local_database_required')
    # Read settings for pure artifact readers; never print or persist them.
    for key, value in values.items():
        if value is not None:
            os.environ.setdefault(key, value)
    with psycopg.connect(dsn, row_factory=dict_row,
            options=r'-c default_transaction_read_only=on -c default_transaction_isolation=repeatable\ read -c statement_timeout=30000') as conn:
        state = conn.execute("SELECT current_setting('transaction_read_only') AS ro, current_setting('transaction_isolation') AS isolation, now() AS captured_at").fetchone()
        assert state['ro'] == 'on' and state['isolation'] == 'repeatable read'
        yield conn, state


def save(name, value):
    Path(__file__).with_name(name).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')


def inventory(conn, state):
    version = conn.execute('SELECT skill_id,skill_version_id,version_label,is_published,runtime_adapter,execution_protocol,skill_config_json,authoring_meta_json,authoring_source,package_id FROM skill_versions WHERE skill_version_id=%s', (VERSION,)).fetchone()
    config = decoded(version.pop('skill_config_json'))
    version['authoring_meta_json'] = decoded(version['authoring_meta_json'])
    save('ppi-current-version.safe.json', dict(state=state, version=version, config=config))
    schemas = conn.execute('SELECT output_schema_json,clinical_intent,logic_notes FROM skill_versions WHERE skill_version_id=%s', (VERSION,)).fetchone()
    result_contract = decoded(schemas['output_schema_json'])['result_contract']
    save('ppi-result-contract.safe.json', result_contract)
    save('ppi-current-declaration.safe.json', dict(state=state, skill_id=SKILL, skill_version_id=VERSION,
        source_rows=result_contract['source_rows'], background_selection=config['background_selection'],
        source_sets=config['material_plan']['fact_preparation']['source_sets'],
        checks=[{k:c[k] for k in ('check_id','label')} for c in result_contract['checks']],
        source_form=version['authoring_meta_json']['form_source']['form_draft_id'],
        checkpoint_id=version['authoring_meta_json']['form_source']['runtime_bridge']['checkpoint_id']))
    Path(__file__).with_name('ppi-author-body.md').write_text(config['shared_instructions'])
    runs = conn.execute('SELECT run_id,skill_version_id,status,parent_run_id,inputs_json,options_json FROM general_runs WHERE skill_id=%s ORDER BY created_at', (SKILL,)).fetchall()
    for r in runs:
        for key in ('inputs_json', 'options_json'):
            value = decoded(r[key]) or {}
            r[key] = {'encounter': (value.get('general_input') or {}).get('encounter')} if key == 'inputs_json' else {}
    save('ppi-run-index.safe.json', runs)
    batch_versions = conn.execute("SELECT skill_version_id,is_published,compiled_dsl_json,skill_config_json FROM skill_versions WHERE skill_id LIKE 'b07cb1f2%%' ORDER BY created_at DESC").fetchall()
    save('ppi-batch-versions.safe.json', batch_versions)
    form = conn.execute("SELECT form_draft_id,revision,state,form_json,generation_json FROM authoring_form_drafts WHERE form_draft_id='543d6f8e-e327-4bd7-9b4b-967a8537d5a2'").fetchone()
    generation = decoded(form.pop('generation_json'))
    form['form_json'] = decoded(form['form_json'])
    form['runtime_bridge'] = {'confirmation': generation['runtime_bridge']['confirmation']}
    form['checkpoints'] = [{k:cp[k] for k in ('checkpoint_id','body','body_text','core_rules') if k in cp} for cp in generation.get('authoring_checkpoints', [])]
    save('ppi-form.safe.json', form)
    print('Inventory exported; run count:', len(runs))


def live_inventory(conn, state):
    from app.services.authoring_record_batch_service import generated_record_batch_child
    from app.services.authoring_runtime_bridge import load_capabilities
    from app.services.runtime_capability_catalog_service import build_runtime_capability_catalog
    row = conn.execute("SELECT * FROM skill_versions WHERE skill_version_id='c1ef9557-b019-4000-a449-ddae9ef5fa3a'").fetchone()
    child = generated_record_batch_child(conn, row)
    owner = conn.execute('SELECT owner_user_id FROM skills WHERE skill_id=%s', (SKILL,)).fetchone()['owner_user_id']
    caps = load_capabilities(conn, user_id=owner, is_admin=True)
    catalog = build_runtime_capability_catalog(conn, user_id=owner, role='admin', include_resources=False)
    asset = conn.execute('SELECT package_id,pack_format,import_status,materialized_skill_id,materialized_version_id FROM skill_packages WHERE package_id=(SELECT package_id FROM skill_versions WHERE skill_version_id=%s)', (VERSION,)).fetchone()
    bindings = conn.execute('SELECT b.doc_id,b.enabled,b.binding_role,k.doc_title FROM skill_kb_bindings b JOIN kb_documents k ON k.doc_id=b.doc_id WHERE skill_id=%s', (SKILL,)).fetchall()
    rules = conn.execute("SELECT count(*) AS total, count(*) FILTER (WHERE status='published') AS published FROM rule_assets").fetchone()
    relevant = [{k:e.get(k) for k in ('id','version','variant','label','title','status','availability','bindings')}
        for e in catalog['entries'] if any(x in str(e.get('id')) for x in ('packet','source','original','encounter','table'))]
    save('ppi-live-inventory.safe.json', dict(state=state, package=asset, kb_bindings=bindings,
        rule_asset_counts=rules, batch_can_follow=bool(child), batch_child=child, bridge_capabilities=caps,
        catalog_revision=catalog['catalog_revision'], catalog_entries=relevant,
        skills=conn.execute('SELECT skill_id,skill_name,status FROM skills ORDER BY skill_name').fetchall()))


def frozen_reference():
    source = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/realrun3')
    if not (source / 'cohort.json').is_file():
        save('ppi-frozen-reference.safe.json', dict(status='source_unavailable', source=str(source)))
        return
    cohort = json.loads((source / 'cohort.json').read_text())
    records = [{k:r.get(k) for k in ('encounter_id','version_id','reference','reference_source')} for r in cohort]
    save('ppi-frozen-reference.safe.json', dict(source=str(source),
        hashes={name:hashlib.sha256((source / name).read_bytes()).hexdigest() for name in ('cohort.json','cohort55.json','score.py')},
        case_reference_count=sum(r['reference'] is not None for r in records), records=records))


def orphan_inventory(conn, state):
    from app.services.patient_record_snapshots import load_snapshot, snapshot_directory, enumerate_source_rows, normalize_payload, digest
    from app.services.patient_record_his_mapping import attach_daily_rows
    from app.services.packet_fact_preparation import selected_fields
    version = conn.execute('SELECT output_schema_json FROM skill_versions WHERE skill_version_id=%s', (VERSION,)).fetchone()
    selection = decoded(version['output_schema_json'])['result_contract']['source_rows']['selections'][0]
    runs = conn.execute('SELECT run_id,parent_run_id,inputs_json FROM general_runs WHERE skill_id=%s ORDER BY created_at', (SKILL,)).fetchall()
    refs, missing = {}, []
    for run in runs:
        enc = ((decoded(run['inputs_json']) or {}).get('general_input') or {}).get('encounter')
        if not enc:
            missing.append(run['run_id']); continue
        refs.setdefault(enc['version_id'], dict(encounter_id=enc['encounter_id'], runs=[], batch=False))
        refs[enc['version_id']]['runs'].append(run['run_id'])
        refs[enc['version_id']]['batch'] |= run['parent_run_id'] == BATCH
    batch = conn.execute('SELECT encounter_id,version_id,child_run_id FROM workflow_v2_iteration_items WHERE parent_run_id=%s ORDER BY item_index', (BATCH,)).fetchall()
    for ref in batch:
        assert ref['version_id'] in refs and refs[ref['version_id']]['batch']
    records, examples = [], []
    for vid, ref in sorted(refs.items()):
        ver = conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s', (vid,)).fetchone()
        if ver['source_kind'] != 'mda_medcase':
            records.append(dict(version_id=vid, **ref, source_kind=ver['source_kind'], status='not_his')); continue
        snap = load_snapshot(conn, ver)
        rows = snap['payload'].data
        source = ver['source_metadata_json']['source']
        source_key = digest([source['inst_id'], source['source_record_key']])
        live_info = conn.execute('SELECT to_jsonb(i) AS row FROM mda_medcase_info i WHERE id=%s AND instid=%s', (source['source_record_key'], source['inst_id'])).fetchone()
        live_rows = conn.execute('SELECT to_jsonb(d) AS row FROM mda_medcase_data d WHERE mcid=%s ORDER BY id', (source['source_record_key'],)).fetchall()
        current = normalize_payload({'info':live_info['row'], 'data':[r['row'] for r in live_rows]}, source['source_read_started_at'], source['source_read_completed_at'])
        current_links = [l for l in attach_daily_rows(current.data) if next(d for d in current.data if d['id']==l['detail_id'])['data_type']=='V_MEDICATION']
        by_id = {d['id']:d for d in rows}
        links = [link for link in attach_daily_rows(rows) if by_id[link['detail_id']]['data_type'] == 'V_MEDICATION']
        def selected(row):
            return selected_fields(row.get('data_json') or {}, selection)[0]
        for link in links:
            row = by_id[link['detail_id']]
            raw = row.get('data_json') or {}
            link.update(target_selection=selected(row), raw_fields={k:raw.get(k) for k in ('drug_name','dose','route','frequency','order_start_date','order_end_date','date','day_number','order_id')}, data_source=row['data_source'])
        basic = [d for d in rows if d['data_type']=='MEDICATION']
        chosen = [d for d in basic if selected(d) != 'excluded']
        if ref['encounter_id'].startswith(('b97c05dd', '8c09c370')):
            directory = snapshot_directory(conn, ver, snap)
            old = enumerate_source_rows(snap, directory, {'selections':[selection]})
            new_selection = deepcopy(selection); new_selection['data_types'] = ['MEDICATION']
            new = enumerate_source_rows(snap, directory, {'selections':[new_selection]})
            original_run = conn.execute('SELECT run_id,output_object_json,options_json FROM general_runs WHERE run_id LIKE %s', ('33bcc356%' if ref['encounter_id'].startswith('b97c05dd') else '1c9540fc%',)).fetchone()
            result = decoded(original_run['output_object_json'])
            group = {did:[did] for did in [o['members'][0]['detail_id'] for o in new['objects'].values()]}
            for link in links:
                if link['status']=='attached' and link['order_detail_ids'][0] in group:
                    group[link['order_detail_ids'][0]].append(link['detail_id'])
            detail_for_object = {oid:o['members'][0]['detail_id'] for oid,o in old['objects'].items()}
            items = [{k:i.get(k) for k in ('object_id','check_id','conclusion_code','normalized_label','adoption_status','execution_status','basis_status')} | {'detail_id':detail_for_object.get(i['object_id']), 'basis_roles':dict(Counter(b.get('role') for b in i.get('basis',[])))} for i in result['items']]
            examples.append(dict(encounter_id=ref['encounter_id'], version_id=vid, run_id=original_run['run_id'], old_objects=len(old['objects']), new_objects=len(new['objects']), retained_object_ids=sorted(new['objects']), old_completion=result['completion'], old_input_pool={k:v for k,v in (decoded(original_run['options_json']).get('_runtime_input_pool') or {}).items() if k in ('actual','actual_attempts','packet_usage')},groups=group, old_items=items))
        records.append(dict(version_id=vid, **ref, source_kind=ver['source_kind'], status='verified', source_key_hash=source_key,
            current_source_details_equal=current.data==rows,
            current_daily_status=dict(Counter(l['status'] for l in current_links)),
            base_rows=len(basic), selected_base_rows=len(chosen), selected_base_sources=dict(Counter(d['data_source'] for d in chosen)),
            daily_rows=len(links), daily_status=dict(Counter(d['status'] for d in links)),
            selected_daily_rows=sum(l['target_selection']!='excluded' for l in links),
            selected_daily_status=dict(Counter(d['status'] for d in links if d['target_selection']!='excluded')),
            unresolved=[l for l in links if l['status']!='attached']))
    totals = {}
    for label, group in [('all', records), ('batch13', [r for r in records if r['batch']])]:
        totals[label] = dict(versions=len(group), encounters=len({r['encounter_id'] for r in group}),
            distinct_source_records=len({r['source_key_hash'] for r in group if 'source_key_hash' in r}),
            base_rows=sum(r.get('base_rows',0) for r in group), daily_rows=sum(r.get('daily_rows',0) for r in group),
            daily_status=dict(sum((Counter(r.get('daily_status',{})) for r in group), Counter())),
            selected_base_rows=sum(r.get('selected_base_rows',0) for r in group),
            selected_daily_rows=sum(r.get('selected_daily_rows',0) for r in group),
            selected_daily_status=dict(sum((Counter(r.get('selected_daily_status',{})) for r in group), Counter())),
            orphan_versions=sum(bool(r.get('daily_status',{}).get('orphan')) for r in group),
            selected_orphan_versions=sum(bool(r.get('selected_daily_status',{}).get('orphan')) for r in group),
            unmatched_versions=sum(any(not l['order_detail_ids'] for l in r.get('unresolved',[])) for r in group),
            unmatched_rows=sum(not l['order_detail_ids'] for r in group for l in r.get('unresolved',[])))
    save('ppi-orphans.safe.json',dict(state=state, skill_id=SKILL, run_count=len(runs), missing_refs=missing, batch_count=len(batch), totals=totals, records=records))
    save('ppi-example-baselines.safe.json',examples)
    print(json.dumps(dict(state=state, missing_refs=missing, totals=totals), ensure_ascii=False, default=str))


if __name__ == '__main__':
    with database() as (conn, state):
        inventory(conn, state)
        live_inventory(conn, state)
        orphan_inventory(conn, state)
    frozen_reference()
