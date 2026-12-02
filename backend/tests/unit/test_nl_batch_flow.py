"""Old batch-plan drafts stay readable; their creation path retired with the old flow editor (Batch 2)."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.schemas.authoring_form import parse_form, FormDescribeOutput


def batch_form(requirement='按科室统计', version='batch-single-version'):
    return parse_form(dict(mode='workflow', name='逐行检查再汇总', purpose='每行按已发布技能检查，最后按科室统计',
        cards=dict(schema_version='workflow_cards/v1', form_revision=0),
        batch_plan=dict(original_text='每行按已发布技能检查，最后按科室统计', object_kind='table', grouping='row',
            child_skill_id='batch-single', child_version_id=version, summary_requirement=requirement, confirmed=True)))


class BatchFlowSchemaTests(unittest.TestCase):
    def test_legacy_report_setting_is_not_copied_to_a_new_workflow_version(self):
        from app.services.general_authoring_service import _v2_version_payload
        historical = {'draft_id': 'historical-test', 'request_id': 'historical-request',
                      'workflow_spec': {'batch_report': {'requirement': '汇总'}}}
        payload = _v2_version_payload(historical, label='test',
            frozen={'format': 'general_workflow_v2', 'nodes': [], 'edges': []})
        self.assertNotIn('batch_report', payload['output_schema'])
        self.assertEqual(historical['workflow_spec']['batch_report']['requirement'], '汇总')

    def test_plain_words_and_summary_roundtrip_without_graph_authoring(self):
        f = batch_form()
        self.assertEqual(parse_form(f.model_dump()).batch_plan.original_text, f.batch_plan.original_text)
        suggestion = FormDescribeOutput(processing='table', multi_step=True, name='逐项检查', batch_plan=dict(
            object_kind='table', grouping='row', child_query='已发布技能', summary_requirement='按科室统计'))
        self.assertEqual(suggestion.batch_plan.summary_requirement, '按科室统计')

    def test_legacy_summary_fields_are_read_without_affecting_author_content(self):
        form = batch_form().model_dump()
        form['output'] = '作者写的每份输出'
        form['batch_plan'].update(summary_scope='batch_only', single_section_edits={'output': '旧副本'})
        reread = parse_form(form).model_dump()
        self.assertEqual(reread['output'], '作者写的每份输出')
        self.assertNotIn('summary_scope', reread['batch_plan'])
        self.assertNotIn('single_section_edits', reread['batch_plan'])

if __name__ == '__main__': unittest.main()
