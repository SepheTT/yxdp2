from tests.support import test_env  # noqa: F401
import unittest
from app.services.author_result_service import organize


class ProblemOnlyTests(unittest.TestCase):
    def test_normal_reason_is_not_input_to_problem_only_prose(self):
        import json
        result = dict(status='success',output_object=dict(schema_version='check_items/v1',completion={'status':'complete'},items=[
            dict(check_label='正常检查',conclusion_code='no_concern',reason='不应逐条出现的正常说明',basis=[]),
            dict(check_label='需人工检查',conclusion_code='manual_required',reason='缺少必要资料',basis=[])]))
        shape=dict(kind='row',show='problems_only',fields=[dict(key='f1',label='点评要点',type='text')])
        captured=[]
        def model(messages,tools):
            captured.append(str(messages))
            return dict(tool_calls=[dict(function=dict(name='submit_result',arguments=json.dumps({'点评要点':'缺少必要资料','_sources':{}})))])
        organize(dict(output_schema={'author_shape':shape}),result,call_model=model)
        self.assertNotIn('不应逐条出现的正常说明',captured[0])
        self.assertIn('缺少必要资料',captured[0])
