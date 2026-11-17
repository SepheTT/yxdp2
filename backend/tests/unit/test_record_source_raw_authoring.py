"""Authoring uses the same frozen raw scope and target-only source capability."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from uuid import uuid4

from app.services import authoring_runtime_bridge as bridge, authoring_target_scope as scope
from app.services import patient_record_snapshots as snapshots
from app.services.authoring_form_service import AuthoringFormError
from tests.unit.test_authoring_runtime_bridge import checkpoint, FIX
from tests.unit.test_record_source_raw_entries import selection, enumerate_text


class RawAuthoring(unittest.TestCase):
    def scenario(self):
        cp = checkpoint('medication')
        cp['core_rules'][1]['effective_answer']['range'] = '逐条检查明确诊断记载。'
        caps = FIX['capabilities']()
        caps.update(snapshots.authoring_bridge_sources(None, user_id='user', is_admin=False))
        source = next(s for s in caps['sources'] if s.get('raw_projection'))
        quote = bridge.core_answers(cp)['C2']['range']
        proposal = scope.proposal(cp, caps, dict(status='suggested', source_id=source['id'], field_values={},
            author_quote=quote, unsupported_conditions=[], nonmatching_policy='retain_unrecognized',
            nonmatching_author_quote=None))
        c = bridge.propose(cp, caps, source_id=source['id'])['confirmation']
        c.update(label_categories=dict(ok='no_concern', issue='issue', manual='manual_required'),
            object_unit='source_row', columns=[], background_source_ids=[])
        c['target'].update(mode='author_scope', scope_proposal_hash=proposal['proposal_hash'], sample_version_ids=[str(uuid4())])
        return cp, caps, c, proposal, source

    def test_raw_source_is_target_only_and_cannot_expand_background_scope(self):
        cp, caps, c, proposal, source = self.scenario()
        self.assertFalse(source['background_supported'])
        public = bridge.propose(cp, caps, source_id=source['id'])
        self.assertIsNone(public['confirmation']['background_source_ids'])
        self.assertFalse(next(s for s in public['sources'] if s['id']==source['id'])['background_supported'])
        c['background_source_ids'] = [source['id']]
        with self.assertRaises(AuthoringFormError):
            bridge.validate_confirmation(cp, c, caps, target_suggestion=proposal)

    def test_declaration_compile_and_sample_use_identical_projection(self):
        cp, caps, c, proposal, source = self.scenario()
        declaration = scope.declaration(cp, caps, c['target'], proposal)
        self.assertEqual(declaration['selection']['raw_projection'], source['raw_projection'])
        compiled = bridge.compile_bridge(cp, c, caps, name='合成', target_suggestion=proposal)
        actual = compiled['candidate']['skill_spec']['output_schema']['result_contract']['source_rows']['selections'][0]
        self.assertEqual(actual, declaration['selection'])
        rows = enumerate_text('1. 项甲\n2. 项乙')
        synthetic_source = dict(source, data_types=['SYNTHETIC'], name_field='entry_text')
        self.assertEqual(bridge.sample_names(rows, synthetic_source), {'项甲','项乙'})
        receipt = bridge.selection_receipt(rows, synthetic_source, dict(declaration_hash='synthetic'))
        self.assertEqual([receipt[k] for k in ('candidate_count','included_count','excluded_count','unknown_count')], [2,2,0,0])


if __name__ == '__main__':
    unittest.main()
