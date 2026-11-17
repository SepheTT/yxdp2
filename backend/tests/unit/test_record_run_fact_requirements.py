"""Frozen material requirements distinguish original reads from fact consumers."""
import copy
import json
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from app.services import patient_record_run_context as contexts
from app.services import patient_record_runtime_source as sources
from app.services import patient_record_medication_tool as medications


def snapshot(block='record.original_pages', contract='skill_loop_v1'):
    return {'_material_plan_snapshot':{
        'record_reading_contract':contract,
        'input_schema':{'fields':[{'key':'record','type':'encounter','required':True}]},
        'plan':{'schema_version':'material_plan_v1','blocks':[
            {'key':'material','block':block,'version':1,'params':{}}]}}}


class FactRequirements(unittest.TestCase):
    def required(self, frozen):
        value=json.dumps(frozen) if not isinstance(frozen,str) else frozen
        with patch.object(contexts,'fetch_one',return_value={'skill_version_snapshot_json':value}) as read:
            result=contexts.facts_required(None,'run')
        self.assertEqual(read.call_args.args[2],('run',))
        self.assertIn('general_runs',read.call_args.args[1])
        return result

    def test_explicit_original_only_plan_needs_structure_but_not_facts(self):
        self.assertFalse(self.required(snapshot()))

    def test_every_classification_block_and_medication_ledger_requires_facts(self):
        for block in ('record.medications','record.basics','record.diagnoses','record.procedures','record.key_labs'):
            with self.subTest(block=block):
                self.assertTrue(self.required(snapshot(block)))

    def test_bound_document_contracts_eagerly_require_medications(self):
        for contract in ('bound_document_v1','bound_document_items_v1','bound_document_items_per_object_v1'):
            with self.subTest(contract=contract):
                self.assertTrue(self.required(snapshot(contract=contract)))

    def test_missing_default_invalid_and_unknown_declarations_fail_closed(self):
        missing_plan=snapshot();missing_plan['_material_plan_snapshot']['plan']=None
        unknown=snapshot('record.future')
        invalid=copy.deepcopy(snapshot());invalid['_material_plan_snapshot']['plan']['ledger_mode']='medication_entries'
        no_schema=snapshot();no_schema['_material_plan_snapshot']['input_schema']={}
        for frozen in ({},'bad json',[],snapshot(contract='future'),missing_plan,unknown,invalid,no_schema):
            with self.subTest(kind=type(frozen).__name__):
                self.assertTrue(self.required(frozen))

    def writing_version(self):
        from tests.unit.test_record_writing import version
        return version()

    def test_complete_writing_reads_originals_without_classification(self):
        from app.services.general_task_service import build_skill_version_snapshot
        version = self.writing_version()
        self.assertFalse(contexts.version_requires_facts(version))
        frozen = build_skill_version_snapshot(version)
        self.assertFalse(self.required(frozen))
        with patch.object(contexts.facts, 'facts_enabled', return_value=False):
            self.assertIsNone(contexts.version_prerequisite(version))
            write = self.bind_stack(frozen)
            self.assertIsNone(contexts.bind_run(None, 'run', 'encounter', 'version')['generation_id'])
            write.assert_called_once()

    def test_writing_requirements_come_only_from_frozen_declaration(self):
        from app.services.general_task_service import build_skill_version_snapshot
        version = self.writing_version()
        frozen = build_skill_version_snapshot(version)
        material = frozen['_material_plan_snapshot']
        for key in ('creation_intent', 'writing_section_requirements', 'output_schema', 'evidence_required'):
            self.assertIn(key, material)
        version['skill_config']['writing_section_requirements'].clear()
        self.assertTrue(contexts.version_requires_facts(version))
        self.assertFalse(self.required(frozen))
        # Existing weak snapshots are not upgraded from today's live version.
        for key in ('creation_intent', 'writing_section_requirements', 'output_schema', 'evidence_required'):
            partial = copy.deepcopy(frozen)
            partial['_material_plan_snapshot'].pop(key)
            self.assertTrue(self.required(partial), key)

    def test_partial_writing_and_other_bound_documents_still_require_facts(self):
        version = self.writing_version()
        for key in ('creation_intent', 'record_reading_contract', 'writing_section_requirements'):
            partial = copy.deepcopy(version)
            partial['skill_config'].pop(key)
            self.assertTrue(contexts.version_requires_facts(partial), key)
        ordinary = copy.deepcopy(version)
        ordinary['skill_config'].pop('creation_intent')
        ordinary['skill_config'].pop('writing_section_requirements')
        ordinary['skill_config']['material_plan'].pop('reading_scope')
        self.assertTrue(contexts.version_requires_facts(ordinary))

    def bind_stack(self, frozen, *, directory=None, kind='mda_medcase', generation=None):
        stack=ExitStack();self.addCleanup(stack.close)
        stack.enter_context(patch.object(contexts,'host_user',return_value=SimpleNamespace(user_id='user')))
        version=dict(version_id='version',document_id='doc',file_id='file',file_sha256='hash',revision=1,source_kind=kind)
        stack.enter_context(patch.object(contexts,'authorized_version',return_value=(version,{'parse_run_id':'parse'})))
        stack.enter_context(patch.object(contexts.facts,'current_selection',return_value={'generation':generation}))
        stack.enter_context(patch.object(contexts,'fetch_one',return_value={'skill_version_snapshot_json':json.dumps(frozen)}))
        stack.enter_context(patch.object(contexts.structures,'directory',return_value=directory if directory is not None else
            dict(structure_id='structure',items=[dict(document_id='structure:0')],document_structure={'status':'complete'})))
        stack.enter_context(patch.object(contexts.chat,'page_manifest',return_value='manifest'))
        stack.enter_context(patch.object(sources,'source_context',return_value={}))
        return stack.enter_context(patch.object(contexts,'execute'))

    def test_original_read_binding_keeps_directory_without_inventing_generation(self):
        for kind in ('pdf','mda_medcase'):
            with self.subTest(source_kind=kind):
                write=self.bind_stack(snapshot(),kind=kind)
                context=contexts.bind_run(None,'run','encounter','version')
                self.assertIsNone(context['generation_id'])
                self.assertEqual(context['structure_id'],'structure')
                self.assertEqual(context['directory']['items'][0]['document_id'],'structure:0')
                write.assert_called_once()

    def test_fact_consumer_is_rejected_before_binding_insert(self):
        for frozen in ({},snapshot('record.medications'),snapshot('record.basics'),snapshot(contract='bound_document_v1')):
            with self.subTest(frozen_contract=frozen.get('_material_plan_snapshot',{}).get('record_reading_contract')):
                write=self.bind_stack(frozen)
                with self.assertRaises(HTTPException) as caught:
                    contexts.bind_run(None,'run','encounter','version')
                self.assertEqual(caught.exception.detail['code'],contexts.FACTS_NOT_READY)
                write.assert_not_called()

    def test_paused_classification_rejects_fact_consumers_with_paused_code_and_binds_originals(self):
        with patch.object(contexts.facts,'facts_enabled',return_value=False):
            for frozen in ({},snapshot('record.medications')):
                write=self.bind_stack(frozen)
                with self.assertRaises(HTTPException) as caught:
                    contexts.bind_run(None,'run','encounter','version')
                self.assertEqual(caught.exception.detail,{'code':'PATIENT_RECORD_FACTS_PAUSED',
                    'message':'分类信息已暂停整理，此技能需要分类信息，请改用只读原文的版本'})
                write.assert_not_called()
            write=self.bind_stack(snapshot())
            self.assertIsNone(contexts.bind_run(None,'run','encounter','version')['generation_id'])
            write.assert_called_once()
            write=self.bind_stack({},generation=dict(generation_id='generation',structure_id='structure'))
            self.assertEqual(contexts.bind_run(None,'run','encounter','version')['generation_id'],'generation')

    def test_maintenance_notice_blocks_fact_contract_and_preserves_original_contract(self):
        notice='病历结构已更新，用药整理正在重建。本次先按病历原文查找。'
        for material in (snapshot('record.medications'),snapshot()):
            write=self.bind_stack(material)
            with patch.object(contexts.facts,'facts_enabled',return_value=False),patch.object(contexts.facts,'current_selection',return_value=dict(
                    generation=None,reason='stale_structure',maintenance_status='pending',notice=notice)):
                if material['_material_plan_snapshot']['plan']['blocks'][0]['block']=='record.medications':
                    with self.assertRaises(HTTPException) as error:contexts.bind_run(None,'run','encounter','version')
                    self.assertEqual(error.exception.detail,dict(code=contexts.FACTS_PAUSED,message=notice));write.assert_not_called()
                else:
                    context=contexts.bind_run(None,'run','encounter','version')
                    self.assertIsNone(context['generation_id']);self.assertEqual(context['facts_availability']['notice'],notice)

    def test_published_generation_keeps_default_binding(self):
        write=self.bind_stack({},generation=dict(generation_id='generation',structure_id='structure'))
        context=contexts.bind_run(None,'run','encounter','version')
        self.assertEqual(context['generation_id'],'generation')
        self.assertEqual(context['structure_id'],'structure')
        write.assert_called_once()

    def test_original_only_plan_freezes_an_existing_published_generation(self):
        write=self.bind_stack(snapshot(),generation=dict(generation_id='generation',structure_id='structure'))
        context=contexts.bind_run(None,'run','encounter','version')
        self.assertEqual(context['generation_id'],'generation')
        self.assertEqual(context['structure_id'],'structure')
        write.assert_called_once()

    def test_original_only_plan_opens_all_read_tools(self):
        from app.services.material_blocks.skill_input import READ_TOOLS, read_tools
        def version(block='record.original_pages', contract='skill_loop_v1', ledger='not_applicable'):
            plan=snapshot(block,contract)['_material_plan_snapshot']['plan']
            return {'skill_config_json':{'record_reading_contract':contract,'material_plan':{**plan,'ledger_mode':ledger}}}
        self.assertEqual(read_tools(version()),READ_TOOLS)
        for fact_reader in (version('record.basics'),version(ledger='medication_entries'),version(contract='bound_document_v1'),
                            version('record.future'),{'skill_config_json':{'record_reading_contract':'skill_loop_v1'}}):
            with self.subTest(plan=fact_reader):
                self.assertEqual(read_tools(fact_reader),READ_TOOLS)

    def test_original_only_still_rejects_incomplete_or_inconsistent_directory(self):
        for directory in (
            dict(items=[],document_structure={'status':'pending'}),
            dict(structure_id='structure',items=[dict(document_id='other:0')],document_structure={'status':'complete'}),
        ):
            with self.subTest(status=directory['document_structure']['status']):
                write=self.bind_stack(snapshot(),directory=directory)
                with self.assertRaises(HTTPException):
                    contexts.bind_run(None,'run','encounter','version')
                write.assert_not_called()

    def test_original_only_binding_cannot_silently_use_medication_tool(self):
        self.bind_stack(snapshot())
        context=contexts.bind_run(None,'run','encounter','version')
        with patch.object(medications,'get_conn') as connection:
            with self.assertRaises(HTTPException) as caught:
                medications.load_list(context)
            self.assertEqual(caught.exception.detail,'PATIENT_RECORD_MEDICATION_SNAPSHOT_UNAVAILABLE')
            connection.assert_not_called()

    def test_actual_original_only_adapter_prepares_without_classification_or_medication_reads(self):
        from tests.unit.test_record_skill_input import RecordSkillInputTests
        harness=RecordSkillInputTests()
        harness.setUp();self.addCleanup(harness.doCleanups)
        harness.context['generation_id']=None
        frozen=snapshot()
        plan=frozen['_material_plan_snapshot']['plan']
        plan['blocks'][0]['params']={'pages':[1]}
        self.assertFalse(self.required(frozen))
        reader=harness.make(plan)
        self.assertTrue(reader.preparation.navigation_pages)
        self.assertFalse(harness.calls)
        payload,message=harness.sent_tool(reader,'patient_record_read_original',{'page_no':1})
        self.assertTrue(payload['items'])
        reader.input_sent([message])
        self.assertTrue(reader.delivery.ranges)
        self.assertTrue(harness.calls)
        self.assertTrue(all(name=='patient_record_read_original' for name,_ in harness.calls))

    def test_original_unreadable_and_missing_parse_keep_facts_not_ready(self):
        for code in ('PATIENT_RECORD_NOT_READABLE','PATIENT_RECORD_PARSE_NOT_FOUND'):
            write = self.bind_stack(snapshot())
            with patch.object(contexts,'authorized_version',side_effect=HTTPException(409,code)):
                with self.assertRaises(HTTPException) as error:
                    contexts.bind_run(None,'run','encounter','version')
            self.assertEqual(error.exception.detail['code'],contexts.FACTS_NOT_READY)
            write.assert_not_called()

    def test_original_plan_pins_generation_and_does_not_follow_new_publication(self):
        from tests.unit.test_patient_record_run_context import RunContextTests
        fixture = RunContextTests()
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        fixture.host['skill_version_snapshot_json'] = json.dumps(snapshot())
        bound = fixture.bind()
        self.assertEqual(bound['generation_id'],'g1')
        with patch.object(contexts.facts,'current_for_run',side_effect=AssertionError('must remain frozen')):
            qa,_,_ = contexts.new_qa_context(None,'run')
            current,_,_ = contexts.start_run_context(None,'run',qa['qa_run_id'])
        self.assertEqual(current['generation_id'],'g1')
