"""Only one corrective attempt; typography never grants invented rule text."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch
from pydantic import ValidationError
from app.schemas.general_authoring import TableChecksOrganizeOutput
from app.services import general_authoring_session_service as sessions


def reply(quote='核对数量是否超过24；'):
    return dict(turn_type='checks', checks=[dict(label='数量', instruction='核对数量是否超过24', source_quote=quote)])


class OrganizeRecovery(unittest.TestCase):
    def organize(self, model, raw='核对数量是否超过24；'):
        with patch.object(sessions, '_assert_route_stable', return_value=SimpleNamespace()):
            return sessions.organize_checks(None, dict(session_id='synthetic'), raw=raw, user_id='author', llm_client=model)

    def test_quote_retry_contains_the_item_and_actual_returned_quote(self):
        model = MagicMock()
        model.call_structured_exact.side_effect = [(reply('数量不得超过12'), {}), (reply(), {})]
        self.assertEqual(self.organize(model)[0]['source_quote'], '核对数量是否超过24；')
        context = model.call_structured_exact.call_args.kwargs['context']
        self.assertEqual(context['quote_errors'], [dict(item=1, reason_code='source_quote_not_found', source_quote='数量不得超过12')])
        self.assertEqual(model.call_structured_exact.call_count, 2)

    def invalid_output(self):
        try:
            TableChecksOrganizeOutput.model_validate(dict(turn_type='checks', checks=[dict(label='数量', instruction='核对数量')]))
        except ValidationError as exc:
            return exc
        self.fail('fixture should fail validation')

    def test_incomplete_output_gets_exactly_one_repair_with_field_details(self):
        model = MagicMock()
        model.call_structured_exact.side_effect = [self.invalid_output(), (reply(), {})]
        self.organize(model)
        context = model.call_structured_exact.call_args.kwargs['context']
        self.assertEqual(context['output_errors'][0]['item'], 1)
        self.assertEqual(context['output_errors'][0]['field'], ['checks', 0, 'source_quote'])
        self.assertEqual(model.call_structured_exact.call_count, 2)

    def test_second_incomplete_output_stays_failed(self):
        model = MagicMock()
        model.call_structured_exact.side_effect = [self.invalid_output(), self.invalid_output()]
        with self.assertRaises(sessions.AuthoringError) as caught:
            self.organize(model)
        self.assertEqual(caught.exception.reason_code, 'checks_output_invalid')
        self.assertIn('第 1 项', caught.exception.detail)
        self.assertEqual(model.call_structured_exact.call_count, 2)

    def test_invalid_json_shares_the_two_attempt_budget_and_gets_position_feedback(self):
        error = json.JSONDecodeError('invalid JSON', '{"checks": [}', 12)
        model = MagicMock()
        model.call_structured_exact.side_effect = [error, (reply(), {})]
        self.organize(model)
        context = model.call_structured_exact.call_args.kwargs['context']
        self.assertEqual(context['output_errors'][0]['reason_code'], 'invalid_json')
        self.assertEqual(context['output_errors'][0]['returned_value'], error.doc)
        self.assertEqual(context['output_errors'][0]['column'], error.colno)
        self.assertEqual(model.call_structured_exact.call_count, 2)

    def test_mixed_validation_and_quote_failures_share_the_same_attempt_limit(self):
        model = MagicMock()
        model.call_structured_exact.side_effect = [self.invalid_output(), (reply('核对数量是否超过12；'), {})]
        with self.assertRaises(sessions.AuthoringError) as caught:
            self.organize(model)
        self.assertIn('核对数量是否超过12', caught.exception.detail)
        self.assertEqual(model.call_structured_exact.call_count, 2)

    def test_lossless_typography_returns_original_bytes_without_an_extra_call(self):
        raw = '核对 数量是否超过２４；'
        model = MagicMock()
        model.call_structured_exact.return_value = (reply(), {})
        self.assertEqual(self.organize(model, raw)[0]['source_quote'], raw)
        self.assertEqual(model.call_structured_exact.call_count, 1)

    def test_changed_threshold_is_not_normalized_and_ambiguity_is_not_guessed(self):
        for raw, quote in [('核对数量是否超过24；', '核对数量是否超过12；'), ('核对数量24；\n核对 数量２４；', '核对 数量24；')]:
            checks = deepcopy(reply(quote)['checks'])
            self.assertTrue(sessions._align_check_quotes(checks, raw))
            self.assertEqual(checks[0]['source_quote'], quote)


if __name__ == '__main__':
    unittest.main()
