"""Exact existing aliases and preparation integration, without model or database."""
from tests.support import test_env  # noqa: F401
import copy
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from app.services.patient_record_sourceqa_names import named_selection
from app.services import patient_record_sourceqa_facts as facts
from app.services import patient_record_medication_tool as med
from app.services.patient_record_medication_service import compute_medication_list
from app.services.patient_record_medication_projection import catalog_from_text
from app.services.document_source_reading_service import ReadingBudget
from tests.support.his_facts import detail,snapshot


class NamedTests(unittest.TestCase):
    rows=[dict(entry_id='a',name='注射用头孢呋辛钠'),dict(entry_id='b',name='注射用头孢呋辛钠'),
          dict(entry_id='ester',name='头孢呋辛酯'),dict(entry_id='compound',name='复方头孢呋辛'),
          dict(entry_id='other',name='头孢曲松钠')]

    def test_explicit_alias_and_all_same_name_orders_preserve_ids(self):
        for query in ['住院期间用过头孢呋辛吗？用了几天？','注射用头孢呋辛钠用了多久？','头 孢 呋 辛用了几天？']:
            selected=named_selection(self.rows,query)
            self.assertEqual(selected['selected_ids'],['a','b'])
            self.assertEqual(len(selected['asset_hash']['drug_aliases']),64)
        self.assertEqual(named_selection(self.rows,'头孢呋辛酯用了几天？')['selected_ids'],['ester'])
        self.assertEqual(named_selection(self.rows,'复方头孢呋辛用了几天？')['selected_ids'],['compound'])

    def test_unclear_broad_multiple_prefix_or_similar_strings_keep_original_path(self):
        for query in ['住院用了哪些抗菌药？','抗菌药比如头孢呋辛用了几天？',
                '头孢呋辛和头孢曲松钠用了几天？','头孢呋辛及其他所有药用了多久？',
                '头孢用了几天？','新头孢呋辛用了几天？','头孢呋辛酯化物用了几天？',
                '头孢呋辛/阿莫西林用了多久？','头孢呋辛这类药用了几天？',
                '头孢呋辛钠复合制剂用了几天？','头孢呋辛的其他药物呢？']:
            with self.subTest(query=query):self.assertIsNone(named_selection(self.rows,query))
        # A compound name not present as a complete name must never hit a substring.
        self.assertIsNone(named_selection(self.rows[:2],'复方头孢呋辛用了几天？'))

    def test_no_transitive_alias_expansion_or_absence_claim(self):
        with patch.object(Path,'read_bytes',side_effect=[b'AA|BB\nBB|CC\n',b'AA\nBB\nCC\n']):
            self.assertEqual(named_selection([dict(entry_id='b',name='BB'),dict(entry_id='c',name='CC')], 'AA用了几天？')['selected_ids'], ['b'])
        with patch.object(Path,'read_bytes',side_effect=[b'AA|BB\nAA|CC\n',b'AA\nBB\nCC\n']):
            self.assertIsNone(named_selection([dict(entry_id='b',name='BB')], 'AA用了几天？'))
        result=named_selection(self.rows,'阿莫西林用了几天？')
        self.assertEqual(result['selected_ids'],[])
        self.assertNotIn('未使用',str(result))

    def test_real_grouping_preparation_only_reads_all_exact_name_groups_and_keeps_calculations(self):
        snap=snapshot(detail('a',drug_name='注射用头孢呋辛钠',dose='1 g'),
            detail('b',drug_name='注射用头孢呋辛钠',dose='2 g'),
            detail('c',drug_name='头孢呋辛酯'),detail('d',drug_name='复方头孢呋辛'),detail('e',drug_name='甲药'))
        resources=Path(med.__file__).resolve().parents[1]/'retrieval/linearrag/resources'
        catalog=catalog_from_text((resources/'drug_names.txt').read_text(),(resources/'drug_aliases.txt').read_text())
        result=compute_medication_list(snap,catalog)
        context=dict(user_id='u',session_id='s',qa_run_id='q',encounter_id='e',version_id='v',parse_run_id='p',
            document_id='d',file_id='f',file_sha256='a'*64,version_revision=1,page_manifest='b'*64,
            generation_id='g',revision=1,source_kind='mda_medcase',directory={'items':snap['documents']})
        from app.services.patient_record_sourceqa_index import page_units
        with patch('app.services.patient_record_runtime_source.snapshot_material',return_value=({'units':snap['units']},{'items':snap['documents']})):
            parents=page_units(None,context,dict(file_id='f',uploaded_by='u',source_kind='mda_medcase'),dict(parse_run_id='p'),None)
        read=[]
        def original(conn,c,v,r,args,call_id):
            unit=next(u for u in snap['units'] if u['unit_id']==args.unit_id)
            read.append(unit['source']['locator']['detail_id'])
            return dict(items=[dict(text=unit['full_text'],source=dict(source_ref='receipt-'+args.unit_id,
                page_no=None,unit_id=args.unit_id,representation='full_text',start=0,end=len(unit['full_text']),citation_eligible=True))],has_more=False)
        frozen=dict(patient_record_context=context,question='住院期间用过头孢呋辛吗？用了几天？')
        def prepare(question):
            read.clear();frozen['question']=question
            with patch.object(med,'material_list',return_value=result), \
                 patch('app.services.patient_record_qa_evidence.mark_returned'), \
                 patch.dict('app.services.patient_record_slim_tools.EXECUTORS',{'patient_record_read_original':original}), \
                 patch('app.services.patient_record_sourceqa_index.page_units',return_value=parents):
                return facts.prepare(MagicMock(),frozen,{}, {},ReadingBudget(max_total_bytes=100000,max_actions=20),lambda:None)
        units,audit=prepare(frozen['question'])
        self.assertEqual(set(read),{'a','b'})
        selection=audit['medication_selection']
        self.assertEqual(selection['kind'],'named');self.assertEqual(len(selection['selected_ids']),2)
        self.assertEqual(selection['selected_unread_ids'],[])
        self.assertEqual(len(selection['unread_ids']),3)
        self.assertFalse(audit['medication_coverage']['complete'])
        calculations=facts.model_materials({f'S{i+1}':u for i,u in enumerate(units)})['platform_calculations']
        self.assertTrue(calculations);self.assertTrue(all(c['algorithm_version']=='record_arithmetic/v1' for c in calculations))
        # Unknown-to-this-record names retain fallback and explicit non-absence gap.
        _,audit=prepare('阿莫西林用了几天？')
        self.assertEqual(audit['medication_selection']['selected_ids'],[])
        self.assertIn('named_medication_not_matched',[g['code'] for g in audit['gaps'] if isinstance(g,dict)])
        self.assertFalse(audit['medication_coverage']['complete'])
