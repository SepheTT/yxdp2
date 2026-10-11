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
