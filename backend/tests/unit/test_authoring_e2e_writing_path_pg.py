"""Record writing: describe -> trial -> hand-off -> publish -> formal run -> result page -> export."""
from tests.support import test_env  # noqa: F401

import json
from contextlib import nullcontext
import re
import traceback
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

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


def windowed_write(messages, tools, **kwargs):
    """Like write, and on a windowed record drafts each requested section from the window's first original."""
    if '只整理当前原文包' not in messages[0]['content']:
        return write(messages, tools, **kwargs)
    body = _body(messages) or {}
    first = body['materials'][0]
    sentence = re.split(r'(?<=[。！？\n])', first['text'].strip())[0].strip()
    return dict(content=json.dumps({'sections': {row['key']: [f'{sentence}[{first["ref"]}]']
                                                 for row in body['sections']}}, ensure_ascii=False),
                finish_reason='stop')


def nothing_found(messages, tools, **kwargs):
    return dict(content='{"sections":{}}', finish_reason='stop')


def broken(messages, tools, **kwargs):
    raise RuntimeError('synthetic transport failure')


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
        self.assertEqual(path.workspace['review_target']['run_id'], run_id)
        path.admin_publish_record_trial()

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

    def test_large_record_with_only_empty_drafts_can_be_submitted_for_review(self):
        sample = self.mda_record(extra_rows=[dict(data_source='ADMISSION_RECORD', data_type='DOCUMENT',
            text=f'合成记录第 {i} 段。' + '本段用于试跑。' * 1800, fields={}) for i in range(16)])
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(adapter_key=writing.KEY,
            material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        phases = []

        def reply(messages, tools, **kwargs):
            self.assertIn('只整理当前原文包', messages[0]['content'])
            phases.append([row['ref'] for row in _body(messages)['materials']])
            return dict(content='{"sections":{}}', finish_reason='stop')

        trial = path.trial(Responder(budgeted(reply)))
        self.assertEqual(trial['status'], 'success', self.saved_error(trial['run_id']))
        self.assertGreaterEqual(len(phases), 2)
        self.assertEqual(len({tuple(refs) for refs in phases}), len(phases))
        completion = trial['result_completion']
        self.assertEqual(completion['state'], 'complete')
        self.assertEqual(completion['record_writing']['sections'], dict(expected=2, completed=2))
        reading = completion['record_writing']['reading']
        self.assertEqual(reading['processed_chars'], reading['total_chars'])
        self.assertEqual([section['text'] for section in trial['result_view']['sections']],
            ['已通读全文，未找到与本节要求相关的内容。'] * 2)
        self.assertEqual(trial['result_view']['result_completion']['scope_note'],
            f'已逐一处理全部 {len(phases)} 个原文窗口，覆盖全文 {reading["total_chars"]} 字。')
        self.assert_reader_clean(trial, where='writing trial with no relevant content')
        path.hand_to_admin(trial)
        self.admin_approves_record_trial(path, trial['run_id'])

    def test_p0_direct_writing_preview_checks_rebound_legacy_edit_for_the_saved_version(self):
        sample = self.mda_record()
        path = self.path(TEXT, suggestion=dict(SUGGESTION, name='P0-成文自写直达'))
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(adapter_key=writing.KEY,
            material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        trial = path.trial(Responder(budgeted(write)))
        self.assertEqual(trial['status'], 'success', self.saved_error(trial['run_id']))
        base = path.workspace['current']
        view = path.workspace['views'][base['run_id']]
        mark_id = str(uuid4())
        path.update(feedback_run_id=base['run_id'], marks=[dict(mark_id=mark_id, run_id=base['run_id'],
            unit_id=None, unit_digest=view['result_digest'], text='补上出处')])
        new = '入院经过和原始出处'
        path.update(feedback_run_id=base['run_id'], choices=[dict(mark_id=mark_id, choice='self',
            before='本次入院情况', self_text=new)])
        url = f'/api/v1/general-authoring/forms/{path.root}/workspace'
        request = dict(request_key=str(uuid4()), expected_workspace_revision=path.workspace['workspace_revision'],
            purpose='revision', base_version_id=base['version_id'], base_run_id=base['run_id'])
        receipt = path.ok(path.member.post(url + '/revision-preview', json=request))
        edit, = receipt['edits']
        self.assertTrue(edit['landed'], edit)
        self.assertEqual(edit['body']['quote'], new)
        self.assertEqual(edit['instruction']['quote'], new)

        with self.connection() as conn:
            version = conn.execute('SELECT * FROM skill_versions WHERE skill_version_id=%s',
                                   (receipt['version_id'],)).fetchone()
            config = json.loads(version['skill_config_json'])
            self.assertNotIn('workspace_material_binding', config)
            requirements = config['writing_section_requirements']
            target, = [key for key, instruction in requirements.items() if new in instruction]
            requirements[target] = SECTIONS[0]['source_quotes'][0]
            conn.execute('UPDATE skill_versions SET skill_config_json=%s WHERE skill_version_id=%s',
                         (json.dumps(config, ensure_ascii=False), receipt['version_id']))
            conn.commit()
        direct = f'/api/v1/skill-editor/{trial["skill_id"]}/versions/{receipt["version_id"]}/preview-stream'
        refused = path.member.post(direct, json={})
        self.assertEqual((refused.status_code, refused.json()['detail']), (409, 'workspace_edit_not_landed'))

    def test_incomplete_revision_with_audited_body_becomes_current_and_reruns_on_the_new_version(self):
        from app.services import authoring_workspace_service as workspace_service

        # A windowed record, where a revision that finds nothing still succeeds with placeholders only.
        sample = self.mda_record(extra_rows=[dict(data_source='ADMISSION_RECORD', data_type='DOCUMENT',
            text=f'合成记录第 {i} 段。' + '本段用于试跑。' * 1800, fields={}) for i in range(16)])
        path = self.path(TEXT, suggestion=dict(SUGGESTION, name='B1-未完成新版成为当前'))
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(adapter_key=writing.KEY,
            material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        first = path.trial(Responder(budgeted(windowed_write)))
        self.assertEqual(first['status'], 'success', self.saved_error(first['run_id']))
        base = path.workspace['current']
        self.assertEqual(base['run_id'], first['run_id'])
        view = path.workspace['views'][base['run_id']]
        mark_id = str(uuid4())
        path.update(feedback_run_id=base['run_id'], marks=[dict(mark_id=mark_id, run_id=base['run_id'],
            unit_id=None, unit_digest=view['result_digest'], text='补上出处')])
        path.update(feedback_run_id=base['run_id'], choices=[dict(mark_id=mark_id, choice='self',
            before='本次入院情况', self_text='入院经过和原始出处')])
        preview = workspace_service._preview

        def revisions_incomplete(conn, attempt, **kwargs):
            # Stands in for a revision trial that stopped before every section was delivered.
            result = preview(conn, attempt, **kwargs)
            if attempt.get('purpose') == 'revision' and result is not None and result['status'] == 'success':
                return dict(result, result_completion=dict(state='incomplete',
                    parts=[dict(title='诊疗经过', state='incomplete')]))
            return result

        with patch.object(workspace_service, '_preview', side_effect=revisions_incomplete):
            # A failed revision, and an incomplete one without an audited body, keep the old current.
            failed = path.trial(Responder(budgeted(broken)), purpose='revision', base=first)
            self.assertNotEqual(failed['status'], 'success')
            self.assertEqual(path.reload()['current'], base)
            empty = path.trial(Responder(budgeted(nothing_found)), purpose='revision', base=first)
            self.assertEqual(empty['status'], 'success', self.saved_error(empty['run_id']))
            ws = path.reload()
            self.assertEqual(ws['current'], base)
            self.assertFalse(next(a for a in ws['attempts'] if a['run_id'] == empty['run_id'])['complete'])

            # An incomplete revision with an audited body becomes current and cannot be handed in.
            revised = path.trial(Responder(budgeted(windowed_write)), purpose='revision', base=first)
            self.assertEqual(revised['status'], 'success', self.saved_error(revised['run_id']))
            self.assertNotEqual(revised['skill_version_id'], base['version_id'])
            ws = path.reload()
            self.assertEqual(ws['current'], dict(version_id=revised['skill_version_id'], run_id=revised['run_id']))
            self.assertFalse(ws['review_eligible'])
            self.assertIn('补跑', ws['review_loop']['next_step'])
            refused = path.member.put(f'/api/v1/general-authoring/forms/{path.root}/workspace', json=dict(
                expected_workspace_revision=ws['workspace_revision'], review_run_id=revised['run_id']))
            self.assertEqual(refused.status_code, 409)
            partial = dict(revised, result_completion=dict(state='incomplete'))
            with self.connection() as conn:
                self.assertTrue(writing.assess_progress(conn, partial, True))
                # Without a current version a partial result stays a revision base instead.
                self.assertFalse(writing.assess_progress(conn, partial, False))
                # A cancelled trial never becomes current, whatever it wrote.
                self.assertFalse(writing.assess_progress(
                    conn, dict(partial, cancel_requested_at='2026-12-14T00:00:00Z'), True))
                self.assertFalse(writing.assess_progress(conn, dict(partial, status='cancelled'), True))

            # "Run the same material again" now runs the revised version.
            repeat = path.trial(Responder(budgeted(windowed_write)), purpose='repeat', base=revised)
            self.assertEqual(repeat['status'], 'success', self.saved_error(repeat['run_id']))
            self.assertEqual(repeat['skill_version_id'], revised['skill_version_id'])
            self.assertEqual(repeat['result_completion']['state'], 'complete')
            # A repeat follows the current version without replacing it; once complete it can be handed in.
            ws = path.reload()
            self.assertEqual(ws['current']['version_id'], repeat['skill_version_id'])
            self.assertTrue(next(a for a in ws['attempts'] if a['run_id'] == repeat['run_id'])['review_eligible'])
            path.update(review_run_id=repeat['run_id'])
            self.admin_approves_record_trial(path, repeat['run_id'])

    def test_feedback_page_loads_the_bound_record_once_per_review_pass(self):
        """With a mark on the draft every reload re-resolves the trial's citations; they share one record read."""
        from app.services import patient_record_bound_snapshot, patient_record_snapshots

        sample = self.mda_record()
        path = self.path(TEXT, suggestion=dict(SUGGESTION, name='草稿页一次读取'))
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(adapter_key=writing.KEY,
            material_id=sample['encounter_id'], material_revision=sample['version_id'])})

        def cite_all(messages, tools, **kwargs):
            body = _body(messages) or {}
            materials = [row for row in body.get('materials') or [] if row.get('ref') and row.get('text')]
            lines = [f'{row["text"].strip().splitlines()[0]}[{row["ref"]}]' for row in materials]
            content = '\n'.join(f'## {section.get("title")}\n' + '\n'.join(lines) for section in body.get('sections') or [])
            return dict(content=content, finish_reason='stop')

        trial = path.trial(Responder(budgeted(cite_all)))
        self.assertEqual(trial['status'], 'success', self.saved_error(trial['run_id']))
        base = path.workspace['current']
        view = path.workspace['views'][base['run_id']]
        path.update(feedback_run_id=base['run_id'], marks=[dict(mark_id=str(uuid4()), run_id=base['run_id'],
            unit_id=None, unit_digest=view['result_digest'], text='补上出处')])
        with self.connection() as conn:
            output = json.loads(conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s',
                                             (base['run_id'],)).fetchone()['output_object_json'])
        claims = [claim for claim in output['record_writing']['source_claims'].values()
                  if claim.get('source_kind') == 'record']
        self.assertGreater(len(claims), 2, 'the trial must cite several originals for the count to mean anything')

        loads = []
        original = patient_record_snapshots.load_snapshot

        def counted(*args, **kwargs):
            # Only reads made while re-resolving trial citations; material and review gates read separately.
            if any(frame.filename.endswith('authoring_review_facts.py') for frame in traceback.extract_stack()):
                loads.append(1)
            return original(*args, **kwargs)

        with patch.object(patient_record_snapshots, 'load_snapshot', side_effect=counted):
            workspace = path.reload()
        # Feedback facts and the review loop each resolve the trial once: one record read apiece,
        # not one per citation.
        self.assertLessEqual(len(loads), 2, len(loads))
        # Without an applicable record binding there is no session: the original per-citation path,
        # which must give the same page.
        with patch.object(patient_record_bound_snapshot, 'launch_reading_session', lambda conn, run_id: nullcontext()):
            unshared = path.reload()
        self.assertEqual(json.dumps(workspace, sort_keys=True), json.dumps(unshared, sort_keys=True))
        # A binding the shared read cannot reuse (historical fences) falls back to the full check per citation.
        with patch.object(patient_record_bound_snapshot.BoundSnapshotSession, 'ensure',
                          side_effect=ValueError('PATIENT_RECORD_SCOPE_CHANGED')):
            refused = path.reload()
        self.assertEqual(json.dumps(workspace, sort_keys=True), json.dumps(refused, sort_keys=True))
        excerpts = [entry['excerpt'] for feedback in workspace['feedback'].values() for fact in feedback['facts'].values()
                    for item in fact['items'] for entry in (item.get('delivery') or {}).get('entries', ())]
        self.assertGreater(len(excerpts), 2, 'the shared read must still resolve every cited original')

if __name__ == '__main__':
    unittest.main()
