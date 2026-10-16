"""PR2 synthetic headers, three real owner contracts, and exact-match matrix."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from openpyxl import Workbook
from pydantic import ValidationError
from app.schemas.authoring_annotations import RequiredInformation, RuleCheck, Location
from app.schemas.authoring_dependencies import (
    InputContractFact, ColumnRequirement, SampleSelection, SampleStructure,
    ConfirmedMapping, ColumnBinding,
)
from app.services.authoring_dependency_service import read_sample_structure, compare_dependencies
from app.services import table_review_entry_service as owner

FIXTURES = json.loads((Path(__file__).parents[1] / 'fixtures/authoring_dependencies/contracts.json').read_text())


def contract(kind='table', **overrides):
    data = dict(FIXTURES[kind], **overrides)
    return InputContractFact.model_validate_json(json.dumps(data, ensure_ascii=False))


def info(label='年龄', **kw):
    return RequiredInformation(section='checks', field_key='checks', quote='核对年龄', label=label, **kw)


class HeaderTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'table.csv'
        self.path.write_text('订单,年龄\n秘密患者,\n', encoding='utf-8')

    def read(self, *, rows=(1,), sheet=None, role='input_sample'):
        selection = SampleSelection(file_id='synthetic', role=role,
            sheet=sheet or ('样例' if self.path.suffix == '.xlsx' else None), header_rows=rows)
        with patch.object(owner, 'file_path', return_value=self.path):
            return read_sample_structure(None, selection, user_id='owner')

    def result(self, label='年龄', **kwargs):
        return compare_dependencies(contract(), self.read(), required_information=(info(label),), **kwargs)

    def xlsx(self, rows, merges=(), sheet='样例'):
        self.path = Path(self.tmp.name) / 'table.xlsx'
        wb = Workbook(); ws = wb.active; ws.title = sheet
        for row in rows: ws.append(row)
        for area in merges: ws.merge_cells(area)
        wb.save(self.path); wb.close()

    def test_existing_age_present_even_with_empty_values(self):
        result = self.result()
        self.assertEqual([r.status for r in result.comparisons], ['present', 'present'])
        self.assertEqual(result.values_status, 'not_checked')
        self.assertNotIn('秘密患者', result.model_dump_json())

    def test_patient_rows_never_accessed(self):
        self.xlsx([['订单', '年龄'], ['秘密患者', '=1+1']])
        from openpyxl.worksheet.worksheet import Worksheet
        original = Worksheet.cell
        def only_headers(ws, row, column, value=None):
            if row > 1: raise AssertionError('patient row accessed')
            return original(ws, row, column, value)
        with patch.object(Worksheet, 'cell', only_headers):
            self.assertEqual(self.read().status, 'confirmed')

    def test_csv_reader_stops_at_confirmed_header(self):
        import csv
        original = csv.reader
        def only_headers(*args, **kw):
            reader = original(*args, **kw)
            yield next(reader)
            raise AssertionError('patient row requested')
        with patch.object(owner.csv, 'reader', only_headers):
            self.assertEqual(self.read().status, 'confirmed')

    def test_tsv_bom_delimiter_and_coordinates(self):
        self.path = self.path.with_suffix('.tsv')
        self.path.write_text('\ufeff订单\t年龄\n秘密\t1', encoding='utf-8')
        s = self.read(sheet='TSV')
        self.assertEqual((s.sheet, s.columns[1].levels[0].coordinate, s.columns[1].levels[0].text), ('TSV', 'B1', '年龄'))

    def test_long_original_names_not_truncated_or_sanitized(self):
        label = ' 字段😀/' + '长' * 300 + ' '
        self.path.write_text('订单,' + label + '\n', encoding='utf-8')
        s = self.read()
        self.assertEqual(s.columns[1].levels[0].text, label)
        r = compare_dependencies(contract(required_columns=[{'key': 'long', 'label': label}]), s)
        self.assertEqual(r.comparisons[0].status, 'present')
        r = compare_dependencies(contract(required_columns=[{'key': 'long', 'label': label.strip()}]), s)
        self.assertEqual(r.comparisons[0].status, 'missing')

    def test_two_levels_preserve_parent_and_duplicate_leaf_ambiguity(self):
        self.xlsx([['门诊', None, '住院', None], ['订单', '年龄', '订单', '年龄']], ('A1:B1', 'C1:D1'))
        s = self.read(rows=(1, 2))
        r = compare_dependencies(contract(), s, required_information=(info('年龄'), info('住院 / 年龄')))
        self.assertEqual([i.status for i in r.comparisons], ['ambiguous', 'ambiguous', 'present'])
        self.assertEqual(s.columns[1].levels[0].anchor, 'A1')

    def test_vertical_merge_resolves_anchor(self):
        self.xlsx([['订单', '患者'], [None, '年龄']], ('A1:A2',))
        s = self.read(rows=(1, 2))
        self.assertEqual(s.columns[0].levels[1].anchor, 'A1')
        self.assertEqual(compare_dependencies(contract(), s).comparisons[0].status, 'present')

    def test_same_name_columns_need_coordinate(self):
        self.path.write_text('订单,年龄,年龄\n', encoding='utf-8')
        self.assertEqual(self.result().comparisons[-1].status, 'ambiguous')
        s = self.read(); m = self.mapping(s, '年龄', 'C')
        r = compare_dependencies(contract(), s, mapping=m, required_information=(info(),))
        self.assertEqual((r.comparisons[-1].status, r.comparisons[-1].columns, r.comparisons[-1].source), ('present', ('C',), 'confirmed_mapping'))

    def mapping(self, s, key='订单', column='A', **kw):
        return ConfirmedMapping(**dict(file_id='synthetic', file_hash=s.file_hash, sheet=s.sheet,
            header_rows=s.header_rows, owner_ref='fixture.confirmed_mapping',
            bindings=(ColumnBinding(key=key, column=column),), **kw))

    def test_mapping_precedes_exact_name(self):
        s = self.read(); m = self.mapping(s, '年龄', 'A')
        r = compare_dependencies(contract(), s, mapping=m, required_information=(info(),))
        self.assertEqual(r.comparisons[-1].columns, ('A',))

    def test_confirmed_field_label_can_differ_from_mapping_key(self):
        self.path.write_text('订单,岁数\n'); s = self.read()
        m = self.mapping(s).model_copy(update={'bindings': (
            ColumnBinding(key='age', label='年龄', column='B'),)})
        result = compare_dependencies(contract(), s, mapping=m, required_information=(info(),))
        self.assertEqual((result.comparisons[-1].status, result.comparisons[-1].source),
                         ('present', 'confirmed_mapping'))

    def test_blank_column_unknown_not_missing(self):
        self.path.write_text('订单,\n', encoding='utf-8')
        self.assertEqual(self.result().comparisons[-1].status, 'unknown')

    def test_confirmed_mapping_can_identify_blank_header(self):
        self.path.write_text('订单,\n', encoding='utf-8'); s = self.read()
        r = compare_dependencies(contract(), s, mapping=self.mapping(s, '年龄', 'B'), required_information=(info(),))
        self.assertEqual(r.comparisons[-1].status, 'present')

    def test_formula_xlsx_is_unknown_and_not_leaked(self):
        self.xlsx([['订单', '=秘密公式()']]); s = self.read()
        self.assertTrue(s.columns[1].levels[0].formula)
        self.assertNotIn('秘密公式', s.model_dump_json())
        r = compare_dependencies(contract(), s, mapping=self.mapping(s, '年龄', 'B'), required_information=(info(),))
        self.assertEqual(r.comparisons[-1].status, 'unknown')

    def test_formula_csv_is_unknown(self):
        self.path.write_text('订单,=1+1\n', encoding='utf-8')
        self.assertEqual(self.result().comparisons[-1].status, 'unknown')
        self.assertNotIn('=1+1', self.read().model_dump_json())

    def test_other_sheet_age_does_not_count(self):
        self.xlsx([['订单', '姓名']]); from openpyxl import load_workbook
        wb = load_workbook(self.path); wb.create_sheet('别页').append(['订单', '年龄']); wb.save(self.path); wb.close()
        s = self.read(sheet='样例')
        r = compare_dependencies(contract(), s, required_information=(info(),))
        self.assertEqual(r.comparisons[-1].status, 'missing')
        self.assertEqual(self.read(sheet='不存在').status, 'invalid_selection')

    def test_csv_and_tsv_wrong_sheet_not_rewritten(self):
        self.assertEqual(self.read(sheet='elsewhere').status, 'invalid_selection')
        self.path = self.path.with_suffix('.tsv'); self.path.write_text('订单\t年龄')
        self.assertEqual(self.read(sheet='CSV').status, 'invalid_selection')

    def test_no_sample_unknown(self):
        s = read_sample_structure(None, None, user_id='owner')
        self.assertEqual(compare_dependencies(contract(), s, required_information=(info(),)).comparisons[-1].status, 'unknown')

    def test_unconfirmed_headers_are_not_recommendations(self):
        with patch.object(owner, 'inspect_table', side_effect=AssertionError('must not infer')):
            s = self.read(rows=())
        self.assertEqual((s.status, s.columns), ('unconfirmed', ()))
        self.assertEqual(compare_dependencies(contract(), s).comparisons[0].status, 'unknown')

    def test_reference_role_not_read(self):
        with patch.object(owner, 'file_path', side_effect=AssertionError('reference must not read')):
            self.assertEqual(self.read(role='reference').status, 'not_input_sample')

    def test_pdf_and_word_do_not_start_parser(self):
        for suffix in ('.pdf', '.docx'):
            self.path = self.path.with_suffix(suffix)
            with patch('app.services.file_preview_service.read_file_structure', side_effect=AssertionError('no parsing')):
                self.assertEqual(self.read().status, 'unsupported')

    def test_acl_denied_has_no_file_details(self):
        selection = SampleSelection(file_id='secret', role='input_sample', sheet='秘密sheet', header_rows=(1,))
        with patch.object(owner, 'file_path', side_effect=ValueError('秘密路径')), patch.object(owner, 'inspect_table') as inspect:
            s = read_sample_structure(None, selection, user_id='other')
        self.assertEqual(s.status, 'denied'); self.assertNotIn('秘密', s.model_dump_json()); inspect.assert_not_called()

    def test_empty_and_unreadable_are_unknown(self):
        for content in ('', ',\n', ' \t, \n'):
            self.path.write_text(content)
            s = self.read(); self.assertIn(s.status, ('empty', 'invalid_selection'))
            self.assertEqual(compare_dependencies(contract(), s).comparisons[0].status, 'unknown')
        self.path.unlink(); self.assertEqual(self.read().status, 'read_failed')

    def test_corrupt_workbook_does_not_become_empty_columns(self):
        self.path = self.path.with_suffix('.xlsx'); self.path.write_bytes(b'corrupt')
        self.assertEqual(self.read().status, 'read_failed')

    def test_invalid_header_rows(self):
        for rows in ((0,), (1, 3), (2, 1), (1, 1), (1, 2, 3), (10,)):
            self.assertEqual(self.read(rows=rows).status, 'invalid_selection')

    def test_xlsx_sheet_must_be_explicitly_selected(self):
        self.xlsx([['订单', '年龄']])
        with patch.object(owner, 'file_path', return_value=self.path), patch.object(owner, 'inspect_table') as inspect:
            s = read_sample_structure(None, SampleSelection(file_id='synthetic', role='input_sample', header_rows=(1,)), user_id='owner')
        self.assertEqual(s.status, 'unconfirmed'); inspect.assert_not_called()

    def test_blank_leaf_under_parent_stays_unknown(self):
        self.xlsx([['订单', '患者', None], ['订单', '姓名', None]], ('B1:C1',))
        s = self.read(rows=(1, 2))
        self.assertEqual(compare_dependencies(contract(), s, required_information=(info(),)).comparisons[-1].status, 'unknown')

    def test_mapping_drift_unknown_and_hash_stale(self):
        s = self.read(); m = self.mapping(s); baseline = compare_dependencies(contract(), s, mapping=m)
        for change in ({'sheet': 'other'}, {'header_rows': (2,)}, {'file_hash': 'changed'}, {'file_id': 'other'}, {'bindings': ()}):
            new = m.model_copy(update=change)
            result = compare_dependencies(contract(), s, mapping=new)
            self.assertNotEqual(result.dependency_hash, baseline.dependency_hash)
            if 'bindings' not in change: self.assertEqual(result.comparisons[0].status, 'unknown')
        for change in ({'sheet': 'other'}, {'header_rows': (2,)}, {'file_hash': 'changed'}):
            changed = compare_dependencies(contract(), s.model_copy(update=change), mapping=m)
            self.assertNotEqual(changed.dependency_hash, baseline.dependency_hash)
            self.assertEqual(changed.comparisons[0].status, 'unknown')
        changed = compare_dependencies(contract(required_columns=[]), s, mapping=m)
        self.assertNotEqual(changed.dependency_hash, baseline.dependency_hash)

    def test_mapping_outside_observed_columns_unknown(self):
        s = self.read(); r = compare_dependencies(contract(), s, mapping=self.mapping(s, column='Z'))
        self.assertEqual(r.comparisons[0].status, 'unknown')

    def test_unknown_contract_prevents_missing(self):
        r = compare_dependencies(contract(status='unknown'), self.read(), required_information=(info('肝肾功能'),))
        self.assertTrue(all(i.status == 'unknown' for i in r.comparisons))

    def test_contract_required_vs_business_possible_no_hard_gate(self):
        self.path.write_text('姓名,年龄\n'); r = self.result('肝肾功能')
        self.assertEqual([(i.layer, i.status, i.kind) for i in r.comparisons],
            [('contract_required', 'missing', 'suggestion'), ('model_information', 'missing', 'suggestion')])
        self.assertIn('可能需要肝肾功能', r.comparisons[-1].message)
        self.assertEqual(r.validator_checks, ())
        self.assertEqual(r.comparisons[-1].model_information, info('肝肾功能'))

    def test_business_aliases_do_not_supply_platform_candidates(self):
        self.path.write_text('订单,处方编号\n')
        r = compare_dependencies(contract(required_columns=[{'key': 'prescription_id', 'label': '处方号'}]), self.read())
        self.assertEqual((r.comparisons[0].status, r.comparisons[0].alias_candidates), ('missing', ()))

    def test_dependency_hash_is_host_facts_not_model_suggestions(self):
        self.assertEqual(self.result('年龄').dependency_hash, self.result('肝肾功能').dependency_hash)

    def test_owner_validator_checks_remain_separate(self):
        check = RuleCheck(code='AR_INPUT_CONTRACT', owner_ref='fixture.validator',
            location=Location(section='input', field_key='input'), triggered=True)
        c = contract().model_copy(update={'validator_checks': (check,)})
        self.assertEqual(compare_dependencies(c, self.read()).validator_checks, (check,))
        self.assertEqual(compare_dependencies(c.model_copy(update={'status': 'unknown'}), self.read()).validator_checks, ())

    def test_workflow_card_own_source_unknown(self):
        first = self.result()
        other = compare_dependencies(contract(), SampleStructure(status='not_selected'), required_information=(info(),))
        self.assertEqual(first.comparisons[-1].status, 'present')
        self.assertEqual(other.comparisons[-1].status, 'unknown')


class ContractFixtureTests(TestCase):
    def test_three_choices_never_invent_medical_columns(self):
        for kind in ('material', 'table', 'encounter'):
            c = contract(kind)
            self.assertNotIn('年龄', [r.label for r in c.required_columns])
            r = compare_dependencies(c, SampleStructure(status='not_selected'), required_information=(info(),))
            self.assertEqual(r.comparisons[-1].status, 'unknown')
        self.assertEqual([r.key for r in contract().required_columns], ['订单'])

    def test_table_fixture_matches_actual_start_owner(self):
        from app.services.user_table_review import definition
        fields = definition('用户原文')['nodes'][0]['config']['fields']
        self.assertEqual([(f.key, f.type, f.required) for f in contract().fields],
                         [(f['key'], f['type'], f['required']) for f in fields])

    def test_material_fixture_matches_actual_question_owner(self):
        from app.services.skill_brief import build_question_candidate
        with patch('app.services.skill_brief.assert_confirmed'), patch('app.services.skill_brief.retained_block', return_value='用户原文'):
            candidate = build_question_candidate({'operation': 'create', 'object_type': 'skill',
                'brief': {'choices': {'object': 'question', 'source': 'runtime', 'result': 'text', 'multiple_steps': False}}})
        self.assertEqual([f.model_dump() for f in contract('material').fields], candidate['skill_spec']['input_schema']['fields'])

    def test_encounter_fixture_matches_actual_owner(self):
        from app.services.skill_brief import OBJECTS
        from app.services.patient_record_publish_service import has_encounter_input
        self.assertEqual(contract('encounter').fields[0].type, next(o[3] for o in OBJECTS if o[0] == 'single'))
        self.assertTrue(has_encounter_input({'input_schema_json': json.dumps({'fields': [f.model_dump() for f in contract('encounter').fields]})}))

    def test_no_table_defaults_for_material_or_encounter(self):
        for kind in ('material', 'encounter'):
            r = compare_dependencies(contract(kind), SampleStructure(status='not_selected'))
            self.assertEqual(r.comparisons, ())

    def test_immutable_schema_forbids_model_authority_and_duplicate_keys(self):
        with self.assertRaises(ValidationError): InputContractFact.model_validate_json(json.dumps(dict(FIXTURES['table'], must_fix=True)))
        with self.assertRaises(ValidationError): contract().status = 'unknown'
        with self.assertRaises(ValidationError): contract(required_columns=[{'key': 'x', 'label': 'a'}, {'key': 'x', 'label': 'b'}])
