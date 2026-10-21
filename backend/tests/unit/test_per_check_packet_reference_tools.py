"""Packet reports apply the same host reference checks as ordinary item runs."""
from tests.support import test_env  # noqa: F401
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import per_check_packet_service as packets
from app.services.check_items_contract import COLUMNS, bind_table_input, declaration, validate_saved
from app.services.common_result_exit_service import verify_submission
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.tool_loop_budget import ToolLoopBudget
from tests.unit.test_table_check_items import obj, version


class PacketReferenceFinalizationTests(unittest.TestCase):
    def test_packet_without_reference_tools_keeps_original_judgement(self):
        for tools in (['check_drug_interactions'], ['read_drug_label'],
                      ['check_drug_interactions', 'read_drug_label']):
            with self.subTest(tools=tools):
                v = version(2)
                v['output_schema']['result_contract']['checks'][0]['no_concern_requires_tools'] = tools
                acc = TableRowAccumulator(run_id='r', item_contract=declaration(v))
                message = bind_table_input(acc, obj(), conn=None, user_id='actor',
                    budget=ToolLoopBudget(SimpleNamespace()), steps=[], version_id='sv')
                acc.item_input.delivery.input_sent([message])
                source_ref, window = next(iter(acc.registry.delivery_windows.items()))
                oid = acc.item_snapshot['object_ids'][0]
                rows = [dict(cells=dict(object_id=oid, check_id=c, conclusion_code='no_concern',
                    conclusion='未见可疑', reason='【未见可疑】合成检查已完成', recommendation=''),
                    basis=[dict(source_ref=source_ref, quote=window['text'])])
                    for c in acc.item_snapshot['check_ids']]
                acc.append(dict(columns=COLUMNS, start_row=0, rows=rows))
                self.assertEqual(len(acc.item_rows), 2)
                self.assertTrue(all(i['conclusion_code'] == 'no_concern' for i in acc.item_rows.values()))

                with patch.object(packets.store, 'packet_items', return_value=[]):
                    result = packets.finish_packets(None, acc, v, acc.item_snapshot,
                        acc.item_rows, acc.item_findings, {}, {}, None, {})

                report = result['output_object']
                validate_saved(report, snapshot=acc.item_snapshot)
                item, unchanged = report['items']
                finding = report['evidence_floor']['findings'][0]
                self.assertEqual(result['status'], 'success')
                # Packets do not deliver reference tools: no enhancement, the original judgement stands.
                self.assertEqual(result['verification_status'], 'verified')
                self.assertEqual(item['conclusion_code'], 'no_concern')
                self.assertEqual(item['host_reference_checks'],
                    {tool: dict(called=False, unverified=[], hit=False) for tool in tools})
                self.assertFalse(any(g.startswith('reference_tool_') for g in item['gap_reasons']))
                self.assertEqual(finding['gap_reasons'], item['gap_reasons'])
                self.assertEqual(unchanged['conclusion_code'], 'no_concern')
                self.assertEqual(report['completion']['counts']['no_concern'], 2)
                self.assertEqual(result['trace']['evidence_floor'], report['evidence_floor'])
                self.assertTrue(verify_submission(result, run_id='r', version_id='sv',
                    original_input={}, check_input=True))
