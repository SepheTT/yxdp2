"""Registry regression in private test schemas; no provider/network calls."""
from tests.support import test_env  # noqa: F401
from uuid import uuid4
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.api.deps import get_current_user, get_db
from app.api.v1 import llm_registry as api
from app.schemas.auth import CurrentUser
from app.services import llm_registry_service as registry, patient_record_models as records
from app.services.check_runner import llm as checker
from tests.unit import test_patient_record_api as fixtures


DEFAULT_MODEL = 'qwen3.8-27b'  # Synthetic default, not a production model constraint.


class IntegrationRegistryPG(unittest.TestCase):
    setUpClass = classmethod(fixtures.PatientRecordApiTests.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.PatientRecordApiTests.tearDownClass.__func__)
    connection = fixtures.PatientRecordApiTests.connection

    def setUp(self):
        with self.connection() as conn:
            conn.execute('DELETE FROM llm_task_routing')
            provider = registry.create_provider(conn, provider_name='synthetic-' + uuid4().hex,
                display_name='Synthetic', api_base='http://127.0.0.1:9/v1', api_key='synthetic-test-only')
            self.models = {}
            for name in (DEFAULT_MODEL, 'qwen3.6-35b-a3b'):
                self.models[name] = registry.create_model(conn, provider_id=provider['provider_id'],
                    model_alias='synthetic-' + uuid4().hex[:12], model_name=name,
                    display_name='Synthetic', capabilities=['chat'], is_default_chat=(name == DEFAULT_MODEL))['model_id']
            # Only the explicit synthetic default may seed missing routes.
            conn.execute("UPDATE llm_model_registry SET status='disabled',is_default_chat=false WHERE model_id NOT IN (%s,%s)",
                         tuple(self.models.values()))
        self.capacity = dict(accepted_input_tokens=200000, effective_input_tokens=180000,
                             output_tokens=16000, source='synthetic-test-only')

    def routes(self):
        with self.connection() as conn:
            return conn.execute('SELECT * FROM llm_task_routing ORDER BY task_name').fetchall(), registry.get_config_version(conn)

    def ensure_startup(self):
        # The same two hooks main.py executes, using a fresh DB connection each time.
        with self.connection() as conn:
            records.ensure_patient_record_task_routes(conn)
            checker.ensure_routes(conn)

    def test_fresh_database_seeds_once_then_keeps_admin_35b_across_startup_and_record_entries(self):
        self.ensure_startup()
        rows, _ = self.routes()
        self.assertEqual({r['task_name'] for r in rows}, set(records.TASKS + checker.TASKS))
        self.assertTrue(all(r['model_id'] == self.models[DEFAULT_MODEL] for r in rows))
        with self.connection() as conn:
            registry.upsert_task_route(conn, task_name=records.SKILL_RUN_TASK,
                model_id=self.models['qwen3.6-35b-a3b'], description='synthetic admin-approved route')
        before = self.routes()
        self.ensure_startup()
        self.assertEqual(self.routes(), before)
        with self.connection() as conn:
            for task in records.TASKS:
                if task == records.SKILL_RUN_TASK:
                    self.assertEqual(records.resolve_model(conn, task).model_name, 'qwen3.6-35b-a3b')
                else:
                    self.assertEqual(records.resolve_model(conn, task).model_name, DEFAULT_MODEL)
            for task in checker.TASKS:
                self.assertEqual(checker.resolve(conn, task).model_name, DEFAULT_MODEL)
        self.assertEqual(self.routes(), before)

    def test_explicit_other_model_resolves_and_wrong_capability_fails_without_repair(self):
        self.ensure_startup()
        for task, resolver in [(records.IDENTITY_TASK, records.resolve_model),
                               (checker.CELLS_TASK, checker.resolve)]:
            with self.subTest(task=task), self.connection() as conn:
                registry.upsert_task_route(conn, task_name=task, model_id=self.models['qwen3.6-35b-a3b'])
                target = resolver(conn, task)
                self.assertEqual(target.model_name, 'qwen3.6-35b-a3b')
                self.assertEqual(target.model_id, self.models['qwen3.6-35b-a3b'])
            before = self.routes()
            self.ensure_startup()
            self.assertEqual(self.routes(), before)
        with self.connection() as conn:
            conn.execute("UPDATE llm_task_routing SET capability='reasoning' WHERE task_name=%s", (checker.SCOPE_TASK,))
        before = self.routes()
        with self.connection() as conn, self.assertRaises(registry.ProviderNotConfigured):
            checker.resolve(conn, checker.SCOPE_TASK)
        self.assertEqual(self.routes(), before)

    def test_complete_explicit_routes_need_no_seed_model_and_missing_only_is_seeded(self):
        self.ensure_startup()
        with self.connection() as conn:
            conn.execute('UPDATE llm_task_routing SET model_id=%s', (self.models['qwen3.6-35b-a3b'],))
            conn.execute("UPDATE llm_model_registry SET status='disabled' WHERE model_id=%s", (self.models[DEFAULT_MODEL],))
        before = self.routes()
        self.ensure_startup()
        self.assertEqual(self.routes(), before)
        with self.connection() as conn:
            conn.execute('DELETE FROM llm_task_routing WHERE task_name=%s', (records.TYPE_TASK,))
        missing = self.routes()
        with self.connection() as conn, self.assertRaisesRegex(ValueError, 'PATIENT_RECORD_DEFAULT_CHAT_MODEL_NOT_REGISTERED'):
            records.ensure_patient_record_task_routes(conn)
        self.assertEqual(self.routes(), missing)
        with self.connection() as conn:
            conn.execute("UPDATE llm_model_registry SET status='enabled' WHERE model_id=%s", (self.models[DEFAULT_MODEL],))
        self.ensure_startup()
        after, _ = self.routes()
        previous = {r['task_name']: r for r in before[0]}
        for r in after:
            if r['task_name'] == records.TYPE_TASK:
                self.assertEqual(r['model_id'], self.models[DEFAULT_MODEL])
            else:
                self.assertEqual(r, previous[r['task_name']])

    def test_insert_conflict_keeps_concurrent_admin_route_and_version(self):
        # Reproduce the race: the ensure reader saw missing, then admin inserted.
        with self.connection() as conn:
            registry.upsert_task_route(conn, task_name=records.SKILL_RUN_TASK,
                                       model_id=self.models['qwen3.6-35b-a3b'])
        before = self.routes()
        with self.connection() as conn:
            self.assertFalse(registry.seed_task_route_if_missing(conn, task_name=records.SKILL_RUN_TASK,
                model_id=self.models[DEFAULT_MODEL]))
        self.assertEqual(self.routes(), before)

    def client(self, role='admin'):
        app = FastAPI()
        app.include_router(api.router, prefix='/api/v1')
        app.dependency_overrides[get_current_user] = lambda: CurrentUser('synthetic', role, 'test', 'test', 'standard')
        def db_conn():
            with self.connection() as conn:
                yield conn
        app.dependency_overrides[get_db] = db_conn
        return TestClient(app)

    def read_capacity(self):
        with self.connection() as conn:
            row = conn.execute('SELECT model_capacity, model_capacity IS NULL AS sql_null FROM llm_model_registry WHERE model_id=%s',
                               (self.models['qwen3.6-35b-a3b'],)).fetchone()
            return row, registry.get_config_version(conn)

    def test_admin_patch_omitted_preserves_explicit_null_restores_sql_null_and_version(self):
        client = self.client()
        url = '/api/v1/admin/llm/models/' + self.models['qwen3.6-35b-a3b']
        original, v0 = self.read_capacity()
        self.assertTrue(original['sql_null'])
        response = client.patch(url, json={'model_capacity': self.capacity}, headers={'If-Match': str(v0)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.read_capacity(), ({'model_capacity': self.capacity, 'sql_null': False}, v0 + 1))
        # A stale writer may not clear capacity.
        response = client.patch(url, json={'model_capacity': None}, headers={'If-Match': str(v0)})
        self.assertEqual(response.status_code, 412)
        response = client.patch(url, json={'display_name': 'Synthetic updated'}, headers={'If-Match': str(v0 + 1)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.read_capacity(), ({'model_capacity': self.capacity, 'sql_null': False}, v0 + 2))
        for invalid in ({}, {'accepted_input_tokens': -1}, {'unexpected': True}):
            response = client.patch(url, json={'model_capacity': invalid}, headers={'If-Match': str(v0 + 2)})
            self.assertEqual(response.status_code, 422)
            self.assertEqual(self.read_capacity()[1], v0 + 2)
        response = self.client('member').patch(url, json={'model_capacity': None})
        self.assertEqual(response.status_code, 403)
        response = client.patch(url, json={'model_capacity': None}, headers={'If-Match': str(v0 + 2)})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.read_capacity(), (original, v0 + 3))
        self.assertEqual(response.json()['data']['global_config_version'], v0 + 3)
