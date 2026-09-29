"""Same-output checkpoint replay, never invent model replies for changed inputs."""
from inspect_recordings import *
from app.services.patient_record_qa_service import question_scope,input_bound,LIMITS
from app.services.patient_record_qa_replay import replay
async def main():
 output={}
 for q in ['Q03','Q06','Q09','Q14','Q18','Q20']:
  rid=load(q)[0]['context']['qa_run_id'];data=json.loads((Path.home()/'.yxdp2/prp-qa-recordings'/f'{rid}-fix3-checkpoint.json').read_text())
  obj=QAService(data['context'],None,None,None,None);obj.question=data['question'];obj.sources=data['sources'];obj.selected=data['selected']
  kept=[f for f in data['final']['facts'] if obj.gate(f) and question_scope(obj.question,f['text'])!='irrelevant']
  kept=obj.unique_drafts(kept)
  accepted=[f for f in data['accepted'] if obj.gate(f) and question_scope(obj.question,f['text'])!='irrelevant']
  batches=[b async for b in obj.verification_batches(accepted)]
  first=[f for b in batches[:LIMITS['verify'][0]] for f in b];last=[f for b in batches[LIMITS['verify'][0]:] for f in b]
  strict=await replay(Path.home()/'.yxdp2/prp-qa-recordings'/f'{rid}.jsonl')
  output[q]={'qa_run_id':rid,'same_output_published_before':len(data['final']['facts']),'same_output_still_publishable':len(kept),
   'removed_ids':[f['id'] for f in data['final']['facts'] if f['id'] not in {k['id'] for k in kept}],
   'strict_replay':strict['replay'],'strict_published':len(strict['result']['facts']),
   'projection_not_new_verdicts':{'accepted_before':len(data['accepted']),'after_scope_gate':len(accepted),'batches':len(batches),
    'input_bounds':[input_bound('verify',{**obj.verify_payload(b),'source_kind':'patient_record','source_id':obj.context['version_id']}) for b in batches],
    'first_four_ids':[f['id'] for f in first],'remaining_ids':[f['id'] for f in last],'gaps':obj.gaps},
   'new_semantic_acceptances':0,'note':'No semantic verdict is reused for a changed prompt/input. Scheduling projection only; no missing sources synthesized.'}
  print(q,'publishable',len(kept),'verify batches',len(batches),'first4',len(first),'gaps',len(obj.gaps))
 (ROOT/'replay-results.json').write_text(json.dumps(output,ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':asyncio.run(main())
