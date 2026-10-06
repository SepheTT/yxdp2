"""Offline regression coverage for silent PDF page loss."""
import copy
import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import fitz
from app.parsing.page_coverage import pdf_page_states, ir_content_pages
from app.parsing.types import ParseResult
from app.parsing import vlm_ocr_parser as ocr
from app.services import document_parse_orchestrator_service as parser
from app.services import canonical_ingest_service as canonical
from app.services import document_visual_structure_service as visual


def item(idx, text):
    return {"item_id": f"p{idx}", "type": "paragraph", "page_idx": idx,
            "order_index": 0, "bbox": [0, 0, 1000, 1000], "content": {"text": text}}


def structured(texts):
    return {"schema_version": "mineru_structured_content/v1", "pagination_trusted": True,
            "pages": [{"page_idx": idx, "items": [item(idx, text)] if text else []}
                      for idx, text in enumerate(texts)], "tables": []}


class PageCoverageTests(unittest.TestCase):
    def setUp(self):
        settings = patch.object(ocr, 'get_settings', return_value=SimpleNamespace(
            vlm_ocr_enabled=True, vlm_ocr_internal_token='test-only', vlm_ocr_max_pages=100))
        settings.start()
        self.addCleanup(settings.stop)
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'source.pdf'
        with fitz.open() as pdf:
            for text in ['FIRST', 'LOST', '']:
                p = pdf.new_page()
                if text:
                    p.insert_text((72, 72), text)
            pdf.save(self.path)
        self.plan = parser.build_parse_plan(source_path=self.path, requested_strategy='mineru_table_first',
                                            ocr_transmission_authorized=True)

    def parsed(self):
        return ParseResult(text='FIRST', pages=[{'page_no': n + 1, 'text': text, 'source': 'vlm_ocr'}
                for n, text in enumerate(['FIRST', '', ''])], total_pages=3, ocr_pages=1,
                parse_status='success', metadata={'structured_content': structured(['FIRST', '', ''])})

    def execute(self, parsed):
        with patch.object(parser, 'parse_pdf_routed', return_value=parsed):
            return parser.execute_parse_plan(source_path=self.path, plan=self.plan, allow_table_page_degradation=True)

    def test_empty_provider_slot_is_failed_but_true_blank_is_not(self):
        with patch.object(ocr, '_ocr_batch', side_effect=RuntimeError('empty response')) as retry:
            parsed = self.execute(self.parsed())
        self.assertEqual(retry.call_count, 1)
        self.assertEqual(retry.call_args.args[1], [1])
        self.assertEqual(parsed.parse_failed_pages, 1)
        self.assertEqual(parsed.parse_status, 'partial')
        receipt = parsed.metadata['page_coverage']
        self.assertEqual(receipt['missing_page_numbers'], [2])
        self.assertEqual(receipt['pages'][1]['failure_reason'], 'page_content_missing')
        self.assertEqual(receipt['pages'][2]['status'], 'suspected_blank')
        self.assertEqual(receipt['pages'][1]['retry_count'], 1)

    def test_retry_recovers_text_structure_and_original_page_mapping_together(self):
        output = ocr._OcrBatchOutput(['RECOVERED'], structured(['RECOVERED']))
        with patch.object(ocr, '_ocr_batch', return_value=output) as retry:
            parsed = self.execute(self.parsed())
        self.assertEqual(retry.call_count, 1)
        self.assertEqual(parsed.parse_status, 'success')
        self.assertEqual(parsed.parse_failed_pages, 0)
        self.assertEqual(parsed.pages[1]['text'], 'RECOVERED')
        page = parsed.metadata['structured_content']['pages'][1]
        self.assertEqual(page['page_idx'], 1)
        self.assertEqual(page['items'][0]['page_idx'], 1)
        self.assertTrue(page['items'][0]['item_id'].startswith('p2:'))

    def test_text_only_retry_does_not_claim_structured_recovery(self):
        with patch.object(ocr, '_ocr_batch', return_value=ocr._OcrBatchOutput(['RECOVERED'])):
            parsed = self.execute(self.parsed())
        self.assertEqual(parsed.parse_failed_pages, 1)
        self.assertNotIn('RECOVERED', parsed.text)

    def test_pdf_page_omitted_entirely_is_retried_without_page_shift(self):
        sample = self.parsed()
        sample.pages.pop(1)
        sample.metadata['structured_content']['pages'].pop(1)
        with patch.object(ocr, '_ocr_batch', return_value=ocr._OcrBatchOutput(['RECOVERED'], structured(['RECOVERED']))):
            parsed = self.execute(sample)
        self.assertEqual([p['page_no'] for p in parsed.pages], [1, 2, 3])
        self.assertEqual(parsed.parse_failed_pages, 0)

    def test_fast_strategy_never_transmits_for_page_repair(self):
        self.plan = parser.build_parse_plan(source_path=self.path, requested_strategy='fast',
                                            ocr_transmission_authorized=False)
        with patch.object(ocr, '_ocr_batch') as retry:
            parsed = self.execute(self.parsed())
        retry.assert_not_called()
        self.assertEqual(parsed.parse_failed_pages, 1)

    def test_nearly_blank_scan_is_blank_but_nonempty_image_vector_and_annotation_are_not(self):
        scan = Path(self.tmp.name) / 'scans.pdf'
        with fitz.open() as pdf:
            for shade in [255, 250, 80]:
                p = pdf.new_page()
                pix = fitz.Pixmap(fitz.csGRAY, fitz.IRect(0, 0, 20, 20), False)
                pix.clear_with(shade)
                p.insert_image(p.rect, pixmap=pix)
            p = pdf.new_page()
            p.draw_line((72, 72), (80, 72), color=(0.99, 0.99, 0.99), width=0.1)
            p = pdf.new_page()
            p.add_text_annot((72, 72), 'NOTE')
            pdf.save(scan)
        self.assertEqual(list(pdf_page_states(scan).values()),
                         ['blank', 'blank', 'image_or_graphics', 'image_or_graphics', 'image_or_graphics'])

    def test_merged_table_counts_every_physical_fragment(self):
        self.assertEqual(ir_content_pages({'tables': [{'page_no': 1, 'page_numbers': [1, 2, 3]}]}), {1, 2, 3})

    def test_image_content_unit_does_not_require_text(self):
        parsed = self.parsed()
        parsed.metadata['structured_content']['pages'][1]['items'] = [{
            **item(1, ''), 'type': 'image', 'content': {'image_source': 'images/page2.png'}}]
        with patch.object(ocr, '_ocr_batch') as retry:
            receipt = parser.check_pdf_page_coverage(source_path=self.path, result=parsed, plan=self.plan, retry=True)
        retry.assert_not_called()
        self.assertEqual(receipt['missing_page_numbers'], [])

    def test_unconfigured_ocr_records_failure_without_remote_attempt(self):
        with patch.object(ocr, 'get_settings', return_value=SimpleNamespace(vlm_ocr_enabled=False, vlm_ocr_internal_token='')), \
             patch.object(ocr, '_ocr_batch') as retry:
            parsed = self.execute(self.parsed())
        retry.assert_not_called()
        self.assertEqual(parsed.metadata['page_coverage']['missing_page_numbers'], [2])
        self.assertEqual(parsed.metadata['page_coverage']['pages'][1]['retry_count'], 0)

    def test_ocr_page_limit_cannot_be_bypassed_by_coverage_repair(self):
        with patch.object(ocr, 'get_settings', return_value=SimpleNamespace(
                vlm_ocr_enabled=True, vlm_ocr_internal_token='test-only', vlm_ocr_max_pages=1)), \
             patch.object(ocr, '_ocr_batch') as retry:
            parsed = self.execute(self.parsed())
        retry.assert_not_called()
        self.assertEqual(parsed.parse_failed_pages, 1)

    def bundle(self, parsed):
        with patch.object(visual, 'prepare_document_ir_visual_structures',
                          side_effect=lambda *args, **kwargs: (kwargs['document_ir'], None)):
            return canonical._build_ir_bundle(conn=None, source_path=self.path,
                document={'doc_id': 'doc-test', 'source_file_id': 'file-test', 'file_sha256': 'a' * 64},
                parse_run_id='run-test', parsed=parsed, parse_plan=self.plan,
                parse_policy_snapshot={}, created_by='test')

    def test_final_ir_loss_is_warned_even_when_raw_parse_had_content(self):
        parsed = self.parsed()
        parsed.pages[1]['text'] = 'LOST'
        parsed.metadata['structured_content'] = structured(['FIRST', 'LOST', ''])
        from app.services import document_distillation_ir_service as engine
        build = engine.build_document_ir

        def lose(**kwargs):
            ir = build(**kwargs)
            ir['blocks'] = [b for b in ir['blocks'] if b['page_no'] != 2]
            return ir

        with patch.object(engine, 'build_document_ir', side_effect=lose), \
             patch.object(ocr, '_ocr_batch', side_effect=RuntimeError('still lost')) as retry:
            bundle = self.bundle(parsed)
        self.assertEqual(retry.call_count, 1)
        self.assertEqual(parsed.parse_failed_pages, 1)
        self.assertIn('page_content_missing', canonical._document_ir_warning_codes(bundle['document_ir']))
        self.assertEqual(bundle['document_ir']['page_coverage']['missing_page_numbers'], [2])

    def test_post_ir_repair_rebuilds_all_derived_layers(self):
        parsed = self.parsed()
        parsed.pages[1]['text'] = 'LOST'
        parsed.metadata['structured_content'] = structured(['FIRST', 'LOST', ''])
        from app.services import document_distillation_ir_service as engine
        build = engine.build_document_ir
        calls = []

        def lose_once(**kwargs):
            ir = build(**kwargs)
            calls.append(1)
            if len(calls) == 1:
                ir['blocks'] = [b for b in ir['blocks'] if b['page_no'] != 2]
            return ir

        with patch.object(engine, 'build_document_ir', side_effect=lose_once), \
             patch.object(ocr, '_ocr_batch', return_value=ocr._OcrBatchOutput(['RECOVERED'], structured(['RECOVERED']))):
            bundle = self.bundle(parsed)
        self.assertEqual(len(calls), 2)
        self.assertIn(2, ir_content_pages(bundle['document_ir']))
        self.assertEqual(bundle['document_ir']['page_coverage']['missing_page_numbers'], [])
        self.assertIn('RECOVERED', str(bundle['source_packet']))
        self.assertEqual(parsed.parse_failed_pages, 0)

    def test_total_ir_content_loss_is_failed_instead_of_partial_success(self):
        parsed = self.parsed()
        from app.services import document_distillation_ir_service as engine
        build = engine.build_document_ir

        def lose_all(**kwargs):
            ir = build(**kwargs)
            ir['blocks'] = []
            return ir

        with patch.object(engine, 'build_document_ir', side_effect=lose_all), \
             patch.object(ocr, '_ocr_batch', side_effect=RuntimeError('all lost')):
            bundle = self.bundle(parsed)
        self.assertEqual(parsed.parse_status, 'failed')
        self.assertEqual(parsed.parse_failed_pages, 2)
        self.assertEqual(bundle['document_ir']['page_coverage']['missing_page_numbers'], [1, 2])

    def test_failed_page_receipt_is_persisted(self):
        with patch.object(ocr, '_ocr_batch', side_effect=RuntimeError('still lost')):
            parsed = self.execute(self.parsed())
        with patch.object(parser, 'execute') as write:
            parser.persist_page_coverage(None, parse_run_id='run-test', receipt=parsed.metadata['page_coverage'])
        failure = write.call_args_list[1].args
        self.assertIn('document_parse_pages', failure[1])
        self.assertEqual(failure[2][:6], ('run-test', 2, 'failed', 'page_content_missing', 2, 1))

    def test_legacy_alignment_quarantine_is_detected_after_filtering(self):
        # Historical root cause: provider has the whole table, but v14 removes
        # its physical page on native-text alignment disagreement.
        sample = self.parsed()
        table = {'item_id': 't2', 'type': 'table', 'page_idx': 1, 'order_index': 0,
                 'bbox': [0, 0, 1000, 1000], 'content': {'html': '<table><tr><td>DIFFERENT</td></tr></table>'}}
        sample.pages[1]['text'] = 'DIFFERENT'
        sample.metadata['structured_content']['pages'][1]['items'] = [copy.deepcopy(table)]
        sample.metadata['structured_content']['tables'] = [table]
        self.plan['parser_contract_version'] = 'kb_parser/v14'
        self.plan['parse_plan_hash'] = parser.canonical_hash({k: v for k, v in self.plan.items() if k != 'parse_plan_hash'})
        with patch.object(ocr, '_ocr_batch', side_effect=RuntimeError('no recovery')):
            parsed = self.execute(sample)
            bundle = self.bundle(parsed)
        self.assertEqual(parsed.metadata['table_page_safety']['excluded_page_numbers'], [2])
        self.assertEqual(bundle['document_ir']['page_coverage']['missing_page_numbers'], [2])
        self.assertEqual(parsed.parse_failed_pages, 1)

    def test_current_admission_keeps_source_bound_table_despite_native_text_difference(self):
        sample = self.parsed()
        table = {'item_id': 't2', 'type': 'table', 'page_idx': 1, 'order_index': 0,
                 'bbox': [0, 0, 1000, 1000], 'content': {'html': '<table><tr><td>DIFFERENT</td></tr></table>'}}
        sample.pages[1]['text'] = 'DIFFERENT'
        sample.metadata['structured_content']['pages'][1]['items'] = [copy.deepcopy(table)]
        sample.metadata['structured_content']['tables'] = [table]
        parsed = self.execute(sample)
        bundle = self.bundle(parsed)
        self.assertIn(2, ir_content_pages(bundle['document_ir']))
        self.assertEqual(parsed.parse_failed_pages, 0)
        self.assertNotIn('table_page_safety', parsed.metadata)


class PageCoverageAuditTests(unittest.TestCase):
    def test_audit_reports_blank_missing_and_cross_page_table_without_body(self):
        script = Path(__file__).resolve().parents[3] / 'scripts/dev/kb_page_coverage_audit.py'
        spec = importlib.util.spec_from_file_location('coverage_audit', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / 'source.pdf'
            with fitz.open() as pdf:
                for text in ['FIRST', 'MERGED_TABLE', '', 'LOST']:
                    page = pdf.new_page()
                    if text:
                        page.insert_text((72, 72), text)
                pdf.save(path)

            class Cursor:
                def __init__(self, rows): self.rows = rows
                def fetchall(self): return self.rows
                def __iter__(self): return iter(self.rows)

            class Conn:
                def execute(self, query, params=()):
                    if 'FROM kb_documents' in query:
                        return Cursor([{'doc_id': 'd', 'active_parse_run_id': 'r', 'total_pages': 4,
                                        'stored_path': str(path), 'storage_backend': 'local'}])
                    if 'FROM kb_chunks' in query: return Cursor([{'page_no': 1}, {'page_no': 2}])
                    if 'FROM document_blocks' in query: return Cursor([{'page_no': 1}])
                    if 'FROM document_tables' in query:
                        return Cursor([{'page_no': 1, 'page_numbers_json': '[1,2]'}])
                    return Cursor([])

            rows = list(module.audit(Conn()))
            self.assertEqual(rows[0]['missing_pages'], [
                {'page_no': 3, 'classification': 'true_blank', 'source_state': 'blank',
                 'has_ir_units': False, 'has_chunks': False},
                {'page_no': 4, 'classification': 'suspected_page_loss', 'source_state': 'text',
                 'has_ir_units': False, 'has_chunks': False}])
            self.assertNotIn('LOST', str(rows))
            self.assertNotIn(str(path), str(rows))

    def test_real_test_database_page_failure_upsert(self):
        import os
        import psycopg
        from psycopg.rows import dict_row
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row) as conn:
            conn.execute('CREATE TEMP TABLE document_parse_pages (LIKE public.document_parse_pages INCLUDING ALL)')
            # TEMP LIKE excludes foreign keys, retaining the production column
            # types, checks, defaults and primary key without a production run.
            from app.parsing.page_coverage import coverage_receipt
            receipt = coverage_receipt({1: 'text', 2: 'blank'}, set())
            receipt['pages'][0]['retry_count'] = 1
            parser.persist_page_coverage(conn, parse_run_id='audit-test-run', receipt=receipt)
            row = conn.execute('SELECT * FROM document_parse_pages WHERE page_no=1').fetchone()
            self.assertEqual((row['status'], row['failure_reason'], row['attempts'], row['retry_count']),
                             ('failed', 'page_content_missing', 2, 1))
            recovered = coverage_receipt({1: 'text', 2: 'blank'}, {1}, previous=receipt)
            parser.persist_page_coverage(conn, parse_run_id='audit-test-run', receipt=recovered)
            row = conn.execute('SELECT * FROM document_parse_pages WHERE page_no=1').fetchone()
            self.assertEqual((row['status'], row['failure_reason'], row['retry_count']), ('success', None, 1))


if __name__ == '__main__':
    unittest.main()
