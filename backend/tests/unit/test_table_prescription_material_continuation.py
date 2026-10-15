"""Synthetic table grouping and module-input mapping contracts."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from openpyxl import Workbook
from app.services.table_prescription_material import prepare_table_prescriptions, TableMaterialError
from app.services.table_review_service import digest
from app.services.user_table_review import read_material


class TableContinuationTests(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'table.csv'
        self.path.write_text('分组,名称\n组1,条目1\n,条目2\n,条目3\n组2,条目4\n,条目5\n', encoding='utf-8')
        self.mapping = dict(sheet='CSV', header_rows=[1], data_start_row=2,
                            column_mapping={'分组': 'A', '名称': 'B'},
                            mapping_version='user-table-coordinates/v1', group_key_field='分组')
        self.definitions = [dict(tool='lookup', label='查找', inputs=[
            dict(key='name', label='名称', required=True),
            dict(key='detail', label='补充', required=False)])]

    def parse(self, **options):
        return prepare_table_prescriptions(self.path, file_id='file', generic=True,
                                           **{**self.mapping, **options})

    def test_continuation_groups_three_and_two_rows(self):
        material = self.parse(group_continuation='previous')
        self.assertEqual([o['row_indices'] for o in material['objects']], [[2, 3, 4], [5, 6]])
        self.assertEqual(material['structure_preview'], dict(objects=2, rows=5, missing_group_keys=0))
        self.assertTrue(all(not o['gaps'] for o in material['objects']))
        self.assertEqual(material['group_continuation'], 'previous')
        ref = next(r for r in material['objects'][0]['cell_refs'].values() if r['coordinate'] == 'A3')
        self.assertEqual(ref['value'], '')
        self.assertEqual(ref['anchor'], 'A3')
        self.assertEqual(material['objects'][0]['rows'][1]['fields']['分组'], '')

    def test_default_keeps_blank_rows_independent(self):
        material = self.parse()
        self.assertEqual([o['row_indices'] for o in material['objects']], [[2], [3], [4], [5], [6]])
        self.assertEqual(material['structure_preview']['missing_group_keys'], 3)
        self.assertNotIn('group_continuation', material)
        self.assertNotIn('tool_inputs', material)

    def test_first_blank_is_independent_with_gap(self):
        self.path.write_text('分组,名称\n,条目1\n,条目2\n组1,条目3\n,条目4\n', encoding='utf-8')
        material = self.parse(group_continuation='previous')
        self.assertEqual([o['row_indices'] for o in material['objects']], [[2, 3], [4, 5]])
        self.assertEqual(material['objects'][0]['gaps'], [dict(reason='group_key_missing', row=2)])

    def test_no_group_key_remains_per_row(self):
        material = self.parse(group_key_field=None, group_continuation='previous')
        self.assertEqual(len(material['objects']), 5)
        self.assertTrue(all(not o['gaps'] for o in material['objects']))

    def test_continuation_follows_previous_group_when_key_repeats(self):
        self.path.write_text('分组,名称\n组1,条目1\n组2,条目2\n组1,条目3\n,条目4\n', encoding='utf-8')
        self.assertEqual([o['row_indices'] for o in self.parse(group_continuation='previous')['objects']],
                         [[2, 4, 5], [3]])

    def test_xlsx_continuation_preserves_coordinates(self):
        self.path = Path(self.tmp.name) / 'table.xlsx'
        book = Workbook(); sheet = book.active; sheet.title = 'CSV'
        for row in [('分组', '名称'), ('组1', '条目1'), (None, '条目2')]:
            sheet.append(row)
        book.save(self.path); book.close()
        obj = self.parse(group_continuation='previous')['objects'][0]
        self.assertEqual(obj['row_indices'], [2, 3])
        self.assertEqual({r['coordinate'] for r in obj['cell_refs'].values()}, {'A2', 'B2', 'A3', 'B3'})

    def test_file_hash_unchanged_mapping_and_material_hash_change(self):
        before = self.parse()
        mapping = {**self.mapping, 'group_continuation': 'previous'}
        after = self.parse(group_continuation='previous')
        self.assertEqual(before['file_hash'], after['file_hash'])
        self.assertEqual(before['file_hash'], hashlib.sha256(self.path.read_bytes()).hexdigest())
        self.assertNotEqual(digest(self.mapping), digest(mapping))
        self.assertNotEqual(digest(before), digest(after))

    def test_old_frozen_mapping_replays_unchanged(self):
        frozen_mapping = json.dumps(self.mapping)
        frozen = deepcopy(self.parse())
        self.assertEqual(digest(frozen), '2d6cef7f79a0a3a9ab096be7f6e8c1d8ea5e0318c707704abe8aef9c3f720800')
        self.parse(group_continuation='previous')
        actor = SimpleNamespace(role='member')
        with patch('app.services.table_review_entry_service.file_path', return_value=self.path), \
                patch('app.services.patient_record_run_context.load_user', return_value=actor):
            replay = read_material(None, dict(file='file', mapping=frozen_mapping), 'user')
        self.assertEqual(replay, frozen)
        self.assertEqual(digest(replay), digest(frozen))

    def test_read_material_forwards_options_and_definitions(self):
        mapping = {**self.mapping, 'group_continuation': 'previous', 'tool_inputs': {'lookup': {'name': '名称'}}}
        with patch('app.services.table_review_entry_service.file_path', return_value=self.path), \
                patch('app.services.patient_record_run_context.load_user', return_value=SimpleNamespace(role='member')):
            material = read_material(None, dict(file='file', mapping=json.dumps(mapping)), 'user',
                                     tool_definitions=self.definitions)
        self.assertEqual(len(material['objects']), 2)
        self.assertEqual(material['tool_inputs'], mapping['tool_inputs'])

    def test_tool_inputs_are_preserved_and_change_material_hash(self):
        first = self.parse(tool_definitions=self.definitions, tool_inputs={'lookup': {'name': '名称'}})
        second = self.parse(tool_definitions=self.definitions, tool_inputs={'lookup': {'name': '分组'}})
        self.assertEqual(first['tool_inputs'], {'lookup': {'name': '名称'}})
        self.assertNotEqual(digest(first), digest(second))
        self.assertEqual(first['file_hash'], second['file_hash'])

    def test_unknown_tool_is_rejected_without_registry_entry(self):
        for definitions in (None, self.definitions):
            with self.subTest(definitions=definitions), self.assertRaisesRegex(TableMaterialError, 'tool_inputs_invalid'):
                self.parse(tool_definitions=definitions, tool_inputs={'unknown': {'name': '名称'}})

    def test_unknown_column_or_input_is_rejected(self):
        for inputs in ({'lookup': {'name': '不存在'}}, {'lookup': {'name': '名称', 'unknown': '名称'}},
                       {'lookup': {'name': 'B'}}):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(TableMaterialError, 'tool_inputs_invalid'):
                self.parse(tool_definitions=self.definitions, tool_inputs=inputs)

    def test_required_input_must_be_selected(self):
        for inputs in (None, {}, {'lookup': {}}, {'lookup': {'name': ''}}):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(TableMaterialError, 'tool_inputs_required'):
                self.parse(tool_definitions=self.definitions, tool_inputs=inputs)

    def test_malformed_input_mapping_is_rejected(self):
        for inputs in ([], 'lookup', {'lookup': []}, {'lookup': {'name': 1}}):
            with self.subTest(inputs=inputs), self.assertRaisesRegex(TableMaterialError, 'tool_inputs_invalid'):
                self.parse(tool_definitions=self.definitions, tool_inputs=inputs)

    def test_invalid_continuation_is_rejected(self):
        with self.assertRaisesRegex(TableMaterialError, 'group_continuation_invalid'):
            self.parse(group_continuation='next')
