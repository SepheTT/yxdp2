"""Bound-document form composition, coverage and parent delivery; no model calls."""
from tests.support import test_env  # noqa: F401
from tests.support.shape_gate import lift_shape_gate
from copy import deepcopy
from contextlib import ExitStack
from io import BytesIO
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from openpyxl import load_workbook
from app.schemas.authoring_form import AuthoringFormInput, FormDescribeOutput
from app.schemas.authoring_dependencies import InputContractFact
from app.services import authoring_form_assembler as assembler
from app.services import authoring_form_compile_service as compile
from app.services import general_authoring_service as owner
from app.services import document_section_organize as org
from app.services import skill_brief as brief


def catalog():
    return dict(catalog_revision='offline-catalog', entries=[dict(id='input.text', version=1, selectable=True,
        bindings=[dict(id='input-text', availability=dict(available=True), selectable_as=['input_schema.fields'])])],
        nodes=[dict(type='skill', selectable=True)], templates=[], operations=dict(connections=[]))


def form(**extra):
    return AuthoringFormInput(**dict(dict(name='逐段摘录', purpose='整理选定文档', input='使用绑定的文档',
        output='栏目：条目、内容、出处。导出 Excel。', processing='document', basis_file_ids=['file-one']), **extra))


class DocumentFormContracts(unittest.TestCase):
    def setUp(self):
        lift_shape_gate(self)

    def test_shared_pure_candidate_is_equivalent_to_confirmed_brief_builder(self):
        ch = assembler.form_choices(form())
        b = brief.make_brief('栏目：条目、内容、出处', ch, catalog(), resources=[dict(file_id='file-one', role='reference')])
        b['confirmation'] = dict(content_hash=b['content_hash'], brief_revision=b['revision'])
        session = dict(operation='create', object_type='skill', brief=b, resources=[dict(file_id='file-one', role='reference')])
        expected = brief.document_section_candidate(brief.retained_block(b), resources=session['resources'])
        self.assertTrue(brief.build_document_candidate(session) == expected, 'single-section contract differs')
        b['confirmation'] = None
        with self.assertRaisesRegex(ValueError, 'brief_confirmation_required'):
            brief.build_document_candidate(session)

    def test_form_contract_and_analysis_use_bound_documents_and_optional_notes(self):
        f = form()
        candidate = assembler.assemble_form_candidate(f, checks=[], bundle_files=[], resources=[dict(file_id='file-one', role='reference')])
        spec = candidate['skill_spec']
        self.assertEqual(assembler.form_choices(f)['source'], 'bound')
        self.assertEqual([v['key'] for v in assembler.form_input_schema(f)['fields']], ['notes'])
        self.assertFalse(spec['input_schema']['fields'][0]['required'])
        self.assertEqual(spec['tool_runtime_tools'], ['search_skill_kb', 'read_skill_kb_section'])
        self.assertEqual(spec['output_schema']['result_contract']['export_formats'], ['xlsx'])
        self.assertIn(assembler.assemble_body(f), spec['system_prompt'])
        self.assertEqual(InputContractFact(processing_kind='document', status='verified', owner_ref='form').processing_kind, 'document')

    def test_output_columns_are_explicit_and_ambiguity_is_a_prepare_issue(self):
        for output in ['栏目：条目、内容、出处。下载', '列名: 条目, 内容, 出处', '表头：条目｜内容｜出处']:
            self.assertEqual(org.columns_from_text(output), ['条目', '内容', '出处'])
        for output in ['整理成表格', '示例：甲、乙', '栏目：甲、甲', '栏目：甲、乙\n栏目：丙、丁', '栏目：甲、、乙']:
            errors, _, _, candidate = compile.deterministic_form_checks(form(output=output), catalog(),
                [dict(file_id='file-one', role='reference')], bundle=[], asset_errors=[], checks=[])
            self.assertIn('form_document_columns_required', [e['code'] for e in errors])
            self.assertIsNone(candidate)

    def test_missing_documents_and_external_operation_are_clear_issues(self):
        errors, _, _, _ = compile.deterministic_form_checks(form(basis_file_ids=[]), catalog(), [], bundle=[], asset_errors=[], checks=[])
        self.assertIn('form_document_basis_required', [e['code'] for e in errors])
        f = form(operation=dict(connection_id='conn', operation_id='op'))
        errors, _, _, _ = compile.deterministic_form_checks(f, catalog(), [dict(file_id='file-one')], bundle=[], asset_errors=[], checks=[])
        self.assertIn('form_document_operation_unsupported', [e['code'] for e in errors])
        self.assertEqual(assembler.form_choices(f)['source'], 'bound')

    def test_prepare_and_generate_freeze_form_columns_without_a_generation_model(self):
        f = form()
        generation = dict(source_revision=0, source_hash=brief.digest(f.model_dump()), source_form=f.model_dump(),
            assembler_version=assembler.ASSEMBLER_VERSION, session_id='session-one', request_id='request', apply_request_id='apply', base=None)
        row = dict(form_draft_id='form-one', owner_user_id='user', revision=0, state='editing',
                   form_json=f.model_dump(), generation_json=dict(generations=[generation]))
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {'present': 1}
        with ExitStack() as stack:
            for target, value in [
                ('app.services.authoring_form_service._owned', row),
                ('app.services.authoring_form_compile_service.fetch_one', row),
                ('app.services.general_authoring_session_service._brief_catalog', catalog()),
                ('app.services.general_authoring_service._resolve_resources', [dict(file_id='file-one', role='reference')]),
                ('app.services.authoring_form_compile_service.read_assets', ([], [], [])),
                ('app.services.authoring_form_compile_service.freeze_form_assets', ({'frozen': True}, {}, [])),
                ('app.services.authoring_form_compile_service._existing', None),
            ]:
                stack.enter_context(patch(target, return_value=value))
            for target in ['app.services.authoring_form_service.validate_file_references',
                           'app.services.authoring_form_service.cancel_current_analysis',
                           'app.services.authoring_bundle_asset_service.verify_upload_sources',
                           'app.services.authoring_bundle_asset_service._load_baseline',
                           'app.services.authoring_bundle_asset_service.restore_bundle']:
                stack.enter_context(patch(target))
            stack.enter_context(patch.object(compile, '_persist'))
            apply = stack.enter_context(patch.object(compile, '_apply_generation', return_value={'skill_id': 'single', 'version_id': 'v-single'}))
            prepared = compile.prepare_form(conn, form_draft_id='form-one', expected_revision=0, user_id='user')
            self.assertEqual(prepared['issues'], [])
            result = compile.generate_form(conn, form_draft_id='form-one', expected_revision=0, user_id='user',
                prepared_hash=prepared['prepared_hash'], checks_review_hash=prepared['checks_review_hash'], store=MagicMock())
            self.assertEqual(result['version_id'], 'v-single')
            source = apply.call_args.kwargs['source']
            self.assertEqual(source['declared_columns'], ['条目', '内容', '出处'])
            meta = owner._authoring_meta(dict(draft_id='draft-one', request_id='request', object_type='skill', form_source=source))
            self.assertEqual(org.declared_columns({'authoring_meta_json': meta}), source['declared_columns'])

    def test_wrapper_derivation_and_reload_keep_single_section_editable(self):
        child = dict(skill_id='single', version_id='single-v')
        meta = dict(document_batch_intent=dict(columns=['条目']))
        draft = dict(draft_id='draft', request_id='request',
                     form_source=dict(processing='document', form_draft_id='form-one'), resources=[dict(file_id='file-one')])
        conn = MagicMock()
        conn.execute.return_value.fetchone.return_value = {'present': 1}
        with ExitStack() as stack:
            stack.enter_context(patch.object(org, 'fetch_one', side_effect=lambda _, sql, __:
                dict(form_draft_id='form-one', owner_user_id='user') if 'FROM authoring_form_drafts' in sql
                else dict(authoring_meta_json=meta)))
            stack.enter_context(patch.object(org, 'execute'))
            stack.enter_context(patch.object(owner, '_create_skill_record', return_value='parent'))
            freeze = stack.enter_context(patch.object(owner, '_freeze_v2_definition', side_effect=lambda *a, **k: k['definition']))
            stack.enter_context(patch.object(owner, '_v2_version_payload', return_value={}))
            stack.enter_context(patch('app.services.skill_service.create_skill_version', return_value='parent-v'))
            bindings = stack.enter_context(patch.object(owner, '_bind_resources'))
            result = org.materialize_wrapper(conn, child=child, draft=draft, user_id='user', is_admin=False)
            self.assertEqual(result['skill_id'], 'single')
            self.assertEqual(result['document_batch_entry']['skill_id'], 'parent')
            self.assertTrue(org.qualified_definition(freeze.call_args.kwargs['definition']))
            self.assertEqual(bindings.call_args.kwargs['draft']['resources'], draft['resources'])
            self.assertEqual(org.materialize_wrapper(conn, child=child, draft=draft, user_id='user', is_admin=False), result)
        with patch.object(compile, '_existing', return_value=child), patch.object(compile, 'fetch_one', return_value=dict(authoring_meta_json=meta)):
            reloaded = compile._result(None, dict(source_form=dict(processing='document')), user_id='user', is_admin=False)
        self.assertEqual(reloaded['document_batch_entry'], result['document_batch_entry'])
        self.assertEqual(reloaded['version_id'], 'single-v')

    def test_describe_first_can_suggest_document_without_custom_workflow(self):
        from app.services.authoring_form_describe_service import _PROCESSING_OPTIONS, _INSTRUCTION
        self.assertIn('document', [o['key'] for o in _PROCESSING_OPTIONS])
        self.assertIn('document', _INSTRUCTION)
        suggestion = FormDescribeOutput(processing='document', multi_step=False, name='逐段整理')
        self.assertFalse(suggestion.multi_step)


class DocumentCoverageContracts(unittest.TestCase):
    def objects(self):
        return org.split_units([dict(kb_chunk_id='c'+str(i), source_unit_id='u'+str(i), text='条目原文',
            page_no=i*8+1, section_path_json=[], gaps=[]) for i in range(3)], {}, target=1)

    def test_projection_exclusions_are_not_missing_but_real_body_and_tables_are(self):
        raw = [dict(unit_id='mapped', unit_kind='block', page_no=1),
            dict(unit_id='footer', unit_kind='block', role_hint='footer', page_no=9),
            dict(unit_id='body', unit_kind='block', page_no=17),
            dict(unit_id='table', unit_kind='table', page_no=9)]
        missing, excluded = org.original_unit_coverage(raw, [dict(source_ref_json=dict(block_id='mapped'))])
        self.assertEqual([u['unit_id'] for u in missing], ['body', 'table'])
        self.assertEqual([u['unit_id'] for u in excluded], ['footer'])
        objects = self.objects()
        org.attach_original_coverage(objects, missing, excluded)
        self.assertFalse(objects[0]['gaps'])
        self.assertEqual(org.structure_gap_units(objects[2])[0]['page_no'], 17)
        self.assertEqual(org.structure_gap_units(objects[1])[0]['unit_id'], 'table')
        self.assertEqual(objects[1]['excluded_units'][0]['unit_id'], 'footer')

    def test_partial_segments_preserve_parent_success_rows_and_exact_manual_list_in_excel(self):
        objects = self.objects()
        values = []
        for i, item in enumerate(objects):
            rows = [dict(cells={'条目': '条目'+str(i)}, basis=[], status='已核对依据', review_reasons=[])]
            reason = [None, 'boundary_pending', 'structure_gap'][i]
            if i == 2:
                item['gaps'] = ['unmapped_original_units']
                item['unmapped_units'] = [dict(unit_id='missing-body', page_no=17)]
            values.append(dict(item_index=i, status='success', result=dict(child_run_id='child'+str(i),
                table=dict(columns=['条目'], rows=rows, completion=dict(status='partial' if reason else 'complete', reason=reason)))))
        table = org.merge_results(objects, values, frozen_columns=['条目'])
        result = org.finalize_parent(dict(status='success', artifacts=[dict(name='整理结果.xlsx')]), table)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['batch_status'], 'completed_with_failures')
        self.assertEqual(len(table['rows']), 3)
        self.assertEqual([s['section_index'] for s in table['sections'] if s['needs_manual']], [2, 3])
        self.assertEqual([s['reason'] for s in table['sections'] if s['needs_manual']], ['boundary_pending', 'structure_gap'])
        self.assertTrue(result['trace']['evidence_floor']['needs_manual'])
        self.assertNotIn('error_stage', result)
        from app.services.table_review_export_service import structured_workbook_bytes
        book = load_workbook(BytesIO(structured_workbook_bytes(table)))
        self.assertEqual(book['整理结果'].max_row, 4)
        self.assertIn('需人工', book['逐段完成'].cell(3, 4).value)
        self.assertIn('missing-body', book['逐段完成'].cell(4, 6).value)
        self.assertTrue(result['artifacts'])

    def test_boundary_missing_ownership_remains_manual_while_owned_row_is_preserved(self):
        item = self.objects()[0]
        rows = [dict(cells={'条目': '原文'}, status='已核对依据', review_reasons=[],
            basis=[dict(source_ref='s', document_id='doc', quote='条目原文', page_no=1)]),
            dict(cells={'条目': '邻段'}, status='已核对依据', review_reasons=[],
            basis=[dict(source_ref='neighbor', document_id='doc', quote='条目原文', page_no=9)])]
        sources = [dict(source_ref='s', chunk_id='c0', excerpt='条目原文', delivery_window=[0, 4]),
                   dict(source_ref='neighbor', chunk_id='c1', excerpt='条目原文', delivery_window=[0, 4])]
        table, floor = org.finish_section(dict(columns=['条目'], rows=rows), dict(findings=[dict(gap_reasons=[]) for _ in rows]),
            item=item, sources=sources, reading_progress=[dict(primary=True, item_key=item['item_key'], complete=True)])
        self.assertEqual(table['completion']['reason'], 'boundary_pending')
        self.assertEqual([r['status'] for r in table['rows']], ['已核对依据', '需人工'])

    def test_real_execution_failure_is_not_promoted_by_result_projection(self):
        table = org.merge_results(self.objects(), [], frozen_columns=['条目'])
        result = org.finalize_parent(dict(status='failed', error_stage='export_failed'), table)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['error_stage'], 'export_failed')


class DocumentFormRecoveryContracts(unittest.TestCase):
    def test_apply_reads_entry_back_after_session_ack_omits_it(self):
        entry = dict(skill_id='parent', version_id='parent-v', editor_kind='workflow', editor_url='/flow')
        projected = dict(skill_id='single', version_id='single-v', editor_url='/single', document_batch_entry=entry)
        source = dict(processing='document', candidate_hash='hash')
        store = MagicMock()
        store.get_session.return_value = dict(revision=1, form_source=source, current_valid_snapshot={'kept': True})
        session_ack = dict(apply_result=dict(skill_id='single', skill_version_id='single-v', editor_url='/single'))
        with patch.object(compile, 'form_candidate_hash', return_value='hash'), \
             patch.object(compile.sessions, 'apply_session', return_value=session_ack), \
             patch.object(compile, '_result', return_value=projected), patch.object(compile, '_persist') as persist:
            result = compile._apply_generation(None, form_draft_id='form',
                g=dict(session_id='session', base=None, apply_request_id='apply'), source=source, candidate={}, resources=[],
                user_id='user', is_admin=False, store=store)
        self.assertEqual(result['document_batch_entry']['version_id'], 'parent-v')
        self.assertEqual(persist.call_args.kwargs['generation']['apply_result']['skill_id'], 'single')

    def test_preview_pointer_accepts_only_exact_derived_entry(self):
        from app.services import authoring_form_service as forms
        entry = dict(skill_id='parent', version_id='parent-v')
        f = form()
        g = dict(source_revision=0, prepared_hash='prepared')
        row = dict(form_draft_id='form', owner_user_id='user', revision=0, state='applied', schema_version='authoring_form_v1',
            form_json=f.model_dump(), generation_json=dict(generations=[g]))
        from datetime import datetime, timezone
        row.update(created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc))
        conn = MagicMock()
        for skill_id, version_id, allowed in [('parent', 'parent-v', True), ('parent', 'old-v', False), ('single', 'single-v', False)]:
            run = dict(skill_id=skill_id, skill_version_id=version_id)
            with patch.object(forms, 'fetch_one', side_effect=[row, run]), \
                 patch.object(compile, '_result', return_value=dict(skill_id='single', version_id='single-v', document_batch_entry=entry)), \
                 patch('app.services.patient_record_run_access.bound_run_read_access', return_value=(True, None)):
                if allowed:
                    result = forms._attach_preview(conn, row, form=f, run_id='run', user_id='user', expected_revision=0)
                    self.assertEqual(result['generation']['preview_run_id'], 'run')
                else:
                    with self.assertRaisesRegex(forms.AuthoringFormError, 'form_preview_mismatch'):
                        forms._attach_preview(conn, row, form=f, run_id='run', user_id='user', expected_revision=0)

    def test_analysis_reports_document_gaps_in_existing_seven_fields(self):
        from app.services.authoring_form_analysis_service import AuthoringFormAnalysisService
        service = AuthoringFormAnalysisService()
        f = form(basis_file_ids=[], output='整理成表格')
        row = dict(form_draft_id='form', revision=0, form_json=f.model_dump(), generation_json={})
        with patch.object(service, '_files', return_value=[]), \
             patch.object(compile.sessions, '_brief_catalog', return_value=catalog()), \
             patch.object(owner, '_resolve_resources', return_value=[]), \
             patch.object(compile, 'read_assets', return_value=([], [], [])):
            snapshot = service._snapshot(None, row, user_id='user', is_admin=False)[0]
        self.assertEqual(snapshot.processing_kind, 'document')
        self.assertIn('form_document_basis_required', [c.code for c in snapshot.platform_snapshot.checks])


class ReportedRunShapeContracts(unittest.TestCase):
    def test_reported_23_section_94_row_shape_delivers_success_with_two_manual_sections(self):
        # Synthetic reproduction of the reported counts, not captured run evidence.
        objects = org.split_units([dict(kb_chunk_id='chunk-'+str(i), source_unit_id='unit-'+str(i),
            page_no=i+1, text='原文内容', section_path_json=[], gaps=[]) for i in range(23)], {}, target=1)
        values = []
        for i, item in enumerate(objects):
            state = 'complete' if i < 20 else 'no_entries_declared' if i == 20 else 'partial'
            reason = None if i <= 20 else 'boundary_pending' if i == 21 else 'structure_gap'
            count = 4 if i < 20 else 0 if i == 20 else 7
            rows = [dict(cells={'条目': f'{i}-{j}'}, basis=[], status='已核对依据', review_reasons=[]) for j in range(count)]
            if i == 22:
                item['gaps'] = ['unmapped_original_units']
                item['unmapped_units'] = [dict(unit_id='missing-body', page_no=23)]
            values.append(dict(item_index=i, status='success' if i <= 20 else 'pending', result=dict(
                child_run_id='child-'+str(i), table=dict(columns=['条目'], rows=rows,
                    completion=dict(status=state, reason=reason)))))
        table = org.merge_results(objects, values, frozen_columns=['条目'])
        result = org.finalize_parent(dict(status='success'), table)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(table['completion']['status'], 'partial')
        self.assertEqual(len(table['rows']), 94)
        self.assertEqual([s['section_index'] for s in table['sections'] if s['needs_manual']], [22, 23])
        from app.services.table_review_export_service import structured_workbook_bytes
        book = load_workbook(BytesIO(structured_workbook_bytes(table)))
        self.assertEqual(book['整理结果'].max_row, 95)
        self.assertEqual(book['逐段完成'].max_row, 24)


class FrozenResultReadContracts(unittest.TestCase):
    def test_execution_uses_frozen_bytes_and_live_canonical_identity_instead_of_new_split_notes(self):
        frozen = org.split_units([dict(kb_chunk_id='c', source_unit_id='u', page_no=1, text='原文',
            section_path_json=[], gaps=[])], dict(exact=dict(doc_id='doc', active_projection_id='projection'), document_ir_hash='ir', unmapped_units=['footer']))
        current = deepcopy(frozen)
        current[0]['identity']['unmapped_units'] = []
        current[0]['excluded_units'] = [dict(unit_id='footer')]
        current[0]['document_name'] = '原文标题'
        row = dict(user_id='user', skill_id='parent', inputs_json=dict(_document_sections=dict(material_hash=org.digest(frozen))))
        from app.services import workflow_v2_iteration_store as store
        with patch.object(org, 'fetch_one', return_value=row), \
             patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='reviewer')), \
             patch.object(org, 'freeze_document', return_value=current), \
             patch.object(store, 'items', return_value=[dict(frozen_input_json=o) for o in frozen]):
            self.assertEqual(org.execution_access(object(), 'run', 'user'), (True, None))
            current[0]['identity']['exact']['active_projection_id'] = 'other'
            self.assertEqual(org.execution_access(object(), 'run', 'user')[1], 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE')
            current[0]['identity']['exact']['active_projection_id'] = 'projection'
            frozen[0]['primary'][0]['end'] += 1
            self.assertEqual(org.execution_access(object(), 'run', 'user')[1], 'DOCUMENT_SECTION_SOURCE_CHANGED_OR_UNAVAILABLE')
