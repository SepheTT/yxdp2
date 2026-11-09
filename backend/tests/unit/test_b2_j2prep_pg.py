"""Ordinary member B1/API chain with synthetic in-memory acceptance, no model."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import os
from pathlib import Path
from unittest.mock import patch

from backend.tests.unit import test_b2_junction1_pg as junction1
from app.services import runtime_capability_catalog_service as catalog
from app.schemas.runtime_capability_catalog import AcceptanceIndex, AcceptanceRef, EntryRef


class Junction2MemberPG(junction1.Junction1PG):
    def setUp(self):
        super().setUp()
        with self.connection() as conn:
            conn.execute("UPDATE users SET role='member' WHERE user_id=%s", (self.owner,))
        self.http.close()
        self.http = self.enterContext(self.client(role='member'))
        # Synthetic passed proofs are process-local fixtures only. Never mutate
        # deployed acceptance, and derive exact hashes from this current tree.
        policy, _ = catalog._load_catalog_metadata()
        with patch.object(catalog, '_catalog_hash', wraps=catalog._catalog_hash) as hashes:
            admin = catalog.build_runtime_capability_catalog(role='admin', include_resources=False)
        deps = next(c.args[0]['dependencies'] for c in hashes.call_args_list if 'entry' in c.args[0])
        records = [AcceptanceRef(record_id='SYNTHETIC-J2:' + b['id'], kind='real_data',
            entry_ref=EntryRef(**{k:e[k] for k in ('id','version','variant') if k in e}),
            binding_ref=b['id'], status='passed', code_revision='SYNTHETIC-NOT-ACCEPTANCE',
            implementation_hash=b['implementation_hash'], dependencies=deps,
            dataset_ref='tests/fixtures/synthetic', protocol_ref='tests/fixtures/synthetic',
            result_ref='tests/fixtures/synthetic', result_hash='0'*64,
            approved_by='SYNTHETIC-TEST-ONLY', approved_at='2026-11-09T00:00:00Z')
            for e in admin['entries'] for b in e['bindings']]
        index = AcceptanceIndex(schema_version='runtime_capability_acceptance_v1', records=records)
        self.guards.enter_context(patch.object(catalog, '_load_catalog_metadata', return_value=(policy, index)))
        self.phases = []

    def model(self, messages, tools, **kwargs):
        from app.api.v1.skill_test import _project_saved_version_preview
        run_id = kwargs['source_context']['general_run_id']
        with self.connection() as conn:
            value = _project_saved_version_preview(conn, run_id, user_id=self.owner, is_admin=False)
        progress = value['packet_progress']
        self.assertIsNone(progress['completion'])
        self.phases.append(dict(run_id=run_id, progress=deepcopy(progress)))
        return super().model(messages, tools, **kwargs)

    def test_member_b1_two_domains_and_persisted_phases(self):
        from app.api.v1.skill_test import _project_saved_version_preview
        from app.services import workflow_v2_iteration_store as store
        claim = store.claim_packet
        claimed = []
        def observe_claim(conn, item):
            value = claim(conn, item)
            # Poll the committed claim BEFORE begin_packet_call: its newest
            # attempt has no logical_calls/packet_responses yet.
            with self.connection() as reader:
                p = _project_saved_version_preview(reader, item['parent_run_id'], user_id=self.owner, is_admin=False)['packet_progress']
            self.assertEqual(p['stage'], 'judgement')
            self.assertEqual(p['stages'][3]['requested_pages'], 0)
            claimed.append(p)
            return value
        with patch.object(store, 'claim_packet', observe_claim):
            super().test_two_authored_versions_reach_real_preview_and_partial_report_readback()
        self.assertEqual(len(claimed), 2)
        run_ids = list(dict.fromkeys(p['run_id'] for p in self.phases))
        self.assertEqual(len(run_ids), 2)
        for run_id in run_ids:
            live = [p['progress']['stage'] for p in self.phases if p['run_id'] == run_id]
            self.assertEqual(live, ['narrative', 'judgement', 'followup'])
            detail = self.http.get('/api/v1/skill-editor/previews/' + run_id)
            self.assertEqual(detail.status_code, 200, detail.text)
            progress = detail.json()['packet_progress']
            self.assertEqual(progress['stage'], 'finished')
            self.assertEqual(progress['completion']['status'], 'partial')
            self.assertEqual(progress['completion']['uncompleted_pairs'], 1)
            self.assertEqual(progress['stages'][3]['requested_pages'], 1)
            self.assertEqual(progress['stages'][3]['response_pages'], 1)
            with self.connection() as conn:
                events = conn.execute("SELECT payload_json FROM general_run_events WHERE run_id=%s AND event_type='packet_stage' ORDER BY seq", (run_id,)).fetchall()
            self.assertEqual([json.loads(e['payload_json'])['stage'] for e in events], ['source_read', 'narrative', 'summarizing'])
        if dest := os.environ.get('B2_JUNCTION1_EVIDENCE'):
            Path(dest, 'member-progress.json').write_text(json.dumps(dict(
                actor_role='member', runs=run_ids, live_phases=self.phases,
                claimed_before_first_call=claimed,
                actual_model_calls=0, acceptance='synthetic process-local proofs, not real-data acceptance'), ensure_ascii=False, indent=2)+'\n')
