"""Optional check_suggestions candidates never fail the whole workspace understanding call."""
from tests.support import test_env  # noqa: F401
import unittest

from pydantic import TypeAdapter, ValidationError

from app.schemas.authoring_form import WorkspaceDescribeOutput
from app.schemas.authoring_light import CoreAnswer, CoreSuggestion

QUOTE = '入院前用药与首日医嘱逐条比对'


def output(rows):
    return dict(processing='encounter', multi_step=False, name='入院重整', sections={}, check_suggestions=rows)


def c3(**extra):
    basis = dict(aspect_id='a1', mode='reference', **extra.pop('basis_extra', {}))
    return dict(answer=dict(key='C3', standards=[basis], **extra), quote=QUOTE, evidence={'standards': QUOTE})


def kept(rows):
    return WorkspaceDescribeOutput.model_validate(output(rows)).model_dump()['check_suggestions']


class CheckSuggestionsTolerantTests(unittest.TestCase):
    def test_valid_rows_are_unchanged(self):
        rows = [c3(), dict(answer=dict(key='C6', mode='include'), quote=QUOTE, evidence={'mode': QUOTE}, key='C6')]
        expected = [CoreSuggestion.model_validate(row).model_dump() for row in rows]
        self.assertEqual(kept(rows), expected)

    def test_nested_extra_field_is_removed_and_row_kept(self):
        result = kept([c3(basis_extra=dict(advanced_question_ids=[]))])
        self.assertEqual(result, [CoreSuggestion.model_validate(c3()).model_dump()])

    def test_extra_fields_on_row_and_answer_levels_are_removed(self):
        row = c3(note='自造')
        row['advanced_question_ids'] = []
        c9 = dict(answer=dict(key='C9', common=dict(mode='uncertain', advanced_question_ids=[], note='x')), quote=QUOTE)
        result = kept([row, c9])
        self.assertEqual([item['answer']['key'] for item in result], ['C3', 'C9'])
        self.assertNotIn('note', result[0]['answer'])
        self.assertEqual(result[1]['answer']['common']['mode'], 'uncertain')

    def test_misspelled_optional_field_keeps_other_valid_fields(self):
        row = dict(answer=dict(key='C6', mode='include'), quote=QUOTE, evidnce={'mode': QUOTE})
        self.assertEqual(kept([row]), [CoreSuggestion.model_validate(
            dict(answer=dict(key='C6', mode='include'), quote=QUOTE)).model_dump()])

    def test_misspelled_required_field_drops_row(self):
        row = dict(answer=dict(key='C6', mode='include'), qoute=QUOTE)  # missing quote + extra qoute
        self.assertEqual(kept([row]), [])

    def test_outer_key_conflicting_with_answer_key_drops_row(self):
        row = dict(answer=dict(key='C6', mode='include'), quote=QUOTE, key='C5')
        self.assertEqual(kept([row]), [])

    def test_other_errors_drop_only_that_row(self):
        bad_value = dict(answer=dict(key='C6', mode='bogus'), quote=QUOTE)
        mixed = dict(answer=dict(key='C6', mode='bogus', invented=1), quote=QUOTE)
        result = kept(['not a row', bad_value, c3(), mixed, dict(answer=dict(key='C99'), quote=QUOTE)])
        self.assertEqual([item['answer']['key'] for item in result], ['C3'])

    def test_non_list_or_broken_string_is_empty(self):
        for value in ('[{"answer": {"key": "C3"', '', None, 5, dict(answer=dict(key='C3'))):
            with self.subTest(value=value):
                self.assertEqual(kept(value), [])

    def test_at_most_ten_rows_are_kept(self):
        self.assertEqual(len(kept([c3(basis_extra=dict(advanced_question_ids=[]))] * 12)), 10)

    def test_input_rows_are_not_mutated(self):
        row = c3(basis_extra=dict(advanced_question_ids=[]))
        kept([row])
        self.assertIn('advanced_question_ids', row['answer']['standards'][0])

    def test_formal_contract_still_rejects_extra_fields(self):
        with self.assertRaises(ValidationError):
            TypeAdapter(CoreAnswer).validate_python(dict(key='C3', standards=[dict(aspect_id='a1', advanced_question_ids=[])]))
        with self.assertRaises(ValidationError):
            CoreSuggestion.model_validate(c3(note='自造'))


if __name__ == '__main__':
    unittest.main()
