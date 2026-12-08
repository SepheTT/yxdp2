"""V1 source checks: synthetic delivery, no semantic model or database."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
from app.services.material_blocks import record_writing as writing, full_read
from app.services import author_result_service as author, general_task_service as tasks
from app.services.check_result_completion import derive, record_writing_parts, for_saved_run
from app.services.skill_result_view_service import author_view, completion_view
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit.test_record_writing import add_table_gap, engine, original, prose, record_resolver, version

OPTION = 'record_writing_semantic_review'


def host(text='甲项已执行。'):
    e = engine([original(text)])
    e.semantic_review = False
    e.source_audit_receipts = {}
    e.review = dict(status='not_requested', batches=[])
    return e


def result(e):
    with patch('app.services.material_blocks.transaction.validate_report', side_effect=lambda *args, **kwargs: dict(
            output_object=deepcopy(args[2]), output='', audit=dict(rejections=[]), warnings=[])):
        return e.validate()


def body(e, text=None):
    return '\n'.join('## '+s.title+'\n'+(text or e.originals[0]['text']+'[S1]') for s in e.shape.sections)


def generated(e, text):
    prose(e, text)
    # Synthetic successful extraction, the same coverage transition as generate.
    e.coverage.observe(e.originals, stage='processed')


def audited(text='甲项已执行。', candidate=None):
    e = host(text)
    generated(e, body(e, candidate))
    with record_resolver(e):
        e.audit_prose()
    return e, result(e)


class WritingDeterministicTests(unittest.TestCase):
    def test_located_table_gap_preserves_audited_direct_body_and_disables_full_source_proof(self):
        for candidate, visible, status in (('原文明确未执行。[S1]', True, 'success'),
                ('甲项不执行。[S9]', False, 'failed'), ('甲项未记录。', False, 'failed')):
            with self.subTest(candidate=candidate):
                e = host('原文明确未执行。甲项已执行。')
                add_table_gap(e)
                message = e.generation_messages()
                self.assertIn('尚未核实', message[0]['content'])
                self.assertEqual(e.batches[0]['body']['source_table_gaps'],
                    [dict(code='table_original_unavailable', page_no=89, unit_id='table')])
                self.assertNotIn(writing.MISSING_TOOL, str(e.generation_tools()))
                generated(e, body(e, candidate))
                with record_resolver(e):
                    e.audit_prose()
                data = result(e)
                report = data['output_object']
                self.assertEqual(data['status'], status)
                completion = derive(report, version=e.version, status=data['status'])
                self.assertEqual(completion['state'], 'incomplete')
                self.assertEqual(bool(completion['record_writing'].get('partial_delivery')), visible)
                view = author.project_record_writing(e.version, report)
                self.assertTrue(writing.render_author(view).startswith(
                    '本次根据可读取的病历内容整理。第 89 页有一张表未能读取，请核对原页，或重新上传清晰版本。'))
                self.assertEqual(bool(view['refs']), visible)
                self.assertEqual(any(candidate.split('。')[0] in text for text in view['sections'].values()), visible)
                self.assertEqual(e.coverage.summary()['delivered_chars'], e.manifest['total_chars'])
                self.assertFalse(e.coverage.summary()['source_read_complete'])
                request = dict(target='核对', search_terms=['缺项'])
                with self.assertRaisesRegex(ValueError, 'writing_missing_unchecked'):
                    e.targeted_check(request)
                gap = e.manifest['gaps'].pop()
                proof_body = e.targeted_check(request)
                alias = proof_body['check_id']
                e.sent_checks.add(alias)
                e.checks[alias]['sent_hash'] = hashlib.sha256(writing.encoded(proof_body).encode()).hexdigest()
                self.assertIsInstance(e.proof(alias), dict)
                e.manifest['gaps'].append(gap)
                with self.assertRaisesRegex(ValueError, 'writing_missing_unchecked'):
                    e.proof(alias)

    def test_new_launch_default_version_fallback_explicit_and_strict_bool(self):
        for cfg, incoming, expected in (({}, {}, False), ({OPTION:True}, {}, True),
                ({OPTION:True}, {OPTION:False}, False), ({OPTION:False}, {OPTION:True}, True)):
            v = version(); v['skill_config'].update(cfg)
            writing.freeze_run_options(v, incoming)
            self.assertIs(incoming[OPTION], expected)
        for value in (None, 0, 1, 'false', [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'semantic_review_invalid'):
                writing.freeze_run_options(version(), {OPTION:value})

    def test_restore_saved_absent_true_false_cannot_be_overridden_by_transient(self):
        for saved, transient, expected in (({}, False, True), ({OPTION:True}, False, True),
                ({OPTION:False}, True, False)):
            restored = tasks._load_saved_run_options(dict(options_json=writing.encoded(saved)),
                run_id='run', version_id='v', runtime_options={OPTION:transient})
            writing.freeze_run_options(version(), restored, saved_options=saved)
            self.assertIs(restored.get(OPTION, True), expected)
            self.assertEqual(OPTION in restored, OPTION in saved)

    def test_runtime_reads_one_frozen_choice_legacy_absent_remains_true(self):
        seed = host()
        for saved, expected in (({}, True), ({OPTION:True}, True), ({OPTION:False}, False)):
            with patch.object(writing, 'fetch_one', return_value=dict(options_json=writing.encoded(saved))) as read, \
                    patch('app.services.material_blocks.full_read.build_manifest', return_value=seed.manifest), \
                    patch('app.services.tool_runtime.bound_record_reader.BoundRecordReader', return_value=seed.reader):
                ctx = SimpleNamespace(run_id='run', encounter_context=seed.context, runtime_options={OPTION:not expected})
                e = writing.RecordWriting(conn=Mock(), run_ctx=ctx, version=version(), tool_set=seed.tools,
                    registry=seed.registry, budget=ToolLoopBudget(SimpleNamespace()), prompt=seed.prompt,
                    user_input=seed.user_input, call_model=Mock(), kwargs=seed.kwargs, cancelled=lambda:False, max_steps=30)
            self.assertIs(e.semantic_review, expected)
            self.assertEqual(read.call_count, 1)
            self.assertEqual(e.review['status'], 'pending' if expected else 'not_requested')

    def test_three_objects_source_checked_is_not_semantic_verified(self):
        for text in ('甲药已执行。', '甲项已收费。', '甲项已送检。'):
            with self.subTest(text=text):
                e, r = audited(text)
                w = r['output_object']['record_writing']
                self.assertIs(w['semantic_review'], False)
                self.assertEqual(w['deterministic_audit_version'], 'writing-source-audit/v1')
                self.assertEqual(w['review'], dict(status='not_requested', batches=[]))
                self.assertTrue(all(s['status']=='source_checked' for s in e.segments if s['kind']=='claim'))
                self.assertEqual(r['status'], 'success')
                self.assertEqual(derive(r['output_object'], version=e.version)['state'], 'complete')
                self.assertTrue(all(s['audit_completed'] and not s['review_completed'] for s in w['sections']))
                output = author.project_record_writing(e.version, r['output_object'])
                # The deterministic audit's own notice is technical detail, never reader body.
                self.assertNotIn('本次未做语义复核', writing.render_author(output))
                self.assertTrue(output['sources']['context'])
                self.assertNotIn('已核实', writing.render_author(output))
                self.assertNotIn('正确', writing.render_author(output))
                saved = dict(status='success', output_object_json=writing.encoded(r['output_object']),
                    skill_version_snapshot_json=writing.encoded(tasks.build_skill_version_snapshot(e.version)))
                self.assertEqual(for_saved_run(saved), output['result_completion'])
                view = completion_view(author_view(output), r['output_object'], completion=for_saved_run(saved))
                self.assertFalse(any('本次未做语义复核' in item['text'] for item in view['attention']))
                # Through the real author_view -> completion_view chain, admins still see it as technical detail.
                from app.services.skill_result_view_service import with_run_warnings
                self.assertIn(writing.SEMANTIC_REVIEW_NOTICE, with_run_warnings(view, [], admin=True)['attention_technical'])
                self.assertNotIn('attention_technical', with_run_warnings(view, []))
                self.assertEqual(e.logical_calls, 0)
                self.assertEqual(e.budget.attempts, 0)

    def test_literal_miss_and_no_ref_are_completed_with_specific_reason_and_original(self):
        cases = [(label+'日期2026-11-17。', label+'日期2026-11-18。[S1]', '2026-11-18')
            for label in ('用药', '收费', '检验')]
        cases += [(label+'已执行。', label+'已执行。', '这句没有标出处') for label in ('用药', '收费', '检验')]
        for source, candidate, reason in cases:
            e, r = audited(source, candidate)
            self.assertEqual(r['status'], 'success')
            completion = derive(r['output_object'], version=e.version)
            self.assertEqual(completion['state'], 'complete')
            self.assertEqual(completion['manual_count'], 3)
            self.assertFalse(completion['can_claim_clear'])
            output = author.project_record_writing(e.version, r['output_object'])
            self.assertIn(candidate.split('[S1]')[0], output['sections']['context'])
            self.assertIn(reason, output['sections']['context'])
            self.assertIn(reason, writing.render_author(output))
            self.assertEqual(bool(output['sources']['context']), '[S1]' in candidate)

    def test_missing_check_cannot_upgrade_absence_without_semantic_review(self):
        e=host(); generated(e,body(e))
        check=e.targeted_check(dict(target='执行日期',search_terms=['执行日期']))
        check_id=check['check_id']
        e.budget.input_sent([dict(role='tool',content=writing.encoded(check))])
        generated(e,body(e,'本次范围未见执行日期。['+check_id+']'))
        with record_resolver(e):e.audit_prose()
        r=result(e); self.assertEqual(r['status'],'success')
        w=r['output_object']['record_writing']
        self.assertFalse(w['missing_checks'][check_id]['checked'])
        self.assertTrue(all(s['status']=='unreviewed' for s in e.segments if s['kind']=='claim'))
        output=author.project_record_writing(e.version,r['output_object'])
        self.assertIn('尚未核实该项',output['sections']['context'])
        self.assertEqual(output['sources']['context'],[])
        bad=deepcopy(r['output_object']); bad['record_writing']['missing_checks'][check_id]['sent']=False
        self.assertEqual(derive(bad,version=e.version)['state'],'incomplete')

    def test_true_fault_interrupt_and_unread_material_stay_incomplete(self):
        e,r=audited()
        e.stop_reason='cancelled'
        self.assertEqual(result(e)['status'],'cancelled')
        e.stop_reason=None; e.coverage.processed={}
        self.assertEqual(result(e)['status'],'failed')
        e=host(); generated(e,body(e))
        with patch('app.services.patient_record_result_contract._record_ref',return_value=(None,'locator_or_quality_missing')):
            with self.assertRaisesRegex(ValueError,'locator_or_quality_missing'):e.audit_prose()
        self.assertEqual(result(e)['status'],'failed')

    def test_generated_run_uses_only_g_and_admits_no_extra_v_slot(self):
        e=host(); materials=deepcopy(e.originals)
        e.originals=[]; e.batches=[]
        e.coverage=full_read.Coverage(e.manifest)
        e.reader.read.return_value=dict(items=materials,complete=True)
        e.budget.max_attempts=1
        e.prepare()
        self.assertEqual(e.steps[-1]['minimum_calls'],1)
        def model(messages,tools,**kwargs):
            e.budget.reserve_attempt(e.budget.payload(messages,tools,kwargs))
            e.budget.input_sent(messages)
            return dict(content=body(e),finish_reason='stop')
        e.call_model=Mock(side_effect=model)
        # Keep the shared budget's generic closing reserve; this is not a V allowance.
        e.budget.max_attempts=2
        e.generate()
        with record_resolver(e):e.audit_prose()
        self.assertEqual(result(e)['status'],'success')
        self.assertEqual(e.logical_calls,1)
        self.assertEqual(e.budget.attempts,1)
        self.assertEqual(e.call_model.call_count,1)
        self.assertEqual(e.review,dict(status='not_requested',batches=[]))

    def test_unknown_undelivered_cross_record_are_hard_blocks_but_audit_executed(self):
        for error, reason in ((None, '标注的出处在本病历中不存在'), ('record_not_actually_sent', '标注的出处不在本次读取的病历内容里'),
                ('frozen_identity_mismatch', '标注的出处不属于本份病历')):
            e=host(); generated(e, body(e, '这句不能成为有效正文。[S999]' if error is None else '这句不能成为有效正文。[S1]'))
            context = patch('app.services.patient_record_result_contract._record_ref', return_value=(None,error))
            with context:
                e.audit_prose()
            r=result(e); self.assertEqual(r['status'], 'success')
            output=author.project_record_writing(e.version,r['output_object'])
            self.assertIn(reason, output['sections']['context'])
            self.assertNotIn('这句不能成为有效正文', output['sections']['context'])
            self.assertEqual(output['sources']['context'], [])
            self.assertEqual(output['result_completion']['record_writing']['segments']['blocked'], 3)

    def test_unexecuted_partial_markers_and_tamper_never_get_source_credit_or_complete(self):
        e=host(); prose(e,body(e))
        self.assertEqual(result(e)['status'],'failed')
        e,r=audited(); report=r['output_object']
        for fault in ('mode','version','audit','text','source','source_hash','refs','literal','sent','manifest'):
            bad=deepcopy(report); w=bad['record_writing']; s=next(s for s in w['segments'] if s['kind']=='claim')
            if fault=='mode':w.pop('semantic_review')
            elif fault=='version':w['deterministic_audit_version']='unknown'
            elif fault=='audit':s.pop('deterministic_audit')
            elif fault=='text':s['text']='别的句子。'
            elif fault=='source':w['sources']['S1']['source']['excerpt']='别的原文'
            elif fault=='source_hash':w['source_audit_receipts']['S1']['canonical_hash']='different'
            elif fault=='refs':s['evidence_refs']=[]
            elif fault=='literal':s['deterministic_audit']['literal_audit']['status']='different'
            elif fault=='sent':w['source_audit_receipts']['S1']['delivery']['sent']=False
            else:w['audit_manifest']['manifest_id']='different'
            with self.subTest(fault=fault):
                self.assertEqual(derive(bad,version=e.version)['state'],'incomplete')
                c=record_writing_parts(bad,e.version)[2][0]['claims'][0]
                self.assertFalse(c['audit_completed'])
                self.assertNotEqual(c['projection_status'],'source_checked')

    def test_missing_claim_audit_keeps_recomputed_source_hard_block_hidden_but_incomplete(self):
        for error, reason in (('record_not_actually_sent', '标注的出处不在本次读取的病历内容里'),
                ('frozen_identity_mismatch', '标注的出处不属于本份病历')):
            e=host(); generated(e,body(e,'这句未经允许不能展示。[S1]'))
            with patch('app.services.patient_record_result_contract._record_ref',return_value=(None,error)):
                e.audit_prose()
            report=result(e)['output_object']
            for missing in ('deterministic_audit','literal_audit','diagnostics','status'):
                with self.subTest(error=error,missing=missing):
                    bad=deepcopy(report)
                    s=next(s for s in bad['record_writing']['segments'] if s['kind']=='claim')
                    s.pop(missing)
                    c=record_writing_parts(bad,e.version)[2][0]['claims'][0]
                    self.assertFalse(c['audit_completed'])
                    self.assertEqual(c['projection_status'],'blocked')
                    output=author.project_record_writing(e.version,bad)
                    self.assertEqual(output['result_completion']['state'],'incomplete')
                    self.assertIn(reason,output['sections']['context'])
                    self.assertNotIn('这句未经允许不能展示',writing.render_author(output))
                    self.assertEqual(output['sources']['context'],[])
                    self.assertIn('这句未经允许不能展示',output['record_writing']['prose'])

    def test_missing_ordinary_claim_audit_does_not_infer_a_source_hard_block(self):
        for source,candidate in (('甲项已执行。','甲项已执行。[S1]'),
                ('执行日期2026-11-17。','执行日期2026-11-18。[S1]')):
            e,r=audited(source,candidate)
            bad=deepcopy(r['output_object'])
            s=next(s for s in bad['record_writing']['segments'] if s['kind']=='claim')
            s.pop('deterministic_audit')
            # A saved status alone is not a source-owner rejection.
            s['status']='blocked'
            c=record_writing_parts(bad,e.version)[2][0]['claims'][0]
            self.assertFalse(c['audit_completed'])
            self.assertEqual(c['projection_status'],'unreviewed')
            output=author.project_record_writing(e.version,bad)
            self.assertEqual(output['result_completion']['state'],'incomplete')
            self.assertIn(candidate.split('[S1]')[0],output['sections']['context'])
            self.assertNotIn('未作为有效正文展示',output['sections']['context'])

    def test_disabled_run_never_enters_review_or_review_capacity_and_spends_no_v(self):
        e=host(); e.prepare=Mock(); e.generate=Mock(side_effect=lambda:generated(e,body(e)))
        e.save=Mock(side_effect=lambda:result(e))
        for name in ('review_prose','review_request','_review_fits','review_batch'):
            setattr(e,name,Mock(side_effect=AssertionError('semantic review called')))
        with record_resolver(e),patch('app.services.material_blocks.transaction.material_connection_scope'):
            r=e.run()
        self.assertEqual(r['status'],'success')
        self.assertEqual(e.review,dict(status='not_requested',batches=[]))
        self.assertEqual(e.logical_calls,0); self.assertEqual(e.budget.attempts,0)
        for name in ('review_prose','review_request','_review_fits','review_batch'):
            getattr(e,name).assert_not_called()


if __name__ == '__main__':
    unittest.main()
