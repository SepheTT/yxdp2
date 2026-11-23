"""Result display/export projections. No model calls or business database writes."""
import io
import json
import unittest
from unittest.mock import patch
from openpyxl import load_workbook
from app.services import skill_result_view_service as views
from app.services import skill_run_router_service as router
from app.services import user_table_review as table


class AttentionProjectionTests(unittest.TestCase):
    def test_question_scope_is_a_declaration_and_model_suffix_is_only_hidden_in_view(self):
        original = dict(state='done', notes=['缺少记载（模型说明，不可引用）'], reasons=[],
            result_completion=dict(state='complete', label='已按问题完成',
                scope_note='此技能无逐项清单，覆盖范围由技能自述'))
        self.assertEqual([m['text'] for m in views.attention_messages(original)], ['缺少记载'])
        self.assertIn('不可引用', original['notes'][0])
        self.assertIn('无逐项清单', original['result_completion']['scope_note'])

    def test_unknown_warning_and_equivalent_reasons_share_one_message_and_keep_details(self):
        projected = views.with_run_warnings(dict(state='manual_required', notes=['缺少原文。'],
            reasons=['缺少原文', '缺少原文（模型说明，不可引用）']), ['unknown_warning', 'another_warning'], admin=True)
        self.assertEqual([m['text'] for m in projected['attention']], ['缺少原文。', '本次有一条提醒未能说明具体原因，请联系管理员查看详情；使用结果前请核对原文。'])
        self.assertEqual(projected['attention_technical'], ['unknown_warning', 'another_warning'])
        self.assertEqual(projected['attention'][1]['originals'], ['unknown_warning', 'another_warning'])

    def view(self):
        return dict(state='manual_required', notes=['缺少出院小结', '第 4 条请人工确认'],
            reasons=['缺少出院小结', '作者选了待人工判断'], fields=[], sections=[],
            result_completion=dict(state='incomplete', label='未完成检查', scope_note='缺少出院小结',
                stop_reasons=['时间已到'], pending=[dict(label='疗程', reason='缺医嘱', next_step='补材料')],
                manual=[dict(label='第 4 条', reason='没对上原文', next_step='人工核对')]))

    def test_exact_dedup_preserves_all_categories_and_per_problem_list(self):
        v = self.view()
        messages = views.attention_messages(v)
        self.assertEqual(next(m['sources'] for m in messages if m['text'] == '缺少出院小结'), ['coverage', 'notes', 'reasons'])
        self.assertEqual(len(messages), 6)
        self.assertIn('未完成检查', messages[0]['originals'])
        for text in ['第 4 条请人工确认', '作者选了待人工判断', '停止原因：时间已到', '第 4 条：没对上原文']:
            self.assertIn(text, [m['text'] for m in messages])
        self.assertEqual(v, self.view(), 'projection never mutates saved reasons or coverage')

    def test_completion_and_export_use_same_projection_and_keep_notes_and_reasons(self):
        v = self.view()
        c = v['result_completion']
        v.update(fields=[dict(key='f1', label='存在问题', value='第 4 条问题', sources=[], unverified=True)],
                 conclusion=dict(display='待人工判断', value=None), refs={}, sections=[])
        projected = views.completion_view(v, {}, completion=c)
        self.assertEqual(projected['attention'], views.attention_messages(v))
        shape = dict(kind='row', conclusion=dict(label='判断结论', options=['合理','不合理']),
                     fields=[dict(key='f1',label='存在问题',type='text')], sections=[])
        book = load_workbook(io.BytesIO(views.author_rows_xlsx(shape, [dict(label='合成病历',display='待人工判断',view=projected)])))
        rows=list(book.active.values)
        note=rows[1][rows[0].index('说明')]
        coverage=rows[1][rows[0].index('检查完成情况')]
        for message in projected['attention']:
            cell = coverage if message['group']=='coverage' else note
            self.assertIn(message['text'], cell)
        self.assertEqual((note+coverage).count('缺少出院小结'),1)
        self.assertEqual(coverage,'未完成检查；缺少出院小结；停止原因：时间已到；疗程：缺医嘱；下一步：补材料')
        self.assertNotIn('下一步：人工核对',coverage)
        self.assertTrue(projected['fields'][0]['unverified'])

    def test_human_conclusion_does_not_erase_coverage(self):
        v=self.view();v['conclusion']=dict(display='合理',value='合理',edit=dict(user_id='u'))
        got=views.completion_view(v,{},completion=v['result_completion'])
        self.assertEqual(got['conclusion']['display'],'未完成检查')
        self.assertEqual(got['conclusion']['value'],'合理')
        self.assertEqual(got['attention'],views.attention_messages(got))


class DetailDisplayTests(unittest.TestCase):
    def test_frozen_child_number_and_batch_size_do_not_use_wrapper_or_latest(self):
        row=dict(skill_id='wrapper',skill_version_id='wv',user_id='u',skill_name='隐藏壳',version_label='technical',
            compiled_dsl_json=json.dumps({'frozen_dependencies':{'skills':{'check_record':{'skill_id':'single','skill_version_id':'sv'}}}}))
        child=dict(skill_id='single',skill_version_id='sv',skill_name='合成能力',version_label='package-hash')
        with patch.object(router,'fetch_one',side_effect=[row,child,None]), patch('app.services.published_version_display.published_version_numbers',return_value={'sv':3,'wv':8}) as number:
            got=router._run_display_metadata(None,'r',{'inputs':{'_batch_check':{'inputs':{'encounters':[{},{}]}}}})
        self.assertEqual(got['capability_name'],'合成能力')
        self.assertEqual(got['capability_version_number'],3)
        self.assertEqual(got['wrapper_version_id'],'wv')
        self.assertEqual(got['object_display_name'],'2 份病历')
        number.assert_called_once_with(None,['single'])
        from app.schemas.skill_runs import SkillRunDetailResponse
        serialized=SkillRunDetailResponse.model_validate(dict(got,run_id='r',runner_scope='general',status='success')).model_dump()
        self.assertEqual(serialized['capability_version_number'],3)

    def test_record_material_is_exact_binding_and_unnumbered_version_stays_none(self):
        row=dict(skill_id='s',skill_version_id='v',skill_name='合成',version_label='technical')
        binding=dict(encounter_id='e',version_id='rv',confirmed_values_json='[]')
        with patch.object(router,'fetch_one',side_effect=[row,binding,dict(display_summary='合成病历')]), patch('app.services.patient_record_versions.resolve',return_value='e'), patch('app.services.patient_record_report_presentation.record_identity',return_value={'label':'身份待核对'}), patch('app.services.published_version_display.published_version_numbers',return_value={}):
            got=router._run_display_metadata(None,'r',{'inputs':{}})
        self.assertIsNone(got['capability_version_number'])
        self.assertEqual((got['material_encounter_id'],got['material_record_version_id']),('e','rv'))

    def test_single_file_can_be_preselected_without_returning_paths(self):
        row=dict(skill_id='s',skill_version_id='v',skill_name='合成',input_files_json='["file-1"]')
        with patch.object(router,'fetch_one',side_effect=[row,None]),patch('app.core.database.fetch_all',return_value=[{'original_name':'合成.xlsx'}]),patch('app.services.published_version_display.published_version_numbers',return_value={}):
            got=router._run_display_metadata(None,'r',{'inputs':{}})
        self.assertEqual(got['material_file_id'],'file-1')
        self.assertEqual(got['object_display_name'],'合成.xlsx')


class TableRetryDisplayTests(unittest.TestCase):
    def project(self, status='success', live=False):
        from app.services import table_review_service as service, workflow_v2_iteration_store as store
        def item(n,state,child):
            return dict(item_index=n,item_key=str(n),status=state,attempt=3,result_json=json.dumps({'result':{'verdict':'待人工判断'},'child_run':{'run_id':child}}),
                frozen_input_json='{"row_indices":[2]}',error_code=None)
        rows=[item(0,'success','ok'),item(1,'failed','bad')]
        with patch.object(service,'authorize',return_value=({'status':status},{})),patch.object(service,'read_access',return_value=(None,None)),patch.object(store,'items',return_value=rows),patch.object(table,'fetch_all',return_value=[{'run_id':'ok','status':'success'},{'run_id':'bad','status':'running' if live else 'failed'}]),patch('app.services.runtime_limits.table_completion',return_value={}):
            return table.summary(None,'r',user_id='u')

    def test_manual_success_is_not_retryable_and_exhausted_failure_is(self):
        got=self.project()
        self.assertTrue(got['can_continue'])
        self.assertEqual([i['retry_available'] for i in got['items']],[False,True])

    def test_active_parent_or_child_disables_retry(self):
        for kwargs in [dict(status='running'),dict(live=True),dict(status='cancel_requested')]:
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.project(**kwargs)['can_continue'])

class BrowserRecheckProjectionTests(unittest.TestCase):
    def test_coverage_groups_preserve_all_seven_origins_and_two_warnings(self):
        v=dict(state='done',notes=['有方面没查成，已查出的问题照常列出',
            '没查全的地方：有病历事实没对上原文','经平台核对需人工确认的问题（1 条）：1. 合成问题完整名单'],reasons=[],
            result_completion=dict(label='结果已生成，覆盖范围待核对',
                scope_note='这个技能没有可逐项对照的检查清单，平台无法确认是否全部查完，请人工核对覆盖范围',
                stop_reasons=[],pending=[],manual=[dict(label='问题一',reason='病历事实部分未完整核对，需人工核实。；独立复核发现结论与技能规则或所引原文矛盾，需按规则重判或改判需人工。',next_step='人工核对'),dict(label='依据缺口',reason='病历缺少所需记载',next_step='人工核对')]))
        warnings=['patient_record_unreferenced_mentions','平台底线规则变化：缺少本次已核对依据的判断改为需人工。']
        got=views.with_run_warnings(v,warnings,admin=True)
        items=got['attention']
        self.assertEqual(len(items),6)
        self.assertEqual({g['group'] for g in items},{'coverage','manual'})
        text='\n'.join(m['text'] for m in items)
        self.assertNotIn('下一步：人工核对',text)
        self.assertNotIn('独立复核',text)
        self.assertIn('判断与检查要求或所引原文不一致',text)
        self.assertIn('1. 合成问题完整名单',text)
        originals=[t for m in items for t in m['originals']]
        self.assertEqual(len(originals),9)
        for raw in v['notes']+warnings+[v['result_completion']['label'],v['result_completion']['scope_note']]:
            self.assertIn(raw,originals)
        self.assertNotIn('attention_technical', views.with_run_warnings(v,warnings))
        self.assertEqual(views.with_run_warnings(v,warnings,admin=True)['attention_technical'],warnings)
        self.assertEqual(views.attention_explanation(got).count('需要人工核对的问题'),1)

    def test_recovered_protocol_slip_and_spent_budget_are_not_shown_to_users(self):
        v=dict(state='done',notes=[],reasons=[],result_completion=dict(state='complete',label='已完成',scope_note=None,pending=[],manual=[],stop_reasons=[]))
        quiet=['tool_runtime_protocol_error:tool_call_incomplete_finish_reason','tool_call_protocol_recovered','tool_loop_cumulative_input_cap_reached']
        self.assertEqual(views.with_run_warnings(v,quiet)['attention'],[])
        self.assertEqual(views.with_run_warnings(v,quiet,admin=True)['attention_technical'],quiet)
        unrecovered=views.with_run_warnings(v,['tool_runtime_protocol_error:tool_call_incomplete_finish_reason'],admin=True)
        self.assertEqual([m['text'] for m in unrecovered['attention']],['本次回答格式异常，结果可能不完整，请核对结果或重新运行。'])
        self.assertEqual(unrecovered['attention_technical'], ['tool_runtime_protocol_error:tool_call_incomplete_finish_reason'])
        no_docs=views.with_run_warnings(v,['tool_runtime_search_skill_kb_no_readable_docs'])
        self.assertEqual(no_docs['attention'][0]['text'], '本次没有可读取的参考资料，未进行参考资料检索。')

    def test_normal_completion_is_not_presented_as_an_unchecked_gap(self):
        v=dict(state='done',notes=[],reasons=[],result_completion=dict(state='complete',label='已完成',scope_note=None,pending=[],manual=[],stop_reasons=[]))
        self.assertEqual(views.attention_messages(v),[])
        v['result_completion']['manual']=[dict(label='第1条',reason='缺少原文',next_step='人工核对')]
        got=views.attention_messages(v)
        self.assertEqual(len(got),1)
        self.assertEqual(got[0]['group'],'manual')
        self.assertEqual(got[0]['text'],'第1条：缺少原文')

    def test_batch_rerun_selection_is_frozen_and_response_preserves_ids(self):
        resources=[dict(encounter_id='e1',version_id='old-v1'),dict(encounter_id='e2',version_id='old-v2')]
        row=dict(skill_id='wrapper',skill_version_id='wv',compiled_dsl_json='{}')
        with patch.object(router,'fetch_one',side_effect=[row,None]),patch('app.services.published_version_display.published_version_numbers',return_value={}):
            got=router._run_display_metadata(None,'parent',{'inputs':{'_batch_check':{'inputs':{'encounters':resources}}}})
        self.assertEqual(got['material_encounters'],resources)
        from app.schemas.skill_runs import SkillRunDetailResponse
        response=SkillRunDetailResponse.model_validate(dict(got,run_id='parent',runner_scope='general',status='success')).model_dump()
        self.assertEqual(response['material_encounters'],resources)
