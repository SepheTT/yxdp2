"""Reproduce the pre-fix strict replay using frozen code/prompts/schema."""
from inspect_recordings import *
import types
import app.llm.prompt_loader as loader
import app.services.patient_record_qa_replay as replay_module
async def main():
 frozen=json.loads((ROOT/'baseline-inputs.json').read_text());files=frozen['files']
 contract=types.ModuleType('fix3_baseline_contract');exec(compile(files['backend/app/services/patient_record_qa_contract.py'],'baseline_contract','exec'),contract.__dict__)
 service=types.ModuleType('fix3_baseline_service');exec(compile((ROOT/'baseline_service.py').read_text(),'baseline_service.py','exec'),service.__dict__)
 for stage,cls in service.SCHEMAS.items():service.SCHEMAS[stage]=getattr(contract,cls.__name__)
 original=loader.load_prompt
 def prompt(kind,name):return files.get(f'backend/app/llm/prompts/{kind}/{name}.md',original(kind,name)).strip()
 result={}
 with patch.object(loader,'load_prompt',prompt),patch.object(replay_module,'load_prompt',prompt):
  for q in ['Q03','Q06','Q09','Q14','Q18','Q20']:
   _,out,accepted,status=await capture(q,service.QAService)
   assert status['complete'],(q,status)
   expected=load(q)[-1]['result'];assert out['facts']==expected['facts'],q
   result[q]={'replay':status,'facts':len(out['facts']),'head':frozen['head']}
   print(q,status)
 (ROOT/'baseline-proof.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
if __name__=='__main__':asyncio.run(main())
