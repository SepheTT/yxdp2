"""Bounded source read cancellation and frozen authorization regression."""
import asyncio
import copy
import json
import os
import time
import unittest
from datetime import datetime, timedelta, timezone
from contextlib import nullcontext
from unittest.mock import patch, MagicMock
import psycopg
from app.services import agent_controlled_excerpt_tool_service as tool
from app.services import document_source_reading_service as reading
from app.services import source_read_lifecycle_service as lifecycle
from tests.unit import test_agent_controlled_excerpt_native_service as native_fixtures
from tests.unit import test_document_source_reading_service as reading_fixtures
from tests.unit import test_agent_composable_completion_loop as composable_fixtures


class EnhancedSourceDeadlineTests(unittest.TestCase):
    def test_early_deadline_failure_keeps_stage_and_known_consumption(self):
        fixture = composable_fixtures.ComposableCompletionLoopFixedTests(); fixture.setUp()
        invocation = copy.deepcopy(fixture.invocation)
        invocation['deadline_at'] = datetime.now(timezone.utc) + timedelta(seconds=4)
        tracker = lifecycle.Consumption(invocation, 'deadline-worker')
        tracker.bind_budget(reading.ReadingBudget())
        invocation['_host_source_read_tracker'] = tracker
        with patch.object(tool, '_execute_controlled_excerpt_tool', side_effect=tool.RetrievalDeadlineExceeded('source_read')), \
             patch.object(tool, '_prior_results', return_value=[]):
            result = tool._execute_with_measurement_failure(object(), invocation)
        self.assertFalse(result['ok'])
        self.assertEqual('source_read', result['publication_result']['retrieval_meta']['deadline_stage'])
        self.assertEqual('known', result['_host_state']['source_read_consumption_status'])
        self.assertNotIn('read_units', result['_host_state'])

    def test_deadline_failure_survives_commit_validation_as_retrieval_failed(self):
        from app.services.document_source_quote_publication_service import (
            STATUS_RETRIEVAL_FAILED,
            validate_controlled_excerpt_result_for_commit,
        )
        fixture = composable_fixtures.ComposableCompletionLoopFixedTests(); fixture.setUp()
        invocation = copy.deepcopy(fixture.invocation)
        invocation['deadline_at'] = datetime.now(timezone.utc) + timedelta(seconds=4)
        with patch.object(tool, '_execute_controlled_excerpt_tool', side_effect=tool.RetrievalDeadlineExceeded('provider_retrieval')), \
             patch.object(tool, '_prior_results', return_value=[]):
            result = tool._execute_with_measurement_failure(object(), invocation)
        _, context, _ = tool._contract(invocation)
        committed = validate_controlled_excerpt_result_for_commit(result['publication_result'], context=context)
        self.assertEqual(STATUS_RETRIEVAL_FAILED, committed['publication']['status'])
        self.assertEqual('provider_retrieval', committed['retrieval_meta']['deadline_stage'])
        self.assertIn('retrieval_deadline_exceeded', committed['retrieval_meta']['limitations'])

    def test_unit_validation_sql_cancels_before_tool_deadline_with_known_consumption(self):
        fixture = native_fixtures.NativeControlledExcerptFixedEvidenceTests(); fixture.setUp()
        invocation = copy.deepcopy(fixture.invocation)
        invocation['deadline_at'] = datetime.now(timezone.utc) + timedelta(seconds=2.12)
        tracker = lifecycle.Consumption(invocation, 'deadline-worker')
        invocation['_host_source_read_tracker'] = tracker

        def interrupted_read(**kwargs):
            budget = kwargs['budget']; budget.begin(); budget.consume(73, per_call_remaining=100)
            kwargs['conn'].execute('SELECT pg_sleep(1)')
            self.fail('the guarded SQL must be cancelled')

        started = time.monotonic()
        with psycopg.connect(os.environ['TEST_PG_DSN'], row_factory=psycopg.rows.dict_row) as conn, \
             patch.object(tool, '_prior_results', return_value=[]), \
             patch.object(tool, '_measured_model_input_bytes', return_value=100), \
             patch.object(tool, 'get_settings', return_value=fixture._settings()), \
             patch('app.services.document_dual_layer_rag_service.retrieve_dual_layer_candidates', return_value=([fixture.unit], {'retrieval_status':'complete'})), \
             patch.object(tool, 'revalidate_query_candidates_before_model', return_value=[fixture.unit]), \
             patch.object(tool, 'prepare_small_document_query_read', return_value=None), \
             patch.object(tool, 'prepare_query_read', side_effect=interrupted_read):
            invocation['deadline_at'] = datetime.now(timezone.utc) + timedelta(seconds=2.12)
            started = time.monotonic()
            result = tool.execute_controlled_excerpt_tool(conn, invocation)
            self.assertEqual(conn.execute('SELECT 1 AS value').fetchone()['value'], 1)  # cancellation restored the transaction
        self.assertLess(time.monotonic() - started, 0.9)
        self.assertLess(datetime.now(timezone.utc), invocation['deadline_at'])
        self.assertEqual('retrieval_failed', result['publication_result']['publication']['status'])
        meta = result['publication_result']['retrieval_meta']
        self.assertEqual('unit_validation', meta['deadline_stage'])
        self.assertIn('retrieval_deadline_exceeded', meta['limitations'])
        self.assertEqual('known', tracker.snapshot()['status'])
        self.assertEqual(73, tracker.snapshot()['cumulative']['consumed_bytes'])
        self.assertNotIn('units', result)

    def test_actual_invocation_deadline_bounds_embedding_and_submits_early(self):
        fixture = native_fixtures.NativeControlledExcerptFixedEvidenceTests(); fixture.setUp()
        invocation = copy.deepcopy(fixture.invocation)
        invocation['deadline_at'] = datetime.now(timezone.utc) + timedelta(seconds=4)
        with patch.object(tool, '_execute_controlled_excerpt_tool', return_value={}) as call:
            tool._execute_with_measurement_failure(object(), invocation)
        self.assertLess(invocation['_host_source_work_deadline'], time.monotonic() + 2.01)
        self.assertGreater(invocation['_host_source_work_deadline'], time.monotonic() + 1.8)
        self.assertLess(tool._measurement_remaining_seconds(invocation), 3.0)
        call.assert_called_once()

    def test_batch_resolver_is_call_local_and_still_rejects_version_and_identity_drift(self):
        conn = object(); auth = object(); context = reading_fixtures._context()
        with patch('app.services.document_retrieval_gateway.resolve_retrieval_scope', return_value=reading_fixtures._scope()) as resolve:
            scoped = reading.query_scope_resolver(conn, [context], auth)
            for _ in range(3):
                reading._resolve_bound_canonical_scope(conn, context=context, authorization_context=auth, resolve_fn=scoped)
            self.assertEqual(resolve.call_count, 1)
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'version_changed'):
                reading._resolve_bound_canonical_scope(conn, context={**context, 'parse_run_id':'other'}, authorization_context=auth, resolve_fn=scoped)
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'identity_changed'):
                reading._resolve_bound_canonical_scope(conn, context={**context, 'document_title':'other'}, authorization_context=auth, resolve_fn=scoped)
            with self.assertRaises(reading.DocumentSourceReadingError):
                scoped(conn, object(), {})
            second = reading.query_scope_resolver(conn, [context], auth)
            reading._resolve_bound_canonical_scope(conn, context=context, authorization_context=auth, resolve_fn=second)
            self.assertEqual(resolve.call_count, 2)
            # Availability takes a fresh batch after reads: concurrent source
            # replacement cannot inherit the earlier reading-stage snapshot.
            resolve.return_value = reading_fixtures._scope(parse='replaced')
            availability = reading.query_scope_resolver(conn, [context], auth)
            with self.assertRaisesRegex(reading.DocumentSourceReadingError, 'version_changed'):
                reading._resolve_bound_canonical_scope(conn, context=context, authorization_context=auth, resolve_fn=availability)

    def test_sse_start_uses_frozen_enhanced_mode(self):
        from app.api.v1.chat import _handle_pi_default_agent_turn
        async def initial():
            stream = _handle_pi_default_agent_turn(turn_id='t',client_message_id='c',request=MagicMock())
            try: return await anext(stream)
            finally: await stream.aclose()
        with patch('app.api.v1.chat.get_conn', return_value=nullcontext(object())), \
             patch('app.api.v1.chat.fetch_one', return_value={'dispatch_context_json':{'answer_mode':'enhanced'}}), \
             patch('app.services.source_qa_service.is_source_turn', return_value=False), \
             patch('app.services.agent_runtime_node_client.AgentRuntimeNodeClient', return_value=MagicMock()):
            event = asyncio.run(initial())
        self.assertIn('"mode": "enhanced"', event)
        self.assertNotIn('"mode": "default_agent_chat"', event)
