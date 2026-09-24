"""Synthetic selector controls, not imported source material or model judgments."""
import copy
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app.services.source_qa_retrieval_policy import select_ranking, admit_objects, COMBINED_POLICY, LEGACY_COMBINED_POLICY
from app.services import source_qa_contract as contract
from backend.tests.unit.test_source_qa_retrieval import item

class QualificationTests(unittest.TestCase):
    def select(self,pool,q,reason=None,new=True):
        ranked=[{**c,'_rerank_score':c['retrieval_scores']['hybrid']} for c in pool]
        a={};before=copy.deepcopy(pool)
        selected,_,_=select_ranking(pool,ranked,limit=12,query=q,reason=reason,common_reserves=True,qualified_reserves=new,audit=a)
        self.assertEqual(pool,before)
        return selected,a
    def test_wrong_objects_never_gain_reserve_from_number_or_dimension(self):
        for count in [2,5,9]:
            for separate_docs in [False,True]:
                pool=[item('direct',1,doc='manual')];pool[0]['text']='Orion设备的额定电压220V及规格。'
                for i in range(count):
                    c=item('noise'+str(i),.9-i*.01,'structure'+str(i),doc='noise'+str(i) if separate_docs else 'manual')
                    c.update(text='Vega设备额定电压220V及规格。',structural_ref={'table_id':'structure'+str(i),'unit_kind':'table_row'});pool.append(c)
                for reason in [None,'busy','deadline_exhausted']:
                    selected,a=self.select(pool,'Orion设备的额定电压是否为220V，规格是什么？',reason)
                    self.assertFalse(any(x['candidate_id'].startswith('noise') for x in a['reserves']))
                    docs=[{'source_document_id':d} for d in dict.fromkeys(c['doc_id'] for c in pool)]
                    self.assertIn('direct',[c['candidate_id'] for c in admit_objects(selected,docs)])
    def test_same_table_correct_literal_remains_selected(self):
        for q,right,wrong in [('甲设备额定220V','甲设备额定220V','乙设备额定220V'),('Orion额定220V','Orion额定220V','Vega额定220V')]:
            pool=[item('wrong',1,'t'),item('right',.1,'t')]
            for c,text in zip(pool,[wrong,right]):c.update(text=text,structural_ref={'table_id':'t','unit_kind':'table_row'})
            selected,a=self.select(pool,q);self.assertEqual(selected[0]['candidate_id'],'right')
    def test_verified_table_context_can_supply_object_not_sibling(self):
        # Gateway's canonical table-context representation carries title/header
        # in evidence_text. A made-up sibling text/title is not consulted.
        pool=[item('noise',1,'wrong'),item('row',.1,'t')]
        for c in pool:c.update(text='额定电压220V',structural_ref={'table_id':c['candidate_id'],'unit_kind':'table_row'})
        pool[0]['unverified_title']='Orion设备';pool[1]['evidence_text']='表名：Orion设备参数\n额定电压：220V'
        selected,a=self.select(pool,'Orion设备额定电压？');self.assertEqual(selected[0]['candidate_id'],'row')
        self.assertNotIn('noise',[x['candidate_id'] for x in a['reserves']])
    def test_numeric_model_and_clause_queries_are_not_filtered(self):
        for q in ['220V','第12条','X200型号']:
            pool=[item('right',1),item('other',.1,'t')];pool[0]['text']=q;pool[1]['text']='其他说明'
            if q=='第12条':pool[0]['exact_clause_anchor']=True
            selected,a=self.select(pool,q);self.assertEqual(selected[0]['candidate_id'],'right');self.assertEqual(len(selected),2)
    def test_latin_abbreviation_does_not_reserve_longer_word(self):
        from app.services.document_retrieval_gateway import _candidate_query_signal
        for text in ['Captopril', 'CAPD', 'XCAP', 'CAP123']:
            self.assertEqual(_candidate_query_signal(('cap',), {'text': text})[0], 0)
        for text in ['CAP患者', '成人CAP', '(cap)', 'ＣＡＰ', 'CAP-related']:
            self.assertGreater(_candidate_query_signal(('cap',), {'text': text})[0], 0)
        for reason in [None, 'deadline_exhausted', 'busy']:
            pool = [item('direct', 1), item('noise', .009, 't')]
            pool[0]['text'] = 'CAP诊断标准'
            pool[1].update(text='卡托普利Captopril片剂', structural_ref={'table_id': 't', 'unit_kind': 'table_row'})
            selected, audit = self.select(pool, 'CAP诊断标准是什么？', reason)
            self.assertEqual(selected[0]['candidate_id'], 'direct')
            self.assertNotIn('noise', [r['candidate_id'] for r in audit['reserves']])
            self.assertIn('noise', [r['candidate_id'] for r in selected])

    def test_no_reliable_reserve_keeps_ranking(self):
        pool=[item('first',1),item('table',.1,'t')];pool[0]['text']='设备说明';pool[1].update(text='设备说明',structural_ref={'table_id':'t','unit_kind':'table_row'})
        selected,a=self.select(pool,'有哪些设备？');self.assertEqual(a['reserves'],[]);self.assertEqual(selected[0]['candidate_id'],'first')
    def test_legacy_frozen_version_keeps_old_semantics(self):
        with patch('app.core.config.get_settings',return_value=SimpleNamespace(reranker_reuse_probe_enabled=True)):
            f=contract.freeze(question='q',actor='u',session_id='s',context={},history=[],scope={})
        self.assertEqual(f['ranking_execution']['version'],COMBINED_POLICY)
        f['ranking_execution']['version']=LEGACY_COMBINED_POLICY;f.pop('hash');f['hash']=contract.digest(f);contract.validate_frozen(f)
        pool=[item('direct',1),item('wrong',.1,'t')];pool[0]['text']='Alpha设备220V';pool[1].update(text='Beta设备220V',structural_ref={'table_id':'t','unit_kind':'table_row'})
        self.assertEqual(self.select(pool,'Alpha设备220V',new=False)[0][0]['candidate_id'],'wrong')
        self.assertEqual(self.select(pool,'Alpha设备220V')[0][0]['candidate_id'],'direct')
if __name__=='__main__':unittest.main()
