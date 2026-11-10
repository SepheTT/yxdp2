"""Read-only counts of saved packet requests; emits no patient text."""
import hashlib
import json
import math
from pathlib import Path

from tokenizers import Tokenizer
from readonly import configure, database

TOKENIZER = Path('/Users/ryan/.yxdp2/ppi-small-model-exp/batch0/frozen/tokenizer.json')
SHA256 = '5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42'


def obj(value):
    return json.loads(value) if isinstance(value, str) else value


def counter():
    data = TOKENIZER.read_bytes()
    assert hashlib.sha256(data).hexdigest() == SHA256
    encoder = Tokenizer.from_str(data.decode())
    return lambda s: len(encoder.encode(s).ids)


def measure(messages, count):
    """Content token counts + the platform's 64-token wrapper allowance.

    Material fragments include their JSON wrappers. Boundary differences and
    all remaining contracts/targets are assigned to target_and_contract.
    """
    dumps = lambda value: json.dumps(value, ensure_ascii=False, separators=(',', ':'))
    body = json.loads(messages[1]['content'])
    groups = dict(reference=0, author_rules=0, background=0, narrative=0)
    for material in body['materials']:
        key = {'reference': 'reference', 'local_rule': 'author_rules',
               'rule': 'author_rules', 'narrative': 'narrative'}.get(material['kind'])
        if key:
            groups[key] += count(dumps(material))
    groups['background'] = count(dumps(body['background_do_not_answer'])) if body['background_do_not_answer'] else 0
    local = sum(count(m['content']) for m in messages) + 64
    groups['target_and_contract'] = local - sum(groups.values())
    upper = math.ceil(1.02 * local) + 2048
    without_refs = {**body, 'materials': [m for m in body['materials'] if m['kind'] != 'reference']}
    lower = count(messages[0]['content']) + count(dumps(without_refs)) + 64
    return dict(**groups, L=local, U=upper,
        fits_O32768=upper+32768 <= 65536, fits_O16384=upper+16384 <= 65536,
        zero_reference_counterfactual_L=lower, zero_reference_counterfactual_U=math.ceil(1.02*lower)+2048,
        reference_units=sum(m['kind']=='reference' for m in body['materials']),
        targets=len(body['targets']))


def main():
    configure()
    from app.services.packet_v2_input import request as rebuild
    count = counter()
    wanted = [('PPI', '91687798', 'MC01674'), ('PPI', '91687798', 'MC00761'),
              ('PPI', '91687798', 'MC03844'), ('LAB', 'b7cec65b', 'MC03463')]
    result = dict(tokenizer_sha256=SHA256, default_transaction_read_only='on', units=[])
    with database() as conn:
        for kind, prefix, code in wanted:
            run = conn.execute('''SELECT r.run_id, r.skill_version_id, v.version_id, r.agent_trace_json
                FROM general_runs r JOIN encounter_versions v ON
                  r.inputs_json::jsonb->'general_input'->'encounter'->>'version_id'=v.version_id
                WHERE r.skill_version_id LIKE %s AND r.status='success'
                  AND v.source_metadata_json::jsonb->'source'->>'mc_code'=%s
                  AND EXISTS (SELECT 1 FROM workflow_v2_iteration_items i WHERE i.parent_run_id=r.run_id)
                ORDER BY r.created_at DESC LIMIT 1''', (prefix+'%', code)).fetchone()
            unit = dict(kind=kind, mc=code, skill_version_prefix=prefix, pages=[])
            if not run:
                unit['blocked'] = 'exact_version_saved_preparation_unavailable'
            else:
                snapshot = obj(run.pop('agent_trace_json'))['check_items_snapshot']
                unit.update(run)
                items = conn.execute('''SELECT item_index, frozen_input_json FROM workflow_v2_iteration_items
                    WHERE parent_run_id=%s ORDER BY item_index''', (run['run_id'],)).fetchall()
                for item in items:
                    frozen = obj(item['frozen_input_json'])
                    request = frozen.get('request') or {}
                    if request.get('messages'):
                        replay = rebuild(frozen['frozen'], snapshot, frozen['preparation'],
                            frozen['target_pairs'], page_key=request['request_identity'].get('page_key'))
                        assert replay['messages'] == request['messages'], 'saved_request_replay_changed'
                        measured = measure(replay['messages'], count)
                        assert measured['U'] == replay['capacity_receipt']['input_upper_tokens']
                        unit['pages'].append(dict(index=item['item_index'], replay_equal=True, **measured))
                if unit['pages']:
                    unit['maximum'] = max(unit['pages'], key=lambda p:p['L'])
                    unit['all_pages_fit_O32768'] = all(p['fits_O32768'] for p in unit['pages'])
                    unit['all_pages_fit_O16384'] = all(p['fits_O16384'] for p in unit['pages'])
            result['units'].append(unit)
    path = Path(__file__).with_name('R0-saved-counts.json')
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
