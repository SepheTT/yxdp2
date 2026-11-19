"""Performance regressions in deterministic reference preparation."""
from tests.support import test_env  # noqa: F401
from unittest import TestCase
from unittest.mock import patch

from app.services import authoring_reference_scope as reference
from app.services import authoring_runtime_bridge as bridge
from app.services import general_authoring_session_service as sessions
from app.services.tool_runtime import read_skill_kb_section_tool as reader
from tests.unit.test_authoring_reference_scope import IDENTITY


class ReferencePreparationWorkTests(TestCase):
    def test_catalogue_reads_each_structural_locator_once(self):
        units, hits = [], []
        for group in range(40):
            for window in range(8):
                order = len(units)
                text = f'合成原文{group}-{window}'
                units.append(dict(kb_chunk_id=f'c{order}', source_unit_id=f'u{order}', page_no=group+1,
                    chars=len(text), ir_order=order, section_path_json=[f'合成小节{group}'],
                    source_ref_json={('table_id' if group % 2 else 'figure_id'):f'container-{group}'}))
                hits.append(dict(chunk_id=f'c{order}', text=text))
        with patch.object(reader, '_ref', wraps=reader._ref) as read_ref:
            candidates = reference.candidates(IDENTITY, units, hits)
        self.assertEqual(len(candidates), 40)
        self.assertEqual([r['chunk_id'] for e in candidates for r in e['scope']['ranges']],
            [u['kb_chunk_id'] for u in units])
        self.assertLessEqual(read_ref.call_count, len(units))

    def test_index_preserves_split_window_and_table_before_figure_closure(self):
        units = [dict(kb_chunk_id=f'c{i}', source_unit_id=source, source_ref_json=ref)
            for i, (source, ref) in enumerate((
                ('a', {'table_id': 'table'}),
                ('b', {'table_id': 'table', 'figure_id': 'figure'}),
                ('c', {'figure_id': 'figure'}),
                ('a', {}),
            ))]
        self.assertEqual(reference.structural_members(units, ['c0']), [units[i] for i in (0, 1, 3)])
        self.assertEqual(reference.structural_members(units, ['c2']), units)

    def test_bridge_candidate_checks_source_and_candidate_once(self):
        source = {'runtime_bridge': {'generation_key': 'synthetic'}}
        session = dict(form_source=source, object_type='skill')
        candidate = dict(skill_spec={})
        from app.services import authoring_form_assembler as assembler
        from app.services import runtime_capability_catalog_service as catalog

        with patch.object(bridge, 'validate_bridge_source') as verify, \
                patch.object(catalog, 'build_runtime_capability_catalog', return_value={}), \
                patch.object(catalog, 'catalog_for_authoring_session', return_value={}), \
                patch.object(catalog, 'validate_catalog_selection', return_value=[]), \
                patch.object(assembler, 'validate_form_source', return_value=[]), \
                patch.object(sessions, 'validate_skill_candidate', return_value=[]), \
                patch.object(sessions, '_assert_skill_operations_from_catalog', return_value=[]):
            self.assertEqual(sessions.validate_candidate_for_session(
                None, session=session, candidate=candidate, user_id='owner', is_admin=False), [])
        verify.assert_called_once_with(None, source, 'owner', is_admin=False, candidate=candidate)

    def test_bridge_projection_never_takes_a_draft_write_lock(self):
        with patch.object(bridge, '_owned_context', side_effect=LookupError) as load:
            with self.assertRaises(LookupError):
                bridge.get_bridge(None, form_draft_id='draft', user_id='owner')
        load.assert_called_once_with(None, 'draft', user_id='owner', is_admin=False, for_update=False)
