"""Whole-directory identity work stays bounded per physical-material read."""
from tests.support import test_env  # noqa: F401  Isolate before application imports.

import asyncio
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from app.services import patient_record_job_process as jobs
from app.services import patient_record_sourceqa_index as index
from app.services.source_qa_contract import digest


TEXTS = {
    'medication': '合成用药记录：甲药 1 mg，每日一次。😀\n',
    'charge': '合成医保收费记录：项目甲，数量 2，金额 10 元。\n',
    'laboratory': '合成检查检验记录：项目乙，结果 3，单位 mmol/L。\n',
}
CONTEXT = dict(version_id='v', version_revision=1, document_id='d', parse_run_id='p',
               page_manifest='m', file_sha256='sha')
VERSION = dict(file_id='f', uploaded_by='u')
RUN = dict(parse_run_id='p')
# Frozen on b03c587ad before the optimization; hashes cover every returned field.
BASELINE_OUTPUTS = {
    'pdf:medication': 'e472bb8355c64960f340019aa054d6b5a90c4734aba3baf654863c3b7c2f88ee',
    'pdf:charge': 'b9ddbc4b2aa1faecb78aa19826d3b1f1e95a4206cd61ae6e9409aecdfafd4721',
    'pdf:laboratory': 'b266342a8d3761fc59d997438334facacc4dff94072128e153210f5c6304d0a4',
    'his:medication': '2aa8185697681608ed53277b5098238f5a71deb299109f49fedc520cc42a2559',
    'his:charge': '5ab698fa2132fcf47f1da26175057baaab6a0495e23d0269d6c0b03b1ffd422b',
    'his:laboratory': '930ae1c6c2ada81760893ca7bd5a7a879217114415febc3b79a4ff32880c40bf',
}


def material(kind, domain):
    text = TEXTS[domain] * 65
    ids = ['unit-a', 'unit-b']
    document = dict(document_id='record-document', document_type=domain, title=domain,
                    unit_ids=ids, start_page=1, end_page=1)
    directory = dict(items=[document], roles={}, failed_pages=[])
    context = dict(CONTEXT, directory=directory)
    version = dict(VERSION)
    if kind == 'his':
        version['source_kind'] = context['source_kind'] = 'mda_medcase'
        document['source_kind'] = 'mda_medcase'
        units = [dict(unit_id=uid, full_text=text + str(i), order_index=i,
                      source=dict(locator=dict(unit_id=uid, detail_id=f'detail-{i}',
                          record_document_id=document['document_id'], version_id='v',
                          parse_run_id='p', snapshot_sha256='sha', manifest_sha256='manifest')))
                 for i, uid in enumerate(ids)]
        source = dict(units=units)
    else:
        units = [dict(unit_id=uid, full_text=text + str(i), order_index=i,
                      unit_type='paragraph', source=dict(method='text_layer'))
                 for i, uid in enumerate(ids)]
        source = dict(units=units, selected_source='text_layer', page={})
    return context, version, source


def read_material(kind, context, version, source):
    if kind == 'his':
        with patch('app.services.patient_record_runtime_source.snapshot_material',
                   return_value=(source, context['directory'])):
            return index.page_units(None, context, version, RUN, None)
    with patch.object(index.access, 'page_content', return_value=source):
        return index.page_units(None, context, version, RUN, 1)


def large_material():
    """Match observed counts and canonical directory bytes using synthetic text."""
    count, characters, directory_bytes = 128754, 12809402, 5041177
    base, extra = divmod(characters, count)
    units, documents = [], []
    domains = list(TEXTS)
    for doc_no in range(40):
        domain = domains[doc_no % len(domains)]
        document = dict(document_id=f'doc-{doc_no}', document_type=domain, title=domain,
                        source_kind='mda_medcase', unit_ids=[])
        documents.append(document)
        for i in range(doc_no * count // 40, (doc_no + 1) * count // 40):
            uid = f'{i:036d}'
            size = base + (i < extra)
            text = (TEXTS[domain] * (size // len(TEXTS[domain]) + 1))[:size]
            document['unit_ids'].append(uid)
            units.append(dict(unit_id=uid, full_text=text, order_index=i,
                source=dict(locator=dict(unit_id=uid, detail_id=f'detail-{i}',
                    record_document_id=document['document_id'], version_id='v', parse_run_id='p',
                    snapshot_sha256='sha', manifest_sha256='manifest'))))
    directory = dict(items=documents, roles={}, failed_pages=[])
    # Unknown integrity metadata is intentionally retained by directory_identity.
    documents[0]['synthetic_integrity_padding'] = ''
    encoded = lambda: json.dumps(directory, ensure_ascii=False, sort_keys=True,
                                separators=(',', ':')).encode()
    documents[0]['synthetic_integrity_padding'] = 'x' * (directory_bytes - len(encoded()))
    assert len(encoded()) == directory_bytes
    context = dict(CONTEXT, source_kind='mda_medcase', directory=directory)
    return context, dict(VERSION, source_kind='mda_medcase'), dict(units=units)


def large_child(result_path):
    context, version, source = large_material()
    started = time.monotonic()
    Path(str(result_path) + '.started.json').write_text(json.dumps(dict(
        stage='page_units', units=len(source['units']), documents=40)), encoding='utf-8')
    with patch.object(index, 'projection', wraps=index.projection) as projection:
        rows = read_material('his', context, version, source)
    intervals = [(loc['unit_id'], loc['unit_start'], loc['unit_end'])
                 for row in rows for loc in row['locators']]
    # All input intervals must be delivered once, without gaps or duplication.
    expected = [(u['unit_id'], 0, len(u['full_text'])) for u in source['units']]
    if intervals != expected:
        raise AssertionError('synthetic large material coverage changed')
    Path(result_path).write_text(json.dumps(dict(
        units=len(source['units']), characters=sum(end-start for _, start, end in intervals),
        documents=len(context['directory']['items']), fragments=len(rows),
        projection_calls=projection.call_count, seconds=time.monotonic()-started)), encoding='utf-8')


class ProjectionBudgetTests(unittest.TestCase):
    def test_pdf_and_his_outputs_match_frozen_baseline_for_three_object_types(self):
        for kind in ('pdf', 'his'):
            for domain in TEXTS:
                with self.subTest(kind=kind, domain=domain):
                    rows = read_material(kind, *material(kind, domain))
                    self.assertGreater(len(rows), 1)
                    self.assertEqual(digest(rows), BASELINE_OUTPUTS[f'{kind}:{domain}'])

    def test_projection_is_computed_once_for_all_fragments(self):
        for kind in ('pdf', 'his'):
            with self.subTest(kind=kind), patch.object(index, 'projection', wraps=index.projection) as projection:
                rows = read_material(kind, *material(kind, 'charge'))
                self.assertGreater(len(rows), 1)
                self.assertEqual(projection.call_count, 1)
                for row in rows:
                    self.assertEqual(row['projection_id'], row['source_identity']['projection_id'])
                    self.assertEqual(row['projection_id'], row['exact_evidence_scope']['projection_id'])

    def test_empty_page_keeps_empty_result_without_requiring_projection_identity(self):
        with patch.object(index.access, 'page_content', return_value=dict(
                units=[], selected_source='text_layer', page={})), patch.object(index, 'projection') as projection:
            self.assertEqual(index.page_units(None, dict(directory=dict(items=[])), {}, {}, 1), [])
            projection.assert_not_called()

    def test_integrity_change_between_reads_recomputes_projection_and_chunk_ids(self):
        for kind in ('pdf', 'his'):
            with self.subTest(kind=kind):
                context, version, source = material(kind, 'laboratory')
                before = read_material(kind, context, version, source)
                context['directory']['items'][0]['integrity_revision'] = 2
                after = read_material(kind, context, version, source)
                self.assertEqual([r['text'] for r in before], [r['text'] for r in after])
                for old, new in zip(before, after):
                    self.assertNotEqual(old['projection_id'], new['projection_id'])
                    self.assertNotEqual(old['chunk_id'], new['chunk_id'])

    def test_large_material_completes_inside_shortened_real_child_budget(self):
        with tempfile.TemporaryDirectory(prefix='sourceqa-large-') as root:
            output = Path(root) / 'result.json'
            asyncio.run(jobs.run_child(large_child, (str(output),), seconds=12))
            result = json.loads(output.read_text())
            self.assertEqual(result['projection_calls'], 1)
            self.assertEqual(result['units'], 128754)
            self.assertEqual(result['characters'], 12809402)
            self.assertEqual(result['documents'], 40)
            self.assertGreater(result['fragments'], 8000)
