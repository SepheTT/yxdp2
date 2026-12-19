"""Round 4: indistinguishable delivery, exact server replay and ledger trace."""
import copy
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import psycopg
from psycopg.rows import dict_row

from app.services import document_retrieval_projection_service as projection
from app.services import text_supplement_service as service
from app.services.document_evidence_status_service import block_snapshot, validate_snapshot
from app.services.document_source_limited_explanation_service import model_evidence_unit_view
from app.services.document_ir_repository_service import persist_document_ir
from app.services.document_retrieval_projection_repository_service import persist_retrieval_projection
from app.services.document_retrieval_gateway import _hydrate_structural_refs
from app.services.text_supplement_contract import (
    apply_operations, canonical_hash, MANIFEST_KEY, retrieval_source_boundary, sha256_uri,
    SupplementError, units_for_page, inside_context_hash,
)
from backend.tests.unit.test_document_rag_vnext_builders import _document_ir, _annotation
from backend.tests.unit.test_text_supplement import operation


def prepared():
    base = _document_ir()
    base.update(source_file_sha256='f' * 64, mineru_content_policy='mineru_source_bound/v1')
    for b in base['blocks']:
        b.update(bbox=[10, 10, 100, 30], bbox_space='mineru_normalized_1000',
                 source_fragment_coverage_status='complete', source_boundary_status='ocr_accepted',
                 source_ref={'source_type': 'mineru_document_block'}, source_item_id='item-' + b['block_id'],
                 locator=f'page:1;item:{b["page_order_index"]};bbox:10.0,10.0,100.0,30.0')
        b['source_boundary_receipt'] = {
            'contract_version': 'mineru_source_bound/v1', 'status': 'ocr_accepted', 'reason': 'mineru_source_bound',
            'page_no': 1, 'bbox': b['bbox'], 'bbox_space': 'mineru_normalized_1000',
            'source_file_sha256': base['source_file_sha256'], 'parser_text_hash': sha256_uri(b['text']),
            'source_item_id': b['source_item_id'], 'source_page_count': 1, 'verifier_engine': None,
            'source_fragment_coverage_status': 'complete', 'quality_issues': ['text_layer_unmappable'],
        }
    units = {u['unit_id']: u for u in units_for_page(base, 1)}
    full = operation(text='原件中的独立文字。')
    full.update(operation_id='draft1:1', draft_id='draft1', anchor={
        'relation': 'after', 'anchor_unit_id': 'b1', 'anchor_hash': units['b1']['block_hash'],
        'next_unit_id': 'h11', 'next_unit_hash': units['h11']['block_hash'], 'sequence': 0,
    })
    mixed = operation(text='新字')
    mixed.update(operation_id='draft2:1', draft_id='draft2', anchor={
        'relation': 'inside', 'anchor_unit_id': 'b2', 'anchor_hash': units['b2']['block_hash'],
        'offset': 3, 'context_hash': inside_context_hash(units['b2']['text'], 3), 'sequence': 0,
    })
    for op in (full, mixed):
        op['confirmation_receipt'].update(revision=1, payload_hash='payload-' + op['draft_id'],
            draft_id=op['draft_id'], render_id='private-image', confirmed_by={'display_name': 'PRIVATE_NAME'})
        op['confirmation_receipt']['receipt_hash'] = canonical_hash(op['confirmation_receipt'])
    fixed = apply_operations(base, [full, mixed])
    # IR identity belongs to canonical materialization; the fixture freezes it here.
    fixed['ir_hash'] = canonical_hash({k: v for k, v in fixed.items() if k != 'ir_hash'})
    annotation = _annotation(fixed)
    proj = projection.build_document_retrieval_projection_v3(fixed, annotation,
        source_document_id='doc-1', parse_run_id='prun-1', projection_id='proj-1',
        embedding_identity={'model': 'fixture', 'revision': 'r', 'dimension': 8})
    return fixed, annotation, proj


def shape(value):
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return 'list'
    return type(value).__name__


def assert_clean(test, value):
    text = json.dumps(value, ensure_ascii=False)
    for word in ('receipt_hash', 'repair_ref', 'text_supplement', 'text-supplement', 'confirmed_text',
                 'confirmation_receipt', 'source_proof', '"segments"', 'tsb_', 'PRIVATE_', 'draft1', 'draft2'):
        test.assertNotIn(word, text)


class UniformBodyTests(unittest.TestCase):
    def test_same_document_normal_full_and_mixed_shapes_through_host_and_model(self):
        ir, annotation, proj = prepared()
        projection.validate_document_retrieval_projection_v3(proj, document_ir=ir, structure_annotation=annotation)
        new = next(b['block_id'] for b in ir['blocks'] if b.get('text_supplement_segments')
                   and b['block_id'] not in {'b2'})
        chunks = [next(c for c in proj['chunks'] if c['source_ref'].get('block_id') == key)
                  for key in ('b1', new, 'b2')]
        refs, statuses, models = [], [], []
        for i, chunk in enumerate(chunks):
            ref = json.loads(json.dumps(chunk['source_ref']))  # persisted JSON form
            status = block_snapshot(chunk, ref['source_boundary_receipt'])
            unit = dict(unit_ref=f'r{i}', document_ref='doc', text=chunk['evidence_text'],
                        source_type='paragraph', evidence_recognition=status)
            validate_snapshot(status, dict(chunk_id=chunk['chunk_id'], content_hash=chunk['evidence_text_hash']),
                dict(document_id='doc-1', parse_run_id='prun-1', projection_id='proj-1'))
            self.assertIsInstance(ref['locator'], str)
            self.assertTrue(all(type(x) is float for x in ref['bbox']))
            self.assertTrue(all(type(x) is float for x in ref['source_boundary_receipt']['bbox']))
            self.assertTrue(all(type(x) is str for x in ref['source_boundary_receipt']['quality_issues']))
            item_id = {'b1': 'item-b1', 'b2': 'item-b2'}.get(ref['block_id'])
            if item_id:
                self.assertEqual(ref.pop('source_item_id'), item_id)
                self.assertEqual(ref['source_boundary_receipt'].pop('source_item_id'), item_id)
                self.assertNotIn(item_id, json.dumps(model_evidence_unit_view(unit)))
            else:
                self.assertNotIn('source_item_id', ref)
                self.assertNotIn('source_item_id', ref['source_boundary_receipt'])
            refs.append(ref)
            statuses.append(status)
            models.append(model_evidence_unit_view(unit))
        for values in (refs, statuses, models):
            self.assertEqual(shape(values[0]), shape(values[1]))
            self.assertEqual(shape(values[0]), shape(values[2]))
            assert_clean(self, values)
        # Every status value describing recognition is the ordinary body value.
        self.assertEqual({s['schema_version'] for s in statuses}, {'document-evidence-recognition/v2'})
        self.assertEqual({s['origin'] for s in statuses}, {'program_recognized'})

    def test_mixed_original_ocr_limitations_survive_without_a_provenance_marker(self):
        ir, _, _ = prepared()
        block = next(b for b in ir['blocks'] if b['block_id'] == 'b2')
        original = block['text_supplement_segments'][0]['source_block']
        original['source_boundary_status'] = 'unresolved'
        original['source_boundary_reason'] = 'bbox_text_mismatch'
        boundary = retrieval_source_boundary(block)
        self.assertIn('bbox_text_mismatch', boundary['quality_issues'])
        status = block_snapshot(dict(doc_id='doc-1', parse_run_id='prun-1', projection_id='proj-1',
            chunk_id='c', evidence_text_hash='h'), boundary)
        model = model_evidence_unit_view(dict(unit_ref='r', text=block['text'], source_type='paragraph',
            evidence_recognition=status))
        self.assertIn('bbox_text_mismatch', model['evidence_recognition']['issue_codes'])
        assert_clean(self, [boundary, status, model])

    def test_published_receipt_without_parser_id_still_reads_but_forged_id_fails(self):
        ir, annotation, published = prepared()
        for chunk in published['chunks']:
            ref = chunk['source_ref']
            ref.pop('source_item_id', None)
            (ref.get('source_boundary_receipt') or {}).pop('source_item_id', None)
        published['projection_hash'] = canonical_hash(projection._projection_v3_hash_payload(published))
        projection.validate_document_retrieval_projection_v3(
            published, document_ir=ir, structure_annotation=annotation)
        for target, error in (('source_ref', 'projection_source_item_mismatch'),
                              ('source_boundary_receipt', 'projection_source_boundary_receipt_mismatch')):
            with self.subTest(target=target):
                forged = copy.deepcopy(published)
                ref = next(c['source_ref'] for c in forged['chunks'] if c['source_ref'].get('block_id') == 'b2')
                (ref if target == 'source_ref' else ref[target])['source_item_id'] = 'forged-id'
                forged['projection_hash'] = canonical_hash(projection._projection_v3_hash_payload(forged))
                with self.assertRaisesRegex(ValueError, error):
                    projection.validate_document_retrieval_projection_v3(
                        forged, document_ir=ir, structure_annotation=annotation)

    def test_new_receipt_projection_has_a_distinct_rebuild_identity(self):
        _, _, proj = prepared()
        old_policy = {k: v for k, v in proj['chunk_policy'].items() if k != 'body_source_policy'}
        old = projection.projection_v3_identity_hash(document_ir_hash=proj['document_ir_hash'],
            annotation_hash=proj['annotation_hash'], chunk_policy=old_policy,
            lexical_analyzer_version=proj['lexical_analyzer_version'], embedding_identity=proj['embedding_identity'])
        self.assertNotEqual(old, proj['projection_identity_hash'])

    def test_projection_replay_rejects_text_range_and_internal_proof_tampering(self):
        ir, annotation, proj = prepared()
        for what in ('text', 'range', 'receipt', 'version'):
            with self.subTest(what=what):
                bad, bad_ir = copy.deepcopy(proj), copy.deepcopy(ir)
                c = next(c for c in bad['chunks'] if c['source_ref'].get('block_id') == 'b2')
                if what == 'text':
                    c['evidence_text'] += '伪造'
                elif what == 'range':
                    c['source_ref']['char_start'] += 1
                elif what == 'version':
                    bad_ir['ir_hash'] = 'wrong-version'
                else:
                    b = next(b for b in bad_ir['blocks'] if b['block_id'] == 'b2')
                    b['text_supplement_segments'][1]['receipt_hash'] = 'sha256:' + '0' * 64
                with self.assertRaises(ValueError):
                    projection.validate_document_retrieval_projection_v3(bad, document_ir=bad_ir, structure_annotation=annotation)


class ServerBodyReplayPgTests(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=dict_row)
        self.addCleanup(self.conn.close)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ir, self.annotation, self.proj = prepared()
        # Real SQL tables and real hashed artifact readers; no production data.
        for definition in (
            'document_structure_repairs(source_document_id text,repair_kind text)',
            'document_parse_runs(parse_run_id text,source_document_id text,document_ir_hash text,artifact_paths_json text,ocr_quality_json jsonb)',
            'document_retrieval_projections(projection_id text,source_document_id text,parse_run_id text,artifact_path text,activated_at text)',
            'text_supplement_drafts(doc_id text,draft_id text,revision integer,payload_hash text,created_by text,created_at text)',
            'text_supplement_events(doc_id text,subject_id text,event_kind text,payload_json text,created_at text)',
            'retrieval_chunks(chunk_id text,source_ref_json text,evidence_text text)',
            'users(user_id text,display_name text,username text)',
        ):
            self.conn.execute('CREATE TEMP TABLE ' + definition)
        self.conn.execute("INSERT INTO document_structure_repairs VALUES('doc-1','text_supplement')")
        with patch('app.services.document_ir_repository_service.repository_root', return_value=Path(self.tmp.name) / 'ir'):
            paths = persist_document_ir(source_document_id='doc-1', parse_run_id='prun-1',
                projection_write_token='token', manifest={}, source_packet={}, document_ir=self.ir)
        self.conn.execute('INSERT INTO document_parse_runs(parse_run_id,source_document_id,document_ir_hash,artifact_paths_json) VALUES(%s,%s,%s,%s)',
            ('prun-1', 'doc-1', self.ir['ir_hash'], json.dumps(paths['artifact_paths'])))
        saved = persist_retrieval_projection(self.proj, projection_write_token='token', storage_root=Path(self.tmp.name) / 'projection')
        self.conn.execute('INSERT INTO document_retrieval_projections VALUES(%s,%s,%s,%s,%s)',
            ('proj-1', 'doc-1', 'prun-1', saved['record']['artifact_path'], 'now'))
        for op in self.ir[MANIFEST_KEY]:
            self.conn.execute('INSERT INTO text_supplement_drafts VALUES(%s,%s,%s,%s,%s,%s)',
                ('doc-1', op['draft_id'], 1, op['confirmation_receipt']['payload_hash'], 'owner', 'now'))
            self.conn.execute('INSERT INTO text_supplement_events VALUES(%s,%s,%s,%s,%s)',
                ('doc-1', op['draft_id'], 'confirm', json.dumps(op['confirmation_receipt']), 'now'))
        self.candidates = []
        for c in self.proj['chunks']:
            if c['source_ref'].get('unit_kind') != 'block':
                continue
            self.conn.execute('INSERT INTO retrieval_chunks VALUES(%s,%s,%s)',
                (c['chunk_id'], json.dumps(c['source_ref']), c['evidence_text']))
            self.candidates.append({**c, 'source_type': 'heading' if c['chunk_kind'] == 'heading' else 'paragraph',
                'exact_evidence_scope': {'doc_id': 'doc-1', 'active_parse_run_id': 'prun-1', 'active_projection_id': 'proj-1'}})

    def test_gateway_delivers_clean_evidence_and_sql_refs(self):
        _hydrate_structural_refs(self.conn, self.candidates)
        assert_clean(self, self.candidates)
        refs = [json.loads(r['source_ref_json']) for r in self.conn.execute('SELECT source_ref_json FROM retrieval_chunks')]
        assert_clean(self, refs)
        full = next(c for c in self.candidates if c['evidence_text'] == '原件中的独立文字。')
        self.assertTrue(full['source_ref']['block_id'].startswith('dblock_'))

    def test_verified_delivery_still_uses_strict_host_citations_and_evidence_tokens(self):
        from dataclasses import asdict
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        from app.services.tool_runtime.kb_citation_audit import audit_kb_citations
        from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger, expand_token_to_evidence_item

        _hydrate_structural_refs(self.conn, self.candidates)
        registry = HostReceiptRegistry(request_id='request', run_id='run')
        ledger = EvidenceTokenLedger(run_id='run')
        receipts, tokens = [], []
        for c in self.candidates:
            if c['source_ref'].get('block_id') not in {'b1', 'b2'} and c['evidence_text'] != '原件中的独立文字。':
                continue
            receipt = registry.mint(document_id='doc-1', document_name='资料', usage='formal_evidence',
                runtime_owner='tool_runtime', origin_run_id='run', chunk_id=c['chunk_id'], page_no=1, parse_run_id='prun-1',
                projection_id='proj-1', excerpt=c['evidence_text'], evidence_text_hash=c['evidence_text_hash'])
            receipts.append(asdict(receipt))
            token = ledger.mint_search_result(result=dict(doc_title='资料', page_no=1, content=c['evidence_text'],
                source_chunk_id=c['chunk_id'], source_ref=receipt.source_ref), tool_name='search_skill_kb',
                query='原件', result_index=len(tokens))
            self.assertEqual(expand_token_to_evidence_item(token)['quote_text'], c['evidence_text'])
            tokens.append(asdict(token))
            quote = f'依据：《资料》第1页；原文："{c["evidence_text"]}"'
            self.assertTrue(audit_kb_citations(quote, [], registry=registry).verified)
            for bad in (quote.replace('第1页', '第9页'), quote.replace(c['evidence_text'], '伪造的来源文字')):
                self.assertFalse(audit_kb_citations(bad, [], registry=registry).verified)
        self.assertEqual(len(receipts), 3)
        for values in (receipts, tokens):
            self.assertTrue(all(shape(v) == shape(values[0]) for v in values))
            assert_clean(self, values)

    def test_gateway_rejects_tampered_text_range_version_and_missing_receipt(self):
        for what in ('text', 'range', 'version', 'missing', 'spoof-kind'):
            with self.subTest(what=what):
                bad = copy.deepcopy(self.candidates)
                c = next(c for c in bad if c['source_ref'].get('block_id') == 'b2')
                if what == 'text':
                    c['evidence_text'] += '伪造'
                    c['evidence_text_hash'] = sha256_uri(c['evidence_text'])
                elif what == 'range':
                    c['source_ref']['char_start'] += 1
                elif what == 'missing':
                    c['source_ref'].pop('source_boundary_receipt')
                elif what == 'spoof-kind':
                    c['source_ref']['unit_kind'] = 'paragraph'
                else:
                    c['parse_run_id'] = 'old'
                with self.assertRaises(ValueError):
                    _hydrate_structural_refs(self.conn, bad)

    def test_ledger_change_is_rejected_even_with_unchanged_ir_and_chunk(self):
        self.conn.execute("UPDATE text_supplement_events SET payload_json='{}' WHERE subject_id='draft2'")
        with self.assertRaisesRegex(ValueError, 'reading_source_identity_invalid'):
            _hydrate_structural_refs(self.conn, self.candidates)

    def test_library_trace_still_finds_full_and_mixed_positions_from_ledger(self):
        # trace uses the authoritative IR loader and ledger, never chunk markers.
        with patch.object(service, 'load_document_ir', return_value={'document_ir': self.ir}):
            result = service.trace(self.conn, {'doc_id': 'doc-1'}, 1, 'prun-1', 'proj-1')
        self.assertEqual(len(result['items']), 2)
        self.assertTrue(all(item['effective_ranges'] for item in result['items']))
        self.assertTrue(all(item['confirmation_receipt']['render_id'] == 'private-image' for item in result['items']))
        self.assertEqual(len(self.conn.execute('SELECT * FROM retrieval_chunks').fetchall()), len(self.candidates))
