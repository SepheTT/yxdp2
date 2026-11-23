"""Host reference availability is run state, never skill content or evidence."""
from tests.support import test_env  # noqa: F401
from contextlib import ExitStack
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app.services import deep_agent_tool_runtime_service as runtime
from app.services.tool_runtime import reference_data_tools as tools
from app.services.tool_runtime.run_tool_context import RunToolContext
from app.services.tool_runtime.sandbox_dispatch_context import SandboxDispatchContext
from app.services.tool_runtime.tool_authority import normalize_tool_runtime_tools
from tests.unit import test_reference_data_tools as reference_fixture
from tests.unit import test_check_items_reference_tools as item_fixture
from tests.unit import test_skill_editor_backend as publish_fixture
from tests.unit.test_deep_agent_runtime import _NoCancelHostConn, _tool_call


def version(*names):
    return dict(runtime_mode='deep_agent', runtime_adapter='deep_agent', execution_protocol='tool_runtime_v1',
        tool_runtime_tools_json=normalize_tool_runtime_tools(list(names),
            runtime_mode='deep_agent', execution_protocol='tool_runtime_v1'))


def context(meta, accumulator=None):
    ctx = SandboxDispatchContext(session=None, warnings=[], trace_steps=[], emit=lambda *a, **k: None,
        strategy={}, version_meta=meta, host_conn=_NoCancelHostConn())
    if accumulator is not None:
        ctx.table_row_accumulator = accumulator
    return ctx


def build(meta, ctx=None):
    ctx = ctx or context(meta)
    built = runtime._build_tool_runtime_tool_set(
        run_ctx=RunToolContext(run_id='availability', user_id='u', is_admin=False),
        dispatch_ctx=ctx, sandbox_available=False)
    return built, ctx


class ReferenceAvailabilityTests(unittest.TestCase):
    # Real synthetic packages exercise both loaders without host package configuration.
    setUp = reference_fixture.ToolResultTests.setUp

    def test_installed_packages_keep_tools_and_skill_declaration(self):
        meta = version(*sorted(tools.REFERENCE_DATA_TOOLS))
        before = deepcopy(meta)
        built, ctx = build(meta)
        self.assertTrue(tools.REFERENCE_DATA_TOOLS <= set(built.executors))
        self.assertEqual(set(built.executors), set(runtime._tool_names_from_schemas(built.schemas)))
        self.assertFalse(ctx.reference_tool_gaps)
        self.assertFalse(ctx.warnings)
        self.assertEqual(tools.reference_tools_prompt(ctx), '')
        self.assertEqual(tools.reference_package_warnings(meta), [])
        self.assertEqual(meta, before)
        for name, args in [(tools.DRUG_LABEL_TOOL, dict(name='合成药片')),
                           (tools.DRUG_INTERACTION_TOOL, dict(drugs=['合成甲', '合成乙']))]:
            payload = built.dispatch(name, args).payload
            self.assertTrue(payload['ok'])
            self.assertTrue(payload['results'][0]['source_ref'])

    def test_missing_package_hides_only_corresponding_tool_and_records_notice(self):
        for name, loader, text in [
            (tools.DRUG_LABEL_TOOL, 'app.services.label_library.load', '已确认本院说明书'),
            (tools.DRUG_INTERACTION_TOOL, 'app.services.ddi_library.load', '相互作用库未安装'),
        ]:
            with self.subTest(tool=name), patch(loader, return_value=None):
                meta = version(*sorted(tools.REFERENCE_DATA_TOOLS))
                before = deepcopy(meta)
                built, ctx = build(meta)
                self.assertNotIn(name, runtime._tool_names_from_schemas(built.schemas))
                self.assertNotIn(name, built.executors)
                self.assertIn(next(iter(tools.REFERENCE_DATA_TOOLS - {name})), built.executors)
                self.assertIn(text, tools.reference_tools_prompt(ctx))
                self.assertIn('需人工核对', tools.reference_tools_prompt(ctx))
                self.assertTrue(any(text in w for w in ctx.warnings))
                [gap] = [s for s in ctx.trace_steps if s.get('phase') == 'coverage_gap']
                self.assertEqual(gap['reference_tool'], name)
                self.assertTrue(set(gap['reason_codes']) <= tools.REFERENCE_PACKAGE_UNAVAILABLE)
                self.assertEqual(set(built.executors), set(runtime._tool_names_from_schemas(built.schemas)))
                self.assertEqual(meta, before)
                publishing = tools.reference_package_warnings(meta)
                self.assertTrue(any(('说明书' if name == tools.DRUG_LABEL_TOOL else '相互作用') in w for w in publishing))
                self.assertNotIn('不要再调用', '\n'.join(publishing))
                self.assertIn('不要再调用', tools.reference_tools_prompt(ctx))

    def test_unloadable_packages_hide_tool_without_leaking_exception(self):
        for name, loader in [(tools.DRUG_LABEL_TOOL, 'app.services.label_library.load'),
                             (tools.DRUG_INTERACTION_TOOL, 'app.services.ddi_library.load')]:
            for exc in [OSError('private path'), sqlite3.DatabaseError('private detail'),
                        ValueError('label_package_hash_mismatch' if name == tools.DRUG_LABEL_TOOL
                                   else 'ddi_package_hash_mismatch')]:
                with self.subTest(tool=name, error=type(exc)), patch(loader, side_effect=exc):
                    built, ctx = build(version(name))
                    self.assertNotIn(name, built.executors)
                    self.assertNotIn('private', json.dumps(ctx.trace_steps))
                    self.assertTrue(ctx.reference_tool_gaps[name]['reason_codes'])

    def test_undeclared_tools_are_not_probed(self):
        with patch('app.services.label_library.load') as label, patch('app.services.ddi_library.load') as ddi:
            built, ctx = build(version())
            self.assertFalse(tools.REFERENCE_DATA_TOOLS & set(built.executors))
            self.assertFalse(ctx.warnings)
            label.assert_not_called()
            ddi.assert_not_called()

    def test_late_unavailability_is_latched_per_tool_and_per_run(self):
        for name, handler, reason in [(tools.DRUG_LABEL_TOOL, 'label_sections', 'label_package_unavailable'),
            (tools.DRUG_INTERACTION_TOOL, 'interactions', 'ddi_package_unavailable')]:
            with self.subTest(tool=name):
                built, ctx = build(version(*sorted(tools.REFERENCE_DATA_TOOLS)))
                missing = dict(ok=True, results=[], reason_codes=[reason])
                with patch.object(tools, handler, return_value=missing) as execute:
                    # Builders capture the current handler on construction.
                    built, ctx = build(version(*sorted(tools.REFERENCE_DATA_TOOLS)))
                    first = built.dispatch(name, dict(name='one', drugs=['a', 'b'])).payload
                    self.assertNotIn('reference_package_short_circuit', first)
                    for i in range(1, 5):
                        out = built.dispatch(name, dict(name=str(i), drugs=[str(i), 'b'])).payload
                        self.assertTrue(out['reference_package_short_circuit'])
                        self.assertEqual(out['retry_count'], i)
                        self.assertEqual(out.get('stop_reason'), 'tool_call_repeated' if i > 3 else None)
                        self.assertIn('不要再调用', out['notice'])
                    execute.assert_called_once()
                self.assertEqual(len(ctx.warnings), 1)
                other = next(iter(tools.REFERENCE_DATA_TOOLS - {name}))
                self.assertTrue(built.dispatch(other, dict(name='合成药片', drugs=['合成甲', '合成乙'])).payload['results'])
                _, fresh = build(version(name))
                self.assertFalse(fresh.reference_tool_gaps)
                self.assertFalse(fresh.reference_tool_short_circuits)

    def test_per_drug_gaps_do_not_disable_library(self):
        for name, args in [(tools.DRUG_LABEL_TOOL, dict(name='不存在的药品')),
                           (tools.DRUG_INTERACTION_TOOL, dict(drugs=['未映射', '合成甲']))]:
            built, ctx = build(version(name))
            for _ in range(5):
                self.assertNotIn('reference_package_short_circuit', built.dispatch(name, args).payload)
            self.assertFalse(ctx.reference_tool_gaps)

    def test_confirmed_hospital_catalogue_keeps_tool_without_package_and_publish_warning(self):
        meta = version(tools.DRUG_LABEL_TOOL)
        with patch('app.services.label_library.load', return_value=None), \
                patch.object(tools, 'hospital_labels_available', return_value=True) as hospital:
            built, ctx = build(meta)
            self.assertIn(tools.DRUG_LABEL_TOOL, built.executors)
            self.assertFalse(ctx.reference_tool_gaps)
            self.assertFalse(ctx.warnings)
            hospital.assert_called_with(ctx.host_conn, 'u', 'availability')
            self.assertEqual(tools.reference_package_warnings(meta, conn=ctx.host_conn, actor='publisher'), [])
            hospital.assert_called_with(ctx.host_conn, 'publisher', None)

    def test_missing_package_during_run_does_not_latch_while_hospital_catalogue_is_available(self):
        with patch.object(tools, 'hospital_labels_available', return_value=True), \
                patch.object(tools, 'label_sections', return_value=dict(ok=True, results=[], reason_codes=['label_package_unavailable'])) as execute:
            built, ctx = build(version(tools.DRUG_LABEL_TOOL))
            for i in range(5):
                payload = built.dispatch(tools.DRUG_LABEL_TOOL, dict(name=f'药{i}')).payload
                self.assertNotIn('reference_package_short_circuit', payload)
            self.assertEqual(execute.call_count, 5)
            self.assertFalse(ctx.reference_tool_gaps)


class HiddenToolItemGapTests(unittest.TestCase):
    setUp = item_fixture.ReferenceToolItems.setUp
    make = item_fixture.ReferenceToolItems.make
    window = item_fixture.ReferenceToolItems.window
    claim = item_fixture.ReferenceToolItems.claim
    row = item_fixture.ReferenceToolItems.row
    append = item_fixture.ReferenceToolItems.append
    finish = item_fixture.ReferenceToolItems.finish

    def test_known_unavailable_uncalled_library_uses_existing_item_floor(self):
        for name, loader, text in [
            (tools.DRUG_LABEL_TOOL, 'app.services.label_library.load', '说明书库未安装'),
            (tools.DRUG_INTERACTION_TOOL, 'app.services.ddi_library.load', '相互作用库未安装'),
        ]:
            with self.subTest(tool=name), patch(loader, return_value=None):
                self.setUp()
                self.version['output_schema']['result_contract']['checks'][0]['no_concern_requires_tools'] = [name]
                self.frozen_version = deepcopy(self.version)
                self.acc = self.make()
                meta = {**self.version, **version(name)}
                built, ctx = build(meta, context(meta, self.acc))
                self.assertNotIn(name, built.executors)
                self.append([self.row(code='no_concern')])
                item = self.finish()['output_object']['items'][0]
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertFalse(item['host_reference_checks'][name]['called'])
                self.assertIn('reference_tool_unverified', item['gap_reasons'])
                self.assertTrue(any(text in r for r in item['review_reasons']))


class ReferenceAvailabilityLoopTests(unittest.TestCase):
    def run_loop(self, name, model, *, missing=False, handler=None):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
            root = Path(tmp)
            (root / 'input').mkdir()
            settings = SimpleNamespace(sandbox_image='synthetic', sandbox_timeout_seconds=120,
                                       storage_root=tmp, sandbox_staged_dir=root)
            stack.enter_context(patch.object(runtime, 'get_settings', return_value=settings))
            stack.enter_context(patch.object(runtime, 'stage_input_files', return_value=root / 'input'))
            stack.enter_context(patch.object(runtime, 'cleanup_staged_dir'))
            stack.enter_context(patch('app.services.sandbox_backend_adapter.resolve_effective_backend', return_value='docker'))
            sandbox = stack.enter_context(patch('app.services.sandbox_backend_adapter.create_sandbox_session'))
            stack.enter_context(patch('app.services.general_task_service._call_llm_with_tools', side_effect=model))
            # Availability probes are deterministic; handlers below simulate mid-run loss.
            stack.enter_context(patch.object(tools, 'unavailable_reference_tools', return_value=(
                {name: ['label_package_unavailable' if name == tools.DRUG_LABEL_TOOL
                         else 'ddi_package_not_installed']} if missing else {})))
            if handler is not None:
                stack.enter_context(patch.object(tools, 'label_sections' if name == tools.DRUG_LABEL_TOOL
                                                  else 'interactions', handler))
            result = runtime.run_tool_runtime_agent(run_id='reference-loop', system_prompt='system',
                user_input='合成任务', bound_files=[], agent_policy={'max_steps': 300},
                version_meta=version(name))
            sandbox.assert_not_called()
            return result

    def test_missing_tool_notice_and_gap_survive_real_loop_result(self):
        for name in sorted(tools.REFERENCE_DATA_TOOLS):
            def model(messages, schemas, **kwargs):
                self.assertNotIn(name, runtime._tool_names_from_schemas(schemas))
                self.assertIn('需人工核对', messages[0]['content'])
                return dict(content='相关内容需人工核对。', tool_calls=[])
            result = self.run_loop(name, model, missing=True)
            self.assertEqual(result['status'], 'success')
            self.assertTrue(any('未安装' in w for w in result['warnings']))
            self.assertTrue(any(s.get('reference_tool') == name and s.get('phase') == 'coverage_gap'
                                for s in result['trace']['steps']))

    def test_mid_run_loss_stops_different_arguments_and_same_batch_calls(self):
        for name in sorted(tools.REFERENCE_DATA_TOOLS):
            for parallel in (False, True):
                with self.subTest(tool=name, parallel=parallel):
                    reason = 'label_package_unavailable' if name == tools.DRUG_LABEL_TOOL else 'ddi_package_unavailable'
                    handler = Mock(side_effect=[dict(ok=True, results=[dict(content='合成资料')], reason_codes=[]),
                                                dict(ok=True, results=[], reason_codes=[reason])])
                    requests = []
                    def model(messages, schemas, **kwargs):
                        requests.append(deepcopy(messages))
                        if not schemas:
                            return dict(content='资料库不可用，相关内容需人工核对。', tool_calls=[])
                        offset = (len(requests) - 1) * (10 if parallel else 1)
                        return dict(content='', tool_calls=[_tool_call(name,
                            dict(name=f'药{i}', drugs=[f'药{i}', '药乙']), call_id=f'c{i}')
                            for i in range(offset, offset + (10 if parallel else 1))])
                    result = self.run_loop(name, model, handler=handler)
                    self.assertEqual(handler.call_count, 2)
                    stops = [s for s in result['trace']['steps'] if s.get('tool') == 'tool_call_repeat_stop'
                             and s.get('repeat_kind') == 'reference_package_unavailable']
                    self.assertEqual(len(stops), 1)
                    self.assertEqual(stops[0]['repeat_count'], 4)
                    self.assertLessEqual(len(requests), 7)
                    self.assertTrue(result['warnings'])


class ReferencePublishWarningsTests(unittest.TestCase):
    def test_publish_warns_without_blocking_or_mutating_version(self):
        for name, loader, text in [
            (tools.DRUG_LABEL_TOOL, 'app.services.label_library.load', '说明书'),
            (tools.DRUG_INTERACTION_TOOL, 'app.services.ddi_library.load', '相互作用'),
        ]:
            with self.subTest(tool=name), patch(loader, return_value=None), \
                    patch('app.services.material_blocks.label_catalog.inventory', return_value=[]):
                meta = dict(version(name), skill_version_id='v-1', validation_result='ok',
                    origin_listing_id=None, compiled_dsl_json=None, logic_notes=None, bundle_root_path='/tmp/bundle',
                    authoring_meta_json=json.dumps({'editor_notes': {'text': '合成要求'}, 'evidence_required': True}))
                skill = dict(skill_id='skill-1', skill_code='reference-skill', status='draft', archived_at=None,
                    execution_profile='general_flexible', visibility_scope='private', owner_user_id='author-1',
                    updated_by='author-1', publish_restricted=0, applicable_review_type='general', capability_type='general')
                before = deepcopy(meta)
                warnings, preflight, gate, readiness = (
                    publish_fixture.TestPublishVersionGeneralFlexible._publish_with_rows(
                        self, version_row=meta, skill_row=skill))
                self.assertTrue(any(text in w for w in warnings))
                self.assertNotIn('不要再调用', '\n'.join(warnings))
                preflight.assert_called_once()
                gate.assert_called_once()
                readiness.assert_called_once()
                after = deepcopy(meta)
                after_authoring = json.loads(after.pop('authoring_meta_json'))
                before_authoring = json.loads(before.pop('authoring_meta_json'))
                self.assertEqual(set(after_authoring), set(before_authoring) | {'published_reference_basis'})
                published_basis = after_authoring.pop('published_reference_basis')
                self.assertEqual(published_basis['source'], {'kind': 'publish'})
                self.assertEqual(after_authoring, before_authoring)
                self.assertEqual(set(after), set(before))
                for key, value in before.items():
                    self.assertEqual(after[key], value, key)
