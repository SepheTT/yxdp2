"""Dry scheduling only: recorded returned text, zero fabricated extraction replies."""
from inspect_recordings import *
from app.services.patient_record_qa_service import BudgetStop
async def main():
 out={}
 for q in ['Q03','Q06','Q09','Q14','Q18','Q20']:
  rows=load(q);rid=rows[0]['context']['qa_run_id'];data=json.loads((Path.home()/'.yxdp2/prp-qa-recordings'/f'{rid}-fix3-checkpoint.json').read_text())
  obj=QAService(data['context'],None,None,None,None);obj.sources=data['sources'];obj.selected=data['selected'];obj.question=data['question']
  obj.categories=next(r['result'][0]['categories'] for r in rows if r['kind']=='model' and r['task'].endswith('expand_v1'))
  obj.classification_reads=[i for r in rows if r['kind']=='tool' and r['name']=='read_original' for i in r['result']['items']]
  requested=[];bodies=[]
  async def no_new_tool(name,**params):
   requested.append(params);return {'items':[]}
  async def dry_call(stage,body):
   if len(bodies)>=4:raise BudgetStop('projection slots exhausted')
   bodies.append(body);return {'facts':[],'clues':[]}
  obj.tool=no_new_tool;obj.call=dry_call
  await obj.search_extract([],'extract')
  selected={w:any(w in i['text'] for b in bodies for i in b['originals']) for w in ['暂不考虑','不能排除','特殊感染所致淋巴结炎','考虑为感染性肉芽肿性炎','不排除猫抓病','可排除','暂排除','尿布疹','拟行手术名称和方式','08:35','16:46','17:30']}
  out[q]={'note':'Dry scheduling over all recorded returned originals. New neighbor reads have no recording and are NOT invented. No model verdicts.',
   'batches':[{'pieces':len(b['originals']),'documents':list(dict.fromkeys(i.get('document_id') for i in b['originals']))} for b in bodies],
   'targets_in_first_four_inputs':selected,'new_read_requests_without_recorded_result':len(requested),'coverage':obj.coverage}
  print(q,selected,'new_reads',len(requested))
 (ROOT/'extraction-projection.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':asyncio.run(main())
