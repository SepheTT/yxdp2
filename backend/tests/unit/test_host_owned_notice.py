import copy,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
from app.services import agent_composable_delivery_service as delivery
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_limited_explanation_service as review
from app.services import document_source_json_review_service as wire
from app.services.agent_runtime_contracts import canonical_sha256
from backend.tests.unit import test_composable_delivery_boundary as fixtures
from backend.tests.unit.test_chat_review_recovery import bind_dispatch

class NativeHostNoticeTests(unittest.TestCase):
    def fixture(self):
        fixture = fixtures.DeliveryStateTransitions().fixture()
        fixture.contract["document_context"]["delivery_requirement"]["bounded_status_policy"] = "host-owned-notice/v2"
        fixture.invocation["frozen_target_json"]["composable_qfo_contract_hash"] = canonical_sha256(fixture.contract)
        settings = SimpleNamespace(
            document_source_quote_experiment_enabled=True,
            default_agent_json_review_enabled=False,
        )
        return fixture, {"get_settings": settings}

    @staticmethod
    def decisions(segment_count, *, answer_support="partial", verdict="supported"):
        return {
            "action": "review",
            "answer_support": answer_support,
            "applicability_boundary": "within_source_scope",
            "segment_verdicts": [verdict] * segment_count,
            "segment_support_bases": ["source_text"] * segment_count,
        }

    def test_native_notice_counts_only_frozen_segments(self):
        cases = [
            [], ["用药资料的完整事实。"], ["医保收费条款。"], ["检验标本要求。"],
            ["医保收费条款。", "检验标本要求。"],
        ]
        for texts in cases:
            with self.subTest(texts=texts):
                fixture, settings = self.fixture()
                segments = [
                    {"text": text, "evidence_refs": ["unit:first"]} for text in texts
                ] or [{"text": "待核对范围。", "evidence_refs": []}]
                issued = fixture.step({"action": "explain", "explanation_segments": segments},
                                      extra_patches=settings)
                context = issued["reviewer_context"]
                self.assertIn(f"Exactly {len(texts)} items in each array", context["system_prompt"])
                self.assertIn("host_notice is not a segment", context["system_prompt"])
                self.assertNotIn("Keep it in a separate segment", context["system_prompt"])
                self.assertEqual(1, context["review_execution"]["max_attempts"])
                bind_dispatch(fixture, context)
                result = fixture.step(self.decisions(len(texts), answer_support="partial" if texts else "none"))
                self.assertEqual("published", result["publication_result"]["publication"]["status"])

    def test_native_notice_rebuild_retains_frozen_prompt_through_revision(self):
        for legacy in (False, True):
            with self.subTest(legacy=legacy):
                fixture, settings = self.fixture()
                first_args = {"action": "explain", "explanation_segments": [
                    {"text": "待复核的事实。", "evidence_refs": ["unit:first"]},
                ]}
                if legacy:
                    with patch.object(tool, "with_native_notice_review_prompt", side_effect=lambda context: context):
                        first = fixture.step(first_args, extra_patches=settings)
                else:
                    first = fixture.step(first_args, extra_patches=settings)
                frozen = copy.deepcopy(first["reviewer_context"])
                self.assertEqual(not legacy, review.uses_native_notice_review_prompt(frozen))
                bind_dispatch(fixture, frozen)
                rejected = fixture.step(self.decisions(1, verdict="unsupported"), extra_patches=settings)
                self.assertEqual("candidate_rejected_revision_available", rejected["status"])
                self.assertEqual(frozen, rejected["_host_state"]["rejected_review_context"])
                revised = fixture.step({
                    "action": "revise",
                    "base_candidate_hash": first["candidate"]["candidate_hash"],
                    "explanation_segments": [{"text": "已补全限定条件的事实。", "evidence_refs": ["unit:first"]}],
                }, extra_patches=settings)
                context = revised["reviewer_context"]
                self.assertEqual(not legacy, review.uses_native_notice_review_prompt(context))
                self.assertNotEqual(frozen["review_context_hash"], context["review_context_hash"])
                self.assertEqual(1, context["review_execution"]["max_attempts"])
                bind_dispatch(fixture, context)
                accepted = fixture.step(self.decisions(1), extra_patches=settings)
                publication = accepted["publication_result"]["publication"]
                self.assertEqual("published", publication["status"])
                self.assertEqual(context["candidate_hash"], publication["review"]["candidate_hash"])

    def test_native_notice_keeps_evidence_and_dispatch_bindings_strict(self):
        for text in ("用药依据。", "医保收费条款。", "检验标本要求。"):
            with self.subTest(text=text):
                fixture, settings = self.fixture()
                rejected = fixture.step({
                    "action": "explain",
                    "explanation_segments": [{"text": text, "evidence_refs": ["unissued"]}],
                }, extra_patches=settings)
                self.assertNotIn("reviewer_context", rejected)
                self.assertNotEqual("published", rejected.get("publication_result", {}).get("publication", {}).get("status"))
                issued = fixture.step({
                    "action": "explain",
                    "explanation_segments": [{"text": text, "evidence_refs": ["unit:first"]}],
                }, extra_patches=settings)
                context = issued["reviewer_context"]
                decisions = self.decisions(1)
                wire_decisions = {key: value for key, value in decisions.items() if key != "action"}
                with self.assertRaisesRegex(ValueError, "limited_explanation_review_dispatch_mismatch"):
                    review.bind_review_decisions(context, wire_decisions, dispatched_review_context_hash="stale")
                with self.assertRaisesRegex(ValueError, "limited_explanation_review_decisions_invalid"):
                    review.bind_review_decisions(context, dict(wire_decisions, segment_verdicts=[]),
                                                 dispatched_review_context_hash=context["review_context_hash"])
                bind_dispatch(fixture, context)
                stopped = fixture.step(self.decisions(1, answer_support="none", verdict="unsupported"),
                                       extra_patches=settings)
                self.assertNotEqual("published", stopped.get("publication_result", {}).get("publication", {}).get("status"))


class HostNoticeTests(unittest.TestCase):
 def fixture(self,remarks=None,pure=False):
  f=fixtures.DeliveryStateTransitions().fixture()
  f.contract['document_context']['delivery_requirement']['bounded_status_policy']='host-owned-notice/v2'
  f.invocation['frozen_target_json']['composable_qfo_contract_hash']=canonical_sha256(f.contract)
  raw=[] if pure else [{'text':'资料中的完整事实。','evidence_refs':['unit:first']}]
  for text in remarks or []:raw.append({'text':text,'evidence_refs':[]})
  out=f.step({'action':'explain','explanation_segments':raw},extra_patches={'get_settings':SimpleNamespace(document_source_quote_experiment_enabled=True,default_agent_json_review_enabled=True)})
  self.assertIn('reviewer_context',out,out);bind_dispatch(f,out['reviewer_context']);return f,out,raw
 def response(self,pure=False,verdict='supported',support='partial'):
  return {'action':'review','answer_support':'none' if pure else support,'applicability_boundary':'within_source_scope','segment_checks':[] if pure else [{'verdict':verdict,'support_basis':'source_text','source_span_ids':['u1s1']}]}
 def test_without_notice_copy_and_real_tool_publication(self):
  f,out,raw=self.fixture();c=out['reviewer_context']['candidate'];self.assertIn('host_notice',c);self.assertEqual(raw,c['original_draft'])
  res=f.step({'action':'review','review_json':json.dumps(self.response())});p=res['publication_result']['publication']
  self.assertEqual('published',p['status']);self.assertEqual('partial',delivery.publication_outcome(p));self.assertIn('原问题尚未全部',p['body_markdown']);review.validate_limited_explanation_publication(p,context=f.contract['document_context'])
 def test_uncited_prose_is_visible_to_review_but_never_published(self):
  f,out,raw=self.fixture(['患者人数为99，必须加做专业检查。']);c=out['reviewer_context']['candidate'];self.assertEqual(len(c['segments']),1);self.assertEqual(c['original_draft'],raw);self.assertIn('99',c['untrusted_draft_remarks'][0]['text']);self.assertNotIn('99',c['host_notice']['text'])
  res=f.step({'action':'review','review_json':json.dumps(self.response())});self.assertNotIn('99',res['publication_result']['publication']['body_markdown'])
 def test_no_facts_requires_none_not_partial(self):
  f,out,raw=self.fixture(['尚不能回答'],True)
  res=f.step({'action':'review','review_json':json.dumps(self.response(True))});self.assertIn('publication_result',res,res);p=res['publication_result']['publication'];self.assertEqual('insufficient_evidence',delivery.publication_outcome(p));self.assertFalse(p['segments']);self.assertIn('没有可发布的实质答案',p['body_markdown']);review.validate_limited_explanation_publication(p,context=f.contract['document_context'])
 def test_false_condition_is_not_cut_and_review_can_reject(self):
  f,out,raw=self.fixture(['上述条件可能错误']);self.assertEqual('资料中的完整事实。',out['reviewer_context']['candidate']['segments'][0]['text'])
  res=f.step({'action':'review','review_json':json.dumps(self.response(verdict='unsupported',support='none'))});self.assertNotEqual('published',res.get('publication_result',{}).get('publication',{}).get('status'))
 def test_notice_never_inferrs_no_data_from_no_attachment(self):
  req=delivery.freeze_delivery_requirement('我院本周3人完成；请解释',[],[{'role':'user','content':'此前记录2人'}]);cov=delivery.source_coverage({},delivery_requirement=req)
  c=review.build_explanation_candidate(question='我院本周3人完成',segments=[{'text':'未提供数据','evidence_refs':[]}],read_units=[],source_coverage=cov)
  self.assertNotIn('未提供',c['host_notice']['text']);self.assertNotIn('0人',c['host_notice']['text'])
 def test_binding_change_rejected(self):
  f,out,_=self.fixture(['备注']);ctx=out['reviewer_context']
  for path in ['text','notice','remarks','question']:
   bad=copy.deepcopy(ctx)
   if path=='text':bad['candidate']['segments'][0]['text']+='改变'
   if path=='notice':bad['candidate']['host_notice']['coverage']['request_scope']['notice_request_binding']={'chat_session_id':'other'}
   if path=='remarks':bad['candidate']['untrusted_draft_remarks'][0]['text']='隐藏矛盾'
   if path=='question':bad['question']='other'
   with self.subTest(path=path),self.assertRaises(ValueError):wire.bind_json_review(bad,{'action':'review','review_json':json.dumps(self.response())},dispatched_review_context_hash=ctx['review_context_hash'])
