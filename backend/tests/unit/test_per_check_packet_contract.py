"""PACK-PR1: synthetic declarations; no executor/model/retrieval acceptance."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import hashlib
import json
import unittest
from unittest.mock import patch

from app.services import per_check_packet_contract as packet
from app.schemas.general_authoring import OrganizedTableCheck, SkillDraftSpec
from tests.support.retired_check_items_fixture import CheckDeclaration
from tests.support.retired_check_items_fixture import table_check_declaration
from app.services.material_blocks.templates import normalize_material_config
from app.services.general_authoring_service import _draft_skill_config
from app.services.general_task_service import build_inputs_snapshot, build_skill_version_snapshot, freeze_packet_run_options
from app.services.patient_record_publish_service import version_fingerprint
from app.services.skill_config_service import normalize_skill_config


def version():
    check = dict(check_id='one', label='检查一个字段', instruction='只按用户明写要求核对',
        source_quote='只按用户明写要求核对', focus_fields=[], references=[], aspects=['完整性'],
        input_scope=dict(complete_object=True))
    return dict(skill_version_id='v1', runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
        evidence_required=True, authoring_meta_json=dict(evidence_required=True),
        skill_config=dict(packet_execution=dict(mode=packet.MODE, packet_spec_version=1),
            table_review_contract='frozen_table_items_v1', shared_instructions='按原文核对'),
        logic_notes='只按用户明写要求核对', input_schema=dict(fields=[dict(key='input', type='text', required=True)]),
        output_schema=dict(result_contract=table_check_declaration([check])))


class PacketContracts(unittest.TestCase):
    def freeze(self, v=None, **kwargs):
        return packet.freeze_packet_version(v or version(), run_id='r1', content_hash='content', **kwargs)

    def test_absent_declaration_is_noop_even_for_legacy_shape(self):
        v = dict(runtime_mode='default', skill_config={})
        original = deepcopy(v)
        self.assertFalse(packet.packet_enabled(v))
        self.assertIsNone(packet.validate_packet_declaration(v))
        self.assertIsNone(packet.freeze_packet_version(v, run_id='r', content_hash=''))
        options = {'old': []}
        freeze_packet_run_options(v, 'r', options)
        self.assertEqual(options, {'old': []})
        self.assertEqual(v, original)
        self.assertNotIn('packet_execution', build_skill_version_snapshot(v))
        for raw in (None, 'null', '{}'):
            legacy = dict(runtime_mode='default', skill_config_json=raw)
            with self.subTest(raw=raw):
                self.assertFalse(packet.packet_enabled(legacy))
                self.assertIsNone(packet.validate_packet_declaration(legacy))
                options = {'old': []}
                freeze_packet_run_options(legacy, 'r', options)
                self.assertEqual(options, {'old': []})

    def test_missing_optional_fields_leave_legacy_serialization_identical(self):
        check = table_check_declaration([dict(check_id='one', label='项', instruction='核对')])['checks'][0]
        self.assertEqual(CheckDeclaration.model_validate(check).model_dump(), check)
        organized = dict(label='项', instruction='核对', source_quote='核对', no_concern_basis_roles=['object_original'])
        self.assertEqual(OrganizedTableCheck.model_validate(organized).model_dump(), organized)

    def test_absent_packet_preserves_legacy_dto_role_sequence_normalization(self):
        organized = dict(label='项', instruction='核对', source_quote='核对',
            no_concern_basis_roles=('object_original',))
        self.assertEqual(OrganizedTableCheck.model_validate(organized).model_dump(),
            {**organized, 'no_concern_basis_roles': ['object_original']})
        check = dict(check_id='one', label='项', instruction='核对',
            assessed_basis_roles=('object_original', 'reference_original'),
            scope_basis_roles=('object_original',))
        self.assertEqual(CheckDeclaration.model_validate(check).model_dump(),
            {**check, 'assessed_basis_roles': ['object_original', 'reference_original'],
             'scope_basis_roles': ['object_original']})

    def test_pending_content_does_not_change_legacy_prompt_or_v1_roles(self):
        from app.services.check_items_contract import item_prompt
        contract = version()['output_schema']['result_contract']
        old = deepcopy(contract)
        for c in old['checks']:
            for key in packet.CHECK_FIELDS: c.pop(key, None)
        self.assertEqual(item_prompt(contract), item_prompt(old))
        self.assertEqual(contract['checks'][0]['assessed_basis_roles'], old['checks'][0]['assessed_basis_roles'])

    def test_content_roundtrip_draft_and_normalizers_no_field_loss(self):
        v = version()
        c = v['output_schema']['result_contract']['checks'][0]
        c['local_instructions'] = '本项补充原文'
        self.assertEqual(CheckDeclaration.model_validate(c).model_dump(), c)
        self.assertEqual(table_check_declaration([c])['checks'], [c])
        cfg = normalize_material_config(normalize_skill_config('general', v['skill_config']), v['input_schema'])
        for key in packet.CONTENT_FIELDS:
            if key in v['skill_config']:
                self.assertEqual(cfg[key], v['skill_config'][key])
        spec = dict(runtime_mode='deep_agent', execution_protocol='tool_runtime_v1',
            evidence_required=True, system_prompt='业务说明', bundle_files=[dict(path='rules.md', content='规则原文')],
            input_schema=dict(fields=[dict(key='input', label='原文', type='text', required=True)]),
            output_schema=dict(fields=[], result_contract=v['output_schema']['result_contract']),
            packet_execution=v['skill_config']['packet_execution'], shared_instructions='共用口径')
        saved = SkillDraftSpec.model_validate(spec).model_dump()
        self.assertEqual(saved['output_schema']['result_contract']['checks'], v['output_schema']['result_contract']['checks'])
        self.assertEqual(saved['packet_execution'], v['skill_config']['packet_execution'])

    def test_optional_null_normalization_is_hash_stable(self):
        v = version(); c = v['output_schema']['result_contract']['checks'][0]
        c['references'] = None; c['local_instructions'] = None
        before = self.freeze(v)
        v['output_schema']['result_contract']['checks'][0] = CheckDeclaration.model_validate(c).model_dump()
        self.assertEqual(before, self.freeze(v))

    def test_explicit_cross_check_dependency_and_missing_original_scope_rejected(self):
        for key in ('depends_on', 'source_quote', 'input_scope'):
            v = version(); check = v['output_schema']['result_contract']['checks'][0]
            if key == 'depends_on': check[key] = ['previous_check']
            else: check.pop(key)
            with self.assertRaises(ValueError): packet.validate_packet_declaration(v)

    def test_hash_stable_through_json_roundtrip_and_changes_with_content(self):
        v = version()
        s = self.freeze(v)
        self.assertEqual(s, self.freeze(json.loads(json.dumps(v, ensure_ascii=False))))
        for key, value in [('shared_instructions', '变更口径'), ('local_rules', [])]:
            changed = deepcopy(v)
            changed['skill_config'][key] = value
            if key == 'local_rules':
                self.assertEqual(s, self.freeze(changed))  # Missing/empty rules share semantics.
            else:
                self.assertNotEqual(s['packet_spec_hash'], self.freeze(changed)['packet_spec_hash'])
        for key, value in [('instruction', '新的指示'), ('references', None), ('aspects', ['另一方面']),
                           ('input_scope', dict(complete_object=False)), ('local_instructions', '本项口径')]:
            changed = deepcopy(v)
            changed['output_schema']['result_contract']['checks'][0][key] = value
            self.assertNotEqual(s['packet_spec_hash'], self.freeze(changed)['packet_spec_hash'])

    def test_existing_version_fingerprint_includes_content_without_new_hash_policy(self):
        v = version()
        v['skill_config_json'] = v.pop('skill_config')
        v['output_schema_json'] = v.pop('output_schema')
        old = version_fingerprint(v)
        v['skill_config_json']['shared_instructions'] = '改共用原文'
        self.assertNotEqual(old, version_fingerprint(v))
        v['output_schema_json']['result_contract']['checks'][0]['local_instructions'] = '改本项原文'
        self.assertNotEqual(old, version_fingerprint(v))

    def test_snapshot_detached_from_live_version_and_bound_to_run_version(self):
        v = version()
        s = self.freeze(v)
        saved = deepcopy(s)
        v['output_schema']['result_contract']['checks'][0]['instruction'] = '修改草稿'
        self.assertEqual(saved, s)
        packet.validate_packet_snapshot(s, run_id='r1', version_id='v1')
        for r, vid in [('r2', 'v1'), ('r1', 'v2')]:
            with self.assertRaisesRegex(ValueError, 'identity'):
                packet.validate_packet_snapshot(s, run_id=r, version_id=vid)
        s['checks'][0]['instruction'] = '篡改'
        with self.assertRaisesRegex(ValueError, 'identity'):
            packet.validate_packet_snapshot(s, run_id='r1', version_id='v1')

    def test_public_projection_excludes_original_and_internal_options(self):
        s = self.freeze()
        public = build_skill_version_snapshot(version(), packet_snapshot=s)['packet_execution']
        self.assertEqual(public['checks'], [dict(check_id='one', label='检查一个字段')])
        self.assertTrue(public['execution_available'])
        self.assertNotIn('只按用户明写要求核对', json.dumps(public, ensure_ascii=False))
        inputs = build_inputs_snapshot(options={packet.INTERNAL_KEY: s, 'old': 'kept'})
        self.assertEqual(inputs['options'], {'old': 'kept'})

    def test_invalid_selector_shape_scope_and_unknown_key_rejected(self):
        for selector in [dict(field_key='dose', scope='wrong'), dict(field_key='dose', scope='object', extra=True),
                         dict(field_key='', scope='object'), dict(field_key='unknown', scope='object')]:
            v = version(); v['output_schema']['result_contract']['checks'][0]['focus_fields'] = [selector]
            with self.assertRaises(ValueError):
                self.freeze(v, field_catalog={'object': ['dose']})
        v = version(); v['output_schema']['result_contract']['checks'][0]['focus_fields'] = [dict(field_key='dose', scope='object')]
        self.assertEqual(self.freeze(v, field_catalog={'object': ['dose']})['checks'][0]['focus_fields'][0]['field_key'], 'dose')
        with self.assertRaisesRegex(ValueError, 'selector_unknown'):
            self.freeze(v)

    def test_references_inherit_empty_and_acl_narrowing_are_distinct(self):
        v = version(); check = v['output_schema']['result_contract']['checks'][0]
        refs = [dict(doc_id='d1', parse_run_id='p1', projection_id='q1')]
        empty = self.freeze(v, references=refs)
        del check['references']
        inherited = self.freeze(v, references=refs)
        self.assertNotEqual(empty['packet_spec_hash'], inherited['packet_spec_hash'])
        check['references'] = [dict(doc_id='d1', section_path=['章'])]
        selected = self.freeze(v, references=refs)
        refs[0]['parse_run_id'] = 'p2'
        self.assertNotEqual(selected['packet_spec_hash'], self.freeze(v, references=refs)['packet_spec_hash'])
        check['references'] = [dict(doc_id='foreign')]
        with self.assertRaisesRegex(ValueError, 'outside_scope'):
            self.freeze(v, references=refs)

    def test_illegal_packet_spec_and_prerequisites_fail_closed(self):
        for spec in [None, {}, dict(mode='auto', packet_spec_version=1),
                     dict(mode=packet.MODE, packet_spec_version=True), dict(mode=packet.MODE, packet_spec_version=1, slots=8)]:
            v = version(); v['skill_config']['packet_execution'] = spec
            with self.assertRaises(ValueError): packet.validate_packet_declaration(v)
        for key, value in [('runtime_mode', 'default'), ('execution_protocol', 'code_block_v1')]:
            v = version(); v[key] = value
            with self.assertRaisesRegex(ValueError, 'requires_evidence'): packet.validate_packet_declaration(v)
        v = version(); v['authoring_meta_json']['evidence_required'] = False
        with self.assertRaisesRegex(ValueError, 'requires_evidence'): packet.validate_packet_declaration(v)

    def test_external_writes_and_delegated_writes_rejected(self):
        for tools in [['write_external_data'], {'enabled_tools': ['run_skill']}]:
            v = version(); v['tool_runtime_tools'] = tools
            with self.assertRaisesRegex(ValueError, 'write_not_allowed'): packet.validate_packet_declaration(v)
        v = version(); v['skill_config']['external_operations'] = [dict(connection_id='c', operation_id='o')]
        with self.assertRaisesRegex(ValueError, 'external_operations'): packet.validate_packet_declaration(v)

    def test_external_options_rejected_at_nested_boundary(self):
        for options in [{packet.INTERNAL_KEY: {}}, {'nested': [{packet.INTERNAL_KEY: {}}]}, {'packet_execution': {}}]:
            with self.assertRaisesRegex(ValueError, 'host_owned'): packet.reject_external_packet_options(options)
        packet.reject_external_packet_options({'old': []})

    def test_v2_fields_preserved_but_never_consumed_as_v1_policy(self):
        v = version(); c = v['output_schema']['result_contract']['checks'][0]
        policy = {code: dict(all_of=['object_original'], any_of=['reference_original', 'local_rule_original'])
                  for code in ['issue', 'no_concern', 'not_applicable', 'out_of_scope']}
        c['basis_policy'] = policy
        self.assertEqual(CheckDeclaration.model_validate(c).model_dump()['basis_policy'], policy)
        frozen = self.freeze(v)
        self.assertEqual(frozen['checks'][0]['basis_policy'], policy)
        self.assertEqual(frozen['checks'][0]['assessed_basis_roles'], ['object_original', 'reference_original'])
        with self.assertRaisesRegex(ValueError, 'pr4_policy_not_available'):
            packet.require_packet_executor({packet.INTERNAL_KEY: frozen})
        c['assessed_basis_roles'] = ['object_original', 'local_rule_original']
        with self.assertRaises(ValueError): CheckDeclaration.model_validate(c)

    def test_local_rule_association_and_locator_hash_are_structural_only(self):
        text = '经用户核对的规则原文'
        rule = dict(rule_id='rule_one', label='规则', text=text, check_ids=['one'],
            source_locator=dict(path='rules.md', start=0, end=len(text), text_hash=hashlib.sha256(text.encode()).hexdigest()))
        v = version(); v['skill_config']['local_rules'] = [rule]
        self.assertEqual(self.freeze(v)['local_rules'], [rule])
        c = v['output_schema']['result_contract']['checks'][0]; c['local_rule_ids'] = ['unknown']
        with self.assertRaisesRegex(ValueError, 'association'): self.freeze(v)
        c['local_rule_ids'] = ['rule_one']
        self.assertEqual(self.freeze(v)['checks'][0]['local_rule_ids'], ['rule_one'])
        rule['source_locator']['text_hash'] = '0' * 64
        with self.assertRaisesRegex(ValueError, 'original_invalid'): normalize_material_config(v['skill_config'], v['input_schema'])

    def test_runtime_disabled_and_old_run_does_not_adopt_live_packet(self):
        with patch.object(packet,"packet_executor_available",return_value=False):
            with self.assertRaisesRegex(ValueError, 'executor_not_available'):
                packet.require_packet_executor({packet.INTERNAL_KEY: self.freeze()})
            packet.require_packet_executor({})
            with patch('app.services.deep_agent_tool_runtime_service.run_tool_runtime_agent') as model, patch('app.services.general_run_lifecycle_service.check_general_run_control'):
                from app.services.general_task_service import _execute_deep_agent
                with self.assertRaisesRegex(ValueError, 'executor_not_available'):
                    _execute_deep_agent('r1', version(), '', None, runtime_options={packet.INTERNAL_KEY: self.freeze()})
                model.assert_not_called()

    def test_preview_explicitly_reports_unprepared_originals(self):
        v = version(); before = deepcopy(v)
        p = packet.preview_packet_declaration(v)
        self.assertEqual(p['checks'], v['output_schema']['result_contract']['checks'])
        self.assertEqual(p['input_delivery'], 'not_prepared')
        self.assertTrue(p['execution_available'])
        self.assertEqual(v, before)


from tests.unit import test_check_items_streamed_run as launch_fixture


class PacketLaunchPG(unittest.TestCase):
    setUpClass = classmethod(launch_fixture.CheckItemsEntriesPG.setUpClass.__func__)
    tearDownClass = classmethod(launch_fixture.CheckItemsEntriesPG.tearDownClass.__func__)
    connection = launch_fixture.CheckItemsEntriesPG.connection
    client = launch_fixture.CheckItemsEntriesPG.client
    upload = launch_fixture.CheckItemsEntriesPG.upload
    encounter = launch_fixture.CheckItemsEntriesPG.encounter
    readable = launch_fixture.CheckItemsEntriesPG.readable
    install_original = launch_fixture.CheckItemsEntriesPG.install_original
    preview = launch_fixture.CheckItemsEntriesPG.preview

    def setUp(self):
        launch_fixture.CheckItemsEntriesPG.setUp(self)
        self.enterContext(patch.object(packet,"packet_executor_available",return_value=False))
        self.content['skill_config'].update(packet_execution=dict(mode=packet.MODE, packet_spec_version=1),
            shared_instructions='合成共用口径')
        for c in self.content['output_schema']['result_contract']['checks']:
            c.update(source_quote='离线合成检查', input_scope=dict(complete_object=True), references=[])
        response = self.http.post(f'/api/v1/skills/{self.sid}/versions', json={**self.content,
            'version_label': 'synthetic-packet', 'logic_notes': '离线合成检查'})
        self.assertEqual(response.status_code, 200, response.text)
        self.version_id = response.json()['data']['version_id']
        with self.connection() as conn:
            conn.execute("UPDATE skill_versions SET runtime_status='ready' WHERE skill_version_id=%s", (self.version_id,))
            self.version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s', (self.version_id,)).fetchone()

    def check_frozen(self, run_id):
        from app.services import general_task_service as tasks
        with self.connection() as conn:
            row = conn.execute('SELECT * FROM general_runs WHERE run_id=%s', (run_id,)).fetchone()
            frozen = json.loads(row['options_json'])[packet.INTERNAL_KEY]
            packet.validate_packet_snapshot(frozen, run_id=run_id, version_id=self.version_id)
            self.assertEqual(frozen['shared_instructions'], '合成共用口径')
            self.assertNotIn(packet.INTERNAL_KEY, json.loads(row['inputs_json'])['options'])
            self.assertIn('packet_execution', json.loads(row['skill_version_snapshot_json']))
            public = tasks.get_general_task(conn, run_id)
            if public is not None:  # production view deliberately excludes Studio previews.
                self.assertNotIn('合成共用口径', json.dumps(public['inputs'], ensure_ascii=False))
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                (json.dumps({**json.loads(self.version['skill_config_json']), 'shared_instructions': '后来修改'}), self.version_id))
            self.assertEqual(frozen['shared_instructions'], '合成共用口径')
        return row

    def test_saved_preview_api_freezes_then_refuses_execution_without_model(self):
        from app.services import general_task_service as tasks
        with patch.object(tasks, '_call_llm_with_tools') as model:
            response = self.preview(self.version_id)
        self.assertEqual(response.status_code, 200, response.text)
        model.assert_not_called()
        row = self.check_frozen(response.headers['X-Run-Id'])
        self.assertEqual(row['status'], 'failed')
        self.assertIn('packet_executor_not_available', row['error_text'])

    def test_general_queue_freezes_internal_options_and_worker_stops(self):
        from app.services import general_task_service as tasks
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy',
                return_value=dict(can_run=True, skill=self.skill, version=self.version)):
            result = tasks._create_general_task_internal(conn, dict(skill_id=self.sid,
                general_input={'encounter': dict(encounter_id=self.eid, version_id=self.vid)}),
                user_id=self.owner, is_admin=True, skill_version_id=self.version_id, defer_execution=True)
        self.check_frozen(result['run_id'])
        with patch.object(tasks, '_call_llm_with_tools') as model:
            tasks._run_task(result['run_id'], dict(skill_id=self.sid, input_text='合成输入'), self.version)
        model.assert_not_called()
        with self.connection() as conn:
            row = conn.execute('SELECT status,error_text FROM general_runs WHERE run_id=%s', (result['run_id'],)).fetchone()
        self.assertEqual(row['status'], 'failed')
        self.assertIn('packet_executor_not_available', row['error_text'])

    def test_external_snapshot_injection_rejected_before_persistence(self):
        from app.services import general_task_service as tasks
        with self.connection() as conn:
            before = conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n']
            with self.assertRaisesRegex(ValueError, 'host_owned'):
                tasks.create_general_task(conn, dict(skill_id=self.sid, options={packet.INTERNAL_KEY: {}}))
            self.assertEqual(conn.execute('SELECT count(*) AS n FROM general_runs').fetchone()['n'], before)

    def test_resave_omitting_config_preserves_packet_content_and_existing_marker(self):
        content = deepcopy(self.content)
        checks = content['output_schema']['result_contract']['checks']
        text = '离线合成规则原文'
        rule = dict(rule_id='rule_one', label='合成规则', text=text,
            check_ids=[c['check_id'] for c in checks], source_locator=dict(path='SKILL.md',
                start=0, end=len(text), text_hash=hashlib.sha256(text.encode()).hexdigest()))
        content['skill_config']['local_rules'] = [rule]
        for c in checks:
            c['local_rule_ids'] = ['rule_one']
        first = self.http.post(f'/api/v1/skills/{self.sid}/versions', json={**content,
            'version_label': 'synthetic-rules', 'logic_notes': '离线合成检查'})
        self.assertEqual(first.status_code, 200, first.text)
        with self.connection() as conn:
            # Base fixture's non-date 'fixture' sorts after real ISO dates.
            # Make its chronology valid before testing the existing save owner.
            conn.execute("UPDATE skill_versions SET created_at='2000-01-01T00:00:00+00:00' WHERE skill_id=%s AND created_at='fixture'",
                (self.sid,))
            previous = conn.execute('SELECT skill_version_id FROM skill_versions WHERE skill_id=%s ORDER BY created_at DESC LIMIT 1',
                (self.sid,)).fetchone()
        self.assertEqual(previous['skill_version_id'], first.json()['data']['version_id'], 'fixture previous-version ordering')
        previous_config = content.pop('skill_config')
        response = self.http.post(f'/api/v1/skills/{self.sid}/versions', json={**content,
            'version_label': 'synthetic-resave', 'logic_notes': '离线合成检查'})
        self.assertEqual(response.status_code, 200, response.text)
        with self.connection() as conn:
            saved = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                (response.json()['data']['version_id'],)).fetchone()
        config = json.loads(saved['skill_config_json'])
        for key in (*packet.CONTENT_FIELDS, 'record_reading_contract'):
            if key in previous_config:
                self.assertEqual(config[key], previous_config[key])
        self.assertEqual(packet.validate_packet_declaration(saved)['checks'], checks)

    def test_existing_old_run_does_not_adopt_later_live_packet_declaration(self):
        from app.services import general_task_service as tasks
        old_version = deepcopy(self.version)
        config = json.loads(old_version['skill_config_json'])
        for key in packet.CONTENT_FIELDS:
            config.pop(key, None)
        old_version['skill_config_json'] = json.dumps(config)
        with self.connection() as conn, patch.object(tasks, 'resolve_runtime_policy',
                return_value=dict(can_run=True, skill=self.skill, version=old_version)):
            result = tasks._create_general_task_internal(conn, dict(skill_id=self.sid,
                general_input={'encounter': dict(encounter_id=self.eid, version_id=self.vid)}),
                user_id=self.owner, is_admin=True, skill_version_id=self.version_id, defer_execution=True)
        with self.connection() as conn:
            row = conn.execute('SELECT input_text,options_json FROM general_runs WHERE run_id=%s',
                (result['run_id'],)).fetchone()
            with patch.object(tasks, '_execute_deep_agent', side_effect=ValueError('synthetic_old_runtime_entry')) as execute:
                with self.assertRaisesRegex(ValueError, 'synthetic_old_runtime_entry'):
                    tasks.run_skill_sync(conn, skill_id=self.sid, version=self.version,
                        input_text=row['input_text'], user_id=self.owner, is_admin=True,
                        run_id_override=result['run_id'], options_override=json.loads(row['options_json']),
                        lifecycle_enforcement='allow_non_active', run_purpose='studio_eval')
            self.assertNotIn(packet.INTERNAL_KEY, execute.call_args.kwargs['runtime_options'])
            saved = conn.execute('SELECT options_json,skill_version_snapshot_json FROM general_runs WHERE run_id=%s',
                (result['run_id'],)).fetchone()
        self.assertNotIn(packet.INTERNAL_KEY, json.loads(saved['options_json']))
        self.assertNotIn('packet_execution', json.loads(saved['skill_version_snapshot_json']))
