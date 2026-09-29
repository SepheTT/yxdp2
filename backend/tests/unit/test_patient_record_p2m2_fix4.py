"""Answer-only projection regressions; all inputs are already verified facts."""
import unittest

from app.services.patient_record_qa_presentation import present_answer


def source(page, unit, start=0, end=30, row=None, document=None, excerpt='原文'):
    return dict(version_id='v', parse_run_id='p', source_ref=f'{page}:{unit}:{start}',
                page_no=page, unit_id=unit, representation='table_text' if row is not None else 'full_text',
                start=start, end=end, row_no=row, record_document_id=document or f'doc-{page}', excerpt=excerpt)


def fact(fid, text, *sources, origin='original', candidate_ids=()):
    return dict(id=fid, text=text, sources=list(sources), origin=origin,
                candidate_ids=list(candidate_ids), verification='supported', corrected=False, notice='')


def project(question, facts, gaps=(), terms=(), sources=None):
    return present_answer(question, dict(status='partial' if gaps else 'complete',facts=facts,gaps=list(gaps),
        checklist={'terms':list(terms),'counts':{'classification':0,'original':len(facts),'corrected':0}}), sources or {})


class AnswerProjection(unittest.TestCase):
    def test_q06_structured_and_narrative_same_occurrence_merge_with_all_receipts(self):
        a=source(36,'36:tables:0',16,36,1,excerpt='2026-02-26 11:15 100')
        b=source(36,'36:blocks:24',16,40,excerpt='2026-02-26 11:15 100 刘立楷')
        actual=project('手术当天血氧监测记录了哪些时间和读数？',[
            fact('a','项目：血氧饱和度；时间：2026-02-26 11:15；单位：%；数值：100',a,origin='classification',candidate_ids=['83:0']),
            fact('b','血氧饱和度监测记录单记载：2026-02-26 11:15 血氧饱和度100%。',b,candidate_ids=['83:0'])])
        self.assertEqual(len(actual['facts']),1)
        self.assertEqual(actual['facts'][0]['text'],'项目：血氧饱和度；时间：2026-02-26 11:15；单位：%；数值：100')
        self.assertEqual(len(actual['facts'][0]['sources']),2)
        self.assertIn('2026-02-26 11:15 100 刘立楷',actual['facts'][0]['excerpts'])

    def test_q03_same_content_distinct_order_rows_remain_distinct(self):
        facts=[fact(str(i),'项目：5%葡萄糖注射液 50 ml；医嘱类别：长期；开始时间：2026-02-26 11:15',
            source(28,'28:tables:0',i*40,i*40+30,i),origin='classification',candidate_ids=[str(i)]) for i in (13,15)]
        self.assertEqual(len(project('手术当天开始的长期医嘱都有哪些？相同内容另起一行的也请分别列出。',facts)['facts']),2)
        structured=fact('structured','项目：心电监护；医嘱类别：长期；开始时间：2026-02-26 11:15；停止时间：2026-02-26 13:15',
                        source(28,'28:tables:0',337,377,8),origin='classification')
        narrative=fact('narrative','2026-02-26 11:15开始、2026-02-26 13:15停止的长期医嘱：心电监护。',
                       source(28,'28:tables:0',337,377,5))
        actual=project('手术当天开始的长期医嘱都有哪些？',[structured,narrative])
        self.assertEqual(len(actual['facts']),1)
        self.assertEqual(actual['facts'][0]['occurrences'][0]['ids'],['structured','narrative'])

    def test_q09_repeated_diagnosis_groups_without_losing_documents_or_qualifiers(self):
        facts=[fact(str(p),'类别：术前；项目：局部肿物',source(p,f'{p}:blocks:1'),origin='classification') for p in (1,11,15,29)]
        facts+= [fact('neg','限定语：排除；项目：血管炎',source(4,'4:blocks:1'),origin='classification'),
                  fact('uncertain','限定语：不排除；项目：血管炎',source(7,'7:blocks:1'),origin='classification')]
        actual=project('2月25日术前，医生对颈部包块提出了哪些诊断可能？哪些仍不能确定？',facts)
        self.assertEqual(len(actual['facts']),3)
        self.assertEqual(len(actual['facts'][0]['occurrences']),4)
        self.assertEqual({s['page_no'] for s in actual['facts'][0]['sources']},{1,11,15,29})

    def test_q18_repeated_diagnosis_grouped_with_distinct_source_records(self):
        facts=[fact(str(p),'类别：入院；项目：颅内出血恢复期',source(p,f'{p}:blocks:1'),origin='classification') for p in (6,16,17)]
        actual=project('入院初步诊断与出院诊断有哪些？',facts)
        self.assertEqual(len(actual['facts']),1)
        self.assertEqual(len(actual['facts'][0]['occurrences']),3)
        variants=[fact('entry','入院记录的初步诊断包括“1.颅内出血恢复期”。',source(6,'6:blocks:10')),
                  fact('coded','类别：入院；项目：颅内出血恢复期',source(16,'16:tables:0'),origin='classification'),
                  fact('discharge','类别：出院；项目：主要诊断: 颅内出血恢复期',source(1,'1:tables:1'),origin='classification')]
        actual=project('入院初步诊断与出院诊断分别有哪些？',variants)
        self.assertEqual(len(actual['facts']),2)
        self.assertEqual(sorted(len(f['occurrences']) for f in actual['facts']),[1,2])

    def test_q14_surgery_interval_uses_surgery_only_display_and_both_documents(self):
        facts=[fact('surgery','手术时间记载为2026-02-25 16:46:00至2026-02-25 17:30:00。',source(11,'11:blocks:10')),
               fact('anesthesia','麻醉记录单汇总栏记载：麻醉 16:35 至 17:38；手术 16:46 至 17:30。',source(74,'74:tables:0'))]
        actual=project('术前准备做的处理，手术记录最终写成做了什么？什么时候开始和结束？',facts)
        self.assertEqual(len(actual['facts']),1)
        self.assertEqual(actual['facts'][0]['text'],'手术起止：16:46 至 17:30')
        self.assertEqual(len(actual['facts'][0]['occurrences']),2)

    def test_scope_q20_lab_results_excludes_exam_and_orders(self):
        entries=[fact('lab','项目：D-二聚体；结果：2.89；单位：mg/L',source(5,'lab'),origin='classification'),
                 fact('ct','项目：颅脑CT；结果：颅内出血',source(4,'ct'),origin='classification'),
                 fact('emg','神经电图、肌电图检测提示异常。',source(5,'emg')),
                 fact('ultrasound','超声检查提示血栓。',source(5,'us')),
                 fact('order','医嘱单列有血常规。',source(28,'order'))]
        actual=project('入院记录明确写出了哪些检验结果？这次住院有没有三大常规的原始检验报告？',entries)
        self.assertEqual([f['id'] for f in actual['facts']],['lab'])
        self.assertFalse(actual['background'])

    def test_lab_and_exam_dimensions_follow_question_then_expansion(self):
        from app.services.patient_record_qa_presentation import dimension_allowed
        self.assertTrue(dimension_allowed('入院记录的检验结果','lab_result',['lab_result','exam_report']))
        self.assertFalse(dimension_allowed('入院记录的检验结果','exam_report',['lab_result','exam_report']))
        self.assertTrue(dimension_allowed('CT检查报告','exam_report',['lab_result']))
        self.assertFalse(dimension_allowed('CT检查报告','lab_result',['lab_result']))
        self.assertTrue(dimension_allowed('检验与CT结果','lab_result',['exam_report']))
        self.assertTrue(dimension_allowed('检验与CT结果','exam_report',['lab_result']))
        self.assertFalse(dimension_allowed('检查结果','exam_report',['lab_result']))

    def test_search_absence_never_becomes_answer_and_qualifiers_do_not_merge(self):
        s=source(4,'4:blocks:1')
        entries=[fact('absence','未找到血管炎记录',s),
            fact('excluded','限定语：排除；项目：血管炎',s,origin='classification'),
            fact('possible','限定语：不排除；项目：血管炎',s,origin='classification')]
        actual=project('术前对血管炎有哪些诊断可能？',entries)
        self.assertEqual(len(actual['facts']),2)
        self.assertIn('absence',actual['omitted_fact_ids'])

    def test_scope_q06_q14_q09_and_ambiguous(self):
        cases=[('手术当天血氧监测记录了哪些时间和读数？','麻醉记录单日期为2026年02月26日。',None),
            ('手术当天血氧监测记录了哪些时间和读数？','手术当天为2026-02-26。','background'),
            ('2月25日术前准备做的处理，手术记录最终写成做了什么？什么时候开始和结束？','16:35 麻醉开始；17:38 麻醉结束。',None),
            ('2月25日术前，医生对颈部包块提出了哪些诊断可能？哪些仍不能确定？','项目：免疫组化；所见：CD3阳性',None),
            ('2月25日术前，医生对颈部包块提出了哪些诊断可能？哪些仍不能确定？','项目：颈部超声；所见：淋巴结肿大',None),
            ('2月25日术前，医生对颈部包块提出了哪些诊断可能？哪些仍不能确定？','项目：EB-PCR EB-DNA检测；结论：阴性',None),
            ('手术当天血氧监测记录了哪些时间和读数？','监测记录：氧合情况待复核','other_related')]
        for q,text,section in cases:
            with self.subTest(text=text):
                actual=project(q,[fact('f',text,source(1,'unit'))])
                self.assertEqual(next((key for key in ('facts','background','other_related') if actual[key]),None),section)

    def test_gaps_by_requested_item_and_strict_status(self):
        q='手术当天开始的长期医嘱都有哪些？'
        raw=[{'reason':'步骤调用预算耗尽','stage':'verify','unverified_ids':['a']},
             {'reason':'步骤调用预算耗尽','stage':'extract','unprocessed_refs':['r1']},
             {'reason':'步骤调用预算耗尽','stage':'extract','unprocessed_refs':['r2']}]
        actual=project(q,[],raw,sources={'r1':source(28,'order',excerpt='2026-02-26 08:35 长期医嘱'),
                                         'r2':source(28,'order2',excerpt='2026-02-26 08:35 长期医嘱')})
        self.assertEqual(actual['status'],'partial')
        self.assertEqual(len(actual['gaps']),1)
        self.assertEqual(len(actual['raw_gaps']),3)
        self.assertIn('08:35',actual['gaps'][0]['reason'])
        self.assertNotIn('3 个单元',actual['gaps'][0]['reason'])
        self.assertEqual(project('血氧监测时间和读数',[fact('f','项目：血氧饱和度；时间：11:15；数值：100',source(1,'v'),origin='classification')])['status'],'complete')
        minor=project('手术当天血氧监测记录了哪些时间和读数？',[
            fact('reading','项目：血氧饱和度；时间：11:15；单位：%；数值：100',source(36,'reading'),origin='classification')],
            gaps=[{'reason':'步骤调用预算耗尽','stage':'extract','unprocessed_refs':['off-topic']}],
            sources={'off-topic':source(44,'anesthesia',excerpt='麻醉记录单日期为2026年02月26日。')})
        self.assertEqual(minor['status'],'partial_minor')


if __name__=='__main__':unittest.main()
