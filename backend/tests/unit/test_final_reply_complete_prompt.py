from tests.support import test_env  # noqa: F401
import unittest

from app.services import general_task_service as general


class FinalReplyCompletePromptTests(unittest.TestCase):
    """Live table item 19 (child fe34ea6f): after one more search the last reply
    was only an addendum, so the object's per-item conclusions were lost."""

    def test_every_skill_system_prompt_requires_a_complete_last_reply(self):
        prompt = general._build_system_prompt({'clinical_intent': '审核一张处方'})
        self.assertIn('最后一次回复必须是完整结果', prompt)
        self.assertIn('不能只写补充或修改的部分', prompt)


if __name__ == '__main__':
    unittest.main()
