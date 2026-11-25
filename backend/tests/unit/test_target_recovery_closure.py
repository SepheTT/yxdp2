"""R1 closure: stopped target recovery, original authority and cleared-reader gates."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from app.core.database import dumps_json, loads_json
from app.services.check_items_contract import ItemIdentityError, digest, declaration
from tests.support import packet_v2 as sample
from tests.unit.test_packet_target_selection import fixture, declared


class TargetRecoveryClosure(unittest.TestCase):
    def test_pending_narrative_stop_with_saved_preparation_projects_all_unknown_without_sources_or_writes(self):
        from app.services import packet_target_runtime as target, per_check_packet_service as packets
        from app.services.patient_record_publish_service import version_fingerprint
        from app.services.per_check_packet_contract import freeze_packet_version
        from app.services.structured_table_result_service import TableRowAccumulator
        v=sample.version(1);d=declared('SYNTHETIC')
        d['target_binding']['source_rows_hash']=digest(v['output_schema']['result_contract']['source_rows'])
        d['source_set_refs']=['target:SYNTHETIC']
        v['output_schema']['result_contract']['checks'][0]['references']=[dict(doc_id='guide')]
        v['tool_runtime_tools']=dict(schema_version='tool_runtime_tools_v1',enabled_tools=['read_drug_label'])
        v['skill_config']['material_plan']['fact_preparation']['classifications']=[d]
        frozen=freeze_packet_version(v,run_id='synthetic-run',references=[dict(doc_id='guide')],content_hash=version_fingerprint(v),
            route_identity=dict(**sample.ROUTE,capacity_contract=sample.frozen()['capacity_contract']))
        rows=[sample.row(i) for i in range(1,4)]
        enumeration=dict(objects={r['row_id']:dict(entry_id=r['row_id'],name=r['raw_fields']['name'],source_role='source_row',
            source_status='included',members=[deepcopy(r)],raw_fields=deepcopy(r['raw_fields']),sources=deepcopy(r['sources']),issues=[]) for r in rows},
            all_rows=rows,complete=True,identity=dict(kind='source_only',parse_run_id='synthetic-parse'),decisions=[],counts={})
        context=dict(general_run_id=frozen['run_id'],user_id='synthetic-owner',encounter_id='synthetic-encounter',
            version_id='synthetic-record',structure_id='synthetic-structure')
        conn=SimpleNamespace(commit=lambda:self.fail('terminal projection committed'),rollback=lambda:self.fail('terminal projection rolled back'))
        record=SimpleNamespace(conn=conn,context=context,registry=packets.staged_registry(frozen['run_id'],[]),
            delivery=SimpleNamespace(expected=enumeration['objects'],expected_complete=True),source_rows=True,
            source_enumeration=enumeration,target_scope_read_only=True,version=dict(_packet_snapshot=frozen))
        host=TableRowAccumulator(run_id=frozen['run_id'],item_contract=declaration(v));host.bind_items(record,frozen['skill_version_id'])
        snapshot=host.item_snapshot;semantic=dict(state='pending',candidate_snapshot_hash=snapshot['snapshot_hash']);semantic['hash']=digest(semantic)
        prep=target.stopped(frozen,snapshot,dict(materials=[],scope={},host_pairs={},pair_input_gaps=[],coverage=dict(columns=[],gaps=[])),
            run_id=frozen['run_id'],reason='narrative_preparation_stopped')
        prep['host_pairs']=[];cached=dict(coverage_hash=snapshot['snapshot_hash'],preparation=prep,windows=[]);cached['hash']=digest(cached)
        options=dict(_packet_execution=frozen,_packet_run_input_hash=digest(dict(record='synthetic-record')),
            _packet_v2_target_scope=semantic,_packet_v2_preparation=cached)
        parent=dict(run_id=frozen['run_id'],skill_id=v['skill_id'],skill_version_id=frozen['skill_version_id'],user_id='synthetic-owner',
            status='failed',run_purpose='production_review',output='',output_object_json=None,inputs_json=dumps_json(dict(record='synthetic-record')),
            options_json=dumps_json(options),skill_version_snapshot_json='{}',error_stage='execution')
        def fetch(_conn,sql,params=()):
            self.assertFalse(any(word in sql.upper() for word in ('UPDATE ','INSERT ','DELETE ','FOR UPDATE')))
            if 'FROM skill_versions' in sql:return v
            if 'FROM encounter_run_bindings' in sql:return dict(context_json=dumps_json(context))
            if 'FROM general_runs' in sql:return parent
            self.fail('unexpected query '+sql)
        before=deepcopy(parent)
        with patch.object(packets,'fetch_one',side_effect=fetch),patch.object(packets.store,'packet_items',return_value=[]), \
                patch.object(packets,'authority'),patch('app.services.patient_record_snapshots.bound_source_rows',return_value=(enumeration,{})), \
                patch('app.services.patient_record_run_context.revalidate',return_value=(None,{},None)), \
                patch('app.services.check_items_contract.authorize_source'), \
                patch('app.services.knowledge_source_projection_service._receipt_seal_secret',return_value=b'synthetic-target-recovery'), \
                patch.object(target,'verify_semantic_sources',side_effect=AssertionError('pending stop read a source')), \
                patch('app.services.authoring_target_classification_sources.read',side_effect=AssertionError('pending stop read labels')), \
                patch('app.services.packet_classification_sources.read',side_effect=AssertionError('pending stop read source')), \
                patch.object(packets,'execute',side_effect=AssertionError('projection wrote SQL')):
            projected=packets.project_terminal_v2_result(conn,parent)
        report=loads_json(projected.get('output_object_json'),{})
        self.assertEqual(report.get('completion',{}).get('expected_pairs'),3)
        self.assertEqual(report['completion']['model_pairs'],0)
        self.assertEqual(report['preparation_coverage']['target_selection']['counts'],dict(candidate=3,included=0,excluded=0,unknown=3))
        self.assertEqual([item['object_id'] for item in report['items']],snapshot['object_ids'])
        self.assertEqual(parent,before);self.assertEqual(options['_packet_v2_target_scope']['state'],'pending')
        self.assertNotIn('receipt',options['_packet_v2_target_scope'])

    def test_cached_frozen_scope_rechecks_current_windows_and_authority_in_every_delivery_shape(self):
        from app.services import packet_target_runtime as target, packet_target_selection as ledger
        from app.services import packet_classification_sources as sources, packet_classification_preparation as classes
        for no_hit in (False,True):
            for shape in ('delivery','missing_delivery','stopped_delivery'):
                for changed in ('window','authority'):
                    if no_hit and changed=='window':continue
                    with self.subTest(no_hit=no_hit,shape=shape,changed=changed):
                        snapshot,d,result=fixture(states=('unknown','unknown','unknown'))
                        for identity in result['identities']:
                            identity['source_authority_hash']='original-authority'
                            if no_hit:identity['sources']=[]
                        result['result_hash']=digest({k:x for k,x in result.items() if k!='result_hash'})
                        receipt=ledger.build_receipt(snapshot,d,result)
                        semantic=dict(state='frozen',candidate_snapshot_hash=snapshot['snapshot_hash'],receipt=receipt);semantic['hash']=digest(semantic)
                        host=SimpleNamespace(run_id='synthetic-run',item_input=SimpleNamespace(conn=object(),context=dict(user_id='actor'),registry=object()))
                        prep=dict(target_selection=receipt)
                        if shape=='delivery':prep['target_delivery']=ledger.bind_delivery(snapshot,receipt,result['identities'])
                        elif shape=='stopped_delivery':prep['target_delivery_pending']='narrative_stopped'
                        current=deepcopy(result['identities'])
                        if changed=='authority':current[0]['source_authority_hash']='different-authority'
                        else:
                            current[0]['sources'][0]['text']+='新'
                            current[0]['sources'][0]['source']['end']+=1
                        with patch('app.core.database.fetch_one',return_value=dict(options_json=dumps_json({target.RUN_SCOPE_KEY:semantic}))), \
                                patch('app.services.authoring_target_classification_sources.read',return_value=current), \
                                patch.object(sources,'restore_windows'),patch.object(sources,'revalidate'), \
                                patch.object(classes,'plan',side_effect=AssertionError('cached cells reclassified')):
                            with self.assertRaisesRegex(ItemIdentityError,'target_selection_source_changed'):
                                target.validate_cached(host,snapshot,prep)

    def test_cached_preparation_cannot_replace_the_run_wrappers_original_semantic_receipt(self):
        from app.services import packet_target_runtime as target, packet_target_selection as ledger
        from app.services import packet_classification_sources as sources
        snapshot,d,result=fixture();original=ledger.build_receipt(snapshot,d,result)
        altered=deepcopy(result)
        for cell in altered['cells']:cell.update(state='unknown',basis=[])
        altered['result_hash']=digest({k:x for k,x in altered.items() if k!='result_hash'})
        replacement=ledger.build_receipt(snapshot,d,altered)
        scope=dict(state='frozen',candidate_snapshot_hash=snapshot['snapshot_hash'],receipt=original);scope['hash']=digest(scope)
        host=SimpleNamespace(run_id='synthetic-run',item_input=SimpleNamespace(conn=object(),context=dict(user_id='actor'),registry=object()))
        prep=dict(target_selection=replacement,target_delivery=ledger.bind_delivery(snapshot,replacement,altered['identities']))
        with patch('app.core.database.fetch_one',return_value=dict(options_json=dumps_json({target.RUN_SCOPE_KEY:scope}))), \
                patch('app.services.authoring_target_classification_sources.read',return_value=altered['identities']), \
                patch.object(sources,'restore_windows'),patch.object(sources,'revalidate'):
            with self.assertRaisesRegex(ItemIdentityError,'target_scope_final_changed'):
                target.validate_cached(host,snapshot,prep)

    def test_unchanged_frozen_scope_keeps_original_cells_including_no_hit_authority(self):
        from app.services import packet_target_runtime as target, packet_target_selection as ledger
        from app.services import packet_classification_sources as sources, packet_classification_preparation as classes
        for no_hit in (False,True):
            for shape in ('delivery','stopped_delivery','missing_delivery'):
                if not no_hit and shape=='missing_delivery':continue
                with self.subTest(no_hit=no_hit,shape=shape):
                    snapshot,d,result=fixture(states=('unknown','unknown','unknown'))
                    for identity in result['identities']:
                        identity['source_authority_hash']='original-authority'
                        if no_hit:identity['sources']=[]
                    result['result_hash']=digest({k:x for k,x in result.items() if k!='result_hash'})
                    receipt=ledger.build_receipt(snapshot,d,result)
                    scope=dict(state='frozen',candidate_snapshot_hash=snapshot['snapshot_hash'],receipt=receipt);scope['hash']=digest(scope)
                    prep=dict(target_selection=receipt)
                    if shape=='delivery':prep['target_delivery']=ledger.bind_delivery(snapshot,receipt,result['identities'])
                    elif shape=='stopped_delivery':prep['target_delivery_pending']='narrative_stopped'
                    before=deepcopy(prep)
                    host=SimpleNamespace(run_id='synthetic-run',item_input=SimpleNamespace(conn=object(),context=dict(user_id='actor'),registry=object()))
                    with patch('app.core.database.fetch_one',return_value=dict(options_json=dumps_json({target.RUN_SCOPE_KEY:scope}))), \
                            patch('app.services.authoring_target_classification_sources.read',return_value=result['identities']) as read, \
                            patch.object(sources,'restore_windows'),patch.object(sources,'revalidate'), \
                            patch.object(classes,'plan',side_effect=AssertionError('frozen cells reclassified')):
                        self.assertIsNone(target.validate_cached(host,snapshot,prep))
                        read.assert_called_once()
                    self.assertEqual(prep,before)

    def test_only_pending_derived_unknown_cache_can_skip_source_refresh(self):
        from app.services import packet_target_runtime as target
        snapshot,d,result=fixture('SYNTHETIC')
        frozen=sample.frozen();frozen['fact_preparation']['classifications']=[d]
        semantic=dict(state='pending',candidate_snapshot_hash=snapshot['snapshot_hash']);semantic['hash']=digest(semantic)
        host=SimpleNamespace(run_id='synthetic-run',item_input=SimpleNamespace(conn=object(),context=dict(user_id='actor'),
            registry=object(),version=dict(_packet_snapshot=frozen)))
        prep=target.stopped(frozen,snapshot,dict(materials=[],scope={},host_pairs={},pair_input_gaps=[],coverage=dict(columns=[],gaps=[])),
            run_id=host.run_id,reason='narrative_preparation_stopped')
        with patch('app.core.database.fetch_one',return_value=dict(options_json=dumps_json({target.RUN_SCOPE_KEY:semantic}))), \
                patch.object(target,'verify_semantic_sources',side_effect=AssertionError('pending stop read a source')):
            self.assertIsNone(target.validate_cached(host,snapshot,prep))
            changed=deepcopy(prep)
            changed['target_selection']=target.ledger.build_receipt(snapshot,d,result)
            changed['coverage']['target_selection']=changed['target_selection']
            with self.assertRaisesRegex(ItemIdentityError,'target_scope_pending_preparation_changed'):
                target.validate_cached(host,snapshot,changed)
        self.assertEqual(semantic['state'],'pending');self.assertNotIn('receipt',semantic)

    def test_public_terminal_readers_keep_process_cleared_marker_and_do_not_reconstruct(self):
        from app.services import general_task_service as tasks, packet_result_recovery_service as recovery
        from app.services import per_check_packet_service as packets
        from app.api.v1 import skill_test
        options=dict(_packet_execution=dict(mode='per_check_packet/v2',fact_preparation=dict(classifications=[dict(purpose='target')])),
            _packet_v2_target_scope=dict(state='pending'))
        row=dict(run_id='run',skill_id='skill',skill_version_id='version',user_id='owner',status='failed',created_at='2026-11-17',
            run_purpose='studio_eval',output='',output_object_json=None,options_json=dumps_json(options))
        def fetch(_conn,sql,params=()):
            value=deepcopy(row)
            if 'process_cleared_at' in sql:value['process_cleared_at']='2026-11-17T00:00:00Z'
            return value
        with ExitStack() as stack:
            stack.enter_context(patch.object(tasks,'fetch_one',side_effect=fetch));stack.enter_context(patch.object(skill_test,'fetch_one',side_effect=fetch))
            stack.enter_context(patch.object(packets,'project_terminal_v2_result',side_effect=AssertionError('cleared run reconstructed')))
            stack.enter_context(patch.object(recovery,'schedule_terminal_packet_recovery'))
            stack.enter_context(patch.object(tasks,'list_general_run_events',return_value=[]))
            stack.enter_context(patch.object(tasks,'parse_general_run_trace_view',return_value=(None,None,0,None,None)))
            stack.enter_context(patch('app.services.trace_view_service.parse_general_run_trace_view',return_value=(None,None,0,None,None)))
            stack.enter_context(patch('app.services.skill_run_router_service.check_object_read_access',return_value=None))
            stack.enter_context(patch('app.services.skill_run_router_service.read_business_progress',return_value=[]))
            stack.enter_context(patch('app.services.packet_v2_progress.read_progress',return_value=None))
            stack.enter_context(patch('app.services.workflow_result_completion.project_saved',return_value=None))
            stack.enter_context(patch('app.services.skill_result_view_service.result_view_source',return_value=None))
            stack.enter_context(patch('app.services.saved_run_status.fetch_all', return_value=[]))
            for reader in (lambda:tasks.get_general_task(None,'run',include_studio=True),
                    lambda:skill_test._project_saved_version_preview(None,'run',user_id='owner',is_admin=False)):
                with self.subTest(reader=reader):self.assertIsNone(reader()['output_object'])

    def test_raw_selector_without_optional_data_sources_retains_no_explicit_scope_accounting(self):
        from tests.unit.test_record_source_raw_entries import enumerate_text, selection
        spec=selection(fields=('absent_field',),typed_body=False)
        del spec['raw_projection']['selectors'][0]['data_sources']
        result=enumerate_text('原始内容没有作者声明字段',spec=spec)
        self.assertEqual(result['raw_projection_coverage'][0]['reason'],'no_explicit_scope')
        self.assertEqual(result['raw_projection_coverage'][0]['scope_chars'],0)


if __name__=='__main__':unittest.main()
