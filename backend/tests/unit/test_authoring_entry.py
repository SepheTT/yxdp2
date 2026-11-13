"""Original-word persistence and unchanged legacy JSON contracts; offline only."""
from tests.support import test_env  # noqa: F401
import json
from pathlib import Path
import unittest
from pydantic import ValidationError
from app.schemas.authoring_form import AuthoringFormInput, WorkflowFormInput, UpdateAuthoringFormRequest, parse_form
from app.services.authoring_questions import digest


class AuthoringEntryTests(unittest.TestCase):
    def test_frontend_save_fixtures_are_real_canonical_schema_replies(self):
        cases = json.loads((Path(__file__).parents[1] / 'fixtures/authoring_form/entry-save-roundtrip.json').read_text(encoding='utf-8'))
        self.assertEqual({case['route'] for case in cases}, {'material', 'table', 'document', 'encounter', 'workflow', 'batch'})
        for case in cases:
            with self.subTest(route=case['route']):
                self.assertEqual(parse_form(case['entry_client']).model_dump(), case['entry_server'])
                self.assertEqual(parse_form(case['client']).model_dump(), case['server'])

    def test_legacy_golden_roundtrip_json_and_hash_unchanged(self):
        defaults = dict(name='未命名能力', purpose='', input='', checks='', steps='', output='', basis='', notes='',
                        assets=[], basis_file_ids=[], asset_operations=[], mode='ability', processing='material', record_variant='general_record_check')
        for path in (Path(__file__).parents[1] / 'fixtures/authoring_form').glob('golden-*.json'):
            raw = json.loads(path.read_text(encoding='utf-8'))['form']
            expected = {**defaults, **raw}
            actual = AuthoringFormInput(**raw).model_dump()
            self.assertEqual(actual, expected)
            self.assertEqual(digest(actual), digest(expected))
            self.assertEqual(parse_form(actual).model_dump(), expected)
        cards = dict(schema_version='workflow_cards/v1', form_revision=0, start_fields=[], steps=[], output_fields=[])
        expected = {key: value for key, value in defaults.items() if key not in ('asset_operations', 'processing', 'record_variant')}
        expected.update(mode='workflow', cards=cards)
        actual = WorkflowFormInput(mode='workflow', cards=cards).model_dump()
        self.assertEqual(actual, expected)
        self.assertEqual(digest(parse_form(actual).model_dump()), digest(expected))

    def test_raw_words_and_suggestion_preserved_in_both_modes(self):
        entry = dict(original_text='  原话\r\n否定、例外和空白都保留。\\u0000 ', route=None,
                     suggestion=dict(processing='encounter', multi_step=False))
        for form in (AuthoringFormInput(authoring_entry=entry), WorkflowFormInput(mode='workflow',
                     cards=dict(schema_version='workflow_cards/v1', form_revision=0, start_fields=[], steps=[], output_fields=[]), authoring_entry=entry)):
            self.assertEqual(parse_form(form.model_dump()).authoring_entry.original_text, entry['original_text'])
            self.assertEqual(form.authoring_entry.suggestion.processing, 'encounter')

    def test_entry_is_not_a_runtime_marker_and_invalid_characters_rejected(self):
        form = AuthoringFormInput(authoring_entry=dict(original_text='工作要求', route='encounter'))
        self.assertIsNone(form.authoring_questions)
        for entry in (dict(original_text='a\x00b'), dict(original_text='\ud800'),
                      dict(original_text='x', route='unknown_route'), dict(original_text='x', confirmed=True)):
            with self.assertRaises(ValidationError):
                AuthoringFormInput(authoring_entry=entry)
        with self.assertRaises(ValidationError):
            UpdateAuthoringFormRequest(expected_revision=0, form={}, move_to_questions=True)
