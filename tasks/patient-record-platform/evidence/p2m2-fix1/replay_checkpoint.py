"""Exact original orchestration replay; stop before any new semantic request.
No database, .env, sockets, or models. Baseline source is a pre-fix snapshot.
"""
import asyncio, builtins, importlib.util, json, os, socket, sys
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/'backend'))
os.environ['YXDP2_TEST_MODE']='1'
builtins._yxdp2_test_mode=True
from app.services import patient_record_qa_replay as replay
from app.services.patient_record_qa_service import QAService
from app.services.patient_record_qa_evidence import valid_subset,resolve_excerpt
spec=importlib.util.spec_from_file_location('baseline_service',Path(__file__).with_name('baseline_service.py'))
baseline=importlib.util.module_from_spec(spec);spec.loader.exec_module(baseline)

class Boundary(BaseException):pass
class Checkpoint(baseline.QAService):
    instances=[]
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw);self.audit=[];self.gate_diagnostics=[];self.verify_payloads=[];self.instances.append(self)
    def gate(self,fact):
        old=super().gate(fact)
        fixed=QAService.gate(self,fact)
        checks=[]
        for claim in fact['citations']:
            s=self.sources.get(claim['source_ref'])
            resolved,reason=resolve_excerpt(s,claim,qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id'])
            checks.append({'claim':claim,'returned_record':s,'keys':{k:[s.get(k) if s else None,self.context.get(k)] for k in ('qa_run_id','version_id','parse_run_id','encounter_id')},'source_ref_found':s is not None,
                'old_valid_subset':valid_subset(s,claim,qa_run_id=self.context['qa_run_id'],user_id=self.context['user_id']),
                'resolution':reason,'resolved':resolved})
        self.audit.append({'fact':fact,'before':bool(old),'after':bool(fixed),'checks':checks})
        return fixed
    async def call(self,stage,context):
        if stage=='verify':self.verify_payloads.append(context);raise Boundary()
        return await super().call(stage,context)

async def run(path):
    # Fingerprints verify the original prompts; evidence snapshot stores them.
    rows=[json.loads(line) for line in path.read_text().splitlines()]
    original=replay.fingerprint
    def original_fingerprint(task,payload,schema):
        # Current prompts may change, but exact recorded contexts/tasks and the
        # frozen pre-fix prompts are checked, never just consume by call order.
        prompts=Path(__file__).with_name('baseline_prompts.json')
        values=json.loads(prompts.read_text())
        return replay.sha({'task':task,'context':payload,'schema':schema.model_json_schema(),
            'prompts':[values['system'],values[task],values['template']]})
    values=json.loads(Path(__file__).with_name('baseline_prompts.json').read_text())
    def load_original(kind,name):return values['system' if kind=='system' else 'template' if kind=='templates' else name]
    with patch('app.llm.prompt_loader.load_prompt',load_original),patch.object(replay,'QAService',baseline.QAService),patch.object(replay,'fingerprint',original_fingerprint):
        before=await replay.replay(path)
    if not before['replay']['complete']:raise AssertionError(before['replay'])
    with patch('app.llm.prompt_loader.load_prompt',load_original),patch.object(replay,'QAService',Checkpoint),patch.object(replay,'fingerprint',original_fingerprint):
        try:await replay.replay(path)
        except Boundary:pass
    obj=Checkpoint.instances[-1]
    return {'run_id':path.stem,'baseline_replay':before['replay'],'baseline_fact_count':len(before['result']['facts']),
        'checkpoint':'before new semantic verification; no verdicts exist in original recording',
        'facts':obj.audit,'deterministic_pass':sum(f['after'] for f in obj.audit),
        'new_verify_first_payload':obj.verify_payloads,'published_facts':[],
        'baseline_budget':before['result']['budget']}

def denied(*a,**kw):raise RuntimeError('OFFLINE_ONLY')
async def main():
    import psycopg
    with patch.object(socket.socket,'connect',denied),patch.object(psycopg,'connect',denied),patch.object(psycopg.Connection,'connect',denied):
        for name in ('c438d641-3c29-4d11-8411-af0322953166','edeca293-271c-42f5-8ad3-03f044794aed'):
            result=await run(Path.home()/'.yxdp2/prp-qa-recordings'/f'{name}.jsonl')
            Path(__file__).with_name(name+'-checkpoint.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
            print(name,result['baseline_replay'],'pass',result['deterministic_pass'])
if __name__=='__main__':asyncio.run(main())
