"""Run-time questions on record writing: declare -> trial answers -> hand-off -> publish -> formal run -> readback."""
from tests.support import test_env  # noqa: F401

import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from app.services import authoring_workspace_writing as writing
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder
from tests.support.b2_configuration import CAPACITY
from app.services.material_blocks.record_writing import NAME_LIST_SECTION_REQUIREMENT
from tests.unit.test_authoring_e2e_writing_path_pg import SECTIONS, SUGGESTION, TEXT, _body, budgeted, write

WEIGHT, ANTICOAGULANT, ALLERGY = '患者体重（kg）', '出院后是否继续用抗凝药', '过敏史补充'
QUESTIONS = [dict(label=WEIGHT, example='62'), dict(label=ANTICOAGULANT, required=False, yes_no=True)]


class RecordingWriter:
    """The offline writer, keeping every user_request the writing runtime delivered."""

    def __init__(self):
        self.requests = []

    def __call__(self, messages, tools, **kwargs):
        body = _body(messages) or {}
        if 'user_request' in body:
            self.requests.append(body['user_request'])
        return write(messages, tools, **kwargs)


class RunFieldsWritingPG(AuthoringPathPG, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch('app.services.patient_record_models.resolve_skill_run_model',
            return_value=SimpleNamespace(model_name='synthetic-approved-runtime', model_id='offline',
                                         config_version=1, model_capacity=CAPACITY)))

    def start(self, path, purpose='initial', base=None):
        return path.member.post(f'/api/v1/general-authoring/forms/{path.root}/workspace/runs', json=dict(
            request_key=str(uuid4()), expected_workspace_revision=path.workspace['workspace_revision'],
            purpose=purpose, **(dict(base_run_id=base['run_id'], base_version_id=base['version_id']) if base else {})))

    def version_fields(self, version_id):
        with self.connection() as conn:
            row = conn.execute('SELECT input_schema_json FROM skill_versions WHERE skill_version_id=%s',
                               (version_id,)).fetchone()
        schema = row['input_schema_json']
        return (json.loads(schema) if isinstance(schema, str) else schema)['fields']

    def test_declared_questions_are_asked_bound_verbatim_and_read_back(self):
        sample, formal = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], writing.KEY)
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        shape = path.workspace['shape']
        self.assertEqual(path.workspace['run_fields'], [])

        # Declaring the questions keeps every other confirmation.
        path.update(run_fields=QUESTIONS)
        fields = path.workspace['run_fields']
        self.assertEqual([f['label'] for f in fields], [WEIGHT, ANTICOAGULANT])
        self.assertTrue(all(f['key'].startswith('ask_') for f in fields))
        self.assertEqual(path.workspace['shape'], shape)
        weight, anticoagulant = fields[0]['key'], fields[1]['key']

        # A required question left empty stops the trial with its name, not an anonymous 422.
        refused = self.start(path)
        self.assertEqual(refused.status_code, 422, refused.text[:500])
        self.assertEqual(refused.json()['detail']['message'], f'还没填：{WEIGHT}')

        path.update(run_values={weight: '23'})
        self.assertEqual(path.workspace['run_values'], {weight: '23'})
        trial_writer = RecordingWriter()
        trial = path.trial(Responder(budgeted(trial_writer)))
        self.assertEqual(trial['status'], 'success')
        block = f'【使用者本次填写】\n{WEIGHT}：23\n{ANTICOAGULANT}：使用者未填写'
        self.assertTrue(trial_writer.requests)
        self.assertTrue(all(request.endswith(block) for request in trial_writer.requests), trial_writer.requests)
        self.assertEqual(trial['run_answers'], [dict(key=weight, label=WEIGHT, value='23'),
                                                dict(key=anticoagulant, label=ANTICOAGULANT, value=None)])

        version = path.workspace['current']['version_id']
        asked = [f for f in self.version_fields(version) if f.get('asked_at_run')]
        self.assertEqual(asked, [
            dict(key=weight, label=WEIGHT, required=True, asked_at_run=True, type='text', maxLength=200, example='62'),
            dict(key=anticoagulant, label=ANTICOAGULANT, required=False, asked_at_run=True, type='select',
                 options=[dict(value='是', label='是'), dict(value='否', label='否')])])

        path.hand_to_admin(trial)
        path.admin_publish_record_trial()

        # The formal run with the same answers gives the model the same block as the trial.
        formal_writer = RecordingWriter()
        run = path.formal_run(Responder(budgeted(formal_writer)), general_input={'encounter': formal, weight: '23'})
        self.assertEqual(run['status'], 'success', run.get('error_text'))
        self.assertEqual({request[request.index('【'):] for request in formal_writer.requests}, {block})
        self.assertEqual({request[request.index('【'):] for request in trial_writer.requests}, {block})
        self.assertEqual(run['run_answers'], [dict(key=weight, label=WEIGHT, value='23'),
                                              dict(key=anticoagulant, label=ANTICOAGULANT, value=None)])

        answered = path.formal_run(Responder(budgeted(RecordingWriter())),
                                   general_input={'encounter': formal, weight: ' 61.5 ', anticoagulant: '是'})
        self.assertEqual(answered['run_answers'], [dict(key=weight, label=WEIGHT, value='61.5'),
                                                   dict(key=anticoagulant, label=ANTICOAGULANT, value='是')])

        missing = path.member.post('/api/v1/skill-runs', json=dict(skill_id=path.skill_id, skill_version_id=path.version_id,
            runtime_options={'stream': True}, general_input={'encounter': formal}))
        self.assertNotEqual(missing.status_code, 200)
        self.assertIn(WEIGHT, missing.text)

    def test_name_list_is_pasted_whole_looked_up_and_reported(self):
        sample, formal = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        label = '本月重点药品名单'
        path.update(run_fields=[dict(label=label, name_list=True, list_section='诊疗经过')])
        [field] = path.workspace['run_fields']
        self.assertEqual((field['name_list'], field['list_section']), (True, '诊疗经过'))
        pasted = '(集采)合成品种(0.5mg/合成厂家)\n' + '\n'.join(f'未用品种{i}(10ml:1g/某厂)' for i in range(20))
        self.assertGreater(len(pasted), 200)
        path.update(run_values={field['key']: pasted})
        self.assertEqual(path.workspace['run_values'], {field['key']: pasted})
        lists, sent, requirements = [], [], {}

        def recorder(messages, tools, **kwargs):
            body = _body(messages) or {}
            sent.append(json.dumps(messages, ensure_ascii=False))
            if 'name_list' in body:
                lists.append((body['sections'][0]['title'], body['name_list']))
            for section in body.get('sections') or ():
                requirements.setdefault(section['title'], set()).add(section.get('requirement'))
            return write(messages, tools, **kwargs)
        trial = path.trial(Responder(budgeted(recorder)))
        self.assertEqual(trial['status'], 'success')
        self.assertEqual(trial['run_answers'], [dict(key=field['key'], label=label, value=pasted)])
        self.assertTrue(lists)
        for _, listed in lists:
            self.assertEqual([(h['id'], h['name']) for h in listed['hits']], [('L1', '合成品种')])
            self.assertTrue(all(ref.startswith('S') for ref in listed['hits'][0]['refs']))
        # The pasted list is neither a citable answer nor repeated in user_request: only hits are sent.
        self.assertTrue(sent)
        self.assertFalse([request for request in sent if '未用品种' in request])
        version = path.workspace['current']['version_id']
        [compiled] = [f for f in self.version_fields(version) if f.get('asked_at_run')]
        self.assertEqual(compiled, dict(key=field['key'], label=label, required=True, asked_at_run=True,
                                        type='textarea', maxLength=5000, name_list=True, list_section='诊疗经过'))
        with self.connection() as conn:
            row = conn.execute('SELECT output_object_json FROM general_runs WHERE run_id=%s', (trial['run_id'],)).fetchone()
        report = row['output_object_json']
        writing_report = json.loads(report) if isinstance(report, str) else report
        report = writing_report['record_writing']['name_list']
        self.assertNotIn('run_input:answers', json.dumps(writing_report['record_writing'].get('source_claims') or {}))
        # The offline writer never writes 【L1】, so the host lists the hit as not evaluated.
        self.assertEqual(report['delivered'], ['L1'])
        self.assertEqual(len(report['not_found']), 20)
        notes = trial['result_view']['supplementary_notes']
        self.assertIn('已逐项评价 0 项', notes[0])
        self.assertIn('未能按编号确认逐项评价，需人工核对：合成品种', '\n'.join(notes))
        # The id rule rides inside the evaluated section's own requirement, as sent; others are unchanged.
        self.assertTrue(requirements['诊疗经过'])
        self.assertTrue(all(NAME_LIST_SECTION_REQUIREMENT in text for text in requirements['诊疗经过']))
        self.assertFalse([text for text in requirements['入院情况'] if NAME_LIST_SECTION_REQUIREMENT in (text or '')])
        # A first trial with no feedback and nothing changed still lists the gap for the administrator.
        gap = dict(section_title='诊疗经过', uncovered=['合成品种'], undelivered=[], trial_number=1)
        [row] = path.reload()['review_loop']['review_items']
        self.assertEqual((row['label'], row['feedback'], row['review_reasons'], row['name_list_gaps']),
                         ('诊疗经过', [], ['name_list'], [gap]))

        submitted = path.hand_to_admin(trial)['review_target']['review_items']
        self.assertEqual([r['name_list_gaps'] for r in submitted], [[gap]])
        current = path.workspace['current']
        skill_id = next(a['skill_id'] for a in path.workspace['attempts'] if a['run_id'] == current['run_id'])
        ready = path.ok(path.admin.get(f'/api/v1/skills/{skill_id}/versions/{current["version_id"]}'
                                       '/encounter-trial-readiness', params={'run_id': trial['run_id']}))
        self.assertEqual([r['name_list_gaps'] for r in ready['review_items']], [[gap]])
        path.admin_publish_record_trial()
        too_long = path.member.post('/api/v1/skill-runs', json=dict(skill_id=path.skill_id, skill_version_id=path.version_id,
            runtime_options={'stream': True}, general_input={'encounter': formal, field['key']: 'x' * 5001}))
        self.assertEqual(too_long.status_code, 422, too_long.text[:500])
        self.assertIn('超过 5000 字', too_long.text)
        # The stream entry checks the answer as typed, before stringify and strip.
        for value, words in ((123, '只能填文字'), ('x' * 5000 + '  ', '超过 5000 字')):
            refused = path.member.post('/api/v1/skill-runs', json=dict(skill_id=path.skill_id,
                skill_version_id=path.version_id, runtime_options={'stream': True},
                general_input={'encounter': formal, field['key']: value}))
            self.assertEqual(refused.status_code, 422, refused.text[:500])
            self.assertIn(words, refused.text)
        run = path.formal_run(Responder(budgeted(write)), general_input={'encounter': formal, field['key']: pasted})
        self.assertEqual(run['status'], 'success', run.get('error_text'))
        self.assertEqual(run['run_answers'], [dict(key=field['key'], label=label, value=pasted)])

    def test_name_list_evaluated_by_id_adds_no_review_item(self):
        sample = self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        path.update(run_fields=[dict(label='本月重点药品名单', name_list=True, list_section='诊疗经过')])
        [field] = path.workspace['run_fields']
        path.update(run_values={field['key']: '(集采)合成品种(0.5mg/合成厂家)'})

        def by_id(messages, tools, **kwargs):
            reply = write(messages, tools, **kwargs)
            body = _body(messages) or {}
            if body.get('name_list', {}).get('hits') and reply['content']:
                # The evaluation item opens with its id, as the requirement now asks.
                title, sentence = reply['content'].split('\n', 1)
                reply['content'] = f'{title}\n【L1】合成品种：{sentence}'
            return reply
        trial = path.trial(Responder(budgeted(by_id)))
        self.assertEqual(trial['status'], 'success')
        notes = trial['result_view']['supplementary_notes']
        self.assertIn('已逐项评价 1 项', notes[0])
        self.assertNotIn('需人工核对', '\n'.join(notes))
        self.assertNotIn('name_list_coverage', trial['result_view'])
        self.assertEqual(path.reload()['review_loop']['review_items'], [])

    def test_second_record_handed_in_keeps_its_name_list_gap(self):
        sample, second = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        path.update(run_fields=[dict(label='本月重点药品名单', name_list=True, list_section='诊疗经过')])
        [field] = path.workspace['run_fields']
        path.update(run_values={field['key']: '(集采)合成品种(0.5mg/合成厂家)'})

        def by_id(messages, tools, **kwargs):
            reply = write(messages, tools, **kwargs)
            body = _body(messages) or {}
            if body.get('name_list', {}).get('hits') and reply['content']:
                title, sentence = reply['content'].split('\n', 1)
                reply['content'] = f'{title}\n【L1】合成品种：{sentence}'
            return reply
        first = path.trial(Responder(budgeted(by_id)))
        self.assertEqual(first['status'], 'success')
        self.assertEqual(path.reload()['review_loop']['review_items'], [])
        # The second record hits the list but names no id; the author hands that one in, with no feedback.
        path.update(materials={'primary': path.workspace['materials']['primary'], 'secondary': dict(
            adapter_key=writing.KEY, material_id=second['encounter_id'], material_revision=second['version_id'])})
        current = path.workspace['current']
        other = path.trial(Responder(budgeted(write)), purpose='secondary',
                           base=dict(run_id=current['run_id'], skill_version_id=current['version_id']))
        self.assertEqual((other['status'], other['skill_version_id']), ('success', current['version_id']))
        self.assertIn('未能按编号确认逐项评价，需人工核对：合成品种', '\n'.join(other['result_view']['supplementary_notes']))
        attempt = next(a for a in path.reload()['attempts'] if a['run_id'] == other['run_id'])
        self.assertTrue(attempt['review_eligible'])
        path.update(review_run_id=other['run_id'])
        submitted = path.workspace['review_target']
        self.assertEqual(submitted['run_id'], other['run_id'])
        gap = dict(section_title='诊疗经过', uncovered=['合成品种'], undelivered=[], trial_number=2)
        [item] = submitted['review_items']
        self.assertEqual((item['feedback'], item['review_reasons'], item['name_list_gaps']), ([], ['name_list'], [gap]))
        # The author's list, the administrator's read-back and the publish proof all carry the same gap.
        loop = path.reload()['review_loop']
        self.assertEqual([row['name_list_gaps'] for row in loop['review_items']], [[gap]])
        self.assertNotIn('status', path.workspace['review_target'])
        skill_id = next(a['skill_id'] for a in path.workspace['attempts'] if a['run_id'] == current['run_id'])
        ready = path.ok(path.admin.get(f'/api/v1/skills/{skill_id}/versions/{current["version_id"]}'
                                       '/encounter-trial-readiness', params={'run_id': other['run_id']}))
        self.assertEqual([row['name_list_gaps'] for row in ready['review_items']], [[gap]])
        published = path.admin_publish_record_trial()
        self.assertTrue(published)

    def test_changing_the_questions_needs_a_new_trial_and_keeps_feedback(self):
        sample, second = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, run_fields=QUESTIONS, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        weight = path.workspace['run_fields'][0]['key']
        path.update(run_values={weight: '23'})
        first = path.trial(Responder(budgeted(write)))
        current = path.workspace['current']
        self.assertFalse(path.workspace['run_fields_changed'])

        # New answers on the same record are a new trial of the same version.
        path.update(run_values={weight: '40'})
        writer = RecordingWriter()
        again = path.trial(Responder(budgeted(writer)), purpose='material',
                           base=dict(run_id=current['run_id'], skill_version_id=current['version_id']))
        self.assertEqual(again['skill_version_id'], current['version_id'])
        self.assertEqual(again['run_answers'][0], dict(key=weight, label=WEIGHT, value='40'))
        current = path.workspace['current']
        self.assertEqual(current['run_id'], again['run_id'])

        path.update(run_fields=[*path.workspace['run_fields'], dict(label=ALLERGY, required=False)])
        self.assertTrue(path.workspace['run_fields_changed'])
        self.assertEqual(path.workspace['run_values'], {weight: '40'})
        path.update(materials={'primary': path.workspace['materials']['primary'], 'secondary': dict(
            adapter_key=writing.KEY, material_id=second['encounter_id'], material_revision=second['version_id'])})
        stale = self.start(path, 'material', base=current)
        self.assertEqual(stale.status_code, 409, stale.text[:500])
        self.assertEqual(stale.json()['detail']['code'], 'workspace_run_fields_changed')

        revised = path.trial(Responder(budgeted(write)), purpose='revision',
                             base=dict(run_id=current['run_id'], skill_version_id=current['version_id']))
        self.assertNotEqual(revised['skill_version_id'], current['version_id'])
        # The chosen record is unchanged (only a second one was handed in), so the revision keeps the base record.
        self.assertEqual(self.run_record(revised['run_id']), self.run_record(current['run_id']))
        self.assertEqual([item['label'] for item in revised['run_answers']], [WEIGHT, ANTICOAGULANT, ALLERGY])
        self.assertFalse(path.workspace['run_fields_changed'])
        self.assertEqual(path.workspace['shape']['sections'][0]['title'], SECTIONS[0]['title'])
        self.assertTrue(first['run_id'])
        # An answer that no longer fits an edited question is dropped, not refused.
        edited = [dict(field, yes_no=True) if field['key'] == weight else field for field in path.workspace['run_fields']]
        path.update(run_fields=edited)
        self.assertEqual(path.workspace['run_values'], {})

    def run_record(self, run_id):
        """(encounter_id, version_id) the run was bound to at launch (patient_record_run_context.bind_run)."""
        with self.connection() as conn:
            row = conn.execute('SELECT encounter_id,version_id FROM encounter_run_bindings WHERE run_id=%s',
                               (run_id,)).fetchone()
        return row['encounter_id'], str(row['version_id'])

    def test_record_chosen_on_the_confirm_page_is_the_one_the_revision_runs(self):
        """Confirm page: questions edited, another record chosen, then a revision trial; it reads the new record."""
        sample, second = self.mda_record(), self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, run_fields=QUESTIONS, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        weight = path.workspace['run_fields'][0]['key']
        path.update(run_values={weight: '23'})
        first = path.trial(Responder(budgeted(write)))
        base = path.workspace['current']
        self.assertEqual(self.run_record(first['run_id']), (sample['encounter_id'], str(sample['version_id'])))
        view = path.workspace['views'][base['run_id']]
        mark_id = str(uuid4())
        path.update(feedback_run_id=base['run_id'], marks=[dict(mark_id=mark_id, run_id=base['run_id'],
            unit_id=None, unit_digest=view['result_digest'], text='补上出处')])

        # The page's order: the questions change, the newly chosen record is saved, then the revision starts.
        path.update(run_fields=[*path.workspace['run_fields'], dict(label=ALLERGY, required=False)])
        path.update(materials={'primary': dict(
            adapter_key=writing.KEY, material_id=second['encounter_id'], material_revision=second['version_id'])})
        revised = path.trial(Responder(budgeted(write)), purpose='revision',
                             base=dict(run_id=base['run_id'], skill_version_id=base['version_id']))

        self.assertEqual(self.run_record(revised['run_id']), (second['encounter_id'], str(second['version_id'])))
        self.assertNotEqual(revised['skill_version_id'], base['version_id'])
        self.assertEqual(revised['run_answers'][0], dict(key=weight, label=WEIGHT, value='23'))
        self.assertEqual([item['label'] for item in revised['run_answers']], [WEIGHT, ANTICOAGULANT, ALLERGY])
        workspace = path.workspace
        self.assertEqual(workspace['current']['run_id'], revised['run_id'])
        self.assertEqual(workspace['materials']['primary']['material_id'], second['encounter_id'])
        self.assertEqual([mark['mark_id'] for mark in workspace['feedback'][base['run_id']]['marks']], [mark_id])
        # Two different patients are never compared.
        self.assertIsNone(workspace['comparison'])

    def test_versions_without_questions_keep_their_projection(self):
        sample = self.mda_record()
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.update(shape={'sections': SECTIONS}, materials={'primary': dict(
            adapter_key=writing.KEY, material_id=sample['encounter_id'], material_revision=sample['version_id'])})
        writer = RecordingWriter()
        trial = path.trial(Responder(budgeted(writer)))
        self.assertNotIn('run_answers', trial)
        self.assertTrue(writer.requests)
        self.assertFalse(any('【使用者本次填写】' in request for request in writer.requests))
        self.assertFalse(any(f.get('asked_at_run') for f in self.version_fields(path.workspace['current']['version_id'])))


if __name__ == '__main__':
    unittest.main()
