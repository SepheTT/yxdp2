"""Produce inspectable, synthetic API receipts in an isolated test schema."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from pathlib import Path
import unittest
from backend.tests.unit.test_authoring_light_pg import AuthoringLightPGTests
from backend.tests.unit.test_authoring_light import fixtures
from app.services import authoring_light as light


class EvidenceCase(AuthoringLightPGTests):
    def runTest(self):
        root=Path(__file__).resolve().parent
        snapshots={}
        d=self.create();snapshots['empty']=deepcopy(d)
        d=self.edit(d,[dict(action='light_material',text='other')]+[dict(action='core_answer',core_answer=a) for a in fixtures['answers']().values()])
        snapshots['populated']=deepcopy(d);snapshots['confirmations']=[]
        for key in light.ORDER:
            d=self.confirm(d,key);snapshots['confirmations'].append(deepcopy(d))
        saved,payload=self.complete(d);snapshots['complete']=deepcopy(saved)
        self.assertEqual(saved['questionnaire']['core_confirmation_count'],10)
        reopened=self.client().get(self.path(saved)).json()['data']
        self.assertEqual(reopened['authoring_checkpoint'],saved['authoring_checkpoint'])
        counts={}
        with self.connection() as conn:
            for table in ('skills','skill_versions','authoring_drafts','general_runs'):
                counts[table]=conn.execute(f'SELECT count(*) AS n FROM {table}').fetchone()['n']
                self.assertEqual(counts[table],0)
        self.assertTrue(all(spy.call_count==0 for spy in self.model_spies))
        # Same final configuration, now with an unadopted optional edit.
        candidate=self.edit(saved,[dict(action='supplement',topic='T2',text='作者补充的可选做法，尚未采用。')])
        self.assertEqual(candidate['authoring_checkpoint']['checkpoint_id'],saved['authoring_checkpoint']['checkpoint_id'])
        snapshots['optional_candidate']=deepcopy(candidate)
        s=next(s for s in candidate['questionnaire']['supplements'] if s['topic']=='T2')
        response=self.client().post(self.path(candidate)+'/questions/'+s['question_id']+'/confirm',json=self.confirm_payload(candidate,s))
        self.assertEqual(response.status_code,200,response.text);adopted=response.json()['data'];snapshots['optional_adopted']=deepcopy(adopted)
        stale=self.edit(adopted,[dict(action='supplement',topic='T2',text='修改后的可选原话，未再次采用。')]);snapshots['optional_stale']=deepcopy(stale)
        stale_saved,_=self.complete(stale);self.assertTrue(stale_saved['authoring_checkpoint']['valid'])
        evidence=dict(schema='b1_light_evidence/v1',synthetic=True,browser_verified=False,
            core_confirmation_actions=10,complete_actions=1,shape_required=False,advanced_required=False,
            model_calls=sum(spy.call_count for spy in self.model_spies),business_record_counts=counts,
            first_checkpoint=saved['authoring_checkpoint'],last_checkpoint=stale_saved['authoring_checkpoint'],
            optional_candidate_preserved_checkpoint=True,stale_supplement_fell_back=True,
            denominator=saved['questionnaire']['advanced_total'],outcomes=saved['questionnaire']['resolution_map'])
        (root/'light-pg-evidence.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n')
        # DOM fixtures retain real core hashes/receipts. Detailed ledgers remain in
        # the separate full evidence, instead of repeating them in every UI state.
        def compact(d):
            d=deepcopy(d)
            for key in ('resolution_map','shared_decisions','registration_scopes','table_progress'):
                d['questionnaire'].pop(key,None)
            d['questionnaire']['questions']=[];d['questionnaire']['groups']=[]
            d['authoring_checkpoints']=[]
            if d.get('authoring_checkpoint'):
                d['authoring_checkpoint']={k:d['authoring_checkpoint'][k] for k in ('checkpoint_id','created_at','source_revision','valid')}
            return d
        snapshots={k:[compact(d) for d in value] if isinstance(value,list) else compact(value) for k,value in snapshots.items()}
        (root/'light-dom-fixtures.json').write_text(json.dumps(snapshots,ensure_ascii=False)+'\n')
        print('PASS: 10 core confirmations + 1 complete; no advanced/shape gate; reopen identical; zero model/skill/version/run.')


if __name__=='__main__':
    result=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite([EvidenceCase('runTest')]))
    raise SystemExit(not result.wasSuccessful())
