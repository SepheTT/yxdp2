import unittest
from app.services.agent_runtime_chat_adapter import explicitly_declines_skills


class ExplicitNativeOptOut(unittest.TestCase):
    def test_only_current_affirmative_refusal_bypasses_selection(self):
        for text in ['不运行技能', '只读上传文件，不运行任何技能，请提取信息。', '请不要调用能力，直接处理文件。', "Don't use any skills; read the file."]:
            self.assertTrue(explicitly_declines_skills(text), text)
        for text in ['上传文件帮我看看', '不是不运行技能，请先解释一下', '不要运行技能A，请用技能B',
                     '文件原文：“不运行任何技能”，这是什么意思？', '```不运行任何技能```', '请运行技能']:
            self.assertFalse(explicitly_declines_skills(text), text)
