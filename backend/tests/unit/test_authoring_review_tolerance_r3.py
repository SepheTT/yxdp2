"""Review advice is validated per item; bad advice cannot discard good advice."""
from tests.support import test_env  # noqa: F401

from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.schemas.authoring_form import AuthoringFormInput
from app.schemas.authoring_assist import RequirementReviewOutput
from app.services import authoring_assist_service as assist
from tests.unit import test_authoring_review_format_retry_r2 as retry_tests

StructuredReplyClient = retry_tests.StructuredReplyClient
valid_review = retry_tests.valid_review


def mixed_review(topic):
    output = valid_review(topic)
    output['issues'] = [
        dict(kind='其他', quote='按作者给定规则核对。', problem='需要核对原文中的要求。', suggestion='建议核对，请确认'),
        dict(kind='其他', quote='按作者给定规则核对。', problem={'private': 'INVALID_PRIVATE'}, suggestion='建议核对'),
        'INVALID_PRIVATE',
        dict(kind='其他', quote='作者从未写过的句子', problem='无原文支持', suggestion='建议核对，请确认'),
    ]
    output['questions'] = [
        dict(gap='其他', question='是否还有其他要求？', why='需要作者确认。'),
        dict(gap='其他', question=[], why='INVALID_PRIVATE'),
    ]
    output['written']['依据资料'] = dict(status='写了', quote={'private': 'INVALID_PRIVATE'})
    output['documents'] = [17, None]
    output['discarded_items'] = {'issues': 8000}
    return output


class ReviewToleranceTests(unittest.TestCase):
    setUp = retry_tests.ReviewFormatRetryTests.setUp
    review = retry_tests.ReviewFormatRetryTests.review
    def test_mixed_items_keep_valid_advice_without_retry_for_three_objects(self):
        for topic in ('用药', '医保收费', '检查检验'):
            with self.subTest(topic=topic):
                client = StructuredReplyClient(json.dumps(mixed_review(topic)))
                result = self.review(client, topic)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(len(result['issues']), 1)
                self.assertEqual(len(result['questions']), 1)
                self.assertEqual(result['issues'][0]['quote'], '按作者给定规则核对。')
                self.assertEqual(result['discarded_items']['issues'], 3)
                self.assertEqual(result['discarded_source_quotes'], 1)
                self.assertEqual(result['discarded_items']['questions'], 1)
                self.assertEqual(result['discarded_items']['documents'], 2)
                self.assertEqual(result['discarded_items']['written'], 1)
                self.assertEqual(result['written']['依据资料'],
                                 dict(status='待核对', quote='', verified=False))

    def test_valid_json_with_all_bad_or_missing_blocks_finishes_without_retry(self):
        for payload in ({}, [], None, 'not an object',
                        dict(job=[], split=7, written=None, issues=['bad'], questions=[False], documents=[{}])):
            with self.subTest(payload=payload):
                client = StructuredReplyClient(json.dumps(payload))
                result = self.review(client, '收费')
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(client.calls), 1)
                self.assertEqual(result['issues'], [])
                self.assertEqual(result['questions'], [])
                self.assertEqual(result['job'], dict(what='检查收费表格。', object='其他'))
                self.assertEqual(result['split'], dict(needed=False, parts=[]))
                self.assertTrue(all(item == dict(status='待核对', quote='', verified=False)
                                    for item in result['written'].values()))

    def test_valid_advice_keeps_exact_quote_and_edit_gates(self):
        output = valid_review('用药')
        output['issues'] = [
            dict(kind='其他', quote='按作者给定规则核对。', problem='p', suggestion='s',
                 edit=dict(section='检查项和判断规则', op='replace', find='按作者给定规则', text='按已确认规则')),
            dict(kind='其他', quote='按作者给定规则核对。', problem='p', suggestion='s',
                 edit=dict(section='检查项和判断规则', op='replace', find='并不存在', text='改写')),
        ]
        result = self.review(StructuredReplyClient(json.dumps(output)))
        self.assertEqual(result['issues'][0]['edit'],
                         dict(section='checks', op='replace', find='按作者给定规则', text='按已确认规则'))
        self.assertIsNone(result['issues'][1]['edit'])

    def test_tolerance_metadata_is_host_owned_and_not_in_model_schema(self):
        payload = mixed_review('收费')
        before = deepcopy(payload)
        model = RequirementReviewOutput.model_validate(payload)
        dump = model.model_dump()
        self.assertEqual(payload, before)
        self.assertEqual(dump['discarded_items']['issues'], 2)
        self.assertNotIn('discarded_items', json.dumps(RequirementReviewOutput.model_json_schema()))
        roundtrip = RequirementReviewOutput.model_validate(dump).model_dump()
        self.assertEqual(roundtrip['issues'], dump['issues'])
        self.assertEqual(roundtrip['discarded_items']['issues'], 0)

    def test_discarded_counts_are_kept_with_the_review_for_product_readback(self):
        form = AuthoringFormInput(name='收费', purpose='检查收费表格。', checks='按作者给定规则核对。',
                                  output='列出问题。')
        before = form.model_dump()

        def save_review(conn, **kwargs):
            return dict(review=dict(revision=kwargs['revision'], at='now', result=kwargs['review']))

        with patch.object(assist, '_current_form', return_value=form), \
                patch('app.services.authoring_assist_store.save_review', side_effect=save_review) as save:
            result = assist.review_form(object(), form_draft_id='draft', expected_revision=7, user_id='member',
                                        llm_client=StructuredReplyClient(json.dumps(mixed_review('收费'))))
        self.assertEqual(result['status'], 'done')
        self.assertEqual(result['assist']['review']['result']['discarded_items'], result['discarded_items'])
        self.assertEqual(result['assist']['review']['result']['discarded_source_quotes'], 1)
        self.assertEqual(save.call_args.kwargs['revision'], 7)
        self.assertEqual(form.model_dump(), before)


class ReviewToleranceHTTPTests(unittest.TestCase):
    setUp = retry_tests.ReviewHTTPAttemptTests.setUp
    client = retry_tests.ReviewHTTPAttemptTests.client
    review = retry_tests.ReviewHTTPAttemptTests.review
    def test_parseable_bad_items_make_one_actual_post_for_three_objects(self):
        for topic in ('用药', '医保收费', '检查检验'):
            with self.subTest(topic=topic):
                client, requests, audit = self.client(mixed_review(topic))
                result = self.review(client, topic)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(requests), 1)
                self.assertEqual(audit.call_count, 1)
                self.assertEqual(result['discarded_items']['issues'], 4)

    def test_parseable_non_object_json_never_makes_a_format_retry(self):
        for payload in ('[]', 'null', 'false', '17', '"plain JSON string"'):
            with self.subTest(payload=payload):
                client, requests, audit = self.client(payload)
                result = self.review(client)
                self.assertEqual(result['status'], 'done')
                self.assertEqual(len(requests), 1)
                self.assertEqual(audit.call_count, 1)
                self.assertEqual(result['issues'], [])

    def test_json_correction_feedback_reports_the_actual_syntax_position(self):
        malformed = '{"job": {}} , "issues": []}'
        try:
            json.loads(malformed)
        except json.JSONDecodeError as exc:
            expected = dict(error='JSONDecodeError', message=exc.msg, line=exc.lineno,
                            column=exc.colno, position=exc.pos)
        client, requests, audit = self.client(malformed, valid_review('收费'))
        result = self.review(client, '收费')
        self.assertEqual(result['status'], 'done')
        self.assertEqual(len(requests), 2)
        self.assertEqual(audit.call_count, 2)
        context = json.loads(json.loads(requests[1].content)['messages'][1]['content'])['context']
        self.assertEqual(json.loads(context['previous_format_error']), expected)


if __name__ == '__main__':
    unittest.main()
