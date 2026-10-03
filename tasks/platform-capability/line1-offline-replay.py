"""L1-L4 sizes only: frozen file snapshots + shared tools; no DB/model calls.

Run from backend: PYTHONPATH=.:.. .venv/bin/python ../tasks/platform-capability/line1-offline-replay.py
"""
from tests.support import test_env  # noqa: F401, blocks network and dotenv loading
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
from app.services.material_blocks.registry import BLOCKS
from app.services.material_blocks.contracts import validate_plan
from app.services.material_blocks.assembly import DeliverySet, Preparation, prepare_materials
from app.services.material_blocks.runtime import first_messages, select_materials, judgement_prompt
from app.services.deep_agent_tool_runtime_service import _build_tool_runtime_prompt
from app.services.material_blocks.run_budget import RunBudget, estimate_tokens
from app.services.patient_record_output_budget import size
from app.services.patient_record_result_contract import report_prompt
from app.services.tool_runtime.patient_record_tool_catalog import CATALOG, deep_agent_schema
from app.services.tool_runtime.search_skill_kb_tool import SEARCH_SKILL_KB_SCHEMA
from tests.support.material_blocks_replay import frozen_dispatch

ROOT=Path.home()/'.yxdp2/prp-phase3-gold'
OUTPUT=Path(__file__).with_name('line1-offline-replay-sizes.json')
SKILL=Path(__file__).parents[1]/'patient-record-platform/skills/inpatient-medication-review/SKILL.md'


def replay(number, kb):
    source=Path('/tmp')/f'line1-s{number}-full-snapshot.json'
    if not source.exists(): source=ROOT/f's{number}/tool-acceptance/service-snapshot.json'
    plan={'schema_version':'material_plan_v1','blocks':[
        {'key':block.id.split('.')[1],'block':block.id,'version':1,'params':
            {'terms':['肌酐','尿素','肾小球','ALT','AST','转氨酶','钾','钠']} if block.id=='record.key_labs' else
            {'pages':[10,11] if number==1 else [59,60] if number==4 else [15,26]} if block.id=='record.original_pages' else
            {'queries':['围手术期 预防用药 给药时机 疗程'],'max_queries':1,'top_k':3} if block.id=='knowledge.topic_search' else {}}
        for block in BLOCKS.values()]}
    input_schema={'fields':[{'key':'encounter','type':'encounter','required':True}]}
    plan=validate_plan(plan,input_schema)
    with frozen_dispatch(source,kb) as (context,dispatch):
        delivery=DeliverySet(context);budget=RunBudget()
        preparation=Preparation(dispatch,budget,delivery)
        materials=prepare_materials(plan,{},preparation)
        schemas=[deep_agent_schema(CATALOG['patient_record_read_original']),deep_agent_schema(CATALOG['patient_record_qa']),SEARCH_SKILL_KB_SCHEMA]
        # Use the existing complete reference Skill and production host builder.
        # No live deployment, resource inventory or provider tokenizer claimed.
        with patch('app.services.sandbox_build_service.get_active_packages_for_prompt',return_value={}):
            prompt=_build_tool_runtime_prompt(base_prompt=SKILL.read_text(),bound_files=[],runtime_files=[],
                version_meta={'required_capabilities':[]},agent_policy={'max_steps':50},
                tool_schemas=[deep_agent_schema(spec) for spec in CATALOG.values()]+[SEARCH_SKILL_KB_SCHEMA])
        prompt=judgement_prompt(prompt+report_prompt(context))
        selected=select_materials(materials,prompt,'检查本次就诊',schemas,budget)
        return dict(snapshot_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
            snapshot_version_id=context['version_id'],model_calls=0,database_calls=0,
            snapshot_scope='all dimensions from exact frozen generation; read-only export' if source.parent==Path('/tmp') else 'medication-only archive; other categories unavailable',
            blocks=[dict(block_id=m['block_id'],budget=BLOCKS[m['block_id']].max_chars,
                prepared_chars=size(m),first_round_chars=size(s),coverage=m['coverage'],first_round_coverage=s['coverage'],
                gap_codes=list(dict.fromkeys(g['code'] for g in s['gaps']))) for m,s in zip(materials,selected)],
            total_prepared_chars=sum(size(m) for m in materials),total_first_round_material_chars=sum(size(m) for m in selected),
            first_round_input_estimate=estimate_tokens({'messages':first_messages(prompt,'检查本次就诊',selected),'tools':schemas}),
            prompt_scope='complete repository reference Skill + production host/report/bounded prompts + supplement schemas; empty file/package inventories; not a live deployed prompt',
            skill_prompt_sha256=hashlib.sha256(SKILL.read_bytes()).hexdigest(),
            token_counting='characters x 0.5 + 512, calibrated on qwen3.8-27b provider prompt_tokens (0.41-0.44/char)',
            prefetch_responses=budget.responses,kb_mode='replay one saved same-topic KB hit set; no new retrieval or binding/ACL assertion')


def main():
    saved=json.loads((ROOT/'skill-trial-v2c/kb.searches.json').read_text())
    # Hits are frozen reference excerpts, not patient content. The same topic
    # is replayed for each sample; no live retrieval quality is claimed.
    hits=saved[0]['hits'][:3]
    kb=[dict(source_ref=f'offline-kb-{i}',content=(h.get('text') or h.get('content') or '')[:500],
        title=h.get('doc_title') or h.get('document_name'),page_no=h.get('page_no'),source_type='skill_kb') for i,h in enumerate(hits)]
    results={str(n):replay(n,kb) for n in (1,4,5)}
    OUTPUT.write_text(json.dumps({'model_calls':0,'database_calls':0,'samples':results},ensure_ascii=False,indent=2))
    print(json.dumps({n:{'block_chars':{b['block_id']:b['first_round_chars'] for b in r['blocks']},
        'first_input_estimate':r['first_round_input_estimate']} for n,r in results.items()},ensure_ascii=False))


if __name__=='__main__':main()
