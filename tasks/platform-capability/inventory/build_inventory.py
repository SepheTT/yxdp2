"""Build reviewable inventory artifacts from redacted read-only metadata."""
import ast
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
import collect_inventory as ci

OUT,ROOT=ci.OUT,ci.ROOT
cats=json.loads((OUT/'catalogs.json').read_text())
base=json.loads((OUT/'code-items.json').read_text())
db={e:json.loads((OUT/f'metadata-{e}.json').read_text()) for e in ('local','middle')}
catmap={c['catalog_id']:c for c in cats}
N='tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:270'
K='tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:214'
E='tasks/patient-record-platform/patient-record-platform-decisions-2026-09-26.md:118'
def excluded(s):
    return s['skill_id']==ci.EXCLUDED_ID or s['skill_name'].startswith(ci.EXCLUDED_NAME)
def active(s): return not s.get('archived_at') and s['status']!='archived'
def normdate(v):
    if not v: return None
    v=v.replace('Z','+00:00')
    v=re.sub(r'\.(\d+)',lambda m:'.'+m.group(1)[:6].ljust(6,'0'),v)
    parsed=datetime.fromisoformat(v)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
def pack(x): return json.dumps(x,ensure_ascii=False,sort_keys=True)
def csv(name,rows): ci.csv_write(name,rows)

# Use one row for a stable asset ID present in both environments. Never merge
# rows merely because their labels look similar.
for env,d in db.items():
    for table,cid,key,label,prefix in [('Q3-collections','live_rules','collection_id','collection_name','collection:'),('Q4-rules','live_rules','rule_id','rule_name','rule:'),('Q5-operations','external_operations','operation_id','operation_name',''),('Q11-packages','db_packages','package_id','package_id','package:')]:
        for r in d.get(table,[]):
            ident=prefix+str(r[key])
            if cid=='external_operations': ident=r['connection_id']+':'+str(r[key])
            existing=next((x for x in base if x['catalog_id']==cid and x['item_id']==ident),None)
            if existing is None:
                existing=dict(catalog_id=cid,item_id=ident,label=r[label] or ident,owner=catmap[cid]['owner'],definition={},assets={})
                base.append(existing)
            existing.setdefault('assets',{})[env]=r
    for r in d.get('Q20-models',[]):
        ident='model:'+r['model_id'];x=next((x for x in base if x['catalog_id']=='llm_models' and x['item_id']==ident),None)
        if x is None:
            x=dict(catalog_id='llm_models',item_id=ident,label=r.get('display_name') or r['model_alias'],owner='backend/app/services/llm_registry_service.py:1',definition={},assets={});base.append(x)
        x['assets'][env]=r
    for r in d.get('Q21-model-routes',[]):
        ident='route:'+r['task_name']+':'+r['capability'];x=next((x for x in base if x['catalog_id']=='llm_models' and x['item_id']==ident),None)
        if x is None:
            x=dict(catalog_id='llm_models',item_id=ident,label=r['task_name'],owner='backend/app/llm/registry_runtime.py:1',definition={},assets={});base.append(x)
        x['assets'][env]=r

for x in base:
    # Cite the asset's actual checked-in manifest rather than a directory:line.
    owner=x['owner'];f,line=owner.rsplit(':',1)
    if (ROOT/f).is_dir():
        choices=[ROOT/f/'skill.pkg.json',ROOT/f/'SKILL.md']
        found=next((p for p in choices if p.is_file()),None)
        if found: x['owner']=str(found.relative_to(ROOT))+':1'

by_id=defaultdict(list)
for x in base: by_id[x['item_id']].append(x)
skills={e:{s['skill_id']:s for s in d['Q2-skills']} for e,d in db.items()}
versions={e:{v['skill_version_id']:v for v in d['Q6-versions']} for e,d in db.items()}
versions_by_skill={e:defaultdict(list) for e in db}
deps={e:{} for e in db}
explicit_deps={e:{} for e in db}
vs_runs={e:defaultdict(set) for e in db}
skill_runs={e:defaultdict(dict) for e in db}
skill_sandbox={e:defaultdict(dict) for e in db}
skill_qc={e:defaultdict(dict) for e in db}
unattributed={e:[] for e in db}
direct_runs={e:defaultdict(set) for e in db}
pi_invocations={e:defaultdict(set) for e in db}
pi_tool_runs={e:defaultdict(set) for e in db}
clinical_common={'parse_pdf','chunk_documents','build_document_sections','load_skill_version','extract_patient_facts','extract_clinical_facts_v1','build_extension_facts','derive_skill_views','pre_retrieve_kb','run_reasoning_units','retrieve_evidence','bind_evidence','generate_report','persist_finding','audit_persist','finalize_run'}
def effective_adapter(v,s):
    return v.get('runtime_adapter') or ('workflow' if v['runtime_mode']=='workflow' else 'deep_agent' if v['runtime_mode']=='deep_agent' else 'clinical_case' if s.get('execution_profile')=='medical_strict' else 'prompt')
def runtime_key(v,s): return (v.get('runtime_mode'),v.get('runtime_adapter'),v.get('execution_protocol'),v.get('compiled_format') or v.get('config_workflow_format') or '')
for env,d in db.items():
    more={r['skill_version_id']:r for r in d.get('Q15-version-more-tokens',[])}
    types={r['skill_version_id']:r for r in d.get('Q26-version-types',[])}
    kb={r['skill_id']:r for r in d.get('Q12-kb-counts',[])}
    tables={r['skill_id']:r for r in d.get('Q19-data-table-counts',[])}
    for vid,v in versions[env].items():
        sid=v['skill_id'];s=skills[env].get(sid,{})
        versions_by_skill[env][sid].append(v)
        tokens=set(t for row in [v,more.get(vid,{})] for k,a in row.items() if k.endswith('_tokens') and isinstance(a,list) for t in a)
        tokens|=set(types.get(vid,{}).get('declared_host_tools') or [])
        tokens|={'input:'+t for t in types.get(vid,{}).get('input_types',[]) if isinstance(t,str)}
        for key in ('catalog_id','facts_contract_id','report_template_id'):
            if v.get(key): tokens.add(v[key])
        for r in d.get('Q11-packages',[]):
            if v.get('package_id')==r['package_id'] or r.get('materialized_version_id')==vid: tokens.add('package:'+r['package_id'])
        for r in d.get('Q3-collections',[]):
            if r['collection_id'] in tokens: tokens.add('collection:'+r['collection_id'])
        for r in d.get('Q4-rules',[]):
            if r['rule_id'] in tokens: tokens.add('rule:'+r['rule_id'])
            # A collection binding depends on its published content; keep this
            # inference separate from a claim that each rule was evaluated.
            if r['status']=='published' and r['collection_id'] in tokens: tokens.add('rule:'+r['rule_id'])
        for r in d.get('Q5-operations',[]):
            if r['connection_id'] in tokens and r['operation_id'] in tokens: tokens.add(r['connection_id']+':'+r['operation_id'])
        explicit_deps[env][vid]=set(tokens)
        adapter=effective_adapter(v,s)
        tokens|={'adapter:'+adapter,'RuntimeMode:'+str(v.get('runtime_mode')),'ExecutionProtocol:'+str(v.get('execution_protocol'))}
        if v['runtime_mode']=='deep_agent': tokens|={'read_file','write_file','list_files','execute_command'}
        if kb.get(sid,{}).get('enabled_bindings',0): tokens|={'search_skill_kb'}
        if tables.get(sid,{}).get('enabled_tables',0): tokens|={'query_data_table'}
        if adapter=='clinical_case': tokens|=clinical_common
        if s.get('applicable_review_type'): tokens.add(s['applicable_review_type'])
        if adapter=='default_chat_agent':
            tokens|={'task_create','task_update','task_list','task_get','list_skills','request_skill_selection','run_skill','web_fetch','web_search','create_rich_artifact','search_skill_kb'}
        # Authoring-required guards are runtime obligations, not model tool calls.
        if 'input:encounter' in tokens: tokens|={'encounter_binding','patient_record_report_gate','encounter_trial_publish','tool_output_budget'}
        if v['runtime_mode']=='deep_agent' and v['execution_protocol']=='tool_runtime_v1': tokens|={'tool_authority','evidence_token','result_json_evidence_contract','required_coverage','kb_citation_audit'}
        deps[env][vid]=tokens
    # Resolve child-skill references conservatively to all published child
    # versions. No matching version is silently substituted for a run snapshot.
    for _ in range(3):
        changed=False
        for vid,tokens in deps[env].items():
            expanded=set(tokens)
            for child in tokens&set(skills[env]):
                for cv in versions_by_skill[env].get(child,[]):
                    if cv['is_published']: expanded|=deps[env][cv['skill_version_id']]
            if expanded!=tokens: changed=True;deps[env][vid]=expanded
        if not changed: break
    trace_more={r['run_id']:r for r in d.get('Q23-general-trace-symbols',[])}
    for r in d['Q7-general-runs']:
        rid='general:'+r['run_id'];sid=r.get('skill_id');vid=r.get('skill_version_id')
        if sid: skill_runs[env][sid][rid]=r
        if vid in versions[env]: vs_runs[env][vid].add(rid)
        else: unattributed[env].append({'source':'general','run_id':r['run_id'],'reason':'version missing','recent':r['recent']})
        if r['recent']:
            tokens={t for row in [r,trace_more.get(r['run_id'],{})] for k,a in row.items() if k.endswith(('_tool_names','_symbols')) and isinstance(a,list) for t in a}
            for t in tokens: direct_runs[env][t].add(r['run_id'])
    for r in d['Q8-review-runs']:
        rid='review:'+r['run_id'];tokens={t for k,a in r.items() if k.endswith('_identity_tokens') for t in a}
        vids=tokens&set(versions[env]);sids=tokens&set(skills[env])
        if r.get('primary_skill_id'): sids.add(r['primary_skill_id'])
        sids|={versions[env][vid]['skill_id'] for vid in vids}
        for sid in sids: skill_runs[env][sid][rid]=r
        for vid in vids: vs_runs[env][vid].add(rid)
        if not vids: unattributed[env].append({'source':'review','run_id':r['run_id'],'reason':'no exact version identity' if sids else 'no known skill/version identity','recent':r['recent']})
    review_ids={r['run_id'] for r in d['Q8-review-runs']}
    for r in d['Q10-qc-runs']:
        if r.get('skill_id'): skill_qc[env][r['skill_id']]['qc:'+r['qc_run_id']]=r
        if r.get('skill_id') and r.get('review_run_id') not in review_ids: skill_runs[env][r['skill_id']]['qc:'+r['qc_run_id']]=r
    for r in d['Q9-sandbox-runs']:
        if r['skill_version_id'] in versions[env]: skill_sandbox[env][versions[env][r['skill_version_id']]['skill_id']][r['sandbox_run_id']]=r
    cutoff=normdate(d['clock'][0]['cutoff_at'])
    for index,r in enumerate(d.get('Q14-domain_tool_invocations',[])):
        if normdate(r['created_at'])>=cutoff:
            # Count invocation rows and distinct runtime run IDs, separately.
            pi_invocations[env][r['tool_name']].add(index)
            pi_tool_runs[env][r['tool_name']].add(r['run_id'])

def count_recent(runs): return sum(bool(r.get('recent')) for r in runs.values())
def last_time(runs):
    times=[r.get('started_at') or r.get('created_at') for r in runs.values()]
    times=[t for t in times if t]
    return max(times,key=normdate) if times else ''

skill_csv={}
for env,d in db.items():
    refs={r['skill_id']:r for r in d.get('Q24-chat-skill-references',[])}
    rows=[]
    for s in d['Q2-skills']:
        if not active(s) or excluded(s): continue
        sid=s['skill_id'];vs=versions_by_skill[env].get(sid,[])
        dep_union=set().union(*(deps[env][v['skill_version_id']] for v in vs)) if vs else set()
        exp_union=set().union(*(explicit_deps[env][v['skill_version_id']] for v in vs)) if vs else set()
        modes=sorted({str(v['runtime_mode']) for v in vs})
        combos=sorted({'/'.join(str(p) if p is not None else '<NULL>' for p in runtime_key(v,s)) for v in vs})
        name=s['skill_name']
        if sid=='platform-default-agent-chat': junk='system_substrate_needs_decision'
        elif name=='restricted published skill': junk='known_test_fixture_name'
        elif re.search(r'(?i)^(test[-_]|t-ppi-v2-|.*smoke|.*fixture|.*probe)|测试|冒烟|回归',name): junk='test_smoke_named'
        elif name.lower()=='chart qc': junk='generic_chart_qc_fixture_candidate' if s['status']=='draft' else 'generic_chart_qc_fixture_candidate_published'
        elif re.search(r'(?i)chart.?qc|病历质控',name): junk='retired_chart_qc_business_or_draft'
        else: junk='old_business_skill'
        row=dict(environment=env,skill_name=name,skill_id=sid,owner_user_id=s.get('owner_user_id') or '<NULL>',status=s['status'],runtime_modes=';'.join(modes),runtime_combinations=';'.join(combos),version_count=len(vs),published=bool(any(v['is_published'] for v in vs)),published_version_count=sum(bool(v['is_published']) for v in vs),last_run_time=last_time(skill_runs[env][sid]),runs_last_90d=count_recent(skill_runs[env][sid]),sandbox_runs_last_90d=count_recent(skill_sandbox[env][sid]),last_sandbox_time=last_time(skill_sandbox[env][sid]),qc_subruns_last_90d=count_recent(skill_qc[env][sid]),last_qc_time=last_time(skill_qc[env][sid]),classification=junk,proposal='archive_after_user_confirmation' if sid!='platform-default-agent-chat' else 'archive_listed_but_system_substrate_scope_needs_user_decision',chat_session_references=refs.get(sid,{}).get('references',0),active_chat_references_90d=refs.get(sid,{}).get('active_references_90d',0),capability_dependencies=sorted(t for t in dep_union if t in by_id),explicit_metadata_dependencies=sorted(t for t in exp_union if t in by_id),dependency_evidence=f'{env}:Q6/Q15/Q26/Q12/Q19; implicit baseline=skill_service.py:615,deep_agent_tool_runtime_service.py:2329; child published versions conservatively expanded',run_evidence=f'{env}:Q7/Q8/Q9/Q10; QC with known review parent not double-counted',unverified_dependencies='bundle-local scripts and frozen child-version pins not enumerated from DB-only metadata; implicit capability availability does not prove actual execution')
        rows.append(row)
    skill_csv[env]=rows
    csv(f'skills-{env}.csv',rows)

runtime_rows=[]
for env,d in db.items():
    groups=defaultdict(list)
    for vid,v in versions[env].items(): groups[runtime_key(v,skills[env].get(v['skill_id'],{}))].append(v)
    for key,vs in sorted(groups.items(),key=lambda p:tuple(str(x) for x in p[0])):
        mode,adapter,protocol,fmt=key
        live=[v for v in vs if active(skills[env].get(v['skill_id'],{'status':'missing'}))]
        remaining=[v for v in live if excluded(skills[env][v['skill_id']])]
        allrun_ids=set().union(*(vs_runs[env][v['skill_version_id']] for v in vs))
        recent_ids=set()
        for v in vs:
            for rid in vs_runs[env][v['skill_version_id']]:
                r=skill_runs[env][v['skill_id']].get(rid,{})
                if r.get('recent'): recent_ids.add(rid)
        effective=sorted({effective_adapter(v,skills[env].get(v['skill_id'],{})) for v in vs})
        if mode=='workflow': entry='backend/app/services/general_task_service.py:1785; '+('backend/app/services/general_workflow_v2_runtime.py:1' if fmt=='general_workflow_v2' else 'backend/app/services/general_workflow_runtime.py:1' if fmt=='general_workflow_v1' else 'backend/app/services/general_task_service.py:2705')
        elif any(a.startswith('clinical_') for a in effective): entry='backend/app/graph/workflow.py:70; backend/app/services/review_service.py:1720'
        elif mode=='deep_agent': entry='backend/app/services/general_task_service.py:1865; '+('backend/app/services/deep_agent_tool_runtime_service.py:2329' if protocol=='tool_runtime_v1' else 'backend/app/services/general_agent_runtime_service.py:1')
        else: entry='backend/app/services/general_task_service.py:3250'
        state='keep_temporarily_until_pi_skill_acceptance' if mode=='deep_agent' else 'keep_v2_implementation' if fmt=='general_workflow_v2' else 'retire_after_archive_and_replacement_validation'
        if adapter=='default_chat_agent': state='system_chat_substrate_needs_user_decision; Pi remains independently used'
        runtime_rows.append(dict(environment=env,record_kind='skill_version_combination',runtime_mode=mode,runtime_adapter=adapter if adapter is not None else '<NULL>',effective_adapters=effective,execution_protocol=protocol,workflow_format=fmt,versions_total=len(vs),versions_nonarchived=len(live),published_versions_total=sum(bool(v['is_published']) for v in vs),published_versions_nonarchived=sum(bool(v['is_published']) for v in live),distinct_skills_nonarchived=len({v['skill_id'] for v in live}),recent_runs_exact_version=len(recent_ids),all_runs_exact_version=len(allrun_ids),remaining_versions_after_proposed_archive=len(remaining),remaining_published_versions_after_archive=sum(bool(v['is_published']) for v in remaining),remaining_skill_ids_after_archive=sorted({v['skill_id'] for v in remaining}),no_remaining_skill_users_after_archive=not remaining,proposed_disposition=state,entry_point=entry,evidence=f'{env}:Q6/Q7/Q8; raw NULL retained, effective adapter inferred via skill_service.py:615',limitations='zero exact-version runs is not zero usage; unmapped clinical runs are reported separately; historic versions remain after reversible archive'))
    for r in d.get('Q18-pi-profiles',[]):
        runtime_rows.append(dict(environment=env,record_kind='independent_pi_profile',runtime_mode='pi_v1',runtime_adapter=r['runtime_profile'],execution_protocol='agent-runtime/v1',workflow_format='',versions_total=0,published_versions_total=0,recent_runs_exact_version=r['runs_90d'],all_runs_exact_version=r['runs'],remaining_versions_after_proposed_archive='N/A',no_remaining_skill_users_after_archive=False,proposed_disposition='keep; independent Chat runtime persists after skill archive',entry_point='backend/app/services/agent_runtime_chat_adapter.py:1; backend/app/services/agent_default_policy.py:65',evidence=f'{env}:Q18; binding state={r["state"]}',limitations='run binding state active/failed is not terminal answer success; not stored as skill runtime_mode'))
    for r in d.get('Q16-chat-runtime-counts',[]):
        runtime_rows.append(dict(environment=env,record_kind='chat_runtime_sessions',runtime_mode=r['runtime_kind'],runtime_adapter='chat',execution_protocol='unverified',recent_runs_exact_version='N/A',sessions=r['sessions'],sessions_active_90d=r['sessions_active_90d'],no_remaining_skill_users_after_archive=False,proposed_disposition='keep Pi; legacy path retirement requires explicit session migration' if r['runtime_kind']=='pi_v1' else 'retire old Chat path after migration, active historical sessions exist',entry_point='backend/app/services/agent_runtime_chat_adapter.py:1; backend/app/services/chat_service.py:1',evidence=f'{env}:Q16; lifecycle={r["runtime_lifecycle_state"]}',limitations='activity is last-message session activity, not successful run count'))
    for r in d.get('Q17-chat-source-contracts',[]):
        runtime_rows.append(dict(environment=env,record_kind='controlled_source_profile',runtime_mode='pi_v1',runtime_adapter=r['contract_version'],execution_protocol='agent-controlled-publication-contract/v1',sessions=r['sessions'],sessions_active_90d=r['sessions_active_90d'],no_remaining_skill_users_after_archive=False,proposed_disposition='needs user decision on old contract migration; do not delete',entry_point='backend/app/services/agent_controlled_excerpt_contract_service.py:243',evidence=f'{env}:Q17',limitations='skill archive does not change persisted session contract'))
    missing=[r for r in unattributed[env] if r['recent']]
    if missing: runtime_rows.append(dict(environment=env,record_kind='unattributed_recent_runs',runtime_mode='unverified',runtime_adapter='unverified',execution_protocol='unverified',recent_runs_exact_version=len(missing),proposed_disposition='cannot assign to a combination without exact snapshot identity',entry_point='backend/app/services/review_service.py:1720',evidence=f'{env}:Q7/Q8; see attribution-gaps.json',limitations='do not substitute latest skill version'))
declared={x['item_id'].split(':',1)[1] for x in base if x['catalog_id']=='runtime_declarations' and x['item_id'].startswith('adapter:')}
for env in db:
    observed={a for row in runtime_rows if row['environment']==env and row['record_kind']=='skill_version_combination' for a in row.get('effective_adapters',[])}
    for adapter in sorted(declared-observed):
        runtime_rows.append(dict(environment=env,record_kind='declared_adapter_without_versions',runtime_mode='unverified',runtime_adapter=adapter,execution_protocol='unverified',versions_total=0,published_versions_total=0,recent_runs_exact_version='unverified',remaining_versions_after_proposed_archive=0,no_remaining_skill_users_after_archive=True,proposed_disposition='retire clinical declaration per K' if adapter.startswith('clinical_') else 'needs user decision: declaration is not a proven dedicated runtime',entry_point='backend/app/services/skill_service.py:470; backend/app/schemas/skills.py:63',evidence=f'{env}:Q6; allowlist owner',limitations='not a fabricated Cartesian mode/adapter/protocol combination'))
csv('runtimes.csv',runtime_rows)
(OUT/'attribution-gaps.json').write_text(pack(unattributed))

# Test source anchors establish coverage assets, not that this task ran tests.
test_anchors=defaultdict(list)
known_ids={x['item_id'] for x in base if re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_-]{2,100}',x['item_id'])}
for path in sorted((ROOT/'backend/tests').rglob('test_*.py')):
    try: text=path.read_text()
    except UnicodeError: continue
    for i,line in enumerate(text.splitlines(),1):
        for quoted in re.findall(r'''["']([a-zA-Z_][a-zA-Z0-9_-]{2,100})["']''',line):
            if quoted in known_ids and len(test_anchors[quoted])<3: test_anchors[quoted].append(str(path.relative_to(ROOT))+':'+str(i))

def category(x):
    cid,i=x['catalog_id'],x['item_id'];low=i.lower()
    if i.startswith('input:') or i in ('start_input','start','ingest_case','ingest_prescription_record'): return '输入类型'
    if cid=='input_value_types': return '底线保证'
    if cid=='launch_surfaces': return '输出形式'
    if cid in ('policy_references','rag_dependencies','authoring_fixtures','runtime_declarations','llm_models','guardrail_contracts','source_contract_profiles') or i in ('validate_json_schema','bind_evidence','catalog_evaluate','catalog_evaluate_shadow','finalize_run','audit_persist','validate_pipeline_contracts','required_check_command_coverage','weak_llm_static_readiness','ecl_retirement'): return '底线保证'
    if cid in ('live_rules','qc_rule_library','facts_extensions','document_vocabulary') or i in ('search_skill_kb','search_knowledge_base','knowledge_retrieval','pre_retrieve_kb','retrieve_evidence','read_reference_file','ppi_bundle_local_assets'): return '知识'
    if cid in ('method_types','products','clinical_domain_profiles','repo_packages','repo_templates','db_packages','qc_checkers') or i in ('llm','run_reasoning_units','run_skill','skill','condition','strategy_review') or 'reason' in low or 'assess' in low: return '判断'
    if cid in ('external_adapters','external_interface_profiles','clinical_blueprints','output_contracts','frontend_navigation','capability_library','agent_catalog','agent_exposure') or i in ('output','end','generate_report','write_file','create_rich_artifact','update_rich_document_draft','persist_finding','persist_artifact','compile_chart_qc_report') or 'report' in low or 'artifact' in low: return '输出形式'
    if i in ('read_file','list_files','read_uploaded_file','read_case_context','document_source_quote','document_extract','grounded_structure_extract','list_skills','list_review_skills','request_skill_selection','web_search','web_fetch','read_external_data','external_action','parse_pdf','chunk_documents','chunk_and_index','build_document_sections','extract_patient_facts','extract_clinical_facts_v1','extract_chart_sections') or i.startswith('patient_record_'): return '材料获取'
    if cid=='external_operations': return '材料获取' if next(iter(x.get('assets',{}).values()),{}).get('effect')=='read' else '输出形式'
    return '计算'

def acceptance(x):
    cid,i=x['catalog_id'],x['item_id'];refs=test_anchors.get(i,[])
    status='unverified_real_data_acceptance';note='有实现不代表验收；本轮不运行测试、不调用模型。'
    records=[]
    if i.startswith('patient_record_') or i=='tool_output_budget':
        status='partial_real_data_offline_replay';records=['tasks/patient-record-platform/evidence/phase3-tool-output-budget/REPORT.md:1','tasks/patient-record-platform/evidence/phase3-tool-output-budget/REPORT.md:19']
        note='历史三例只读回放，119 条响应预算内；全绿和真实模型试跑 NOT READY；只证事实/出处，不证临床判断。'
    elif i in ('task_create','task_update','task_list','task_get','list_skills','run_skill'):
        status='historical_real_model_smoke';records=['tasks/default-agent-chat-phase-1d-smoke-results-2026-06-25.md:27'];note='历史普通任务/ECL 子 skill smoke；不证明全部业务组合；本轮未复跑。'
    elif i in ('search_skill_kb','evidence_token'):
        status='historical_synthetic_document_real_kb_smoke';records=['docs/skill-authoring/ledger.yaml:10','docs/skill-authoring/CAPABILITIES.md:131'];note='历史 synthetic 文档的真 KB/token smoke；不证医学正确、真实病历或全局默认资格。'
    elif i in ('authoring.draft.get','authoring.draft.revise','effect_probe.increment'):
        status='historical_contract_tests_not_business_acceptance';records=['tasks/pi-agent-runtime-v1-phase5-validation-2026-08-15.json:16'];note='旧 experimental slice 测试计数；不证当前可供院内用户使用。'
    elif cid=='live_rules':
        status='published_metadata_only';note='Q3/Q4 发布/签署/等级只是资产元数据，非真实患者验收；缺药师标注不能宣称临床准确。'
    elif cid in ('policy_references','rag_dependencies','authoring_fixtures','frontend_navigation','llm_models'):
        status='support_registry_not_business_acceptance';note='支撑/导航/审计目录；不把资源登记和健康状态当业务验收。'
    elif refs: status='test_source_present_not_executed';note='只证明存在相关测试文本；未执行，未核查每条断言，更不是真实数据验收。'
    if cid=='authoring_checkpoint':
        definition=x.get('definition',{});note+=' checkpoint='+str(definition.get('status'))+'; historical only.'
    return status,records,refs,note

shared_material={'parse_pdf':'共享文档解析（document_parse_orchestrator_service）','chunk_documents':'共享文档切块/检索投影','chunk_and_index':'共享文档切块/检索投影','build_document_sections':'共享文档结构（document_parsed_content_service）','retrieve_evidence':'知识/search_skill_kb','pre_retrieve_kb':'知识/search_skill_kb','generate_report':'输出/通用 artifact 与报告契约','bind_evidence':'底线保证/按实际 runtime 的来源校验','audit_persist':'底线保证/通用宿主审计','finalize_run':'底线保证/CompletionReceipt'}
def verdict(x):
    cid,i=x['catalog_id'],x['item_id'];assets=x.get('assets',{})
    if cid in ('workflow_v1_general','workflow_v1_legacy','legacy_chat_tools'): return 'retire','','E/K/N：旧 workflow 两格式与旧 Chat 路径已明确淘汰，重用工具实现转移到共享 owner。','decided_retirement'
    if cid=='input_value_types':
        if i in ('input:text','input:number'): return 'merge','runtime_authoring/'+i,'同一基础入参类型多处登记；实际约束仍以所选 runtime schema 为准。','not_retired'
        return 'keep','','文件与类型边界是现行 V2/通用文件能力；连线值类型是系统校验契约，不能作为新模型工具。','not_retired'
    if cid=='launch_surfaces':
        if i in ('surface:review_detail','surface:table_batch_report'): return 'merge','输出/通用报告结果 surface','K 解除临床固定报告格式；保留可审计报告/表格展示，但不沿用旧审方格式作平台契约。','clinical_format_binding_retired'
        return 'keep','','启动/结果契约与 runtime_mode 分层；保留 job/chat/workspace 通用入口与宿主完成检查。','not_retired_product_contract'
    if cid in ('qc_rule_library','qc_checkers','clinical_blueprints','clinical_domain_profiles','facts_extensions','authoring_presets'):
        return 'retire','','K：临床 graph、chart/QC 及病例事实轨退役；这些是旧轨专用资产。','decided_retirement'
    if cid in ('clinical_steps','pipeline_contracts','clinical_graph_nodes'):
        if i in shared_material: return 'merge',shared_material[i],'K 保留解析/检索/工具，退休临床包装；统一职责而不继续登记旧 graph 节点。','wrapper_retired_primitive_retained'
        return 'retire','','K：旧病例/质控/审方 graph 节点退休；新病历工具与事实存储使用不同身份、权限和出处契约。','decided_retirement'
    if cid=='method_types': return 'retire','','旧临床专用 method 类型登记随旧 skill 作废；专业内容改为普通 skill 内容，临床类型不再决定运行轨。','decided_retirement'
    if cid=='products':
        if i=='chart_qc_case_review' or x.get('definition',{}).get('runtime_adapter') in ('clinical_table_batch','clinical_prescription_json'): return 'retire','','K/G：质控/PPI 固定引擎产品已明令淘汰。','decided_retirement'
        return 'merge','N-6 业务卡片 + 需求卡','产品意图可复用，临床 adapter 固定接线退休；不是保留旧 runtime。','old_clinical_adapter_retired'
    if cid=='runtime_declarations':
        v=i.split(':',1)[1]
        if v in ('consult','research','compliance','tool_runtime'): return 'needs_user_decision','','有 allowlist，未找到独立专用 dispatcher 或库存；不得把名义 adapter 宣称为真实能力。','declaration_not_proven'
        if v=='deep_agent' or v=='tool_runtime_v1': return 'keep','','E/N：deep_agent 暂留承载新点评；工具协议保留至 Pi 运行 skill 验收，工具迁移不重做。','temporarily_kept'
        if v=='default_chat_agent': return 'needs_user_decision','','隐藏 Chat substrate 与 Pi 合成元数据相关；旧 skill 归档不代表 Pi 工具轨无人使用。','system_substrate'
        if v=='workflow': return 'keep','','K/E：workflow V2 保留；具体 V1 format 在 runtimes.csv 另退役。','keep_v2_only'
        return 'retire','','E/K：Python default/code_block 循环、临床 adapter 退休；删除等新轨验证且旧资产归档后。','decided_retirement'
    if cid=='tool_runtime':
        if i=='read_case_context': return 'retire','','K 明确淘汰 read_case_context。','decided_retirement'
        return 'keep','','K/N：工具/沙箱保留并接网关；同 schema/executor 多投影不是重复实现，循环退役不连带删工具。','not_retired_tool'
    if cid=='runtime_authoring':
        if i.startswith('input:'): return 'keep','','创建入参沿用可证明类型；归入输入积木；encounter 单个固定版本限制以现行 owner 为准。','not_retired'
        return 'merge','tool_runtime/'+i,'已有工具 owner；runtime_authoring 是投影，合入统一目录后仍按实时权限/前提筛选。','not_retired_projection'
    if cid=='gateway':
        if i in ('effect_probe.increment','authoring.draft.get','authoring.draft.revise'): return 'needs_user_decision','','仅测试/experimental authoring gate；是否继续保留实验由产品范围决定，真实院内验收未验证。','experimental_not_business_capability'
        if i=='document_source_quote': return 'keep','','Pi 活跃真实使用；受控读取、解释与复核不能退化为无出处自由文本。','not_retired'
        return 'merge','tool_runtime/'+i,'此处只加 Node/Python transport 元数据，执行器复用 tool_runtime；合目录不删除网关安全契约。','not_retired_projection'
    if cid=='prompt_runtime_tools':
        if i in ('search_skill_kb','read_external_data','write_external_data'): return 'merge','tool_runtime/'+i,'旧 prompt loop 用同职责工具；统一目录并保留 host executor/权限。','loop_retired_tool_retained'
        return 'merge','共享 Python 网关工具/'+i,'E/K 明确保留参考表、上传文件和脚本能力并接网关；Pi 尚未证明这几个工具全部接入，缺口不能被目录掩盖。','loop_retired_tool_retained'
    if cid=='source_contract_profiles':
        if i.endswith('/v14'): return 'keep','','Q17：中间机 8 个近 90 天会话仍绑定 v14；独立于旧 skill。','persisted_live_contract'
        return 'needs_user_decision','','旧 v1-v24 policy 有不同安全/恢复语义，Q17 无其他持久化用户；是否保留历史重放/兼容需决定，不能仅按版本号合并。','compatibility_lifetime_unresolved'
    if cid=='external_operations': return 'retire','','Q5：本机仅停用连接下的样例操作，中间机零库存；这是测试实例，保留外部统一执行能力。','fixture_instance'
    if cid in ('external_adapters','external_interface_profiles'):
        if ('clinical' in i or 'chart_qc' in i or 'case_review' in i): return 'merge','异步对外调用/通用 skill 结果契约','K 对外异步接口保留但解除审方结果格式绑定；退休临床包装，不退休对外调用。','clinical_format_binding_retired'
        return 'keep','','K：对外异步接口保留；按独立输入/文件/结果契约校验。','not_retired'
    if cid=='live_rules':
        qc=any('chart' in str(a.get('capability_type','')).lower() or '质控' in str(a.get('collection_name','')) for a in assets.values())
        if qc: return 'retire','','K：QC 规则资产随病历质控退休；published 不是继续留用理由。','decided_retirement'
        return 'merge','知识/可追溯规则参考资产','PPI 专业内容可作普通 skill 知识，固定 PPI 引擎退休；重新核查来源/时效与药师标注后才用作判断依据。','clinical_engine_retired_content_candidate'
    if cid=='document_vocabulary': return 'merge','知识/文书识别参考词表','K 唯一明确允许 chart_parser 词表作为参考素材；不保留旧 chart parser 引擎。','reference_only'
    if cid in ('repo_packages','repo_templates','db_packages'):
        low=(i+' '+x['label']).lower()
        if cid=='db_packages' and any(a.get('materialized_skill_id') in skills[env] and excluded(skills[env][a['materialized_skill_id']]) for env,a in assets.items()):
            return 'keep','','N-10 新建住院用药合理性点评是明确例外；其 materialized 包与 skill 均不归档，deep_agent 暂留。','new_skill_exception'
        if 'chart' in low or 'bingli' in low or 'zhikong' in low: return 'retire','','旧 QC 包/模板参考随 K 退休；历史文件可保留审计，不是可用业务能力。','decided_retirement'
        if cid=='db_packages': return 'retire','','旧 materialized skill 全部在 N-10 归档候选中；包是旧资产实例，不代表要删除其中共享工具实现。','old_skill_asset'
        return 'merge','N-6 业务样板/专业参考内容','旧 skill 包不继续发布；仅复用经重新验收的专业内容或 sandbox 示例。','old_asset_new_template_candidate'
    if cid=='authoring_checkpoint':
        d=x.get('definition',{})
        if d.get('status') in ('future_needed','out_of_scope'): return 'retire','','历史 wish/out_of_scope 项不是实现能力，不进入统一可用清单；不会据此删运行代码。','not_implemented_or_non_goal'
        target='底线保证/'+i if category(x)=='底线保证' else '共享 owner/'+i
        if i=='read_case_context' or i=='chart_qc_authoring_contract': return 'retire','','K 明确旧病例上下文/质控退休。','decided_retirement'
        return 'merge',target,'开发侧 checkpoint 不是真相源；owner 与验收应进入自动生成目录，历史 prose 不继续镜像库存。','snapshot_only'
    if cid=='frontend_navigation' and i in ('agent_admin.chart','agent_admin.chart_detail','agents.skill_case'):
        return 'retire','','K：旧病例/Chart 工作台入口随专用轨退休；导航 registry 本职保留，不意味着旧入口保留。','decided_retirement'
    if cid in ('frontend_navigation','policy_references','rag_dependencies','authoring_fixtures','llm_models'):
        return 'keep','','这是导航/权限审计/依赖安全/测试或模型路由支撑，保留其本职；不暴露为业务积木，不能用一份业务清单替代真实 ACL。','support_registry_not_user_capability'
    if cid=='guardrail_contracts':
        if i=='ecl': return 'needs_user_decision','','历史 ECL 保留矩阵不足以证明 Pi 迁移后逐项安全等价；只能逐风险复核，不能全局移除。','guardrail_migration_unproven'
        return 'keep','','N 系统强制层及核心证据/权限边界；各 gate 输入、失败和生命周期不同，保留现行 owner 待统一目录登记。','mandatory_guardrail'
    if cid=='output_contracts': return 'keep','','现行格式/宿主验证白名单，可补真实交付验收；基础文件有效不代表结构化/临床完成，family verifier 空必须保持 fail closed。','mandatory_output_boundary'
    if cid=='workflow_v2': return 'keep','','K/E 明确保留唯一 workflow V2，节点组合/批量能力有独立职责；与工具共用底层素材，不能把节点视作又一套 loop。','keep_v2'
    return 'needs_user_decision','','没有足够证据同时满足四条，先不判留删。','unverified'

cap_rows=[]
for x in base:
    cid,i=x['catalog_id'],x['item_id'];verdict_,target,why,retirement=verdict(x)
    status,records,tests,accept_note=acceptance(x)
    # Literal same ID is an overlap signal, never proof of identical I/O or safety.
    overlap=[c['catalog_id']+'/'+i for c in by_id[i] if c['catalog_id']!=cid]
    row=dict(catalog_id=cid,item_id=i,label=x['label'],category=category(x),owner=x['owner'],catalog_consumer=catmap[cid]['consumers'],proposed_verdict=verdict_,merge_target=target,reason=why,overlap_items=overlap,overlap_evidence='same stable identifier across owner catalogs; same ID does not prove semantic equivalence',acceptance_status=status,acceptance_records=records,test_source_anchors=tests,acceptance_limits=accept_note,retirement_status=retirement,decision_evidence=[N,K,E],criterion_2_category_and_nonduplication='七类='+category(x)+'; '+('登记/包装重叠见 overlap_items 和 merge_target' if overlap or target else '独立职责按 owner'),criterion_3_acceptance='已有历史范围或代码测试来源可核；完整真实数据验收未证明时必须补验收；详情见 acceptance_*',criterion_4_retirement='按 retirement_status 区分已退休包装/暂留循环/可复用工具；删除未授权',asset_environment_status=x.get('assets',{}),evidence_status='code_and_metadata_verified; verdict_is_proposal',usage_limitations='exact string dependency/trace lower bounds plus separately labelled baseline inferences; no observed trace never proves never used')
    for env,d in db.items():
        dependent={v['skill_id'] for vid,v in versions[env].items() if i in deps[env][vid] and active(skills[env].get(v['skill_id'],{'status':'missing'}))}
        published={v['skill_id'] for vid,v in versions[env].items() if i in deps[env][vid] and v['is_published'] and active(skills[env].get(v['skill_id'],{'status':'missing'}))}
        explicit_pub={v['skill_id'] for vid,v in versions[env].items() if i in explicit_deps[env][vid] and v['is_published'] and active(skills[env].get(v['skill_id'],{'status':'missing'}))}
        sr={rid:r for sid in dependent for rid,r in skill_runs[env][sid].items() if r.get('recent')}
        observed=direct_runs[env].get(i,set())|pi_tool_runs[env].get(i,set())
        row['dependent_nonarchived_skills_'+env]=len(dependent)
        row['published_dependent_skills_'+env]=len(published)
        row['explicit_published_dependency_lower_bound_'+env]=len(explicit_pub)
        row['runs90_dependent_skills_'+env]=len(sr)
        row['runs90_with_trace_or_invocation_symbol_'+env]=len(observed)
        row['pi_invocations90_'+env]=len(pi_invocations[env].get(i,set()))
        row['chat_tool_calls90_'+env]=sum(r['calls90'] for r in d.get('Q28-chat-all-tool-counts',[]) if r['tool_name']==i)
        row['chat_tool_sessions90_'+env]=sum(r['sessions90'] for r in d.get('Q28-chat-all-tool-counts',[]) if r['tool_name']==i)
        row['unattributed_clinical_runs90_'+env]=sum(r['recent'] and r['source']=='review' for r in unattributed[env])
        row['usage_evidence_'+env]=f'{env}:Q6/Q15/Q26 versions; Q7/Q8 run identities; Q14 invocation metadata; Q23 trace symbols; Q28 chat tool aggregates; Q12/Q19 bindings; direct calls are not acceptance'
        if cid=='llm_models':
            modelid=i.removeprefix('model:') if i.startswith('model:') else None
            task=x['label'] if i.startswith('route:') else None
            row['model_attempts90_'+env]=sum(r['attempts_90d'] for r in d['Q22-model-task-usage'] if (modelid is not None and r['model_id']==modelid) or (task is not None and r['task_name']==task))
            row['published_dependent_skills_'+env]='unverified_task_routing_is_not_pinned_skill_dependency'
        if cid=='source_contract_profiles':
            row['sessions90_'+env]=sum(r['sessions_active_90d'] for r in d['Q17-chat-source-contracts'] if r['contract_version']==i)
    row['criterion_1_usage']=f'published/local={row["published_dependent_skills_local"]}; middle={row["published_dependent_skills_middle"]}; linked runs90={row["runs90_dependent_skills_local"]}/{row["runs90_dependent_skills_middle"]}; observed symbol runs90={row["runs90_with_trace_or_invocation_symbol_local"]}/{row["runs90_with_trace_or_invocation_symbol_middle"]}; unmapped reviews90={row["unattributed_clinical_runs90_local"]}/{row["unattributed_clinical_runs90_middle"]} (not assigned)'
    if cid in ('frontend_navigation','policy_references','rag_dependencies','authoring_fixtures','llm_models'): row['criterion_1_usage']+='; 支撑登记本职使用不以 skill 运行量衡量'
    cap_rows.append(row)
csv('capabilities.csv',cap_rows)
catalog_rows=[]
for c in cats:
    row=dict(c)
    own=[x for x in cap_rows if x['catalog_id']==c['catalog_id']]
    row['item_count']=len(c.get('item_ids',[])) if c['kind']=='subcatalog' else len(own)
    if c['catalog_id'] in ('capability_library','workflow_resources','agent_catalog','agent_exposure'):
        row['item_inventory']='skills-local.csv / skills-middle.csv; only raw global metadata inventoried, per-actor exposed subset unverified'
        row['population_upper_bound_local']=len(skill_csv['local'])
        row['population_upper_bound_middle']=len(skill_csv['middle'])
    catalog_rows.append(row)
csv('catalogs.csv',catalog_rows)

def escape(v): return str(v if v is not None else '').replace('|','\\|').replace('\n',' ')
def table(headers,rows):
    return '| '+' | '.join(headers)+' |\n|'+'|'.join(['---']*len(headers))+'|\n'+'\n'.join('| '+' | '.join(escape(v) for v in row)+' |' for row in rows)+'\n'
def linkowner(owner):
    f,line=owner.rsplit(':',1)
    return f'[{owner}](../../../{f}#L{line})'
counts=Counter(x['proposed_verdict'] for x in cap_rows)
summaries={}
for env in db:
    rows=skill_csv[env]
    summaries[env]=dict(total_db_skills=len(db[env]['Q2-skills']),already_archived=sum(not active(s) for s in db[env]['Q2-skills']),excluded_new_skill=sum(active(s) and excluded(s) for s in db[env]['Q2-skills']),archive_candidates=len(rows),system_substrate_pending=sum(r['classification']=='system_substrate_needs_decision' for r in rows),published_candidates=sum(r['published'] for r in rows),recent_active_candidates=sum(r['runs_last_90d']>0 for r in rows),classification=dict(Counter(r['classification'] for r in rows)))
need=[x for x in cap_rows if x['proposed_verdict']=='needs_user_decision']
summary=dict(catalogs=len(cats),top_level_catalogs=sum(c['kind']!='subcatalog' for c in cats),tool_subcatalogs=sum(c['kind']=='subcatalog' for c in cats),capability_rows=len(cap_rows),verdict_counts=dict(counts),old_skills=summaries,middle_read_succeeded=not db['middle']['errors'],db_errors={e:d['errors'] for e,d in db.items()},runtime_rows=len(runtime_rows),needs_decision_rows=[{'catalog':x['catalog_id'],'id':x['item_id']} for x in need])
(OUT/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))

md=[]
md.append('# 线 2：平台能力、旧 Skill 与旧运行方式只读盘点\n')
md.append(f'平台现在同时有 **{len(cats)} 个目录/注册表（{sum(c["kind"]!="subcatalog" for c in cats)} 个主目录或资产/支撑视图，{sum(c["kind"]=="subcatalog" for c in cats)} 个工具子目录）**。它们并不都是独立能力：工具清单回答“能执行什么”，业务产品清单回答“怎么创建”，能力库和 Agent 页面展示同一批 skill，导航清单只负责入口与权限提示。真正的问题是这些视图没有统一的能力身份、证据范围和验收门槛，而不是所有清单都需要被删除。\n')
md.append(f'本次对 **{len(cap_rows)} 个带目录身份的能力/规则/支撑资产条目**提出建议：**保留 {counts["keep"]}、合并 {counts["merge"]}、淘汰 {counts["retire"]}、待用户决定 {counts["needs_user_decision"]}**。数量包含同一实现的不同目录投影，也包含逐条规则和支撑登记；不是这么多个独立执行器。动态 skill 资产另列在两张 skills CSV，避免把归档数重复计入能力结论。\n')
md.append(f'按已经确认的 N-10，建议归档旧 skill：**本机 {summaries["local"]["archive_candidates"]} 个，中间机 {summaries["middle"]["archive_candidates"]} 个**。每端包含 1 个隐藏系统 `Default Agent Chat`，单独标为“系统底座范围待确认”；普通旧资产分别为 {summaries["local"]["archive_candidates"]-1}/{summaries["middle"]["archive_candidates"]-1} 个。本机新建的住院用药合理性点评按指定 ID/同名后续版本排除（当前 1 个）；中间机未查到同名新 skill。**未执行归档。**\n')
md.append('中间机数据库读取成功。两端都在连接上开启 `default_transaction_read_only=on`，远端只经数据库容器 psql 的 `SET ...; SELECT ...` 读取。没有模型调用、测试运行、应用启动/重启、数据库写入、提交或对其他 worktree 的写入。所有新增文件在本目录；不含患者正文、患者事实、病历 ID、工具参数/结果、聊天正文、URL/认证配置或凭据。\n')
md.append('归档后，旧 workflow V1、临床专用轨、Python default/code_block 轨在 **skill 版本依赖**层面将归零；**deep_agent 不能删**，新点评仍用它。workflow V2 无旧 skill 使用并不意味着该引擎淘汰，它是已确认保留的目标。Pi 与旧 Chat 的会话/网关使用独立于 skill 库存，不能据版本数归零宣布运行轨无人用。\n')
md.append('## 本次范围与证据口径\n')
md.append('- 代码：分支 `docs/platform-capability-catalog`，HEAD `e088604bcdc74efca48f5c3af062bc74de958b04`；相对 `3d685f57a` 仅决策文件增加 16 行，生产代码一致。中间机部署代码版本本轮未查询，不把本仓 owner 当作远端已部署能力证明。\n- 冻结目标：形成可确认的目录、能力裁决、两端旧 skill 归档清单及归档后的 runtime 使用边界；只提出建议。完成条件是所有指定 CSV/MD、目录条目覆盖、SQL/owner 可回查及未归因缺口显式呈现。\n- 原因链：多套 owner 定义与多套页面投影 → 创建、校验、运行读取不同清单 → 同名职责容易被误当为等价能力；N 要求统一身份与验收，不要求删除不同 runtime 的安全验证器。\n- 读取顺序：决策 N/E/G/K；SKILL_CAPABILITY_SOURCES、CAPABILITIES、RUNTIME_FILES、ledger；代码 owner；实时两端库。历史 checkpoint 仅是线索。\n')
md.append(table(['环境','数据库时间（查询起点）','90 天起点','只读','库存/版本'],[(e,db[e]['clock'][0]['snapshot_at'],db[e]['clock'][0]['cutoff_at'],db[e]['clock'][0]['read_only'],f'{len(db[e]["Q2-skills"])}/{len(db[e]["Q6-versions"])}') for e in db]))
md.append('各 SELECT 是独立只读事务，取样从 15:40 至 16:12（Asia/Shanghai），不是跨机一致性快照。收尾 Q29 复查两端 skill/版本总数均未变化，且只读设置仍为 on。90 天按各数据库 `current_timestamp - interval \'90 days\'`。`queries.json` 保存完整只读 SQL，`metadata-*.json` 只保留安全元数据；Q 标签在 CSV 中引用。历史失败的过长命令已改为单一 CTE 后补读成功，最终两端没有未解决查询错误。\n')
md.append('运行统计：`runs_last_90d` 计 general/review 主运行，以及找不到已知 review 父运行的独立 QC 运行；QC 子运行不重复加到父运行。sandbox 试跑单列。技能最后主运行、最后 QC、最后 sandbox 分别列出。已删/不在 skills 表的身份与缺精确版本的 review 不替换成“最新版本”。\n')
md.append('能力使用统计有两层：`runs90_dependent_skills_*` 是依赖/默认工具集所覆盖 skill 的运行量，**不能证明该工具实际被调**；`runs90_with_trace_or_invocation_symbol_*` 是 trace 字符串或独立网关 invocation 所见的 distinct run，下发/出现也不等于工具成功、来源已阅读或临床验收。`explicit_published_dependency_lower_bound_*` 仅精确 metadata 字符串；广义 `published_dependent_skills_*` 另含 adapter 默认集、KB/参考表绑定和 conservative child expansion。没有 schema/执行器依赖不能凭 prompt 猜。\n')
md.append('本机 102 条近 90 天 clinical review（78 条 authoring_dryrun、24 条 production_review）没有可归因的已知 skill/version 身份：它们保留在 attribution-gaps.json，不记成某节点的 102 次成功，也不把该节点的精确 0 次说成无人使用。中间机近 90 天 review=0、QC 子运行=0，通用主运行=11；本机通用主运行=10（其中新点评两次失败也在总表）。\n')
md.append('## 目录全景\n')
md.append('计数单位是“有独立 owner/投影函数或文件资产边界的逻辑目录”，不按 API 别名、同页组件、查询过滤选项再增加目录。10 个工具 builder 子目录明确纳入总数；它们的 27 个工具在 tool_runtime 中去重。Rule collection 是容器，rule 是内容，分别统计；药名/病种词条属于资料内容，未把每个药名算为平台能力。\n')
md.append(table(['目录 ID / 名称','数量/类型','owner','谁读取','重叠/边界'],[(c['catalog_id']+' / '+c['name'],str(c['item_count'])+' / '+c['kind'],linkowner(c['owner']),c['consumers'],c['overlap']) for c in catalog_rows]))
md.append('能力矩阵 `/skill-platform/capabilities` 读取 product registry，临床目录 `/skills/capability-catalog` 同页加 runtime 输入与工具投影，类型页读取 method registry，Agent exposure 读 skill/profile/ACL。它们是多视图，不能当四套新执行能力。依据：frontend/src/lib/product-capability-registry.json:954,990；frontend/src/app/(admin)/skills/capability-catalog/page.tsx:4,30；agent_catalog_service.py:141；agent_exposure_service.py:107。资源目录与 Agent/能力库的每用户可见数还依赖权限、flag、安装和 readiness；本次未模拟具体用户调用这些 API，**仅给全库上界，未声称所有库存都可见/可运行**。\n')
md.append('工具接线缺口：Pi `agent_default_tool_spec_service.py:401` 共用沙箱、台账、编排、网络、富产物与 KB；其当前稳定集没有 `query_data_table/read_uploaded_file/read_reference_file/run_script`，也没有自动把六个病历工具并入该 profile。这些工具在 Python owner 中存在不代表 Pi skill 已接线（E 节迁移待验）。\n')
md.append('## 四条裁决标准与验收边界\n')
md.append('1. 谁还在用：两端发布版本依赖、90 天运行、Pi invocation、会话契约分别列出；零观察值是测量下界，不是“从未使用”。\n2. 能否归入七类、是否重复：每条有唯一主分类；同名、同职责和同执行器分开判断。合并只统一目录身份或包装；不会擅自合并不同 ACL/证据语义。\n3. 有/能补验收：现有真实数据回放、合成资料真 KB smoke、历史模型 smoke、仅测试源码/仅发布元数据分别标识。**本轮未复跑验收**。完整 N-1 所需“四段大白话、I/O、证据边界、真实数据验收、目录与代码一致测试”还不是现状，登记不代表已达标。\n4. 淘汰名单：E/G/K/N 明确的旧临床轨、QC、PPI 固定引擎、workflow V1、read_case_context 不能因为有用户或测试而反转保留；deep_agent 暂留；其工具保留。\n')
md.append('验收证据的关键限制：phase3-tool-output-budget/REPORT.md:1,19 仅证明三例只读回放与 119 条分页响应在预算内，报告自己声明真实模型/完整全绿 NOT READY；不能推出临床点评准确。ledger.yaml:10 与 CAPABILITIES.md 的 KB/token smoke 使用合成资料；不能替代病历或临床验收。Q3/Q4 的 published/signed/evidence_grade 不等于独立临床通过。所有 capability 的四条逐项证据见 capabilities.csv；下表不省略任何条目。\n')
md.append(table(['目录/条目','七类','建议 → 目标','理由 / retirement','owner / 验收'],[(r['catalog_id']+'/'+r['item_id'],r['category'],r['proposed_verdict']+(' → '+r['merge_target'] if r['merge_target'] else ''),r['reason'],r['owner']+'; '+r['acceptance_status']+'; L/M已发布依赖='+str(r['published_dependent_skills_local'])+'/'+str(r['published_dependent_skills_middle'])) for r in cap_rows]))
md.append('## 真正需要用户决定的项\n')
md.append('- 隐藏系统底座 `platform-default-agent-chat`（两端各 1）：N-10 字面上进入归档候选；是否把它视为“旧业务 skill”一起归档，还是保留到系统底座迁移单独确认。Pi 合成版本与 profile 不依赖此数据库行作为唯一事实源（agent_default_policy.py:65），本轮不能声称归档没有界面/权限影响。\n- 资料阅读的历史 contract：v14 仍由中间机 8 个近期会话使用，应保留；其余 23 个 policy 版本，是否继续承担历史会话重放/兼容，或在迁移验收后收敛。不能仅因 v24 较新而认定替换等价。\n- 四个名义 adapter `tool_runtime/consult/research/compliance`：允许声明，但无版本用户且专用 dispatcher 未证明；决定是否移出可用目录，而不是猜它们实现了业务。\n- 三个实验网关工具 `effect_probe.increment/authoring.draft.get/authoring.draft.revise`：明确是 test-only/experimental，是否留作开发支撑。不能给院内创建助手推荐。\n- ECL：Pi 迁移后是否逐项替换 convergence 风险检查，须按风险等价与真实 skill 验收决定；本轮不批准全局移除（docs/skill-authoring/ECL_RETIREMENT_MATRIX.md）。\n')
md.append(table(['待决定条目','缺的证据/决定'],[(r['catalog_id']+'/'+r['item_id'],r['reason']) for r in need]))
md.append('## 旧 Skill 归档候选（尚未归档）\n')
md.append(table(['环境','总库存','已归档','新点评排除','本次归档候选','候选已有发布版本','候选近90天主运行>0','系统底座待定'],[(e,*[summaries[e][k] for k in ('total_db_skills','already_archived','excluded_new_skill','archive_candidates','published_candidates','recent_active_candidates','system_substrate_pending')]) for e in db]))
md.append('名称重复按 skill_id 分别列出，不去重。不按名字把所有 Chart QC 断言为垃圾：`test-*` 和 `restricted published skill` 是测试特征（后者在 backend/tests/unit/test_publish_restricted_orthogonal_to_status.py:49 有明确 fixture）；大量通用 `Chart QC/chart qc` 分别标为“疑似 fixture draft/published”，名称与重复只能证明可疑，不能证明创建者动机。真正旧质控业务另外标记，仍按 N/K 提议归档。\n')
for env,label in [('local','本机'),('middle','中间机')]:
    md.append(f'### {label}完整候选表\n')
    md.append('发布、runtime 与依赖覆盖该 skill 全部历史版本；当前发布者看的是 is_published 版本，不把 skill.status 替代版本发布状态。last_run 为主运行，历史 sandbox/QC 的最后时间另见 CSV；`—` 表示未查到可归因主运行，不表示从未使用。每条完整依赖和证据在对应 skills CSV。\n')
    md.append(table(['名称','skill_id','owner','runtime modes','已发布/版本数','最后主运行','90天主/试跑/QC子','分类','依赖'],[(r['skill_name'],r['skill_id'],r['owner_user_id'],r['runtime_modes'],str(r['published'])+'/'+str(r['version_count']),r['last_run_time'] or '—',f'{r["runs_last_90d"]}/{r["sandbox_runs_last_90d"]}/{r["qc_subruns_last_90d"]}',r['classification'],('; '.join(r['capability_dependencies'][:8])+f'; 全部{len(r["capability_dependencies"])}项见skills-{env}.csv') if len(r['capability_dependencies'])>8 else '; '.join(r['capability_dependencies'])) for r in skill_csv[env]]))
md.append('## 旧 runtime：归档后谁还在使用\n')
md.append('以下按数据库原始 mode/adapter/protocol/format 分组，保留 `<NULL>`；effective_adapters 列依据 skill_service.py:615 推导，不篡改原始库存。`default/<NULL>` 可能同时落在 clinical_case 和 prompt，不能都当成同一引擎。归档只使活跃业务引用减少，历史版本和报告不会被删除。Pi profile、Chat session 与受控 source contract 不伪装成 skill_versions 的 mode。完整值在 runtimes.csv。\n')
md.append(table(['环境/种类','mode / adapter / protocol / format','总/发布版本','90天精确版本run 或 active session','归档后剩余版本','建议/入口'],[(r['environment']+'/'+r['record_kind'],' / '.join(str(r.get(k,'')) for k in ('runtime_mode','runtime_adapter','execution_protocol','workflow_format')),str(r.get('versions_total','—'))+'/'+str(r.get('published_versions_total','—')),str(r.get('recent_runs_exact_version',r.get('sessions_active_90d','—'))),str(r.get('remaining_versions_after_proposed_archive','—')),r['proposed_disposition']+'; '+r['entry_point']) for r in runtime_rows]))
md.append('“没有剩余 skill 用户”只是归档方案下的当前库存计算；不能据此执行代码删除。保持 deep_agent 直到 Pi 跑现有带脚本 skill、事实/来源/产物/恢复等同等验收通过；保留 workflow V2、共享工具、解析/存储/检索/知识、强制权限与证据 guardrail。旧 clinical/graph/PPI 与 V1 有明确退休方向，但本机 102 条缺归因 review（78 条 authoring_dryrun、24 条 production_review） 不能分配到某个 adapter。旧 Chat 仍有最近活跃历史 session（本机 3、中间机 61），是否迁移/何时关闭需独立门禁。\n')
md.append('## Now / Later / Not needed\n')
md.append('- **Now（本轮已完成）**：只读库存、源/依赖/运行分层、逐项建议、归档确认表、runtime 剩余引用；所有建议可回查 owner 和 SQL。\n- **Later（另行确认后）**：实际归档；目录统一的设计与创建卡片；真实验收补齐；Pi 运行 skill 对照；旧 session/contract 迁移；第五阶段删除。\n- **Not needed（本轮）**：新服务、数据库改动、模型/部署策略变更、大型 benchmark、模型调用、实现任何能力或把未实现 wish 登为可用能力。\n')
md.append('**READY：本轮只读库存与待确认建议已交付。** 这不是统一目录发布批准、临床准确验收，也不是归档/删除授权。\n')
(OUT/'INVENTORY.md').write_text('\n'.join(md))
print(json.dumps(summary,ensure_ascii=False,indent=2))
