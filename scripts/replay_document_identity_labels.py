#!/usr/bin/env python3
"""Read-only L7 frozen-material replay. Counts, hashes and reasons only; no generation."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
os.environ['YXDP2_TEST_MODE'] = '1'  # Never load .env.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services.material_blocks import label_catalog as cards
from app.services.patient_record_medication_contract import MedicationScope, IDENTITY_FIELDS
from app.services.patient_record_medication_projection import catalog_from_text
from app.services.patient_record_medication_service import medication_list_for_scope
from app.services.material_blocks.label_sections import LabelReader
from app.services.material_blocks import medication_lookup
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.assembly import DeliverySet
from app.services.knowledge_source_projection_service import HostReceiptRegistry

RUNS = {
    's1': ['30b3b0ad-79bc-4c7f-ad36-7dc5f0cc6cd8', '7c77ad03-86a6-4020-bbf4-8f3849c6e937'],
    's4': ['88fdea65-6803-4967-8af7-75d31cd0cfde', '344dcf30-33fc-48b0-8594-37cf33c233dc'],
    's5': ['d308b602-6697-4693-96f7-75c5fa39287b', '67054685-17cf-4c08-9494-05d110e3ad2f'],
}

# Independent name/form expectations for the known positive real inventory.
# This is an identity check, not a pharmacist's judgement about order strength.
EXPECTED_PRODUCTS = {
    '甲泼尼龙琥珀酸钠': ('注射用甲泼尼龙琥珀酸钠', '注射用'),
    '头孢噻肟钠': ('注射用头孢噻肟钠', '注射用'),
    '碘海醇': ('碘海醇注射液', '注射液'),
    '地塞米松磷酸钠': ('地塞米松磷酸钠注射液', '注射液'),
    '左乙拉西坦': ('左乙拉西坦口服溶液', '口服溶液'),
}


class ReadOnlyLabelReader(LabelReader):
    """Replay exact sections without persisting/impersonating a new host run.

    Historical runs have no new host scope. Use the real gateway's user ACL and
    current-source authorization, not a mocked gateway result. Repeatable-read
    supplies snapshot consistency instead of SELECT FOR UPDATE. Production
    LabelReader retains its locks and persisted skill-run purpose unchanged.
    """
    def card_fragments(self, doc):
        from app.services import document_identity_extractor as extractor
        from app.services import document_retrieval_gateway as gateway
        load, resolve, fetch = extractor.load_document, gateway.resolve_retrieval_scope, gateway.fetch_evidence

        def read_document(conn, doc_id, *, lock=False):
            return load(conn, doc_id, lock=False)

        def readable_scope(conn, context, requested_scope):
            if (context.actor_user_id != self.actor or context.persisted_run_id != self.run_id
                    or set(requested_scope.requested_doc_ids) != {doc['doc_id']}):
                raise ValueError('replay_scope_mismatch')
            return resolve(conn, gateway.AuthorizationContext(kind='user_chat', actor_user_id=self.actor), requested_scope)

        def read_chunks(*args, **kwargs):
            opened = fetch(*args, **kwargs)
            self.gateway_read_calls = getattr(self, 'gateway_read_calls', 0) + 1
            self.gateway_chunks_read = getattr(self, 'gateway_chunks_read', 0) + len(opened)
            return opened

        with patch.object(extractor, 'load_document', side_effect=read_document), \
                patch.object(gateway, 'resolve_retrieval_scope', side_effect=readable_scope), \
                patch.object(gateway, 'fetch_evidence', side_effect=read_chunks):
            return super().card_fragments(doc)


def replay_sections(conn, run, rows, docs, choices):
    reader = ReadOnlyLabelReader(conn, run['run_id'], run['user_id'],
        HostReceiptRegistry(request_id='read-only-replay', run_id=run['run_id']))
    reader.documents = [d for d in docs if not d['reason'] and any(cards.related(r, d['card']) for r in rows)]
    reader.scope = dict(selections={cards.group_key(row): {k: v for k, v in choice.items() if k != 'selected'}
        for row, choice in zip(rows, choices)}, transition={'mode': 'confirmed_only'}, preferences_revision=0)
    # Same host lookup grouping; no search tool, embedding, reranker or model.
    class NoSearch:
        executors = {}
    budget = RunBudget()
    packets = medication_lookup.lookup([dict(block_id='record.medications', items=rows)], NoSearch(), budget, label_reader=reader)
    admitted, omitted = medication_lookup.fit(packets, dict(messages=[dict(role='user',
        content=json.dumps({'medications': rows}, ensure_ascii=False))]), budget)
    delivery = DeliverySet({})
    for packet in admitted:
        delivery.receive('search_skill_kb', packet['payload'])

    def complete_doses(values):
        count = 0
        for packet in values:
            hits = [h for h in packet['payload']['results'] if h.get('section_name') in ('用法用量', 'DOSAGE AND ADMINISTRATION')]
            count += bool(hits) and all(h.get('section_complete') is True and not h.get('truncated') for h in hits)
        return count

    return dict(read=sum(len(p['payload']['results']) for p in packets),
        gateway_read_calls=getattr(reader, 'gateway_read_calls', 0),
        gateway_chunks_read=getattr(reader, 'gateway_chunks_read', 0),
        admitted=sum(len(p['payload']['results']) for p in admitted),
        complete_dose_packets_read=complete_doses(packets), complete_dose_packets_admitted=complete_doses(admitted),
        replay_delivery_registered=len(delivery.kb_section_content),
        read_reason_counts=dict(Counter(c for p in packets for c in p.get('reason_codes', []))),
        admission_reason_counts=dict(Counter(p['reason'] for p in omitted)),
        actually_delivered=0)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dsn',required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    resources=Path(__file__).resolve().parents[1]/'backend/app/retrieval/linearrag/resources'
    catalog=catalog_from_text((resources/'drug_names.txt').read_text(),(resources/'drug_aliases.txt').read_text())
    results=[]
    with psycopg.connect(args.dsn,row_factory=dict_row) as conn:
        conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
        conn.execute('SET LOCAL default_transaction_read_only=on')
        for sample,run_ids in RUNS.items():
            for run_id in run_ids:
                run=conn.execute('SELECT * FROM general_runs WHERE run_id=%s',(run_id,)).fetchone()
                binding=conn.execute('SELECT context_json FROM encounter_run_bindings WHERE run_id=%s',(run_id,)).fetchone()
                if not run or not binding:raise ValueError('frozen_run_missing')
                context=cards.obj(binding['context_json'])
                count=conn.execute('SELECT max(page_no) AS n FROM document_parse_pages WHERE parse_run_id=%s',(context['parse_run_id'],)).fetchone()['n']
                scope=MedicationScope(**{k:context[k] for k in IDENTITY_FIELDS},expected_page_count=count)
                meds=medication_list_for_scope(conn,scope,catalog,legacy='terminology_ref' not in context,computed_at='frozen')
                # Use the same host grouping as the material path, including raw name and specifications.
                from app.services.patient_record_medication_tool import slim_list,MedicationInput
                navigation=slim_list(meds,MedicationInput(page_size=100,detail=True))
                if navigation.get('next_cursor') is not None:raise ValueError('replay_requires_full_medication_list')
                rows=navigation['entries'] if 'entries' in navigation else navigation['items']
                rows=[r for r in rows if r['classification']=='drug']
                docs=cards.inventory(conn,run['user_id'])
                prefs=cards.setting(conn,'drug_label_preferences_v1')
                transition=cards.setting(conn,'drug_label_transition_v1')
                confirmed=[d for d in docs if not d['reason']]
                complete=cards.catalog_complete(conn,run['user_id'])
                reason_counts=Counter(); matched=0; groups=set(); choices=[]; diagnostics=Counter(); mismatch=0
                for row in rows:
                    groups.add(cards.group_key(row))
                    choice=cards.catalog_choice(row,docs,prefs,transition.get('hospital_id'),complete)
                    choices.append(choice)
                    reason_counts.update(choice['reason_codes']);matched+=bool(choice['selected'])
                    drug=cards.name_form(row.get('name'))[0]
                    code = 'selected' if choice['selected'] else '|'.join(choice['reason_codes'])
                    diagnostics[(drug, code)] += 1
                    if choice['selected']:
                        p=choice['selected']['card']['product']
                        expected=EXPECTED_PRODUCTS.get(drug)
                        mismatch += not expected or (p['generic_name'],p['dosage_form']) != expected
                reads=replay_sections(conn,run,rows,docs,choices)
                results.append(dict(sample=sample,frozen_input_hash=cards.digest({k:context[k] for k in IDENTITY_FIELDS}),
                    terminology_hash=cards.digest(context.get('terminology_ref')),catalog_hash=cards.digest([cards.metadata(d) for d in docs]),
                    drug_entries=len(rows),product_groups=len(groups),unclassified_entries=navigation['undetermined']['count'],
                    confirmed_cards=len(confirmed),exact_selected=matched,reason_counts=dict(reason_counts),
                    relevant_frozen_cards=sum(not d['reason'] and any(cards.related(r,d['card']) for r in rows) for d in docs),
                    unidentified_confirmed_cards=sum(not (d['card'].get('product') or {}).get('generic_name') for d in confirmed),
                    diagnostics=[dict(drug_class=drug,reason_code=code,count=n) for (drug,code),n in sorted(diagnostics.items())],
                    **reads,mismatch=mismatch,
                    limitation='read_only_user_acl_sections_and_label_packet_fit;no_live_host_run_or_model_delivery;order_product_fields_not_inferred'))
        conn.rollback()
    output=dict(read_only=True,model_calls=0,database_writes=0,original_text_exported=False,
        results=results,positive_gold_verified=False, mismatch_scope='independent_generic_name_and_form_expectations',
        read_authorization='real_gateway_user_chat_acl_current_sources;host_freeze_verified_separately_in_pg_tests')
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2))
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':main()
