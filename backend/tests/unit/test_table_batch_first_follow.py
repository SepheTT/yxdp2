from tests.support import test_env  # noqa: F401

from copy import deepcopy
import unittest
from unittest.mock import patch

from app.services import general_workflow_v2_service as workflow
from app.services.user_table_review import FOLLOW_INSTRUCTIONS, ITERATION_ID, definition


def shell(instructions=FOLLOW_INSTRUCTIONS, version='v1'):
    return definition(instructions, reviewer=dict(skill_id='single', skill_version_id=version, input_key='input'), max_concurrency=4)


class FirstShellFollowTests(unittest.TestCase):
    def source(self, graph, *, published_single=True):
        def fetch(conn, query, params):
            if 'is_published=1' in query:
                return None  # no batch version was ever published
            return dict(is_published=1 if published_single else 0)
        with patch.object(workflow, 'fetch_one', side_effect=fetch):
            return workflow.table_batch_follow_publish_source(None, skill_id='batch', version_id='b1',
                workflow_definition=graph, single_version_id='v1')

    def test_platform_written_first_shell_follows_its_published_single(self):
        self.assertEqual(self.source(shell()), dict(single_version_id='v1', replaced_batch_version_id=None))

    def test_anything_else_still_needs_its_own_trial(self):
        changed = shell()
        loop = next(n for n in changed['nodes'] if n['id'] == ITERATION_ID)
        loop['config']['body']['nodes'][0]['config']['template'] += '另外检查费用'
        for graph, published in ((shell('按我的规则检查以下对象。'), True), (changed, True),
                                 (shell(version='v0'), True), (shell(), False)):
            with self.subTest(published=published):
                self.assertIsNone(self.source(deepcopy(graph), published_single=published))


if __name__ == '__main__':
    unittest.main()
