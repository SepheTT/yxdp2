"""Read-only metadata collector. Never import application configuration or read secrets.

All files written by this script are under its own inventory directory.
SQL is logged separately; raw prompts, patient facts, tool arguments/results,
credentials, connection URLs, and trace bodies are never selected or saved.
"""
import ast
import csv
import json
import os
import re
import shlex
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
EXCLUDED_ID = '6e6b7db5-d17a-4aae-a90e-7b3dc72e8305'
EXCLUDED_NAME = '住院用药合理性点评'
queries = []

def sql(env, label, query):
    statement = "SET default_transaction_read_only=on; SELECT COALESCE(json_agg(q),'[]'::json) FROM (" + query + ") q"
    queries.append({'environment': env, 'id': label, 'sql': statement})
    if env == 'local':
        # Supply local authentication through the operator's existing libpq
        # environment/password mechanism. Credentials are not embedded here.
        cmd = ['psql','-h','127.0.0.1','-p','5432','-U','postgres','-d','pharmacy_review','-w','-X','-q','-A','-t','-c',statement]
    else:
        remote = 'cd /opt/medai-validation && docker exec medai-os-prod-postgres-1 psql -U postgres -d pharmacy_review -X -q -A -t -c ' + shlex.quote(statement)
        cmd = ['ssh','-i','/Users/ryan/Downloads/id_rsa','-p','22322','-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=15','root@123.182.124.194',remote]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=90, env={**os.environ, 'PGOPTIONS':'-c default_transaction_read_only=on', 'PGCONNECT_TIMEOUT':'15'})
    if p.returncode:
        # SQL errors are metadata only. Do not print command lines or environment.
        raise RuntimeError(p.stderr[:1200])
    return json.loads(p.stdout.strip())

def tree(file):
    return ast.parse((ROOT/file).read_text()), (ROOT/file).read_text()

def val(node, constants=None):
    constants = constants or {}
    if isinstance(node, ast.Constant): return node.value
    if isinstance(node, ast.Name): return constants.get(node.id, node.id)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)): return [val(n, constants) for n in node.elts]
    if isinstance(node, ast.Dict): return {str(val(k, constants)): val(v, constants) for k,v in zip(node.keys,node.values) if k is not None}
    if isinstance(node, ast.Call) and isinstance(node.func,ast.Name) and node.func.id in ('frozenset','set','tuple','list') and node.args: return val(node.args[0],constants)
    return None

def constants(t):
    c={}
    for n in t.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets=n.targets if isinstance(n,ast.Assign) else [n.target]
            for target in targets:
                if isinstance(target,ast.Name): c[target.id]=val(n.value,c)
    return c

cats=[]
items=[]
def catalog(cid,label,file,consumer,overlap,kind='definition'):
    cats.append(dict(catalog_id=cid,name=label,owner=file,consumers=consumer,overlap=overlap,kind=kind))

def add(cid,ident,label,file,line=1,**extra):
    if not ident or not isinstance(ident,str): return
    if any(x['catalog_id']==cid and x['item_id']==ident for x in items): return
    items.append(dict(catalog_id=cid,item_id=ident,label=label or ident,owner=f'{file}:{line}',**extra))

def calls(cid,file,symbol,idkey,labelkey):
    t,_=tree(file); c=constants(t)
    for n in ast.walk(t):
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id==symbol:
            fields={k.arg:val(k.value,c) for k in n.keywords}
            ident=fields.get(idkey)
            if ident is None and n.args: ident=val(n.args[0],c)
            label=fields.get(labelkey)
            if label is None and len(n.args)>1: label=val(n.args[1],c)
            if ident=='name': continue  # dynamic builder parameter, not a registered tool
            ident={'READ_EXTERNAL_DATA_TOOL':'read_external_data','WRITE_EXTERNAL_DATA_TOOL':'write_external_data','READ_CASE_CONTEXT_TOOL_NAME':'read_case_context'}.get(ident,ident)
            add(cid,ident,label,file,n.lineno,definition=fields)

def static_inventory():
    catalog('runtime_authoring','Skill Studio 可用运行能力投影','backend/app/services/runtime_capability_catalog_service.py:45','general_authoring_service 创建每轮 / RuntimeCapabilityCatalogSection / validate_catalog_selection','共享 patient_record_tool_catalog 与 search_skill_kb；不是第二个实现','projection')
    pf='backend/app/services/tool_runtime/patient_record_tool_catalog.py'
    calls('runtime_authoring',pf,'_definition','name','label'); calls('runtime_authoring',pf,'PatientRecordTool','name','label')
    add('runtime_authoring','search_skill_kb','检索能力知识库','backend/app/services/runtime_capability_catalog_service.py',69)
    f='backend/app/schemas/general_authoring.py'; t,_=tree(f)
    for n in ast.walk(t):
        if isinstance(n,ast.ClassDef) and n.name=='AuthoringField':
            for a in n.body:
                if isinstance(a,ast.AnnAssign) and isinstance(a.target,ast.Name) and a.target.id=='type':
                    for typ in val(a.annotation.slice) or []: add('runtime_authoring','input:'+typ,typ,f,a.lineno)
    catalog('workflow_v2','Workflow V2 节点闭集','backend/app/services/general_workflow_v2_registry.py:252','创建助手 / V2 画布 / validator / NODE_EXECUTORS','检索、LLM、沙箱、文件、外部操作与工具轨重叠')
    calls('workflow_v2','backend/app/services/general_workflow_v2_registry.py','NodeSpec','type','user_label')
    catalog('clinical_steps','临床方法能力链','backend/app/services/skill_normalizer/capability_catalog.py:63','/skills/capability-catalog / normalizer planner / capability_chain validator','pipeline_contracts 的子集；包含退休病例与质控轨')
    calls('clinical_steps','backend/app/services/skill_normalizer/capability_catalog.py','_entry','capability_id','display_name')
    catalog('pipeline_contracts','临床 pipeline block 契约','backend/app/skills_runtime/pipeline_contracts.py:23','skills_runtime 执行编译校验','覆盖临床能力链并扩展额外内部步骤')
    calls('pipeline_contracts','backend/app/skills_runtime/pipeline_contracts.py','PipelineBlockContract','step','step')
    catalog('method_types','临床方法类型/变体注册表','backend/app/services/skill_normalizer/registry.py:370','/skills/type-registry / normalize / publish gate','与 product registry 及临床能力链重叠')
    calls('method_types','backend/app/services/skill_normalizer/registry.py','MethodTypeRegistryEntry','review_type','label')
    catalog('products','产品创建注册表','backend/app/services/skill_normalizer/product_registry_v1.py:9','skill-platform/products / capability matrix / planner / draft creation','把方法、adapter、preset、创建入口打包；不是原子能力')
    calls('products','backend/app/services/skill_normalizer/product_registry_v1.py','ProductEntry','product_id','title')
    catalog('tool_runtime','工具 authority / schema / executor 集合','backend/app/services/tool_runtime/registry.py:16','deep_agent tool set / Python dispatch / Pi 共用工具网关','部分工具投影到 runtime_authoring；与 V2 steps 同业务职责')
    files=list((ROOT/'backend/app/services/tool_runtime').glob('*.py'))+[ROOT/'backend/app/services/deep_agent_tool_runtime_service.py']
    for path in files:
        f=str(path.relative_to(ROOT)); calls('tool_runtime',f,'ToolSpec','name','name')
    for row in list(items):
        if row['catalog_id']=='runtime_authoring' and not row['item_id'].startswith('input:'):
            add('tool_runtime',row['item_id'],row['label'],*row['owner'].rsplit(':',1)[:1],line=int(row['owner'].rsplit(':',1)[1]))
    catalog('gateway','Pi 网关工具规格与 legacy domain dispatch','backend/app/services/agent_default_tool_spec_service.py:490','Pi tool bridge / grants / receipts','共享 tool_runtime 执行器；document_source_quote 增加受控读文档；effect_probe 仅测试')
    for ident in ('read_file','write_file','list_files','execute_command','web_fetch','web_search','list_skills','run_skill','request_skill_selection','create_rich_artifact','task_create','task_update','task_list','task_get','search_skill_kb'):
        add('gateway',ident,ident,'backend/app/services/agent_default_tool_spec_service.py',401)
    add('gateway','document_source_quote','受控资料读取/解释/复核','backend/app/services/agent_default_tool_spec_service.py',33)
    for f in ['backend/app/services/agent_tool_gateway_service.py','backend/app/services/agent_authoring_revision_service.py']:
        t,_=tree(f)
        for n in t.body:
            if isinstance(n,ast.Assign):
                for target in n.targets:
                    if isinstance(target,ast.Name) and target.id in ('EFFECT_PROBE_TOOL','AUTHORING_GET_TOOL','AUTHORING_REVISE_TOOL'): add('gateway',val(n.value),val(n.value),f,n.lineno)
    catalog('workflow_v1_general','general_workflow_v1 节点','backend/app/services/general_workflow_service.py:11','旧工作流 validator / general_workflow_runtime','V2 对应节点替代；决策 E/K/N 淘汰')
    f='backend/app/services/general_workflow_service.py';t,_=tree(f)
    for ident in constants(t).get('GENERAL_WORKFLOW_NODE_TYPES',[]): add('workflow_v1_general',ident,ident,f,11)
    catalog('workflow_v1_legacy','workflow_v1 节点','backend/app/services/workflow_service.py:1','旧 workflow validator / general_task_service:_run_workflow','start/skill/condition/end 被 V2 替代')
    f='backend/app/services/workflow_service.py'; t,_=tree(f)
    for name, values in constants(t).items():
        if 'NODE_TYPE' in name and isinstance(values,list):
            for ident in values: add('workflow_v1_legacy',ident,ident,f,1)
    if not any(x['catalog_id']=='workflow_v1_legacy' for x in items):
        for ident in ('start','skill','condition','end'): add('workflow_v1_legacy',ident,ident,'backend/app/services/general_task_service.py',2705)
    catalog('frontend_navigation','产品页面/权限/导航注册表','frontend/src/lib/product-capability-registry.json:1','sidebar / search / AuthGuard / capability route compatibility','页面导航条目，不能视为可调用积木')
    f='frontend/src/lib/product-capability-registry.json'; data=json.loads((ROOT/f).read_text())
    for entry in data['entries']:
        line=next(i+1 for i,l in enumerate((ROOT/f).read_text().splitlines()) if '"id": "'+entry['id']+'"' in l)
        add('frontend_navigation',entry['id'],entry.get('label'),f,line,definition={k:entry.get(k) for k in ['route','ownerDomain','backendPolicyRef','featureFlag']})
    catalog('policy_references','前后端权限审计引用目录','backend/app/security/product_capability_policy_catalog.py:8','product capability parity 测试（生产授权不导入）','仅审计引用；真实 require_role/ACL 独立执行')
    f='backend/app/security/product_capability_policy_catalog.py';t,_=tree(f)
    for ident,data in constants(t)['BACKEND_POLICY_REFERENCE_CATALOG'].items(): add('policy_references',ident,ident,f,8,definition=data)
    catalog('authoring_checkpoint','历史开发侧能力 checkpoint','docs/skill-authoring/CAPABILITIES.md:39','开发侧 author；院内创建助手不读取','历史 snapshot，部分 future/out_of_scope，不是当前运行目录','snapshot')
    f='docs/skill-authoring/CAPABILITIES.md';s=(ROOT/f).read_text();data=json.loads(re.search(r'```json\n(.*?)\n```',s,re.S).group(1))
    for entry in data['capabilities']:
        line=s[:s.index('"id": "'+entry['id']+'"')].count('\n')+1
        add('authoring_checkpoint',entry['id'],entry['summary'],f,line,definition=entry)
    catalog('runtime_declarations','runtime mode / adapter / protocol allowlist','backend/app/services/skill_service.py:470','schema / normalize adapter / runtime routing','schemas.skills 少列 clinical_prescription_json；枚举不等于有执行器')
    f='backend/app/services/skill_service.py';t,_=tree(f)
    for ident in constants(t).get('ALLOWED_RUNTIME_ADAPTERS',[]):
        ident='default_chat_agent' if ident=='DEFAULT_AGENT_RUNTIME_ADAPTER' else ident
        add('runtime_declarations','adapter:'+ident,ident,f,470)
    f='backend/app/schemas/skills.py';t,_=tree(f)
    for n in t.body:
        if isinstance(n,ast.Assign):
            for target in n.targets:
                if isinstance(target,ast.Name) and target.id in ('RuntimeMode','ExecutionProtocol'):
                    for ident in val(n.value.slice) or []: add('runtime_declarations',target.id+':'+ident,ident,f,n.lineno)
    catalog('authoring_presets','事实/报告/章节 preset 文件资产','backend/app/services/skill_authoring_service.py:1','临床 bundle author / normalizer / product defaults','临床专用；不能替代平台病历分类数据')
    for path in sorted((ROOT/'backend/app/chart_platform/presets').rglob('*.json')):
        if path.name=='registry.json': continue
        f=str(path.relative_to(ROOT));add('authoring_presets',path.stem,path.stem,f,1)
    catalog('qc_rule_library','QC YAML 规则/兼容目录','backend/app/services/skill_normalizer/chart_qc_catalog_library.py:1','QC runtime / clinical authoring / compatibility check','与 live rule_assets 不同资产路径；决策 K 明确淘汰 QC')
    for path in sorted((ROOT/'backend/app/qc_rules/catalog').rglob('*.yaml')):
        f=str(path.relative_to(ROOT));add('qc_rule_library',path.stem,path.stem,f,1)
    catalog('repo_packages','repo method package 资产','backend/app/services/skill_package_service.py:176','skill_package_service / materialize / product registry','与 DB skill_packages 和 storage templates 是不同来源','asset')
    for path in sorted((ROOT/'backend/app/chart_platform/method_packages').iterdir()):
        if path.is_dir() and not path.name.startswith(('_','.')): add('repo_packages',path.name,path.name,str(path.relative_to(ROOT))+'/',1)
    catalog('repo_templates','repo authoring template 资产','backend/app/services/local_skill_package_service.py:1','创建模板 / local package import / historical authoring examples','与 method packages、DB skill versions 重叠','asset')
    for base in ['storage/skill-templates','backend/app/data/skill_templates']:
        if (ROOT/base).exists():
            for path in sorted((ROOT/base).iterdir()):
                if path.is_dir(): add('repo_templates',base+':'+path.name,path.name,str(path.relative_to(ROOT))+'/',1)
    for cid,label,file,consumer,overlap in [
        ('workflow_resources','V2 可引用 skill/知识资源投影','backend/app/services/general_workflow_v2_studio_projection.py:58','V2 knowledge picker / child skill picker / _assert_v2_refs_from_catalog','复用 DbDependencyResolver；不增加节点'),
        ('capability_library','能力库 skill/workflow 资产投影','backend/app/services/capability_library_service.py:358','/capabilities / member capability discovery','同 skills / published versions，经用户 ACL 筛选'),
        ('agent_catalog','Agent 产品资产投影','backend/app/services/agent_catalog_service.py:121','/agents / Chat agent selector','同 skills 子集，复用 exposure gate'),
        ('agent_exposure','Agent 曝光诊断投影','backend/app/services/agent_exposure_service.py:259','/skills/agent-exposure / agent catalog','诊断每个 skill 的 agent profile、ACL、发布/路由，不登记新工具'),
        ('external_operations','外部连接操作目录','backend/app/services/managed_external_connection_service.py:1048','创建每轮 / operation picker / workflow external_operation / tool_runtime 外部读写','同一 managed connection executor，多入口投影'),
        ('live_rules','数据库规则集合/规则资产','backend/app/services/rule_asset_service.py:334','rule asset page / clinical/table runtime / bound skill export','collection 是容器；rule 是内容，只有 published 规则可证明发布'),
        ('db_packages','数据库 package 注册资产','backend/app/services/skill_package_service.py:1','packages page / materialize / source provenance','与 repo packages / templates / skill versions 不是四套执行器')]:
        catalog(cid,label,file,consumer,overlap,'projection' if cid in ('workflow_resources','capability_library','agent_catalog','agent_exposure') else 'asset')
    catalog('legacy_chat_tools','旧 Chat 工具目录','backend/app/llm/chat_tools.py:50','旧 chat tool dispatcher / tool role gate','run_skill / KB / skill discovery 与 tool_runtime 重叠；K 旧 chat 路径淘汰')
    f='backend/app/llm/chat_tools.py';t,_=tree(f)
    for entry in constants(t).get('CHAT_TOOLS',[]):
        if isinstance(entry,dict):
            fun=entry.get('function',{}); ident=fun.get('name')
            if ident: add('legacy_chat_tools',ident,ident,f,next(n.lineno for n in ast.walk(t) if isinstance(n,ast.Constant) and n.value==ident))
    catalog('qc_checkers','QC 确定性 checker 注册表','backend/app/qc_rules/checkers/__init__.py:306','QC rule validator / checker dispatch','QC rules 引用 checker 类型；K 已淘汰')
    calls('qc_checkers','backend/app/qc_rules/checkers/__init__.py','CheckerSpec','checker_type','checker_type')
    catalog('clinical_blueprints','临床 artifact blueprint 注册表','backend/app/skill_runtime/blueprints/__init__.py:10','临床 artifact 工具 / plan validation','与临床 report template/output object 重叠；病例轨已淘汰')
    for p in sorted((ROOT/'backend/app/skill_runtime/blueprints').glob('*.py')):
        f=str(p.relative_to(ROOT));calls('clinical_blueprints',f,'blueprint','artifact_kind','title')
    catalog('clinical_domain_profiles','临床疾病 domain profile 注册表','backend/app/graph/domain_profile.py:86','graph / method distillation 默认疾病上下文','与 method variant 重叠；旧 graph 退役')
    f='backend/app/graph/domain_profile.py';t,_=tree(f)
    for ident in constants(t).get('DOMAIN_PROFILE_REGISTRY',{}): add('clinical_domain_profiles',ident,ident,f,86)
    catalog('facts_extensions','临床扩展事实 registry','backend/app/chart_platform/presets/facts/registry.json:1','build_extension_facts / facts_contract_validator','临床方法与 preset 共用；需用病历新事实数据替代')
    f='backend/app/chart_platform/presets/facts/registry.json';data=json.loads((ROOT/f).read_text())
    for ext in data.get('extensions',[]): add('facts_extensions',ext['extension_id'],ext.get('extension_name'),f,1)
    catalog('output_contracts','通用输出格式/宿主 verifier 目录','backend/app/services/artifact_file_validation.py:255','publish gate / child completion / artifact validator','格式 verifier 不等于医学结果正确，FAMILY_COMPLETION_VALIDATORS 空')
    f='backend/app/services/artifact_file_validation.py';t,_=tree(f);c=constants(t)
    for key in ('COMPLETION_VALIDATOR_IDS','COMPLETION_SUPPORTED_FORMATS','GENERIC_OUTPUT_OBJECT_TYPES'):
        for ident in c.get(key,[]): add('output_contracts',key+':'+ident,ident,f,255)
    catalog('source_contract_profiles','Pi 受控读资料 contract 版本目录','backend/app/services/agent_controlled_excerpt_contract_service.py:243','session enrollment / tool schema projection / source reading/review gate','document_source_quote 同一个工具的 v1-v24 策略，不能算 24 个引擎')
    f='backend/app/services/agent_controlled_excerpt_contract_service.py';t,_=tree(f)
    for n in t.body:
        if isinstance(n,ast.Assign):
            for target in n.targets:
                if isinstance(target,ast.Name) and 'CONTRACT_VERSION' in target.id and isinstance(val(n.value),str): add('source_contract_profiles',val(n.value),target.id,f,n.lineno)
    # YAML rules are content assets, not one executable capability per YAML file.
    import yaml
    for p in sorted((ROOT/'backend/app/qc_rules/catalog').rglob('*.yaml')):
        f=str(p.relative_to(ROOT));data=yaml.safe_load(p.read_text()) or {}
        for rule in data.get('rules',[]):
            if isinstance(rule,dict) and (rule.get('rule_id') or rule.get('rule_code')):
                rid=str(rule.get('rule_id') or rule['rule_code']);ident=p.stem+':'+rid;lines=p.read_text().splitlines()
                line=next((i+1 for i,l in enumerate(lines) if re.search(r'\brule_(id|code):\s*'+re.escape(rid)+r'\s*$',l)),1)
                add('qc_rule_library',ident,rule.get('title',rid),f,line,asset_type='rule',rule_id=rid)
    catalog('document_vocabulary','chart_parser 文书词表（仅参考素材）','backend/app/chart_parser/subtype_router.py:97','旧 subtype router / 新文书识别参考','K 允许词表作参考，不允许把 chart runtime 留下来')
    f='backend/app/chart_parser/vocab/subtypes.yaml';data=yaml.safe_load((ROOT/f).read_text())
    def walk_vocab(x):
        if isinstance(x,dict):
            code=x.get('subtype_code') or x.get('code')
            if code: add('document_vocabulary',code,x.get('display_name',code),f,1)
            for y in x.values(): walk_vocab(y)
        elif isinstance(x,list):
            for y in x: walk_vocab(y)
    walk_vocab(data)
    if not any(x['catalog_id']=='document_vocabulary' for x in items): add('document_vocabulary','subtypes.yaml','文书类型参考词表',f,1)
    catalog('llm_models','模型/任务路由注册表（支撑目录）','backend/app/services/llm_registry_service.py:1','Model Gateway / settings / route qualification','不是业务积木；不能据健康状态推断业务能力，禁止模型规则继续适用','support')
    catalog('rag_dependencies','Document RAG reset 依赖登记（支撑目录）','backend/app/services/document_rag_reset_service.py:92','reset preflight / restore coverage audit','管理数据依赖，不提供 authoring capability','support')
    calls('rag_dependencies','backend/app/services/document_rag_reset_service.py','_spec','key','key')
    catalog('authoring_fixtures','normalizer 测试 fixture 注册表（支撑目录）','backend/app/services/skill_normalizer/fixtures_registry.py:100','authoring harness / fixture selection','仅测试资产，不作为可用业务能力','support')
    for base in ['backend/tests/fixtures/nl_authoring/canonical_cases','backend/tests/fixtures/nl_authoring/adversarial_case']:
        if (ROOT/base).exists():
            for p in sorted((ROOT/base).glob('*.json')): add('authoring_fixtures',p.stem,p.stem,str(p.relative_to(ROOT)),1)
    catalog('prompt_runtime_tools','Python default/prompt 运行工具目录','backend/app/services/general_task_service.py:3250','旧 default general model loop / clinical_event','查参考表、读文件、脚本应迁到网关；loop 本身退休，工具保留')
    f='backend/app/services/general_task_service.py';t,s=tree(f)
    for ident in ('query_data_table','search_skill_kb','read_reference_file','read_uploaded_file','run_script','read_external_data','write_external_data'):
        line=next((n.lineno for n in ast.walk(t) if isinstance(n,ast.Constant) and n.value==ident),3250)
        add('prompt_runtime_tools',ident,ident,f,line)
    catalog('external_adapters','异步对外 Skill API 适配器 registry','backend/app/external/adapters.py:1267','external runs / artifact projection / facade readiness','接口能力保留；临床输出 adapter 与 graph 绑定需解除（K）')
    f='backend/app/external/adapters.py';t,_=tree(f)
    for n in t.body:
        if isinstance(n,ast.ClassDef) and n.name in ('GeneralJsonSkillAdapter','GeneralFileSkillAdapter','CaseReviewPdfAdapter','ClinicalTableBatchAdapter','ClinicalPrescriptionReviewAdapter'):
            for a in n.body:
                if isinstance(a,ast.Assign) and any(isinstance(z,ast.Name) and z.id=='adapter_kind' for z in a.targets):
                    ident=val(a.value)
                    if ident=='CLINICAL_PRESCRIPTION_REVIEW_ADAPTER_KIND': ident='clinical_prescription_review'
                    add('external_adapters',ident,n.name,f,a.lineno)
    catalog('external_interface_profiles','对外接口 profile 支持矩阵','backend/app/services/external_interface_profile_service.py:1','接口 author / readiness / adapter resolver','与 external adapters 复用；支持声明不是真实运行证明')
    calls('external_interface_profiles','backend/app/services/external_interface_profile_service.py','ExternalInterfaceProfile','profile_id','label')
    catalog('clinical_graph_nodes','LangGraph 审方已注册节点','backend/app/graph/workflow.py:1','clinical_case / PPI table/single workflows','pipeline contracts 复用部分 graph nodes；K 旧 graph 退休')
    f='backend/app/graph/workflow.py';t,_=tree(f)
    for n in ast.walk(t):
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='add_node' and n.args and isinstance(n.args[0],ast.Constant): add('clinical_graph_nodes',n.args[0].value,n.args[0].value,f,n.lineno)
    catalog('guardrail_contracts','现行强制门禁/证据契约 owner','backend/app/services/tool_runtime/registry.py:220','各运行轨/创建/发布/CompletionVerifier','约束范围不同；不能把全部 guardrail 合成一个万能证据 gate')
    guards=[
        ('forbidden_models','禁止模型策略','backend/app/core/forbidden_models.py'),
        ('capability_grants','工具/模型授权','backend/app/services/agent_capability_grant_service.py'),
        ('tool_authority','工具 realm/access/context 校验','backend/app/services/tool_runtime/registry.py'),
        ('encounter_binding','固定就诊版本与实时权限','backend/app/services/patient_record_run_context.py'),
        ('patient_record_report_gate','病历报告事实/来源校验','backend/app/services/patient_record_result_contract.py'),
        ('encounter_trial_publish','真实试跑与人工批准发布门禁','backend/app/services/patient_record_publish_service.py'),
        ('tool_output_budget','病历工具单次输出预算/翻页','backend/app/services/patient_record_output_budget.py'),
        ('evidence_token','结构化结果 Evidence Token','backend/app/services/tool_runtime/evidence_tokens.py'),
        ('kb_citation_audit','文本知识引用审计','backend/app/services/tool_runtime/kb_citation_audit.py'),
        ('result_json_evidence_contract','结构化结果证据契约','backend/app/services/tool_runtime/evidence_contract.py'),
        ('required_coverage','required check 覆盖检测','backend/app/services/tool_runtime/required_coverage.py'),
        ('ecl','Evidence Convergence Loop','backend/app/services/deep_agent_tool_runtime_service.py'),
        ('knowledge_receipt','宿主来源身份与签名回执','backend/app/services/knowledge_source_projection_service.py'),
        ('completion_receipt','运行完成宿主校验','backend/app/services/agent_completion_service.py'),
        ('artifact_file_validation','交付文件宿主格式验证','backend/app/services/artifact_file_validation.py'),
    ]
    for ident,label,f in guards:
        if (ROOT/f).exists(): add('guardrail_contracts',ident,label,f,1)
    subcats=[
        ('sandbox_tools','沙箱','backend/app/services/deep_agent_tool_runtime_service.py:2009',('read_file','write_file','list_files','execute_command')),
        ('kb_tools','知识检索','backend/app/services/tool_runtime/search_skill_kb_tool.py:11',('search_skill_kb',)),
        ('case_tools','旧病例上下文','backend/app/services/tool_runtime/case_context_tool.py:12',('read_case_context',)),
        ('patient_tools','病历','backend/app/services/tool_runtime/patient_record_tool_catalog.py:132',tuple(r['item_id'] for r in items if r['catalog_id']=='runtime_authoring' and r['item_id'].startswith('patient_record_'))),
        ('network_tools','网络','backend/app/services/tool_runtime/network_tools.py:86',('web_fetch','web_search')),
        ('orchestration_tools','调用子能力','backend/app/services/tool_runtime/orchestration_tools.py:1203',('list_skills','request_skill_selection','run_skill')),
        ('task_tools','任务台账','backend/app/services/tool_runtime/task_tools.py:208',('task_create','task_update','task_list','task_get')),
        ('file_tools','SQLite/schema 文件助手','backend/app/services/tool_runtime/file_tools.py:101',('query_sqlite_readonly','validate_json_schema')),
        ('rich_output_tools','富文档/产物','backend/app/services/tool_runtime/rich_artifact_tools.py:181',('create_rich_artifact','update_rich_document_draft')),
        ('external_tools','外部读写','backend/app/services/tool_runtime/external_operation_tools.py:31',('read_external_data','write_external_data')),
    ]
    for cid,label,owner,names in subcats:
        catalog(cid,'tool_runtime 子目录：'+label,owner,'build_runtime_tool_set / Pi 根据 profile 选用','tool_runtime 的组成子表；本表不增加独立执行器','subcatalog')
        cats[-1]['parent']='tool_runtime';cats[-1]['item_ids']=list(names)
    catalog('input_value_types','Workflow/authoring 输入与连线值类型','backend/app/services/general_workflow_v2_registry.py:32','start form / port type checker / file inputs','text/number 与 runtime_authoring 同职责；file/list<file> 不在其当前字段枚举中')
    f='backend/app/services/general_workflow_v2_registry.py';t,_=tree(f);c=constants(t)
    for ident in c.get('START_FIELD_TYPES',[]): add('input_value_types','input:'+ident,ident,f,56)
    for ident in c.get('BASE_TYPES',[]): add('input_value_types','value:'+ident,ident,f,40)
    catalog('launch_surfaces','LaunchContract 启动与结果 surface allowlist','backend/app/services/launch_contract_service.py:33','输入预检 / launch UI / child completion / publish readiness','job/chat/workspace 是产品交付入口，不是 runtime_mode；review/table surface 是旧临床输出绑定')
    f='backend/app/services/launch_contract_service.py';t,_=tree(f);c=constants(t)
    for mode,surfaces in c.get('_VALID_SURFACES',{}).items():
        add('launch_surfaces','launch:'+mode,mode,f,33)
        for surface in surfaces: add('launch_surfaces','surface:'+surface,surface,f,33)

def csv_write(name,rows,fields=None):
    fields=fields or list(dict.fromkeys(k for r in rows for k in r))
    with (OUT/name).open('w',newline='',encoding='utf-8-sig') as h:
        w=csv.DictWriter(h,fieldnames=fields,extrasaction='ignore');w.writeheader()
        for row in rows: w.writerow({k:json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(dict,list)) else v for k,v in row.items()})

def jsonexpr(col):
    return f"COALESCE(NULLIF({col},'')::jsonb,'{{}}'::jsonb)"

def tokens_expr(col, allowed):
    if isinstance(allowed,str):
        return f"(SELECT COALESCE(json_agg(DISTINCT token),'[]'::json) FROM jsonb_array_elements_text(jsonb_path_query_array({jsonexpr(col)}, '$.** ? (@.type() == \"string\")')) z(token) WHERE token IN ({allowed}))"
    quoted=','.join("'"+x.replace("'","''")+"'" for x in sorted(allowed))
    return f"(SELECT COALESCE(json_agg(DISTINCT token),'[]'::json) FROM jsonb_array_elements_text(jsonb_path_query_array({jsonexpr(col)}, '$.** ? (@.type() == \"string\")')) z(token) WHERE token IN ({quoted}))"

def collect_database(env):
    data={'environment':env,'errors':[]}
    try:
        data['clock']=sql(env,'Q0-clock',"SELECT current_database() AS database,current_timestamp AS snapshot_at,current_timestamp-interval '90 days' AS cutoff_at,current_setting('default_transaction_read_only') AS read_only")
        schema=sql(env,'Q1-schema',"SELECT table_name,column_name,data_type FROM information_schema.columns WHERE table_schema='public' ORDER BY table_name,ordinal_position")
        data['schema']=schema
        tables=defaultdict(set)
        for r in schema: tables[r['table_name']].add(r['column_name'])
        def query(key,q):
            try: data[key]=sql(env,key,q)
            except Exception as exc: data['errors'].append({'query':key,'reason':str(exc)})
        query('Q2-skills',"SELECT skill_id,skill_name,skill_code,owner_user_id,status,archived_at,skill_scope,skill_kind,domain_engine,capability_type,capability_family,applicable_review_type,execution_profile,created_at,updated_at FROM skills ORDER BY skill_id")
        rule_tokens=set()
        if 'rule_collections' in tables:
            query('Q3-collections',"SELECT collection_id,collection_name,capability_type,scope,status,owner_user_id,version,stale,signed_at FROM rule_collections ORDER BY collection_id")
            rule_tokens|={r['collection_id'] for r in data.get('Q3-collections',[])}
        if 'rule_assets' in tables:
            query('Q4-rules',"SELECT rule_id,collection_id,rule_code,rule_name,capability_type,scope,status,evidence_grade,alert_level FROM rule_assets ORDER BY rule_id")
            rule_tokens|={r['rule_id'] for r in data.get('Q4-rules',[])}
        if 'managed_external_connections' in tables:
            query('Q5-operations',f"SELECT connection_id,display_name AS connection_name,status AS connection_status,config_revision,last_checked_revision,last_check_status,op->>'operation_id' AS operation_id,op->>'display_name' AS operation_name,op->>'status' AS operation_status,op->>'effect' AS effect FROM managed_external_connections CROSS JOIN LATERAL jsonb_array_elements({jsonexpr('operations_json')}) op ORDER BY connection_id,operation_id")
            rule_tokens|={r['operation_id'] for r in data.get('Q5-operations',[]) if r['operation_id']}
            rule_tokens|={r['connection_id'] for r in data.get('Q5-operations',[])}
        allowed={r['item_id'] for r in items}|rule_tokens|{'workflow_v1','general_workflow_v1','general_workflow_v2','clinical_prescription_json','clinical_table_batch','clinical_case','default_chat_agent'}
        known="WITH known(token) AS (VALUES "+','.join("('"+x.replace("'","''")+"')" for x in sorted(allowed))+" UNION SELECT skill_id FROM skills) "
        query('Q6-versions',known+"SELECT skill_version_id,skill_id,version_label,created_at,is_published,runtime_mode,runtime_adapter,execution_protocol,pack_format,runtime_status,compatibility_status,catalog_id,catalog_version,facts_contract_id,report_template_id,package_id,last_dryrun_run_id,dryrun_approved_at,"+
              ','.join(tokens_expr(c,'SELECT token FROM known')+' AS '+c.removesuffix('_json')+'_tokens' for c in ['input_schema_json','output_schema_json','compiled_dsl_json','skill_config_json','runtime_bundle_json','authoring_bundle_json','tool_runtime_tools_json','launch_contract_json','authoring_meta_json','agent_policy_json'])+
              f",{jsonexpr('compiled_dsl_json')}->>'format' AS compiled_format,{jsonexpr('skill_config_json')}->'workflow_definition'->>'format' AS config_workflow_format FROM skill_versions ORDER BY skill_id,created_at,skill_version_id")
        # Minimal run metadata and tool names only. Never fetch trace content.
        runcols=['run_id','skill_id','skill_version_id','runtime_mode','execution_protocol','status','created_at','started_at','ended_at','run_purpose','parent_run_id','runtime_origin']
        runcols=[c for c in runcols if c in tables.get('general_runs',set())]
        tool_names={r['item_id'] for r in items if r['catalog_id'] in ('tool_runtime','gateway')}
        query('Q7-general-runs','SELECT '+','.join(runcols)+",created_at::timestamptz >= current_timestamp-interval '90 days' AS recent,"+
              ','.join(tokens_expr(c,tool_names)+' AS '+c+'_tool_names' for c in ['trace_json','agent_trace_json','workflow_trace_json'] if c in tables['general_runs'])+' FROM general_runs ORDER BY created_at,run_id')
        cols=['run_id','primary_skill_id','status','created_at','started_at','ended_at','run_purpose','runtime_origin']
        cols=[c for c in cols if c in tables.get('review_runs',set())]
        query('Q8-review-runs','SELECT '+','.join(cols)+",created_at::timestamptz >= current_timestamp-interval '90 days' AS recent,"+
              ','.join(tokens_expr(c,'SELECT skill_id FROM skills UNION SELECT skill_version_id FROM skill_versions')+' AS '+c+'_identity_tokens' for c in ['skill_ids_json','skill_snapshot_json','selected_skills_json'] if c in tables['review_runs'])+' FROM review_runs ORDER BY created_at,run_id')
        if 'sandbox_runs' in tables:
            query('Q9-sandbox-runs',"SELECT sandbox_run_id,skill_version_id,run_mode,passed,created_at,created_at::timestamptz >= current_timestamp-interval '90 days' AS recent FROM sandbox_runs ORDER BY created_at")
        if 'qc_run' in tables:
            query('Q10-qc-runs',"SELECT qc_run_id,review_run_id,skill_id,status,started_at,started_at >= current_timestamp-interval '90 days' AS recent,execution_path FROM qc_run ORDER BY started_at")
        if 'skill_packages' in tables:
            query('Q11-packages',"SELECT package_id,materialized_skill_id,materialized_version_id,pack_format,compatibility_status,import_status,owner_user_id FROM skill_packages ORDER BY package_id")
        if 'skill_kb_bindings' in tables:
            query('Q12-kb-counts',"SELECT skill_id,count(*) FILTER (WHERE enabled=true) AS enabled_bindings,count(*) FILTER (WHERE enabled=true AND binding_role='reference') AS reference_bindings FROM skill_kb_bindings GROUP BY skill_id ORDER BY skill_id")
        if 'chat_messages' in tables:
            quoted=','.join("'"+x+"'" for x in sorted(tool_names))
            query('Q13-chat-tool-counts',f"SELECT tool_name,count(*) AS calls,count(*) FILTER (WHERE created_at::timestamptz >= current_timestamp-interval '90 days') AS recent_calls,max(created_at::timestamptz) AS last_call FROM chat_messages WHERE tool_name IN ({quoted}) GROUP BY tool_name ORDER BY tool_name")
        # Transport execution is independently persisted; successful skill runs
        # alone do not prove a particular tool was called.
        for table in ['agent_runs','agent_sessions','agent_tool_invocations','domain_tool_invocations','external_operation_runs','managed_external_operation_runs']:
            if table in tables:
                permitted=['run_id','profile_id','profile_key','runtime_profile','execution_profile','tool_name','status','created_at','started_at','session_id','connection_id','operation_id']
                selected=[c for c in permitted if c in tables[table]]
                if selected: query('Q14-'+table,'SELECT '+','.join(selected)+' FROM '+table)
    except Exception as exc: data['errors'].append({'query':'connection-or-schema','reason':str(exc)})
    (OUT/('metadata-'+env+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2))
    (OUT/'queries.json').write_text(json.dumps(queries,ensure_ascii=False,indent=2))
    print(json.dumps({'environment':env,'counts':{k:len(v) for k,v in data.items() if isinstance(v,list)},'errors':data['errors']},ensure_ascii=False))
    return data

if __name__=='__main__':
    static_inventory()
    (OUT/'catalogs.json').write_text(json.dumps(cats,ensure_ascii=False,indent=2))
    (OUT/'code-items.json').write_text(json.dumps(items,ensure_ascii=False,indent=2))
    print(json.dumps({'catalogs':len(cats),'items':len(items),'by_catalog':dict(Counter(x['catalog_id'] for x in items))},ensure_ascii=False))
    import sys
    if '--database' in sys.argv:
        for env in ['local','middle']: collect_database(env)
