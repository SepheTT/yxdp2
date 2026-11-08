"""Independently join frozen leaves, active bindings, group receipts and body anchors."""
from collections import Counter
from pathlib import Path
import json
from app.services.authoring_questions import digest

ROOT=Path(__file__).resolve().parent
baseline={r['kind']:r for r in json.loads((ROOT/'synthetic-expansions.json').read_text())}
for filename in ('burden-synthetic-evidence.json','burden-pg-evidence.json'):
    for record in json.loads((ROOT/filename).read_text()):
        n=record['total'];rows=record['resolution_map'];kind=record['kind']
        assert len(rows)==len({r['question_id'] for r in rows})==n
        groups={g['group_confirmation_id']:g for g in record['group_receipts']}
        decisions={d['decision_id']:d for d in record['decision_catalog']}
        rows_by_id={r['question_id']:r for r in rows}
        adopted_members=[m['question_id'] for g in groups.values() for m in g['members']]
        assert len(adopted_members)==len(set(adopted_members))==n
        assert record['body_hash']==digest(record['adopted_body'])
        for group in groups.values():
            assert digest(group['members'])==group['group_members_hash']
            assert digest(group['decision_snapshots'])==group['decision_bundle_hash']
            for decision in group['decision_snapshots']:
                for index,source in enumerate(decision['answer']['sources']):
                    if source['kind']=='source_text':
                        key=decision['decision_id']+':'+str(index)
                        assert group['source_context_attestations'][key]==digest(dict(source=source,context=group['source_context_snapshot'][key],
                            question_ids=sorted(m['question_id'] for m in group['members'] if m['decision_id']==decision['decision_id'])))
        assert Counter(r['template_id'].split('.')[0] for r in rows)==baseline[kind]['by_group']
        if filename=='burden-synthetic-evidence.json':
            assert {r['question_id'] for r in rows}=={r['question_id'] for r in baseline[kind]['questions']}
        for row in rows:
            group=groups[row['group_confirmation_id']]
            member=next(m for m in group['members'] if m['question_id']==row['question_id'])
            assert digest(member)==row['member_hash']
            assert group['family_id']==row['family_id']
            assert member['decision_id']==row['decision_id']
            assert member['content_revision']==row['content_revision']==decisions[row['decision_id']]['content_revision']
            for dependency,ref in member.get('forced_dependencies',{}).items():
                assert ref==rows_by_id[dependency]['resolution_ref']
                assert rows_by_id[dependency]['status']!='confirmed_not_applicable'
            snapshot=next(d for d in group['decision_snapshots'] if d['decision_id']==row['decision_id'])
            assert snapshot==decisions[row['decision_id']]
            assert any(p['question_id']==row['question_id'] and p['bindings']==sorted(i['id'] for i in row['bindings'])
                for coverage in group['displayed_coverage_snapshot'] for cell in coverage['cells'] for p in cell['pairs'])
            if row['body_location']:
                assert row['body_location']['section'] in record['adopted_body']
            else:
                assert row['status']=='confirmed_not_applicable' or row['destination'] in {'authoring_only','output_shape'}
        assert len(groups)==record['content_confirmations']
        print(filename,kind,'PASS:',n,'unique leaves, exact member receipts, decision versions and body destinations;',len(groups),'real group actions')
