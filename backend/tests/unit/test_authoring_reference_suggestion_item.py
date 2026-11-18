"""Pure offline contracts for normalizing reference suggestion leaf items."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import logging
import unittest

from pydantic import ValidationError

from app.schemas.authoring_assist import ReferenceSuggestionItem, ReferenceSuggestionOutput


LOGGER='app.schemas.authoring_assist'


class ReferenceSuggestionItemNormalizationTests(unittest.TestCase):
    def test_extra_fields_are_dropped_and_existing_reason_wins_without_mutation(self):
        source=dict(id='R00001',reason='作者可见的原理由',dependency='definition',
            notes={'synthetic':'不应覆盖已有理由'},synthetic_extra='不采用')
        original=deepcopy(source)
        with self.assertLogs(LOGGER,level='INFO') as captured:
            parsed=ReferenceSuggestionItem.model_validate(source).model_dump()
        self.assertEqual(parsed,dict(id='R00001',reason='作者可见的原理由',dependency='definition'))
        self.assertEqual(source,original)
        self.assertEqual(len(captured.records),1)
        self.assertEqual(captured.records[0].extra_count,2)
        self.assertEqual(captured.records[0].reason_source,'existing')
        schema=ReferenceSuggestionItem.model_json_schema()
        self.assertFalse(schema['additionalProperties'])
        self.assertEqual(set(schema['required']),{'id','reason','dependency'})
        self.assertEqual(set(schema['properties']),{'id','reason','dependency'})

    def test_notes_supplies_missing_reason_through_nested_string_containers(self):
        item=dict(id='R00002',notes='原 notes 的完整内容，不改写。',dependency='exception')
        output=json.dumps(dict(reviewed_ids=['R00002'],aspects=json.dumps([
            dict(aspect_id='aspect:0',suggested=json.dumps([json.dumps(item)]),possible='[]')
        ])))
        with self.assertLogs(LOGGER,level='INFO') as captured:
            parsed=ReferenceSuggestionOutput.model_validate(output).model_dump()
        self.assertEqual(parsed['aspects'][0]['suggested'],[
            dict(id='R00002',reason=item['notes'],dependency='exception')])
        self.assertEqual(captured.records[0].reason_source,'notes')

    def test_missing_reason_and_notes_keeps_item_with_placeholder_once(self):
        source=dict(id='R00003',dependency='none')
        original=deepcopy(source)
        with self.assertLogs(LOGGER,level='INFO') as captured:
            parsed=ReferenceSuggestionItem.model_validate(source).model_dump()
        self.assertEqual(parsed,dict(id='R00003',reason='助手未说明理由',dependency='none'))
        self.assertEqual(source,original)
        self.assertEqual(captured.records[0].reason_source,'placeholder')
        self.assertEqual(captured.records[0].extra_count,0)
        with self.assertNoLogs(LOGGER,level='INFO'):
            self.assertEqual(ReferenceSuggestionItem.model_validate(parsed).model_dump(),parsed)

    def test_diagnostics_are_safe_and_other_structure_errors_remain_strict(self):
        sentinels=['SENSITIVE_ID_SENTINEL','SENSITIVE_REASON_SENTINEL',
            'SENSITIVE_KEY_SENTINEL','SENSITIVE_VALUE_SENTINEL']
        source=dict(id=sentinels[0],reason=sentinels[1],dependency='none')
        source[sentinels[2]]=sentinels[3]
        with self.assertLogs(LOGGER,level='INFO') as captured:
            ReferenceSuggestionItem.model_validate(source)
        self.assertEqual(len(captured.records),1)
        record=captured.records[0]
        self.assertEqual(record.levelno,logging.WARNING)
        self.assertEqual(record.getMessage(),'reference_suggestion_item_normalized extra_count=1 reason_source=existing')
        self.assertEqual(record.extra_count,1)
        self.assertEqual(record.reason_source,'existing')
        message=logging.Formatter('%(message)s').format(record)
        self.assertIn('extra_count=1',message)
        self.assertIn('reason_source=existing',message)
        rendered=json.dumps(record.__dict__,ensure_ascii=False,default=str)
        for sentinel in sentinels:
            self.assertNotIn(sentinel,rendered)
            self.assertNotIn(sentinel,message)
        invalid_values=['',None,3,False,[],{},'x'*301]
        for key in ('reason','notes'):
            for value in invalid_values:
                with self.subTest(key=key,value_type=type(value).__name__),self.assertRaises(ValidationError):
                    ReferenceSuggestionItem.model_validate(dict(id='R00001',dependency='none',**{key:value}))
        for value in invalid_values:
            with self.subTest(existing_reason_type=type(value).__name__),self.assertRaises(ValidationError):
                ReferenceSuggestionItem.model_validate(dict(id='R00001',dependency='none',reason=value,notes='不能代替无效 reason'))
        for invalid in (dict(dependency='none'),dict(id=3,dependency='none'),
                dict(id='x'*41,dependency='none'),dict(id='R00001'),
                dict(id='R00001',dependency='invented'),dict(id='R00001',dependency=None)):
            with self.subTest(invalid=invalid),self.assertRaises(ValidationError):
                ReferenceSuggestionItem.model_validate(invalid)
        for invalid in (
                dict(reviewed_ids=[],aspects=[dict(aspect_id='a',suggested=[],possible=[],extra='x')]),
                dict(reviewed_ids=[],aspects=[dict(aspect_id='a',suggested=[],possible=[])],extra='x')):
            with self.subTest(level='non_item'),self.assertRaises(ValidationError):
                ReferenceSuggestionOutput.model_validate(invalid)


if __name__=='__main__':
    unittest.main()
