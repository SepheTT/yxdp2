"""Record-report runs expose one citation ID scheme (source_ref), not two.

The patient-record result contract only accepts source_ref basis claims, and
evidence-token finalization never runs for a record-bound run. So with the
evidence-token flag on, a record run must not mint evidence_token_id at all,
while non-record runs keep minting tokens exactly as before. Synthetic data only.
"""
from tests.support import test_env  # noqa: F401
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services import patient_record_result_contract as gate
from app.services.knowledge_source_projection_service import SCOPE_SKILL_KB, HostReceiptRegistry
from app.services.tool_runtime import search_skill_kb_tool as kb_tool
from app.services.tool_runtime.evidence_tokens import EvidenceTokenLedger
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext

_VERSION = {
    'skill_id': 'synthetic-skill',
    'tool_runtime_tools_json': {'schema_version': 'tool_runtime_tools_v1',
                                'enabled_tools': ['search_skill_kb']},
}
_HIT = {'content': '合成指南：术前核对用药时机。', 'source_ref': 'kbr_synthetic',
        'doc_title': '合成指南', 'page_no': 1, 'source_chunk_id': 'chunk-1'}


def _fake_execute(_args):
    return {'query': 'q', 'total': 1, 'results': [dict(_HIT)]}


class RecordRunSingleCitationIdTests(unittest.TestCase):
    def _tool_set(self, *, encounter_context):
        with patch.object(kb_tool, 'build_search_skill_kb_payload_executor', return_value=_fake_execute):
            builder = kb_tool.build_search_skill_kb_runtime_tool(
                None, skill_id='synthetic-skill', user_id='u', is_admin=False, kb_scope=None,
                linearrag_trace=[], bound_doc_ids=['doc'])
        dispatch = SandboxDispatchContext(None, [], [], lambda *_a, **_k: None, {}, dict(_VERSION),
                                          host_conn=object())
        run_ctx = RunToolContext(run_id='run-1', user_id='u', is_admin=False,
                                 encounter_context=encounter_context)
        settings = SimpleNamespace(tool_runtime_evidence_tokens_enabled=True)
        with patch.object(runtime, 'get_settings', return_value=settings), \
                patch.object(runtime, 'build_search_skill_kb_runtime_tool', return_value=builder):
            tools = runtime._build_tool_runtime_tool_set(run_ctx=run_ctx, dispatch_ctx=dispatch,
                                                         sandbox_available=False)
        return tools, dispatch

    def test_record_run_model_sees_only_source_ref(self):
        tools, dispatch = self._tool_set(encounter_context={'synthetic': True})
        self.assertIsNone(dispatch.evidence_ledger)
        payload = tools.dispatch('search_skill_kb', {'query': 'q'}).payload
        self.assertTrue(payload['ok'], payload)
        item = payload['results'][0]
        self.assertEqual(item['source_ref'], 'kbr_synthetic')
        self.assertNotIn('evidence_token_id', item)
        self.assertNotIn('evtk_', repr(payload))
        # Without a ledger the system prompt carries no token-only citation rule.
        self.assertEqual(runtime._build_evidence_token_contract_prompt(
            tools.schemas, evidence_contract_active=dispatch.evidence_ledger is not None), '')

    def test_non_record_run_still_mints_evidence_tokens(self):
        tools, dispatch = self._tool_set(encounter_context=None)
        self.assertIsInstance(dispatch.evidence_ledger, EvidenceTokenLedger)
        item = tools.dispatch('search_skill_kb', {'query': 'q'}).payload['results'][0]
        self.assertTrue(item['evidence_token_id'].startswith('evtk_'))
        self.assertIsNotNone(dispatch.evidence_ledger.resolve(item['evidence_token_id']))
        self.assertTrue(runtime._build_evidence_token_contract_prompt(tools.schemas,
                                                                      evidence_contract_active=True))

    def test_basis_ref_still_rejects_forged_or_foreign_tokens(self):
        foreign = EvidenceTokenLedger(run_id='other-run').mint_search_result(
            tool_name='search_skill_kb', query='q', result_index=0, result=dict(_HIT)).token_id
        for windowed in (False, True):
            registry = HostReceiptRegistry(request_id='run-1', scope=SCOPE_SKILL_KB, run_id='run-1')
            registry.windowed_delivery = windowed
            for ref in ('evtk_forged0000', foreign):
                with self.subTest(windowed=windowed, ref=ref):
                    self.assertEqual(gate._basis_ref(registry, 'run-1', {'source_ref': ref}),
                                     (None, 'basis_not_returned_this_run'))


if __name__ == '__main__':
    unittest.main()
