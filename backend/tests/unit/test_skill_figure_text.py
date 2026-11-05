"""Skills receive verified figure text with the shared neutral capability boundary."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch

from app.services.document_source_public_view import FIGURE_NOTICE
from tests.unit.test_search_skill_kb_tool_builder import _gateway_bundle


class SkillFigureTextTests(unittest.TestCase):
    def test_skill_search_opts_in_and_marks_only_figure_text(self):
        from app.services.tool_runtime.search_skill_kb_tool import build_search_skill_kb_payload_executor
        figure = dict(doc_id='doc', doc_title='共识', page_no=5, chunk_id='fig', text='≥2个危险因素', source_type='figure_text')
        prose = dict(doc_id='doc', doc_title='共识', page_no=6, chunk_id='prose', text='合成正文')
        with patch('app.services.document_retrieval_gateway.search', return_value=_gateway_bundle([figure, prose])) as search:
            results = build_search_skill_kb_payload_executor(object(), skill_id='skill', bound_doc_ids=['doc'],
                linearrag_trace=[], actor_user_id='user')({'query': '危险因素', '_runtime_general_run_id': 'run'})['results']
        self.assertIs(search.call_args.kwargs['allow_figure_text'], True)
        self.assertEqual([r.get('notice') for r in results], [FIGURE_NOTICE, None])
        self.assertNotIn('未人工核对', results[0]['notice'])
        self.assertIn('不包含图中连线或路径', results[0]['notice'])
        self.assertEqual(results[0]['content'], '≥2个危险因素')  # the notice never enters citable text


if __name__ == '__main__':
    unittest.main()
