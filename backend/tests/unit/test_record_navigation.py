"""Source-aware record navigation; synthetic metadata, never patient evidence."""
from tests.support import test_env  # noqa: F401
import unittest
from unittest.mock import patch

from app.services import patient_record_slim_tools as slim
from app.services.material_blocks.assembly import DeliverySet, Preparation
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.record_index import catalogue
from app.services.material_blocks.run_budget import BudgetExceeded, RunBudget
from app.services.patient_record_output_budget import paginate, size
from app.services.patient_record_qa_contract import ToolInput
from app.services.tool_runtime.patient_record_tool_catalog import CatalogInput


class PreparedNavigationTests(unittest.TestCase):
    def preparation(self, documents=(), *, tools=None, metadata=None, page_size=2, limits=None):
        calls = []
        counts = {}
        for doc in documents:
            counts[doc.get('type')] = counts.get(doc.get('type'), 0) + 1
        meta = dict(total=len(documents), document_type_counts=counts)
        meta.update(metadata or {})
        def dispatch(name, args):
            calls.append((name, dict(args)))
            self.assertEqual(name, 'patient_record_overview', 'navigation must never read originals')
            return paginate(name, documents, meta, args.get('cursor', 0), page_size)
        delivery = DeliverySet({})
        delivery.skill_defined_scope = delivery.facts_first = True
        prep = Preparation(dispatch, RunBudget(limits), delivery,
            available_tools={'patient_record_overview', 'patient_record_read_original'} if tools is None else tools)
        return prep, calls

    def assemble(self, prep, params):
        block = BLOCKS['record.original_pages']
        return block.executor(prep, block, params, block.max_chars)

    def test_whole_overview_counts_survive_two_preselected_pages_and_are_cached(self):
        docs = [dict(document_id=f'doc-{i}', type=f'类型{i % 3}', start_page=i+1, end_page=i+1)
                for i in range(10)]
        prep, calls = self.preparation(docs)
        material = self.assemble(prep, dict(pages=[2, 8]))
        overview = prep.record_overview()
        self.assertEqual(overview['total'], 10)
        self.assertEqual(overview['document_type_counts'], {'类型0': 4, '类型1': 3, '类型2': 3})
        self.assertEqual(len(overview['items']), 10)
        self.assertEqual(len(calls), 5)
        self.assertEqual(prep.record_overview(), overview)
        self.assertEqual(len(calls), 5)
        self.assertTrue(all(set(args) == {'cursor'} for _, args in calls))
        names = [obj['name'] for obj in prep.navigation_pages.values()]
        self.assertEqual(names, ['类型1 · 第2页', '类型1 · 第8页'])
        self.assertFalse(material['items'])
        self.assertFalse(material['originals'])
        self.assertFalse(prep.delivery.ranges)
        self.assertFalse(prep.enumerated_objects)
        self.assertTrue(all(not obj.get('required_delivery') for obj in prep.navigation_pages.values()))

    def test_empty_overview_keeps_actual_zero_metadata(self):
        prep, calls = self.preparation()
        self.assertEqual(prep.record_overview(), dict(items=[], total=0, document_type_counts={}))
        self.assertEqual(len(calls), 1)

    def test_missing_overview_metadata_does_not_invent_total_or_counts(self):
        prep, _ = self.preparation()
        prep.dispatch = lambda name, args: dict(items=[], has_more=False)
        self.assertEqual(prep.record_overview(), dict(items=[]))

    def test_overview_metadata_and_item_fragments_reassemble_losslessly(self):
        counts = {f'类型{i}': i for i in range(500)}
        doc = dict(document_id='doc', type='类型甲', title='合成标题' * 3000)
        prep, calls = self.preparation([doc], metadata=dict(total=1, document_type_counts=counts))
        overview = prep.record_overview()
        self.assertEqual(overview['items'], [doc])
        self.assertEqual(overview['document_type_counts'], counts)
        self.assertGreater(len(calls), 1)

    def test_unauthorized_overview_is_not_called_or_guessed(self):
        prep, calls = self.preparation(tools={'patient_record_read_original'})
        self.assemble(prep, dict(pages=[3]))
        self.assertIsNone(prep.record_overview())
        self.assertFalse(calls)
        self.assertEqual(next(iter(prep.navigation_pages.values()))['name'], '第3页')

    def test_overview_reuses_existing_prefetch_budget_and_authoritative_failure(self):
        prep, _ = self.preparation([dict(document_id=str(i)) for i in range(3)],
                                   page_size=1, limits=dict(max_prefetch_responses=1))
        with self.assertRaisesRegex(BudgetExceeded, 'prefetch_response_cap'):
            prep.record_overview()
        self.assertIsNone(prep.overview_cache)
        prep, _ = self.preparation()
        prep.dispatch = lambda name, args: dict(ok=False, error_code='scope_invalid')
        with self.assertRaisesRegex(ValueError, 'MATERIAL_DISPATCH_REJECTED'):
            prep.record_overview()

    def test_names_use_only_available_type_page_and_date(self):
        docs = [dict(document_id='pdf', type='类型甲', start_page=4, end_page=4, date_raw='2026-01-02'),
                dict(document_id='missing', start_page=5, end_page=5),
                dict(document_id='snapshot', type='类型乙', source_kind='mda_medcase', date_raw='2026-01-03')]
        prep, _ = self.preparation(docs)
        self.assemble(prep, dict(pages=[4, 5], locations=[dict(record_document_id='snapshot')]))
        by_location = {str(obj['locations'][0]): obj for obj in prep.navigation_pages.values()}
        self.assertEqual(by_location[str(dict(page_no=4))]['name'], '类型甲 · 第4页 · 2026-01-02')
        self.assertEqual(by_location[str(dict(page_no=5))]['name'], '第5页')
        snap = by_location[str(dict(record_document_id='snapshot'))]
        self.assertEqual(snap['name'], '类型乙 · 2026-01-03')
        self.assertEqual(snap['date'], '2026-01-03')
        self.assertEqual(snap['source_kind'], 'mda_medcase')

    def test_document_type_selection_reads_all_overview_pages_without_original_reads(self):
        docs = [dict(document_id=f'doc-{i}', type='类型甲' if i % 2 else '类型乙',
                     start_page=i+1, end_page=i+2) for i in range(8)]
        prep, calls = self.preparation(docs)
        self.assemble(prep, dict(document_types=['类型甲']))
        pages = {obj['locations'][0]['page_no'] for obj in prep.navigation_pages.values()}
        self.assertEqual(pages, set(range(2, 10)))
        self.assertEqual(len(calls), 4)
        self.assertFalse(prep.delivery.ranges)

    def test_three_object_categories_share_the_same_navigation_rules(self):
        for kind in ('用药', '医保收费', '检查检验'):
            with self.subTest(kind=kind):
                prep, _ = self.preparation([dict(document_id='doc', type=kind, start_page=2, end_page=2)])
                self.assemble(prep, dict(pages=[2]))
                row = catalogue(list(prep.navigation_pages.values()))['items'][0]
                self.assertEqual(row['name'], kind + ' · 第2页')
                self.assertEqual(row['read_args'], dict(read_ref=row['read_ref']))
                self.assertFalse(row.get('citation_eligible', False))


class CatalogueNavigationTests(unittest.TestCase):
    def test_read_args_and_source_kinds_follow_real_locators(self):
        objects = [dict(block_id='record.original_pages', object_id='pdf', name='类型甲',
                       locations=[dict(page_no=3, locator=dict(kind='pdf_unit'))]),
                   dict(block_id='record.original_pages', object_id='snapshot', name='类型乙',
                       locations=[dict(unit_id='u', locator=dict(kind='snapshot_detail', record_document_id='doc-s'))]),
                   dict(block_id='record.original_pages', object_id='pdf-doc', name='类型丙',
                       source_kind='pdf', locations=[dict(record_document_id='doc-p')])]
        result = catalogue(objects)
        pdf, snapshot, pdf_doc = result['items']
        self.assertEqual([pdf['source_kind'], snapshot['source_kind'], pdf_doc['source_kind']],
                         ['pdf', 'mda_medcase', 'pdf'])
        self.assertEqual(snapshot['record_document_id'], 'doc-s')
        self.assertEqual(pdf['pages'], [3])
        self.assertEqual([row['read_args'] for row in result['items']],
                         [dict(read_ref=obj['object_id']) for obj in objects])
        self.assertIn('record_document_id', result['instruction'])
        self.assertIn('page_no', result['instruction'])
        self.assertIs(result['citation_eligible'], False)
        self.assertTrue(all('source_ref' not in row for row in result['items']))

    def test_large_catalogue_keeps_every_bounded_page_and_its_read_args(self):
        objects = [dict(block_id='record.original_pages', object_id=f'page-{i}',
                        name='类型甲' * 20, locations=[dict(page_no=i+1)]) for i in range(300)]
        cursor, rows, pages = 0, [], []
        while True:
            page = catalogue(objects, cursor=cursor, page_size=37)
            rows.extend(page['items']); pages.append(page)
            self.assertLessEqual(size(page), 24000)
            self.assertIs(page['citation_eligible'], False)
            if not page['has_more']:
                break
            cursor = page['next_cursor']
        self.assertGreater(len(pages), 1)
        self.assertEqual([row['read_ref'] for row in rows], [obj['object_id'] for obj in objects])
        self.assertTrue(all(row['read_args'] == dict(read_ref=row['read_ref']) for row in rows))


class SourceNavigationNoticeTests(unittest.TestCase):
    def overview(self, source_kind, documents):
        ctx = dict(version_id='v', parse_run_id='p', source_kind=source_kind,
                   directory=dict(items=documents))
        args = CatalogInput(tool='patient_record_overview', binding_revision=1)
        with patch.object(slim.old, 'metadata', return_value={}):
            return slim.overview(None, ctx, {}, {}, args, 'call')

    def test_snapshot_overview_uses_record_document_id_and_existing_date(self):
        result = self.overview('mda_medcase', [dict(document_id='snapshot-doc', document_type='类型甲',
            date_raw='2026-01-02', unit_ids=['a', 'b'])])
        row = result['items'][0]
        self.assertEqual(row['document_id'], 'snapshot-doc')
        self.assertEqual(row['record_document_id'], 'snapshot-doc')
        self.assertEqual(row['date_raw'], '2026-01-02')
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['document_type_counts'], {'类型甲': 1})
        self.assertIn('record_document_id', result['notice'])
        self.assertNotIn('按页读', result['notice'])
        self.assertNotIn('page_no', result['notice'])

    def test_pdf_overview_keeps_page_reading_without_inventing_date_or_type(self):
        result = self.overview('pdf', [dict(document_id='pdf-doc', start_page=4, end_page=5, unit_ids=['a'])])
        row = result['items'][0]
        self.assertEqual(row['record_document_id'], 'pdf-doc')
        self.assertEqual((row['start_page'], row['end_page']), (4, 5))
        self.assertIsNone(row['type'])
        self.assertNotIn('date_raw', row)
        self.assertIn('page_no', result['notice'])
        self.assertIn('不能引用', result['notice'])

    def test_snapshot_search_notice_and_records_notice_use_same_source_branch(self):
        ctx = dict(version_id='v', parse_run_id='p', source_kind='mda_medcase', generation_id=None,
                   directory=dict(items=[]))
        args = ToolInput(tool='patient_record_list_records', binding_revision=1, category='diagnosis')
        result = slim.records(None, ctx, {}, {}, args, 'call')
        self.assertIn('record_document_id', result['notice'])
        args = CatalogInput(tool='patient_record_search', binding_revision=1, keywords=['合成'])
        with patch.object(slim, 'snapshot_search', return_value=dict(items=[], match_count=0, unsearched_pages=[])):
            result = slim.search_records(None, ctx, {}, {}, args, 'call')
        self.assertIn('record_document_id', result['notice'])
        self.assertNotIn('按页读', result['notice'])
