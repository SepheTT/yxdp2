"""Real SQL precedence regression; uses only transaction-local synthetic tables."""
import json
import unittest
from unittest.mock import patch

from app.core.database import get_conn
from app.services import table_review_tool_inputs as service, user_table_review
from app.services.check_runner import tools
from app.services.check_runner.model import ToolSpec


class TableToolInputsPGTests(unittest.TestCase):
    def test_latest_successful_fill_then_list_for_exact_version(self):
        graph = user_table_review.definition('核对', reviewer={'skill_id': 'child', 'skill_version_id': 'pinned'})
        registry = {'module_one': ToolSpec(name='module_one', label='模块一', purpose='核对',
                     inputs=(('value', '输入', True),), default_options={})}
        with get_conn() as conn, patch.dict(tools.REGISTRY, registry, clear=True), \
             patch('app.services.check_runner.contract.declaration', return_value={'checks': [{'tools': ['module_one']}] }):
            conn.execute('CREATE TEMP TABLE skill_versions(skill_id text, skill_version_id text, skill_config_json jsonb) ON COMMIT DROP')
            conn.execute('''CREATE TEMP TABLE general_runs(run_id text, skill_id text, skill_version_id text,
                status text, run_purpose text, options_json jsonb, created_at integer) ON COMMIT DROP''')
            conn.execute("INSERT INTO skill_versions VALUES ('child','pinned','{}'),('child','newest','{}')")
            rows = [('old-fill', 'pinned', 'success', 'fill', 1, '旧列'),
                    ('new-fill', 'pinned', 'success', 'fill', 2, '新列'),
                    ('latest-list', 'pinned', 'success', 'list', 3, '清单列'),
                    ('failed-fill', 'pinned', 'failed', 'fill', 4, '失败列'),
                    ('other-version', 'newest', 'success', 'fill', 5, '其他版本列')]
            for run, ver, status, stage, created, field in rows:
                options = {'check_runner_trial': {'stage': stage, 'mapping': {'tool_inputs': {'module_one': {'value': field}}}}}
                conn.execute('INSERT INTO general_runs VALUES (%s,%s,%s,%s,%s,%s,%s)',
                             (run, 'child', ver, status, 'studio_eval', json.dumps(options), created))
            fields = {row[-1]: row[-1] for row in rows}
            def read():
                return service.inspect_tool_inputs(conn, graph, {'fields': fields})['tool_bindings_default']
            self.assertEqual(read(), {'module_one': {'value': '新列'}})
            conn.execute("DELETE FROM general_runs WHERE skill_version_id='pinned' AND status='success' AND run_id LIKE '%fill'")
            self.assertEqual(read(), {'module_one': {'value': '清单列'}})
            conn.execute("DELETE FROM general_runs WHERE skill_version_id='pinned' AND status='success'")
            self.assertEqual(read(), {})
