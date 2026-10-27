"""Named-document chapter locator stays inside frozen versions and bounded ranks."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from app.services import document_retrieval_gateway as gateway
from app.services import source_qa_retrieval_policy as policy
from app.services.document_version_scope_service import CanonicalDocumentScope

class NamedTopicTests(unittest.TestCase):
    def test_generic_literal_titles_not_drug_aliases(self):
        titles={'d':'仓储设备安全维护管理手册.pdf','e':'发电设备维护管理手册.pdf'}
        self.assertEqual(gateway._named_document_fragments('仓储设备的维护周期是什么',titles),{})
        self.assertEqual(gateway._named_document_fragments('维护管理手册有什么',titles),{})
        self.assertEqual(gateway._named_document_fragments('维护管理手册有什么',{**titles,'f':'第三份维护管理手册'}),{})
        self.assertEqual(gateway._named_document_fragments('设备适用范围',titles),{})
        self.assertEqual(gateway._named_document_fragments('Captopril indication',{'d':'CAP guide'}),{})
        self.assertEqual(gateway._named_document_fragments('Crestor indications',{'d':'Crestor guide'}),{'d':'crestor'})
        self.assertEqual(gateway._named_document_fragments('Warehouse manual maintenance',{'d':'Warehouse manual handbook'}),{'d':'warehousemanual'})

    def test_sql_requires_named_document_and_exact_projection_triple(self):
        s=SimpleNamespace(doc_ids=('d','e'),canonical_scopes=(CanonicalDocumentScope('d','r','p'),CanonicalDocumentScope('e','other','other-p')),
                          authoritative_doc_title=lambda d:{'d':'仓储设备管理手册','e':'发电设备手册'}[d])
        with patch.object(gateway,'fetch_all',side_effect=[[{'doc_id':'d','section_path_json':['维护周期'],'label':'维护周期'}],
             [{'doc_id':'d','chunk_id':'c','evidence_text':'每月维护。'}]]) as fetch:
            hits=gateway._named_document_topic_hits(None,query='仓储设备管理手册维护周期',scope=s)
            self.assertTrue(hits[0]['named_document_topic_anchor'])
            self.assertEqual(fetch.call_args_list[0].args[-1],(['d'],['r'],['p']))
            sql,params=fetch.call_args.args[1:]
            self.assertEqual(sql.count('%s'),len(params))
            self.assertIn('topic_order <= 2',sql)
        with patch.object(gateway,'fetch_all') as fetch:
            self.assertEqual(gateway._named_document_topic_hits(None,query='维护周期',scope=s),[])
            fetch.assert_not_called()

    def test_resolved_label_documents_locate_the_named_section(self):
        # A label is named by product only; its upload title also carries the
        # maker and strength, so title coverage alone never names it.
        titles={'a':'甲泼尼龙片-山东鲁抗医药集团有限责任公司-4mg.pdf','b':'甲泼尼龙片-山东新华鲁抗医药有限公司-4mg.pdf'}
        s=SimpleNamespace(doc_ids=('a','b','x'),canonical_scopes=(CanonicalDocumentScope('a','r','p'),
                          CanonicalDocumentScope('b','r2','p2'),CanonicalDocumentScope('x','r3','p3')),
                          authoritative_doc_title=lambda d:{**titles,'x':'复方鲜竹沥液-江西南昌济生制药有限公司-20ml.pdf'}[d])
        with patch.object(gateway,'fetch_all') as fetch:
            self.assertEqual(gateway._named_document_topic_hits(None,query='甲泼尼龙片的【规格】是多少？',scope=s),[])
            fetch.assert_not_called()
        with patch.object(gateway,'fetch_all',side_effect=[
                [{'doc_id':'a','section_path_json':['规格'],'label':'【规格】'},
                 {'doc_id':'a','section_path_json':['药品名称'],'label':'【药品名称】'},
                 {'doc_id':'b','section_path_json':['规格'],'label':'【规格】'}],
                [{'doc_id':'a','chunk_id':'c','evidence_text':'4mg'}]]) as fetch:
            hits=gateway._named_document_topic_hits(None,query='甲泼尼龙片的【规格】是多少？',scope=s,named_doc_ids=('a','b'))
            self.assertTrue(hits[0]['named_document_topic_anchor'])
            self.assertEqual(fetch.call_args_list[0].args[-1],(['a','b'],['r','r2'],['p','p2']))
            self.assertEqual(fetch.call_args.args[-1][-2:],(['a','b'],['["规格"]','["规格"]']))

    def test_span_read_requires_exact_projection_scope_text_and_ref(self):
        from app.services.document_structure_annotation_service import build_document_structure_annotation
        from app.services.document_retrieval_projection_service import build_document_retrieval_projection_v3
        ir = {'schema_version':'document_ir/v3','ir_hash':'sha256:test','blocks':[
            {'block_id':'b','block_kind':'paragraph','role_hint':'body','page_no':1,
             'page_order_index':1,'order_index':1,'text':'溶液。【适应症】本品适用于患者。'}]}
        a = build_document_structure_annotation(ir,source_document_id='d',parse_run_id='r',annotation_id='a')
        p = build_document_retrieval_projection_v3(ir,a,source_document_id='d',parse_run_id='r',projection_id='p',
              embedding_identity={'model':'test','revision':'v1','dimension':8})
        record = {'source_document_id':'d','parse_run_id':'r','ruleset_version':'document_structure_rules/v14'}
        chunks = [c for c in p['chunks'] if c['chunk_kind']=='heading']
        for mutation in (None,'evidence_text','source_ref','source_unit_id'):
            c = chunks[0]
            row = {**c,'kb_chunk_id':c['chunk_id'],'source_unit_type':'unknown'}
            if mutation is not None: row[mutation] = {} if mutation=='source_ref' else 'forged'
            with patch.object(gateway,'fetch_one',return_value=record), \
                 patch.object(gateway,'load_document_ir_view',return_value={'document_ir':ir}), \
                 patch('app.services.document_retrieval_projection_repository_service.load_retrieval_projection',return_value=p):
                gateway._hydrate_source_span_types(None,[row])
            self.assertEqual(row['source_unit_type'],'heading' if mutation is None else 'unknown')
        with patch.object(gateway,'fetch_one',return_value={**record,'source_document_id':'other'}):
            row = {**chunks[0],'kb_chunk_id':chunks[0]['chunk_id'],'source_unit_type':'unknown'}
            gateway._hydrate_source_span_types(None,[row])
            self.assertEqual(row['source_unit_type'],'unknown')

    def test_two_reserves_survive_ranking_and_read_admission(self):
        cs=[{'candidate_id':f'c{i}','chunk_id':f'c{i}','doc_id':'d','parse_run_id':'r','projection_id':'p',
             'retrieval_scores':{'hybrid':i/20},**({'named_document_topic_anchor':True} if i<2 else {})} for i in range(16)]
        ranked=[{**c,'_rerank_score':i/20} for i,c in enumerate(cs)]
        for reason,rank in [(None,ranked),('unavailable',[])]:
            selected,_,basis=policy.select_ranking(cs,rank,limit=12,reason=reason,query='仓储设备管理手册维护周期',
                common_reserves=True,policy_version=policy.VERSION)
            self.assertEqual([c['candidate_id'] for c in selected[:2]],['c0','c1'])
            admitted=policy.admit_objects(selected,[{'source_document_id':'d'}],ranking_basis=basis)
            self.assertEqual([c['candidate_id'] for c in admitted[:2]],['c0','c1'])
            self.assertEqual(len(admitted),5)

    def test_ordinary_queries_retain_original_rank_and_admission(self):
        cs=[{'candidate_id':f'c{i}','doc_id':'d','retrieval_scores':{'hybrid':i/10}} for i in range(8)]
        rank=[{**c,'_rerank_score':i/10} for i,c in enumerate(cs)]
        kwargs=dict(limit=5,common_reserves=True,query='普通主题',policy_version=policy.VERSION)
        self.assertEqual(policy.select_ranking(cs,rank,**kwargs),policy._select_ranking(cs,rank,**kwargs))
        ds=[{'source_document_id':'d'}]
        self.assertEqual(policy.admit_objects(rank,ds,ranking_basis='complete_cross_encoder'),
                         policy._admit_objects(rank,ds,ranking_basis='complete_cross_encoder'))

if __name__=='__main__':unittest.main()
