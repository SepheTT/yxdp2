"""Storage contracts: exact wire bytes, tamper checks, irreversible input expiry."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import patch

from app.core.database import dumps_json
from app.services import packet_storage as storage
from app.services import run_process_retention as retention


class StorageTests(unittest.TestCase):
    def test_his_shared_windows_keep_exact_delivery_without_copying_original(self):
        from app.services.knowledge_source_projection_service import HostReceiptRegistry
        from app.services.packet_source_storage import _physical_texts
        from app.services.per_check_packet_contract import SOURCE_ENUMERATION_SUMMARY

        conn = object()
        text = '长片段🐾原文' * 128
        context = dict(general_run_id='run', qa_run_id='qa', source_kind='mda_medcase',
            version_id='version', parse_run_id='parse', encounter_id='encounter', user_id='actor',
            document_id='document', file_sha256='snapshot', manifest_ref='manifest')
        locator = dict(kind='snapshot_detail', detail_id='detail', unit_id='unit', version_id='version',
            parse_run_id='parse', snapshot_sha256='snapshot', manifest_sha256='manifest',
            detail_start=7, detail_end=7+len(text))
        receipt = dict({k:context[k] for k in ('general_run_id','qa_run_id','version_id','parse_run_id',
            'encounter_id','source_kind')}, source_ref='ref', unit_id='unit', locator=locator,
            upload_document_id='document', returned_to='actor', representation='full_text', page_no=None,
            start=0, end=len(text), excerpt=text, returned=True, citation_eligible=True)
        receipt['content_hash'] = hashlib.sha256(text.encode()).hexdigest()
        source = dict(receipt, source_kind='record', source_role='object', coordinates=None, table_rows=None)
        registry = HostReceiptRegistry(request_id='test', run_id='run')
        registry.prepare_window('ref', start=0, end=len(text), text=text, source=source)
        registry.return_window('ref')
        registry.send_window('ref', 1, text[1:4])
        windows = registry.export_delivery_windows()
        preparation = dict(materials=[dict(kind='source_row', text=text[1:10],
            source=dict(source, start=1, end=10, recorded_time_raw='synthetic'), object_ids=['obj'])])
        frozen = dict(coverage_projection=SOURCE_ENUMERATION_SUMMARY)
        reordered = {k:receipt[k] for k in sorted(receipt)}
        reordered['locator'] = {k:locator[k] for k in sorted(locator)}

        def database(_, query, parameters):
            if 'patient_record_returned_sources' in query:
                self.assertEqual(parameters, ('run','qa',['ref']))
                return [dict(source_ref='ref', payload_json=dumps_json(reordered))]
            self.assertEqual(parameters, (['ref'], ['unit'], [0], [len(text)], 'parse'))
            return [dict(ref='ref', text=text, locator=locator)]

        with patch('app.services.packet_source_storage.fetch_all', side_effect=database) as fetch, \
                patch('app.services.patient_record_run_context.start_run_context', return_value=(context, {}, {})) as authorize:
            packed = storage.shared_payload(frozen, preparation, windows, conn=conn)
            encoded = dumps_json(packed)
            self.assertNotIn(text, encoded)
            self.assertEqual(fetch.call_count, 1)
            row = dict(run_id='run', options_json=dumps_json({'_packet_execution':frozen}), packet_shared_json=encoded)
            with storage.shared_reads():
                restored = storage.expand_shared(row, conn=conn)
                self.assertIs(restored, storage.expand_shared(row, conn=conn))
            self.assertEqual(fetch.call_count, 3)
            authorize.assert_called_once_with(conn, 'run', 'qa')
            self.assertEqual(dumps_json(restored['windows']), dumps_json(windows))
            self.assertEqual(dumps_json(restored['preparation']), dumps_json(preparation))
            from fastapi import HTTPException
            prior_calls = fetch.call_count
            authorize.side_effect = HTTPException(403, 'forbidden')
            with self.assertRaises(HTTPException):
                storage.expand_shared(row, conn=conn)
            self.assertEqual(fetch.call_count, prior_calls)
            authorize.side_effect = None
            expired = storage.evidence_payload(restored['windows'], physical_windows=restored['physical_windows'])
            self.assertNotIn(text, dumps_json(expired))
            self.assertEqual(storage.expand_shared(dict(row, packet_shared_json=dumps_json(expired)),
                conn=conn)['windows'], windows)
            with self.assertRaisesRegex(ValueError, 'packet_physical_owner_missing'):
                storage.expand_shared(dict(row, run_id='foreign'), conn=conn)
            damaged = deepcopy(packed)
            damaged['physical_windows']['records'][0]['his_receipt'][-1] = [[0, len(text)]]
            with self.assertRaisesRegex(ValueError, 'packet_physical_window_drift'):
                storage.expand_shared(dict(row, packet_shared_json=dumps_json(damaged)), conn=conn)
            changed_locator = dict(locator, snapshot_sha256='other-file')
            with patch('app.services.packet_source_storage.fetch_all',
                    return_value=[dict(ref='ref', text=text, locator=changed_locator)]):
                with self.assertRaisesRegex(ValueError, 'packet_physical_source_drift'):
                    list(_physical_texts(conn, context, [receipt]))

    def test_shared_roundtrip_preserves_key_order_and_detects_tamper(self):
        shared = dict(frozen={'z': 1, 'a': 2}, preparation={'z': '原文' * 600, 'a': 2}, windows={'z': ['原文'] * 600})
        resource = dict(identity={'run_id': 'r'}, request={'messages': [{'content': '字节不变'}]}, **shared)
        compact = storage.freeze_resource(resource)
        self.assertNotIn('preparation', compact)
        self.assertEqual(dumps_json(storage.restore_resource(compact, shared)), dumps_json(resource))
        damaged = deepcopy(shared); damaged['preparation']['z'] = '改写'
        with self.assertRaises(ValueError): storage.restore_resource(compact, damaged)
        self.assertEqual(storage.restore_resource(resource, None), resource)  # legacy

    def test_page_checkpoint_uses_existing_request_and_delivery_only_when_equal(self):
        resource = dict(request={'messages': [{'content': '原文' * 1000}]}, windows={'w': '原文' * 1000})
        response = {'content': '合成回答' * 1000}
        attempts = [dict(packet_responses=[dict(response=response, checkpoint=dict(delivery=resource['windows'],
            submission=dict(output_object=dict(request=resource['request'], response=response))))])]
        packed = storage.pack_attempts(attempts, resource)
        self.assertLess(len(dumps_json(packed)), len(dumps_json(attempts)) / 2)
        restored = storage.unpack(packed, {'resource': resource})
        self.assertEqual(dumps_json(restored), dumps_json(attempts))
        result = dict(delivery=resource['windows'], submission=dict(output_object=dict(requests={'one': resource['request']})))
        compact = storage.pack_result(result, resource, restored)
        self.assertEqual(dumps_json(storage.unpack(compact, {'resource': resource, 'attempts': restored})), dumps_json(result))
        self.assertLess(len(dumps_json(compact)), len(dumps_json(result)) / 2)

    def test_frozen_values_stored_once_with_original_recursive_key_order(self):
        frozen = {'z': [{'last': 2, 'first': 1}], 'a': '原文'}
        payload = storage.shared_payload(frozen, {}, {})
        self.assertNotIn('frozen', payload)
        reordered = {'a': '原文', 'z': [{'first': 1, 'last': 2}]}
        row = dict(packet_shared_json=dumps_json(payload), options_json=dumps_json({'_packet_execution': reordered}))
        restored = storage.expand_shared(row)
        self.assertEqual(dumps_json(restored['frozen']), dumps_json(frozen))
        row['options_json'] = dumps_json({'_packet_execution': {'a': '改写', 'z': reordered['z']}})
        with self.assertRaises(ValueError): storage.expand_shared(row)

    def test_report_exclusions_skip_inventory_and_preserve_non_uuid_ids(self):
        import importlib.util
        from pathlib import Path
        import tempfile
        script = Path(__file__).resolve().parents[3] / 'scripts/dev/retention-exclusions.py'
        spec = importlib.util.spec_from_file_location('retention_exclusions', script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            inventory = root / 'inventory.txt'
            inventory.write_text('run-unused\nrun-referenced\n')
            (root / 'REPORT.md').write_text('Evidence: run-referenced\n')
            found = module.generate([root], ['run-unused', 'run-referenced'], [inventory])
            self.assertEqual(found['exclude_run_ids'], ['run-referenced'])
            self.assertEqual(found['failures'], [])

    def test_report_exclusions_read_split_office_ids_and_extensionless_reports(self):
        import importlib.util
        from pathlib import Path
        import tempfile
        from zipfile import ZipFile
        script = Path(__file__).resolve().parents[3] / 'scripts/dev/retention-exclusions.py'
        spec = importlib.util.spec_from_file_location('retention_exclusions_office', script)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for suffix, entry in [('docx', 'word/document.xml'), ('xlsx', 'xl/sharedStrings.xml'), ('pptx', 'ppt/slides/slide1.xml')]:
                with ZipFile(root / ('report.' + suffix), 'w') as archive:
                    archive.writestr(entry, '<root><p><t>run-</t><t>' + suffix + '</t></p></root>')
                    archive.writestr('_rels/links.rels', '<Relationships><Relationship Target="https://local/runs/run-link"/></Relationships>')
            (root / 'REPORT').write_text('run-no-extension')
            known = ['run-docx', 'run-xlsx', 'run-pptx', 'run-no-extension', 'run-link']
            found = module.generate([root], known)
            self.assertEqual(found['exclude_run_ids'], sorted(known))
            self.assertEqual(found['failures'], [])

    def test_report_exclusions_pdf_and_unreadable_report_fail_closed(self):
        import importlib.util
        from pathlib import Path
        import subprocess
        import tempfile
        from unittest.mock import patch
        script = Path(__file__).resolve().parents[3] / 'scripts/dev/retention-exclusions.py'
        spec = importlib.util.spec_from_file_location('retention_exclusions_pdf', script)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); pdf = root / 'report.pdf'; pdf.write_bytes(b'%PDF-1.4')
            with patch.object(module, 'subprocess', create=True) as calls:
                calls.run.side_effect = [subprocess.CompletedProcess([], 0, 'run-pdf\n', ''),
                    subprocess.CompletedProcess([], 0, 'https://local/runs/run-pdf-link\n', '')]
                found = module.generate([root], ['run-pdf', 'run-pdf-link'])
                self.assertEqual(found['exclude_run_ids'], ['run-pdf', 'run-pdf-link'])
                self.assertEqual(found['failures'], [])
            with patch.object(module, 'subprocess', create=True) as calls:
                calls.run.side_effect = [subprocess.CompletedProcess([], 0, '', ''),
                    subprocess.CompletedProcess([], 0, 'https://local/runs/run-pdf-link', '')]
                self.assertEqual(len(module.generate([root], ['run-pdf-link'])['failures']), 1)
            (root / 'broken.xlsx').write_bytes(b'not-a-zip')
            with patch.object(module, 'subprocess', create=True) as calls:
                calls.run.side_effect = OSError('unavailable')
                found = module.generate([root], ['run-pdf'])
                self.assertEqual(len(found['failures']), 2)

    def test_report_scan_invalidates_stale_output_before_manifest_or_receipt_failure(self):
        import importlib.util
        import json
        from pathlib import Path
        import tempfile
        from unittest.mock import patch
        script = Path(__file__).resolve().parents[3] / 'scripts/dev/retention-exclusions.py'
        spec = importlib.util.spec_from_file_location('retention_exclusions_output', script)
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); output = root / 'output.json'; manifest = root / 'nonreport.json'
            output.write_text('{}'); manifest.write_text('broken-json')
            with patch('sys.argv', ['scan', '--root', str(root), '--output', str(output), '--non-report-manifest', str(manifest)]):
                with self.assertRaises(json.JSONDecodeError): module.main()
            self.assertFalse(output.exists())
            output.write_text('{}')
            with patch('sys.argv', ['scan', '--root', str(root), '--output', str(output)]), \
                    patch.object(module, 'generate', return_value={'failures': []}), \
                    patch.object(Path, 'write_text', side_effect=OSError('cannot write receipt')):
                with self.assertRaises(OSError): module.main()
            self.assertFalse(output.exists())

    def test_expired_results_keep_one_evidence_copy_even_with_different_sent_flags(self):
        windows = {'windows': [{'text': '永久原文' * 2000, 'actually_sent': False}]}
        delivery = deepcopy(windows)
        delivery['windows'][0]['actually_sent'] = True
        result = {'delivery': delivery, 'submission': {'output_object': {'requests': {'r': {'messages': ['original']}}}}}
        shared = storage.evidence_payload(windows)
        packed = storage.pack_permanent_result(result, windows)
        self.assertNotIn('永久原文', dumps_json(packed))
        restored = storage.unpack(packed, {'evidence': shared})
        self.assertEqual(dumps_json(restored), dumps_json(result))
        damaged = deepcopy(shared); damaged['windows']['windows'][0]['text'] = '篡改'
        with self.assertRaises(ValueError):
            storage.expand_shared({'packet_shared_json': dumps_json(damaged)})


class RetentionContracts(unittest.TestCase):
    def test_expiry_preserves_completion_stops_and_budget_receipts(self):
        from app.services.general_run_persistence import project_completion
        report = {'schema_version': 'check_items/v1', 'items': [], 'completion': dict(status='complete',
            expected_pairs=0, model_pairs=0, host_excluded_pairs=0, host_missing_pairs=0)}
        trace = {'steps': [dict(step='tool_loop_stop', reason='time_cap'),
            dict(step='record_loop_budget', max_input=12000, max_total_input=128000, max_attempts=30,
                 limit_sources={'max_input': {'source': 'frozen'}}), dict(tool='model_call', messages='过程' * 1000)]}
        row = dict(run_id='synthetic', status='success', output_object_json=dumps_json(report), trace_json=dumps_json(trace))
        clean = retention.compact_trace(trace)
        self.assertEqual(project_completion(row), project_completion(dict(row, trace_json=dumps_json(clean))))
        self.assertEqual(clean['steps'], trace['steps'][:2])
        self.assertNotIn('过程', dumps_json(clean))

    def test_failed_completion_projection_cannot_be_treated_as_unchanged(self):
        from unittest.mock import patch
        failed = ('coverage_unknown', [], {'runtime_limits_error': {'code': 'completion_projection_failed'}})
        with patch.object(retention, 'project_completion', return_value=failed), \
                patch.object(retention, 'fetch_all', side_effect=AssertionError('must stop before SQL')):
            with self.assertRaisesRegex(ValueError, 'process_expiry_changes_completion'):
                retention._clear_run(None, {'run_id': 'synthetic'})

    def test_clear_steps_preserves_every_evidence_and_seal_byte(self):
        trace = dict(steps=[{'response': 'large'}], evidence_floor={'findings': [{'quote': '原文'}]},
            result_submission={'seal': 'signed'}, document_delivery_snapshot={'source': '原文'},
            completion={'expected': 3}, limit_hits=[{'code': 'cap'}])
        clean = retention.compact_trace(trace)
        self.assertNotIn('steps', clean)
        for key in ('evidence_floor', 'result_submission', 'document_delivery_snapshot', 'completion', 'limit_hits'):
            self.assertEqual(clean[key], trace[key])
        workflow = retention.compact_trace({'nodes': [{'node_id': 'one', 'summary': 'keep', 'resume_outputs': {'large': 'process'}}]})
        self.assertEqual(workflow, {'nodes': [{'node_id': 'one', 'summary': 'keep'}]})

    def test_objects_do_not_affect_retention_and_display_metadata_survives(self):
        for name in ('用药', '医保/收费', '检查检验'):
            frozen = dict(item_key='one', object={'group_key': name, 'row_indices': [2], 'rows': [{'name': name}]},
                request={'messages': ['large']}, preparation={'large': 'context'}, gaps=[{'reason': '缺项'}])
            clean = retention.compact_item_input(frozen, 'user_table_review/v1')
            self.assertNotIn('request', clean)
            self.assertNotIn('preparation', clean)
            self.assertEqual(clean['object'], frozen['object'])
            self.assertEqual(clean['gaps'], frozen['gaps'])

    def test_expired_input_recovery_has_human_reason(self):
        with self.assertRaisesRegex(ValueError, '过程明细.*整次重跑'):
            retention.require_process_input({'process_cleared_at': '2026-01-01'})
        retention.require_process_input({})

    def test_retry_relation_projection_keeps_historical_edges(self):
        history = [{'attempt': 1, 'child_run_id': 'old', 'trace': 'large'},
            {'previous_child_run_id': 'older', 'previous_result': {'child_run': {'run_id': 'first', 'trace': 'large'}}}]
        projected = retention.compact_attempt_relations(history)
        self.assertEqual(projected, [{'attempt': 1, 'child_run_id': 'old'},
            {'previous_child_run_id': 'older', 'previous_result': {'child_run': {'run_id': 'first'}}}])
