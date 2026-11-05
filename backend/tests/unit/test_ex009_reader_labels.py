from tests.support import test_env  # noqa: F401
import unittest
from app.services.result_display import object_label, reader_text
from app.services.batch_export_presentation import state_label


class ReaderLabelTests(unittest.TestCase):
    def test_hash_is_only_a_technical_identity(self):
        self.assertEqual(object_label('a'*64,2),'对象 2')
        self.assertEqual(object_label('处方 003',2),'处方 003')

    def test_fact_markers_and_raw_states_are_not_reader_labels(self):
        self.assertEqual(reader_text('疑似超量（{fact:f1}）'),'疑似超量')
        self.assertEqual(state_label('table'),'表格对象')
        self.assertEqual(state_label('not_required'),'本项不要求')
