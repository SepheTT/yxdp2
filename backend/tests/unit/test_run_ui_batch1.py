"""Run UI batch 1 contracts with synthetic fixtures and isolated PostgreSQL checks."""
from tests.support import test_env  # noqa: F401
import json
import unittest
from unittest.mock import patch
from app.services import platform_batch_wrapper as wrappers
from app.services import general_workflow_v2_service as workflows
from app.services import authoring_record_batch_service as record_batch
from app.services import patient_record_run_access as run_access
from app.services import skill_run_router_service as router
from app.services import skill_result_view_service as result_view
from app.services import batch_check_service as batch
from app.services.encounter_batch_workflow import fixed_batch_definition
from app.services.user_table_review import definition, FOLLOW_INSTRUCTIONS
from app.services.tool_runtime import patient_record_tool_catalog as catalog
from app.api.v1 import patient_records as records
from app.schemas.auth import CurrentUser


def child():
    return dict(skill_id='child', skill_version_id='v1', is_published=1, runtime_mode='deep_agent',
                input_schema={'fields':[dict(key='record', type='encounter', required=True)]},
                authoring_meta_json=json.dumps({'record_batch_entry':dict(skill_id='batch',version_id='b1',single_version_id='v1')}))


def record_graph():
    graph=fixed_batch_definition(child())
    graph['frozen_dependencies']={'skills':{'check_record':dict(skill_id='child',skill_version_id='v1',
        content_hash='frozen',published_at_freeze=True,external_write_capable=False)}}
    return graph


def table_graph():
    graph=definition(FOLLOW_INSTRUCTIONS,reviewer=dict(skill_id='child',skill_version_id='v1',input_key='text'))
    graph['frozen_dependencies']={'skills':{'judge':dict(skill_id='child',skill_version_id='v1')}}
    return graph


class WrapperTests(unittest.TestCase):
    def test_record_reuses_fixed_template_validation(self):
        version=dict(skill_id='batch',runtime_mode='workflow',compiled_dsl_json=json.dumps(record_graph()))
        with patch.object(batch,'fetch_one',return_value=child()), patch.object(wrappers,'fetch_all',return_value=[child()]):
            self.assertEqual(wrappers.platform_batch_wrapper_child(None,version),('child','v1'))
            graph=record_graph();graph['nodes'][1]['config']['max_concurrency']=2
            version['compiled_dsl_json']=json.dumps(graph)
            self.assertIsNone(wrappers.platform_batch_wrapper_child(None,version))

    def test_table_requires_skill_registration_and_exact_frozen_judge(self):
        version=dict(skill_id='batch',skill_version_id='b1',runtime_mode='workflow',compiled_dsl_json=json.dumps(table_graph()))
        entry=dict(skill_id='batch',skill_version_id='b1',single_version_id='v1')
        for change,allowed in [({},True),({'skill_id':'other'},False),({'skill_version_id':'old'},True),({'single_version_id':'old'},True)]:
            with self.subTest(change=change),patch.object(wrappers,'fetch_all',return_value=[{'authoring_meta_json':json.dumps({'table_batch_entry':dict(entry,**change)})}]):
                actual=wrappers.platform_batch_wrapper_child(None,version)
                self.assertEqual(actual,('child','v1') if allowed else None)
        # A user workflow calling the same reviewer is not platform-owned.
        with patch.object(wrappers,'fetch_all',return_value=[{'authoring_meta_json':'{}'}]):
            self.assertIsNone(wrappers.platform_batch_wrapper_child(None,version))
        graph=table_graph();graph['frozen_dependencies']['skills']['judge']['skill_version_id']='other'
        with patch.object(wrappers,'fetch_all',return_value=[{'authoring_meta_json':json.dumps({'table_batch_entry':entry})}]):
            self.assertIsNone(wrappers.platform_batch_wrapper_child(None,dict(version,compiled_dsl_json=json.dumps(graph))))

    def test_author_table_workflow_calling_same_reviewer_stays_visible_and_editable(self):
        from tests.unit.test_capability_library_service import CapabilityLibraryServiceTests, skill, draft_version
        version=dict(draft_version('author-flow',runtime_mode='workflow',fmt='general_workflow_v2'),
            is_published=1,compiled_dsl_json=json.dumps(table_graph()))
        entry=dict(skill_id='platform-flow',skill_version_id='platform-version',single_version_id='v1')
        with patch.object(wrappers,'fetch_all',return_value=[{'authoring_meta_json':json.dumps({'table_batch_entry':entry})}]):
            result,_,_=CapabilityLibraryServiceTests().call(
                candidates=[skill('author-flow',scope='user',owner='member-1',skill_kind='workflow')],
                runtimes={'author-flow':dict(can_run=True,version=version)},editables={'author-flow':version})
        self.assertEqual(result['total'],1)
        self.assertEqual(result['items'][0]['authoring']['editor_kind'],'workflow_v2')

    def test_processing_targets_follow_inputs_and_table_registration(self):
        for kind,label in [('encounter','病历'),('file','文档'),('text','文字')]:
            self.assertEqual(wrappers.processing_targets({'input_schema':{'fields':[{'type':kind}]}}),[label])
        self.assertEqual(wrappers.processing_targets({'authoring_meta_json':'{"table_batch_entry":{"skill_id":"batch"}}'}),['表格'])
        self.assertEqual(wrappers.processing_targets({'authoring_meta_json':'{"document_batch_intent":{"draft_id":"sections"}}'}),['文档'])

    def test_list_hides_published_and_draft_wrappers_before_facets_but_keeps_runtime_map(self):
        from tests.unit.test_capability_library_service import CapabilityLibraryServiceTests,skill,draft_version
        rows=[skill('batch',scope='system',skill_kind='workflow'),skill('normal',scope='system')]
        versions={identity:dict(can_run=True,version=dict(draft_version(identity),is_published=1)) for identity in ('batch','normal')}
        with patch('app.services.capability_library_service.platform_batch_wrapper_child',side_effect=lambda c,v: ('child','v1') if v['skill_id']=='batch' else None):
            result,resolver,_=CapabilityLibraryServiceTests().call(candidates=rows,runtimes=versions,page_size=1)
        self.assertEqual(result['total'],1);self.assertEqual(result['kind_facets']['all'],1)
        self.assertEqual(result['items'][0]['skill_id'],'normal')
        self.assertIn('batch',resolver.call_args.args[1]);self.assertIn('batch',versions)
        with patch('app.services.capability_library_service.platform_batch_wrapper_child',return_value=('child','v1')) as classify:
            result,_,_=CapabilityLibraryServiceTests().call(candidates=[skill('draft',scope='user',status='draft')],
                runtimes={'draft':{'version':None}},editables={'draft':draft_version('draft')})
        self.assertEqual(result['total'],0)
        classify.assert_called_once()


class RecordFollowTests(unittest.TestCase):
    def source(self,graph=None,single=None):
        with patch.object(batch,'fetch_one',return_value=child()),patch.object(workflows,'fetch_one',return_value=single or child()),\
             patch.object(workflows,'child_external_binding_snapshot',return_value=[]):
            return workflows.record_batch_follow_publish_source(None,skill_id='batch',version_id='b1',
                workflow_definition=graph or record_graph(),single_version_id='v1')

    def test_precise_record_shell_follows_published_child(self):
        self.assertEqual(self.source(),dict(single_version_id='v1'))

    def test_modified_unpublished_wrong_version_and_external_writes_rejected(self):
        graph=record_graph();graph['nodes'][1]['config']['max_concurrency']=2
        self.assertIsNone(self.source(graph=graph))
        self.assertIsNone(self.source(single=dict(child(),is_published=0)))
        self.assertIsNone(self.source(single=dict(child(),authoring_meta_json='{}')))
        graph=record_graph();graph['frozen_dependencies']['skills']['check_record']['external_write_capable']=True
        self.assertIsNone(self.source(graph=graph))
        with patch.object(batch,'fetch_one',return_value=child()),patch.object(workflows,'fetch_one',return_value=child()),\
             patch.object(workflows,'child_external_binding_snapshot',return_value=[{'effect':'write'}]):
            self.assertIsNone(workflows.record_batch_follow_publish_source(None,skill_id='batch',version_id='b1',
                workflow_definition=record_graph(),single_version_id='v1'))

    def test_formal_proof_gate_rechecks_instead_of_trusting_follow_argument(self):
        with patch.object(workflows,'record_batch_follow_publish_source',return_value=None):
            with self.assertRaises(ValueError):
                workflows.assert_workflow_v2_publish_proof(None,skill_id='batch',version_id='b1',workflow_definition=record_graph(),
                    owner_user_id='member',record_batch_follow_single_version_id='v1')

    def test_member_is_forwarded_and_failure_keeps_draft_for_retry(self):
        entry=dict(skill_id='batch',version_id='b1',single_version_id='v1')
        for failure in (False,True):
            warnings=[]
            with patch.object(record_batch,'fetch_one',side_effect=[{'is_published':0},{'role':'member'}]),\
                 patch.object(record_batch,'execute') as write,\
                 patch('app.services.skill_service.publish_version',side_effect=ValueError('gate') if failure else None) as publish:
                record_batch._follow_publish(None,entry,owner='member',publish_warnings=warnings)
            self.assertFalse(publish.call_args.kwargs['is_admin'])
            self.assertEqual(publish.call_args.kwargs['record_batch_follow_single_version_id'],'v1')
            self.assertEqual(bool(warnings),failure)
            self.assertEqual(any('ROLLBACK TO SAVEPOINT' in c.args[1] for c in write.call_args_list),failure)
            self.assertEqual(write.call_args.args[1],'RELEASE SAVEPOINT record_batch_follow_publish')

    def test_publish_admin_exception_is_narrow(self):
        # Exercise the actual formal publisher through its admin guard. Later
        # compilation/proof is independently covered above and by publish tests.
        from app.services import skill_service as owner
        version=dict(runtime_mode='workflow',compiled_dsl_json=json.dumps(record_graph()))
        base=dict(skill_id='batch',status='draft',execution_profile='general_flexible')
        for allowed in (True,False):
            with patch.object(owner,'fetch_one',side_effect=[base,version]),\
                 patch('app.services.per_check_packet_contract.validate_packet_declaration'),\
                 patch('app.services.per_check_packet_contract.validate_object_scope'),\
                 patch('app.services.document_section_organize.assert_published_child'),\
                 patch.object(batch,'fixed_batch_child',return_value={'skill_id':'child'}),\
                 patch.object(workflows,'record_batch_follow_publish_source',return_value={'single_version_id':'v1'} if allowed else None),\
                 patch('app.services.fixed_batch_authoring.assert_record_author',side_effect=ValueError('batch_flow_owner_required')),\
                 patch.object(owner,'_validate_referenced_skill_scripts',side_effect=ValueError('past_admin_guard')):
                with self.assertRaisesRegex(ValueError,'past_admin_guard' if allowed else 'batch_flow_owner_required'):
                    owner.publish_version(None,'batch','b1','follow',user_id='member',is_admin=False,record_batch_follow_single_version_id='v1')


class EntryTests(unittest.TestCase):
    def test_manual_run_page_pins_version_and_inline_stays_inline(self):
        from app.services.default_agent_capability_service import derive_default_agent_capability_action
        from app.services.skill_service import resolve_preferred_entry_shell
        base=dict(skill_id='s/id',resolved_version_id='v/id',execution_route='child_run',
            availability=dict(can_launch=True,can_delegate=False),completion_contract={'status':'missing'},
            preferred_entry_shell=None,launch_contract=dict(mode='chat',result_surface='chat_session'))
        target=derive_default_agent_capability_action(base)['target']
        self.assertEqual(target,dict(kind='run_page',product_entry='/skills/s%2Fid/run?skill_version_id=v%2Fid'))
        base.update(availability=dict(can_launch=True,can_delegate=True),completion_contract={'status':'valid_v3'})
        self.assertEqual(derive_default_agent_capability_action(base)['action'],'inline')
        self.assertIsNone(resolve_preferred_entry_shell({'skill_id':'s','execution_profile':'general_flexible'},launch_contract={'mode':'chat'}))
        self.assertEqual(resolve_preferred_entry_shell({'skill_id':'platform-default-agent-chat','execution_profile':'general_flexible'},launch_contract={'mode':'chat'}),'chat')


class ReleaseTransportTests(unittest.TestCase):
    def test_transport_excludes_derived_record_metadata_and_rejects_check_record_graph(self):
        from app.services import general_skill_release_codec as codec
        from app.services.content_release_contract import ContentReleaseError
        self.assertEqual(codec._project_meta({'record_batch_entry':{'skill_id':'batch','version_id':'b1','single_version_id':'v1'}},{}), {})
        graph=fixed_batch_definition(child())
        with self.assertRaises(ContentReleaseError):
            codec.project_general_batch_content(dict(projection_version='general_batch_content/v1',editable_definition=graph))


class EncounterListTests(unittest.TestCase):
    def views(self,n=305):
        return [dict(encounter_id=str(i),default_readable_version_id='v'+str(i),default_run_ready=i%2==0,
            hospital='主院',source_values=['合并来源'],latest_skill_run={'status':'failed'} if i%3==0 else None) for i in range(n)]

    def select(self,views=None,**kwargs):
        args=dict(location=None,ready_only=False,ran=None,ids_only=False,limit=20,offset=0);args.update(kwargs)
        return records._select_encounters(views or self.views(),**args)

    def test_ids_total_selectable_and_cap_use_full_same_scope(self):
        views=self.views(701)
        result=self.select(views,ids_only=True)
        self.assertEqual((result['total'],result['selectable_count'],result['returned_count']),(701,351,300))
        self.assertEqual(result['items'][-1],dict(encounter_id='598',version_id='v598'))

    def test_confirmed_merged_location_readiness_and_failed_ran_count_before_pagination(self):
        result=self.select(location='合并来源',ready_only=True,ran='yes',offset=2,limit=3)
        self.assertEqual((result['total'],result['selectable_count'],result['returned_count']),(51,51,3))
        self.assertEqual(result['items'][0]['encounter_id'],'12')
        ids=self.select(location='合并来源',ready_only=True,ran='yes',ids_only=True)
        self.assertEqual(ids['total'],result['total'])
        self.assertEqual(self.select(location='不存在')['total'],0)
        self.assertEqual(self.select(ran='no')['total'],203)

    def test_latest_query_batches_merges_acl_formal_and_batch_children(self):
        with patch('app.core.database.fetch_all',return_value=[{'root':'e1','run_id':'r','status':'cancelled'}]) as fetch:
            self.assertEqual(run_access.latest_encounter_runs(None,['e1','e2'],skill_id='s',user_id='u')['e1']['status'],'cancelled')
        sql=fetch.call_args.args[1];params=fetch.call_args.args[2]
        self.assertEqual(fetch.call_count,1);self.assertEqual(params,(['e1','e2'],'u','u','u','u','u',[],'s'))
        for text in ['encounter_merges','encounter_run_bindings',"gr.run_purpose='production_review'","i.profile='encounter_batch_v1'",'DISTINCT ON (family.root)','u.is_active']:
            self.assertIn(text,sql)
        formal,_=run_access.formal_bound_runs_where(user_id='u', conn=None)
        self.assertIn(formal,sql)

    def test_endpoint_dates_are_validated_and_reused_with_scope(self):
        from datetime import date
        user=CurrentUser(user_id='u',role='member',display_name='成员',auth_method='test')
        with patch.object(records,'fetch_all',return_value=[]) as fetch:
            result=records.list_encounters(status='active',uploaded_by=None,limit=20,offset=0,q='',location=None,
                encounter_time_from=date(2026,1,1),encounter_time_to=date(2026,1,31),ready_only=False,skill_id=None,
                ran=None,ids_only=True,user=user,conn=None)
        self.assertEqual(result['data']['total'],0)
        self.assertEqual(fetch.call_args.args[2],('u','u','2026-01-01','2026-01-31'))
        self.assertIn('encounter_merges',fetch.call_args.args[1])
        with self.assertRaisesRegex(Exception,'SKILL_ID_REQUIRED_FOR_RAN'):
            records.list_encounters(ran='yes',skill_id=None,user=user,conn=None)


class RunDetailTests(unittest.TestCase):
    def test_single_uses_actual_executed_version_operator_and_file(self):
        row=dict(skill_id='single',skill_version_id='old',skill_name='能力',version_label='v2',
                 operator_display_name='成员',input_files_json='[{"file_id":"f","original_name":"材料.pdf"}]')
        with patch.object(router,'fetch_one',side_effect=[row,None]), patch('app.services.published_version_display.published_version_numbers',return_value={}):
            result=router._run_display_metadata(None,'r',{'inputs':{}})
        self.assertEqual(result['capability_version_id'],'old');self.assertEqual(result['capability_version_label'],'v2')
        self.assertEqual(result['operator_display_name'],'成员');self.assertEqual(result['object_display_name'],'材料.pdf')
        self.assertIsNone(result['wrapper_version_id'])

    def test_each_batch_parent_displays_its_exact_frozen_child_and_retains_wrapper(self):
        for marker,node in [('_batch_check','check_record'),('_table_review','judge')]:
            graph={'frozen_dependencies':{'skills':{node:{'skill_id':'single','skill_version_id':'old'}}}}
            row=dict(skill_id='wrapper',skill_version_id='wv',compiled_dsl_json=json.dumps(graph))
            with patch.object(router,'fetch_one',side_effect=[row,dict(skill_id='single',skill_version_id='old',skill_name='单份能力',version_label='v3'),None]) as fetch, patch('app.services.published_version_display.published_version_numbers',return_value={}):
                result=router._run_display_metadata(None,'r',{'inputs':{marker:{'kind':'batch'}}})
            self.assertEqual(result['capability_name'],'单份能力');self.assertEqual(result['capability_version_label'],'v3')
            self.assertEqual(result['wrapper_skill_id'],'wrapper');self.assertEqual(result['wrapper_version_id'],'wv')
            self.assertEqual(fetch.call_args_list[1].args[2],('single','old'))

    def test_table_parent_object_name_uses_frozen_input_file(self):
        with patch.object(router,'fetch_one',side_effect=[{},None]), \
             patch('app.core.database.fetch_all',return_value=[{'original_name':'输入表.xlsx'}]) as fetch:
            result=router._run_display_metadata(None,'r',{'inputs':{'_table_review':{'inputs':{'file':'file-id'}}}})
        self.assertEqual(result['object_display_name'],'输入表.xlsx')
        self.assertEqual(fetch.call_args.args[2],(['file-id'],))

    def test_record_object_name_comes_from_bound_record(self):
        for confirmed,expected in [('[]','合成病历 · 病案号 123'),
                ('[{"field":"inpatient_no","value":"456"}]','合成病历 · 住院号 456')]:
            with patch.object(router,'fetch_one',side_effect=[{},dict(encounter_id='e',version_id='v',confirmed_values_json=confirmed),{'display_summary':'合成病历'}]),\
                 patch('app.services.patient_record_versions.resolve',return_value='target'),\
                 patch('app.services.patient_record_report_presentation.record_identity',return_value={'label':'病案号 123'}):
                result=router._run_display_metadata(None,'r',{'inputs':{}})
            self.assertEqual(result['object_display_name'],expected)


class ObservabilityTests(unittest.TestCase):
    def test_display_uses_consumed_keys_and_catalog_chinese_labels(self):
        for tool in catalog.CATALOG.values():
            self.assertEqual(catalog.display(tool,{})['display_title'],tool.label)
            self.assertNotIn('title',catalog.display(tool,{}))

    def test_whitelist_rejects_types_and_limits_values_without_copying_private_args(self):
        args=dict(page_no=3,keywords=['词'*100]*30,source_ref='private-ref',continuation='private-cursor',question='private-question')
        safe=catalog.safe_record_args(args, tool_name='patient_record_search')
        self.assertNotIn('page_no',safe);self.assertEqual(catalog.safe_record_args(args, tool_name='patient_record_read_original')['page_no'],3)
        self.assertLessEqual(len(safe['keywords']),20)
        self.assertLessEqual(sum(map(len,safe['keywords'])),400)
        for value in ['private-ref','private-cursor','private-question']:
            self.assertNotIn(value,json.dumps(safe))
        for page in [True,0,-1,'-2','2.5',2.5]:
            self.assertNotIn('page_no',catalog.safe_record_args({'page_no':page}, tool_name='patient_record_read_original'))
        self.assertNotIn('keywords',catalog.safe_record_args({'keywords':['ok',2]}, tool_name='patient_record_search'))
        self.assertEqual(set(catalog.redact_args(args)),{'parameter_names'})
        self.assertEqual(set(catalog.tool_catalog()['patient_record_search'].redact_args(args)),{'parameter_names'})
        self.assertIn('keywords',catalog.tool_catalog(bound_observability=True)['patient_record_search'].redact_args(args))

    def test_progress_preserves_pair_id_tool_duration_and_only_safe_record_params(self):
        for event_type in ['tool_call_started','tool_call_finished','tool_call_failed']:
            event=dict(event_type=event_type,payload=dict(tool='patient_record_search',tool_call_id='call1',
                args=dict(keywords=['合成查询'],page_no=2,question='private'),duration_ms=25,display_title='搜索病历'))
            result=router._normalize_progress_event(event)
            self.assertEqual(result['tool_call_id'],'call1');self.assertEqual(result['duration_ms'],25)
            self.assertEqual(result['tool'],'patient_record_search');self.assertEqual(result['args']['keywords'],['合成查询'])
            self.assertNotIn('question',result['args'])
        old=router._normalize_progress_event({'event_type':'tool_call_started'})
        self.assertIsNone(old['tool_call_id']);self.assertIsNone(old['duration_ms']);self.assertEqual(old['args'],{})

    def test_kb_title_includes_existing_query(self):
        from app.services.tool_runtime.search_skill_kb_tool import display_search_skill_kb
        self.assertEqual(display_search_skill_kb({'query':'合成指南'})['display_title'],'检索知识库：合成指南')

    def test_general_progress_hides_commands_and_retains_visible_query(self):
        self.assertEqual(router._progress_tool_args({'tool':'execute_command','args':{'command':'private-path'}}),{})
        self.assertEqual(router._progress_tool_args({'tool':'search_skill_kb','args':{'query':'合成词','other':'private'}}),{'query':'合成词'})
        from app.services.deep_agent_tool_runtime_service import _tool_runtime_progress_display
        from app.services.tool_runtime.registry import RuntimeToolSet
        from app.services.tool_runtime.search_skill_kb_tool import display_document_rag_search
        tools=RuntimeToolSet(schemas=[],executors={},display_table={'search_skill_kb':display_document_rag_search})
        self.assertEqual(_tool_runtime_progress_display(tools,'search_skill_kb',{'query':'合成词'})['display_title'],'检索文献依据：合成词')


class TimingTests(unittest.TestCase):
    def test_both_row_projections_use_child_timing_and_do_not_expose_hidden_record(self):
        child_row=dict(status='running',started_at='start',ended_at=None,duration_ms=12)
        item=dict(item_index=0,child_run_id='r',encounter_id='e',version_id='v',status='running')
        with patch.object(batch,'_project_item',return_value={'report_url':None}):
            row=batch.project_item(item,child_row,None)
        self.assertEqual((row['started_at'],row['ended_at'],row['duration_ms']),('start',None,12))
        row=result_view._raw_row(item,child_row,[],label='合成')
        self.assertEqual(row['duration_ms'],12)
        hidden=result_view._raw_row(item,child_row,[],label='病历不可查看',readable=False)
        self.assertIsNone(hidden['duration_ms'])


class WrapperAndDatePGTests(unittest.TestCase):
    """Execute provenance and date SQL against transaction-local synthetic tables."""
    def setUp(self):
        import os
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.addCleanup(self.conn.rollback)
        self.conn.execute('CREATE TEMP TABLE skill_versions(skill_id text, skill_version_id text, authoring_meta_json text)')

    def test_old_registration_on_any_child_version_hides_only_registered_skill(self):
        for kind, graph in [('table', table_graph()), ('record', record_graph())]:
            with self.subTest(kind=kind):
                self.conn.execute('DELETE FROM skill_versions')
                # The current frozen child has no entry; another child version
                # carries the historical registration without single_version_id.
                self.conn.execute('INSERT INTO skill_versions VALUES(%s,%s,%s),(%s,%s,%s)',
                    ('child', 'v1', '{}', 'child', 'old-child', json.dumps({kind+'_batch_entry':
                        dict(skill_id='batch', skill_version_id='old-wrapper')})))
                version = dict(skill_id='batch', skill_version_id='new-wrapper', runtime_mode='workflow',
                               compiled_dsl_json=json.dumps(graph))
                with patch.object(batch, 'fetch_one', side_effect=lambda _c, _sql, args: child() if args == ('child', 'v1') else None):
                    self.assertEqual(wrappers.platform_batch_wrapper_child(self.conn, version), ('child', 'v1'))
                    # Identical graph, different author workflow: no registration.
                    self.assertIsNone(wrappers.platform_batch_wrapper_child(self.conn, dict(version, skill_id='author')))
                    changed = json.loads(json.dumps(graph))
                    node = 'judge' if kind == 'table' else 'check_record'
                    changed['frozen_dependencies']['skills'][node]['skill_version_id'] = 'wrong'
                    self.assertIsNone(wrappers.platform_batch_wrapper_child(self.conn,
                        dict(version, compiled_dsl_json=json.dumps(changed))))
                # Another skill's registration cannot prove ownership either.
                self.conn.execute('UPDATE skill_versions SET skill_id=%s', ('unrelated',))
                with patch.object(batch, 'fetch_one', side_effect=lambda _c, _sql, args: child() if args == ('child', 'v1') else None):
                    self.assertIsNone(wrappers.platform_batch_wrapper_child(self.conn, version))

    def test_draft_record_and_table_wrappers_are_hidden_for_admin_before_counts(self):
        from tests.unit.test_capability_library_service import CapabilityLibraryServiceTests, skill, draft_version
        for kind, graph in [('table', table_graph()), ('record', record_graph())]:
            with self.subTest(kind=kind):
                self.conn.execute('DELETE FROM skill_versions')
                self.conn.execute('INSERT INTO skill_versions VALUES(%s,%s,%s)',
                    ('child', 'old-child', json.dumps({kind+'_batch_entry': dict(skill_id='batch')})))
                version = dict(draft_version('batch', runtime_mode='workflow', fmt='general_workflow_v2'),
                               is_published=0, compiled_dsl_json=json.dumps(graph))
                real_classify = wrappers.platform_batch_wrapper_child
                with patch('app.services.capability_library_service.platform_batch_wrapper_child',
                           side_effect=lambda _conn, v: real_classify(self.conn, v)), \
                     patch.object(batch, 'fetch_one', side_effect=lambda _c, _sql, args: child() if args == ('child', 'v1') else None):
                    result, _, _ = CapabilityLibraryServiceTests().call(
                        candidates=[skill('batch', scope='user', owner='admin', status='draft', skill_kind='workflow')],
                        runtimes={'batch': {'version': None}}, editables={'batch': version},
                        subject={'user_id': 'admin', 'role': 'admin'})
                self.assertEqual(result['total'], 0)
                self.assertEqual(result['kind_facets']['all'], 0)
                self.assertEqual(result['items'], [])

    def test_encounter_date_formats_calendar_and_inclusive_filters_in_real_sql(self):
        from datetime import date
        self.conn.execute('CREATE TEMP TABLE encounters(encounter_id text,uploaded_by text,encounter_time text,created_at text)')
        self.conn.execute('CREATE TEMP TABLE encounter_merges(source_encounter_id text,target_encounter_id text)')
        self.conn.execute('CREATE TEMP TABLE encounter_versions(encounter_id text,uploaded_by text,status text)')
        values = ['2026-01-01', '2026年01月20日', '2026年02月24日', '2026-03-31 ', '2026年3月1日',
                  '2026-10-01', '2026-10-03 ', '', None, '未知', '2026-02-30', '2026-13-01', '0000-01-01',
                  '2024-02-29', '2026-02-29']
        for index, value in enumerate(values):
            self.conn.execute('INSERT INTO encounters VALUES(%s,%s,%s,%s)', (str(index), 'u', value, str(index)))
            self.conn.execute("INSERT INTO encounter_versions VALUES(%s,'u','active')", (str(index),))
        user = CurrentUser(user_id='u', role='member', display_name='成员', auth_method='test')
        def listing(start=None, end=None, ids=True):
            with patch.object(records, '_encounter_view', side_effect=lambda _c, row, **_kw: dict(row,
                    default_run_ready=True, default_readable_version_id='v'+row['encounter_id'])):
                return records.list_encounters(status='active', uploaded_by=None, limit=200, offset=0, q='',
                    location=None, encounter_time_from=start, encounter_time_to=end, ready_only=False,
                    skill_id=None, ran=None, ids_only=ids, user=user, conn=self.conn)['data']
        quarter = listing(date(2026,1,1), date(2026,3,31))
        self.assertEqual({row['encounter_id'] for row in quarter['items']}, {'0','1','2','3','4'})
        self.assertEqual((quarter['total'],quarter['selectable_count'],quarter['returned_count']), (5,5,5))
        self.assertEqual(listing(date(2026,1,1), date(2026,3,31), ids=False)['total'], 5)
        self.assertEqual({row['encounter_id'] for row in listing(date(2026,10,1))['items']}, {'5','6'})
        self.assertEqual({row['encounter_id'] for row in listing(end=date(2024,2,29))['items']}, {'13'})
        self.assertEqual(listing()['total'], len(values))
