import copy,json,unittest
from types import SimpleNamespace
from app.services import agent_composable_delivery_service as delivery
from app.services import document_source_limited_explanation_service as review
from app.services import document_source_json_review_service as wire
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_composable_delivery_boundary as boundary_fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch

class OutputOperationTests(unittest.TestCase):
 def test_operations_and_negation(self):
  for q in ['只概括原文','只归纳原文','不要摘录，只概括原文','先引用再概括','只依据原文，解释条件','这份资料还说哪些患者需要长期维持治疗？只概括原文条件。']:
   with self.subTest(q=q):self.assertEqual('explanation',delivery.freeze_delivery_requirement(q,[])['mode'])
  for q in ['只展示原文，不要解释','请逐字引用原文','请仅摘录相关原文，不要解释','依据《概括原文操作指南》只展示原文','Only quote the source text, no explanation']:
   with self.subTest(q=q):self.assertEqual('excerpt',delivery.freeze_delivery_requirement(q,[])['mode'])
 def test_prior_mode_not_inherited(self):
  self.assertEqual('explanation',delivery.freeze_delivery_requirement('只概括原文',[],[{'role':'user','content':'只展示原文'}])['mode'])

class HostStatusTests(unittest.TestCase):
 def fixture(self,pure=False):
  f=boundary_fixtures.DeliveryStateTransitions().fixture()
  req=f.contract['document_context']['delivery_requirement'];req['bounded_status_policy']='host-bounded-status/v1'
  f.invocation['frozen_target_json']['composable_qfo_contract_hash']=canonical_sha256(f.contract)
  coverage=delivery.source_coverage(f.prior[0]['_host_state'],delivery_requirement=req)
  segments=[] if pure else [{'text':'资料中的完整事实。','evidence_refs':['unit:first']}]
  segments.append({'text':coverage['bounded_read_result_text'],'evidence_refs':[]})
  c=f.step({'action':'explain','explanation_segments':segments},extra_patches={'get_settings':SimpleNamespace(document_source_quote_experiment_enabled=True,default_agent_json_review_enabled=True)})
  self.assertIn('reviewer_context',c,c)
  bind_dispatch(f,c['reviewer_context'])
  return f,c
 def response(self,pure=False):
  checks=[] if pure else [{'verdict':'supported','source_span_ids':['u1s1'],'support_basis':'source_text'}]
  checks.append({'verdict':'supported','source_span_ids':[],'support_basis':'bounded_read_result'})
  return {'action':'review','answer_support':'none' if pure else 'partial','applicability_boundary':'within_source_scope','segment_checks':checks}
 def test_mixed_actual_tool_review_publication(self):
  f,c=self.fixture();before=copy.deepcopy(c)
  out=f.step({'action':'review','review_json':json.dumps(self.response())})
  p=out['publication_result']['publication'];self.assertEqual('published',p['status'],out)
  self.assertEqual('partial',delivery.publication_outcome(p));self.assertEqual([],p['segments'][-1]['evidence_source_refs'])
  self.assertEqual(before,c)
  old_context=copy.deepcopy(f.contract['document_context']);old_context['delivery_requirement'].pop('bounded_status_policy')
  with self.assertRaises(ValueError):review.validate_limited_explanation_publication(p,context=old_context)
  review.validate_limited_explanation_publication(p,context=f.contract['document_context'])
 def test_pure_status_not_complete_answer(self):
  f,c=self.fixture(True);out=f.step({'action':'review','review_json':json.dumps(self.response(True))})
  p=out['publication_result']['publication'];self.assertEqual('published',p['status'],out)
  self.assertEqual('insufficient_evidence',delivery.publication_outcome(p))
  review.validate_limited_explanation_publication(p,context=f.contract['document_context'])
 def test_source_empty_still_rejected(self):
  f,c=self.fixture();a=self.response();a['segment_checks'][0]['source_span_ids']=[]
  with self.assertRaises(ValueError):wire.bind_json_review(c['reviewer_context'],{'action':'review','review_json':json.dumps(a)},dispatched_review_context_hash=c['reviewer_context']['review_context_hash'])
 def test_no_free_prose_or_mixed_claims(self):
  coverage=delivery.source_coverage({},delivery_requirement={'bounded_status_policy':'host-bounded-status/v1'})
  for text in ['需做专业检查清单','整份指南没有该药信息',coverage['bounded_read_result_text']+'因此需检查肾功能。']:
   with self.subTest(text=text),self.assertRaises(ValueError):review.build_explanation_candidate(question='q',segments=[{'text':text,'evidence_refs':[]}],read_units=[],source_coverage=coverage)
 def test_old_frozen_no_empty_refs(self):
  coverage=delivery.source_coverage({})
  with self.assertRaises(ValueError):review.build_explanation_candidate(question='q',segments=[{'text':coverage['bounded_read_result_text'],'evidence_refs':[]}],read_units=[],source_coverage=coverage)
 def test_source_binding_changes_invalidate_receipt(self):
  f,c=self.fixture();ctx=copy.deepcopy(c['reviewer_context']);ctx['candidate']['segments'][-1]['text']+='附加事实'
  with self.assertRaises(ValueError):wire.bind_json_review(ctx,{'action':'review','review_json':json.dumps(self.response())},dispatched_review_context_hash=ctx['review_context_hash'])
