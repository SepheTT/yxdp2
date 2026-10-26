"""Synthetic generic item safety: role choice and exact reason labels."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import unittest
from app.services.check_items_contract import LABELS, CODES, declaration
from tests.support.retired_check_items_fixture import table_check_declaration
from app.services.evidence_floor_service import qualify_item
from tests.unit import test_table_check_items as fixtures


class ItemGuard(unittest.TestCase):
    def draft(self, code='no_concern', reason=None):
        return dict(object_id='o', check_id='c', conclusion_code=code, conclusion='自定义结论',
                    reason=reason if reason is not None else f'【{LABELS[code]}】核对完成', recommendation='请核对')

    def check(self, strict=False):
        c=dict(check_id='c',label='通用检查',instruction='核对对象')
        if strict: c['no_concern_basis_roles']=['object_original','reference_original']
        return table_check_declaration([c])['checks'][0]

    def test_default_and_strict_declaration(self):
        self.assertEqual(self.check()['no_concern_basis_roles'],['object_original'])
        self.assertEqual(self.check(True)['no_concern_basis_roles'],['object_original','reference_original'])
        for roles in ([],['reference_original'],['object_original','object_original'],['unknown']):
            with self.subTest(roles=roles), self.assertRaises(ValueError):
                table_check_declaration([dict(self.check(), no_concern_basis_roles=roles)])

    def test_strict_missing_reference_downgrades_and_default_passes(self):
        basis=[dict(role='object_original')]
        default,_=qualify_item(self.draft(),self.check(),basis)
        self.assertEqual(default['conclusion_code'],'no_concern')
        strict,_=qualify_item(self.draft(),self.check(True),basis)
        self.assertEqual(strict['conclusion_code'],'manual_required')
        self.assertIn('reference_original_basis_missing',strict['gap_reasons'])
        full,_=qualify_item(self.draft(),self.check(True),basis+[dict(role='reference_original')])
        self.assertEqual(full['conclusion_code'],'no_concern')

    def test_authoring_schema_transports_strict_choice(self):
        from app.schemas.general_authoring import TableChecksOrganizeOutput, ResultContract
        for strict in (False, True):
            roles=self.check(strict)['no_concern_basis_roles']
            c=dict(label='检查',instruction='核对',source_quote='核对')
            if strict: c['no_concern_basis_roles']=roles
            organized=TableChecksOrganizeOutput.model_validate(dict(turn_type='checks',checks=[c])).model_dump()
            self.assertEqual(organized['checks'][0]['no_concern_basis_roles'],roles)
            contract=table_check_declaration([dict(check_id='c',**organized['checks'][0])])
            self.assertEqual(ResultContract.model_validate(contract).model_dump()['checks'], contract['checks'])

    def test_correction_rechecks_evidence_and_does_not_infer_issue(self):
        fixture=fixtures.TableItems();fixture.setUp()
        fixture.append([fixture.row(reason='【问题提示】发现问题')])
        i=fixture.acc.item_rows['one','c0']
        self.assertEqual(i['proposed_conclusion_code'],'no_concern')
        fixed=fixture.row(code='issue', reason='【问题提示】模型重新提交问题', basis=[])
        fixture.append([fixed])
        i=fixture.acc.item_rows['one','c0']
        self.assertEqual(i['conclusion_code'],'manual_required')
        self.assertEqual(i['proposed_conclusion_code'],'issue')
        self.assertIn('reference_original_basis_missing',i['gap_reasons'])
        self.assertNotIn('conclusion_reason_inconsistent',i['gap_reasons'])
        self.assertEqual(i['reason_correction']['previous_submission']['proposed_conclusion_code'],'no_concern')

    def test_record_role_semantics_unchanged(self):
        from tests.unit.test_check_items_contract import version
        c=declaration(version())['checks'][0]
        i,_=qualify_item(self.draft(),c,[dict(role='object_original')])
        self.assertIn('reference_original_basis_missing',i['gap_reasons'])
        for roles in (['object_original'],['object_original','reference_original']):
            v=version();v['output_schema']['result_contract']['checks'][0]['no_concern_basis_roles']=roles
            with self.assertRaises(ValueError): declaration(v)

    def test_exact_labels_and_no_keyword_guessing(self):
        for code in CODES:
            i,_=qualify_item(self.draft(code),self.check(),[dict(role=r) for r in ('object_original','reference_original')])
            self.assertNotIn('conclusion_reason_inconsistent',i['gap_reasons'])
        i,_=qualify_item(self.draft(reason='【未见可疑】正文含不合理、合理等字词'),self.check(),[dict(role='object_original')])
        self.assertEqual(i['conclusion_code'],'no_concern')

    def test_missing_or_mismatched_label_downgrades(self):
        for reason in ('核对完成','【问题提示】发现问题','文字【未见可疑】核对完成','【合理】核对完成',''):
            i,_=qualify_item(self.draft(reason=reason),self.check(),[dict(role='object_original')])
            self.assertEqual(i['conclusion_code'],'manual_required')
            self.assertIn('conclusion_reason_inconsistent',i['gap_reasons'])
            self.assertTrue(any('结论与理由不一致' in r for r in i['review_reasons']))

    def test_one_correction_and_sealed_duplicate_protection(self):
        fixture=fixtures.TableItems();fixture.setUp()
        bad=fixture.row(reason='【问题提示】发现问题')
        receipt=fixture.append([bad])
        self.assertEqual(fixture.acc.item_rows['one','c0']['conclusion_code'],'manual_required')
        self.assertEqual(receipt['correction_rows'][0]['expected_prefix'],'【未见可疑】')
        fixed=fixture.row(reason='【未见可疑】核对完成')
        receipt=fixture.append([fixed])
        self.assertEqual(receipt['correction_rows'],[])
        self.assertEqual(fixture.acc.item_rows['one','c0']['conclusion_code'],'no_concern')
        fixture.append([fixture.row(reason='【未见可疑】再次改变')])
        self.assertIn('result_conflict',fixture.acc.item_rows['one','c0']['gap_reasons'])
        self.assertEqual(len(fixture.acc.item_rows),1)

    def test_failed_second_attempt_stays_manual(self):
        fixture=fixtures.TableItems();fixture.setUp()
        fixture.append([fixture.row(reason='缺标签')])
        receipt=fixture.append([fixture.row(reason='仍缺标签')])
        self.assertEqual(receipt['correction_rows'],[])
        fixture.append([fixture.row(reason='【未见可疑】第三次')])
        self.assertEqual(fixture.acc.item_rows['one','c0']['conclusion_code'],'manual_required')

if __name__ == '__main__': unittest.main()
