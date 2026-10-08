"""One correction per generic item, with real sent windows and mock closing."""
from tests.support import test_env  # noqa: F401
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from app.services.check_items_contract import COLUMNS, validate_saved
from app.services.tool_runtime.table_rows_tool import builder
from tests.unit import test_table_check_items as table_fixture
from tests.unit import test_check_items_contract as record_fixture


class BasisCorrection(unittest.TestCase):
    def fixture(self, domain):
        f = table_fixture.TableItems() if domain == 'table' else record_fixture.CheckItemsTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        if domain == 'table':
            f.object_ref = f.refs[0]
            f.guide_ref = 'guide'
            text = '合成规范原文'
            f.registry.prepare_window(f.guide_ref, start=0, end=len(text), text=text,
                source=dict(source_ref=f.guide_ref, source_kind='reference', source_role='reference',
                    origin_run_id='run', runtime_owner='tool_runtime', document_id='doc', page_no=1))
            f.registry.return_window(f.guide_ref)
            f.registry.send_window(f.guide_ref, 0, text)
            from app.services.check_items_contract import authorize_source
            self.enterContext(patch('app.services.check_items_contract.authorize_source',
                side_effect=lambda source, *a, **kw: None if source['source_role'] == 'reference'
                            else authorize_source(source, *a, **kw)))
        f.acc.bind_budget(f.budget, [])
        return f

    def row(self, f, **kw):
        return f.row(code='issue', **kw)

    def full(self, f):
        return [f.claim(f.object_ref), f.claim(f.guide_ref)]

    def test_missing_roles_and_rejected_quote_correct_once_in_both_domains(self):
        for domain in ('table', 'record'):
            for gap in ('reference_original_basis_missing', 'object_original_basis_missing', 'citation_rejected'):
                with self.subTest(domain=domain, gap=gap):
                    f = self.fixture(domain)
                    basis = self.full(f)
                    if gap == 'reference_original_basis_missing': basis = basis[:1]
                    elif gap == 'object_original_basis_missing': basis = basis[1:]
                    else: basis.append(dict(source_ref=f.object_ref, quote='拼接的非连续原文'))
                    first = self.row(f, basis=basis)
                    receipt = f.append([first])
                    key = next(iter(f.acc.item_rows))
                    self.assertEqual(f.acc.item_rows[key]['conclusion_code'], 'manual_required')
                    correction = receipt['correction_rows'][0]
                    self.assertIn(gap, correction['gap_codes'])
                    self.assertIn('需人工', correction['fix'])
                    if gap == 'citation_rejected':
                        self.assertIn('连续片段', correction['gaps'][-1]['rejected_citations'][0]['reason'])
                    receipt = f.append([self.row(f, basis=self.full(f))])
                    item = f.acc.item_rows[key]
                    self.assertEqual(item['conclusion_code'], 'issue')
                    self.assertEqual(receipt['correction_rows'], [])
                    self.assertIn(gap, item['submission_correction']['previous_submission']['gap_reasons'])
                    self.assertEqual(receipt['correction_counts'][gap], dict(offered=1, attempts=1, successes=1))
                    events = [s for s in f.acc.steps if s['tool'] == 'check_item_correction' and s['gap_code'] == gap]
                    self.assertEqual([s['event'] for s in events], ['offered', 'attempted'])
                    self.assertTrue(events[-1]['success'])
                    report = f.finish()['output_object']
                    validate_saved(report)
                    self.assertEqual(report['completion']['correction_counts'], receipt['correction_counts'])

    def test_failed_retry_and_unattempted_stay_manual_no_second_chance(self):
        for domain in ('table', 'record'):
            with self.subTest(domain=domain):
                f = self.fixture(domain)
                first = self.row(f, basis=[])
                f.append([first])
                key = next(iter(f.acc.item_rows))
                f.append([first])  # idempotent replay is not an attempt
                self.assertEqual(f.finish('max_steps')['output_object']['items'][0]['conclusion_code'], 'manual_required')
                failed = self.row(f, basis=[], reason='【问题提示】仍缺依据')
                receipt = f.append([failed])
                self.assertEqual(receipt['correction_rows'], [])
                self.assertEqual(receipt['correction_counts']['reference_original_basis_missing'], dict(offered=1, attempts=1, successes=0))
                saved = deepcopy(f.acc.item_rows[key])
                third = f.append([self.row(f, basis=self.full(f))])
                self.assertEqual(third['rejected_rows'][0]['code'], 'duplicate_pair')
                self.assertEqual(f.acc.item_rows[key]['reason'], saved['reason'])
                self.assertEqual(f.acc.item_rows[key]['conclusion_code'], 'manual_required')

    def test_other_saved_item_cannot_be_rewritten_and_all_checks_rerun(self):
        for domain in ('table', 'record'):
            with self.subTest(domain=domain):
                f = self.fixture(domain)
                good = self.row(f, basis=self.full(f))
                other = deepcopy(good); other['cells']['check_id'] = 'c1'
                other['basis'] = []
                f.append([good, other])
                rewrite = deepcopy(good); rewrite['cells']['conclusion'] = '改写'
                correction = deepcopy(other); correction['basis'] = self.full(f)
                correction['cells']['reason'] = '标签仍失败'
                receipt = f.append([rewrite, correction])
                self.assertEqual(receipt['rejected_rows'][0]['code'], 'duplicate_pair')
                item = f.acc.item_rows[good['cells']['object_id'], 'c0']
                self.assertEqual(item['proposed_conclusion'], good['cells']['conclusion'])
                item = f.acc.item_rows[good['cells']['object_id'], 'c1']
                self.assertIn('conclusion_reason_inconsistent', item['gap_reasons'])
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(receipt['correction_rows'], [])

    def test_manual_alternative_and_shared_label_basis_allowance(self):
        for domain in ('table', 'record'):
            with self.subTest(domain=domain):
                f = self.fixture(domain)
                first = self.row(f, basis=[]); first['cells']['reason'] = '标签也失败'
                receipt = f.append([first])
                self.assertIn('conclusion_reason_inconsistent', receipt['correction_rows'][0]['gap_codes'])
                manual = deepcopy(first)
                manual['cells'].update(conclusion_code='manual_required', reason='【需人工】无法取得原文', conclusion='待人工核查')
                receipt = f.append([manual])
                self.assertEqual(receipt['correction_rows'], [])
                item = next(iter(f.acc.item_rows.values()))
                self.assertEqual(item['conclusion_code'], 'manual_required')
                self.assertEqual(item['reason_correction']['attempts'], 1)

    def test_budget_closing_has_only_submit_two_rounds_in_both_domains(self):
        for domain in ('table', 'record'):
            with self.subTest(domain=domain):
                f = self.fixture(domain)
                calls = []
                limits = (f.budget.max_input, f.budget.max_seconds, f.budget.max_attempts, f.budget.max_total_input)
                def model(messages, tools, **kw):
                    calls.append(deepcopy(messages))
                    self.assertEqual([t['function']['name'] for t in tools], ['append_table_rows'])
                    row = self.row(f, basis=[] if len(calls) == 1 else self.full(f))
                    return dict(tool_calls=[dict(id=str(len(calls)), type='function', function=dict(
                        name='append_table_rows', arguments=json.dumps(dict(start_row=len(f.acc.item_rows), columns=COLUMNS, rows=[row]))))])
                closed = f.budget.finalize([], call_model=model, kwargs={}, reason='max_steps',
                    submission_tools=[builder(f.acc.item_contract).schema], submit_tool=f.acc.append)
                self.assertEqual(closed['audit']['rounds'], 2)
                self.assertEqual(len(calls), 2)
                receipt = next(json.loads(m['content']) for m in calls[1] if m['role'] == 'tool')
                self.assertIn('reference_original_basis_missing', receipt['correction_rows'][0]['gap_codes'])
                self.assertEqual(next(iter(f.acc.item_rows.values()))['conclusion_code'], 'issue')
                self.assertEqual(limits, (f.budget.max_input, f.budget.max_seconds, f.budget.max_attempts, f.budget.max_total_input))

    def test_object_scope_and_literal_gaps_use_the_same_one_chance(self):
        f = self.fixture('table')
        ref = f.registry.delivery_windows[f.object_ref]
        text = '对象外的上下文原文'
        # Delivered at the same locator, outside the frozen object's exact spans.
        f.registry.prepare_window('context', start=500, end=500+len(text), text=text, source=deepcopy(ref['source']))
        f.registry.return_window('context'); f.registry.send_window('context', 500, text)
        receipt = f.append([self.row(f, basis=[dict(source_ref='context', quote=text), f.claim(f.guide_ref)])])
        self.assertIn('object_original_not_for_object', receipt['correction_rows'][0]['gap_codes'])
        receipt = f.append([self.row(f, basis=self.full(f))])
        self.assertEqual(receipt['correction_counts']['object_original_not_for_object'], dict(offered=1, attempts=1, successes=1))
        f = self.fixture('record')
        receipt = f.append([self.row(f, basis=self.full(f), reason='合成对象剂量15g')])
        self.assertIn('literal_claim_unverified', receipt['correction_rows'][0]['gap_codes'])
        gap = next(g for g in receipt['correction_rows'][0]['gaps'] if g['code'] == 'literal_claim_unverified')
        self.assertTrue(gap['unverified_mentions'])
        receipt = f.append([self.row(f, basis=self.full(f))])
        self.assertEqual(receipt['correction_counts']['literal_claim_unverified'], dict(offered=1, attempts=1, successes=1))

    def test_non_basis_gaps_do_not_offer_and_fatal_identity_is_not_retryable(self):
        from app.services.check_items_contract import ItemIdentityError
        for domain in ('table', 'record'):
            with self.subTest(domain=domain):
                f = self.fixture(domain)
                row = self.row(f, basis=self.full(f)); row['cells']['recommendation'] = ''
                receipt = f.append([row])
                self.assertEqual(receipt['correction_rows'], [])
                self.assertEqual(receipt['correction_counts'], {})
                with patch('app.services.check_items_contract.authorize_source', side_effect=ItemIdentityError('revoked')):
                    with self.assertRaises(ItemIdentityError):
                        row = self.row(f, basis=self.full(f)); row['cells']['check_id'] = 'c1'
                        f.append([row])

    def test_rejected_page_ref_and_format_reasons_are_specific(self):
        for domain in ('table', 'record'):
            for kind in ('source_page_mismatch', 'source_ref_unknown', 'invalid_basis_claim'):
                with self.subTest(domain=domain, kind=kind):
                    f = self.fixture(domain)
                    bad = f.claim(f.object_ref)
                    if kind == 'source_page_mismatch': bad['page_no'] = 99
                    elif kind == 'source_ref_unknown': bad['source_ref'] = 'fake'
                    else: bad['role'] = 'reference_original'
                    receipt = f.append([self.row(f, basis=[*self.full(f), bad])])
                    gap = next(g for g in receipt['correction_rows'][0]['gaps'] if g['code'] == 'citation_rejected')
                    rejected = gap['rejected_citations'][0]
                    self.assertEqual(rejected['code'], kind)
                    self.assertTrue(rejected['reason'])
                    self.assertEqual(rejected['claim'], bad)
                    receipt = f.append([self.row(f, basis=self.full(f))])
                    self.assertEqual(receipt['correction_counts']['citation_rejected'], dict(offered=1, attempts=1, successes=1))
