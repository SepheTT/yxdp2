"""Approved platform counting, synthetic inputs only; no model transport."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from tokenizers import Tokenizer, models, pre_tokenizers

from app.core.storage import LocalStorageBackend
from app.services import packet_tokenizer_assets as assets, packet_v2_contract as contract
from app.services.packet_v2_capacity import count_request, freeze_capacity
from tests.support.packet_v2 import frozen, version, ROUTE
from tests.unit.test_b2_junction1 import approved_capacity


class PlatformTokenizerTests(unittest.TestCase):
    def setUp(self):
        self.guards = ExitStack()
        self.addCleanup(self.guards.close)
        root = self.guards.enter_context(tempfile.TemporaryDirectory())
        self.storage = LocalStorageBackend(Path(root))
        self.guards.enter_context(patch.object(assets, 'get_storage', return_value=self.storage))
        self.encoder = Tokenizer(models.WordLevel({'[UNK]':0, 'hello':1, 'world':2, '合成':3}, unk_token='[UNK]'))
        self.encoder.pre_tokenizer = pre_tokenizers.Whitespace()
        self.data = self.encoder.to_str().encode()
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.ref = self.register()
        self.capacity = approved_capacity()
        self.capacity['packet_v2'].update(platform_tokenizer=deepcopy(self.ref), tokenizer_sha256=self.sha)
        self.capacity['packet_v2']['authoring_defaults']['tokenizer'] = deepcopy(self.ref)
        self.runtime = contract.RuntimeConfig.model_validate(dict(
            self.capacity['packet_v2']['authoring_defaults'], model=ROUTE['model_name'])).model_dump()
        self.target = SimpleNamespace(**ROUTE, model_capacity=self.capacity)

    def register(self, **kwargs):
        values = dict(sha256=self.sha, chat_template_identity='synthetic-template/v1', registered_by='admin-one')
        values.update(kwargs)
        return assets.register_tokenizer_asset(self.data, **values)

    def snapshot(self):
        v = version()
        v['skill_config']['packet_runtime'] = deepcopy(self.runtime)
        v['authoring_meta']['form_source'] = dict(runtime_bridge=dict(generation_key='synthetic'))
        from app.services.per_check_packet_contract import freeze_packet_version
        return freeze_packet_version(v, run_id='synthetic-run', content_hash='synthetic-content',
            route_identity=dict(**ROUTE, capacity_contract=freeze_capacity(self.target, self.runtime)))

    def test_shared_file_registration_is_immutable_and_not_a_bundle_copy(self):
        artifact = assets.resolve_tokenizer_asset(self.ref)
        self.assertEqual(artifact['reference'], self.ref)
        self.assertEqual(self.register(registered_by='admin-two'), self.ref)
        manifest = next(Path(self.storage.base_dir).rglob('pta_*.json'))
        self.assertEqual(json.loads(manifest.read_bytes())['registered_by'], 'admin-one')
        other = self.register(chat_template_identity='another-template/v1')
        self.assertNotEqual(other['asset_id'], self.ref['asset_id'])
        self.assertEqual(assets.resolve_tokenizer_asset(other)['path'], artifact['path'])
        self.assertEqual(len(list(Path(self.storage.base_dir).glob('platform/tokenizers/blobs/*'))), 1)
        self.assertNotIn('bundle_path', self.ref)

    def test_identity_hash_registration_and_missing_asset_are_rejected(self):
        for change in (dict(asset_id='pta_'+'0'*64), dict(sha256='0'*64),
                       dict(chat_template_identity='unregistered-template')):
            with self.subTest(change=change), self.assertRaises(ValueError):
                assets.resolve_tokenizer_asset(dict(self.ref, **change))
        with self.assertRaisesRegex(ValueError, 'hash_invalid'):
            self.register(sha256='0'*64)
        with self.assertRaisesRegex(ValueError, 'format_invalid'):
            assets.register_tokenizer_asset(b'{}', sha256=hashlib.sha256(b'{}').hexdigest(),
                chat_template_identity='synthetic', registered_by='admin')
        manifest = next(Path(self.storage.base_dir).rglob('pta_*.json'))
        manifest.unlink()
        with self.assertRaisesRegex(ValueError, 'unavailable_unapproved'):
            freeze_capacity(self.target, self.runtime)

    def test_file_corruption_rejected_at_freeze_and_every_count(self):
        f = self.snapshot()
        path = Path(f['tokenizer_artifact']['path'])
        path.chmod(0o644)
        path.write_bytes(b'corrupt')
        for call in (lambda: contract.freeze_tokenizer({}, self.runtime),
                     lambda: freeze_capacity(self.target, self.runtime),
                     lambda: count_request(f, [dict(role='user', content='hello')])):
            with self.assertRaisesRegex(ValueError, 'hash_invalid'):
                call()
        with self.assertRaisesRegex(ValueError, 'immutable'):
            self.register()

    def test_invalid_registration_or_blank_template_is_unapproved(self):
        manifest = next(Path(self.storage.base_dir).rglob('pta_*.json'))
        manifest.chmod(0o644)
        for invalid in (b'[]', b'{}', b'\xff'):
            manifest.write_bytes(invalid)
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                freeze_capacity(self.target, self.runtime)
        for identity in ('', '   '):
            with self.subTest(identity=identity), self.assertRaises(ValidationError):
                self.register(chat_template_identity=identity)

    def test_registered_but_unapproved_reference_or_template_cannot_execute(self):
        for change in (dict(platform_tokenizer=None), dict(tokenizer_sha256='0'*64),
                       dict(chat_template_identity='other-template')):
            capacity = deepcopy(self.capacity)
            capacity['packet_v2'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                freeze_capacity(SimpleNamespace(model_capacity=capacity), self.runtime)
        runtime = deepcopy(self.runtime)
        runtime['tokenizer'] = self.register(chat_template_identity='another-template/v1')
        with self.assertRaisesRegex(ValueError, 'not_approved'):
            freeze_capacity(self.target, runtime)

    def test_new_authoring_uses_platform_default_and_old_null_stays_bytes(self):
        with patch('app.services.llm_registry_service.resolve_provider_for_exact_task_route', return_value=self.target):
            self.assertEqual(contract.authoring_bridge_runtime(None, user_id='member', is_admin=False), self.runtime)
        f = self.snapshot()
        legacy = frozen()
        messages = [dict(role='system', content='合成 hello'), dict(role='user', content='hello world '*1000)]
        expected = math.ceil(1.02*(sum(len(self.encoder.encode(m['content']).ids) for m in messages)+64))+2048
        self.assertEqual(count_request(f, messages)['input_upper_tokens'], expected)
        byte_expected = math.ceil(1.02*(len(json.dumps(messages, ensure_ascii=False, separators=(',', ':')).encode())+64))+2048
        self.assertEqual(count_request(legacy, messages)['input_upper_tokens'], byte_expected)
        old_runtime = deepcopy(self.runtime)
        old_runtime.pop('tokenizer')
        self.assertEqual(freeze_capacity(self.target, old_runtime)['tokenizer_identity'], 'utf8-byte-upper/v1')
        v = version(); v['authoring_meta']['form_source'] = dict(runtime_bridge=True)
        with self.assertRaisesRegex(ValueError, 'regenerate_required'):
            contract.validate_bridge_approval(v, old_runtime, ROUTE, f['capacity_contract'])

    def test_preparation_judgement_and_receipts_share_full_frozen_identity(self):
        f = self.snapshot()
        stage = contract.extraction_snapshot(f)
        for value in (f, stage):
            self.assertEqual(value['tokenizer_artifact']['reference'], self.ref)
            self.assertEqual(value['capacity_contract']['tokenizer_reference'], self.ref)
            receipt = count_request(value, [dict(role='user', content='合成 hello world')])
            self.assertEqual(receipt['tokenizer_identity'], self.sha)
            self.assertEqual(receipt['chat_template_identity'], self.ref['chat_template_identity'])
        from app.services.packet_narrative_preparation import preparation_key, plan
        from tests.unit.test_packet_narrative import source, column
        planned = plan(f, [source('合成 hello world。')], [column()])
        self.assertEqual(planned['segments'][0]['request']['capacity_receipt'],
            count_request(stage, planned['segments'][0]['request']['messages']))
        kwargs = dict(isolation_domain='synthetic', record_ref='synthetic')
        before = preparation_key(f, dict(plan_hash='synthetic'), **kwargs)
        changed = deepcopy(f)
        changed['extract_profile']['capacity_contract']['tokenizer_identity'] = 'utf8-byte-upper/v1'
        self.assertNotEqual(before, preparation_key(changed, dict(plan_hash='synthetic'), **kwargs))
        # Same tokenizer bytes, different approved template: no stale preparation.
        other = self.register(chat_template_identity='another-template/v1')
        capacity = deepcopy(self.capacity)
        capacity['packet_v2'].update(platform_tokenizer=other, chat_template_identity=other['chat_template_identity'])
        capacity['packet_v2']['authoring_defaults']['tokenizer'] = other
        changed = deepcopy(f)
        changed['runtime_config']['tokenizer'] = other
        changed['tokenizer_artifact'] = assets.resolve_tokenizer_asset(other)
        changed['capacity_contract'] = freeze_capacity(SimpleNamespace(model_capacity=capacity), changed['runtime_config'])
        changed['extract_profile'] = contract.extract_profile(changed)
        other_plan = plan(changed, [source('合成 hello world。')], [column()])
        self.assertNotEqual(planned['plan_hash'], other_plan['plan_hash'])
        self.assertNotEqual(preparation_key(f, planned, **kwargs), preparation_key(changed, other_plan, **kwargs))
        for key in ('runtime_config', 'tokenizer_artifact', 'capacity_contract'):
            changed = deepcopy(f)
            if key == 'runtime_config': changed[key]['tokenizer'] = None
            elif key == 'tokenizer_artifact': changed[key]['reference']['asset_id'] = 'pta_'+'0'*64
            else: changed[key].pop('tokenizer_reference')
            with self.subTest(key=key), self.assertRaises(ValueError):
                count_request(changed, [dict(role='user', content='hello')])

    def test_authors_cannot_inject_tokenizer_paths_or_runtime_in_confirmation(self):
        from app.schemas.authoring_form import BridgeConfirmation
        from tests.unit.test_authoring_runtime_bridge import checkpoint, confirmation
        cp = checkpoint('medication')
        c = confirmation(cp)
        for key in ('tokenizer', 'packet_runtime', 'platform_tokenizer'):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                BridgeConfirmation.model_validate(dict(c, **{key:self.ref}))
        for key in ('path', 'storage_key', 'bundle_path'):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                assets.PlatformTokenizerReference.model_validate(dict(self.ref, **{key:'/tmp/arbitrary'}))


    def test_member_registration_denied_admin_etag_gated_and_no_generation(self):
        from app.api import deps
        from app.api.v1 import llm_registry as api
        from app.schemas.auth import CurrentUser
        app = FastAPI(); app.include_router(api.router)
        user = CurrentUser('synthetic-admin', 'admin', 'Synthetic', 'debug')
        app.dependency_overrides[deps.get_db] = lambda: None
        app.dependency_overrides[deps.get_current_user] = lambda: user
        self.guards.enter_context(patch.object(api, '_require_phase0'))
        self.guards.enter_context(patch.object(api, '_require_tls'))
        self.guards.enter_context(patch.object(api, 'get_config_version', return_value=7))
        client = self.guards.enter_context(TestClient(app))
        body = dict(sha256=self.sha, chat_template_identity='synthetic-template/v1', count_policy=assets.COUNT_POLICY)
        for role, headers, expected in (('member', {'If-Match':'7'}, 403),
                ('admin', {}, 422), ('admin', {'If-Match':'6'}, 412), ('admin', {'If-Match':'7'}, 200)):
            user.role = role
            response = client.post('/admin/llm/tokenizer-assets', data=body,
                files={'file':('tokenizer.json', self.data, 'application/json')}, headers=headers)
            self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(response.json()['data']['tokenizer'], self.ref)
        update = self.guards.enter_context(patch.object(api, 'update_model', return_value=dict(global_config_version=8)))
        self.guards.enter_context(patch.object(api, 'phase0_status', return_value={}))
        for headers, expected in (({}, 428), ({'If-Match':'6'}, 412), ({'If-Match':'7'}, 200)):
            response = client.patch('/admin/llm/models/synthetic', json={'model_capacity':self.capacity}, headers=headers)
            self.assertEqual(response.status_code, expected, response.text)
        self.assertEqual(update.call_count, 1)
        for capacity in (None, approved_capacity()):
            self.assertEqual(client.patch('/admin/llm/models/synthetic', json={'model_capacity':capacity}).status_code, 428)
        user.role = 'member'
        self.assertEqual(client.patch('/admin/llm/models/synthetic', json={'model_capacity':self.capacity}, headers={'If-Match':'7'}).status_code, 403)

    def test_registry_rejects_missing_asset_before_any_database_write(self):
        from app.services import llm_registry_service as registry
        model = dict(model_alias='synthetic', model_name='synthetic', display_name='synthetic')
        unapproved = deepcopy(self.capacity)
        unapproved['packet_v2']['platform_tokenizer'] = None
        with patch.object(registry, 'fetch_one', return_value=model), patch.object(registry, 'execute') as write:
            with self.assertRaisesRegex(ValueError, 'tokenizer_not_approved'):
                registry.update_model(None, 'synthetic', model_capacity=unapproved)
            write.assert_not_called()
        next(Path(self.storage.base_dir).rglob('pta_*.json')).unlink()
        with patch.object(registry, 'fetch_one', return_value=model), patch.object(registry, 'execute') as write:
            with self.assertRaisesRegex(ValueError, 'unavailable_unapproved'):
                registry.update_model(None, 'synthetic', model_capacity=self.capacity)
            write.assert_not_called()


class TokenizerRegistryPGTests(unittest.TestCase):
    # Reuse the existing private-schema fixture, never the business database.
    from tests.unit.test_authoring_form_pg import AuthoringFormPGTests as _pg
    setUpClass = classmethod(_pg.setUpClass.__func__)
    tearDownClass = classmethod(_pg.tearDownClass.__func__)
    connection = _pg.connection
    register = PlatformTokenizerTests.register
    setUp = PlatformTokenizerTests.setUp

    def test_approval_and_null_rollback_increment_versions_and_preserve_snapshots(self):
        from app.api.v1 import llm_registry as api
        from app.services import llm_registry_service as registry
        from fastapi import HTTPException
        old = approved_capacity()
        with self.connection() as conn:
            conn.execute("""INSERT INTO llm_provider(provider_id,provider_name,display_name,provider_type,
                api_base,api_key_cipher,api_key_kid,status) VALUES('synthetic','synthetic','Synthetic',
                'openai_compatible','http://127.0.0.1:9/v1','unused-test','unused-test','enabled')""")
            created = registry.create_model(conn, provider_id='synthetic', model_alias='synthetic',
                model_name='synthetic', display_name='Synthetic', capabilities=['chat'], model_capacity=old)
            mid, before = created['model_id'], created['global_config_version']
            with patch.object(api, '_require_tls'), patch.object(api, '_require_phase0'), patch.object(api, 'phase0_status', return_value={}):
                approved = api.api_update_model(mid, api.ModelUpdate(model_capacity=self.capacity),
                    None, conn=conn, _current_user=None, if_match=str(before))
                after = json.loads(approved.body)['data']['global_config_version']
                self.assertEqual(after, before+1)
                stored = conn.execute('SELECT model_capacity FROM llm_model_registry WHERE model_id=%s', (mid,)).fetchone()['model_capacity']
                self.assertEqual(stored['packet_v2']['authoring_defaults']['tokenizer'], self.ref)
                with self.assertRaises(HTTPException) as stale:
                    api.api_update_model(mid, api.ModelUpdate(model_capacity=old),
                        None, conn=conn, _current_user=None, if_match=str(before))
                self.assertEqual(stale.exception.status_code, 412)
                self.assertEqual(registry.get_config_version(conn), after)
                rollback = deepcopy(stored)
                rollback['packet_v2'].update(platform_tokenizer=None, tokenizer_sha256=None)
                rollback['packet_v2']['authoring_defaults']['tokenizer'] = None
                response = api.api_update_model(mid, api.ModelUpdate(model_capacity=rollback),
                    None, conn=conn, _current_user=None, if_match=str(after))
                self.assertEqual(json.loads(response.body)['data']['global_config_version'], after+1)
            snapshots = conn.execute('SELECT config_version,snapshot_json FROM llm_config_snapshot ORDER BY config_version').fetchall()
            saved = {r['config_version']:next(m['model_capacity'] for m in r['snapshot_json']['models'] if m['model_id']==mid) for r in snapshots}
            self.assertIsNone(saved[before]['packet_v2']['authoring_defaults']['tokenizer'])
            self.assertEqual(saved[after]['packet_v2']['authoring_defaults']['tokenizer'], self.ref)
            self.assertIsNone(saved[after+1]['packet_v2']['authoring_defaults']['tokenizer'])
            defaults = saved[after+1]['packet_v2']['authoring_defaults']
            runtime = contract.RuntimeConfig.model_validate(dict(defaults, model='synthetic')).model_dump()
            self.assertEqual(freeze_capacity(SimpleNamespace(model_capacity=saved[after+1]), runtime)['tokenizer_identity'], 'utf8-byte-upper/v1')
