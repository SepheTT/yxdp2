"""Single-record text sizing at the authoritative launch freeze; no services."""
from tests.support import test_env  # noqa: F401
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from psycopg import OperationalError
from app.services import runtime_limits as limits, encounter_skill_run_launch as launch
from app.services.check_items_contract import PER_OBJECT_MARKER
from app.services.tool_loop_budget import ToolLoopBudget


class RecordTextBudgetTests(unittest.TestCase):
    def base(self, checks=0, route='record'):
        return limits.derive_budget(dict(S=60000, O=16384, capacity_source='fixture'),
            route=route, checks=[dict(check_id=str(i), label=str(i)) for i in range(checks)])

    def freeze(self, *, chars=176165, kind='pdf', marker=None, context=True, error=None):
        frozen = self.base()
        snapshot = dict(_runtime_limits=frozen, untouched='keep',
            _material_plan_snapshot=dict(record_reading_contract=marker))
        bound = dict(version_id='bound-version', parse_run_id='bound-parse', source_kind=kind) if context else None
        def read(conn, sql, params):
            if 'FROM general_runs' in sql:
                return dict(skill_version_snapshot_json=json.dumps(snapshot))
            self.assertIn('sum(char_length(full_text))', sql)
            self.assertIn('WHERE parse_run_id=%s', sql)
            self.assertEqual(params, ('bound-parse',))
            self.assertNotIn('encounter_versions', sql)  # no live/latest lookup
            if error:
                raise error
            return dict(unit_count=0 if chars is None else 715, text_chars=chars)
        conn = MagicMock()
        with patch('app.core.database.fetch_one', side_effect=read) as fetch, \
             patch('app.core.database.execute') as execute:
            limits.freeze_bound_record_limits(conn, 'run', bound)
        saved = json.loads(execute.call_args.args[2][0])
        self.assertEqual(saved['untouched'], 'keep')
        self.assertEqual(execute.call_args.args[2][1], 'run')
        return saved['_runtime_limits'], fetch.call_count, conn

    def test_exact_formula_threshold_growth_cap_and_observed_sizes(self):
        for chars, expected in ((0,360000), (18830,360000), (25283,360000),
                (84294,360000), (89999,360000), (90000,360000), (90001,360004),
                (99029,396116), (176165,704660), (269999,1079996),
                (270000,1080000), (430672,1080000), (972427,1080000), (12800000,1080000)):
            with self.subTest(chars=chars):
                frozen, _, _ = self.freeze(chars=chars)
                self.assertEqual(frozen['C'], expected)
                self.assertEqual(frozen['record_text_chars'], chars)
                self.assertEqual(frozen['C_base'], 360000)
                self.assertEqual(frozen['C_source'], 'record_text_formula')
                self.assertIn('ceil(4*record_text_chars)', frozen['formula'])

    def test_original_formula_is_a_floor_before_explicit_cap(self):
        for checks in (4, 20):
            base = self.base(checks)
            sized = limits.record_text_budget(base, dict(record_text_chars=100000))
            self.assertEqual(sized['C'], min(1080000, max(base['C'], 400000)))
            self.assertEqual(sized['C_base'], base['C'])
            self.assertEqual(base, self.base(checks))

    def test_only_c_changes_in_loop_guards_and_reuse_is_stable(self):
        base = self.base()
        base.update(max_llm_calls=41, max_tool_calls=99)
        sized = limits.record_text_budget(base, dict(record_text_chars=176165))
        for key, value in base.items():
            if key not in ('C', 'formula'):
                self.assertEqual(sized[key], value)
        old, new = ToolLoopBudget(SimpleNamespace()), ToolLoopBudget(SimpleNamespace())
        limits.apply_budget(old, base)
        limits.apply_budget(new, sized)
        self.assertEqual(new.max_total_input, 704660)
        for key in ('max_input', 'max_output', 'max_seconds', 'max_attempts', 'reserve_seconds'):
            self.assertEqual(getattr(new, key), getattr(old, key))
        self.assertEqual(limits.record_text_budget(sized, sized), sized)

    def test_mda_uses_the_same_bound_parse_units(self):
        frozen, calls, _ = self.freeze(kind='mda_medcase')
        self.assertEqual(calls, 2)
        self.assertEqual(frozen['C'], 704660)
        self.assertEqual(frozen['record_text_source_kind'], 'mda_medcase')
        self.assertEqual(frozen['record_text_version_id'], 'bound-version')
        self.assertEqual(frozen['record_text_parse_run_id'], 'bound-parse')
        self.assertIn('document_content_units.full_text', frozen['record_text_chars_source'])

    def test_unavailable_binding_units_and_query_keep_original_with_reason(self):
        for kwargs, reason in ((dict(context=False), 'record_binding_unavailable'),
                (dict(chars=None), 'bound_parse_content_units_unavailable'),
                (dict(error=OperationalError('synthetic private detail')), 'bound_parse_text_query_failed')):
            with self.subTest(reason=reason):
                frozen, _, _ = self.freeze(**kwargs)
                self.assertEqual(frozen['C'], 360000)
                self.assertIsNone(frozen['record_text_chars'])
                self.assertEqual(frozen['record_text_chars_unavailable_reason'], reason)
                self.assertNotIn('synthetic private detail', json.dumps(frozen))

    def test_skill_only_freeze_cannot_guess_an_encounter(self):
        target = SimpleNamespace(model_name='fixture', resolved=SimpleNamespace(model_capacity=None))
        with patch('app.services.patient_record_models.resolve_skill_run_model', return_value=target), \
             patch('app.core.database.fetch_one') as fetch:
            frozen = limits.freeze_version(None, {}, record=True)
        fetch.assert_not_called()
        self.assertEqual(frozen['C'], 360000)
        self.assertEqual(frozen['record_text_chars_unavailable_reason'], 'record_binding_unavailable')

    def test_fanout_parent_and_child_budget_behavior_unchanged(self):
        frozen, calls, _ = self.freeze(marker=PER_OBJECT_MARKER)
        self.assertEqual(calls, 1)  # no record text query for object budgets
        self.assertEqual(frozen['record_text_chars_unavailable_reason'], 'per_object_budget_unchanged')
        for objects in (1, 3, 21):
            old, new = ToolLoopBudget(SimpleNamespace()), ToolLoopBudget(SimpleNamespace())
            limits.apply_budget(old, self.base(), objects=objects)
            limits.apply_budget(new, frozen, objects=objects)
            self.assertEqual((old.max_total_input, old.max_seconds), (new.max_total_input, new.max_seconds))
            # Per-object children inherit a fair share of this rederived pool.
            child = ToolLoopBudget(SimpleNamespace())
            limits.apply_budget(child, new.frozen_limits)
            self.assertEqual(child.max_total_input, -(-old.frozen_limits['C']//objects))

    def test_bound_non_fanout_prefetch_keeps_text_basis_when_rederiving(self):
        frozen, _, _ = self.freeze()
        loop = ToolLoopBudget(SimpleNamespace())
        limits.apply_budget(loop, frozen, objects=3)
        original = limits.derive_budget(dict(S=60000,O=16384,capacity_source='fixture'),
            route='record', checks=[], objects=3)
        self.assertEqual(loop.max_total_input, min(1080000, max(original['C'],704660)))
        self.assertEqual(loop.frozen_limits['record_text_parse_run_id'], 'bound-parse')
        self.assertEqual(loop.max_seconds, original['T']-600)

    def test_general_route_and_missing_snapshot_are_unchanged(self):
        base = self.base(route='general')
        self.assertEqual(limits.record_text_budget(base, dict(record_text_chars=999999)), base)
        with patch('app.core.database.fetch_one', return_value={}), patch('app.core.database.execute') as execute:
            limits.freeze_bound_record_limits(MagicMock(), 'run', {})
        execute.assert_not_called()

    def test_launch_freezes_after_binding_inside_the_insert_transaction(self):
        events = []
        conn = MagicMock()
        conn.transaction.return_value.__enter__.side_effect = lambda: events.append('begin')
        conn.transaction.return_value.__exit__.side_effect = lambda *a: events.append('end')
        context = dict(version_id='bound-version', parse_run_id='bound-parse')
        def bind(*args, **kwargs):
            events.append('bind')
            return context
        def freeze(c, rid, bound):
            self.assertIs(c, conn)
            self.assertIs(bound, context)
            self.assertEqual(rid, 'run')
            events.append('freeze')
        with patch.object(launch.contexts, 'bind_run', side_effect=bind), \
             patch.object(limits, 'freeze_bound_record_limits', side_effect=freeze):
            with launch.freeze_run(conn, 'run', dict(encounter_id='e',version_id='v')):
                events.append('insert')
        self.assertEqual(events, ['begin','insert','bind','freeze','end'])
        conn.commit.assert_not_called()
