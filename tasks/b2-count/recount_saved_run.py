"""Read-only counterfactual admission of saved material; never executes a run.

Run from the checkout root with PYTHONPATH=backend. Tokenizer bytes are copied
only into a disposable storage root, not registered in the running platform.
The output contains lengths, hashes and counts, never source text or secrets.
"""
import argparse
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import socket
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from app.core.config import get_settings
from app.core.database import loads_json
from app.core.storage import LocalStorageBackend
from app.core.forbidden_models import assert_model_allowed
from app.services import packet_tokenizer_assets as assets, packet_v2_contract as contract
from app.services.packet_v2_capacity import freeze_capacity, count_request
from app.services.packet_v2_input import pages, request
from app.services.per_check_packet_contract import digest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--tokenizer', type=Path, required=True)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--chat-template-identity', required=True,
        help='Explicit counterfactual approval identity, never borrowed from the old byte policy')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with psycopg.connect(get_settings().pg_dsn, options='-c default_transaction_read_only=on', row_factory=dict_row) as conn:
        read_only = conn.execute('SHOW transaction_read_only').fetchone()['transaction_read_only']
        assert read_only == 'on'
        row = conn.execute('SELECT options_json,output_object_json FROM general_runs WHERE run_id=%s', (args.run_id,)).fetchone()
        assert row, 'saved_run_not_found'
        options = loads_json(row['options_json'], {})
        output = loads_json(row['output_object_json'], {})
        conn.rollback()
    # All subsequent work is pure local counting; reject any socket attempt.
    def no_network(*a, **kw):
        raise AssertionError('network_forbidden_during_recount')
    socket.socket.connect = no_network
    socket.create_connection = no_network
    frozen = options['_packet_execution']
    assert_model_allowed(frozen['runtime_config']['model'], where='b6d_saved_run_recount')
    assert frozen['runtime_config'].get('tokenizer') is None, 'expected_saved_null_counter'
    cached = options['_packet_v2_preparation']
    assert cached['hash'] == digest({k:v for k,v in cached.items() if k != 'hash'})
    snapshot = output['coverage_snapshot']
    assert cached['coverage_hash'] == snapshot['snapshot_hash']
    preparation = deepcopy(cached['preparation'])
    preparation['host_pairs'] = {(p['object_id'], p['check_id']):p['proof'] for p in preparation['host_pairs']}
    old_plan = pages(frozen, snapshot, preparation, input_cap=frozen['capacity_contract']['input_budget'])
    original_material_hash = digest(preparation['materials'])
    data = args.tokenizer.read_bytes()
    assert hashlib.sha256(data).hexdigest() == args.sha256
    with tempfile.TemporaryDirectory(prefix='b6d-offline-assets-') as folder, patch.object(assets, 'get_storage', return_value=LocalStorageBackend(Path(folder))):
        cap = frozen['capacity_contract']
        ref = assets.register_tokenizer_asset(data, sha256=args.sha256,
            chat_template_identity=args.chat_template_identity, registered_by='offline-counterfactual-only')
        capacity = dict(accepted_input_tokens=cap['route_input_limit'], effective_input_tokens=cap['route_input_limit'],
            output_tokens=cap['output_capability_tokens'], source=cap['capacity_source'], packet_v2=deepcopy(cap['approved_policy']))
        policy = capacity['packet_v2']
        policy.update(platform_tokenizer=ref, tokenizer_sha256=args.sha256, chat_template_identity=args.chat_template_identity)
        if policy.get('authoring_defaults') is not None:
            policy['authoring_defaults']['tokenizer'] = deepcopy(ref)
        new = deepcopy(frozen)
        new['runtime_config']['tokenizer'] = ref
        new['capacity_contract'] = freeze_capacity(SimpleNamespace(model_capacity=capacity), new['runtime_config'])
        new['tokenizer_artifact'] = contract.freeze_tokenizer({}, new['runtime_config'])
        new['extract_profile'] = contract.extract_profile(new)
        new['packet_spec_hash'] = digest({k:v for k,v in new.items() if k not in ('run_id','packet_spec_hash','snapshot_hash')})
        new['snapshot_hash'] = digest({k:v for k,v in new.items() if k != 'snapshot_hash'})
        new_plan = pages(new, snapshot, preparation, input_cap=new['capacity_contract']['input_budget'])
        single = []
        from tokenizers import Tokenizer
        encoder = Tokenizer.from_str(data.decode())
        synthetic = [dict(role='system', content='合成检查，保持原文、否定与时间。'),
            dict(role='user', content='hello 世界\n{"value":"001.20","unit":"μg"} 🧪')]
        synthetic_expected = math.ceil(1.02*(sum(len(encoder.encode(m['content']).ids) for m in synthetic)+64))+2048
        synthetic_counted = count_request(new, synthetic)['input_upper_tokens']
        assert synthetic_counted == synthetic_expected
        for index, oid in enumerate(snapshot['object_ids']):
            pairs = [(oid,cid) for cid in snapshot['check_ids'] if (oid,cid) not in preparation['host_pairs']]
            old_request = request(frozen, snapshot, preparation, pairs)
            new_request = request(new, snapshot, preparation, pairs)
            assert old_request['messages'] == new_request['messages'], 'source_or_wire_changed'
            receipt = count_request(new, new_request['messages'])
            local = sum(len(encoder.encode(m['content']).ids) for m in new_request['messages'])+64
            assert receipt['input_upper_tokens'] == math.ceil(1.02*local)+2048
            single.append(dict(object_index=index+1, pairs=len(pairs), messages_hash=digest(new_request['messages']),
                old_upper=old_request['capacity_receipt']['input_upper_tokens'], local_with_wrapper=local,
                new_upper=receipt['input_upper_tokens'], fits=receipt['input_upper_tokens'] <= cap['input_budget']))
        assert digest(preparation['materials']) == original_material_hash
        result = dict(run_id=args.run_id, transaction_read_only=read_only, rolled_back=True, model_calls=0,
            live_asset_registration=False, counterfactual_only=True, tokenizer=ref, tokenizer_bytes=len(data),
            saved_chat_template_identity=cap['chat_template_identity'],
            synthetic_text_count=dict(local_expected_upper=synthetic_expected, platform_counted_upper=synthetic_counted, equal=True),
            context_window_tokens=cap['context_window_tokens'], output_reserve_tokens=cap['output_reserve_tokens'], input_budget=cap['input_budget'],
            preparation_hash=cached['hash'], material_hash=original_material_hash, original_materials_unchanged=True,
            objects=len(snapshot['object_ids']), checks=len(snapshot['check_ids']),
            old=dict(pages=len(old_plan['pages']), blocked_pairs=len(old_plan['blocked_pairs']),
                saved_blocked_pairs=len(options['_packet_v2_blocked'])),
            new=dict(pages=len(new_plan['pages']), blocked_pairs=len(new_plan['blocked_pairs']),
                admitted_pairs=sum(len(p['target_pairs']) for p in new_plan['pages']),
                page_upper_tokens=[p['input_upper'] for p in new_plan['pages']],
                page_messages_hashes=[digest(p['request']['messages']) for p in new_plan['pages']]), single_objects=single)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k != 'single_objects'}, ensure_ascii=False))


if __name__ == '__main__':
    main()
