"""Offline publication and launch regressions. No DB, services or model calls."""
import json
from collections import defaultdict
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from app.services import patient_record_processing as processing
from app.services import patient_record_pages as pages
from app.services import patient_record_run_context as contexts
from app.services import patient_record_facts_storage as facts
from app.services import patient_record_access as access
from app.services import patient_record_qa_evidence as evidence
from app.services import patient_record_versions as versions


def page_result():
    geometry = pages.Geometry(100, 100, 100, 100, 0, [], [], [], [], [])
    text = '原文\x00内容\n换行\t制表\x01保留'
    page = pages.PageResult(1, 'hash', geometry, selected_text=text, ocr_raw=text,
                            selected_source='ocr', raw_response_hash=pages._hash(text))
    page.blocks = [pages.Block('b', 'text', 0, text, None, None, 'ocr', {'text': text})]
    page.tables = [pages.Table('t', 'ocr', None, {'html': '<table>原\x00文</table>'})]
    return page


class PublicationTests(unittest.TestCase):
    def test_nul_publication_page_units_facts_and_citations_share_text(self):
        page = page_result()
        result = pages.DocumentResult('hash', 1, [page], {page.raw_response_hash: {'payload': page.ocr_raw}})
        state = dict(status='running', retry_count=0, artifact_path=None, artifact_sha256=None)
        run = dict(parse_run_id='p', source_document_id='d', source_file_sha256='hash')
        stored = []; page_row = dict(parse_run_id='p', page_no=1, attempts=1, updated_at='now')
        def fetch(conn, sql, args):
            if 'patient_record_parse_batches' in sql: return defaultdict(lambda: 'claim', pages_json='[1]')
            if 'document_parse_pages' in sql: return state
            return run
        def execute(conn, sql, args):
            if 'INSERT INTO document_content_units' in sql:
                # Model the actual PostgreSQL text/jsonb constraint, including JSON escapes.
                self.assertTrue(all('\x00' not in a and '\\u0000' not in a for a in args if isinstance(a, str)))
                keys = ('parse_run_id','unit_id','page_no','order_index','unit_type','full_text',
                        'table_ref_json','coordinates_json','quality_json','usage_restrictions_json','source_json','content_json')
                stored.append(dict(zip(keys, args)))
            elif 'UPDATE document_parse_pages SET status=' in sql:
                keys = ('status','recognition_method','quality_grade','quality_signals_json','quality_reasons_json',
                        'geometry_json','artifact_path','artifact_sha256','raw_response_path','raw_response_hash','raw_response_sha256','failure_reason')
                page_row.update(zip(keys, args[:12]))
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            connection = MagicMock(); connection.__enter__.return_value = connection
            stack.enter_context(patch.object(processing, 'get_conn', return_value=connection))
            stack.enter_context(patch.object(processing, 'fetch_one', side_effect=fetch))
            stack.enter_context(patch.object(processing, 'execute', side_effect=execute))
            stack.enter_context(patch.object(processing, 'parse_run_dir', return_value=Path(directory)))
            stack.enter_context(patch.object(processing, '_refresh_run'))
            self.assertTrue(processing.publish_batch(defaultdict(lambda: 'claim', batch_id='b', parse_run_id='p'), result))
            expected = page.selected_text.replace('\x00', '')
            transcript = json.loads(Path(page_row['artifact_path']).read_text())
            self.assertEqual(transcript['selected_text'], expected)
            self.assertEqual(stored[0]['full_text'], expected)
            self.assertIn('\x00', json.loads(Path(page_row['raw_response_path']).read_text())['payload'])
            self.assertIn('\x00', page.selected_text)  # Parser/raw data never mutated.
            self.assertEqual(processing.file_hash(page_row['artifact_path']), page_row['artifact_sha256'])
            stack.enter_context(patch.object(access, 'fetch_one', return_value=page_row))
            stack.enter_context(patch.object(access, 'fetch_all', return_value=stored))
            view = access.page_content(None, dict(version_id='v', status='active'), run, 1)
            self.assertEqual(view['units'][0]['full_text'], expected)
            stack.enter_context(patch.object(facts.structures, 'read_artifact', return_value={'failed_pages':[]}))
            stack.enter_context(patch.object(processing, 'page_rows', return_value=[page_row]))
            stack.enter_context(patch.object(facts, 'fetch_all', return_value=stored))
            material = facts.load_input(None, dict(version_id='v'), dict(parse_run_id='p', structure_id='s', result_json='{"items":[]}'))
            self.assertEqual(material['units'][0]['full_text'], expected)
            context = dict(qa_run_id='q', user_id='u', document_id='d', encounter_id='e', version_id='v', parse_run_id='p')
            stack.enter_context(patch.object(evidence, 'execute'))
            receipt = evidence.register(None, context, 'call', unit_id=stored[0]['unit_id'], page_no=1,
                representation='full_text', start=0, end=len(expected), text=view['units'][0]['full_text'], quality='fixture', citation_eligible=True)
            receipt['returned'] = True
            self.assertTrue(evidence.valid_subset(receipt, {'excerpt':expected}, qa_run_id='q', user_id='u'))
            self.assertFalse(evidence.valid_subset(receipt, {'excerpt':page.selected_text}, qa_run_id='q', user_id='u'))

    def test_native_raw_artifact_remains_original(self):
        page = page_result(); page.raw_response_hash = None
        page.text_layer_raw = page.selected_text; page.blocks[0].source = 'text_layer'
        cleaned = processing.storage_page(page)
        self.assertNotIn('\x00', cleaned.text_layer_raw)
        self.assertIn('\x00', page.text_layer_raw)
        self.assertIn('\x01', cleaned.selected_text)

    def test_publish_write_failure_retries_then_fails_without_running_pages(self):
        for count in range(processing.MAX_RETRIES + 1):
            with self.subTest(retry=count), ExitStack() as stack:
                job = defaultdict(lambda: 'claim', batch_id='b', parse_run_id='p', pages_json='[1]')
                conn = MagicMock(); conn.__enter__.return_value = conn
                stack.enter_context(patch.object(processing, 'get_conn', return_value=conn))
                stack.enter_context(patch.object(processing, 'claim_batch', return_value=job))
                stack.enter_context(patch.object(processing, 'fetch_one', side_effect=lambda c,sql,p:
                    {'source_file_sha256':'hash'} if 'SELECT f.*' in sql else
                    {'retry_count':count} if 'SELECT retry_count' in sql else job))
                stack.enter_context(patch.object(processing, 'processing_policy', return_value={}))
                stack.enter_context(patch.object(processing, 'require_local_path', return_value='file'))
                stack.enter_context(patch.object(processing, 'file_hash', return_value='hash'))
                stack.enter_context(patch.object(processing, 'parse_batch', return_value=object()))
                publish = stack.enter_context(patch.object(processing, 'publish_batch', side_effect=RuntimeError('private provider detail')))
                writes = stack.enter_context(patch.object(processing, 'execute'))
                retry = stack.enter_context(patch.object(processing, '_new_batch'))
                refresh = stack.enter_context(patch.object(processing, '_refresh_run'))
                processing.process_batch('b')
                publish.assert_called_once()
                update = next(c.args[2] for c in writes.call_args_list if 'UPDATE document_parse_pages' in c.args[1])
                self.assertEqual(update[0], 'retry_pending' if count < processing.MAX_RETRIES else 'failed')
                self.assertIn('RuntimeError', update[1]); self.assertNotIn('private', update[1])
                self.assertEqual(update[2], int(count < processing.MAX_RETRIES))
                self.assertEqual(retry.call_count, int(count < processing.MAX_RETRIES))
                self.assertTrue(any("status='done'" in c.args[1] for c in writes.call_args_list))
                refresh.assert_called_once_with(conn, 'p')

    def test_lost_claim_is_not_failed_by_stale_worker(self):
        conn = MagicMock(); conn.__enter__.return_value = conn
        job = defaultdict(lambda: 'claim', batch_id='b', parse_run_id='p', pages_json='[1]')
        with patch.object(processing,'claim_batch',return_value=job), patch.object(processing,'get_conn',return_value=conn), \
             patch.object(processing,'fetch_one',side_effect=[{}, {}, None]), \
             patch.object(processing,'processing_policy',side_effect=OSError()), patch.object(processing,'execute') as writes:
            processing.process_batch('b')
            writes.assert_not_called()


class ReadinessTests(unittest.TestCase):
    def test_generation_must_match_selected_completed_structure(self):
        g=dict(version_id='v',parse_run_id='p',status='published')
        for structure, generation, ready in [
            (None, None, False), ({'status':'pending','structure_id':'s'}, {**g,'structure_id':'s'}, False),
            ({'status':'complete','structure_id':'s2'}, {**g,'structure_id':'s'}, False),
            ({'status':'complete','structure_id':'s'}, {**g,'structure_id':'s','generation_id':'g'}, True),
        ]:
            # The selected generation is read through the version's current pointer;
            # a generation on a superseded structure yields no usable facts.
            def rows(conn, sql, params=(), generation=generation):
                if 'encounter_fact_generations' in sql: return generation
                if "status='superseded'" in sql: return {'structure_id':'s'}
                return None
            with self.subTest(ready=ready), patch.object(facts,'fetch_one',side_effect=rows), \
                 patch.object(facts.maintenance,'view',return_value={}), \
                 patch.object(facts.structures,'readable_row',return_value=structure):
                self.assertEqual(bool(facts.current_for_run(None, {'version_id':'v','current_fact_generation_id':'g'}, {'parse_run_id':'p'})), ready)

    def test_bind_rejects_unready_before_context_insert(self):
        for generation, directory in [(None, {}), ({'generation_id':'g','structure_id':'s'}, {'items':[],'document_structure':{'status':'pending'}}),
                                     ({'generation_id':'g','structure_id':'s'}, {'items':[{'document_id':'other:0'}],'document_structure':{'status':'complete'}})]:
            with self.subTest(generation=bool(generation)), ExitStack() as stack:
                stack.enter_context(patch.object(contexts,'host_user',return_value=MagicMock(user_id='u')))
                stack.enter_context(patch.object(contexts,'authorized_version',return_value=({},{})))
                stack.enter_context(patch.object(facts,'current_selection',return_value={'generation':generation}))
                stack.enter_context(patch.object(contexts,'fetch_one',return_value={'skill_version_snapshot_json':'{}'}))
                stack.enter_context(patch.object(contexts.structures,'directory',return_value=directory))
                insert = stack.enter_context(patch.object(contexts,'execute'))
                with self.assertRaises(HTTPException) as error: contexts.bind_run(None,'r','e','v')
                self.assertEqual(error.exception.status_code,409)
                self.assertEqual(error.exception.detail,{'code':contexts.FACTS_NOT_READY,'message':contexts.FACTS_NOT_READY_MESSAGE})
                insert.assert_not_called()

    def test_batch_readiness_rejection_is_not_swallowed_as_an_item_error(self):
        from app.services import batch_check_service as batch
        from app.services import general_workflow_v2_service as workflow
        from app.services import workflow_v2_encounter_input as inputs
        from app.services import patient_record_publish_service as publish
        definition={'nodes':[{'id':'check_records','config':{'body':{'nodes':[{'config':{'input_mapping':{}}}]}}}]}
        frozen=dict(skill_id='s',skill_version_id='sv',content_hash='hash')
        parent=dict(user_id='u',skill_version_id='wrapper')
        rejection=HTTPException(409,{'code':contexts.FACTS_NOT_READY,'message':contexts.FACTS_NOT_READY_MESSAGE})
        with ExitStack() as stack:
            stack.enter_context(patch.object(batch,'fixed_batch_child',return_value=frozen))
            stack.enter_context(patch.object(batch,'fetch_one',side_effect=[parent,{'skill_id':'s'},{'is_published':1}]))
            stack.enter_context(patch.object(workflow,'coerce_workflow_v2_start_inputs',return_value={}))
            stack.enter_context(patch.object(workflow,'workflow_v2_hashes',return_value={}))
            stack.enter_context(patch.object(inputs,'resource_start_inputs',return_value={'encounters':[{'encounter_id':'e','version_id':'v'}]}))
            stack.enter_context(patch.object(publish,'version_fingerprint',return_value='hash'))
            stack.enter_context(patch.object(batch,'child_wait_budget',return_value=10))
            stack.enter_context(patch.object(batch,'batch_concurrency',return_value=1))
            stack.enter_context(patch.object(batch.launch,'eligible_child',return_value={}))
            stack.enter_context(patch.object(contexts,'fetch_one',return_value=dict(user_id='u',role='member',is_active=True)))
            stack.enter_context(patch.object(access,'encounter',return_value=dict(encounter_id='e')))
            stack.enter_context(patch.object(access,'version',return_value=dict(encounter_id='e',status='active')))
            stack.enter_context(patch.object(versions,'resolve',side_effect=lambda conn, identity: identity))
            stack.enter_context(patch.object(batch.launch,'create_child',side_effect=rejection))
            insert=stack.enter_context(patch.object(batch.store,'insert'))
            with self.assertRaises(HTTPException) as error:
                batch.freeze_batch_if_eligible(MagicMock(),'r',definition,{},user_id='u')
            self.assertIs(error.exception,rejection)
            insert.assert_not_called()

    def test_unreadable_launch_has_same_readiness_error(self):
        with patch.object(contexts,'host_user'), patch.object(contexts,'authorized_version',side_effect=HTTPException(409,'PATIENT_RECORD_NOT_READABLE')):
            with self.assertRaises(HTTPException) as error: contexts.bind_run(None,'r','e','v')
            self.assertEqual(error.exception.detail['code'],contexts.FACTS_NOT_READY)

    def test_version_projection_uses_published_generation_even_during_refresh(self):
        for kind in ('pdf','mda_medcase'):
            with self.subTest(source=kind), patch.object(processing,'bound_run',return_value={'parse_status':'success'}), \
                 patch.object(processing,'progress',return_value={'facts':{'status':'pending'},'document_structure':{'status':'complete'},
                 'total_pages':1,'processed_pages':1,'success_pages':1,'failed_pages':0,'pending_pages':0}), \
                 patch.object(facts,'current_for_run',return_value={'generation_id':'g'}):
                view = versions.processing_view(None, {'source_kind':kind})
                self.assertTrue(view['classification']['has_published'])
                self.assertEqual(view['classification']['status'],'pending')
