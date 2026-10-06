#!/usr/bin/env python3
"""Read-only L7 frozen-material replay. Counts, hashes and reasons only; no generation."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
os.environ['YXDP2_TEST_MODE'] = '1'  # Never load .env.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
import psycopg
from psycopg.rows import dict_row
from app.services.material_blocks import label_catalog as cards
from app.services.patient_record_medication_contract import MedicationScope, IDENTITY_FIELDS
from app.services.patient_record_medication_projection import catalog_from_text
from app.services.patient_record_medication_service import medication_list_for_scope

RUNS = {
    's1': ['30b3b0ad-79bc-4c7f-ad36-7dc5f0cc6cd8', '7c77ad03-86a6-4020-bbf4-8f3849c6e937'],
    's4': ['88fdea65-6803-4967-8af7-75d31cd0cfde', '344dcf30-33fc-48b0-8594-37cf33c233dc'],
    's5': ['d308b602-6697-4693-96f7-75c5fa39287b', '67054685-17cf-4c08-9494-05d110e3ad2f'],
}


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
                reason_counts=Counter(); matched=0; groups=set()
                for row in rows:
                    groups.add(cards.group_key(row))
                    choice=cards.catalog_choice(row,docs,prefs,transition.get('hospital_id'),complete)
                    reason_counts.update(choice['reason_codes']);matched+=bool(choice['selected'])
                results.append(dict(sample=sample,frozen_input_hash=cards.digest({k:context[k] for k in IDENTITY_FIELDS}),
                    terminology_hash=cards.digest(context.get('terminology_ref')),catalog_hash=cards.digest([cards.metadata(d) for d in docs]),
                    drug_entries=len(rows),product_groups=len(groups),unclassified_entries=navigation['undetermined']['count'],
                    confirmed_cards=len(confirmed),exact_selected=matched,reason_counts=dict(reason_counts),
                    read=0,admitted=0,actually_delivered=0,mismatch=0 if matched == 0 else None,
                    limitation='no_confirmed_cards_no_positive_gold' if not confirmed else 'selection_only_requires_pharmacist_gold'))
        conn.rollback()
    output=dict(read_only=True,model_calls=0,database_writes=0,original_text_exported=False,
        results=results,positive_gold_verified=False)
    args.output.write_text(json.dumps(output,ensure_ascii=False,indent=2))
    print(json.dumps(output,ensure_ascii=False))


if __name__=='__main__':main()
