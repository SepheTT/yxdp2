"""Real redacted table fragments: day-cell binding and literal date excerpts."""
from tests.support.patient_record_real_fixture import resolve_real_fixture, LazyRealJSON
from tests.support import test_env  # noqa: F401
import copy,json,unittest
from pathlib import Path
from app.services import patient_record_facts as f
FIX=LazyRealJSON('patient_record_facts/fix13/units.json')
def snapshot(key):
 units=copy.deepcopy(FIX[key]);p=units[0]['page_no']
 return {'version_id':'v','units':units,'documents':[{'document_id':'d','document_type':'体温单','unit_ids':[u['unit_id'] for u in units],'start_page':p,'end_page':p}],'selected_sources':{str(p):units[0]['source']['method']}}
def run(key):
 snap=snapshot(key);work=f.build_work(snap);results=[]
 def call(task,ctx,*args):
  raise AssertionError('Horizontal rules must not call a model')
 for w in work:results.append(f.advance(w,{},'v',{},call))
 return work,[z for r in results for z in r['facts']]
class Fix13Tests(unittest.TestCase):
 def test_day_counts_are_basic_info_with_literal_dates(self):
  for key,values in [('s5-35',range(1,8)),('s5-36',range(8,15))]:
   work,facts=run(key);counts=[z for z in facts if z['dimension']=='basic_info']
   self.assertEqual([z['fields']['value'] for z in counts],list(map(str,values)))
   self.assertTrue(all('date' in z['fields'] and 'time' not in z['fields'] for z in counts))
   atoms={a['atom_id']:a for w in work for a in w['atoms']}
   for fact in counts:f.revalidate_stored_fact(fact,atoms)
 def test_wrong_date_or_value_cell_cannot_publish(self):
  work,facts=run('s5-35');counts=[z for z in facts if z['dimension']=='basic_info'];self.assertTrue(counts)
  atoms={a['atom_id']:a for w in work for a in w['atoms']}
  for field,value in [('date','30'),('value','2')]:
   forged=copy.deepcopy(counts[0]);forged['fields'][field]=value
   with self.assertRaises(ValueError):f.revalidate_stored_fact(forged,atoms)

 def test_real_short_dates_keep_five_literal_vitals(self):
  work,facts=run('s5-35')
  vital=[z['fields'] for z in facts if z['dimension']=='vital_sign']
  for day in ['30','02','03','04']:
   self.assertTrue(any(z['name']=='大便次数' and z.get('time')==day and z['value']=='1' for z in vital),day)
  self.assertTrue(any(z['name']=='体重' and z.get('time')=='02' and z['value']=='9.4' for z in vital))

 def test_counter_zero_blank_and_irregular_rows(self):
  from app.services.patient_record_fact_horizontal import cells
  def c(text,span=1,depth=1):return {'text':text,'col_span':span,'row_span':depth}
  rows=[[c('日期'),c('01',2),c('02',2)],
        [c('体温'),c('7'),c('15'),c('7'),c('15')],
        [c('手术后天数'),c('0',2),c('',2)]]
  result=[x for x in cells(rows) if x['fields']]
  self.assertEqual([x['fields'] for x in result],[{'name':'手术后天数','value':'0','date':'01'}])
  for value,span,depth in [('疑似1',2,1),('1 2',2,1),('1',4,1),('1',2,2),('1',1,1)]:
   changed=copy.deepcopy(rows);changed[2]=[c('住院天数'),c(value,span,depth),c('',2)]
   self.assertFalse(any(x['fields'] for x in cells(changed)))

 def test_shifted_axis_requires_complete_equal_width_day_row(self):
  from app.services.patient_record_fact_horizontal import cells
  rows=f.rows_for(snapshot('s5-36')['units'][0])
  counts=[x for x in cells(rows) if x['fields'] and x['fields']['name']=='住院天数']
  self.assertEqual(len(counts),7);self.assertTrue(all(x['review'] for x in counts))
  for mode in ['missing','span','rowspan']:
   changed=copy.deepcopy(rows)
   if mode=='missing':changed[-1].pop()
   elif mode=='span':changed[-1][-1]['col_span']=5
   else:changed[-1][-1]['row_span']=2
   self.assertFalse(any(x['fields'] and x['fields']['name']=='住院天数' for x in cells(changed)))
