"""Replay canonical evidence copies; never connect to DB/retrieval/model services."""
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'backend'))
from app.services import source_qa_contract as contract, source_qa_service as qa
from app.services import document_source_reading_service as reading, document_retrieval_gateway as gateway
from app.services.document_version_scope_service import CanonicalDocumentScope

EVIDENCE = Path.home() / '.yxdp2/qa/label-feedback-20261106/evidence'
rows = json.loads((EVIDENCE / 'target-chunks.json').read_text())
fixture = json.loads((ROOT / 'backend/tests/fixtures/source_qa_scope_real.json').read_text())


def load_document(doc):
    context = {**doc, 'medical_evidence_contract': {
        'schema_version': 'medical-document-evidence-contract/v2',
        'supported_source_types': ['paragraph', 'heading', 'table_row'],
        'table_context_schema_version': 'document-table-row-context/v1',
        'source_explicit_dosage': True, 'patient_specific_decisions': False, 'patient_applicability': 'not_evaluated',
    }}
    exact = CanonicalDocumentScope(doc['source_document_id'], doc['parse_run_id'], doc['retrieval_projection_id'])
    chosen = sorted([copy.deepcopy(r) for r in rows if r['doc_id'] == exact.doc_id
        and r['parse_run_id'] == exact.active_parse_run_id and r['projection_id'] == exact.active_projection_id],
        key=lambda r: r['chunk_order'])
    assert len({r['chunk_order'] for r in chosen}) == len(chosen)
    ir = json.loads((EVIDENCE / 'documents' / exact.doc_id / 'document_ir.json').read_text())
    assert ir['parse_run_id'] == exact.active_parse_run_id
    for row in chosen:
        row['source_ref'] = row['source_ref_json']
        row['source_unit_type'] = 'table_row' if row['source_ref'].get('unit_kind') == 'table_row' else (
            'heading' if row['chunk_kind'] == 'heading' else 'paragraph' if row['source_ref'].get('unit_kind') == 'block' else 'unknown')
        structural = gateway._trusted_structural_ref(row)
        if structural:
            row['structural_ref'] = structural
    original_count = len(chosen)
    with patch.object(gateway, 'load_document_ir_view', return_value={'source_document_id': exact.doc_id, 'document_ir': ir}), \
         patch.object(gateway, 'fetch_one', return_value=None):
        gateway._hydrate_structural_refs(object(), chosen)
    assert len(chosen) == original_count, 'hydration must not silently discard input'
    gateway._freeze_public_structural_refs(chosen)
    resolved = SimpleNamespace(canonical_scopes=(exact,), denied_requested_ids=(),
        authorization_scope_hash='offline-acl', authoritative_doc_title=lambda _: doc['document_title'])
    return context, exact, chosen, resolved


results = []
for case, prefixes, targets in [
    ('F05', ['020b71f6'], [('dtable_246ecfa64e968e2ea7ada891', '11-12')]),
    ('F08', ['569e3eaa'], [('dtable_bf578ca10b19313364ba719c', '肝功能异常')]),
    ('F08-other', ['4ef59b4a'], [('dtable_a84a170fd8bef237672529bd', '肝功能异常')]),
]:
    documents = [d for d in fixture['documents'] if d['source_document_id'][:8] in prefixes]
    loaded = {d['source_document_id']: load_document(d) for d in documents}
    contexts = [loaded[d['source_document_id']][0] for d in documents]
    question = next(c['question'] for c in fixture['cases'] if c['case'] == ('F05' if case == 'F05' else 'F08')
        and (c['seq'] == 1 if case == 'F05' else c['seq'] == 37))
    receipt = dict(contract_version=reading.QUERY_RECEIPT_VERSION, authorization_scope_hash='offline-acl',
        query_hash=reading._hash_payload(question), retrieval_status='complete', candidate_ids=[], candidate_scope_hashes=[])
    receipt['receipt_hash'] = reading._hash_payload(receipt)
    meta = dict(retrieval_status='complete', authorization_scope_hash='offline-acl', retrieval_receipt=receipt)
    decisions = [dict(document_id=d['source_document_id'], unsupported_units=[]) for d in documents]
    budget = reading.ReadingBudget(max_total_bytes=120000 - 4096, max_actions=2)
    real = reading.prepare_small_document_query_read
    def read(conn, **kw):
        context, exact, chosen, resolved = loaded[kw['context']['source_document_id']]
        return real(conn, **kw, resolve_fn=lambda *_: resolved, fetch_fn=lambda *_: copy.deepcopy(chosen))
    with patch('app.core.config.get_settings', return_value=SimpleNamespace()):
        frozen = contract.freeze(question=question, actor='offline', session_id='offline', history=[], scope={},
            context={'documents': contexts, 'delivery_requirement': {'target_document_ids': [d['source_document_id'] for d in documents]}})
    with patch.object(reading, 'prepare_small_document_query_read', side_effect=read):
        result = qa._read_whole_targets(object(), frozen=frozen, documents=contexts, candidates=[], meta=meta,
            auth=SimpleNamespace(session_id='offline'), budget=budget, decisions=decisions, previously_read=(),
            allowed_types={'paragraph', 'heading', 'table_row'}, query=question, check_execution=lambda: None,
            max_total_bytes=budget.max_total_bytes)
    assert result is not None, (case, decisions)
    units, reads = result
    sources = {}
    qa.admit_units(frozen, sources, units)
    messages, input_bytes = qa.generation_messages(frozen, sources, [{'reads': reads, 'whole_document': decisions}], None, False)
    for target_table, expected_text in targets:
        target_units = [u for u in units if (u.get('structural_ref') or {}).get('table_id') == target_table]
        assert target_units and any(expected_text in u['text'] for u in target_units)
        assert expected_text in messages[1]['content'], 'target must actually reach final model input'
        assert all(u['projection_evidence_text_hash'] == reading._text_hash(u['projection_evidence_text']) for u in target_units)
    from app.services.material_blocks.run_budget import estimate_tokens
    out = dict(case=case, documents=[dict(document_id=d['source_document_id'], parse_run_id=d['parse_run_id'],
        projection_id=d['retrieval_projection_id'], inventory_count=len(loaded[d['source_document_id']][2])) for d in documents],
        delivered_units=len(sources), source_bytes=budget.consumed_bytes, input_bytes=input_bytes,
        input_tokens=estimate_tokens({'messages': messages}), reading_actions=budget.action_count,
        targets=[dict(table_id=t, chunk_ids=[u['chunk_id'] for u in units if (u.get('structural_ref') or {}).get('table_id') == t]) for t,_ in targets],
        target_present_in_model_input=True)
    results.append(out)
    (Path(__file__).parent / (case + '-model-input.json')).write_text(json.dumps(messages, ensure_ascii=False, indent=2) + '\n')
(Path(__file__).parent / 'material-replay.json').write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n')
print(json.dumps(results, ensure_ascii=False, indent=2))
