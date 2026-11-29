"""Synthetic package evidence on ordinary Chat only; no live DB/model/data."""
from copy import deepcopy
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
from tests.support.model_targets import exact_target
import unittest
from unittest.mock import MagicMock, patch

from scripts.labels.build_label_package import build
from backend.tests.unit import test_check_runner_label_package as package_fixture
from app.services import label_library, source_qa_service as qa
from app.services.source_qa_contract import digest, parse_answer, validate_frozen, display_result


class LabelQaSourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        records = [package_fixture.PackageTest.record(self, '1', '甲药片', '通过'),
                   package_fixture.PackageTest.record(self, '2', '乙药注射液', '通过')]
        records[1]['主表']['剂型'] = '注射液'
        records[1]['分类路径'] = []
        for record in records:
            record['主表']['儿童用药'] = '儿童用药合成原文，需保留全部条件。'
        self.source = self.root / 'synthetic.json'
        self.source.write_text(json.dumps({'说明书': records}, ensure_ascii=False))
        self.out = self.root / 'package'
        build(self.source, self.out, package_version='test-v1')
        env = patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(self.out),
            'CHECK_RUNNER_LABEL_PACKAGE': '', 'LABEL_LIBRARY_QA_ENABLED': '1'})
        env.start(); self.addCleanup(env.stop)
        self.addCleanup(self.close_packages)

    def close_packages(self):
        for package in list(label_library._packages.values()):
            if package._cache_key[0].is_relative_to(self.root):
                package.close()

    def service(self):
        from app.services import label_qa_source_service
        return label_qa_source_service

    def frozen(self, question='甲药片和乙药注射液能一起用吗', scope=None, context=None):
        with patch('app.services.agent_controlled_excerpt_contract_service.build_composable_qfo_contract',
                   return_value={'document_context': context or {}}), patch.object(qa, 'fetch_all', return_value=[]), \
             patch.object(qa, '_freeze_ocr_coverage', return_value=[]):
            return qa.accept_context(None, session={'session_id': 's'}, actor='u',
                is_admin=False, question=question, scope=scope or {})

    def read(self, frozen=None, delivered=()):
        with patch('app.services.label_qa_source_service.fetch_all', return_value=[]):
            return self.service().read_sources(None, frozen=frozen or self.frozen(), delivered_units=delivered)

    def test_single_double_no_name_and_absent_drug(self):
        for question, count in [('甲药片的儿童用药？', 1), ('甲药片和乙药注射液一起用？', 2),
                                ('如何阅读资料？', 0), ('丁药片怎么吃？', 0)]:
            with self.subTest(question=question):
                units, trace = self.read(self.frozen(question))
                self.assertEqual(len(units), count)
                self.assertEqual(trace['delivered_count'], count)
                self.assertGreaterEqual(trace['candidate_count'], trace['admitted_count'])
                for unit in units:
                    self.assertEqual(unit['source_type'], 'label_package')
                    self.assertIsNone(unit['page_no'])
                    self.assertNotIn('parse_run_id', unit)

    def test_automatic_package_scope(self):
        for scope, included in [({}, True), ({'doc_ids': ['d']}, False),
                ({'collection_ids': ['c']}, False)]:
            units, _ = self.read(self.frozen(scope=scope))
            self.assertEqual(bool(units), included, scope)
        for context in [{'scope_kind': 'fixed_document'}, {'scope_kind': 'explicit_comparison'},
                        {'delivery_requirement': {'target_document_ids': ['d']}}]:
            self.assertFalse(self.read(self.frozen(context=context))[0], context)

    def test_freeze_binds_version_and_never_acquires_new_sources(self):
        frozen = self.frozen()
        validate_frozen(frozen)
        self.assertEqual(frozen['package_source']['package_version'], 'test-v1')
        self.assertEqual(frozen['package_source']['sqlite_sha256'],
                         hashlib.sha256((self.out / 'labels.sqlite').read_bytes()).hexdigest())
        old = deepcopy(frozen); old.pop('package_source'); old.pop('hash'); old['hash'] = digest(old)
        self.assertEqual(self.read(old)[0], [])
        manifest = self.out / 'manifest.json'
        data = json.loads(manifest.read_text()); data['package_version'] = 'test-v2'
        manifest.write_text(json.dumps(data))
        self.assertEqual(self.read(frozen)[0], [])
        self.assertNotEqual(self.frozen()['hash'], frozen['hash'])

    def test_disabled_missing_and_corrupt_package_degrade_with_reason(self):
        for changes, reason in [({'LABEL_LIBRARY_QA_ENABLED': '0'}, 'disabled'),
                ({'LABEL_LIBRARY_PACKAGE': ''}, 'package_not_installed')]:
            with patch.dict(os.environ, changes):
                frozen = self.frozen()
                units, trace = self.read(frozen)
                self.assertEqual(units, [])
                self.assertIn(reason, trace['reason_codes'])
        (self.out / 'labels.sqlite').write_bytes((self.out / 'labels.sqlite').read_bytes() + b'changed')
        frozen = self.frozen()
        self.assertIn('label_package_hash_mismatch', self.read(frozen)[1]['reason_codes'])

    def test_selected_hospital_determines_qa_supplement_and_publication_revalidation(self):
        frozen = self.frozen('甲药片怎么吃')
        from app.services import document_identity_extractor as identity
        from tests.unit.test_document_ocr_partial_evidence import receipt
        for case, section, approval, excluded in [
                ('完整本院', '用法用量', 'H00000001', False),
                ('普通缺章', '注意事项', 'H00000001', False),
                ('受损同号', '用法用量', '国药准字H00000001', True),
                ('受损异号', '用法用量', 'H00000002', True)]:
            row = dict(doc_id='d', doc_type='drug_label', active_parse_run_id='p', active_retrieval_projection_id='r',
                _active_ocr_quality=receipt() if excluded else None,
                identity_card_json={'product': {'generic_name': '甲药片', 'approval_number': approval}})
            unit = dict(doc_id='d', text='本院实际交付原文', section_path=[section], parse_run_id='p', projection_id='r')
            affected = [dict(section_name=section, excluded_page_numbers=[2], fragments=[{'chunk_id': 'h'}])]
            with self.subTest(case=case), patch.object(self.service(), 'fetch_all', return_value=[row]), \
                    patch('app.services.material_blocks.label_catalog.qualifies', return_value=None), \
                    patch.object(identity, 'live_sections', return_value=affected):
                units, trace = self.service().read_sources(None, frozen=frozen, delivered_units=[unit])
                self.assertEqual(bool(units), case == '受损同号')
                self.assertEqual(bool(trace.get('ocr_notices')), excluded)
                if units:
                    self.assertTrue(all(u['source_metadata']['match_level'] == 'approval' for u in units))
                    sources = {}
                    qa.admit_units(frozen, sources, units)
                    qa.revalidate(None, frozen, sources)
                    bad = deepcopy(sources)
                    bad['S1']['source_metadata']['query_approval_number'] = 'H00000002'
                    with self.assertRaises(ValueError):
                        qa.revalidate(None, frozen, bad)

    def test_unconfirmed_hospital_pairs_only_same_drug_and_keeps_package_evidence(self):
        from app.services.source_qa_model_view import compact_payload, VERSION as VIEW_VERSION
        frozen = self.frozen()
        baseline, _ = self.read(frozen)
        hospital = dict(doc_id='hospital-1', doc_title='甲药片本院资料', text='本院实际交付原文',
                        section_path=['药物相互作用'])
        for reason, card_field in [('label_unconfirmed', 'identity_card_draft_json'),
                                   ('label_source_changed', 'identity_card_json')]:
            row = dict(doc_id='hospital-1', doc_type='drug_label',
                       **{card_field: {'product': {'generic_name': '甲药片'}}})
            with self.subTest(reason=reason), \
                    patch('app.services.label_qa_source_service.fetch_all', return_value=[row]), \
                    patch('app.services.material_blocks.label_catalog.qualifies', return_value=reason):
                units, trace = self.service().read_sources(None, frozen=frozen,
                    delivered_units=[hospital, hospital])
            paired, untouched = units
            pairing = dict(drug_name='甲药片', hospital_doc_id='hospital-1',
                           hospital_title=hospital['doc_title'], reason_code=reason)
            self.assertEqual(trace['hospital_pairings'], [pairing])
            self.assertEqual(paired['source_metadata']['hospital_pairings'], [pairing])
            self.assertEqual(paired['source_metadata']['version_label'], '说明书数据包版本')
            self.assertEqual(paired['doc_title'], baseline[0]['doc_title'] + '（说明书数据包版本）')
            self.assertEqual(paired['text'], baseline[0]['text'])
            self.assertEqual(paired['evidence_text_hash'], baseline[0]['evidence_text_hash'])
            self.assertEqual(untouched, baseline[1])
            self.assertNotIn('hospital_confirmed_source_delivered', trace['reason_codes'])
            sources = {}
            qa.admit_units(frozen, sources, units)
            qa.revalidate(None, frozen, sources)
            projected = compact_payload({'sources': qa.model_sources(sources, frozen['version']), 'reading_scope': {}},
                                        version=VIEW_VERSION)['sources'][0]
            self.assertEqual(projected['source_metadata']['hospital_pairings'][0]['hospital_title'], hospital['doc_title'])
            guidance = projected['source_metadata']['answer_guidance']
            for wording in ['本院上传版本', '说明书数据包版本', '分别引用各自原文',
                            '以本院版本为准并说明差异', '本院这份说明书尚未确认身份，请到资料库确认']:
                self.assertIn(wording, guidance)
            public = display_result(version=frozen['version'], turn_id='t',
                result={'status': 'success', 'source_ids': ['S1']}, sources=sources, frozen=frozen)
            self.assertEqual(public['sources']['S1']['title'], paired['doc_title'])
            for field, value in [('doc_title', '伪造标题'), ('text', '伪造原文')]:
                changed = {**paired, field: value}
                with self.assertRaises(ValueError):
                    self.service().revalidate_source(changed, snapshot=frozen['package_source'], actor='u')
            changed = deepcopy(paired)
            changed['source_metadata']['answer_guidance'] = '以数据包为准'
            with self.assertRaises(ValueError):
                self.service().revalidate_source(changed, snapshot=frozen['package_source'], actor='u')

    def test_no_matching_delivered_hospital_keeps_package_units_unchanged(self):
        frozen = self.frozen('甲药片怎么吃')
        baseline, baseline_trace = self.read(frozen)
        self.assertEqual(baseline_trace['hospital_pairings'], [])
        row = dict(doc_id='hospital-1', doc_type='drug_label',
                   identity_card_json={'product': {'generic_name': '甲药片'}})
        unit = dict(doc_id='hospital-1', text='本院原文', section_path=['用法用量'])
        for changes, delivered in [({}, []), ({}, [{**unit, 'text': ''}]),
                ({'identity_card_json': {'product': {'generic_name': '乙药注射液'}}}, [unit]),
                ({'doc_type': 'other'}, [unit]),
                ({'identity_card_json': None}, [unit])]:
            with self.subTest(changes=changes, delivered=delivered), \
                    patch('app.services.label_qa_source_service.fetch_all', return_value=[{**row, **changes}]), \
                    patch('app.services.material_blocks.label_catalog.qualifies', return_value='label_unconfirmed'):
                units, trace = self.service().read_sources(None, frozen=frozen, delivered_units=delivered)
            self.assertEqual(units, baseline)
            self.assertEqual(trace['hospital_pairings'], [])

    def test_issue_model_projection_and_unknown_citation(self):
        frozen = self.frozen('甲药片儿童用药')
        units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        qa.revalidate(None, frozen, sources)
        projected = qa.model_sources(sources, frozen['version'])
        self.assertEqual(projected[0]['citation'], 'S1')
        self.assertEqual(projected[0]['text'], units[0]['text'])
        self.assertIn('test-v1', json.dumps(projected, ensure_ascii=False))
        raw = json.dumps(dict(kind='answer', body='合成回答[S99]', completeness='answered'))
        with self.assertRaisesRegex(ValueError, 'unknown_citation'):
            parse_answer(raw, sources, transport_complete=True)
        public = display_result(version=frozen['version'], turn_id='t',
            result={'status': 'success', 'source_ids': ['S1']}, sources=sources, frozen=frozen)
        self.assertEqual(public['sources']['S1']['source_type'], 'label_package')
        self.assertNotIn('text', public['sources']['S1'])

    def test_revalidation_rejects_text_identity_title_and_package_change(self):
        frozen = self.frozen('甲药片儿童用药'); units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        for field, value in [('text', 'changed'), ('evidence_text_hash', '0'*64),
                ('doc_title', '伪造标题'), ('page_no', 1), ('candidate_id', 'unit:forged')]:
            changed = deepcopy(sources); changed['S1'][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                qa.revalidate(None, frozen, changed)
        changed = deepcopy(sources)
        changed['S1']['source_metadata']['section'] = '禁忌'
        with self.assertRaises(ValueError): qa.revalidate(None, frozen, changed)
        with patch.dict(os.environ, {'LABEL_LIBRARY_QA_ENABLED': '0'}):
            with self.assertRaisesRegex(ValueError, 'permission_denied'):
                qa.revalidate(None, frozen, sources)
        manifest = self.out / 'manifest.json'
        data = json.loads(manifest.read_text()); data['package_version'] = 'test-v2'
        manifest.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, 'package_changed'):
            qa.revalidate(None, frozen, sources)

    def test_warm_cache_detects_sqlite_tampering(self):
        frozen = self.frozen(); units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        database = self.out / 'labels.sqlite'
        database.write_bytes(database.read_bytes() + b'tampered')
        with self.assertRaises(ValueError): qa.revalidate(None, frozen, sources)

    def test_unhashed_wal_cannot_supply_package_evidence(self):
        database = self.out / 'labels.sqlite'
        writer = sqlite3.connect(database)
        self.addCleanup(writer.close)
        writer.execute('PRAGMA journal_mode=WAL')
        writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        manifest = self.out / 'manifest.json'; data = json.loads(manifest.read_text())
        data['sqlite_sha256'] = hashlib.sha256(database.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(data))
        writer.execute("UPDATE sections SET text='未经过包哈希校验的内容' WHERE section='儿童用药'")
        writer.commit()
        self.assertEqual(hashlib.sha256(database.read_bytes()).hexdigest(), data['sqlite_sha256'])
        units, _ = self.read(self.frozen('甲药片儿童用药'))
        self.assertEqual(units[0]['text'], '儿童用药合成原文，需保留全部条件。')

    def test_second_named_drug_still_gets_text_when_first_label_is_long(self):
        records = json.loads(self.source.read_text())['说明书']
        records[0]['主表']['药物相互作用'] = '甲' * 9000
        records[1]['主表']['药物相互作用'] = '乙药合用说明'
        source = self.root / 'long.json'; source.write_text(json.dumps({'说明书': records}, ensure_ascii=False))
        out = self.root / 'long-package'; build(source, out, package_version='test-v2')
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(out)}):
            units, trace = self.read(self.frozen('甲药片和乙药注射液能一起用吗'))
        self.assertIn('乙药合用说明', [u['text'] for u in units])
        self.assertLessEqual(sum(len(u['text']) for u in units), 6000)
        self.assertTrue(all(' · 第 ' not in u['paragraph_id'] or u['paragraph_id'].endswith(('条', '条（节选）')) for u in units))

    def test_same_label_reached_by_name_and_ingredient_keeps_strongest_level(self):
        service = self.service()
        with patch.object(service, 'normalize_query_drug_terms', return_value=['甲药']):
            package = service.label_library.load()
            self.assertEqual(service.recognize_names('甲药片儿童怎么用', package), ['甲药片'])
        # A salt name differs from its ingredient name, so the ingredient reaches the same label one level weaker.
        records = json.loads(self.source.read_text())['说明书']
        records[0]['主表']['通用名称'] = '甲药钙片'
        source = self.root / 'salt.json'; source.write_text(json.dumps({'说明书': records}, ensure_ascii=False))
        out = self.root / 'salt-package'; build(source, out, package_version='test-salt')
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(out)}), \
             patch.object(service, 'recognize_names', return_value=['甲药钙片', '甲药']):
            units, _ = self.read(self.frozen('甲药钙片儿童怎么用'))
        self.assertTrue(units)
        self.assertEqual({u['source_metadata']['match_level'] for u in units}, {'name'})

    def test_section_that_defers_elsewhere_brings_the_referenced_section(self):
        records = json.loads(self.source.read_text())['说明书']
        records[0]['主表']['儿童用药'] = '请参见【用法用量】。'
        records[0]['主表']['用法用量'] = '每日十毫升合成说明'
        records[0]['章节条目'] = []
        source = self.root / 'xref.json'; source.write_text(json.dumps({'说明书': records}, ensure_ascii=False))
        out = self.root / 'xref-package'; build(source, out, package_version='test-xref')
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(out)}):
            frozen = self.frozen('甲药片儿童用药要注意什么')
            units, _ = self.read(frozen)
            texts = [u['text'] for u in units]
            self.assertIn('每日十毫升合成说明', texts)
            for unit in units:  # the referenced section survives the same re-validation
                self.service().revalidate_source(unit, snapshot=frozen['package_source'], actor='u')
        from app.services import label_library
        self.assertIn('用法用量', label_library.qa_sections('甲药儿童怎么用'))
        self.assertEqual(label_library.section_references('详见【注意事项】，并参见【用法用量】'), ['注意事项', '用法用量'])

    def test_recognizer_fragments_overlapping_library_names_or_led_by_conjunctions_are_ignored(self):
        from app.retrieval.linearrag.medical_ner import MedicalEntity
        service = self.service()
        package = service.label_library.load()
        question = '甲药片和乙药注射液能一起用吗'
        hits = [MedicalEntity(text='片和', type='DRUG', start=2, end=4),       # overlaps 甲药片
                MedicalEntity(text='和乙', type='DRUG', start=3, end=5),       # conjunction-led fragment
                MedicalEntity(text='丙药', type='DRUG', start=13, end=15)]     # its own place: kept
        seen = []
        with patch.object(service, 'extract_entities', return_value=hits), \
             patch.object(service, 'normalize_query_drug_terms', side_effect=lambda entities: seen.extend(e.text for e in entities) or [e.text for e in entities]):
            names = service.recognize_names(question, package)
        self.assertEqual(seen, ['丙药'])
        self.assertEqual(names, ['甲药片', '乙药注射液', '丙药'])

    def test_maximum_sections_drugs_and_chars(self):
        units, trace = self.read(self.frozen('甲药片和乙药注射液的剂量、儿童、禁忌、相互作用'))
        self.assertLessEqual(sum(len(u['text']) for u in units), 6000)
        for label in {u['source_metadata']['label_id'] for u in units}:
            self.assertLessEqual(len({u['source_metadata']['section'] for u in units
                if u['source_metadata']['label_id'] == label}), 2)
        self.assertIn('read_chars', trace)

    def test_package_path_new_name_and_legacy_fallback(self):
        package = label_library.load()
        self.assertIsNotNone(package)
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': '', 'CHECK_RUNNER_LABEL_PACKAGE': str(self.out)}):
            self.assertIs(label_library.load(), package)

    def test_named_document_scope_does_not_expand(self):
        frozen = self.frozen(context={'delivery_requirement': {'target_document_ids': ['d']}})
        self.assertEqual(self.read(frozen)[0], [])

    def test_frozen_unavailable_package_stays_unavailable_after_install(self):
        with patch.dict(os.environ, {'LABEL_LIBRARY_QA_ENABLED': '0'}):
            frozen = self.frozen()
        self.assertEqual(self.read(frozen)[0], [])

    def test_cross_turn_and_forged_source_type_rejected(self):
        frozen = self.frozen(); units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        changed = deepcopy(frozen); changed['question'] += '？'; changed.pop('hash'); changed['hash'] = digest(changed)
        with self.assertRaisesRegex(ValueError, 'issued_identity_changed'):
            qa.revalidate(None, changed, sources)
        changed_sources = deepcopy(sources); changed_sources['S1']['source_type'] = 'paragraph'
        with self.assertRaisesRegex(ValueError, 'outside_frozen_scope'):
            qa.revalidate(None, frozen, changed_sources)

    def test_source_expansion_and_history_preserve_only_public_metadata(self):
        from app.api.v1 import chat
        from app.services.chat_message_adapter import core_to_ui_messages
        from fastapi import HTTPException
        frozen = self.frozen('甲药片儿童用药'); units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        state = {'sources': sources, 'result': {'source_ids': ['S1']}}
        turn = {'chat_session_id': 's', 'dispatch_context_json': {'source_qa_execution': state}}
        with patch.object(chat, 'get_conn', return_value=MagicMock()), \
                patch.object(chat, '_require_session_owner'), patch.object(qa, 'load_turn', return_value=(turn, frozen)):
            expanded = chat.api_source_qa_source('s', 't', 'S1', current_user=SimpleNamespace(user_id='u'))
            self.assertEqual(expanded['text'], sources['S1']['text'])
            self.assertIsNone(expanded['page'])
            self.assertEqual(expanded['package_version'], 'test-v1')
            with self.assertRaises(HTTPException) as caught:
                chat.api_source_qa_source('s', 't', 'S99', current_user=SimpleNamespace(user_id='u'))
            self.assertEqual(caught.exception.status_code, 404)
            manifest = self.out / 'manifest.json'; data = json.loads(manifest.read_text())
            data['package_version'] = 'test-v2'; manifest.write_text(json.dumps(data))
            with self.assertRaises(HTTPException) as caught:
                chat.api_source_qa_source('s', 't', 'S1', current_user=SimpleNamespace(user_id='u'))
            self.assertEqual((caught.exception.status_code, caught.exception.detail), (409, 'label_source_package_changed'))
        public = display_result(version=frozen['version'], turn_id='t',
            result={'status': 'success', 'source_ids': ['S1']}, sources=sources)
        history = core_to_ui_messages([{'message_id': 'm', 'role': 'assistant', 'message_type': 'text',
            'content': '合成回答[S1]', 'artifact_json': json.dumps({'source_qa': public})}])[0]['sourceQa']
        self.assertEqual(history['sources']['S1']['package_version'], 'test-v1')
        self.assertNotIn(sources['S1']['text'], json.dumps(history, ensure_ascii=False))

    def test_full_execution_with_only_package_and_no_kb(self):
        frozen = self.frozen('甲药片儿童用药')
        checkpoints, published = {}, []
        def checkpoint(*args, **kwargs):
            checkpoints.update(kwargs)
        def finish(*args, **kwargs):
            answer = args[2]
            if answer:
                qa.revalidate(None, frozen, checkpoints['sources'])
            published.append((answer, kwargs))
        async def stream(*args, **kwargs):
            self.assertEqual(kwargs['tools'], None)
            payload = json.loads(kwargs['messages'][1]['content'])
            self.assertEqual(payload['sources'][0]['source_type'], 'label_package')
            self.assertFalse(payload['can_lookup'])
            yield SimpleNamespace(type='text', data=json.dumps(
                {'kind': 'answer', 'body': '合成回答[S1]', 'completeness': 'answered'}))
            yield SimpleNamespace(type='terminal_receipt', data={'stop_reason': 'stop'})
        target = exact_target(model_name='qwen3.8-27b', qwen36_thinking_mode='off',
            api_base='https://example.invalid', task_name='default_agent_turn_v1', resolved=None)
        with patch.object(qa, 'get_conn', return_value=MagicMock()), patch.object(qa, 'retrieve') as retrieve, \
                patch('app.llm.chat_stream.stream_chat_completion_to_target', side_effect=stream):
            result = asyncio.run(qa._execute_source_qa(frozen, turn_id='t', token='token', runtime_run_id='r',
                checkpoint_fn=checkpoint, finish_fn=finish, resolve_target=lambda **kw: target))
        self.assertEqual(result, {'completed': True})
        retrieve.assert_not_called()
        self.assertEqual(published[0][0]['source_ids'], ['S1'])
        self.assertEqual(checkpoints['budget']['consumed_bytes'], 0)
        self.assertEqual(checkpoints['budget']['action_count'], 0)

    def test_input_capacity_keeps_all_existing_kb_evidence(self):
        from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
        frozen = self.frozen('甲药片儿童用药')
        sources = {}; qa.admit_units(frozen, sources, [unit(1, '合成知识库原文')])
        saved = deepcopy(sources)
        frozen['max_input_bytes'] = qa.generation_messages(frozen, sources, [], None, False)[1] + 8192
        traces = []
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
                patch('app.services.label_qa_source_service.fetch_all', return_value=[]):
            trace = qa.read_package_sources(frozen, sources, traces)
        self.assertEqual(sources, saved)
        self.assertEqual(trace['model_delivered_count'], 0)
        self.assertIn('model_input_capacity_exceeded', trace['reason_codes'])

    def test_real_confirmed_hospital_card_and_generic_name_mismatch(self):
        from app.services.document_identity_extractor import snapshot
        row = dict(doc_id='d', source_file_id='f', file_sha256='bytes', doc_type='drug_label', source_version_state='current',
            default_retrieval_excluded=False, identity_card_state='confirmed')
        row['identity_card_json'] = {'product': {'generic_name': '甲药片'}, 'source_snapshot': snapshot(row)}
        frozen = self.frozen('甲药片儿童用药')
        unit = {'doc_id': 'd', 'text': '已读的合成原文', 'section_path': ['儿童用药']}
        with patch('app.services.label_qa_source_service.fetch_all', return_value=[row]):
            self.assertFalse(self.service().read_sources(None, frozen=frozen, delivered_units=[unit])[0])
            row['identity_card_json']['product']['generic_name'] = '乙药注射液'
            self.assertTrue(self.service().read_sources(None, frozen=frozen, delivered_units=[unit])[0])
            row['identity_card_json']['product']['generic_name'] = '甲药注射液'
            self.assertTrue(self.service().read_sources(None, frozen=frozen, delivered_units=[unit])[0])

    def test_delivered_confirmed_generic_name_takes_precedence_over_coarse_form(self):
        from app.services.document_identity_extractor import snapshot
        name = '阿莫西林分散片'
        record = package_fixture.PackageTest.record(self, '3', name, '通过')
        record['批准文号列表'][0].update(批准文号='国药准字H20000493', 原文='国药准字H20000493')
        self.source.write_text(json.dumps({'说明书': [record]}, ensure_ascii=False))
        out = self.root / 'dispersible'
        build(self.source, out, package_version='test-dispersible')
        row = dict(doc_id='d', source_file_id='f', file_sha256='bytes', doc_type='drug_label',
                   source_version_state='current', default_retrieval_excluded=False, identity_card_state='confirmed')
        row['identity_card_json'] = dict(product=dict(generic_name=name, dosage_form='片',
            approval_number='国药准字H20083475'), source_snapshot=snapshot(row))
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(out)}):
            frozen = self.frozen('阿莫西林分散片怎么吃')
            self.assertTrue(self.read(frozen)[0])
            package = label_library.load()
            for section in ('用法用量', '注意事项'):
                unit = dict(doc_id='d', text='已交付的本院合成原文', section_path=[section])
                with self.subTest(section=section), patch.object(self.service(), 'fetch_all', return_value=[row]), \
                        patch.object(package, 'find', wraps=package.find) as find:
                    units, trace = self.service().read_sources(None, frozen=frozen, delivered_units=[unit])
                    find.assert_not_called()
                    self.assertEqual(units, [])
                    self.assertIn('hospital_confirmed_source_delivered', trace['reason_codes'])

    def test_long_text_is_limited_and_exact_delivered_prefix_revalidated(self):
        source = json.loads(self.source.read_text())
        source['说明书'][0]['主表']['儿童用药'] = '合成正文' * 2000
        self.source.write_text(json.dumps(source, ensure_ascii=False))
        out = self.root / 'long'; build(self.source, out, package_version='test-long')
        with patch.dict(os.environ, {'LABEL_LIBRARY_PACKAGE': str(out)}):
            frozen = self.frozen('甲药片儿童用药'); units, trace = self.read(frozen)
            self.assertEqual(trace['read_chars'], 6000)
            self.assertEqual(len(units[0]['text']), 6000)
            self.assertIn('节选', units[0]['paragraph_id'])
            sources = {}; qa.admit_units(frozen, sources, units)
            qa.revalidate(None, frozen, sources)

    def test_package_units_never_enter_kb_supplement_reader(self):
        from app.services.document_source_reading_service import ReadingBudget
        frozen = self.frozen(); units, _ = self.read(frozen)
        with patch.object(qa, '_retrieve', return_value=([], {})) as retrieve:
            qa.retrieve(frozen, '补查', ReadingBudget(), time.monotonic()+10, lambda: None,
                        units, supplement=True)
        self.assertEqual(retrieve.call_args.args[5], [])

    def test_package_source_is_not_presented_as_ocr(self):
        from app.services.source_qa_contract import source_recognition_notice
        units, _ = self.read(self.frozen('甲药片儿童用药'))
        self.assertEqual(source_recognition_notice({'S1': units[0]}, ['S1']), '')

    def test_finish_revalidates_before_atomic_message_publication(self):
        frozen = self.frozen('甲药片儿童用药'); units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, units)
        context = {'runtime_run_id': 'r', 'source_qa': frozen, 'source_qa_execution': {
            'token': 'worker', 'deadline_epoch': time.time()+60, 'sources': sources, 'traces': []}}
        turn = {'state': 'running', 'dispatch_context_json': context, 'chat_session_id': 's',
                'client_message_id': 'c', 'runtime_session_id': 'rs'}
        owner = {'user_id': 'u', 'runtime_lifecycle_state': 'open'}
        answer = {'body': '合成回答[S1]', 'source_ids': ['S1'], 'completeness': 'answered'}
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
                patch.object(qa, 'fetch_one', side_effect=[turn, owner]), patch.object(qa, 'execute'), \
                patch('app.services.agent_runtime_chat_adapter._insert_message') as insert:
            qa.finish('t', 'worker', answer)
            self.assertEqual(insert.call_count, 2)
            artifact = json.loads(insert.call_args.kwargs['artifact_json'])['source_qa']
            self.assertEqual(artifact['sources']['S1']['package_version'], 'test-v1')
            self.assertEqual(artifact['status'], 'success')
        sources['S1']['text'] += '伪造正文'
        with patch.object(qa, 'get_conn', return_value=MagicMock()), \
                patch.object(qa, 'fetch_one', return_value=turn), patch.object(qa, 'execute'), \
                patch('app.services.agent_runtime_chat_adapter._insert_message') as insert:
            with self.assertRaisesRegex(ValueError, 'text_changed'):
                qa.finish('t', 'worker', answer)
            insert.assert_not_called()

    def test_mixed_sources_keep_kb_validator_and_source_numbers(self):
        from backend.tests.unit.test_source_qa_supplement_input_capacity import unit
        with patch('app.services.document_source_quote_publication_service.controlled_scope_documents',
                   return_value=[{'source_document_id': 'd'}]):
            frozen = self.frozen('甲药片儿童用药', context={'documents': [{'source_document_id': 'd'}]})
        units, _ = self.read(frozen)
        sources = {}; qa.admit_units(frozen, sources, [unit(1, '合成知识库原文')])
        kb = deepcopy(sources['S1'])
        qa.admit_units(frozen, sources, units)
        with patch('app.services.document_source_reading_service.revalidate_selected_query_units') as verify:
            qa.revalidate(None, frozen, sources)
        verify.assert_called_once()
        self.assertEqual(verify.call_args.kwargs['selected_candidates'], [kb])
        self.assertEqual(sources['S1'], kb)
        self.assertEqual([u['citation'] for u in qa.model_sources(sources, frozen['version'])], ['S1', 'S2'])


if __name__ == '__main__':
    unittest.main()
