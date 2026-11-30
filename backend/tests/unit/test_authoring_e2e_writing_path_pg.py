"""Record writing: describe -> trial -> hand-off -> publish -> formal run -> result page -> export."""
from tests.support import test_env  # noqa: F401

import json
import re
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from app.services import authoring_workspace_writing as writing
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder
from tests.support.b2_configuration import CAPACITY

TEXT = '根据一份住院病历写一份报告。第一部分写本次入院情况。第二部分写诊疗经过。'
SECTIONS = [dict(title='入院情况', source_quotes=['第一部分写本次入院情况。']),
            dict(title='诊疗经过', source_quotes=['第二部分写诊疗经过。'])]
SUGGESTION = dict(processing='encounter', name='病历报告', multi_step=False, task_intent={'kind': 'writing'},
                  sections={'purpose': TEXT}, writing_sections=SECTIONS)


def _body(messages):
    for message in reversed(messages):
        if message.get('role') == 'user':
            try:
                return json.loads(message['content'])
            except (TypeError, ValueError):
                return None
    return None


def write(messages, tools, **kwargs):
    """A model that writes each requested section from one delivered original, cited by its alias."""
    body = _body(messages) or {}
    materials = [row for row in body.get('materials') or [] if row.get('ref') and row.get('text')]
    sections = body.get('sections') or []
    if not materials or not sections:
        return dict(content='', finish_reason='stop')
    first = materials[0]
    sentence = re.split(r'(?<=[。！？\n])', first['text'].strip())[0].strip() or first['text'].strip()
    if len(sections) == 1:
        content = f'{sections[0].get("title") or ""}\n{sentence}[{first["ref"]}]'
    else:
        content = '\n'.join(f'## {section.get("title")}\n{sentence}[{first["ref"]}]' for section in sections)
    return dict(content=content, finish_reason='stop')


def budgeted(reply):
    """Account the call on the active loop budget, as the real transport does before sending."""
    from app.services.tool_loop_budget import ACTIVE_TOOL_LOOP_BUDGET

    def call(messages, tools, **kwargs):
        response = reply(messages, tools, **kwargs)
        response.setdefault('usage', {'prompt_tokens': 1000, 'completion_tokens': 100, 'total_tokens': 1100})
        loop = ACTIVE_TOOL_LOOP_BUDGET.get()
        if loop is not None:
            reserved = loop.reserve_attempt(loop.payload(messages, list(tools or []), kwargs))
            loop.input_sent(messages)
            loop.record_usage(reserved, response['usage'])
        return response
    return call


class WritingPathPG(AuthoringPathPG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch('app.services.patient_record_models.resolve_skill_run_model',
            return_value=SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline',
                                         config_version=1, model_capacity=CAPACITY)))

    def admin_approves_record_trial(self, path, run_id):
        """Record skills: the administrator approves the handed-off trial, then publishes (EncounterTrialReview)."""
        current = path.workspace['current']
        skill_id = next(a['skill_id'] for a in path.workspace['attempts'] if a['run_id'] == current['run_id'])
        base = f'/api/v1/skills/{skill_id}/versions/{current["version_id"]}'
        ready = path.ok(path.admin.get(base + '/encounter-trial-readiness', params={'run_id': run_id}))
        self.assertTrue(ready.get('can_approve', ready.get('ready', True)), ready)
        path.ok(path.admin.post(base + '/encounter-trial-approval', json={'run_id': run_id}))
        path.ok(path.admin.post(f'/api/v1/skills/{skill_id}/publish', json={'version_id': current['version_id']}))
        path.skill_id, path.version_id = skill_id, current['version_id']

    def saved_error(self, run_id, responder=None):
        with self.connection() as conn:
            row = conn.execute('SELECT error_text,error_stage,trace_json FROM general_runs WHERE run_id=%s',
                               (run_id,)).fetchone()
        steps = (json.loads(row['trace_json'] or '{}').get('agent_trace') or {}).get('steps') or []
        return dict(error=row['error_text'], stage=row['error_stage'], calls=len(responder.calls) if responder else None,
                    steps=[{k: v for k, v in step.items() if k in ('step', 'tool', 'phase', 'reason', 'error')}
                           for step in steps][-8:])

    def test_member_describes_trials_hands_off_and_runs_a_published_writing_skill(self):
        sample, formal = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], writing.KEY)
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})

        responder = Responder(budgeted(write))
        trial = path.trial(responder)
        self.assertEqual(trial['status'], 'success', self.saved_error(trial['run_id'], responder))
        self.assertEqual(trial['result_completion']['state'], 'complete', trial['result_completion'])
        self.assertTrue(trial['result_completion']['label'].startswith('已完成'))
        self.assertTrue(trial['model_usage']['tokens'] > 0)
        self.assert_reader_clean(trial, where='writing trial preview')

        path.hand_to_admin(trial)
        self.admin_approves_record_trial(path, trial['run_id'])

        run = path.formal_run(Responder(budgeted(write)), general_input={'encounter': formal})
        self.assertEqual(run['status'], 'success', run.get('error_text'))
        self.assertEqual(run['result_status_facts']['state'], run['result_completion']['state'])
        self.assertEqual(run['result_completion']['state'], 'complete')
        self.assertTrue(run['model_usage']['tokens'] > 0)
        self.assert_reader_clean(run, where='writing formal run detail')

        exported = path.member.get(f'/api/v1/skill-runs/{run["run_id"]}/result-view/export')
        self.assertEqual(exported.status_code, 200, exported.text[:500])
        self.assertTrue(exported.content)

    def test_large_record_recovers_after_every_initial_draft_is_empty(self):
        from app.services.material_blocks.record_writing import DRAFT_EMPTY_RECOVERY

        sample = self.mda_record(extra_rows=[dict(data_source='ADMISSION_RECORD', data_type='DOCUMENT',
            text=f'合成记录第 {i} 段。' + '本段用于试跑。' * 1800, fields={}) for i in range(16)])
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(adapter_key=writing.KEY,
            material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        phases = []

        def reply(messages, tools, **kwargs):
            body = _body(messages) or {}
            prompt = messages[0]['content']
            if '只整理当前原文包' in prompt:
                recover = DRAFT_EMPTY_RECOVERY in prompt
                phases.append('recovery' if recover else 'empty')
                if not recover:
                    return dict(content='{"sections":{}}', finish_reason='stop')
                source = next(row for row in body['materials'] if row.get('text') and not row.get('navigation_only'))
                sentence = re.split(r'(?<=[。！？\n])', source['text'].strip())[0].strip()
                return dict(content=json.dumps({'sections': {section['key']: [f'{sentence}[{source["ref"]}]']
                    for section in body['sections']}}), finish_reason='stop')
            phases.append('composition')
            if body.get('drafts'):
                return dict(content=f'## {body["sections"][0]["title"]}\n{body["drafts"][0]}', finish_reason='stop')
            return write(messages, tools, **kwargs)

        trial = path.trial(Responder(budgeted(reply)))
        self.assertEqual(trial['status'], 'success', self.saved_error(trial['run_id']))
        self.assertGreaterEqual(phases.count('empty'), 2, phases)
        self.assertEqual(phases.count('recovery'), phases.count('empty'), phases)
        self.assertIn('composition', phases)
        self.assertEqual(trial['result_completion']['state'], 'complete')


if __name__ == '__main__':
    unittest.main()
