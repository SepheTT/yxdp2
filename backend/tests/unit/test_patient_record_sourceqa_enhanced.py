"""Whole-body publication regressions, written before removal of literal gates.

Enhanced model integration remains pending the documented thinking decisions.
"""
import importlib.util
import json
from pathlib import Path
import unittest
from app.services import patient_record_sourceqa_service as patient
from app.services import source_qa_service as shared
from app.services.source_qa_contract import ANSWER_FIDELITY_POLICY

ROOT = Path(__file__).resolve().parents[3]

class WholeBodyPublication(unittest.TestCase):
    def test_preserves_uncited_lines_quotes_units_blanks_and_absence(self):
        body = '# 记录\n概述\n血氧98%[S1]\n| 项目 | 值 |\n|---|---|\n| 剂量 | 100℃ |\n- 停止时间：原文未显示\n“改写的引号”\n未找到其他记录\n胸痛\n'
        result = patient.publication({'kind':'answer','body':body,'completeness':'answered'},
                                     {'S1':{'text':'否认胸痛，血氧98%'}})
        self.assertEqual(result['answer_body'], body)
        self.assertEqual(result['source_ids'], ['S1'])
        self.assertEqual(result['gaps'], [])

    def test_invalid_citation_rejects_whole_candidate(self):
        for body in ['有效[S1]\n无效[S9]', '错误[S0]', '错误[Sx]']:
            with self.subTest(body=body), self.assertRaises(ValueError):
                patient.publication({'kind':'answer','body':body,'completeness':'answered'}, {'S1':{'text':'事实'}})

    def test_name_mismatch_annotation_does_not_withhold_body(self):
        sources = {'S1':{'text':'B6'}}
        answer, feedback = shared.name_citation_outcome(
            {'kind':'answer','body':'B12[S1]','completeness':'answered'},
            {'question':'列出药物','answer_fidelity_policy':ANSWER_FIDELITY_POLICY}, sources, can_correct=False)
        self.assertIsNone(feedback)
        result = patient.publication(answer, sources)
        self.assertEqual(result['answer_body'], answer['body'])
        self.assertIn('请核对', result['answer_body'])

    def test_partial_without_citation_is_still_a_complete_body(self):
        body = '本次已读资料不足，不能确认。'
        result = patient.publication({'body':body,'completeness':'insufficient'}, {})
        self.assertEqual(result['answer_body'], body)
        self.assertEqual(result['status'], 'insufficient')

    def test_scoring_uses_entire_body_not_inheritance_or_excerpts(self):
        spec = importlib.util.spec_from_file_location('enhanced_prescore', ROOT/'tasks/patient-record-platform/evaluation/phase2/prescore.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        body = '首段[S1]\n\n无编号也计入123\n另一段[S9]'
        facts = module.answer_facts({'engine':'source_qa','answer_body':body,'citations':[{'citation':'S1','excerpt':'不计入999','page_no':1}]})
        self.assertEqual(len(facts), 1)
        self.assertIn('无编号也计入123', module.answer_blob(facts[0]))
        self.assertNotIn('999', module.answer_blob(facts[0]))
        self.assertEqual(module.answer_facts({'engine':'source_qa','answer_body':'','citations':[]}), [])

    def test_republish_applies_name_check_and_invalid_id_fails_closed(self):
        import tempfile
        spec = importlib.util.spec_from_file_location('enhanced_republish', ROOT/'tasks/patient-record-platform/evidence/p2-sourceqa-trial/republish.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'Q01-r1.json'
            record = {'final_raw':json.dumps({'kind':'answer','body':'B12[S1]','completeness':'answered'}),
                      'sources':{'S1':{'text':'B6'}},'question':'列出药物','published_before':'','gaps_before':[]}
            path.write_text(json.dumps(record))
            result, _ = module.republish_one(path)
            self.assertIn('请核对', result['result']['result']['answer_body'])
            record['final_raw'] = json.dumps({'kind':'answer','body':'错误[S9]','completeness':'answered'})
            path.write_text(json.dumps(record))
            result, _ = module.republish_one(path)
            self.assertEqual(result['result']['result']['answer_body'], '')
