from tests.support import test_env  # noqa: F401

import json
import unittest
import uuid

from app.core.database import execute, fetch_one, get_conn, init_db, utc_now_iso
from tests.support.pg_temp_schema import set_up_temp_pg_schema, tear_down_temp_pg_schema


class StartupKeepsVersionContentTests(unittest.TestCase):
    """Restarting must not rewrite saved versions: content release pins their hash."""

    @classmethod
    def setUpClass(cls):
        set_up_temp_pg_schema(cls, prefix='startup_keep')

    @classmethod
    def tearDownClass(cls):
        tear_down_temp_pg_schema(cls)

    def test_restart_keeps_auto_entry_shell_policy(self):
        skill_id, version_id, now = str(uuid.uuid4()), str(uuid.uuid4()), utc_now_iso()
        with get_conn() as conn:
            execute(conn, '''INSERT INTO skills(skill_id, skill_name, skill_code, skill_category, applicable_review_type, status,
                skill_scope, execution_profile, created_at, updated_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
                (skill_id, 's', 's_' + skill_id[:8], 'drug', 'general', 'published', 'general', 'general_flexible', now, now))
            execute(conn, '''INSERT INTO skill_versions(skill_version_id, skill_id, version_label, entry_shell_policy,
                launch_contract_json, created_at) VALUES (%s,%s,%s,%s,%s,%s)''',
                (version_id, skill_id, 'v1', 'auto', json.dumps({'mode': 'workspace'}), now))
            conn.commit()
        init_db()
        with get_conn() as conn:
            row = fetch_one(conn, 'SELECT entry_shell_policy FROM skill_versions WHERE skill_version_id=%s', (version_id,))
        self.assertEqual(row['entry_shell_policy'], 'auto')


if __name__ == '__main__':
    unittest.main()
