"""Rejected batches retain actionable feedback; rule prose never grants evidence."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from app.services.check_items_contract import COLUMNS, bind_table_input, declaration, local_rule_item_prompt, table_host_input
from app.services.skill_rule_basis_service import deliver_rule_windows
from app.services.structured_table_result_service import TableRowAccumulator
from tests.unit import test_table_check_items as fixtures
from tests.unit import test_table_skill_rule_basis as rules


class SubmissionReplayFeedback(unittest.TestCase):
    DOMAINS = ({'药品':'合成药甲','数量':'2'}, {'收费项目':'合成服务甲','数量':'2'}, {'检验项目':'合成检验甲','数量':'2'})

    def table(self, fields, *, rule=None, text=False):
        t=fixtures.TableItems();t.setUp();t.obj.update(row_indices=[2],rows=[dict(row=2,fields=fields)])
        if text:
            t.obj = table_host_input(None, 'run', '；'.join(f'{k}：{v}' for k, v in fields.items()))
        if rule:t.version=rules.version(rule)
        t.acc=TableRowAccumulator(run_id='run',item_contract=declaration(t.version))
        message=bind_table_input(t.acc,t.obj,conn=None,user_id='actor',budget=t.budget,steps=t.steps,
            version_id='sv',revalidate=lambda:t.obj)
        t.registry=t.acc.registry;t.refs=list(t.registry.delivery_windows);t.budget.input_sent([message])
        if rule:
            t.budget.input_sent([deliver_rule_windows(t.acc,t.version)])
        return t

    def test_basis_feedback_follows_sent_shape_and_preserves_verification(self):
        for fields in self.DOMAINS:
            for text in (False, True):
                with self.subTest(fields=fields, text=text):
                    t = self.table(fields, text=text)
                    key = (t.obj['item_key'], 'c0')
                    row = t.row(basis=[dict(cell_ref='c1' if text else 'c99')])
                    row['cells'].pop('object_id')
                    rejected = t.append([row])
                    self.assertEqual(t.acc.item_rows[key]['rejected_citations'][0]['code'], 'invalid_basis_claim')
                    self.assertEqual(t.acc.item_rows[key]['rejected_citations'][0]['claim'], row['basis'][0])
                    bad_rows = t.acc.append(dict(start_row=1, rows='not-json'))
                    fixed = deepcopy(row)
                    fixed['basis'] = [t.claim() if text else dict(cell_ref='c1')]
                    t.append([fixed])
                    self.assertEqual(t.acc.item_rows[key]['conclusion_code'], 'no_concern')
                    wrong_quote = deepcopy(row)
                    wrong_quote['cells']['check_id'] = 'c1'
                    wrong_quote['basis'] = [dict(t.claim(), quote='本次并未交付这段文字')]
                    t.append([wrong_quote])
                    self.assertEqual(t.acc.item_rows[t.obj['item_key'], 'c1']['rejected_citations'][0]['code'],
                                     'quote_not_actually_sent')
                    for feedback in (rejected['correction_rows'], bad_rows['issues']):
                        wire = json.dumps(feedback, ensure_ascii=False)
                        if text:
                            self.assertNotIn('cell_ref', wire)
                            self.assertIn('source_ref', wire)
                            self.assertIn('quote', wire)
                        else:
                            self.assertIn('cell_ref', wire)

    def test_text_rule_basis_example_uses_object_quote(self):
        t = self.table(self.DOMAINS[0], text=True, rule='同类条目不得重复。')
        row = t.row(code='issue')
        row['cells'].pop('object_id')
        receipt = t.append([row])
        fix = next(g['fix'] for g in receipt['correction_rows'][0]['gaps']
                   if g['code'] == 'normative_original_basis_missing')
        self.assertEqual(fix.count('"source_ref"'), 2)
        self.assertEqual(fix.count('"quote"'), 2)
        self.assertNotIn('cell_ref', fix)

    def test_bad_row_replay_repeats_field_issues_and_can_be_corrected(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                t=self.table(fields);bad=t.row();bad['cells']['conclusion_code']='invalid'
                args=dict(start_row=0,columns=COLUMNS,rows=[bad]);original=deepcopy(args)
                first=t.acc.append(args);second=t.acc.append(args)
                self.assertFalse(second.get('already_saved',False))
                self.assertEqual(second['rejected_rows'],first['rejected_rows'])
                self.assertEqual(second['saved_rows'],0)
                self.assertEqual(t.acc.saved_batches,{})
                issues=second['rejected_rows'][0]['issues']
                self.assertTrue(any(i['field']=='rows[0].cells.conclusion_code' for i in issues))
                self.assertIn('这一批上次已被拒绝',second['notice'])
                self.assertIn('不要原样重复',second['notice'])
                self.assertEqual(args,original)
                fixed=deepcopy(args);fixed['rows'][0]['cells']['conclusion_code']='no_concern'
                self.assertEqual(t.acc.append(fixed)['saved_rows'],1)

    def test_invalid_envelope_replay_keeps_issues_and_pending_corrections(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                t=self.table(fields);t.append([t.row(basis=[])])
                args=dict(start_row=1,rows='not-json',columns=COLUMNS)
                first=t.acc.append(args);again=t.acc.append(args)
                self.assertEqual(again['issues'],first['issues'])
                self.assertEqual(again['correction_rows'],first['correction_rows'])
                self.assertTrue(again['correction_rows'])
                self.assertIn('这一批上次已被拒绝',again['notice'])
                self.assertFalse(again.get('already_saved',False))

    def test_valid_batch_replay_remains_already_saved_and_immutable(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                t=self.table(fields);args=dict(start_row=0,columns=COLUMNS,rows=[t.row()])
                self.assertEqual(t.acc.append(args)['saved_rows'],1)
                replay=t.acc.append(args)
                self.assertTrue(replay['already_saved']);self.assertEqual(replay['rejected_rows'],[])
                self.assertNotIn('这一批上次已被拒绝',replay['notice'])
                changed=deepcopy(args);changed['start_row']=1;changed['rows'][0]['cells']['conclusion']='另一结论'
                self.assertTrue(t.acc.append(changed)['rejected_rows'])
                self.assertEqual(t.acc.item_rows['one','c0']['conclusion'],'未发现重复')

    def test_rule_in_reason_prompts_basis_then_requires_verified_rule_quote(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                rule='同类条目不得重复。';t=self.table(fields,rule=rule)
                row=t.row(code='issue');row['cells']['reason']='【问题提示】'+rule+'本对象有重复。'
                t.append([row]);item=t.acc.item_rows['one','c0']
                self.assertEqual(item['conclusion_code'],'manual_required')
                correction=t.acc.item_correction_rows()[0]
                fix=next(g['fix'] for g in correction['gaps'] if g['code']=='normative_original_basis_missing')
                for text in ('rows[].basis','local_rule_originals','source_ref','quote','理由正文','示例'):
                    self.assertIn(text,fix)
                ref=next(r for r,w in t.registry.delivery_windows.items() if w['source'].get('rule_origin')=='skill_check')
                fixed=deepcopy(row);fixed['basis'].append(t.claim(ref))
                t.acc.append(dict(start_row=1,rows=[fixed]))
                self.assertEqual(t.acc.item_rows['one','c0']['conclusion_code'],'issue')
                contract=declaration(t.version)
                prompt=local_rule_item_prompt(contract,contract['checks'])
                self.assertIn('rows[].basis',prompt);self.assertIn('理由正文',prompt)

    def test_field_diagnostics_cover_missing_extra_and_non_string_values(self):
        t=self.table(self.DOMAINS[0]);row=t.row()
        del row['cells']['reason'];row['cells']['extra']='unexpected';row['cells']['conclusion']=123
        result=t.acc.append(dict(start_row=0,rows=[row]))
        fields={i['field'] for i in result['rejected_rows'][0]['issues']}
        self.assertLessEqual({'rows[0].cells.reason','rows[0].cells.extra','rows[0].cells.conclusion'},fields)
        self.assertEqual(len(t.acc.item_rows),0)
