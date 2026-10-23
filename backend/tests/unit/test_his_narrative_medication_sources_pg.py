"""Published full HIS generations through the real isolated PG consumers."""
from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
from unittest.mock import patch

from tests.unit import test_his_snapshot_runtime_pg as runtime
from tests.unit import test_his_snapshot_facts_pg as facts_pg
from tests.unit.test_his_narrative_medication_sources import narrative, model
from tests.support.his_facts import detail, CATALOG
from app.services import patient_record_facts_storage as store
from app.services import patient_record_medication_tool as med
from app.services import patient_record_run_context as contexts
from app.services import patient_record_sourceqa_index as index
from app.services import patient_record_sourceqa_service as sourceqa
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_result_contract as reports
from app.services.patient_record_medication_service import load_medication_snapshot, medication_list_for_scope
from app.services.material_blocks.transaction import material_connection_scope
from app.services.material_blocks.assembly import DeliverySet, Preparation, assemble
from app.services.material_blocks.run_budget import RunBudget
from app.services.material_blocks.registry import BLOCKS
from app.services.tool_runtime.patient_record_tool_catalog import execute_general_tool


class NarrativeMedicationSourcesPG(runtime.RuntimePG):
    scope = facts_pg.HisFactsPGTests.scope

    def full_record(self):
        with patch.object(store, 'get_conn', self.connection):
            _, version, old_id = self.create(detail('a'), narrative())
            self.drain(old_id)
            with self.connection() as c:
                full_id = store.organize_narrative(c, version)['generation_id']
            with patch.object(store, 'call_model', side_effect=model):
                generation = self.drain(full_id)
        self.assertNotEqual(old_id, full_id)
        return version, generation

    def test_published_full_summary_frozen_readonly_list_and_literal_replay(self):
        v, g = self.full_record()
        with self.connection() as c:
            c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            c.execute('SET LOCAL default_transaction_read_only=on')
            scope = self.scope(v, g)
            result = medication_list_for_scope(c, scope, CATALOG)
            snapshot = load_medication_snapshot(c, scope)
        self.assertEqual(len(snapshot['facts']), 2)
        self.assertEqual(result['total'], 2)
        self.assertEqual(result['projection_version'], 'mda-medication-treatment/v2')
        narrative_item = next(i for i in result['items'] if i['source_role'] == 'narrative_mention')
        for refs in narrative_item['field_sources'].values():
            for s in refs:
                loc = s['locator']
                unit = next(u for u in snapshot['units'] if u['unit_id'] == loc['unit_id'])
                row = next(d for d in snapshot['details'] if d['id'] == loc['detail_id'])
                self.assertEqual(unit['full_text'][loc['start']:loc['end']],
                                 row['data_content'][loc['detail_start']:loc['detail_end']])
        response = self.client().get('/api/v1/patient-records/versions/' + v['version_id'] + '/facts/summary')
        self.assertEqual(response.status_code, 200)
        summary = response.json()['data']
        self.assertEqual(summary['narrative_status'], 'complete')
        self.assertEqual(summary['dimensions']['medication_order']['count'], 2)
        self.assertEqual(summary['medications']['total'], 2)

    def test_full_run_context_sourceqa_and_check_item_materials_keep_original_scope(self):
        from app.services.tool_runtime.bound_document_input import BoundDocumentInput
        from app.services.tool_runtime.registry import RuntimeToolSet, ToolDispatchResult
        from app.services.tool_runtime.bound_record_reader import BoundRecordReader
        from app.services.tool_loop_budget import ToolLoopBudget
        from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
        from tests.unit.test_patient_record_material_blocks import INPUT
        from app.services.check_items_contract import declaration
        from tests.unit.test_check_items_contract import version
        from app.services.structured_table_result_service import TableRowAccumulator

        v, g = self.full_record()
        run, context = self.bound(v, v['encounter_id'])
        self.assertEqual(context['generation_id'], g['generation_id'])
        self.assertEqual(context['source_metadata']['processing_mode'], 'full')
        with self.connection() as c, material_connection_scope(c), patch.object(med, 'get_conn', self.connection), \
                patch.object(med, 'catalog_from_text', return_value=CATALOG):
            self.assertEqual(contexts.start_run_context(c, run)[0], context)
            dispatch = lambda name, args: execute_general_tool(c, run, name, args)
            all_meds = dispatch('patient_record_medication_list', dict(detail=True))
            self.assertEqual(all_meds['total'], 1)
            references = dispatch('patient_record_medication_list', dict(partition='narrative_mention', detail=True))
            self.assertEqual(references['total'], 1)
            self.assertTrue(references['items'][0]['reference_only'])
            delivery = DeliverySet(context)
            prep = Preparation(dispatch, RunBudget(), delivery)
            packets = assemble(prep, BLOCKS['record.medications'], {}, 30000)
            self.assertEqual(len(packets['items']), 1)  # Default material remains orders only.
            self.assertEqual(len(delivery.expected), 1)  # Reference mentions do not gate order checks.
            self.assertTrue(delivery.expected_complete)
            self.assertEqual(packets['reference_summary']['narrative_mention']['count'], 1)

            registry = HostReceiptRegistry(request_id=run, run_id=run, scope=SCOPE_SKILL_KB)
            original = BoundRecordReader(c, SimpleNamespace(run_id=run, user_id=self.owner,
                                                            encounter_context=context), registry)
            def tool_dispatch(name, args):
                if name == 'read_skill_kb_section':
                    return ToolDispatchResult(original.directory(args) if args.get('operation') == 'directory'
                                              else original.read(args))
                return ToolDispatchResult(dispatch(name, args))
            names = ['patient_record_medication_list', 'read_skill_kb_section', 'patient_record_search']
            tools = RuntimeToolSet(schemas=[dict(type='function', function=dict(name=n, parameters=dict(
                type='object', properties={}))) for n in names],
                executors={n:(lambda args, n=n: tool_dispatch(n, args)) for n in names})
            reader = BoundDocumentInput(conn=c, run_id=run, context=context, version=dict(input_schema=INPUT,
                skill_config_json={'record_reading_contract':'bound_document_v1'}), tool_set=tools,
                registry=registry, loop_budget=ToolLoopBudget(SimpleNamespace()), prompt='合成检查', user_input='合成')
            self.assertEqual(len(reader.delivery.expected), 1)
            reader.loop_budget.input_sent(reader.messages())
            self.assertEqual(reader.delivery.navigation_sent, set(reader.delivery.expected))
            skill = version(1)
            accumulator = TableRowAccumulator(run_id=run, registry=registry, item_contract=declaration(skill))
            accumulator.bind_items(reader, 'sv')
            self.assertEqual(len(reader.delivery.expected), 1)
            for s in reader.delivery.sources():
                self.assertIsNone(reports._record_ref(c, run, dict(source_ref=s['source_ref']),
                                                     model_delivery=reader.delivery)[1])

            qa, _, _ = contexts.new_qa_context(c, run)
            chunks = index.page_units(c, context, v, dict(parse_run_id=v['parse_run_id']), None)
            hit = next(h for h in chunks if '乙药' in h['text'])
            answer = sourceqa.public_result(c, qa, dict(body='叙述记录 [S1]', completeness='answered'), {'S1':hit})
            ref = answer['citations'][0]['source_ref']
            self.assertEqual(reports._record_ref(c, run, dict(source_ref=ref))[1], 'ref_not_delivered')
            evidence.mark_returned(c, qa, qa['qa_run_id'], answer)
            citation, reason = reports._record_ref(c, run, dict(source_ref=ref))
            self.assertIsNone(reason)
            self.assertIsNone(citation['page_no'])
            self.assertIn('snapshot/details', citation['original_source_url'])
            self.assertIn('乙药', citation['excerpt'])


for name in dir(runtime.RuntimePG):
    if name.startswith('test_'):
        setattr(NarrativeMedicationSourcesPG, name, None)
