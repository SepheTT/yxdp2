"""Offline B6b size receipts; only SELECTs and immutable snapshot reads.

No source text, patient fields, DSN or credentials are persisted or printed.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'backend'))
import psycopg
from psycopg.rows import dict_row
from dotenv import dotenv_values

from app.services import packet_v2_input as inputs
from app.services import packet_fact_preparation as facts
from app.services import packet_v2_required_sources as required
from app.services.packet_v2_background import ENCODING
from app.services.check_items_contract import freeze

RUNS = [('MC03844','645c70f0-1bcf-487c-9a77-83eaa746cb8c'),
        ('MC00761','aa73440c-9a37-4e8d-a930-6f8f99f59614'),
        ('MC03997','e439f0a2-cb3d-4ed8-b870-61a5cb858a65')]
TOKENIZER = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/batch0/frozen/tokenizer.json')
TOKENIZER_HASH = '5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42'


def obj(value):
    return json.loads(value) if isinstance(value,str) else value


def source_preparation(frozen, enumeration, snap, material):
    """Reconstruct only exact structural originals + existing local rule inputs.

    These two timed-out runs have no saved narrative result. This is explicitly
    a partial-input measurement, not a claim to have prepared the judgement page.
    References/calculations/columns are never fabricated in their place.
    """
    spec = frozen['fact_preparation']
    assert not spec['calculations'] and not spec['parameters'] and not spec.get('scope_annotation')
    assert not frozen['references'] and not any(c.get('references') for c in frozen['checks'])
    sets = facts.prepare_sets(enumeration['all_rows'],spec,complete=enumeration['complete'])
    selection = required.select(snap,sets)
    units = {u['unit_id']:u for u in material['units']}
    materials=[]
    for row in enumeration['all_rows']:
        if row['row_id'] not in selection['rows']:continue
        for loc in row['sources']:
            unit = units[loc['unit_id']]
            text = unit['full_text'][loc['char_start']:loc['char_end']]
            # Offline length only. The source locator is verified against the
            # immutable snapshot; this is not a minted transport authorization.
            source = dict(unit_id=loc['unit_id'],start=loc['char_start'],end=loc['char_end'],
                source_ref='offline:'+loc['unit_id'],citation_eligible=True,locator=deepcopy(loc.get('locator')))
            materials.append(dict(kind='source_row',text=text,source=source,object_ids=[row['row_id']],check_ids=[]))
    for rule in frozen['local_rules']:
        materials.append(dict(kind='local_rule',text=rule['text'],rule_id=rule['rule_id'],
            source_locator=rule['source_locator'],check_ids=rule['check_ids'],object_ids=[]))
    if frozen.get('shared_instructions'):
        materials.append(dict(kind='rule',text=frozen['shared_instructions'],object_ids=[],check_ids=snap['check_ids']))
    for check in frozen['checks']:
        materials.append(dict(kind='rule',text='\n'.join(str(check[k]) for k in
            ('instruction','local_instructions','source_quote') if check.get(k)),check_ids=[check['check_id']],object_ids=[]))
    cover={key:dict(enumeration_complete=value['complete'],members=[dict(row_id=m['row_id'],selected=m['selected'],
        verified=m['verified'],unknown_fields=m['unknown_fields'],missing_identity_fields=m['missing_identity_fields']) for m in value['members']],
        excluded=value['excluded']) for key,value in sets.items()}
    p = dict(materials=inputs.deduplicate_materials(materials),scope={},host_pairs={},pair_input_gaps=[],calculations={},
        coverage=dict(source_enumeration=deepcopy(snap['source_enumeration']),columns=[],source_sets=cover,
            originals=dict(expected_source_rows=sorted(selection['rows']),read_source_rows=sorted(selection['rows']),missing_source_rows=[],complete=True),
            preparation_complete=False,gaps=[]),required_sources=selection)
    return p


def variant(frozen, snap, preparation, enumeration, *, same_category=False):
    f,p=deepcopy(frozen),deepcopy(preparation)
    f['background_encoding']=ENCODING
    spec=deepcopy(f['fact_preparation'])
    if same_category:
        types={t for selection in f['source_rows']['selections'] for t in selection['data_types']}
        # Counterfactual new author-confirmed version, never mutate old choices.
        spec['source_sets']=[dict(s,data_types=[t for t in s['data_types'] if t in types]) for s in spec['source_sets']
            if set(s['data_types'])&types]
        f['fact_preparation']=spec
    sets=facts.prepare_sets(enumeration['all_rows'],spec,complete=enumeration['complete'])
    p['required_sources']=required.select(snap,sets)
    if same_category:
        wanted=set(p['required_sources']['rows'])
        p['materials']=[m for m in p['materials'] if m['kind']!='source_row' or set(m['object_ids'])&wanted]
        cov=p['coverage']
        cov['source_sets']={k:v for k,v in cov['source_sets'].items() if k in sets}
        cov['originals'].update(expected_source_rows=sorted(wanted),read_source_rows=sorted(wanted),missing_source_rows=[])
    return f,p


def measure(frozen,snap,p,tokenizer):
    maxima=dict(utf8_upper=0,local_tokenizer_upper=0)
    schemas={};counts=[]
    for oid in snap['object_ids']:
        pairs=[(oid,cid) for cid in snap['check_ids']]
        req=inputs.request(frozen,snap,p,pairs)
        inputs.validate_manifest(req['manifest'])
        maxima['utf8_upper']=max(maxima['utf8_upper'],inputs.input_upper(req['messages']))
        maxima['local_tokenizer_upper']=max(maxima['local_tokenizer_upper'],inputs.input_upper(req['messages'],tokenizer))
        schema=req['manifest']['schema_version'];schemas[schema]=schemas.get(schema,0)+1
        counts.append(sum(m['kind']=='source_row' for m in req['manifest']['host_map'].values()))
    return dict(**maxima,encoding_pages=schemas,source_fragments_min=min(counts),source_fragments_max=max(counts))


def main():
    values=dotenv_values('/Users/ryan/Documents/dev/vscodeprjs/yxdp2/.env')
    # Refuse banned identities before loading runtime settings; never print any value.
    if any('minimax' in str(v).lower() for k,v in values.items() if k.endswith(('_MODEL','_MODEL_NAME','_API_BASE','_BASE_URL'))):
        raise RuntimeError('Banned model/provider configured; offline recount stopped')
    from app.core.config import get_settings
    dsn=os.environ.get('PG_DSN') or values.get('PG_DSN') or get_settings().pg_dsn
    assert hashlib.sha256(TOKENIZER.read_bytes()).hexdigest()==TOKENIZER_HASH
    tokenizer=dict(path=str(TOKENIZER),sha256=TOKENIZER_HASH)
    # Block all HTTP while allowing this explicit local read-only PG connection.
    import httpx
    def blocked(*a,**k):raise RuntimeError('HTTP disabled in offline recount')
    httpx.Client.send=blocked
    httpx.AsyncClient.send=blocked
    from app.services.patient_record_runtime_source import snapshot_material
    from app.services.patient_record_snapshots import enumerate_source_rows
    receipt=dict(schema_version='b6b-readonly-size/v1',business_db_read_only=True,model_calls=0,
        tokenizer_sha256=TOKENIZER_HASH,count='max over single-object all-check pages; U=ceil(1.02*L)+2048, wrapper=64',cases=[])
    with psycopg.connect(dsn,options='-c default_transaction_read_only=on',row_factory=dict_row) as conn:
        assert conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']=='on'
        for case,rid in RUNS:
            run=conn.execute('SELECT options_json,inputs_json,output_object_json FROM general_runs WHERE run_id=%s',(rid,)).fetchone()
            options=obj(run['options_json']);f=options['_packet_execution']
            assert 'minimax' not in f['runtime_config']['model'].lower()
            general=obj(run['inputs_json'])['general_input']
            encounter=next(v for v in general.values() if isinstance(v,dict) and v.get('version_id'))
            version=conn.execute('SELECT * FROM encounter_versions WHERE version_id=%s',(encounter['version_id'],)).fetchone()
            version['source_metadata_json']=obj(version['source_metadata_json'])
            material,directory=snapshot_material(conn,version)
            assert material['payload'].source.mc_code==case
            enum=enumerate_source_rows(material,directory,f['source_rows'])
            output=obj(run['output_object_json']) or {}
            snap=output.get('coverage_snapshot')
            if not snap:
                contract=dict(schema_version='check_items/v1',kind='patient_record_report',object_collection='record_source_rows',checks=f['checks'])
                snap=freeze(contract,enum['objects'],complete=True,generation=enum['identity'],
                    context=dict(general_run_id=rid,**encounter),version_id=f['skill_version_id'])
                snap['source_enumeration']={k:v for k,v in enum.items() if k not in ('objects','all_rows')}
            saved=options.get('_packet_v2_preparation')
            p=deepcopy(saved['preparation']) if saved else source_preparation(f,enum,snap,material)
            entry=dict(case=case,run_id=rid,objects=len(snap['object_ids']),checks=len(snap['check_ids']),
                measurement='complete saved preparation' if saved else 'structural originals + rules ONLY; complete narrative unavailable',
                full_page_known=bool(saved),immutable_snapshot_verified=True)
            entry['before']=measure(f,snap,p,tokenizer)
            new_f,new_p=variant(f,snap,p,enum)
            entry['after_same_scope']=measure(new_f,snap,new_p,tokenizer)
            cat_f,cat_p=variant(f,snap,p,enum,same_category=True)
            entry['new_version_same_category_counterfactual']=measure(cat_f,snap,cat_p,tokenizer)
            receipt['cases'].append(entry)
            print(json.dumps(entry,ensure_ascii=False),flush=True)
        conn.rollback()
    (ROOT/'tasks/b2-bgrep/lengths.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':main()
