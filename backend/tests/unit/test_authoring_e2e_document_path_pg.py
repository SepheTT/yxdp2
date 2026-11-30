"""Single file: describe -> trial -> hand-off -> publish -> formal run -> result page -> export."""
from tests.support import test_env  # noqa: F401

from io import BytesIO
import json
import unittest

from openpyxl import load_workbook

from app.services import authoring_workspace_document as document
from tests.support.authoring_e2e_path import AuthoringPathPG, Responder, delivered_windows, tool_call

TEXT = '每次给一份说明书。读完整份，整理出适应症、用法用量、禁忌三栏，每格写明出处。'
SUGGESTION = dict(processing='material', name='整理资料三栏', multi_step=False,
    task_intent={'kind': 'writing'}, sections={'purpose': TEXT},
    material_input=dict(source='per_run', granularity='whole', granularity_quote='读完整份'))
SHAPE = dict(kind='row', fields=[dict(key='field_1', label='适应症', type='cited_text'),
                                 dict(key='field_2', label='用法用量', type='cited_text'),
                                 dict(key='field_3', label='禁忌', type='cited_text')])
SOURCE = '【适应症】合成甲症。\n\n【用法用量】一次一份。\n\n【禁忌】合成乙症者禁用。'
SECOND = '【适应症】合成丙症。\n\n【用法用量】一日两份。\n\n【禁忌】合成丁症者禁用。'


def organize(messages, tools, **kwargs):
    """A model that fills the three columns from the windows the host sent, citing each one."""
    windows = delivered_windows(messages)
    if not windows:
        # The correction round re-sends the delivered originals.
        repair = json.loads(messages[-1]['content'].split('\n', 1)[1])
        return tool_call('submit_file_result', repair['submission'])
    cells = {field['key']: window['text'] for field, window in zip(SHAPE['fields'], windows)}
    citations = [dict(source_ref=window['source_ref'], quote=window['text']) for window in windows[:3]]
    return tool_call('submit_file_result', dict(rows=[dict(cells=cells, citations=citations)]))


class DocumentPathPG(AuthoringPathPG, unittest.TestCase):
    def test_member_describes_trials_hands_off_and_runs_a_published_single_file_skill(self):
        extra_quotes = [f'合成出处{i:02d}' for i in range(16)]
        extra = '。'.join([*extra_quotes, extra_quotes[0]])
        trial_file = self.asset('first.txt', (SOURCE + '\n\n' + extra).encode())
        formal_file = self.asset('second.txt', SECOND.encode())
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        self.assertEqual(path.workspace['adapter_key'], document.KEY)
        path.act('confirm_document_input', {'policy': 'per_run'})
        path.update(shape=SHAPE, materials={'primary': dict(adapter_key=document.KEY, material_id=trial_file,
                                                             material_revision='current')})

        def many_citations(messages, tools, **kwargs):
            windows = delivered_windows(messages)
            if not windows:
                return organize(messages, tools, **kwargs)
            payload = json.loads(organize(messages, tools, **kwargs)['tool_calls'][0]['function']['arguments'])
            payload['rows'][0]['citations'].extend(
                dict(source_ref=windows[-1]['source_ref'], quote=quote) for quote in extra_quotes)
            return tool_call('submit_file_result', payload)

        trial_model = Responder(many_citations)
        trial = path.trial(trial_model)
        self.assertEqual(trial['status'], 'success', trial.get('error_text'))
        # The trial says how far it got, in reader words, and what it cost.
        self.assertEqual(trial['result_completion']['state'], 'complete')
        self.assertTrue(trial['result_completion']['label'].startswith('已完成'))
        self.assertTrue(trial['model_usage']['tokens'] > 0)
        rows = trial['result_view']['table_rows']
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['values'], {'field_1': '【适应症】合成甲症。', 'field_2': '【用法用量】一次一份。',
                                             'field_3': '【禁忌】合成乙症者禁用。'})
        self.assertEqual(len(rows[0]['sources']), 19)
        self.assertEqual(len(trial_model.calls), 1)
        self.assertIn('所引原句在原文多处出现', rows[0]['citation_notes'][0])
        self.assertIn('所引原句在原文多处出现', trial['output'])
        self.assertNotIn('schema_version', trial['output'])
        self.assert_reader_clean(trial, where='trial preview')

        path.hand_to_admin(trial)
        path.admin_publish()

        run = path.formal_run(Responder(organize), input_files=[formal_file],
                              general_input={document.SLOT: formal_file})
        self.assertEqual(run['status'], 'success', run.get('error_text'))
        # Header and result area tell the same story.
        self.assertEqual(run['result_status_facts']['state'], 'complete')
        self.assertEqual(run['result_completion']['state'], 'complete')
        self.assertEqual(run['result_view']['table_rows'][0]['values']['field_2'], '【用法用量】一日两份。')
        # The sealed report is never reader text, and the run page shows its usage.
        self.assertEqual(run['analysis_result']['output'].splitlines()[1], '用法用量：【用法用量】一日两份。')
        self.assertTrue(run['model_usage']['tokens'] > 0)
        self.assert_reader_clean(run, where='formal run detail')

        exported = path.member.get('/api/v1/skill-runs/export', params={'skill_id': path.skill_id})
        self.assertEqual(exported.status_code, 200, exported.text[:500])
        book = load_workbook(BytesIO(exported.content), read_only=True)
        self.addCleanup(book.close)
        self.assertTrue(any('【用法用量】一日两份。' in str(cell) for line in book.active.values for cell in line))

    def test_member_hands_off_a_row_with_two_verified_fields_and_one_manual_field(self):
        trial_file = self.asset('partial.txt', SOURCE.encode())
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.act('confirm_document_input', {'policy': 'per_run'})
        path.update(shape=SHAPE, materials={'primary': dict(adapter_key=document.KEY, material_id=trial_file,
                                                             material_revision='current')})

        corrected_row = None

        def reply(messages, tools, **kwargs):
            nonlocal corrected_row
            windows = delivered_windows(messages)
            if not windows:
                return tool_call('submit_file_result', dict(rows=[corrected_row]))
            row = json.loads(organize(messages, tools, **kwargs)['tool_calls'][0]['function']['arguments'])['rows'][0]
            row['cells']['field_3'] = '合成待核'
            row['citations'][2].update(quote='合成待核', start=0, end=1)
            row['citations'].append(dict(source_ref=windows[-1]['source_ref'], quote='不对应任何栏的错误引文'))
            corrected_row = {**row, 'citations': [citation.copy() for citation in row['citations']]}
            row['citations'][1].update(start=0, end=1)
            return tool_call('submit_file_result', dict(rows='[' + json.dumps(row, ensure_ascii=False)
                                                         + ', "replaces": null}]'))

        trial = path.trial(Responder(reply))
        self.assertEqual(trial['result_completion']['label'], '已完成，需人工 1 项')
        row, = trial['result_view']['table_rows']
        self.assertEqual(row['values'], {'field_1': '【适应症】合成甲症。', 'field_2': '【用法用量】一次一份。'})
        self.assertIn('禁忌：（此处待人工核对）', trial['output'])
        self.assertNotIn('合成待核', trial['output'])
        path.hand_to_admin(trial)
        path.admin_publish()

    def test_formal_run_whose_row_is_rejected_says_unfinished_in_header_and_records_why(self):
        """A rejected only row: header and result area agree, and the saved receipt names the cause."""
        trial_file = self.asset('first.txt', SOURCE.encode())
        formal_file = self.asset('second.txt', SECOND.encode())
        path = self.path(TEXT, suggestion=SUGGESTION)
        path.identify()
        path.act('confirm_document_input', {'policy': 'per_run'})
        path.update(shape=SHAPE, materials={'primary': dict(adapter_key=document.KEY, material_id=trial_file,
                                                             material_revision='current')})
        path.hand_to_admin(path.trial(Responder(organize)))
        path.admin_publish()

        def uncited(messages, tools, **kwargs):
            windows = delivered_windows(messages) or [dict(text='无出处')] * 3
            cells = {field['key']: window['text'] for field, window in zip(SHAPE['fields'], windows)}
            return tool_call('submit_file_result', dict(rows=[dict(cells=cells, citations=[])]))

        run = path.formal_run(Responder(uncited), input_files=[formal_file],
                              general_input={document.SLOT: formal_file})
        self.assertEqual(run['result_completion']['state'], 'incomplete')
        self.assertEqual(run['result_status_facts']['state'], 'incomplete')
        # Nothing unverified reaches reader text; each rejected row is marked in place.
        self.assertIn('（此处待人工核对）', run['analysis_result']['output'])
        self.assertNotIn('无出处', run['analysis_result']['output'])
        self.assertNotIn('合成丙症', run['analysis_result']['output'])
        self.assert_reader_clean(run, where='rejected formal run detail')
        with self.connection() as conn:
            trace = json.loads(conn.execute('SELECT trace_json FROM general_runs WHERE run_id=%s',
                                            (run['run_id'],)).fetchone()['trace_json'])
        receipts = [step['receipt'] for step in trace['agent_trace']['steps'] if step.get('tool') == 'submit_file_result']
        self.assertEqual(receipts[-1]['rejected'][0]['details'][0]['code'], 'citations_missing')

        for per_cell, change, reason in (
                (True, dict(quote='这句不在原文中'), '所引原句未在本次读到的原文中逐字找到'),
                (False, dict(quote='这句不在原文中'), '所引原句未在本次读到的原文中逐字找到'),
                (True, dict(source_ref='src999-missing'), '引用编号不存在或未在本次试跑读到')):
            with self.subTest(change=change, per_cell=per_cell):
                def one_invalid_source(messages, tools, **kwargs):
                    submission = json.loads(organize(messages, tools, **kwargs)['tool_calls'][0]['function']['arguments'])
                    row = submission['rows'][0]
                    citations = row['citations']
                    if isinstance(citations, list):
                        citations[1].update(change)
                        if per_cell:
                            row['citations'] = {field['key']: [cite] for field, cite in zip(SHAPE['fields'], citations)}
                    row['cells']['field_2'] = '出处核对失败的内容' + change.get('quote', '')
                    return tool_call('submit_file_result', submission)

                partial = path.formal_run(Responder(one_invalid_source), input_files=[formal_file],
                                          general_input={document.SLOT: formal_file})
                self.assertEqual(partial['result_completion']['label'], '已完成，需人工 1 项')
                self.assertEqual(partial['result_status_facts']['state'], 'complete')
                output = partial['analysis_result']['output']
                self.assertIn('适应症：【适应症】合成丙症。', output)
                self.assertIn('禁忌：【禁忌】合成丁症者禁用。', output)
                self.assertIn('用法用量：（此处待人工核对）', output)
                self.assertNotIn('出处核对失败的内容', output)
                row = partial['result_view']['table_rows'][0]
                self.assertEqual(row['values'], {'field_1': '【适应症】合成丙症。', 'field_3': '【禁忌】合成丁症者禁用。'})
                self.assertEqual(len(row['sources']), 2)
                self.assertIn(reason, row['citation_notes'][0])


if __name__ == '__main__':
    unittest.main()
