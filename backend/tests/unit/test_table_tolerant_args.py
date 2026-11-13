"""Unambiguous transport shapes retain the same object and evidence checks."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from app.services.check_items_contract import COLUMNS, declaration, bind_table_input
from app.services.structured_table_result_service import TableRowAccumulator
from app.services.table_submission_codec import source_refs
from tests.unit import test_table_check_items as fixtures
from tests.unit.test_table_check_items import version, obj


class TolerantTableArgs(unittest.TestCase):
    DOMAINS = ({'药品': '合成药甲', '剂量': '10mg'},
               {'收费项目': '合成服务甲', '数量': '1'},
               {'检验项目': '合成检验甲', '标本': '合成样本'})

    def fixture(self, fields, *, ambiguous=False):
        fx = fixtures.TableItems(); fx.setUp()
        fx.obj = obj(); fx.obj.update(row_indices=[2],rows=[dict(row=2,fields=fields)])
        if ambiguous: fx.obj['rows'].append(dict(row=2, fields=fields))
        fx.acc = TableRowAccumulator(run_id='run',item_contract=declaration(version()))
        message = bind_table_input(fx.acc,fx.obj,conn=None,user_id='actor',budget=fx.budget,
            steps=fx.steps,version_id='sv',revalidate=lambda:fx.obj)
        fx.registry=fx.acc.registry;fx.refs=list(fx.registry.delivery_windows)
        fx.budget.input_sent([message])
        return fx

    def test_stringified_rows_and_columns_expand_aliases_and_keep_original_input(self):
        for fields in self.DOMAINS:
            with self.subTest(fields=fields):
                fx=self.fixture(fields)
                alias=source_refs(dict(source_ref=fx.refs[0]),fx.registry,compact=True)['source_ref']
                row=fx.row(basis=[dict(source_ref=alias,quote=next(iter(fields.values())))])
                args=dict(start_row=0,columns=json.dumps(COLUMNS),rows=json.dumps([row],ensure_ascii=False));original=deepcopy(args)
                receipt=fx.acc.append(args)
                self.assertTrue(receipt['ok'],receipt)
                self.assertEqual(fx.acc.item_rows['one','c0']['conclusion_code'],'no_concern')
                self.assertEqual(args,original)

    def test_unique_coordinate_aliases_use_only_current_frozen_cell(self):
        for fields in self.DOMAINS:
            for locator in ({'column':next(iter(fields)),'row':2},{'列':next(iter(fields)),'行':2},
                            {'column':next(iter(fields)),'行':2},{'列':next(iter(fields)),'row':2}):
                with self.subTest(fields=fields,locator=locator):
                    fx=self.fixture(fields);fx.append([fx.row(basis=[dict(cell_ref=locator)])])
                    item=fx.acc.item_rows['one','c0']
                    self.assertEqual(item['conclusion_code'],'no_concern',item)
                    self.assertEqual(item['basis'][0]['quote'],next(iter(fields.values())))

    def test_ambiguous_foreign_or_malformed_coordinates_stay_rejected(self):
        for fields in self.DOMAINS:
            column=next(iter(fields))
            for locator,ambiguous in [({'列':column,'行':2},True),({'column':column,'row':2},True),
                    ({'列':column,'行':999},False),({'列':'未知列','行':2},False),
                    ({'列':column},False),({'列':column,'行':2,'row':3},False),
                    ({'列':column,'行':2,'extra':'x'},False)]:
                with self.subTest(fields=fields,locator=locator,ambiguous=ambiguous):
                    fx=self.fixture(fields,ambiguous=ambiguous)
                    fx.append([fx.row(basis=[dict(cell_ref=locator)])])
                    item=fx.acc.item_rows['one','c0']
                    self.assertEqual(item['conclusion_code'],'manual_required')
                    self.assertEqual(item['basis'],[])
                    self.assertEqual(item['rejected_citations'][0]['code'],'invalid_basis_claim')
                    feedback=fx.acc.item_correction_rows()[0]['gaps']
                    hint=next(g['rejected_citations'][0]['reason'] for g in feedback if g['code']=='citation_rejected')
                    self.assertIn('"cell_ref":"c4"',hint)

    def test_bad_envelopes_are_not_coerced_and_feedback_shows_native_arrays(self):
        for fields in self.DOMAINS:
            for field,bad in [('rows','not-json'),('rows','{}'),('rows','"[]"'),('rows',{}),
                              ('columns','{}'),('columns','["wrong"]')]:
                with self.subTest(fields=fields,field=field,bad=bad):
                    fx=self.fixture(fields)
                    args=dict(start_row=0,columns=COLUMNS,rows=[fx.row()]);args[field]=bad
                    receipt=fx.acc.append(args)
                    self.assertFalse(receipt['ok'])
                    self.assertEqual(receipt['error'],'check_items_envelope_invalid')
                    hint=next(i['fix'] for i in receipt['issues'] if i['field']==field)
                    self.assertIn('不是字符串',hint);self.assertIn('示例',hint)
                    self.assertEqual(len(fx.acc.item_rows),0)

    def test_conversion_cannot_grant_undelivered_conflicting_or_foreign_basis(self):
        for fields in self.DOMAINS:
            for mode in ('unsent','conflict','foreign'):
                with self.subTest(fields=fields,mode=mode):
                    fx=self.fixture(fields)
                    claim=dict(cell_ref={'列':next(iter(fields)),'行':2})
                    if mode=='unsent':
                        for w in fx.registry.delivery_windows.values():w.update(actually_sent=False,sent_ranges=[])
                    elif mode=='conflict':claim['quote']='伪造内容'
                    else:claim['source_ref']='foreign'
                    receipt=fx.acc.append(dict(start_row=0,columns=json.dumps(COLUMNS),rows=json.dumps([fx.row(basis=[claim])],ensure_ascii=False)))
                    self.assertTrue(receipt['ok'])
                    item=fx.acc.item_rows['one','c0']
                    self.assertEqual(item['conclusion_code'],'manual_required')
                    self.assertEqual(item['basis'],[])

    def test_non_object_basis_claim_keeps_existing_rejection_feedback(self):
        fx=self.fixture(self.DOMAINS[0])
        fx.append([fx.row(basis=[123])])
        self.assertEqual(fx.acc.item_rows['one','c0']['conclusion_code'],'manual_required')
        self.assertTrue(fx.acc.item_correction_rows())
