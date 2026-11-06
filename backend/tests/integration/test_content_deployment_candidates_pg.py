"""Picker inventory must not become a copy in every persisted deployment."""
from tests.support import test_env  # noqa: F401

import json
import unittest
import uuid

from app.core.database import dumps_json, fetch_one, loads_json
from app.services import content_deployment_service as service
from tests.unit import test_content_general_install as fixtures


class DeploymentCandidatesPGTests(unittest.TestCase):
    setUpClass = classmethod(fixtures.GeneralInstallPGTests.setUpClass.__func__)
    setUp = fixtures.GeneralInstallPGTests.setUp
    release_fence = fixtures.GeneralInstallPGTests.release_fence
    make_payload = fixtures.GeneralInstallPGTests.make_payload
    archive = fixtures.GeneralInstallPGTests.archive
    upload = fixtures.GeneralInstallPGTests.upload
    preflight = fixtures.GeneralInstallPGTests.preflight

    def persisted(self, deployment_id):
        return fetch_one(self.conn, '''SELECT result_json,octet_length(result_json) AS bytes
            FROM skill_asset_imports WHERE import_id=%s''', (deployment_id,))

    def test_unrelated_inventory_does_not_grow_persisted_preflight_result(self):
        dep = self.upload()
        initial = self.preflight(dep)
        self.assertEqual(initial['status'], 'preflight_passed', initial)
        before = self.persisted(dep)
        prefix = 'unrelated-' + uuid.uuid4().hex
        count = 2000
        self.conn.execute('''INSERT INTO skills
            (skill_id,skill_code,skill_name,skill_category,applicable_review_type,status,created_at,updated_at)
            SELECT %s||i,%s||i,'Unrelated '||i,'general','general_task','draft','fixture','fixture'
            FROM generate_series(1,%s) i''', (prefix, prefix, count))
        self.conn.execute('''INSERT INTO skill_versions
            (skill_version_id,skill_id,version_label,runtime_mode,created_at)
            SELECT %s||i,%s||i,'v1','default','fixture' FROM generate_series(1,%s) i''',
            (prefix, prefix, count))
        self.conn.commit()
        updated = self.preflight(dep)
        self.assertEqual(updated['status'], 'preflight_passed', updated)
        after = self.persisted(dep)
        self.assertNotIn('replacement_candidates', loads_json(after['result_json'], {}))
        self.assertLessEqual(after['bytes'], before['bytes'] + 128)
        # The existing UI still offers unrelated local targets, in the same shape.
        added = [c for c in updated['replacement_candidates'] if c['skill_id'].startswith(prefix)]
        self.assertEqual(len(added), count)
        self.assertEqual(len(updated['replacement_candidates']), len(initial['replacement_candidates']) + count)
        self.assertEqual(set(added[0]), {'skill_id', 'label', 'status', 'asset_type'})
        print('DEPLOYBLOAT_SIZE=' + json.dumps(dict(unrelated_skills=count,
              before_bytes=before['bytes'], after_bytes=after['bytes'],
              before_candidates=len(initial['replacement_candidates']),
              after_candidates=len(updated['replacement_candidates']))))

    def test_legacy_snapshot_reads_and_repreflight_discards_only_candidates(self):
        dep = self.upload()
        self.preflight(dep)
        result = loads_json(self.persisted(dep)['result_json'], {})
        legacy = [dict(skill_id='legacy', label='Legacy', status='draft', asset_type='skill')]
        result.update(replacement_candidates=legacy, target_decisions=dict(replacements={}))
        self.conn.execute('UPDATE skill_asset_imports SET result_json=%s WHERE import_id=%s',
                          (dumps_json(result), dep))
        self.conn.commit()
        self.assertEqual(service.get_content_deployment(self.conn, dep)['replacement_candidates'], legacy)
        updated = self.preflight(dep)
        stored = loads_json(self.persisted(dep)['result_json'], {})
        self.assertNotIn('replacement_candidates', stored)
        self.assertEqual(stored['manifest'], result['manifest'])
        self.assertEqual(updated['target_decisions'], result['target_decisions'])

    def test_inflight_lifecycle_backfill_does_not_save_candidates(self):
        dep = self.upload()
        self.preflight(dep)
        result = loads_json(self.persisted(dep)['result_json'], {})
        result.pop('removals')
        result['replacement_candidates'] = [dict(skill_id='legacy')]
        self.conn.execute("UPDATE skill_asset_imports SET status='validation_required',result_json=%s WHERE import_id=%s",
                          (dumps_json(result), dep))
        self.conn.commit()
        updated = self.preflight(dep)
        stored = loads_json(self.persisted(dep)['result_json'], {})
        self.assertEqual(updated['status'], 'validation_required')
        self.assertIn('removals', stored)
        self.assertNotIn('replacement_candidates', stored)

    def test_archived_selected_target_still_displays_after_activation(self):
        dep = self.upload()
        self.preflight(dep)
        selected = dict(skill_id='old-selected', label='Previously chosen', status='draft', asset_type='skill')
        result = loads_json(self.persisted(dep)['result_json'], {})
        result['target_decisions'] = dict(replacements={self.asset['asset_key']: selected['skill_id']})
        result['replacement_candidate_selections'] = [selected]
        self.conn.execute("UPDATE skill_asset_imports SET status='activated',result_json=%s WHERE import_id=%s",
                          (dumps_json(result), dep))
        self.conn.commit()
        projected = service.get_content_deployment(self.conn, dep)
        self.assertIn(selected, projected['replacement_candidates'])
        self.assertEqual(projected['target_decisions'], result['target_decisions'])
