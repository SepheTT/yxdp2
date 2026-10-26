"""Quoted names select identities without guessing a version from a substring."""
import unittest

from app.services.agent_composable_delivery_service import freeze_delivery_requirement


def doc(identity, title):
    return {'source_document_id': identity, 'document_title': title}


class TitleSelectionBoundaryTests(unittest.TestCase):
    def resolve(self, name, documents, selection=None):
        return freeze_delivery_requirement(
            '依据《' + name + '》回答', documents, selected_document_ids=selection)

    def test_exact_full_name_precedes_containing_update_and_category_title(self):
        documents = [doc('old', '制度.pdf'), doc('new', '制度2012更新版.pdf'),
                     doc('category', '部门-制度.pdf')]
        for selection in [None, ['old', 'new', 'category']]:
            with self.subTest(selection=selection):
                result = self.resolve('制度', documents, selection)
                self.assertEqual(['old'], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])
                self.assertNotIn('title_candidates', result)

    def test_selected_upload_copy_competes_with_exact_full_name(self):
        # A re-uploaded copy may differ from the original; never pick one silently.
        result = self.resolve('制度', [doc('original', '制度.pdf'), doc('copy', '制度(1).pdf')],
                              ['original', 'copy'])
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])

    def test_alias_requires_selected_document(self):
        documents = [doc('copy', '制度(1).pdf')]
        for selection in [None, [], ['other']]:
            with self.subTest(selection=selection):
                result = self.resolve('制度', documents, selection)
                self.assertEqual([], result['target_document_ids'])
                self.assertTrue(result['needs_clarification'])
        self.assertEqual(['copy'], self.resolve('制度', documents, ['copy'])['target_document_ids'])

    def test_category_normalization_is_symmetric(self):
        for name, title in [('处方管理办法', '部门规章-处方管理办法.pdf'),
                            ('部门规章-处方管理办法', '处方管理办法.pdf'),
                            ('类别-处方管理办法', '部门规章-处方管理办法.pdf')]:
            with self.subTest(name=name, title=title):
                result = self.resolve(name, [doc('policy', title)])
                self.assertEqual(['policy'], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])

    def test_category_subjects_offer_full_candidates_without_guessing(self):
        documents = [doc('a', '部门-制度.pdf'), doc('b', '科室-制度.docx')]
        result = self.resolve('制度', documents)
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])
        self.assertEqual([{'document_id': 'a', 'document_title': '部门-制度.pdf'},
                          {'document_id': 'b', 'document_title': '科室-制度.docx'}],
                         result['title_candidates'])

    def test_category_does_not_erase_version_population_or_volume(self):
        for suffix in ['(2020)', '(儿童)', '(第二版)', '卷', 'vol', '2012更新版']:
            with self.subTest(suffix=suffix):
                result = self.resolve('制度', [doc('d', '部门-制度' + suffix + '.pdf')])
                self.assertEqual([], result['target_document_ids'])
                self.assertTrue(result['needs_clarification'])

    def test_explicit_version_matches_subject_and_unavailable_version_stays_missing(self):
        documents = [doc('old', '部门-制度(2012版).pdf'), doc('new', '部门-制度(2019版).pdf')]
        self.assertEqual(['old'], self.resolve('制度(2012版)', documents)['target_document_ids'])
        result = self.resolve('制度(2020版)', documents)
        self.assertEqual([], result['target_document_ids'])
        self.assertTrue(result['needs_clarification'])

    def test_duplicate_rows_for_same_identity_are_not_ambiguous(self):
        result = self.resolve('制度', [doc('d', '部门-制度.pdf'), doc('d', '部门-制度.pdf')])
        self.assertEqual(['d'], result['target_document_ids'])
        self.assertFalse(result['needs_clarification'])


class SameContentCopyTests(unittest.TestCase):
    """10-22 middle machine: a personal and a system-KB copy of one PDF made
    "依据《抗菌药物临床应用指导原则（2015年版）》" always ask which one."""

    def docs(self, *items):
        return [{'source_document_id': i, 'document_title': t, 'source_file_sha256': h} for i, t, h in items]

    def test_byte_identical_copies_resolve_quoted_and_unquoted_names(self):
        title = '指导原则-抗菌药物临床应用指导原则（2015年版）.pdf'
        documents = self.docs(('a', title, 'same'), ('b', title, 'same'))
        for question in ['依据《抗菌药物临床应用指导原则（2015年版）》回答',
                         '依据指导原则-抗菌药物临床应用指导原则（2015年版）回答']:
            with self.subTest(question=question):
                result = freeze_delivery_requirement(question, documents)
                self.assertEqual(['a'], result['target_document_ids'])
                self.assertFalse(result['needs_clarification'])
                self.assertNotIn('title_candidates', result)

    def test_different_or_unknown_content_still_asks(self):
        title = '指南.pdf'
        for hashes in [('x', 'y'), ('x', ''), ('', '')]:
            with self.subTest(hashes=hashes):
                result = freeze_delivery_requirement(
                    '依据《指南》回答', self.docs(('a', title, hashes[0]), ('b', title, hashes[1])))
                self.assertTrue(result['needs_clarification'])
                self.assertEqual({'a', 'b'}, {c['document_id'] for c in result['title_candidates']})

    def test_clarification_lists_candidates_and_the_existing_way_to_choose(self):
        from app.services.agent_composable_delivery_service import clarification_text
        self.assertEqual('请选择。', clarification_text('请选择。', {'needs_clarification': True}))
        text = clarification_text('请选择。', {'title_candidates': [
            {'document_id': 'a', 'document_title': '指南.pdf'}, {'document_id': 'b', 'document_title': '指南.pdf'}]})
        self.assertIn('- 指南.pdf（文档 ID：a）', text)
        self.assertIn('- 指南.pdf（文档 ID：b）', text)
        self.assertIn('引用资料库文件', text)
