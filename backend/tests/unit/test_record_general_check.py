"""Record checks without a medication ledger: skill rules are citable standards."""
from tests.support import test_env  # noqa: F401
import json
from types import SimpleNamespace
import unittest

from app.services import patient_record_result_contract as gate
from app.services.knowledge_source_projection_service import HostReceiptRegistry, SCOPE_SKILL_KB
from app.services.tool_runtime import skill_rules_tool
from tests.unit import test_patient_record_result_contract as record_fixture

RULES = ('# 住院病历质控\n\n## 检查项和判断规则\n入院记录须在入院后24小时内完成。\n首次病程记录须在入院后8小时内完成。\n\n'
         '## 注意事项和举例\n24小时内出院的患者不查入院记录时限。\n')


def dispatch(text=RULES, windowed=True):
    registry = HostReceiptRegistry(request_id='run', run_id='run', scope=SCOPE_SKILL_KB)
    registry.windowed_delivery = windowed
    return SimpleNamespace(knowledge_receipt_registry=registry,
                           version_meta=dict(skill_version_id='sv', logic_notes=text))


class SkillRulesToolTests(unittest.TestCase):
    def run_tool(self, args, ctx):
        return skill_rules_tool.build_skill_rules_tool().build_executor(None, ctx)(args).payload

    def test_sections_are_served_with_receipts_on_their_own_channel(self):
        ctx = dispatch()
        out = self.run_tool({}, ctx)
        self.assertEqual([r['title'] for r in out['results']], ['住院病历质控', '检查项和判断规则', '注意事项和举例'])
        rule = out['results'][1]
        self.assertIn('24小时内完成', rule['content'])
        window = ctx.knowledge_receipt_registry.delivery_windows[rule['source_ref']]
        self.assertEqual((window['text'], window['source']['channel'], window['source']['source_role']),
                         (rule['content'], 'read_skill_rules', 'reference'))

    def test_long_rules_return_a_catalogue_then_selected_sections(self):
        long_text = ''.join(f'## 规则{i}\n' + '规则正文。' * 600 + '\n' for i in range(6))
        ctx = dispatch(long_text)
        catalogue = self.run_tool({}, ctx)
        self.assertEqual(catalogue['results'], [])
        self.assertEqual(len(catalogue['catalogue']), 6)
        picked = self.run_tool({'sections': [2]}, ctx)
        self.assertEqual([r['section'] for r in picked['results']], [2])

    def test_no_rule_text_is_reported_not_silent(self):
        self.assertEqual(self.run_tool({}, dispatch(text=''))['reason_codes'], ['skill_rules_unavailable'])


class GeneralReportTests(unittest.TestCase):
    def setUp(self):
        record_fixture.PatientRecordResultContracts.setUp(self)

    validate = record_fixture.PatientRecordResultContracts.validate

    def test_an_issue_citing_a_skill_rule_is_source_verified(self):
        rule = self.registry.mint(document_id='skill_rule:sv', document_name='技能规则·检查项和判断规则',
            usage='citation', runtime_owner='tool_runtime', chunk_id='section-1', excerpt='应核对用药',
            origin_run_id='run', channel='read_skill_rules')
        self.report['issues'][0]['basis_refs'] = [{'source_ref': rule.source_ref}]
        self.report['issues'][0]['reasoning'] = '参考 {basis:' + rule.source_ref + '}'
        saved = self.validate()['output_object']
        self.assertEqual(saved['issues'][0]['basis_status'], 'source_verified')

    def test_general_prompt_has_no_ledger_and_the_ledger_prompt_is_unchanged(self):
        context = dict(encounter_id='e', version_id='v')
        general = gate.report_prompt(context, ledger=False)
        self.assertNotIn('"ledger"', general)
        self.assertNotIn('只写对具体用药或治疗', general)
        self.assertIn('read_skill_rules', general)
        self.assertEqual(gate.report_prompt(context), gate.report_prompt(context, ledger=True))
        self.assertIn('"ledger"', gate.report_prompt(context))

    def test_a_stray_ledger_is_dropped_without_discarding_the_report(self):
        report = json.loads(json.dumps(self.report))
        report['ledger'] = [{'entry_id': 'x', 'verdict': 'no_concern', 'reason': '无'}]
        from app.services.material_blocks.assembly import DeliverySet
        delivery = DeliverySet(self.context)
        delivery.ledger_mode = 'not_applicable'
        delivery.ranges['record'] = [(0, len(self.source['excerpt']))]
        basis = self.report['issues'][0]['basis_refs'][0]['source_ref']
        delivery.kb_content[basis] = self.registry.get(basis).excerpt
        result = gate.validate_report(None, 'run', json.dumps(report), self.registry, model_delivery=delivery)
        self.assertEqual(result['status'], 'success')
        self.assertEqual(result['output_object']['ledger'], [])
        self.assertEqual(len(result['output_object']['issues']), 1)


if __name__ == '__main__':
    unittest.main()
