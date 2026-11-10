"""MC00761 only: reviewed full originals -> real pure selection/packet replay.

All source text stays in memory; artifacts contain IDs, hashes and counts only.
This is an offline capacity proof, not administrator approval or model quality.
"""
from copy import deepcopy
import json
from pathlib import Path
import socket
from types import SimpleNamespace
from unittest.mock import patch

from readonly import configure, database
from inspect_r2_originals import load
from measure_saved import counter, SHA256
from measure_r0_continued import counts, deny_network

HERE=Path(__file__).resolve().parent
ANNOTATIONS=HERE/'R2-MC00761-annotations.json'
RESULT=HERE/'R2-MC00761-counts.json'


def annotate():
    """Explicit per-row review decisions after inspection of all 391 originals.

    These ordinals refer to the locked source order, not a runtime name filter.
    The resulting artifact binds EVERY decision to its exact original hash.
    """
    groups = dict(
        OBJECT_COURSE=[1,56,62,70,72,239,252,282,357,386],
        AUTHOR_BACKGROUND=[34,77,84,100,160,163,165,193,195,213,218,292,302],
        RECORD_CONTEXT=[10],
        ROUTE_CONTEXT=[83,86,93,97,200,281,283,290,304,320,329,339,342,346,348,353,377,381,382,383,385,388,389,390],
        TOLERANCE_CONTEXT=[293,315,322,340],
        UNRESOLVED=[272])
    reasons={i:key for key,indices in groups.items() for i in indices}
    with database() as conn:
        f,s,pages,source,enumeration,requirement=load(conn)
        types={t for spec in f['fact_preparation']['source_sets'] for t in spec['data_types']}
        rows=[r for r in enumeration['all_rows'] if r['data_type'] in types]
        units={u['unit_id']:u for u in source['units']}
        from app.services.check_items_contract import digest
        decisions=[]
        for index,row in enumerate(rows):
            originals=[units[loc['unit_id']]['full_text'][loc['char_start']:loc['char_end']] for loc in row['sources']]
            code=reasons.get(index,'OUTSIDE_AUTHORED_PURPOSE')
            decisions.append(dict(index=index,row_id=row['row_id'],original_hash=digest(originals),
                decision='need_original' if code=='UNRESOLVED' else 'keep' if index in reasons else 'exclude',reason_code=code))
        artifact=dict(schema_version='r2-offline-annotation/v1',mc='MC00761',skill_version_id=f['skill_version_id'],
            record_version_id=source['version_id'],source_sha256=source['manifest']['snapshot_sha256'],
            author_requirement_hash=digest(requirement),objects_hash=digest(s['object_ids']),check_ids=s['check_ids'],
            review_scope='all 10 objects x 4 checks; shared union; complete originals; direct identifiers hidden',
            reviewer='Codex offline reading; no separate model call; no external clinical signoff',decisions=decisions)
        artifact['annotation_hash']=digest(artifact)
        ANNOTATIONS.write_text(json.dumps(artifact,ensure_ascii=False,indent=2)+'\n')


def main():
    configure()
    from app.services import packet_material_selection as selection, packet_v2_input as inputs
    from app.services.packet_fact_preparation import prepare_sets
    from app.services.packet_v2_required_sources import select
    from app.services.packet_v2_contract import selection_profile, RuntimeConfig
    from app.services.packet_v2_capacity import freeze_capacity
    from app.services.check_items_contract import digest
    count=counter()
    annotation=json.loads(ANNOTATIONS.read_text())
    assert annotation['annotation_hash']==digest({k:v for k,v in annotation.items() if k!='annotation_hash'})
    with patch.object(socket.socket,'connect',deny_network),patch.object(socket.socket,'connect_ex',deny_network),database() as conn:
        frozen,snapshot,pages,source,enumeration,requirement=load(conn)
        assert digest(requirement)==annotation['author_requirement_hash']
        assert digest(snapshot['object_ids'])==annotation['objects_hash']
        assert source['manifest']['snapshot_sha256']==annotation['source_sha256']
        units={u['unit_id']:u for u in source['units']}
        rows={r['row_id']:r for r in enumeration['all_rows']}
        for decision in annotation['decisions']:
            row=rows[decision['row_id']]
            assert decision['original_hash']==digest([units[loc['unit_id']]['full_text'][loc['char_start']:loc['char_end']] for loc in row['sources']])
        f=deepcopy(frozen)
        # Local counterfactual ONLY. It neither changes nor grants route approval.
        stage_cfg=dict(thinking='disabled',max_tokens=8192,output_reserve_tokens=8192)
        f['runtime_config']['output_reserve_tokens']=16384
        f['runtime_config']['background_selection']=stage_cfg
        runtime=RuntimeConfig.model_validate(f['runtime_config']).model_dump()
        defaults={k:deepcopy(v) for k,v in runtime.items() if k!='model'}
        for key in ('thinking_budget','output_reserve_tokens','stage_token_limit','authorized_batch_token_limit','tokenizer'):
            defaults.setdefault(key,None)
        for key in ('thinking','thinking_budget','max_tokens','output_reserve_tokens'):
            defaults['narrative_preparation'].setdefault(key,None)
        policy=deepcopy(f['capacity_contract']['approved_policy'])
        policy.update(context_window_tokens=64000,engineering_input_cap=47616,authoring_defaults=defaults)
        policy.update(max_tokens_semantics='total_output',total_output_limit_tokens=None,
            thinking_modes=['enabled','disabled'])
        cap=f['capacity_contract']
        target=SimpleNamespace(model_capacity=dict(accepted_input_tokens=cap['route_input_limit'],effective_input_tokens=cap['route_input_limit'],
            output_tokens=cap['output_capability_tokens'],source=cap['capacity_source'],packet_v2=policy))
        f['capacity_contract']=freeze_capacity(target,runtime)
        f['runtime_config']=runtime
        refs=[s['id'] for s in f['fact_preparation']['source_sets']]
        c4=next(r for r in f['local_rules'] if r['rule_id']=='rule_'+__import__('hashlib').sha256(b'C4').hexdigest()[:24])
        f['background_selection']=dict(schema_version='background-selection/v1',mode='author_relevant',candidate_source_set_refs=refs,
            check_ids=deepcopy(snapshot['check_ids']),author_requirement={k:deepcopy(requirement[k]) for k in ('facts','limit','overview')})
        f['background_selection']['author_requirement']['source_locator']=deepcopy(c4['source_locator'])
        f['selection_profile']=selection_profile(f)
        # Use the current descriptor's inspected name role, never a name whitelist.
        from app.services.patient_record_snapshots import authoring_bridge_sources
        descriptor=authoring_bridge_sources(conn,user_id=None,is_admin=True)
        for spec in f['fact_preparation']['source_sets']:
            fields={e['name_field'] for e in descriptor['entries'] if e['data_type'] in spec['data_types']}
            if len(fields)==1 and next(iter(fields)):
                spec['name_field']=next(iter(fields))
        sets=prepare_sets(enumeration['all_rows'],f['fact_preparation'],complete=True)
        plan=selection.plan(f,snapshot,sets)
        gold={d['row_id']:d for d in annotation['decisions']}
        assert {r['row_id'] for r in plan['candidates']}==set(gold)
        responses=[]
        for segment in plan['segments']:
            decisions=[dict(id=r['id'],decision=gold[r['row_id']]['decision'],reason=gold[r['row_id']]['reason_code']) for r in segment['candidates']]
            responses.append(selection.process(segment,dict(content=json.dumps(dict(decisions=decisions)),finish_reason='stop')))
        selected=selection.finalize(plan,responses)
        expected={d['row_id'] for d in annotation['decisions'] if d['decision']!='exclude'}
        assert set(selected['kept_row_ids'])==expected
        required=select(snapshot,sets,selection=selected)
        assert all(expected <= set(b['row_ids']) for b in required['by_object'].values())
        result=dict(schema_version='r2-offline-capacity/v1',mc='MC00761',model_calls=0,default_transaction_read_only='on',
            annotation_hash=annotation['annotation_hash'],source_sha256=annotation['source_sha256'],tokenizer_sha256=SHA256,
            W=64000,O=16384,input_budget=47616,objects=len(snapshot['object_ids']),checks=len(snapshot['check_ids']),
            capacity_parameters='synthetic offline 64K total_output contract; not live administrator approval',
            candidate_count=len(plan['candidates']),kept=len(selected['kept_row_ids']),excluded=len(selected['excluded_row_ids']),
            effective_original_rows=len(required['rows']),
            kept_unresolved=selected['kept_unresolved'],directory_pages=[dict(rows=len(s['candidates']),
                L=sum(count(m['content']) for m in s['request']['messages'])+64,U=s['request']['capacity_receipt']['input_upper_tokens']) for s in plan['segments']],
            directory_unreviewed=len(plan['unreviewed']),pages=[])
        seen=[]
        for index,page in pages:
            old=inputs.request(page['frozen'],snapshot,page['preparation'],page['target_pairs'],page_key=page['request']['request_identity'].get('page_key'))
            assert old['messages']==page['request']['messages']
            prep=deepcopy(page['preparation'])
            prep['required_sources']=required
            prep['coverage']['background_selection']=selected
            # Reader owner already read all exact originals in the saved input.
            # Drop only unneeded source rows; keep originals/refs/narrative bytes.
            prep['materials']=[m for m in prep['materials'] if m['kind']!='source_row' or set(m['object_ids']) & set(required['rows'])]
            req=inputs.request(f,snapshot,prep,page['target_pairs'],page_key=page['request']['request_identity'].get('page_key'))
            assert inputs.validate_manifest(req['manifest'])==req['messages']
            measured=counts(req['messages'],count)
            assert measured['U']==req['capacity_receipt']['input_upper_tokens']
            assert measured['reference']==21423
            seen.extend(tuple(p) for p in page['target_pairs'])
            result['pages'].append(dict(page=index,pairs=len(page['target_pairs']),**{k:measured[k] for k in
                ('reference','author_rules','background','narrative','target_and_contract','L','U')},
                headroom=47616-measured['U'],encoding=req['manifest'].get('background_encoding'),manifest_valid=True,
                messages_hash=digest(req['messages']),manifest_hash=req['manifest']['manifest_hash']))
        assert len(seen)==len(set(seen))==40
        assert len(result['pages'])==5
        result['all_pages_fit']=all(p['U']<=47616 for p in result['pages'])
        result['result_hash']=digest(result)
        RESULT.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    import sys
    configure()
    if '--annotate' in sys.argv:annotate()
    else:main()
