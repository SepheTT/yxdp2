"""Finding-local floor projection and trusted synthetic formal-run replay."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import gzip
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.services import user_table_review as table
from app.services.evidence_floor_service import audit_evidence_floor
from app.services.knowledge_source_projection_service import HostReceiptRegistry
from scripts.replay_table_child_floor import replay


def finding(reason='1. 剂量：不合理。原剂量80mg', **kwargs):
    return dict(conclusion=reason.splitlines()[0], reason=reason, verdict='已核对依据',
                require='record', basis=[], gap_reasons=[], review_reasons=[], rejected_citations=[], **kwargs)


class ChildFloorTests(TestCase):
    def setUp(self):
        self.obj = dict(item_key='one', rows=[dict(row=2, fields={'剂量':'80mg'})])
        self.floor = dict(schema_version='evidence_floor/v1', findings=[finding()], needs_manual=False,
                          original_output='总体结论：不合理\n1. 剂量：不合理。原剂量80mg')
        self.child = dict(run_id='child', status='success', evidence_floor=self.floor,
                          rejected_citations=[{'reason':'child_quote_not_delivered'}])

    def extract(self):
        return table.extract_child_result(self.obj, 'persisted safe output', self.child, table.DEFAULT_RESULT_FORMAT)

    def test_floor_is_only_evidence_authority_and_adds_object_coordinates(self):
        basis = dict(kind='kb',source_ref='child-ref',quote='子运行已核对资料',document_name='简称',page_no=1)
        self.floor['findings'][0]['basis'] = [basis]
        with patch.object(table,'_child_basis',side_effect=AssertionError('no second matcher')):
            result=self.extract()
        self.assertEqual(result['verdict'],'不合理')
        self.assertEqual(result['findings'][0]['basis'][0],basis)
        self.assertEqual(result['findings'][0]['basis'][1]['row'],2)
        self.assertEqual(result['findings'][0]['floor_verdict'],'已核对依据')
        self.assertEqual(self.floor['findings'][0]['basis'],[basis])

    def test_forged_citation_rejected_by_child_stays_manual_with_record(self):
        rejected=audit_evidence_floor('1. 剂量：不合理。原剂量80mg\n依据原文：不存在的资料 [[source:fake]]',
                                      records=self.obj, sources=[],run_id='child')
        rejected['original_output']=self.floor['original_output']
        self.child['evidence_floor']=rejected
        result=self.extract()
        self.assertEqual(result['verdict'],'需人工')
        self.assertEqual(result['findings'][0]['verdict'],'需人工')
        self.assertIn('citation_rejected',result['findings'][0]['gap_reasons'])
        self.assertEqual(result['findings'][0]['rejected_citations'],rejected['findings'][0]['rejected_citations'])
        self.assertEqual(result['findings'][0]['review_reasons'],rejected['findings'][0]['review_reasons'])

    def test_partial_manual_cannot_contaminate_accepted_sibling_or_summary(self):
        summary=finding('总体结论：不合理',derived_from='item_judgements')
        bad=finding('2. 疗程：不合理')
        bad.update(verdict='需人工',gap_reasons=['source_text_required'],review_reasons=['必须有资料原文'],require='source_text')
        self.floor.update(findings=[summary,finding(),bad],needs_manual=True)
        result=self.extract()
        self.assertEqual(result['verdict'],'不合理')
        self.assertEqual([f['verdict'] for f in result['findings']],['不合理','不合理','需人工'])
        self.assertEqual(result['findings'][2]['require'],'source_text')

    def test_rejected_summary_or_failed_child_forces_manual(self):
        self.floor['findings']=[finding('总体结论：不合理',derived_from='item_judgements')]
        self.floor['findings'][0].update(verdict='需人工',gap_reasons=['summary_unsupported'])
        self.assertEqual(self.extract()['verdict'],'需人工')
        self.child['status']='failed'
        self.assertIn('child_run_failed',self.extract()['findings'][0]['gap_reasons'])

    def test_custom_verdict_words_are_mapped(self):
        self.floor['original_output']='审核结论：违规\n1. 剂量：违规'
        self.floor['findings'][0]=finding('1. 剂量：违规')
        result=table.extract_child_result(self.obj,'',self.child,
            dict(conclusion_label='审核结论',verdict_map={'违规':'不合理','合规':'合理','待复核':'需人工'}))
        self.assertEqual(result['findings'][0]['verdict'],'不合理')

    def test_malformed_present_floor_never_falls_back(self):
        for floor in (None,{},dict(self.floor,schema_version='fake'),dict(self.floor,findings=[])):
            self.child['evidence_floor']=floor
            with self.assertRaisesRegex(ValueError,'child_evidence_floor_invalid'): self.extract()

    def test_capture_checks_parent_skill_and_version_before_consuming_floor(self):
        row=dict(status='success',parent_run_id='parent',skill_id='skill',skill_version_id='version',
                 trace_json=json.dumps({'agent_trace':{'evidence_floor':self.floor},
                                       'warnings':['tool_runtime_kb_citation_unverified']}),output_text='safe output')
        frozen=dict(skill_id='skill',skill_version_id='version')
        ctx=SimpleNamespace(parent_run_id='parent',user_table_child={'run_id':'child'},user_table_calls=[])
        with patch.object(table,'fetch_one',return_value=row),patch(
            'app.services.knowledge_source_projection_service.verify_persisted_source_receipt_seal',side_effect=AssertionError('no receipt revalidation')):
            child=table.capture_child(ctx,None,child_run_id='child',frozen=frozen)
        self.assertEqual(child['evidence_floor'],self.floor)
        self.assertEqual(child['output_text'],'safe output')
        self.assertEqual(child['child_notes'],['tool_runtime_kb_citation_unverified'])
        for key in ('parent_run_id','skill_id','skill_version_id'):
            with patch.object(table,'fetch_one',return_value=dict(row,**{key:'foreign'})):
                with self.assertRaises(table.NodeFailure): table.capture_child(ctx,None,child_run_id='child',frozen=frozen)

    def test_legacy_reference_handle_is_not_a_passage_and_seal_is_not_relaxed(self):
        registry=HostReceiptRegistry(run_id='child',request_id='child')
        handle=registry.mint(document_id='doc',document_name='标准.pdf',usage='citation',runtime_owner='general_prompt',
                             locator_kind='reference_file').to_public()
        row=dict(status='success',parent_run_id='parent',skill_id='skill',skill_version_id='version',output_text='总体结论：不合理',
                 skill_version_snapshot_json='{}',trace_json=json.dumps({'agent_trace':{'knowledge_grounding_audit':{'served_sources':[handle]}}}))
        def capture(source):
            row['trace_json']=json.dumps({'agent_trace':{'knowledge_grounding_audit':{'served_sources':[source]}}})
            ctx=SimpleNamespace(parent_run_id='parent',evidence_version={},user_table_child={'run_id':'child'},user_table_calls=[])
            with patch.object(table,'fetch_one',return_value=row):
                return table.capture_child(ctx,None,child_run_id='child',frozen=dict(skill_id='skill',skill_version_id='version'))
        child=capture(handle)
        self.assertEqual(child['source_refs'],[])
        self.assertEqual(child['rejected_citations'],[])
        self.assertNotIn('evidence_floor',child)
        self.assertEqual(capture(dict(handle,document_name='伪造.pdf'))['rejected_citations'][0]['reason'],'child_receipt_invalid')
        passage=registry.mint(document_id='doc',document_name='标准.pdf',usage='citation',runtime_owner='general_prompt',
                              chunk_id='chunk',page_no=1,parse_run_id='parse',projection_id='projection',excerpt='真实原文',origin_run_id='child').to_public()
        self.assertEqual(len(capture(passage)['source_refs']),1)
        self.assertEqual(capture(dict(passage,excerpt='伪造原文'))['rejected_citations'][0]['reason'],'child_receipt_invalid')

    def test_formal_synthetic_replay_object_four_and_local_rejections(self):
        path=Path(__file__).parents[1]/'support/table_child_floor_replay.json.gz'
        data=json.loads(gzip.decompress(path.read_bytes()))
        with patch.object(table,'_child_basis',side_effect=AssertionError('no second matcher')):
            result=replay(data)
        item4=next(r for r in result['items'] if r['item_index']==3)
        # Source conflict is a business manual verdict, even when every quote
        # is verified. Evidence verification cannot promote it to reasonable.
        self.assertEqual((item4['before'],item4['after']),('需人工','需人工'))
        self.assertTrue(all(r['authority']=='child_evidence_floor' for r in result['items']))
        rejected_count=0
        for row,out in zip(data['items'],result['items']):
            floor=row['child']['trace_json']['agent_trace']['evidence_floor']
            self.assertEqual(len(out['findings']),len(floor['findings']))
            for old,new in zip(floor['findings'],out['findings']):
                self.assertEqual(new['review_reasons'],old['review_reasons'])
                self.assertEqual(new['rejected_citations'],old['rejected_citations'])
                if old['verdict']=='需人工':
                    rejected_count+=1
                    self.assertEqual(new['verdict'],'需人工')
        self.assertGreater(rejected_count,0)
        broken=deepcopy(data); broken['items'][0]['child']['parent_run_id']='foreign'
        with self.assertRaisesRegex(ValueError,'identity/version'): replay(broken)
